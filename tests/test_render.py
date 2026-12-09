"""Unit tests for the pure helper functions of render.py."""

import argparse
from pathlib import Path

import pytest

import render


def test_positive_int_accepts_minimum() -> None:
    """Values at or above the minimum are parsed as integers."""
    parse = render.positive_int(1)
    assert parse("1") == 1
    assert parse("42") == 42


@pytest.mark.parametrize("text", ["0", "-3", "abc", "1.5"])
def test_positive_int_rejects_invalid(text: str) -> None:
    """Values below the minimum and non-integers are rejected."""
    with pytest.raises(argparse.ArgumentTypeError):
        render.positive_int(1)(text)


def test_config_option() -> None:
    """Config overrides must be of the form KEY=VALUE."""
    assert render.config_option("slideNumber=false") == "slideNumber=false"
    with pytest.raises(argparse.ArgumentTypeError):
        render.config_option("slideNumber")


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        (["--notes", "deck.html"], ["--notes=inline", "deck.html"]),
        (["-n", "separate-page", "deck.html"], ["--notes", "separate-page", "deck.html"]),
        (["deck.html", "--notes"], ["deck.html", "--notes=inline"]),
        (["deck.html"], ["deck.html"]),
    ],
)
def test_normalize_notes(arguments: list[str], expected: list[str]) -> None:
    """The mode of --notes is optional."""
    assert render.normalize_notes(arguments) == expected


def test_parse_arguments_defaults() -> None:
    """The defaults are applied when no options are given."""
    options = render.parse_arguments(["deck.html"])
    assert options.presentation == "deck.html"
    assert options.fragments == "all"
    assert options.notes is None
    assert options.png is False
    assert options.png_width == 1920


def test_parse_arguments_png_options_imply_png() -> None:
    """The PNG options enable the PNG export."""
    options = render.parse_arguments(["--png-width", "800", "--notes", "deck.html"])
    assert options.png is True
    assert options.png_width == 800
    assert options.notes == "inline"


def test_build_url_remote() -> None:
    """A URL gets the print view query appended to it."""
    url, name = render.build_url("https://example.com/talk/sewm.html?x=1", "steps", "inline", ["slideNumber=false"])
    assert url == (
        "https://example.com/talk/sewm.html?x=1"
        "&print-pdf&pdfSeparateFragments=true&showNotes=inline&slideNumber=false"
    )
    assert name == "sewm"


def test_build_url_local_file(tmp_path: Path) -> None:
    """A local file is converted to a file:// URL."""
    deck = tmp_path / "deck.html"
    deck.write_text("<html></html>")
    url, name = render.build_url(str(deck), "all", None, [])
    assert url == f"{deck.resolve().as_uri()}?print-pdf&pdfSeparateFragments=false"
    assert name == "deck"


def test_build_url_errors(tmp_path: Path) -> None:
    """Missing files and URLs with a hash are rejected."""
    with pytest.raises(render.RenderError):
        render.build_url(str(tmp_path / "missing.html"), "all", None, [])
    with pytest.raises(render.RenderError):
        render.build_url("https://example.com/deck.html#/2", "all", None, [])


def test_find_browser(monkeypatch: pytest.MonkeyPatch) -> None:
    """The first available browser is found, and a missing one is reported."""
    available = {"google-chrome"}
    monkeypatch.setattr(render.shutil, "which", lambda name: f"/usr/bin/{name}" if name in available else None)
    assert render.find_browser(None) == "google-chrome"
    assert render.find_browser("google-chrome") == "google-chrome"
    with pytest.raises(render.RenderError):
        render.find_browser("firefox")
    available.clear()
    with pytest.raises(render.RenderError):
        render.find_browser(None)


@pytest.mark.parametrize(("text", "expected"), [("0", 0.0), ("5", 5.0), ("2.5", 2.5)])
def test_non_negative_float(text: str, expected: float) -> None:
    """Non-negative numbers are parsed as floats."""
    assert render.non_negative_float(text) == expected


@pytest.mark.parametrize("text", ["-1", "abc", "nan"])
def test_non_negative_float_rejects_invalid(text: str) -> None:
    """Negative numbers, NaN and non-numbers are rejected."""
    with pytest.raises(argparse.ArgumentTypeError):
        render.non_negative_float(text)


def test_parse_arguments_screenshot_mode() -> None:
    """The screenshot mode has its own options with defaults."""
    options = render.parse_arguments(["deck.html"])
    assert options.mode == "print"
    assert options.video_wait == 5.0
    assert options.jpeg_quality is None
    options = render.parse_arguments(["--mode", "screenshot", "--video-wait", "3", "--jpeg-quality", "90", "deck.html"])
    assert options.mode == "screenshot"
    assert options.video_wait == 3.0
    assert options.jpeg_quality == 90


@pytest.mark.parametrize(
    "arguments",
    [
        ["--mode", "screenshot", "--notes", "separate-page", "deck.html"],
        ["--jpeg-quality", "101", "deck.html"],
        ["--mode", "pdf", "deck.html"],
    ],
)
def test_parse_arguments_screenshot_mode_errors(arguments: list[str]) -> None:
    """Unsupported combinations and invalid values are rejected."""
    with pytest.raises(SystemExit):
        render.parse_arguments(arguments)


def test_build_url_screenshot_mode() -> None:
    """The screenshot mode uses the normal view without the controls and the transitions."""
    url, name = render.build_url("https://example.com/deck.html", "all", "inline", ["controls=true"], "screenshot")
    assert url == (
        "https://example.com/deck.html?controls=false&progress=false&transition=none"
        "&backgroundTransition=none&showNotes=true&controls=true"
    )
    assert name == "deck"
