import logging
from pathlib import Path

import numpy as np
from helpers import FakeSource, desktop_with_dialog, empty_desktop

import neha_captcha.watcher as watcher_module
from neha_captcha.capture import Frame, ScreenSource, WindowSource
from neha_captcha.detect import SCALES
from neha_captcha.profiles import Point, Rect, load_profile
from neha_captcha.watcher import Appeared, Gone, Missed, Updated, Watcher

DAEVA = load_profile(Path("profiles/daeva"))
ALL = len(SCALES)


def frames(*specs):
    out = []
    for spec in specs:
        image = empty_desktop() if spec is None else desktop_with_dialog(1920, 1080, *spec)
        out.append([Frame(image, 0, 0)])
    return out


def full_watcher(grabs, **kwargs):
    return Watcher(FakeSource(grabs), [DAEVA], "full", sweep_per_tick=ALL, **kwargs)


def test_appears_on_second_hit_then_updates():
    w = full_watcher(frames((700, 300, 1.0), (700, 300, 1.0), (700, 300, 1.0)))
    a, b, c = w.tick(), w.tick(), w.tick()
    assert a == [] and isinstance(b[0], Appeared) and isinstance(c[0], Updated)
    assert b[0].detection.profile_name == "daeva"
    assert b[0].detection.placement.input == Point(800, 453)
    assert b[0].detection.crop.shape[:2] == (270, 250)


def test_gone_after_three_misses():
    w = full_watcher(frames((700, 300, 1.0), (700, 300, 1.0), None, None, None))
    events = [w.tick() for _ in range(5)]
    assert events[2] == [Missed("daeva")] and events[3] == [Missed("daeva")] and events[4] == [Gone("daeva")]


def test_frame_origin_is_added_to_placement():
    w = full_watcher([[Frame(desktop_with_dialog(1920, 1080, 700, 300, 1.0), -1920, 0)]])
    w.tick()
    assert w.tick()[0].detection.placement.input == Point(800 - 1920, 453)


def test_dialog_on_second_monitor_is_found():
    second = Frame(desktop_with_dialog(1920, 1080, 700, 300, 1.0), 1920, 0)
    w = full_watcher([[Frame(empty_desktop(), 0, 0), second]])
    w.tick()
    assert w.tick()[0].detection.placement.input == Point(800 + 1920, 453)


def test_capture_error_is_logged_and_next_tick_works(caplog):
    grabs = [RuntimeError("desktop locked")] + frames((700, 300, 1.0), (700, 300, 1.0))
    w = full_watcher(grabs, log=logging.getLogger("test"))
    assert w.tick() == [] and "desktop locked" in caplog.text
    w.tick()
    assert isinstance(w.tick()[0], Appeared)


def test_no_frames_counts_as_a_miss():
    w = full_watcher(frames((700, 300, 1.0), (700, 300, 1.0)) + [[], [], []])
    assert [w.tick() for _ in range(5)][4] == [Gone("daeva")]


def test_crop_is_clipped_at_the_frame_edge():
    w = full_watcher(frames((700, 1000, 1.0)))
    w.tick()
    assert w.tick()[0].detection.crop.shape[0] == 1080 - 1000


def test_crop_is_a_copy_not_a_view_of_the_frame():
    grabs = frames((700, 300, 1.0))
    w = full_watcher(grabs)
    w.tick()
    crop = w.tick()[0].detection.crop
    assert not np.shares_memory(crop, grabs[0][0].image)


def test_debug_callback_gets_every_tick():
    seen = []
    w = full_watcher(frames(None), on_debug=lambda *args: seen.append(args))
    w.tick()
    assert seen[0][0] == "daeva" and seen[0][2].score < 0.85


def test_default_sweep_finds_any_scale_within_eight_ticks():
    w = Watcher(FakeSource(frames((700, 300, 2.0))), [DAEVA], "full")
    kinds = [type(e[0]).__name__ if e else None for e in (w.tick() for _ in range(8))]
    assert "Appeared" in kinds


