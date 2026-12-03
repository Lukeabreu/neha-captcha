"""A live picture of the detected dialog for paired phones.

The watcher finds the dialog a couple of times a second, which is too slow to
watch a click or a key land. This re-reads only the rectangle the watcher
found, many times a second, without looking for the dialog again.
"""

import logging
import threading
import time
from collections.abc import Callable

import numpy as np

from .capture import Frame, _new_mss
from .profiles import Rect
from .watcher import Detection

MAX_FPS = 30
IDLE_WAIT_S = 0.25


class RegionGrabber:
    """Reads one rectangle of the screen. Belongs to the thread that first grabs with it."""

    def __init__(self, factory: Callable[[], object] = _new_mss) -> None:
        self._factory = factory
        self._mss = None

    def grab(self, rect: Rect) -> np.ndarray:
        if self._mss is None:
            self._mss = self._factory()
        try:
            shot = np.asarray(
                self._mss.grab({"left": rect.x, "top": rect.y, "width": rect.w, "height": rect.h})
            )
        except Exception:
            # A grabber that failed once, after a display change for one, keeps failing.
            self.close()
            raise
        return np.ascontiguousarray(shot[:, :, :3])

    def close(self) -> None:
        grabber, self._mss = self._mss, None
        if grabber is not None:
            try:
                grabber.close()
            except Exception:
                pass


def window_region(frame: Frame | None, rect: Rect) -> np.ndarray | None:
    """The part of a captured window that `rect`, in screen coordinates, covers."""
    if frame is None:
        return None
    height, width = frame.image.shape[:2]
    left, top = max(rect.x - frame.left, 0), max(rect.y - frame.top, 0)
    right, bottom = min(rect.x + rect.w - frame.left, width), min(rect.y + rect.h - frame.top, height)
    if left >= right or top >= bottom:
        return None
    return frame.image[top:bottom, left:right].copy()


class LiveStream:
    def __init__(
        self,
        publish: Callable[[int, Detection, np.ndarray], None],
        wanted: Callable[[], bool],
        screen: RegionGrabber | None = None,
        capture_window: Callable[[int], Frame | None] | None = None,
        log: logging.Logger | None = None,
    ) -> None:
        self._publish = publish
        self._wanted = wanted
        self._screen = screen or RegionGrabber()
        self._capture_window = capture_window
        self._log = log or logging.getLogger(__name__)
        # Swapped as a whole, so the stream thread always reads a matching pair.
        self._target: tuple[int, Detection] | None = None
        self._failing = False

    def show(self, frame_id: int, detection: Detection) -> None:
        """The dialog as the watcher last found it. Any thread."""
        self._target = (frame_id, detection)

    def hide(self) -> None:
        """The dialog is gone or was not found on the last check. Any thread."""
        self._target = None

    def step(self) -> bool:
        """Sends one picture if there is a dialog and someone to watch it."""
        target = self._target
        if target is None or not self._wanted():
            return False
        frame_id, detection = target
        try:
            image = self._grab(detection)
        except Exception as error:
            if not self._failing:
                self._log.warning("live picture unavailable: %s", error)
            self._failing = True
            return False
        if self._failing:
            self._log.info("live picture is back")
        self._failing = False
        # The dialog may have gone while the screen was being read.
        if image is None or self._target is not target:
            return False
        self._publish(frame_id, detection, image)
        return True

    def _grab(self, detection: Detection) -> np.ndarray | None:
        rect = detection.placement.dialog
        if detection.hwnd and self._capture_window is not None:
            return window_region(self._capture_window(detection.hwnd), rect)
        return self._screen.grab(rect)

    def run(self, stop: threading.Event, fps: Callable[[], int]) -> None:
        """Until `stop`: a picture every 1/fps seconds. `fps` of 0 switches the stream off."""
        try:
            while not stop.is_set():
                started = time.monotonic()
                rate = min(fps(), MAX_FPS)
                if rate > 0:
                    try:
                        self.step()
                    except Exception:
                        self._log.exception("could not send the live picture")
                wait = IDLE_WAIT_S if rate <= 0 or self._target is None else 1 / rate
                stop.wait(max(0.0, wait - (time.monotonic() - started)))
        finally:
            self._screen.close()
