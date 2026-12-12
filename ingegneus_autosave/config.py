"""User settings, stored as JSON so the daemon and the settings dialog
(which run in separate processes) can share them."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path

from .fsutil import atomic_write_text

# field name -> (min, max)
LIMITS = {
    "interval_minutes": (1, 240),
    "keep_copies": (1, 50),
    "max_age_days": (1, 365),
}


@dataclass(frozen=True)
class Config:
    enabled: bool = True
    interval_minutes: int = 5
    keep_copies: int = 3
    max_age_days: int = 7
    backup_dir: str = ""  # empty -> default folder inside the GIMP profile
    notify_on_startup: bool = True
    skip_unchanged: bool = True

    def normalized(self) -> "Config":
        """Return a copy with every field coerced to its type and in range.

        A field that cannot be coerced falls back to its default.
        """
        defaults = Config()
        values = {}
        for f in fields(self):
            raw = getattr(self, f.name)
            default = getattr(defaults, f.name)
            values[f.name] = _coerce(raw, default)
            if f.name in LIMITS:
                lo, hi = LIMITS[f.name]
                values[f.name] = min(hi, max(lo, values[f.name]))
        values["backup_dir"] = values["backup_dir"].strip()
        return replace(self, **values)

    def backups_root(self, profile_root: Path) -> Path:
        if self.backup_dir:
            custom = Path(self.backup_dir).expanduser()
            if custom.is_absolute():  # relative would depend on GIMP's cwd
                return custom
        return Path(profile_root) / "backups"


def _coerce(raw, default):
    if isinstance(default, bool):
        if isinstance(raw, bool):
            return raw
        if isinstance(raw, str) and raw.lower() in ("true", "false"):
            return raw.lower() == "true"
        return default
    if isinstance(default, int):
        if isinstance(raw, bool):
            return default
        try:
            return int(raw)
        except (TypeError, ValueError):
            return default
    if isinstance(default, str):
        return raw if isinstance(raw, str) else default
    return default


def from_dict(data) -> Config:
    if not isinstance(data, dict):
        return Config()
    known = {f.name for f in fields(Config)}
    return Config(**{k: v for k, v in data.items() if k in known}).normalized()


def load(path: Path) -> Config:
    """Read settings; a missing or broken file yields defaults, never an error."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return Config()
    try:
        return from_dict(json.loads(text))
    except ValueError:
        return Config()


def save(cfg: Config, path: Path) -> None:
    atomic_write_text(Path(path), json.dumps(asdict(cfg.normalized()), indent=2) + "\n")
