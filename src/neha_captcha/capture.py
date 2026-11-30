import logging
import queue
import threading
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


class CaptureTimeout(RuntimeError):
    """A capture call did not come back in time."""


class _Worker:
    """One thread and the source it owns. A screen grabber belongs to the thread that made it."""

    def __init__(self, make_source: Callable[[], object]) -> None:
        self.requests: queue.Queue = queue.Queue()
        self.results: queue.Queue = queue.Queue()
        self.busy = False
        self.abandoned = False
        self.finished = threading.Event()
        threading.Thread(target=self._run, args=(make_source,), name="capture", daemon=True).start()

    def _run(self, make_source: Callable[[], object]) -> None:
        source = None
        try:
            while self.requests.get():
                try:
                    if source is None:
                        source = make_source()
                    outcome = (True, source.grab())
                except Exception as error:
                    outcome = (False, error)
                if self.abandoned:
                    return
                self.results.put(outcome)
        finally:
            close = getattr(source, "close", None)
            if close is not None:
                try:
                    close()
                except Exception:
                    pass
            self.finished.set()


class GuardedSource:
    """Keeps a capture call that never returns from stopping the watcher.

    Windows can hold a screen read for seconds, or for good, while a monitor
    is being switched to another input, unplugged or powered off. Each grab
    runs on a worker thread and is given `timeout_s`. A worker that is still
    stuck at the next grab is left behind (the call cannot be interrupted) and
    a new grabber is made on a new thread. At most `max_stuck` workers are
    left behind at a time; they close their grabber when they finally return.
    """

    def __init__(
        self,
        make_source: Callable[[], object],
        timeout_s: float = 3.0,
        max_stuck: int = 3,
        log: logging.Logger | None = None,
    ) -> None:
        self.make_source = make_source
        self.timeout_s = timeout_s
        self.max_stuck = max_stuck
        self._log = log or logging.getLogger(__name__)
        self._worker: _Worker | None = None
        self._stuck: list[_Worker] = []

    @property
    def busy(self) -> bool:
        """True while the last grab still has not returned."""
        worker = self._worker
        return worker is not None and worker.busy and worker.results.empty()

    def grab(self) -> list[Frame]:
        worker = self._worker
        if worker is not None and worker.busy:
            try:
                # It came back after its time ran out: that result is stale, the grabber is fine.
                worker.results.get_nowait()
                worker.busy = False
            except queue.Empty:
                self._stuck = [stuck for stuck in self._stuck if not stuck.finished.is_set()]
                if len(self._stuck) >= self.max_stuck:
                    raise CaptureTimeout(
                        f"capture is still not returning ({len(self._stuck) + 1} grabbers stuck)"
                    ) from None
                self._log.warning("capture has not returned, replacing the screen grabber")
                worker.abandoned = True
                self._stuck.append(worker)
                worker = None
        if worker is None:
            worker = self._worker = _Worker(self.make_source)

        worker.busy = True
        worker.requests.put(True)
        try:
            succeeded, value = worker.results.get(timeout=self.timeout_s)
        except queue.Empty:
            raise CaptureTimeout(f"capture did not return within {self.timeout_s:g} s") from None
        worker.busy = False
        if succeeded:
            return value
        raise value

    def close(self) -> None:
        worker, self._worker = self._worker, None
        if worker is not None:
            # A busy worker cannot take the stop request; marking it makes it leave when its call returns.
            worker.abandoned = True
            worker.requests.put(False)