def test_sweep_checks_three_scales_while_idle_and_one_once_locked(monkeypatch):
    tried = []
    real = watcher_module.match_scales

    def counting(frame, anchor, region, scales):
        scales = list(scales)
        tried.append(scales)
        return real(frame, anchor, region, scales)

    monkeypatch.setattr(watcher_module, "match_scales", counting)
    w = Watcher(FakeSource(frames(None, None, (700, 300, 0.5), (700, 300, 0.5), (700, 300, 0.5), (700, 300, 0.5), (700, 300, 0.5), (700, 300, 0.5), (700, 300, 0.5), (700, 300, 0.5), (700, 300, 0.5))), [DAEVA], "full")
    w.tick()
    assert [len(s) for s in tried] == [3]
    for _ in range(10):
        w.tick()
    tried.clear()
    w.tick()
    assert tried == [[0.5]]


def test_a_frame_smaller_than_the_anchor_is_a_miss(caplog):
    w = full_watcher(frames((700, 300, 1.0)), log=logging.getLogger("test"))
    w.source = FakeSource([[Frame(np.zeros((5, 5, 3), np.uint8), 0, 0)]] + frames((700, 300, 1.0)))
    assert w.tick() == []
    w.tick()
    assert isinstance(w.tick()[0], Appeared)


def test_window_source_returns_nothing_when_window_missing():
    assert WindowSource("game", find=lambda title: 0, capture=lambda hwnd: None).grab() == []


def test_window_source_returns_the_captured_frame():
    frame = Frame(empty_desktop(), 10, 20)
    (grabbed,) = WindowSource("game", find=lambda title: 42, capture=lambda hwnd: frame).grab()
    assert grabbed.image is frame.image and (grabbed.left, grabbed.top, grabbed.hwnd) == (10, 20, 42)


def test_window_source_returns_nothing_when_minimised():
    assert WindowSource("game", find=lambda title: 42, capture=lambda hwnd: None).grab() == []


def test_detection_carries_the_window_the_frame_came_from():
    w = full_watcher([[Frame(desktop_with_dialog(1920, 1080, 700, 300, 1.0), 0, 0, hwnd=42)]])
    w.tick()
    assert w.tick()[0].detection.hwnd == 42


def test_screen_frames_have_no_window():
    w = full_watcher(frames((700, 300, 1.0)))
    w.tick()
    assert w.tick()[0].detection.hwnd is None


def test_masked_area_is_not_searched_and_the_source_frame_is_left_alone():
    grabs = frames((700, 300, 1.0))
    before = grabs[0][0].image.copy()
    w = full_watcher(grabs, mask=lambda: Rect(700, 300, 250, 270))
    assert [w.tick() for _ in range(3)] == [[], [], []]
    assert (grabs[0][0].image == before).all()


def test_mask_elsewhere_does_not_hide_the_dialog():
    w = full_watcher(frames((700, 300, 1.0)), mask=lambda: Rect(1500, 16, 380, 360))
    w.tick()
    assert isinstance(w.tick()[0], Appeared)


def test_mask_is_in_screen_coordinates():
    frame = Frame(desktop_with_dialog(1920, 1080, 700, 300, 1.0), 1920, 0)
    w = full_watcher([[frame]], mask=lambda: Rect(1920 + 700, 300, 250, 270))
    assert [w.tick() for _ in range(2)] == [[], []]


def test_window_source_logs_once_when_the_window_is_missing(caplog):
    found = {"hwnd": 0}
    source = WindowSource("game", find=lambda title: found["hwnd"], capture=lambda hwnd: None, log=logging.getLogger("test"))
    source.grab()
    source.grab()
    assert caplog.text.count("no window with 'game' in its title") == 1
    found["hwnd"] = 42
    source.grab()
    found["hwnd"] = 0
    source.grab()
    assert caplog.text.count("no window with 'game' in its title") == 2


class FakeMss:
    made = 0

    def __init__(self, fail=False):
        type(self).made += 1
        self.monitors = [{"left": 0, "top": 0, "width": 8, "height": 4}, {"left": 0, "top": 0, "width": 8, "height": 4}]
        self.fail = fail
        self.closed = False

    def grab(self, monitor):
        if self.fail:
            raise RuntimeError("display changed")
        return np.zeros((monitor["height"], monitor["width"], 4), np.uint8)

    def close(self):
        self.closed = True


def test_screen_source_recreates_its_grabber_after_a_failure():
    made = []

    def factory():
        made.append(FakeMss(fail=len(made) == 0))
        return made[-1]

    source = ScreenSource(factory=factory)
    try:
        source.grab()
    except RuntimeError:
        pass
    assert made[0].closed
    assert source.grab()[0].image.shape == (4, 8, 3) and len(made) == 2


