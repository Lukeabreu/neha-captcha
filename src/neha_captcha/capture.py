import logging
from collections.abc import Callable
from dataclasses import dataclass, replace

import numpy as np


@dataclass(frozen=True, eq=False)
class Frame:
    """A BGR image and where its top-left sits on the virtual desktop.

    `hwnd` is set when the image is one window's own content rather than the screen.
    """

    image: np.ndarray
    left: int
    top: int
    hwnd: int | None = None


def _new_mss():
    import mss

    return mss.MSS()


class ScreenSource:
    """Every monitor, one frame each. Sees only what is visible."""

    def __init__(
        self, factory: Callable[[], object] = _new_mss, layout: Callable[[], object] | None = None
    ) -> None:
        self._factory = factory
        self._layout = layout
        self._seen_layout: object = None
        self._mss = None

    def grab(self) -> list[Frame]:
        # The grabber caches the monitor list, so it is rebuilt whenever the
        # desktop layout changes (docking, resolution) or a grab fails.
        layout = self._layout() if self._layout is not None else None
        if self._mss is not None and layout != self._seen_layout:
            self._drop()
        if self._mss is None:
            # Created on first use so it lives on the thread that grabs.
            self._mss = self._factory()
            self._seen_layout = layout
        try:
            frames = []
            for monitor in self._mss.monitors[1:]:
                shot = np.asarray(self._mss.grab(monitor))
                frames.append(Frame(np.ascontiguousarray(shot[:, :, :3]), monitor["left"], monitor["top"]))
            return frames
        except Exception:
            self._drop()
            raise

    def close(self) -> None:
        """Releases the grabber. Call on the thread that grabs; the next grab makes a new one."""
        if self._mss is not None:
            self._drop()

    def _drop(self) -> None:
        grabber, self._mss = self._mss, None
        try:
            grabber.close()
        except Exception:
            pass


class WindowSource:
    """One window found by a title substring, captured even while covered."""

    def __init__(
        self,
        title: str,
        find: Callable[[str], int],
        capture: Callable[[int], Frame | None],
        log: logging.Logger | None = None,
    ) -> None:
        self.title = title
        self._find = find
        self._capture = capture
        self._log = log or logging.getLogger(__name__)
        self._missing = False

    def grab(self) -> list[Frame]:
        hwnd = self._find(self.title)
        if not hwnd:
            if not self._missing:
                self._log.warning("no window with '%s' in its title, nothing is being watched", self.title)
            self._missing = True
            return []
        if self._missing:
            self._log.info("window with '%s' in its title found", self.title)
        self._missing = False
        frame = self._capture(hwnd)
        return [] if frame is None else [replace(frame, hwnd=hwnd)]
