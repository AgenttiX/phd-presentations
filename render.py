#!/usr/bin/env python3
"""Render a reveal.js presentation into a PDF.

The whole presentation is exported in one go with the print view of reveal.js (?print-pdf)
and the PDF printer of headless Chromium/Chrome, so the deck is loaded only once and the
text of the slides stays as selectable and searchable text instead of being rasterised.

The browser is driven over the Chrome DevTools Protocol, which makes it possible to wait
for the "pdf-ready" event of reveal.js, i.e. until MathJax, the fonts and the images are
done, before printing. Printing without waiting for that event tends to produce PDFs with
missing or even completely blank slides.

Alternatively, with --mode screenshot, the normal browser view of the presentation is
stepped through slide by slide with the reveal.js API, and each slide is captured as a
screenshot. The slides then look exactly as in the browser, including background videos,
at the cost of the PDF consisting of images instead of text.

Usage: ./render.py [options] <presentation.html|URL>
Run "./render.py --help" for the available options.

Requirements: Chromium or Chrome, Python 3 (no third-party packages),
              and poppler-utils (pdftoppm) for --png.
"""

import argparse
import base64
from collections.abc import Callable
import contextlib
from dataclasses import dataclass
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
from typing import Any
import urllib.request

BROWSER_CANDIDATES = ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "chrome")
NOTE_MODES = ("inline", "separate-page")
RENDER_MODES = ("print", "screenshot")
# How long to let the CSS transitions, e.g. those of the fragments, finish before a screenshot
SETTLE_TIME = 0.5
MAX_JPEG_QUALITY = 100

# WebSocket frame constants (RFC 6455)
WS_FINAL_TEXT_FRAME = 0x81
WS_MASK_BIT = 0x80
WS_LENGTH_16 = 126
WS_LENGTH_64 = 127
WS_OPCODE_CLOSE = 0x8
WS_OPCODE_PING = 0x9
WS_OPCODE_PONG = 0xA


class RenderError(Exception):
    """An error that is reported to the user without a Python stack trace."""


def log(message: str) -> None:
    """Print a message to stderr."""
    print(message, file=sys.stderr, flush=True)


# ---------------------------------------------------------------------------- the browser


