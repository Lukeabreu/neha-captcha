import logging
import threading
import time

import pytest
from helpers import empty_desktop

from neha_captcha.capture import CaptureTimeout, Frame, GuardedSource

FRAMES = [Frame(empty_desktop(64, 48), 0, 0)]


class Source:
    """Blocks in grab() while `gate` is unset."""

    def __init__(self, gate=None, error=None):
        self.gate = gate
        self.error = error
        self.grabs = 0
        self.closed = False
        self.thread = None

    def grab(self):
        self.grabs += 1
        self.thread = threading.current_thread()
        if self.gate is not None:
            self.gate.wait(5)
        if self.error is not None:
            raise self.error
        return FRAMES

    def close(self):
        self.closed = True


def guarded(sources, **kwargs):
    made = []

    def factory():
        made.append(sources[min(len(made), len(sources) - 1)]() if callable(sources[0]) else sources[len(made)])
        return made[-1]

    return GuardedSource(factory, timeout_s=0.05, **kwargs), made


def wait_until(condition, seconds=2.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.005)
    return False


def test_frames_pass_through_and_one_source_is_reused():
    source, made = guarded([Source()])
    assert source.grab() is FRAMES and source.grab() is FRAMES
    assert len(made) == 1 and made[0].grabs == 2
    source.close()


def test_capture_runs_on_its_own_thread_always_the_same_one():
    source, made = guarded([Source()])
    source.grab()
    first = made[0].thread
    source.grab()
    assert first is not threading.current_thread() and made[0].thread is first
    source.close()


def test_an_error_from_the_source_is_raised_and_the_source_is_kept():
    source, made = guarded([Source(error=RuntimeError("BitBlt"))])
    with pytest.raises(RuntimeError, match="BitBlt"):
        source.grab()
    with pytest.raises(RuntimeError, match="BitBlt"):
        source.grab()
    assert len(made) == 1
    source.close()


def test_a_capture_that_does_not_return_times_out_instead_of_hanging():
    gate = threading.Event()
    source, _ = guarded([Source(gate), Source()])
    started = time.monotonic()
    with pytest.raises(CaptureTimeout, match="did not return within"):
        source.grab()
    assert time.monotonic() - started < 1.0
    gate.set()
    source.close()


def test_the_grab_after_a_timeout_uses_a_fresh_source():
    gate = threading.Event()
    source, made = guarded([Source(gate), Source()])
    with pytest.raises(CaptureTimeout):
        source.grab()
    assert source.grab() is FRAMES and len(made) == 2 and made[1].grabs == 1
    gate.set()
    source.close()


def test_a_capture_that_returned_late_is_used_again_without_a_new_source():
    gate = threading.Event()
    source, made = guarded([Source(gate), Source()])
    with pytest.raises(CaptureTimeout):
        source.grab()
    gate.set()
    assert wait_until(lambda: made[0].grabs == 1 and not source.busy)
    assert source.grab() is FRAMES and len(made) == 1 and made[0].grabs == 2
    source.close()


def test_a_stuck_source_is_closed_once_it_finally_returns():
    gate = threading.Event()
    source, made = guarded([Source(gate), Source()])
    with pytest.raises(CaptureTimeout):
        source.grab()
    source.grab()
    assert not made[0].closed
    gate.set()
    assert wait_until(lambda: made[0].closed)
    source.close()


def test_it_stops_making_sources_while_too_many_are_stuck(caplog):
    gate = threading.Event()
    source, made = guarded([lambda: Source(gate)], max_stuck=2, log=logging.getLogger("test"))
    errors = []
    for _ in range(6):
        with pytest.raises(CaptureTimeout) as caught:
            source.grab()
        errors.append(str(caught.value))
    assert len(made) == 3
    assert "still not returning" in errors[-1]
    gate.set()
    assert wait_until(lambda: sum(1 for item in made if item.closed) >= 2)
    assert source.grab() is FRAMES
    source.close()


def test_close_closes_the_source_in_use():
    source, made = guarded([Source()])
    source.grab()
    source.close()
    assert wait_until(lambda: made[0].closed)


def test_replacing_a_stuck_source_is_logged(caplog):
    caplog.set_level(logging.INFO)
    gate = threading.Event()
    source, _ = guarded([Source(gate), Source()], log=logging.getLogger("test"))
    with pytest.raises(CaptureTimeout):
        source.grab()
    source.grab()
    assert "replacing the screen grabber" in caplog.text
    gate.set()
    source.close()
