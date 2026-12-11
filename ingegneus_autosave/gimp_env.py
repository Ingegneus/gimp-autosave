"""Paths inside the user's GIMP profile, and small GIMP helpers."""

from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("Gimp", "3.0")
from gi.repository import Gimp  # noqa: E402

from . import PLUG_IN_BINARY  # noqa: E402


def profile_root() -> Path:
    """<GIMP profile>/ingegneus-autosave, e.g. ~/.config/GIMP/3.2/ingegneus-autosave."""
    return Path(Gimp.directory()) / PLUG_IN_BINARY


def config_path() -> Path:
    return profile_root() / "config.json"


def log_path() -> Path:
    return profile_root() / "autosave.log"


def image_source(image) -> str | None:
    """Path of the file the image came from (XCF or imported), if any."""
    for getter in ("get_file", "get_imported_file"):
        fn = getattr(image, getter, None)
        if fn is None:
            continue
        try:
            gfile = fn()
        except Exception:
            continue
        if gfile is not None and gfile.get_path():
            return gfile.get_path()
    return None
