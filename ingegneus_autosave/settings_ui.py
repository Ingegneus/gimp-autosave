"""Edit ▸ Autosave Settings…

The procedure's arguments mirror config.json, so the same procedure works
interactively (dialog) and from scripts (non-interactive, values as args).
The daemon notices the changed file within one tick; no restart needed,
except for the backup folder.
"""

from __future__ import annotations

import gi

gi.require_version("Gimp", "3.0")
gi.require_version("GimpUi", "3.0")
from gi.repository import Gimp, Gio, GLib, GObject  # noqa: E402

from . import PLUG_IN_BINARY  # noqa: E402
from . import config as config_mod  # noqa: E402
from . import gimp_env  # noqa: E402

RW = GObject.ParamFlags.READWRITE

# (GObject property name, Config field name)
_INT_ARGS = [
    ("interval-minutes", "interval_minutes", "_Interval (minutes)",
     "Back up an image after it has had unsaved changes for this long"),
    ("keep-copies", "keep_copies", "_Copies to keep per image",
     "Older backups of the same image are deleted"),
    ("max-age-days", "max_age_days", "_Delete leftovers after (days)",
     "Recovery files from crashed sessions are removed after this many days"),
]
_BOOL_ARGS = [
    ("enabled", "enabled", "_Enable autosave", "Periodically back up images with unsaved changes"),
    ("notify-on-startup", "notify_on_startup", "_Notify about recoverable images at startup",
     "Show a message when a previous session left recovery files"),
    ("skip-unchanged", "skip_unchanged", "_Skip images unchanged since their last backup",
     "Saves time on large idle images; a backup is still forced every 6th interval"),
]


def add_arguments(procedure) -> None:
    defaults = config_mod.Config()
    procedure.add_enum_argument(
        "run-mode", "Run mode", "The run mode", Gimp.RunMode, Gimp.RunMode.INTERACTIVE, RW
    )
    for prop, field, nick, blurb in _BOOL_ARGS:
        procedure.add_boolean_argument(prop, nick, blurb, getattr(defaults, field), RW)
    for prop, field, nick, blurb in _INT_ARGS:
        lo, hi = config_mod.LIMITS[field]
        procedure.add_int_argument(prop, nick, blurb, lo, hi, getattr(defaults, field), RW)
    procedure.add_file_argument(
        "backup-dir", "_Backup folder",
        "Where recovery files go (empty: inside the GIMP profile). Applies after restarting GIMP.",
        Gimp.FileChooserAction.SELECT_FOLDER, True, None, RW,
    )


def _push(cfg: config_mod.Config, config) -> None:
    for prop, field, *_ in _BOOL_ARGS + _INT_ARGS:
        config.set_property(prop, getattr(cfg, field))
    config.set_property(
        "backup-dir", Gio.File.new_for_path(cfg.backup_dir) if cfg.backup_dir else None
    )


def _pull(config) -> config_mod.Config:
    values = {field: config.get_property(prop) for prop, field, *_ in _BOOL_ARGS + _INT_ARGS}
    gfile = config.get_property("backup-dir")
    values["backup_dir"] = (gfile.get_path() or "") if gfile is not None else ""
    return config_mod.from_dict(values)


def _open_location(path, parent) -> None:
    from gi.repository import Gio

    target = path if path.exists() else path.parent
    try:
        Gio.AppInfo.launch_default_for_uri(Gio.File.new_for_path(str(target)).get_uri(), None)
    except Exception as exc:
        Gimp.message(f"Could not open {target}: {exc}")


def _add_locations(dialog, cfg: config_mod.Config) -> None:
    """Show where backups and the log are, with buttons to open them."""
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk

    rows = [
        ("Backups", cfg.backups_root(gimp_env.profile_root())),
        ("Log", gimp_env.log_path()),
    ]
    grid = Gtk.Grid(column_spacing=8, row_spacing=4, margin=8)
    for i, (title, path) in enumerate(rows):
        grid.attach(Gtk.Label(label=title, xalign=0), 0, i, 1, 1)
        label = Gtk.Label(label=str(path), xalign=0, selectable=True, hexpand=True)
        label.set_line_wrap(True)
        grid.attach(label, 1, i, 1, 1)
        button = Gtk.Button(label="Open")
        button.connect("clicked", lambda _b, p=path: _open_location(p, dialog))
        grid.attach(button, 2, i, 1, 1)
    frame = Gtk.Frame(label="Files", margin=8)
    frame.add(grid)
    dialog.get_content_area().pack_start(frame, False, False, 0)
    frame.show_all()


def run(procedure, config, run_data):
    path = gimp_env.config_path()
    if config.get_property("run-mode") == Gimp.RunMode.INTERACTIVE:
        from gi.repository import GimpUi

        current = config_mod.load(path)
        _push(current, config)
        GimpUi.init(PLUG_IN_BINARY)
        dialog = GimpUi.ProcedureDialog.new(procedure, config, "Autosave Settings")
        dialog.fill(None)
        _add_locations(dialog, current)
        accepted = dialog.run()
        dialog.destroy()
        if not accepted:
            return procedure.new_return_values(Gimp.PDBStatusType.CANCEL, GLib.Error())

    try:
        config_mod.save(_pull(config), path)
    except OSError as exc:
        return procedure.new_return_values(
            Gimp.PDBStatusType.EXECUTION_ERROR,
            GLib.Error(f"Could not write {path}: {exc}"),
        )
    return procedure.new_return_values(Gimp.PDBStatusType.SUCCESS, GLib.Error())