class WebSocket:
    """A minimal WebSocket client for talking to the browser."""

    def __init__(self, url: str, timeout: float) -> None:
        """Connect to the given ws:// URL and perform the opening handshake."""
        host_port, _, path = url.removeprefix("ws://").partition("/")
        host, _, port = host_port.partition(":")
        self.sock: socket.socket = socket.create_connection((host, int(port or 80)), timeout=timeout)
        self.sock.settimeout(timeout)
        key = base64.b64encode(secrets.token_bytes(16)).decode()
        self.sock.sendall(
            f"GET /{path} HTTP/1.1\r\nHost: {host_port}\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n".encode()
        )
        self.buffer: bytes = b""
        while b"\r\n\r\n" not in self.buffer:
            self.buffer += self._recv()
        head, _, self.buffer = self.buffer.partition(b"\r\n\r\n")
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise ConnectionError(f"the browser rejected the DevTools connection: {head[:80]!r}")

    def _recv(self) -> bytes:
        chunk = self.sock.recv(1 << 16)
        if not chunk:
            raise ConnectionError("the browser closed the DevTools connection")
        return chunk

    def _read(self, count: int) -> bytes:
        while len(self.buffer) < count:
            self.buffer += self._recv()
        data, self.buffer = self.buffer[:count], self.buffer[count:]
        return data

    def send(self, text: str) -> None:
        """Send a text message as a single masked frame."""
        data = text.encode()
        mask = secrets.token_bytes(4)
        header = bytes([WS_FINAL_TEXT_FRAME])
        if len(data) < WS_LENGTH_16:
            header += bytes([WS_MASK_BIT | len(data)])
        elif len(data) < 1 << 16:
            header += b"\xfe" + struct.pack(">H", len(data))
        else:
            header += b"\xff" + struct.pack(">Q", len(data))
        self.sock.sendall(header + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def receive(self) -> str:
        """Return the next text message, reassembling fragmented frames."""
        payload = b""
        while True:
            first, second = self._read(2)
            final, opcode, length = first & 0x80, first & 0x0F, second & 0x7F
            if length == WS_LENGTH_16:
                length = struct.unpack(">H", self._read(2))[0]
            elif length == WS_LENGTH_64:
                length = struct.unpack(">Q", self._read(8))[0]
            data = self._read(length)
            if opcode == WS_OPCODE_CLOSE:
                raise ConnectionError("the browser closed the DevTools connection")
            if opcode in (WS_OPCODE_PING, WS_OPCODE_PONG):
                continue
            payload += data
            if final:
                return payload.decode("utf-8", "replace")

    def close(self) -> None:
        """Close the connection, ignoring errors."""
        with contextlib.suppress(OSError):
            self.sock.close()


class Browser:
    """A headless browser controlled over the Chrome DevTools Protocol."""

    def __init__(self, binary: str, profile: str, timeout: float) -> None:
        """Start the browser and connect to its first page."""
        arguments = [
            binary, "--headless", "--disable-gpu", "--hide-scrollbars", "--mute-audio",
            "--no-first-run", "--no-default-browser-check", "--disable-extensions",
            "--disable-sync", "--disable-background-networking", "--disable-component-update",
            "--force-color-profile=srgb", "--force-device-scale-factor=1",
            "--window-size=1920,1080", f"--user-data-dir={profile}",
            # Port 0 makes the browser pick a free port and write it into the profile.
            "--remote-debugging-port=0", "about:blank",
        ]
        # Chromium refuses to run as root without disabling its sandbox.
        if os.geteuid() == 0:
            arguments.insert(1, "--no-sandbox")
        self.process: subprocess.Popen[bytes] = subprocess.Popen(
            arguments, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        self.message_id: int = 0
        # A browser that has been started but cannot be connected to has to be killed here,
        # because there is nothing left to close it with.
        try:
            port = self._wait_for_port(profile, timeout)
            targets = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=timeout))
            pages = [target for target in targets if target["type"] == "page"]
            if not pages:
                raise RenderError("the browser did not open a page to render into")
            # The presentation and its resources may take a while to load, and printing a
            # large deck takes a moment as well, so the connection gets a generous timeout.
            self.connection: WebSocket = WebSocket(pages[0]["webSocketDebuggerUrl"], timeout=timeout + 120)
        except BaseException:
            self.process.kill()
            raise

    def _wait_for_port(self, profile: str, timeout: float) -> str:
        path = Path(profile, "DevToolsActivePort")
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RenderError(f"the browser exited with the status {self.process.returncode}")
            # The file is complete once it has both the port and the WebSocket path.
            if path.exists():
                port, newline, _ = path.read_text().partition("\n")
                if newline and port.isdigit():
                    return port
            time.sleep(0.05)
        raise RenderError("the browser did not start up")

    def call(self, method: str, **params: Any) -> dict[str, Any]:
        """Call a DevTools Protocol method and return its result."""
        self.message_id += 1
        self.connection.send(json.dumps({"id": self.message_id, "method": method, "params": params}))
        while True:
            message = json.loads(self.connection.receive())
            if message.get("id") == self.message_id:
                if "error" in message:
                    raise RenderError(f"{method}: {message['error'].get('message')}")
                return message.get("result", {})

    def evaluate(self, expression: str, await_promise: bool = False) -> Any:
        """Evaluate a JavaScript expression in the page and return its value.

        With await_promise, the value of a promise is waited for and returned.
        """
        result = self.call("Runtime.evaluate", expression=expression, returnByValue=True,
                           awaitPromise=await_promise)
        if "exceptionDetails" in result:
            raise RenderError(result["exceptionDetails"].get("text", "JavaScript error"))
        return result["result"].get("value")

    def close(self) -> None:
        """Close the browser, killing it if it does not exit in time."""
        with contextlib.suppress(OSError, RenderError):
            self.call("Browser.close")
        self.connection.close()
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()


# ------------------------------------------------------------------------------- scripts

# reveal.js dispatches "pdf-ready" once it has laid the slides out into pages for printing,
# which happens after the plugins, such as MathJax, are done. The listener is installed
# before the presentation is loaded, so that the event cannot be missed.
INIT_SCRIPT = """
window.__renderReady = false;
document.addEventListener('pdf-ready', () => { window.__renderReady = true; });
"""