def test_screen_source_recreates_its_grabber_when_the_display_layout_changes():
    made = []
    layout = {"value": (0, 0, 1920, 1080)}

    def factory():
        made.append(FakeMss())
        return made[-1]

    source = ScreenSource(factory=factory, layout=lambda: layout["value"])
    source.grab()
    source.grab()
    assert len(made) == 1
    layout["value"] = (0, 0, 3840, 1080)
    source.grab()
    assert len(made) == 2 and made[0].closed


def test_capture_error_is_logged_once_per_streak_and_recovery_is_noted(caplog):
    caplog.set_level(logging.INFO)
    grabs = [RuntimeError("no display"), RuntimeError("no display"), RuntimeError("no display")] + frames(None, None)
    w = full_watcher(grabs, log=logging.getLogger("test"))
    for _ in range(5):
        w.tick()
    assert caplog.text.count("capture failed: no display") == 1
    assert caplog.text.count("capture is working again") == 1


def test_a_different_capture_error_is_logged_again(caplog):
    w = full_watcher([RuntimeError("no display"), RuntimeError("access denied")] + frames(None), log=logging.getLogger("test"))
    w.tick()
    w.tick()
    assert "no display" in caplog.text and "access denied" in caplog.text


def test_what_is_being_captured_is_logged_when_it_changes(caplog):
    caplog.set_level(logging.INFO)
    big = [Frame(empty_desktop(2560, 1440), 0, 0)]
    small = [Frame(empty_desktop(1024, 768), 0, 0)]
    w = full_watcher([big, big, small, small, [], [], big], log=logging.getLogger("test"))
    for _ in range(7):
        w.tick()
    lines = [record.getMessage() for record in caplog.records if "capturing" in record.getMessage()]
    assert lines == [
        "capturing 1 area: 2560x1440 at 0,0",
        "capturing 1 area: 1024x768 at 0,0",
        "capturing nothing: no screen or window to capture",
        "capturing 1 area: 2560x1440 at 0,0",
    ]


def test_two_monitors_are_both_described(caplog):
    caplog.set_level(logging.INFO)
    w = full_watcher([[Frame(empty_desktop(), 0, 0), Frame(empty_desktop(1280, 1024), -1280, 56)]], log=logging.getLogger("test"))
    w.tick()
    assert "capturing 2 areas: 1920x1080 at 0,0; 1280x1024 at -1280,56" in caplog.text


def test_screen_source_can_be_closed_and_used_again():
    made = []

    def factory():
        made.append(FakeMss())
        return made[-1]

    source = ScreenSource(factory=factory)
    source.grab()
    source.close()
    assert made[0].closed
    source.close()
    source.grab()
    assert len(made) == 2


def ticks_until(watcher, kind, limit=12):
    for count in range(1, limit + 1):
        events = watcher.tick()
        if events and isinstance(events[0], kind):
            return count
    raise AssertionError(f"no {kind.__name__} within {limit} ticks")


def test_a_scale_seen_earlier_is_found_at_once_when_the_dialog_returns_to_it():
    at_two = frames((700, 300, 2.0))[0]
    at_point_seven = frames((700, 300, 0.7))[0]
    source = FakeSource([at_two])
    w = Watcher(source, [DAEVA], "full")
    ticks_until(w, Appeared)

    # The window moves to a monitor where the dialog is drawn smaller, found by the rotation.
    source.grabs = [at_point_seven]
    ticks_until(w, Updated)

    # Back on the first monitor: the earlier scale is still known, so there is no miss at all.
    source.grabs = [at_two]
    event = w.tick()[0]
    assert isinstance(event, Updated) and event.detection.scale == 2.0


def test_only_the_two_most_recent_scales_are_kept(monkeypatch):
    tried = []
    real = watcher_module.match_scales

    def counting(frame, anchor, region, scales):
        scales = list(scales)
        tried.append(scales)
        return real(frame, anchor, region, scales)

    source = FakeSource([frames((700, 300, 2.0))[0]])
    w = Watcher(source, [DAEVA], "full")
    ticks_until(w, Appeared)
    for scale in (0.7, 1.4):
        source.grabs = [frames((700, 300, scale))[0]]
        ticks_until(w, Updated)

    monkeypatch.setattr(watcher_module, "match_scales", counting)
    source.grabs = [frames(None)[0]]
    w.tick()
    assert tried[0] == [1.4, 0.7] and len(tried[1]) == 3


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class SlowSource:
    """A capture that takes `seconds` of fake time and lets the test look at the watcher meanwhile."""

    def __init__(self, clock, seconds, during=lambda: None):
        self.clock = clock
        self.seconds = seconds
        self.during = during

    def grab(self):
        self.clock.now += self.seconds
        self.during()
        return [Frame(empty_desktop(), 0, 0)]


