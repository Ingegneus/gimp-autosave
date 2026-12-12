"""Skipping backups of images that have not changed since their last backup.

GIMP only reports whether an image is dirty, not whether it changed since we
last saved it. The daemon computes a fingerprint (layer structure plus small
previews of every drawable); if it matches the one from the last backup the
save is skipped. A fingerprint can miss an edit too small to show in a
preview, so a backup is still forced after ``max_skips`` skips in a row.
An unknown fingerprint (None) always means "save".
"""

from __future__ import annotations


class SkipTracker:
    def __init__(self, max_skips: int = 5) -> None:
        self.max_skips = max_skips
        self._saved: dict[int, str] = {}
        self._skips: dict[int, int] = {}

    def should_skip(self, image_id: int, fingerprint: str | None) -> bool:
        if fingerprint is None or self._saved.get(image_id) != fingerprint:
            return False
        skips = self._skips.get(image_id, 0)
        if skips >= self.max_skips:
            return False
        self._skips[image_id] = skips + 1
        return True

    def saved(self, image_id: int, fingerprint: str | None) -> None:
        self._skips[image_id] = 0
        if fingerprint is None:
            self._saved.pop(image_id, None)
        else:
            self._saved[image_id] = fingerprint

    def forget(self, image_id: int) -> None:
        self._saved.pop(image_id, None)
        self._skips.pop(image_id, None)
