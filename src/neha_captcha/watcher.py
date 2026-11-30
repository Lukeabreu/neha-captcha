import logging
from collections.abc import Callable
from dataclasses import dataclass, replace

import cv2
import numpy as np

from .capture import Frame
from .detect import SWEEP_ORDER, Match, Presence, match_scales, refine, search_region
from .profiles import Placement, Profile, Rect, place

SWEEP_PER_TICK = 3


@dataclass(frozen=True, eq=False)
class Detection:
    profile_name: str
    placement: Placement
    crop: np.ndarray
    score: float
    scale: float
    hwnd: int | None = None


@dataclass(frozen=True, eq=False)
class Appeared:
    detection: Detection


@dataclass(frozen=True, eq=False)
class Updated:
    detection: Detection


@dataclass(frozen=True)
class Missed:
    """The dialog is still counted as present but was not seen on this tick."""

    profile_name: str


@dataclass(frozen=True)
class Gone:
    profile_name: str


class _ProfileState:
    def __init__(self, profile: Profile) -> None:
        self.profile = profile
        self.presence = Presence()
        self.scale: float | None = None
        self._cursor = 0

    def next_sweep(self, count: int) -> list[float]:
        scales = [SWEEP_ORDER[(self._cursor + step) % len(SWEEP_ORDER)] for step in range(count)]
        self._cursor = (self._cursor + count) % len(SWEEP_ORDER)
        return list(dict.fromkeys(scales))


class Watcher:
    def __init__(
        self,
        source,
        profiles: list[Profile],
        search: str,
        on_debug: Callable[[str, Frame, Match | None], None] | None = None,
        log: logging.Logger | None = None,
        sweep_per_tick: int = SWEEP_PER_TICK,
        mask: Callable[[], Rect | None] | None = None,
    ) -> None:
        self.source = source
        self.mask = mask
        self.search = search
        self.on_debug = on_debug
        self.log = log or logging.getLogger(__name__)
        self.sweep_per_tick = sweep_per_tick
        self._states = [_ProfileState(profile) for profile in profiles]

    def tick(self) -> list[Appeared | Updated | Missed | Gone]:
        try:
            masked = [self._masked(frame) for frame in self.source.grab()]
            frames = [(frame, cv2.cvtColor(frame.image, cv2.COLOR_BGR2GRAY)) for frame in masked]
        except Exception as error:
            self.log.error("capture failed: %s", error)
            frames = []

        events: list[Appeared | Updated | Missed | Gone] = []
        for state in self._states:
            try:
                detection = self._detect(state, frames)
            except Exception:
                self.log.exception("detection failed for %s", state.profile.name)
                detection = None
            change = state.presence.update(detection is not None)
            if change == "appeared":
                events.append(Appeared(detection))
            elif change == "gone":
                events.append(Gone(state.profile.name))
            elif state.presence.present:
                events.append(Updated(detection) if detection is not None else Missed(state.profile.name))
        return events

    def _masked(self, frame: Frame) -> Frame:
        """Blacks out the masked screen area (the app's own panel, which shows a copy of the dialog)."""
        rect = self.mask() if self.mask is not None else None
        if rect is None:
            return frame
        height, width = frame.image.shape[:2]
        left, top = max(rect.x - frame.left, 0), max(rect.y - frame.top, 0)
        right, bottom = min(rect.x + rect.w - frame.left, width), min(rect.y + rect.h - frame.top, height)
        if left >= right or top >= bottom:
            return frame
        image = frame.image.copy()
        image[top:bottom, left:right] = 0
        return replace(frame, image=image)

    def _detect(self, state: _ProfileState, frames: list[tuple[Frame, np.ndarray]]) -> Detection | None:
        if not frames:
            return None
        profile = state.profile
        best, best_index = None, 0
        if state.scale is not None:
            best, best_index = self._best(profile, frames, [state.scale])
        if best is None or best.score < profile.threshold:
            swept, swept_index = self._best(profile, frames, state.next_sweep(self.sweep_per_tick))
            if swept is not None and (best is None or swept.score > best.score):
                best, best_index = swept, swept_index
            if best is not None and best.score >= profile.threshold:
                frame, gray = frames[best_index]
                best = refine(gray, profile.anchor, self._region(gray), best)
                state.scale = best.scale

        frame, _ = frames[best_index]
        if self.on_debug is not None:
            self.on_debug(profile.name, frame, best)
        if best is None or best.score < profile.threshold:
            return None

        local = place(profile, best.x, best.y, best.scale).dialog
        height, width = frame.image.shape[:2]
        top, left = max(local.y, 0), max(local.x, 0)
        crop = frame.image[top : min(local.y + local.h, height), left : min(local.x + local.w, width)].copy()
        return Detection(
            profile_name=profile.name,
            placement=place(profile, frame.left + best.x, frame.top + best.y, best.scale),
            crop=crop,
            score=best.score,
            scale=best.scale,
            hwnd=frame.hwnd,
        )

    def _best(
        self, profile: Profile, frames: list[tuple[Frame, np.ndarray]], scales: list[float]
    ) -> tuple[Match | None, int]:
        best, best_index = None, 0
        for index, (_, gray) in enumerate(frames):
            match = match_scales(gray, profile.anchor, self._region(gray), scales)
            if match is not None and (best is None or match.score > best.score):
                best, best_index = match, index
        return best, best_index

    def _region(self, gray: np.ndarray):
        return search_region(gray.shape[1], gray.shape[0], self.search)
