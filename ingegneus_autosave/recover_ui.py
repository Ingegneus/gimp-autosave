"""File ▸ Recover Autosaved Images…

Lists backups left by GIMP sessions that ended with unsaved changes, and
opens or deletes the selected ones.
"""

from __future__ import annotations

import time
from pathlib import Path

import gi

gi.require_version("Gimp", "3.0")
from gi.repository import Gimp, Gio, GLib, GObject  # noqa: E402

from . import PLUG_IN_BINARY  # noqa: E402
from . import config as config_mod  # noqa: E402
from . import gimp_env, storage  # noqa: E402

RESPONSE_DELETE = 1


def add_arguments(procedure) -> None:
    procedure.add_enum_argument(
        "run-mode", "Run mode", "The run mode",
        Gimp.RunMode, Gimp.RunMode.INTERACTIVE, GObject.ParamFlags.READWRITE,
    )


def _fallback_dir() -> Path:
    pictures = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES)
    return Path(pictures or GLib.get_home_dir())


def _open(backup: storage.Backup) -> Path:
    """Copy the latest backup out of the backups folder and open the copy.

    Returns the copy's path; raises on failure (leaving no copy behind).
    """
    copy = storage.copy_for_recovery(backup, _fallback_dir(), time.time())
    try:
        image = Gimp.file_load(Gimp.RunMode.NONINTERACTIVE, Gio.File.new_for_path(str(copy)))
        if image is None:
            raise RuntimeError(f"GIMP could not load {copy}")
    except Exception:
        copy.unlink(missing_ok=True)
        raise
    Gimp.Display.new(image)
    storage.mark_recovered(backup)
    return copy


def _open_all(backups: list[storage.Backup]) -> tuple[list[Path], list[str]]:
    opened, failed = [], []
    for b in backups:
        try:
            opened.append(_open(b))
        except Exception:
            failed.append(b.name)
    return opened, failed


def _report(opened: list[Path], failed: list[str]) -> None:
    lines = []
    if opened:
        lines.append("Recovered images were saved as:")
        lines += [f"  {p}" for p in opened]
    if failed:
        lines.append("Could not open the backup of: " + ", ".join(failed))
    if lines:
        Gimp.message("\n".join(lines))


def _describe(b: storage.Backup) -> tuple[str, str, str]:
    name = b.name
    if b.closed_unsaved:
        name += "  (closed without saving)"
    if b.recovered:
        name += "  (opened before)"
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(b.latest_mtime))
    return name, when, b.source or "(never saved)"


def _dialog(backups: list[storage.Backup]) -> list[storage.Backup]:
    """Run the dialog. Returns the backups the user chose to open."""
    gi.require_version("GimpUi", "3.0")
    gi.require_version("Gtk", "3.0")
    from gi.repository import GimpUi, Gtk

    GimpUi.init(PLUG_IN_BINARY)
    dialog = GimpUi.Dialog(title="Recover Autosaved Images", role=PLUG_IN_BINARY)
    dialog.add_button("_Close", Gtk.ResponseType.CLOSE)
    dialog.add_button("_Delete Selected", RESPONSE_DELETE)
    dialog.add_button("_Open Selected", Gtk.ResponseType.OK)
    dialog.set_default_response(Gtk.ResponseType.OK)
    dialog.set_default_size(720, 340)

    box = dialog.get_content_area()
    box.set_spacing(8)
    label = Gtk.Label(
        label="These images had unsaved changes when they were closed or GIMP ended.\n"
        "Each opened image is first copied next to its original file (or into your\n"
        "Pictures folder) as <name>-recovered-<date>.xcf, so it is safe to save.",
        xalign=0,
    )
    label.set_margin_start(12)
    label.set_margin_top(12)
    box.pack_start(label, False, False, 0)

    store = Gtk.ListStore(bool, str, str, str, int)

    def refill():
        store.clear()
        for i, b in enumerate(backups):
            store.append([not b.recovered, *_describe(b), i])

    view = Gtk.TreeView(model=store)
    toggle = Gtk.CellRendererToggle()

    def on_toggled(_renderer, path):
        store[path][0] = not store[path][0]

    toggle.connect("toggled", on_toggled)
    view.append_column(Gtk.TreeViewColumn("", toggle, active=0))
    for col, title in enumerate(["Image", "Last backup", "Original file"], start=1):
        view.append_column(Gtk.TreeViewColumn(title, Gtk.CellRendererText(), text=col))

    scrolled = Gtk.ScrolledWindow()
    scrolled.set_vexpand(True)
    scrolled.set_margin_start(12)
    scrolled.set_margin_end(12)
    scrolled.add(view)
    box.pack_start(scrolled, True, True, 0)

    refill()
    dialog.show_all()
    to_open: list[storage.Backup] = []
    while True:
        response = dialog.run()
        selected = [backups[row[4]] for row in store if row[0]]
        if response == Gtk.ResponseType.OK:
            to_open = selected
            break
        if response == RESPONSE_DELETE and selected:
            confirm = Gtk.MessageDialog(
                transient_for=dialog, modal=True,
                message_type=Gtk.MessageType.WARNING, buttons=Gtk.ButtonsType.OK_CANCEL,
                text=f"Permanently delete the backups of {len(selected)} image(s)?",
            )
            agreed = confirm.run() == Gtk.ResponseType.OK
            confirm.destroy()
            if agreed:
                for b in selected:
                    storage.delete_backup(b)
                    backups.remove(b)
                if not backups:
                    break
                refill()
            continue
        if response != RESPONSE_DELETE:
            break
    dialog.destroy()
    return to_open


def run(procedure, config, run_data):
    cfg = config_mod.load(gimp_env.config_path())
    roots = gimp_env.backup_roots(cfg)
    backups = storage.find_leftovers_in(roots)

    if config.get_property("run-mode") != Gimp.RunMode.INTERACTIVE:
        # Non-interactive: open everything not yet recovered.
        _, failed = _open_all([b for b in backups if not b.recovered])
        Gimp.displays_flush()
        if failed:
            return procedure.new_return_values(
                Gimp.PDBStatusType.EXECUTION_ERROR,
                GLib.Error("Could not open the backup of: " + ", ".join(failed)),
            )
        return procedure.new_return_values(Gimp.PDBStatusType.SUCCESS, GLib.Error())

    if not backups:
        where = "\n".join(str(r) for r in roots)
        Gimp.message(f"There are no autosaved images to recover.\n(Looked in:\n{where})")
        return procedure.new_return_values(Gimp.PDBStatusType.SUCCESS, GLib.Error())

    opened, failed = _open_all(_dialog(backups))
    Gimp.displays_flush()
    _report(opened, failed)
    return procedure.new_return_values(Gimp.PDBStatusType.SUCCESS, GLib.Error())
