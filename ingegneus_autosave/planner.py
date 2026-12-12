"""Decides, on every timer tick, which images to back up and which backups
to throw away. Pure logic: no GIMP, no filesystem, so it is fully testable."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ImageState:
    image_id: int
    dirty: bool
    name: str
    source: str | None = None  # original file path, if the image has one


@dataclass
class Plan:
    save: list[ImageState] = field(default_factory=list)
    discard: list[int] = field(default_factory=list)  # saved: backups not needed
    closed: list[int] = field(default_factory=list)  # closed while unsaved: keep


class Planner:
    """Tracks per-image timing across ticks.

    An image is backed up once it has had unsaved changes for a full interval,
    then again every interval while it stays dirty. Backups of an image are
    discarded when it becomes clean (the user saved it). An image that
    disappears while it still has backups was closed with unsaved changes
    (e.g. "Discard Changes", possibly by mistake): it is reported in
    ``closed`` so its backups can be kept for recovery.
    """

    def __init__(self, slack_s: float = 0.0) -> None:
        # Ticks come from a coarse timer that can fire a fraction of a second
        # early; without slack an image due after exactly one interval is
        # pushed to the following tick. Pass about half the tick period.
        self._slack = slack_s
        self._dirty_since: dict[int, float] = {}
        self._last_attempt: dict[int, float] = {}
        self._backed_up: set[int] = set()

    def plan(self, images: list[ImageState], now: float, interval_s: float) -> Plan:
        result = Plan()
        seen = set()
        for img in images:
            seen.add(img.image_id)
            if not img.dirty:
                self._forget(img.image_id, result.discard)
                continue
            since = self._dirty_since.setdefault(img.image_id, now)
            start = max(since, self._last_attempt.get(img.image_id, since))
            if now - start >= interval_s - self._slack:
                result.save.append(img)
        for image_id in list(self._dirty_since) + list(self._backed_up):
            if image_id not in seen:
                self._forget(image_id, result.closed)
        return result

    def record(self, image_id: int, now: float, ok: bool) -> None:
        """Report the outcome of a backup attempt.

        Failures also restart the interval so a broken image or a full disk
        is retried once per interval rather than on every tick.
        """
        self._last_attempt[image_id] = now
        if ok:
            self._backed_up.add(image_id)

    def _forget(self, image_id: int, bucket: list[int]) -> None:
        self._dirty_since.pop(image_id, None)
        self._last_attempt.pop(image_id, None)
        if image_id in self._backed_up:
            self._backed_up.discard(image_id)
            if image_id not in bucket:
                bucket.append(image_id)
