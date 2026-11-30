import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, replace

import cv2
import numpy as np

from .capture import Frame
from .detect import SWEEP_ORDER, Match, Presence, match_scales, refine, search_region
from .profiles import Placement, Profile, Rect, place

SWEEP_PER_TICK = 3
# A dialog moves between monitors drawn at different scales (another DPI
# setting, another resolution), so the last few scales it was seen at are
# tried on every tick, ahead of the rotation.
KNOWN_SCALES = 2
SLOW_CHECK_S = 2.0
STALLED_AFTER_S = 10.0
# When a monitor leaves or returns, Windows moves its windows to another one,
# usually drawn at another scale, a moment later. Every scale is tried for
# this many checks after the captured layout changes.
FULL_SWEEP_CHECKS = 2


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
        self.known: list[float] = []
        self._cursor = 0

    def remember(self, scale: float) -> None:
        """Most recent first."""
        self.known = [scale] + [other for other in self.known if other != scale][: KNOWN_SCALES - 1]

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
        clock: Callable[[], float] = time.monotonic,
        on_lost: Callable[[str, list[Frame]], None] | None = None,
    ) -> None:
        self.source = source
        self.mask = mask
        self.on_lost = on_lost
        self._clock = clock
        # Read from another thread by stalled(); a tuple so the pair is swapped in one step.
        self._phase: tuple[str, float] | None = None
        self.search = search
        self.on_debug = on_debug
        self.log = log or logging.getLogger(__name__)
        self.sweep_per_tick = sweep_per_tick
        self._states = [_ProfileState(profile) for profile in profiles]
        self._capture_problem: str | None = None
        self._capturing: str | None = None
        self._full_sweeps = 0

    def tick(self) -> list[Appeared | Updated | Missed | Gone]:
        started = self._clock()
        self._phase = ("capture", started)
        try:
            grabbed = self.source.grab()
            masked = [self._masked(frame) for frame in grabbed]
            frames = [(frame, cv2.cvtColor(frame.image, cv2.COLOR_BGR2GRAY)) for frame in masked]
        except Exception as error:
            self._note_capture_problem(str(error) or type(error).__name__)
            frames = []
        else:
            self._note_capture_working(grabbed)
        captured = self._clock()
        self._phase = ("detection", captured)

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
                self._hand_over_lost(state.profile.name, [frame for frame, _ in frames])
            elif state.presence.present:
                events.append(Updated(detection) if detection is not None else Missed(state.profile.name))
        if self._full_sweeps:
            self._full_sweeps -= 1
        finished = self._clock()
        self._phase = None
        if finished - started >= SLOW_CHECK_S:
            self.log.warning(
                "slow check: capture %.1f s, detection %.1f s", captured - started, finished - captured
            )
        return events

    def _hand_over_lost(self, name: str, frames: list[Frame]) -> None:
        if self.on_lost is None:
            return
        try:
            self.on_lost(name, frames)
        except Exception as error:
            self.log.error("could not record what was on screen when %s was lost: %s", name, error)

    def stalled(self, now: float, after: float = STALLED_AFTER_S) -> str | None:
        """What the current check has been stuck in, once it has run for `after` seconds. Safe from any thread."""
        phase = self._phase
        if phase is None or now - phase[1] < after:
            return None
        return f"{phase[0]} for {now - phase[1]:.0f} s"

    def _note_capture_problem(self, problem: str) -> None:
        # Once per streak: a locked workstation fails on every tick for hours.
        if problem != self._capture_problem:
            self.log.error("capture failed: %s", problem)
        self._capture_problem = problem

    def _note_capture_working(self, frames: list[Frame]) -> None:
        if self._capture_problem is not None:
            self.log.info("capture is working again")
            self._capture_problem = None
        # What is captured changes when a monitor is unplugged, switched to
        # another input or resized, and that changes where a dialog can be found.
        if frames:
            areas = "; ".join(
                f"{frame.image.shape[1]}x{frame.image.shape[0]} at {frame.left},{frame.top}" for frame in frames
            )
            capturing = f"capturing {len(frames)} area{'s' if len(frames) != 1 else ''}: {areas}"
        else:
            capturing = "capturing nothing: no screen or window to capture"
        if capturing != self._capturing:
            self.log.info(capturing)
            if self._capturing is not None:
                self._full_sweeps = FULL_SWEEP_CHECKS
            self._capturing = capturing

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
        if state.known:
            best, best_index = self._best(profile, frames, state.known)
        if best is None or best.score < profile.threshold:
            count = len(SWEEP_ORDER) if self._full_sweeps else self.sweep_per_tick
            swept, swept_index = self._best(profile, frames, state.next_sweep(count))
            if swept is not None and (best is None or swept.score > best.score):
                best, best_index = swept, swept_index
            if best is not None and best.score >= profile.threshold:
                frame, gray = frames[best_index]
                best = refine(gray, profile.anchor, self._region(gray), best)

        frame, _ = frames[best_index]
        if self.on_debug is not None:
            self.on_debug(profile.name, frame, best)
        if best is None or best.score < profile.threshold:
            return None
        state.remember(best.scale)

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
