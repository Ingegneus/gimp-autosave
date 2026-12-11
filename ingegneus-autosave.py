#!/usr/bin/env python3
# Ingegneus Autosave -- periodic recovery copies of unsaved GIMP images.
# SPDX-License-Identifier: GPL-3.0-or-later
#
# This file only registers procedures; the work is in ingegneus_autosave/.
# Modules are imported lazily so the background daemon does not load GTK.

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gi  # noqa: E402

gi.require_version("Gimp", "3.0")
from gi.repository import Gimp  # noqa: E402

from ingegneus_autosave import (  # noqa: E402
    PROC_DAEMON,
    PROC_RECOVER,
    PROC_SETTINGS,
    __version__,
)

AUTHOR = "Ingegneus"
YEAR = "2026"


def _run_daemon(procedure, config, run_data):
    from ingegneus_autosave import daemon

    return daemon.run(procedure, config, run_data)


def _run_settings(procedure, config, run_data):
    from ingegneus_autosave import settings_ui

    return settings_ui.run(procedure, config, run_data)


def _run_recover(procedure, config, run_data):
    from ingegneus_autosave import recover_ui

    return recover_ui.run(procedure, config, run_data)


class IngegneusAutosave(Gimp.PlugIn):
    def do_set_i18n(self, name):
        return False

    def do_query_procedures(self):
        return [PROC_DAEMON, PROC_SETTINGS, PROC_RECOVER]

    def do_create_procedure(self, name):
        if name == PROC_DAEMON:
            # PERSISTENT with no arguments = started automatically by GIMP
            # at every launch. Do not add arguments or a menu path.
            procedure = Gimp.Procedure.new(
                self, name, Gimp.PDBProcType.PERSISTENT, _run_daemon, None
            )
            procedure.set_documentation(
                "Autosave background service",
                "Periodically writes recovery copies of images with unsaved "
                f"changes. Started automatically by GIMP. Version {__version__}.",
                name,
            )
        elif name == PROC_SETTINGS:
            from ingegneus_autosave import settings_ui

            procedure = Gimp.Procedure.new(
                self, name, Gimp.PDBProcType.PLUGIN, _run_settings, None
            )
            settings_ui.add_arguments(procedure)
            procedure.set_menu_label("Autosave Settings…")
            procedure.add_menu_path("<Image>/Edit")
            procedure.set_documentation(
                "Configure autosave",
                "Interval, number of copies kept and backup folder of the "
                "autosave plug-in.",
                name,
            )
        elif name == PROC_RECOVER:
            from ingegneus_autosave import recover_ui

            procedure = Gimp.Procedure.new(
                self, name, Gimp.PDBProcType.PLUGIN, _run_recover, None
            )
            recover_ui.add_arguments(procedure)
            procedure.set_menu_label("Recover Autosaved Images…")
            procedure.add_menu_path("<Image>/File")
            procedure.set_documentation(
                "Recover autosaved images",
                "Open or delete recovery copies left by a GIMP session that "
                "ended with unsaved changes.",
                name,
            )
        else:
            return None

        procedure.set_attribution(AUTHOR, AUTHOR, YEAR)
        return procedure


Gimp.main(IngegneusAutosave.__gtype__, sys.argv)
