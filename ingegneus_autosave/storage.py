"""On-disk layout of recovery files.

    <backups root>/
        20261211-093000-4242/        one folder per GIMP session
            session.json             manifest: which file belongs to which image
            session.lock             held by the live daemon for its lifetime
            id3-cat-20261211-094500.xcf
            id3-cat-20261211-095000.xcf

A session folder whose lock is free belongs to a GIMP that is no longer
running. If it still contains backups, that GIMP ended while those images had
unsaved changes: those are the files offered for recovery.

Only folders whose name matches the session pattern *and* that contain a
manifest are ever deleted, so pointing the backup folder at a directory with
other content is safe.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .fsutil import atomic_write_text, fsync_file, unlink_quietly
from .lock import FileLock, is_locked

MANIFEST = "session.json"
LOCK = "session.lock"
MANIFEST_VERSION = 1
TMP_PREFIX = ".tmp-"
# "<date>-<time>-<pid>", plus "-c<image id>" for the folder an image's backups
# are moved to when it is closed with unsaved changes (see Session.detach).
SESSION_RE = re.compile(r"^\d{8}-\d{6}-\d+(-c\d+)?$")


def make_session_id(now: float, pid: int) -> str:
    return time.strftime("%Y%m%d-%H%M%S", time.localtime(now)) + f"-{pid}"


def slugify(name: str, max_len: int = 60) -> str:
    """Turn a GIMP image name ("photo.jpg", "[Untitled]") into a safe file stem."""
    stem = name.strip().strip("[]")
    stem = os.path.splitext(stem)[0] if "." in stem[1:] else stem
    slug = re.sub(r"[^\w.-]+", "_", stem).strip("._-")
    return slug[:max_len] or "image"


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts).isoformat(timespec="seconds")


class SessionLockedError(RuntimeError):
    pass


class Session:
    """The current GIMP session's backups. Owned by the daemon only."""

    def __init__(self, root: Path, session_id: str, clock=time.time) -> None:
        self.root = Path(root)
        self.id = session_id
        self.dir = self.root / session_id
        self._clock = clock
        self._lock = FileLock(self.dir / LOCK)
        self._images: dict[str, dict] = {}
        self._started = clock()

    @classmethod
    def create(cls, root: Path, clock=time.time, pid: int | None = None) -> "Session":
        session = cls(root, make_session_id(clock(), pid or os.getpid()), clock)
        session.open()
        return session

    def open(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        if not self._lock.acquire():
            raise SessionLockedError(f"session {self.dir} is in use")
        self._write_manifest()

    def close(self) -> None:
        self._lock.release()

    # -- backups -----------------------------------------------------------

    def backup_paths(self, image_id: int, name: str) -> tuple[Path, Path]:
        """Return (temporary path to write to, final path) for a new backup.

        Both end in ``.xcf`` because GIMP picks the file format by extension.
        """
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(self._clock()))
        base = f"id{image_id}-{slugify(name)}-{stamp}"
        final = self.dir / f"{base}.xcf"
        n = 1
        while final.exists():
            final = self.dir / f"{base}-{n}.xcf"
            n += 1
        return self.dir / f"{TMP_PREFIX}{final.name}", final

    def commit(
        self,
        image_id: int,
        name: str,
        source: str | None,
        tmp: Path,
        final: Path,
        keep: int,
    ) -> list[Path]:
        """Move a fully written backup into place, rotate old copies.

        Returns the paths of the copies that were rotated out.
        """
        fsync_file(tmp)
        os.replace(tmp, final)
        entry = self._images.setdefault(str(image_id), {"files": []})
        entry.update(name=name, source=source, saved=_iso(self._clock()))
        entry["files"].append(final.name)
        removed = []
        while len(entry["files"]) > max(1, keep):
            old = self.dir / entry["files"].pop(0)
            unlink_quietly(old)
            removed.append(old)
        self._write_manifest()
        return removed

    def discard(self, image_id: int) -> list[Path]:
        """Delete every backup of an image (it was saved or closed)."""
        entry = self._images.pop(str(image_id), None)
        if entry is None:
            return []
        removed = [self.dir / f for f in entry["files"]]
        for path in removed:
            unlink_quietly(path)
        self._write_manifest()
        return removed

    def detach(self, image_id: int) -> Path | None:
        """Keep the backups of an image that was closed with unsaved changes.

        They move to a folder of their own that has no lock, which makes them
        recoverable right away (the live session folder is skipped by
        recovery) and lets them expire like any crash leftover.
        """
        entry = self._images.get(str(image_id))
        if entry is None:
            return None
        target = self.root / f"{self.id}-c{image_id}"
        target.mkdir(parents=True, exist_ok=True)
        kept = dict(entry, closed_unsaved=True, closed=_iso(self._clock()))
        # Manifest first, then files: an interruption leaves files listed in
        # at least one manifest, never orphaned.
        _write_manifest_data(target, {
            "version": MANIFEST_VERSION,
            "session": target.name,
            "started": _iso(self._started),
            "updated": _iso(self._clock()),
            "images": {str(image_id): kept},
        })
        for name in entry["files"]:
            src = self.dir / name
            if src.is_file():
                os.replace(src, target / name)
        del self._images[str(image_id)]
        self._write_manifest()
        return target

    def has_backups(self, image_id: int) -> bool:
        return str(image_id) in self._images

    def _write_manifest(self) -> None:
        data = {
            "version": MANIFEST_VERSION,
            "session": self.id,
            "pid": os.getpid(),
            "started": _iso(self._started),
            "updated": _iso(self._clock()),
            "images": self._images,
        }
        atomic_write_text(self.dir / MANIFEST, json.dumps(data, indent=2) + "\n")


