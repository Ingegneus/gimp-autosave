"""Ingegneus Autosave: periodic recovery copies of unsaved GIMP images.

Modules that do not import ``gi`` (config, fsutil, lock, planner, storage,
logsetup) are pure Python and unit-tested outside GIMP. The GIMP glue lives in
``gimp_env``, ``daemon``, ``settings_ui`` and ``recover_ui``.
"""

__version__ = "0.1.0"

PLUG_IN_BINARY = "ingegneus-autosave"
PROC_DAEMON = "ingegneus-autosave-daemon"
PROC_SETTINGS = "ingegneus-autosave-settings"
PROC_RECOVER = "ingegneus-autosave-recover"
