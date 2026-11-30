from collections.abc import Callable
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True, eq=False)
class Frame:
    """A BGR image and where its top-left sits on the virtual desktop."""

    image: np.ndarray
    left: int
    top: int


class ScreenSource:
    """Every monitor, one frame each. Sees only what is visible."""

    def __init__(self) -> None:
        self._mss = None

    def grab(self) -> list[Frame]:
        if self._mss is None:
            import mss

            # Created on first use so it lives on the thread that grabs.
            self._mss = mss.MSS()
        frames = []
        for monitor in self._mss.monitors[1:]:
            shot = np.asarray(self._mss.grab(monitor))
            frames.append(Frame(np.ascontiguousarray(shot[:, :, :3]), monitor["left"], monitor["top"]))
        return frames


class WindowSource:
    """One window found by a title substring, captured even while covered."""

    def __init__(
        self, title: str, find: Callable[[str], int], capture: Callable[[int], Frame | None]
    ) -> None:
        self.title = title
        self._find = find
        self._capture = capture

    def grab(self) -> list[Frame]:
        hwnd = self._find(self.title)
        if not hwnd:
            return []
        frame = self._capture(hwnd)
        return [] if frame is None else [frame]