# -- previous sessions -------------------------------------------------------


@dataclass
class Backup:
    """All surviving backups of one image from a previous session."""

    session_dir: Path
    image_key: str
    name: str
    source: str | None
    files: list[Path]  # oldest -> newest, existing files only
    recovered: bool = False
    closed_unsaved: bool = False  # closed by the user, not lost in a crash

    @property
    def latest(self) -> Path:
        return self.files[-1]

    @property
    def latest_mtime(self) -> float:
        try:
            return self.latest.stat().st_mtime
        except OSError:
            return 0.0


def _read_manifest(session_dir: Path) -> dict | None:
    try:
        data = json.loads((session_dir / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("images"), dict):
        return None
    return data


def _write_manifest_data(session_dir: Path, data: dict) -> None:
    atomic_write_text(session_dir / MANIFEST, json.dumps(data, indent=2) + "\n")


def dead_sessions(root: Path, exclude: str | None = None) -> list[Path]:
    """Session folders of GIMP instances that are no longer running."""
    root = Path(root)
    try:
        candidates = sorted(root.iterdir())
    except OSError:
        return []
    return [
        d
        for d in candidates
        if d.is_dir()
        and SESSION_RE.match(d.name)
        and d.name != exclude
        and (d / MANIFEST).is_file()
        and not is_locked(d / LOCK)
    ]


def _is_backup_name(name) -> bool:
    """Manifest entries must be plain file names inside the session folder,
    so a damaged manifest can never point deletion at other files."""
    return (
        isinstance(name, str)
        and name == Path(name).name
        and not name.startswith(".")
        and name.endswith(".xcf")
    )


def _backups_in(session_dir: Path, data: dict) -> list[Backup]:
    found = []
    for key, entry in data["images"].items():
        if not isinstance(entry, dict):
            continue
        files = [
            session_dir / f
            for f in entry.get("files", [])
            if _is_backup_name(f) and (session_dir / f).is_file()
        ]
        if files:
            found.append(
                Backup(
                    session_dir=session_dir,
                    image_key=key,
                    name=str(entry.get("name") or "image"),
                    source=entry.get("source") or None,
                    files=files,
                    recovered=bool(entry.get("recovered")),
                    closed_unsaved=bool(entry.get("closed_unsaved")),
                )
            )
    return found


def find_leftovers(root: Path, exclude: str | None = None) -> list[Backup]:
    """Backups left by previous sessions, newest first."""
    found = []
    for session_dir in dead_sessions(root, exclude):
        data = _read_manifest(session_dir)
        if data is not None:
            found.extend(_backups_in(session_dir, data))
    found.sort(key=lambda b: b.latest_mtime, reverse=True)
    return found


def copy_for_recovery(backup: Backup, fallback_dir: Path, now: float) -> Path:
    """Copy a backup to where the user can keep it, and return the copy.

    Opening the backup itself would make File ▸ Save write into the backups
    folder, which is cleaned up automatically. The copy goes next to the
    original file when that folder is writable, else to ``fallback_dir``, as
    ``<name>-recovered-<date>.xcf``; it never overwrites anything.
    """
    stem = slugify(backup.name)
    folders = []
    if backup.source:
        src = Path(backup.source)
        stem = src.stem or stem
        if src.parent.is_dir() and os.access(src.parent, os.W_OK):
            folders.append(src.parent)
    folders.append(Path(fallback_dir))

    stamp = time.strftime("%Y%m%d-%H%M", time.localtime(now))
    error: OSError | None = None
    for folder in folders:
        target = folder / f"{stem}-recovered-{stamp}.xcf"
        n = 1
        while target.exists():
            target = folder / f"{stem}-recovered-{stamp}-{n}.xcf"
            n += 1
        try:
            folder.mkdir(parents=True, exist_ok=True)
            with open(backup.latest, "rb") as src_fh:
                with open(target, "xb") as dst_fh:  # "x": never overwrite
                    try:
                        shutil.copyfileobj(src_fh, dst_fh)
                    except OSError:
                        dst_fh.close()
                        unlink_quietly(target)  # don't leave a partial copy
                        raise
            return target
        except OSError as exc:
            error = exc
    assert error is not None
    raise error


def find_leftovers_in(roots: list[Path], exclude: str | None = None) -> list[Backup]:
    """find_leftovers over several backup folders, newest first."""
    found = [b for root in roots for b in find_leftovers(root, exclude)]
    found.sort(key=lambda b: b.latest_mtime, reverse=True)
    return found


def remember_root(registry: Path, root: Path) -> None:
    """Record a backup folder, so leftovers there are still found and pruned
    after the user switches to another folder."""
    roots = _read_roots(registry)
    if str(root) not in roots:
        roots.append(str(root))
        atomic_write_text(Path(registry), json.dumps(roots, indent=2) + "\n")


def known_roots(registry: Path, current: Path, default: Path) -> list[Path]:
    """Current folder first, then the default and every remembered one."""
    result: list[Path] = []
    for candidate in [str(current), str(default), *_read_roots(registry)]:
        path = Path(candidate)
        if path not in result and (path == Path(current) or path.is_dir()):
            result.append(path)
    return result


def _read_roots(registry: Path) -> list[str]:
    try:
        data = json.loads(Path(registry).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [r for r in data if isinstance(r, str) and Path(r).is_absolute()]


def mark_recovered(backup: Backup) -> None:
    data = _read_manifest(backup.session_dir)
    if data is None or backup.image_key not in data["images"]:
        return
    data["images"][backup.image_key]["recovered"] = True
    _write_manifest_data(backup.session_dir, data)
    backup.recovered = True


def delete_backup(backup: Backup) -> None:
    for path in backup.files:
        unlink_quietly(path)
    data = _read_manifest(backup.session_dir)
    if data is None:
        return
    data["images"].pop(backup.image_key, None)
    if _backups_in(backup.session_dir, data):
        _write_manifest_data(backup.session_dir, data)
    else:
        _remove_session(backup.session_dir)


def _remove_session(session_dir: Path) -> bool:
    """Delete a session folder. Refuses anything that is not one of ours."""
    if not SESSION_RE.match(session_dir.name) or not (session_dir / MANIFEST).exists():
        return False
    ok = True
    for child in session_dir.iterdir():
        if child.is_dir():
            ok = False  # we never create subfolders; leave unknown content alone
        elif not unlink_quietly(child):
            ok = False
    if ok:
        try:
            session_dir.rmdir()
        except OSError:
            ok = False
    return ok


def prune(root: Path, max_age_days: int, now: float, exclude: str | None = None) -> int:
    """Remove dead sessions that hold no backups or are older than the limit.

    Returns the number of session folders removed.
    """
    removed = 0
    max_age = max_age_days * 86400
    for session_dir in dead_sessions(root, exclude):
        for stray in session_dir.glob(TMP_PREFIX + "*"):
            unlink_quietly(stray)  # half-written backup from a crash mid-save
        data = _read_manifest(session_dir)
        if data is None:
            try:
                newest = (session_dir / MANIFEST).stat().st_mtime
            except OSError:
                continue
            expired = now - newest > max_age
        else:
            backups = _backups_in(session_dir, data)
            newest = max((b.latest_mtime for b in backups), default=0.0)
            expired = not backups or now - newest > max_age
        if expired and _remove_session(session_dir):
            removed += 1
    return removed