# The images and the fonts are waited for separately, because reveal.js does not do so.
READY_SCRIPT = """
(() => {
    if (!window.__renderReady) return false;
    if (document.fonts && document.fonts.status !== 'loaded') return false;
    for (const image of document.images) if (!image.complete) return false;
    return true;
})()
"""

# The print view of reveal.js shows every fragment of a slide, unless the fragments are
# printed as separate steps. Hiding them again gives the slides without any fragments.
HIDE_FRAGMENTS_SCRIPT = """
(() => {
    const fragments = document.querySelectorAll('.pdf-page .fragment.visible');
    fragments.forEach(fragment => fragment.classList.remove('visible', 'current-fragment'));
    return fragments.length;
})()
"""

PAGE_COUNT_SCRIPT = "document.querySelectorAll('.pdf-page').length"

# The normal view of reveal.js is ready once its plugins have been initialised.
SCREENSHOT_READY_SCRIPT = """
(() => {
    if (!(window.Reveal && Reveal.isReady && Reveal.isReady())) return false;
    if (document.fonts && document.fonts.status !== 'loaded') return false;
    return true;
})()
"""

# MathJax typesets the formulas asynchronously, so its promises are waited for as well.
MATHJAX_SCRIPT = """
(async () => {
    const mathjax = window.MathJax;
    if (mathjax && mathjax.startup && mathjax.startup.promise) await mathjax.startup.promise;
    if (mathjax && mathjax.typesetPromise) await mathjax.typesetPromise();
    return true;
})()
"""

# The size of the slides as configured, or the size of the window if it is not given in pixels
SLIDE_SIZE_SCRIPT = """
(() => {
    const config = Reveal.getConfig();
    const size = (value, fallback) => (typeof value === 'number' ? value : fallback);
    return [size(config.width, 1920), size(config.height, 1080)];
})()
"""

# The slides as [h, v] indices, including the uncounted ones, which Reveal.getSlides() leaves out.
# Slides with data-visibility="hidden" have already been removed by reveal.js.
SLIDE_INDICES_SCRIPT = """
(() => {
    const indices = [];
    document.querySelectorAll('.reveal .slides > section').forEach((horizontal, h) => {
        const verticals = horizontal.querySelectorAll(':scope > section');
        if (verticals.length === 0) indices.push([h, 0]);
        else verticals.forEach((_, v) => indices.push([h, v]));
    });
    return indices;
})()
"""

# Wait until the images of the current slide and its background have been loaded, and until a
# background video can be played. Returns whether the slide has a background video.
SLIDE_LOADED_SCRIPT = """
(async () => {
    const timeout = (ms) => new Promise(resolve => setTimeout(resolve, ms));
    const slide = Reveal.getCurrentSlide();
    const indices = Reveal.getIndices();
    const background = Reveal.getSlideBackground(indices.h, indices.v);
    const loads = [];
    for (const image of slide.querySelectorAll('img')) {
        if (!image.complete) {
            loads.push(new Promise(resolve => {
                image.addEventListener('load', resolve, {once: true});
                image.addEventListener('error', resolve, {once: true});
            }));
        }
    }
    const backgroundImage = slide.getAttribute('data-background-image');
    if (backgroundImage) {
        const image = new Image();
        loads.push(new Promise(resolve => { image.onload = resolve; image.onerror = resolve; }));
        image.src = new URL(backgroundImage, document.baseURI).href;
    }
    const hasVideo = slide.hasAttribute('data-background-video');
    const video = background ? background.querySelector('video') : null;
    if (video) {
        video.play().catch(() => {});
        if (video.readyState < 3) {
            loads.push(new Promise(resolve => {
                video.addEventListener('canplay', resolve, {once: true});
                video.addEventListener('error', resolve, {once: true});
            }));
        }
    }
    await Promise.race([Promise.all(loads), timeout(30000)]);
    return hasVideo;
})()
"""


# ----------------------------------------------------------------------------- arguments


