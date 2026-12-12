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


def roots_registry_path() -> Path:
    return profile_root() / "backup-folders.json"


def backup_roots(cfg) -> list[Path]:
    """Every backup folder to search for leftovers, current one first."""
    from . import storage

    default = profile_root() / "backups"
    return storage.known_roots(roots_registry_path(), cfg.backups_root(profile_root()), default)


# -- change detection ---------------------------------------------------------


def _as_bytes(value) -> bytes:
    from gi.repository import GLib

    if isinstance(value, tuple):
        return b"".join(_as_bytes(v) for v in value)
    if isinstance(value, GLib.Bytes):
        return value.get_data() or b""
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    return repr(value).encode()


def image_fingerprint(image, preview_size: int = 128) -> str | None:
    """Digest of an image's structure and small previews of its drawables.

    Returns None if anything cannot be read: callers must treat that as
    "changed". Fast enough to run before every backup.
    """
    import hashlib

    h = hashlib.blake2b(digest_size=16)

    def add(*parts):
        h.update(_as_bytes(parts))

    def add_drawable(d):
        add(d.get_id(), d.get_name(), d.get_visible(), d.get_width(), d.get_height(),
            d.get_offsets())
        for attr in ("get_opacity", "get_mode", "get_lock_alpha"):
            fn = getattr(d, attr, None)
            if fn is not None:
                add(fn())
        add(d.get_thumbnail_data(preview_size, preview_size))

    try:
        add(image.get_width(), image.get_height(), image.get_base_type(),
            image.get_precision())
        stack = list(image.get_layers())
        while stack:
            layer = stack.pop()
            add_drawable(layer)
            mask = layer.get_mask()
            if mask is not None:
                add_drawable(mask)
            if layer.is_group():
                stack.extend(layer.get_children())
        for channel in image.get_channels():
            add_drawable(channel)
        for path in image.get_paths():
            add(path.get_id(), path.get_name(), path.get_visible())
            for stroke in path.get_strokes():
                add(path.stroke_get_points(stroke))
        add(Gimp.Selection.bounds(image))
    except Exception:
        return None
    return h.hexdigest()


# -- saving -------------------------------------------------------------------


def save_xcf_direct(image, path: Path) -> bool:
    """Save ``image`` as XCF through the XCF save procedure itself.

    Unlike File ▸ Save this is not supposed to touch the image's file name or
    dirty flag; the daemon verifies that once per session before relying on it.
    """
    from gi.repository import Gio

    proc = Gimp.get_pdb().lookup_procedure("gimp-xcf-save")
    if proc is None:
        return False
    config = proc.create_config()
    names = {p.name for p in config.list_properties()}
    if not {"image", "file"} <= names:
        return False
    if "run-mode" in names:
        config.set_property("run-mode", Gimp.RunMode.NONINTERACTIVE)
    config.set_property("image", image)
    config.set_property("file", Gio.File.new_for_path(str(path)))
    result = proc.run(config)
    return result.index(0) == Gimp.PDBStatusType.SUCCESS and Path(path).is_file()


def direct_save_is_safe(scratch_dir: Path) -> bool:
    """Probe on a throwaway image whether save_xcf_direct leaves an image
    dirty and without a file name. Any doubt answers False."""
    image = None
    probe = Path(scratch_dir) / ".tmp-probe.xcf"
    try:
        image = Gimp.Image.new(8, 8, Gimp.ImageBaseType.RGB)
        layer = Gimp.Layer.new(image, "probe", 8, 8, Gimp.ImageType.RGBA_IMAGE, 100,
                               Gimp.LayerMode.NORMAL)
        image.insert_layer(layer, None, 0)
        if not image.is_dirty() or image.get_file() is not None:
            return False  # inconclusive
        saved = save_xcf_direct(image, probe)
        return saved and image.is_dirty() and image.get_file() is None
    except Exception:
        return False
    finally:
        probe.unlink(missing_ok=True)
        if image is not None:
            try:
                image.delete()
            except Exception:
                pass
