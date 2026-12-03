import logging
import threading

import numpy as np
import pytest

from neha_captcha.capture import Frame
from neha_captcha.profiles import Placement, Point, Rect
from neha_captcha.stream import MAX_FPS, LiveStream, RegionGrabber, window_region
from neha_captcha.watcher import Detection

DIALOG = Rect(100, 200, 30, 20)


def detection(hwnd=None):
    placement = Placement(DIALOG, Point(110, 210), Point(120, 210))
    return Detection("daeva", placement, np.zeros((20, 30, 3), np.uint8), 0.99, 1.0, hwnd)


class FakeMss:
    def __init__(self, fail=False):
        self.asked = []
        self.closed = False
        self.fail = fail

    def grab(self, region):
        self.asked.append(region)
        if self.fail:
            raise OSError("the display went away")
        return np.full((region["height"], region["width"], 4), 7, np.uint8)

    def close(self):
        self.closed = True


class Rig:
    def __init__(self, viewers=True, **kwargs):
        self.sent = []
        self.viewers = viewers
        self.grabbers = []
        self.stream = LiveStream(
            lambda frame_id, shown, image: self.sent.append((frame_id, shown, image)),
            wanted=lambda: self.viewers,
            screen=RegionGrabber(self._new_grabber),
            log=logging.getLogger("test-stream"),
            **kwargs,
        )
        self.fail = False

    def _new_grabber(self):
        self.grabbers.append(FakeMss(self.fail))
        return self.grabbers[-1]


def test_only_the_dialogs_rectangle_is_read_from_the_screen():
    rig = Rig()
    shown = detection()
    rig.stream.show(31, shown)
    assert rig.stream.step()
    assert rig.grabbers[0].asked == [{"left": 100, "top": 200, "width": 30, "height": 20}]
    frame_id, sent_detection, image = rig.sent[0]
    assert (frame_id, sent_detection) == (31, shown) and image.shape == (20, 30, 3)


def test_nothing_is_read_without_a_dialog_or_without_a_phone():
    rig = Rig()
    assert not rig.stream.step()
    rig.stream.show(1, detection())
    rig.viewers = False
    assert not rig.stream.step()
    rig.viewers = True
    rig.stream.hide()
    assert not rig.stream.step()
    assert rig.grabbers == [] and rig.sent == []


def test_each_picture_goes_out_for_the_frame_the_watcher_last_found():
    rig = Rig()
    rig.stream.show(1, detection())
    rig.stream.step()
    rig.stream.show(2, detection())
    rig.stream.step()
    assert [frame_id for frame_id, _, _ in rig.sent] == [1, 2]


def test_a_picture_read_while_the_dialog_went_away_is_dropped():
    rig = Rig()
    rig.stream.show(1, detection())
    original = rig.stream._grab

    def gone_meanwhile(shown):
        image = original(shown)
        rig.stream.hide()
        return image

    rig.stream._grab = gone_meanwhile
    assert not rig.stream.step() and rig.sent == []


def test_a_failed_read_is_logged_once_and_the_grabber_is_replaced(caplog):
    rig = Rig()
    rig.fail = True
    rig.stream.show(1, detection())
    with caplog.at_level(logging.INFO, logger="test-stream"):
        assert not rig.stream.step()
        assert not rig.stream.step()
        rig.fail = False
        assert rig.stream.step()
    assert [record.message for record in caplog.records] == [
        "live picture unavailable: the display went away",
        "live picture is back",
    ]
    assert len(rig.grabbers) == 3 and rig.grabbers[0].closed and rig.grabbers[1].closed


def test_a_captured_window_is_cut_down_to_the_dialog():
    window = Frame(np.arange(100 * 200 * 3, dtype=np.uint8).reshape(100, 200, 3), 90, 190, hwnd=77)
    asked = []

    def capture(hwnd):
        asked.append(hwnd)
        return window

    rig = Rig(capture_window=capture)
    rig.stream.show(1, detection(hwnd=77))
    assert rig.stream.step()
    assert asked == [77] and rig.grabbers == []
    assert np.array_equal(rig.sent[0][2], window.image[10:30, 10:40])


@pytest.mark.parametrize(
    "frame",
    [None, Frame(np.zeros((50, 50, 3), np.uint8), 500, 500), Frame(np.zeros((10, 10, 3), np.uint8), 0, 0)],
)
def test_a_window_that_does_not_show_the_dialog_gives_no_picture(frame):
    assert window_region(frame, DIALOG) is None


def test_a_dialog_partly_outside_its_window_keeps_the_visible_part():
    frame = Frame(np.zeros((50, 50, 3), np.uint8), 110, 210)
    assert window_region(frame, DIALOG).shape == (10, 20, 3)


def run_for(stream, fps, steps):
    """Runs the loop until `steps` pictures were tried, then stops it."""
    stop = threading.Event()
    tried = []
    original = stream.step

    def counted():
        tried.append(1)
        if len(tried) >= steps:
            stop.set()
        return original()

    stream.step = counted
    thread = threading.Thread(target=stream.run, args=(stop, fps), daemon=True)
    thread.start()
    thread.join(5)
    stop.set()
    assert not thread.is_alive()
    return tried


def test_the_loop_sends_pictures_and_releases_the_grabber_when_it_stops():
    rig = Rig()
    rig.stream.show(1, detection())
    tried = run_for(rig.stream, lambda: 1000, 3)
    assert len(tried) == 3 and len(rig.sent) == 3
    assert rig.grabbers[0].closed


def test_a_rate_of_zero_switches_the_stream_off():
    rig = Rig()
    rig.stream.show(1, detection())
    stop = threading.Event()
    thread = threading.Thread(target=rig.stream.run, args=(stop, lambda: 0), daemon=True)
    thread.start()
    stop.wait(0.1)
    stop.set()
    thread.join(5)
    assert not thread.is_alive() and rig.sent == []


def test_the_rate_is_capped():
    assert MAX_FPS == 30
    rig = Rig()
    rig.stream.show(1, detection())
    stop = threading.Event()
    thread = threading.Thread(target=rig.stream.run, args=(stop, lambda: 10_000), daemon=True)
    thread.start()
    stop.wait(0.25)
    stop.set()
    thread.join(5)
    assert 1 <= len(rig.sent) <= 0.25 * MAX_FPS + 3


def test_a_failure_while_sending_does_not_end_the_loop(caplog):
    rig = Rig()
    calls = []

    def publish(frame_id, shown, image):
        calls.append(frame_id)
        raise RuntimeError("the socket thread is gone")

    rig.stream._publish = publish
    rig.stream.show(1, detection())
    run_for(rig.stream, lambda: 1000, 3)
    assert len(calls) == 3