EPILOG = """\
The rendering time is dominated by loading the presentation and its external resources
such as reveal.js, MathJax and the figures, which is a matter of tens of seconds for the
entire deck, since the presentation is loaded only once.

Notes:
- The slides are printed as vector graphics and text, so the PDF has no resolution and
  the file stays small. Only bitmap figures are embedded as images.
- Background videos are not painted in the print view and therefore show up as the
  background colour of the slide. Use --mode screenshot to capture them.
- With --mode screenshot, the PDF consists of screenshots of the normal browser view, one
  per slide (or per fragment step with --fragments steps). The reveal.js controls, the
  progress bar and the slide transitions are turned off, which can be undone with --config.
  Slides with a background video are captured --video-wait seconds after the video can be
  played. Separate-page notes are not supported in this mode.

Examples:
  ./render.py 2026_sewm/sewm.html
  ./render.py --fragments steps --notes 2026_sewm/sewm.html
  ./render.py --mode screenshot --video-wait 3 2026_papu/papu.html
  ./render.py -o /tmp/sewm.pdf --png https://example.com/sewm.html
"""


def positive_int(minimum: int) -> Callable[[str], int]:
    """Return an argparse type for an integer of at least the given value."""

    def parse(text: str) -> int:
        try:
            value = int(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"invalid number: {text}") from None
        if value < minimum:
            raise argparse.ArgumentTypeError(f"the value has to be at least {minimum}: {text}")
        return value

    return parse


def non_negative_float(text: str) -> float:
    """Parse a non-negative number for argparse."""
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid number: {text}") from None
    if not value >= 0:
        raise argparse.ArgumentTypeError(f"the value has to be non-negative: {text}")
    return value


def config_option(text: str) -> str:
    """Validate a reveal.js config override of the form KEY=VALUE."""
    if "=" not in text:
        raise argparse.ArgumentTypeError(f"invalid config override: {text} (expected KEY=VALUE)")
    return text


def normalize_notes(arguments: list[str]) -> list[str]:
    """Make the mode of --notes optional, e.g. "--notes deck.html" means "--notes=inline".

    argparse would otherwise swallow the presentation as the mode of the option.
    """
    normalized = []
    for index, argument in enumerate(arguments):
        if argument in ("-n", "--notes"):
            following = arguments[index + 1] if index + 1 < len(arguments) else None
            normalized.append("--notes" if following in NOTE_MODES else "--notes=inline")
        else:
            normalized.append(argument)
    return normalized


def parse_arguments(arguments: list[str]) -> argparse.Namespace:
    """Parse the command-line arguments."""
    parser = argparse.ArgumentParser(
        prog="./render.py",
        description="Render a reveal.js presentation into a PDF with headless Chromium/Chrome.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("presentation", metavar="presentation.html|URL",
                        help="the presentation to render, as a local file or a URL")
    parser.add_argument("-o", "--output", metavar="FILE",
                        help="path of the PDF (default: render/<presentation>.pdf)")
    parser.add_argument("-m", "--mode", metavar="MODE", default="print", choices=RENDER_MODES,
                        help="print (print the print view of reveal.js into a PDF with text and "
                             "vector graphics, the default) or screenshot (take a screenshot of each "
                             "slide in the normal browser view, so that it looks exactly as in the browser)")
    parser.add_argument("--video-wait", metavar="SEC", type=non_negative_float, default=5.0,
                        help="in the screenshot mode, how long to play the background video of a slide "
                             "before taking the screenshot (default: 5)")
    parser.add_argument("--jpeg-quality", metavar="Q", type=positive_int(1),
                        help="in the screenshot mode, take the screenshots as JPEG images of this quality "
                             "(1-100) instead of PNG images, which makes the PDF smaller")
    parser.add_argument("-f", "--fragments", metavar="MODE", default="all",
                        choices=("all", "none", "steps"),
                        help="how to handle fragments (incremental content): "
                             "all (one page per slide with all fragments shown, the default), "
                             "none (one page per slide with no fragments shown), "
                             "steps (one page per fragment step, like the reveal.js PDF export)")
    parser.add_argument("-n", "--notes", metavar="MODE", nargs="?", const="inline", choices=NOTE_MODES,
                        help="include the speaker notes in the PDF: "
                             "inline (at the bottom of the slide, the default) or "
                             "separate-page (on a page of their own)")
    parser.add_argument("-w", "--wait", metavar="MS", type=positive_int(0), default=0,
                        help="extra wait after the presentation is ready, in milliseconds; "
                             "only needed for content that reveal.js does not wait for")
    parser.add_argument("-t", "--timeout", metavar="SEC", type=positive_int(1), default=180,
                        help="how long to wait for the presentation to become ready "
                             "(default: 180); the PDF is printed anyway once this runs out")
    parser.add_argument("--png", action="store_true",
                        help="also export the pages as PNG images next to the PDF")
    parser.add_argument("--png-width", metavar="PX", type=positive_int(1),
                        help="width of the PNG images (default: 1920)")
    parser.add_argument("--png-dir", metavar="DIR",
                        help="directory for the PNG images (default: next to the PDF)")
    parser.add_argument("--config", metavar="KEY=VAL", action="append", default=[], type=config_option,
                        help="override a reveal.js config option, e.g. --config slideNumber=false "
                             "(repeatable; the values are passed in the URL query string)")
    parser.add_argument("--browser", metavar="BIN", default=os.environ.get("BROWSER_BIN"),
                        help="browser binary (default: chromium, chrome or google-chrome)")
    parser.add_argument("--keep-temp", action="store_true", help="keep the temporary browser profile")

    parsed = parser.parse_args(normalize_notes(arguments))
    if parsed.mode == "screenshot" and parsed.notes == "separate-page":
        parser.error("separate-page notes are not supported in the screenshot mode")
    if parsed.jpeg_quality is not None and parsed.jpeg_quality > MAX_JPEG_QUALITY:
        parser.error(f"the JPEG quality has to be at most 100: {parsed.jpeg_quality}")
    # The PNG options imply --png.
    parsed.png = parsed.png or parsed.png_width is not None or parsed.png_dir is not None
    parsed.png_width = parsed.png_width or 1920
    return parsed


