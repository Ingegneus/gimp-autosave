"""The background daemon: a PERSISTENT procedure GIMP starts at launch.

It runs a GLib main loop for GIMP's lifetime and backs up dirty images on a
timer. All libgimp calls happen on this one thread (libgimp is not
thread-safe). When GIMP quits it tells the plug-in to exit, and the OS
releases the session lock.
"""

from __future__ import annotations

import logging
import time

import gi

gi.require_version("Gimp", "3.0")
from gi.repository import Gimp, Gio, GLib  # noqa: E402

from . import config as config_mod  # noqa: E402
from . import gimp_env, logsetup, storage  # noqa: E402
from .fsutil import unlink_quietly  # noqa: E402
from .planner import ImageState, Planner  # noqa: E402

TICK_SECONDS = 30
STARTUP_DELAY_SECONDS = 5  # let GIMP finish starting before we talk to it

log = logging.getLogger(logsetup.LOGGER_NAME)


class AutosaveDaemon:
    def __init__(self) -> None:
        self.config_path = gimp_env.config_path()
        self.cfg = config_mod.load(self.config_path)
        self._cfg_stamp = self._config_stamp()
        self.root = self.cfg.backups_root(gimp_env.profile_root())
        self.session: storage.Session | None = None
        self.planner = Planner(slack_s=TICK_SECONDS / 2)
        self._failure_notified: set[int] = set()  # image ids, once per failure streak

    # -- lifecycle -----------------------------------------------------------

    def start(self) -> None:
        GLib.timeout_add_seconds(STARTUP_DELAY_SECONDS, self._on_startup)

    def _on_startup(self) -> bool:
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            self.session = storage.Session.create(self.root)
        except Exception:
            log.exception("cannot create session in %s; autosave disabled", self.root)
            Gimp.message(
                f"Autosave: cannot write to {self.root}.\n"
                "Autosave is disabled for this session; see autosave.log."
            )
            return GLib.SOURCE_REMOVE
        log.info("session %s started (backups in %s)", self.session.id, self.root)

        try:
            pruned = storage.prune(
                self.root, self.cfg.max_age_days, time.time(), exclude=self.session.id
            )
            if pruned:
                log.info("pruned %d old session folder(s)", pruned)
            self._notify_leftovers()
        except Exception:
            log.exception("startup housekeeping failed")

        GLib.timeout_add_seconds(TICK_SECONDS, self._on_tick)
        return GLib.SOURCE_REMOVE

    def _notify_leftovers(self) -> None:
        if not self.cfg.notify_on_startup:
            return
        pending = [
            b for b in storage.find_leftovers(self.root, exclude=self.session.id)
            if not b.recovered
        ]
        if not pending:
            return
        names = ", ".join(sorted({b.name for b in pending})[:5])
        log.info("found %d recoverable image(s) from a previous session", len(pending))
        Gimp.message(
            f"Autosave found {len(pending)} image(s) with unsaved changes from a "
            f"previous GIMP session ({names}).\n\n"
            "Use File ▸ Recover Autosaved Images… to open them."
        )

    # -- timer ---------------------------------------------------------------

    def _on_tick(self) -> bool:
        try:
            self._reload_config_if_changed()
            # Even when disabled, keep cleaning up backups of saved/closed images.
            self._run_backups(take_new=self.cfg.enabled)
        except Exception:
            log.exception("tick failed")
        return GLib.SOURCE_CONTINUE

    def _config_stamp(self) -> tuple[int, int] | None:
        try:
            st = self.config_path.stat()
        except OSError:
            return None
        return st.st_mtime_ns, st.st_size

    def _reload_config_if_changed(self) -> None:
        stamp = self._config_stamp()
        if stamp == self._cfg_stamp:
            return
        self._cfg_stamp = stamp
        new = config_mod.load(self.config_path)
        if new.backups_root(gimp_env.profile_root()) != self.root:
            log.info("backup folder changed; it takes effect after restarting GIMP")
        self.cfg = new
        log.info("settings reloaded: %s", new)

    def _run_backups(self, take_new: bool) -> None:
        images = {img.get_id(): img for img in Gimp.get_images()}
        states = [
            ImageState(
                image_id=image_id,
                dirty=img.is_dirty(),
                name=img.get_name() or "image",
                source=gimp_env.image_source(img),
            )
            for image_id, img in images.items()
        ]
        now = time.monotonic()  # immune to wall-clock jumps
        interval = self.cfg.interval_minutes * 60 if take_new else float("inf")
        plan = self.planner.plan(states, now, interval)

        for image_id in plan.discard:
            removed = self.session.discard(image_id)
            if removed:
                log.info("image %d saved or closed; removed %d backup(s)", image_id, len(removed))

        for state in plan.save:
            ok = self._backup(images[state.image_id], state)
            self.planner.record(state.image_id, now, ok)

    def _backup(self, image, state: ImageState) -> bool:
        tmp, final = self.session.backup_paths(state.image_id, state.name)
        started = time.monotonic()
        dup = None
        try:
            # Save a duplicate so the user's image keeps its file name and
            # dirty flag; saving the original could mark it clean.
            dup = image.duplicate()
            ok = Gimp.file_save(
                Gimp.RunMode.NONINTERACTIVE, dup, Gio.File.new_for_path(str(tmp)), None
            )
            if not ok or not tmp.is_file():
                raise RuntimeError("gimp-file-save reported failure")
            self.session.commit(
                state.image_id, state.name, state.source, tmp, final, self.cfg.keep_copies
            )
        except Exception:
            log.exception("backup of %r (id %d) failed", state.name, state.image_id)
            unlink_quietly(tmp)
            if state.image_id not in self._failure_notified:
                self._failure_notified.add(state.image_id)
                Gimp.message(
                    f"Autosave could not back up “{state.name}”.\n"
                    f"Details are in {gimp_env.log_path()}"
                )
            return False
        finally:
            if dup is not None:
                try:
                    dup.delete()
                except Exception:
                    log.exception("could not delete temporary duplicate")
        self._failure_notified.discard(state.image_id)
        log.info(
            "backed up %r (id %d) -> %s in %.1fs",
            state.name, state.image_id, final.name, time.monotonic() - started,
        )
        return True


def run(procedure, config, run_data):
    """Run function of the PERSISTENT daemon procedure."""
    logsetup.setup(gimp_env.log_path())
    # Must come first: GIMP's startup blocks until a persistent procedure
    # reports ready, so nothing slow may happen before this call.
    procedure.persistent_ready()
    procedure.get_plug_in().persistent_enable()
    log.info("daemon started (GIMP %s)", Gimp.version())

    AutosaveDaemon().start()
    GLib.MainLoop().run()
    return procedure.new_return_values(Gimp.PDBStatusType.SUCCESS, GLib.Error())