def test_a_slow_check_is_logged_with_where_the_time_went(caplog):
    clock = Clock()
    w = Watcher(SlowSource(clock, 4.5), [DAEVA], "full", log=logging.getLogger("test"), clock=clock)
    w.tick()
    assert "slow check: capture 4.5 s" in caplog.text


def test_a_normal_check_is_not_reported_as_slow(caplog):
    clock = Clock()
    w = Watcher(SlowSource(clock, 0.2), [DAEVA], "full", log=logging.getLogger("test"), clock=clock)
    w.tick()
    assert "slow check" not in caplog.text


def test_a_check_stuck_in_capture_can_be_seen_from_outside():
    clock = Clock()
    seen = []
    w = Watcher(None, [DAEVA], "full", clock=clock)
    w.source = SlowSource(clock, 30.0, during=lambda: seen.append(w.stalled(clock.now)))
    assert w.stalled(clock.now) is None
    w.tick()
    assert seen == ["capture for 30 s"]
    assert w.stalled(clock.now) is None


def test_a_check_is_not_stalled_before_the_limit():
    clock = Clock()
    seen = []
    w = Watcher(None, [DAEVA], "full", clock=clock)
    w.source = SlowSource(clock, 9.0, during=lambda: seen.append(w.stalled(clock.now)))
    w.tick()
    assert seen == [None]


def test_the_frames_of_the_moment_a_dialog_is_lost_are_handed_over_once():
    lost = []
    grabs = frames((700, 300, 1.0), (700, 300, 1.0), None, None, None, None)
    w = full_watcher(grabs, on_lost=lambda name, captured: lost.append((name, captured)))
    for _ in range(6):
        w.tick()
    assert len(lost) == 1 and lost[0][0] == "daeva"
    assert [frame.image.shape[:2] for frame in lost[0][1]] == [(1080, 1920)]


def test_nothing_is_handed_over_while_the_dialog_stays_or_never_was():
    lost = []
    w = full_watcher(frames((700, 300, 1.0)), on_lost=lambda name, captured: lost.append(name))
    for _ in range(5):
        w.tick()
    w2 = full_watcher(frames(None), on_lost=lambda name, captured: lost.append(name))
    for _ in range(5):
        w2.tick()
    assert lost == []


def test_a_failing_lost_handler_does_not_stop_the_gone_event(caplog):
    def boom(name, captured):
        raise OSError("disk full")

    w = full_watcher(frames((700, 300, 1.0), (700, 300, 1.0), None, None, None), on_lost=boom, log=logging.getLogger("test"))
    events = [w.tick() for _ in range(5)]
    assert events[4] == [Gone("daeva")] and "disk full" in caplog.text


def test_every_scale_is_tried_for_two_checks_after_the_captured_layout_changes(monkeypatch):
    tried = []
    real = watcher_module.match_scales

    def counting(frame, anchor, region, scales):
        scales = list(scales)
        tried.append(len(scales))
        return real(frame, anchor, region, scales)

    monkeypatch.setattr(watcher_module, "match_scales", counting)
    big = [Frame(empty_desktop(2560, 1440), 0, 0)]
    small = [Frame(empty_desktop(1920, 1080), 0, 0)]
    w = Watcher(FakeSource([big, big, small, small, small, small]), [DAEVA], "full")
    per_tick = []
    for _ in range(6):
        tried.clear()
        w.tick()
        per_tick.append(max(tried))
    assert per_tick == [3, 3, ALL, ALL, 3, 3]


def test_a_dialog_moved_to_a_screen_with_another_scale_is_found_on_the_first_check():
    on_primary = [Frame(desktop_with_dialog(2560, 1440, 1100, 500, 1.25), 0, 0)]
    on_second = [Frame(desktop_with_dialog(1920, 1080, 830, 400, 1.0), 0, 0)]
    source = FakeSource([on_primary])
    w = Watcher(source, [DAEVA], "full")
    ticks_until(w, Appeared)
    source.grabs = [on_second]
    event = w.tick()[0]
    assert isinstance(event, Updated) and event.detection.scale == 1.0