# --------------------------------------------------------------------------------- inputs


def build_url(
    presentation: str, fragments: str, notes: str | None, config: list[str], mode: str = "print"
) -> tuple[str, str]:
    """Return the URL of the presentation for the given mode, and the name of the deck.

    The print mode uses the print view of reveal.js, and the screenshot mode the normal view
    without the controls, the progress bar and the transitions.
    """
    if presentation.startswith(("http://", "https://", "file://")):
        url = presentation
        name = Path(url.split("?")[0].split("#")[0]).name.removesuffix(".html")
    else:
        path = Path(presentation)
        if not path.is_file():
            raise RenderError(f"no such file: {presentation}")
        # as_uri percent-encodes the characters that are not allowed in a URL as such.
        url = path.resolve().as_uri()
        name = path.name.removesuffix(".html")

    # reveal.js switches to its print view based on the query string, and reads the rest of
    # its configuration from there as well.
    if mode == "screenshot":
        query = ["controls=false", "progress=false", "transition=none", "backgroundTransition=none"]
        if notes:
            query.append("showNotes=true")
    else:
        query = ["print-pdf", f"pdfSeparateFragments={str(fragments == 'steps').lower()}"]
        if notes:
            query.append(f"showNotes={notes}")
    query.extend(config)

    if "#" in url:
        raise RenderError("the presentation URL must not contain a hash (#)")
    url += ("&" if "?" in url else "?") + "&".join(query)
    return url, name or "presentation"


def find_browser(binary: str | None) -> str:
    """Return the given browser binary if it exists, or else the first one found."""
    if binary:
        if not shutil.which(binary):
            raise RenderError(f"browser not found: {binary}")
        return binary
    for candidate in BROWSER_CANDIDATES:
        if shutil.which(candidate):
            return candidate
    raise RenderError("no Chromium/Chrome found, install one or use --browser")


# -------------------------------------------------------------------------------- output


@dataclass(frozen=True)
class PrintSettings:
    """Settings for printing the presentation."""

    timeout: float
    wait: int
    fragments: str
    video_wait: float = 5.0
    jpeg_quality: int | None = None


def wait_until_ready(browser: Browser, script: str, timeout: float, started: float) -> None:
    """Wait until the given script returns true in the page, or until the timeout runs out."""
    deadline = time.monotonic() + timeout
    ready = False
    while time.monotonic() < deadline:
        try:
            ready = bool(browser.evaluate(script))
        except RenderError:
            # The evaluation fails while the page is being navigated to.
            ready = False
        if ready:
            break
        time.sleep(0.2)

    if ready:
        log(f"The presentation is ready after {time.monotonic() - started:.1f} s")
    else:
        log(f"Warning: the presentation was not ready in {timeout} s, rendering it anyway. "
            "Is it a reveal.js presentation, and does it load its resources?")


