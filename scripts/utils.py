"""Utilities for scripts."""

from pathlib import Path

REPO_DIR: Path = Path(__file__).parent.parent.resolve()
FIG_DIR = REPO_DIR / "fig"
SVG_DIR = FIG_DIR / "svg"
