import logging
from pathlib import Path

import numpy as np
from helpers import desktop_with_dialog, empty_desktop

import neha_captcha.watcher as watcher_module
from neha_captcha.capture import Frame, WindowSource
from neha_captcha.detect import SCALES
from neha_captcha.profiles import Point, load_profile
from neha_captcha.watcher import Appeared, Gone, Updated, Watcher

DAEVA = load_profile(Path("profiles/daeva"))
ALL = len(SCALES)


class FakeSource:
    """Hands out one prepared grab per call and repeats the last one."""

    def __init__(self, grabs):
        self.grabs = list(grabs)

    def grab(self):
        item = self.grabs.pop(0) if len(self.grabs) > 1 else self.grabs[0]
        if isinstance(item, Exception):
            raise item
        return item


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
    assert b[0].detection.crop.shape[:2] == (186, 234)


def test_gone_after_three_misses():
    w = full_watcher(frames((700, 300, 1.0), (700, 300, 1.0), None, None, None))
    events = [w.tick() for _ in range(5)]
    assert events[2] == [] and events[3] == [] and events[4] == [Gone("daeva")]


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
    assert WindowSource("game", find=lambda title: 42, capture=lambda hwnd: frame).grab() == [frame]


def test_window_source_returns_nothing_when_minimised():
    assert WindowSource("game", find=lambda title: 42, capture=lambda hwnd: None).grab() == []