def print_to_pdf(url: str, output: Path, browser_binary: str, profile: str, settings: PrintSettings) -> None:
    """Load the presentation in the browser and write its print view into the PDF."""
    timeout, wait, fragments = settings.timeout, settings.wait, settings.fragments
    started = time.monotonic()
    browser = Browser(browser_binary, profile, timeout)
    try:
        browser.call("Page.enable")
        browser.call("Runtime.enable")
        browser.call("Page.addScriptToEvaluateOnNewDocument", source=INIT_SCRIPT)
        browser.call("Page.navigate", url=url)
        wait_until_ready(browser, READY_SCRIPT, timeout, started)

        if fragments == "none":
            browser.evaluate(HIDE_FRAGMENTS_SCRIPT)
        if wait:
            time.sleep(wait / 1000)

        pages = browser.evaluate(PAGE_COUNT_SCRIPT) or 0
        if pages:
            log(f"Printing {pages} slides...")

        # The page size is set by reveal.js with an @page rule based on the size of the slides.
        result = browser.call(
            "Page.printToPDF", printBackground=True, preferCSSPageSize=True,
            marginTop=0, marginBottom=0, marginLeft=0, marginRight=0,
        )
        pdf = base64.b64decode(result["data"])
    finally:
        browser.close()

    if not pdf.startswith(b"%PDF"):
        raise RenderError("the browser did not return a PDF")
    output.write_bytes(pdf)
    log(f"Wrote {len(pdf) / 1e6:.1f} MB to {output} in {time.monotonic() - started:.1f} s")


def capture_slides(browser: Browser, settings: PrintSettings, image_dir: Path) -> list[Path]:
    """Take a screenshot of each slide, or of each fragment step, and return the image files."""
    image_format = "png" if settings.jpeg_quality is None else "jpeg"
    screenshot_options: dict[str, Any] = {"format": image_format}
    if settings.jpeg_quality is not None:
        screenshot_options["quality"] = settings.jpeg_quality

    slides = browser.evaluate(SLIDE_INDICES_SCRIPT) or []
    log(f"Capturing {len(slides)} slides...")
    images = []
    for number, (h, v) in enumerate(slides, start=1):
        # The fragments are first hidden, and then shown one step at a time as needed.
        browser.evaluate(f"Reveal.slide({h}, {v}, -1)")
        # The background video keeps playing between the fragment steps, so its wait is counted
        # from the moment it could first be played.
        video_ready_at: float | None = None
        while True:
            has_video = browser.evaluate(SLIDE_LOADED_SCRIPT, await_promise=True)
            if has_video and video_ready_at is None:
                video_ready_at = time.monotonic()
                if settings.video_wait:
                    log(f"Slide {number}/{len(slides)}: waiting {settings.video_wait:g} s for the background video")
            capture = settings.fragments != "all" or not browser.evaluate("Reveal.availableFragments().next")
            if capture:
                remaining = 0.0
                if video_ready_at is not None:
                    remaining = settings.video_wait - (time.monotonic() - video_ready_at)
                time.sleep(max(remaining, SETTLE_TIME))
                data = base64.b64decode(browser.call("Page.captureScreenshot", **screenshot_options)["data"])
                path = image_dir / f"slide-{len(images) + 1:03d}.{image_format}"
                path.write_bytes(data)
                images.append(path)
            if settings.fragments == "none" or not browser.evaluate("Reveal.nextFragment()"):
                break
    return images


def images_to_pdf(browser: Browser, images: list[Path], size: tuple[int, int], work_dir: Path) -> bytes:
    """Print the images into a PDF with one image per page, using the browser."""
    width, height = size
    tags = "\n".join(f'<img src="{image.name}" alt="">' for image in images)
    page = work_dir / "pages.html"
    page.write_text(
        "<!doctype html><html><head><meta charset=\"utf-8\"><style>"
        f"@page {{ size: {width}px {height}px; margin: 0; }} "
        "html, body { margin: 0; padding: 0; } "
        f"img {{ display: block; width: {width}px; height: {height}px; }} "
        "img:not(:last-child) { break-after: page; }"
        f"</style></head><body>{tags}</body></html>"
    )
    browser.call("Page.navigate", url=page.resolve().as_uri())
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        with contextlib.suppress(RenderError):
            if browser.evaluate(
                "document.readyState === 'complete' && [...document.images].every(image => image.complete)"
            ):
                break
        time.sleep(0.2)
    result = browser.call(
        "Page.printToPDF", printBackground=True, preferCSSPageSize=True,
        marginTop=0, marginBottom=0, marginLeft=0, marginRight=0,
    )
    return base64.b64decode(result["data"])


def screenshot_to_pdf(url: str, output: Path, browser_binary: str, profile: str, settings: PrintSettings) -> None:
    """Load the presentation in the browser, take a screenshot of each slide, and write them into the PDF."""
    started = time.monotonic()
    image_dir = Path(profile, "screenshots")
    image_dir.mkdir()
    browser = Browser(browser_binary, profile, settings.timeout)
    try:
        browser.call("Page.enable")
        browser.call("Runtime.enable")
        browser.call("Page.navigate", url=url)
        wait_until_ready(browser, SCREENSHOT_READY_SCRIPT, settings.timeout, started)

        # The viewport is set to the size of the slides, so that reveal.js does not scale them.
        width, height = browser.evaluate(SLIDE_SIZE_SCRIPT)
        browser.call("Emulation.setDeviceMetricsOverride", width=width, height=height,
                     deviceScaleFactor=1, mobile=False)
        browser.evaluate("Reveal.layout()")
        browser.evaluate(MATHJAX_SCRIPT, await_promise=True)
        if settings.wait:
            time.sleep(settings.wait / 1000)

        images = capture_slides(browser, settings, image_dir)
        if not images:
            raise RenderError("no slides were found in the presentation")
        log(f"Captured {len(images)} pages in {time.monotonic() - started:.1f} s, writing the PDF...")
        browser.call("Emulation.clearDeviceMetricsOverride")
        pdf = images_to_pdf(browser, images, (width, height), image_dir)
    finally:
        browser.close()

    if not pdf.startswith(b"%PDF"):
        raise RenderError("the browser did not return a PDF")
    output.write_bytes(pdf)
    log(f"Wrote {len(pdf) / 1e6:.1f} MB to {output} in {time.monotonic() - started:.1f} s")


def export_pngs(output: Path, png_dir: Path, png_width: int) -> None:
    """Export the pages of the PDF as PNG images with pdftoppm."""
    png_dir.mkdir(parents=True, exist_ok=True)
    for old in png_dir.glob("slide-[0-9]*.png"):
        old.unlink()
    # -scale-to-y -1 keeps the aspect ratio of the slides.
    subprocess.run(
        ["pdftoppm", "-png", "-scale-to-x", str(png_width), "-scale-to-y", "-1",
         str(output), str(png_dir / "slide")],
        check=True,
    )
    count = len(list(png_dir.glob("slide-[0-9]*.png")))
    log(f"Wrote {count} PNG images to {png_dir}")


def main(arguments: list[str]) -> None:
    """Render the presentation given in the command-line arguments."""
    options = parse_arguments(arguments)
    url, name = build_url(options.presentation, options.fragments, options.notes, options.config, options.mode)
    browser_binary = find_browser(options.browser)
    if options.png and not shutil.which("pdftoppm"):
        raise RenderError("pdftoppm (poppler-utils) is required for --png")

    output = Path(options.output or f"render/{name}.pdf")
    png_dir = Path(options.png_dir) if options.png_dir else output.parent
    output.parent.mkdir(parents=True, exist_ok=True)

    log(f"Presentation: {url}")
    log(f"Browser:      {browser_binary}")

    profile = tempfile.mkdtemp(prefix="revealjs-render-")
    try:
        settings = PrintSettings(options.timeout, options.wait, options.fragments,
                                 options.video_wait, options.jpeg_quality)
        if options.mode == "screenshot":
            screenshot_to_pdf(url, output, browser_binary, profile, settings)
        else:
            print_to_pdf(url, output, browser_binary, profile, settings)
    finally:
        if options.keep_temp:
            log(f"Browser profile: {profile}")
        else:
            shutil.rmtree(profile, ignore_errors=True)

    if options.png:
        export_pngs(output, png_dir, options.png_width)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (RenderError, ConnectionError, OSError, subprocess.SubprocessError) as error:
        log(f"Error: {error}")
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)
