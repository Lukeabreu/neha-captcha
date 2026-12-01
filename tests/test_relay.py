import pytest
from fakes import FakeClipboard, FakeInput, FakeWindows

from neha_captcha.config import Config
from neha_captcha.profiles import Placement, Point, Rect
from neha_captcha.relay import RelayResult, focus_target, relay_answer, relay_interaction

PL = Placement(Rect(0, 0, 10, 10), Point(100, 153), Point(125, 248))


class Rig:
    def __init__(self, clip_text="old clip", **windows):
        self.calls = []
        self.sleeps = []
        self.inp = FakeInput(self.calls)
        self.win = FakeWindows(self.calls, **windows)
        self.clip = FakeClipboard(self.calls, clip_text)

    def relay(self, answer="jrvlv", cfg=Config(), **kwargs):
        def sleep(seconds):
            self.sleeps.append(seconds)
            self.calls.append(("sleep", seconds))

        return relay_answer(answer, PL, cfg, self.inp, self.win, self.clip, sleep=sleep, **kwargs)

    def interact(self, command, placement=PL, cfg=Config(), **kwargs):
        return relay_interaction(
            command, placement, cfg, self.inp, self.win,
            sleep=lambda seconds: self.sleeps.append(seconds), **kwargs,
        )

    @property
    def actions(self):
        return [call for call in self.calls if call[0] != "sleep"]

    @property
    def names(self):
        return [call[0] for call in self.actions]


def test_paste_sequence():
    rig = Rig()
    assert rig.relay() is RelayResult.SENT
    assert rig.actions == [
        ("window_at", 100, 153),
        ("set_foreground", 77),
        ("window_at", 100, 153),
        ("click", 100, 153),
        ("key_combo", "ctrl", "a"),
        ("set_text", "jrvlv"),
        ("key_combo", "ctrl", "v"),
        ("restore", "old clip"),
        ("click", 125, 248),
        ("set_cursor_pos", 5, 6),
        ("set_foreground", 11),
    ]


def test_paste_puts_back_whatever_the_clipboard_held():
    rig = Rig(clip_text=None)
    rig.relay()
    assert ("restore", None) in rig.actions
    assert rig.actions.index(("restore", None)) > rig.actions.index(("key_combo", "ctrl", "v"))
    assert "clear" not in rig.names


def test_clipboard_is_put_back_even_when_pasting_fails():
    rig = Rig()
    real = rig.inp.key_combo

    def boom(*keys):
        if keys == ("ctrl", "v"):
            raise OSError("SendInput failed")
        real(*keys)

    rig.inp.key_combo = boom
    with pytest.raises(OSError):
        rig.relay()
    assert ("restore", "old clip") in rig.actions


def test_type_scancode():
    rig = Rig()
    assert rig.relay(cfg=Config(relay="type")) is RelayResult.SENT
    assert ("type_scancode", "jrvlv") in rig.actions
    assert not {"set_text", "clear", "type_unicode"} & set(rig.names)
    assert rig.names.index("type_scancode") > rig.actions.index(("key_combo", "ctrl", "a"))


def test_type_unicode():
    rig = Rig()
    rig.relay(cfg=Config(relay="type", typing="unicode"))
    assert ("type_unicode", "jrvlv") in rig.actions and "type_scancode" not in rig.names


def test_scancode_mode_sends_unmapped_characters_as_unicode():
    rig = Rig()
    rig.relay(answer="aço", cfg=Config(relay="type"))
    typed = [call for call in rig.actions if call[0].startswith("type_")]
    assert typed == [("type_scancode", "a"), ("type_unicode", "ç"), ("type_scancode", "o")]


def test_submit_enter():
    rig = Rig()
    rig.relay(cfg=Config(submit="enter"))
    assert ("key_combo", "enter") in rig.actions and ("click", 125, 248) not in rig.actions


def test_submit_none():
    rig = Rig()
    rig.relay(cfg=Config(submit="none"))
    assert ("key_combo", "enter") not in rig.actions and ("click", 125, 248) not in rig.actions
    assert rig.actions[-2:] == [("set_cursor_pos", 5, 6), ("set_foreground", 11)]


def test_elevated_target_is_refused_before_any_input():
    rig = Rig(elevated=True)
    assert rig.relay() is RelayResult.NEEDS_ADMIN
    assert rig.names == ["window_at"]


def test_a_known_target_window_is_used_instead_of_whatever_covers_the_point():
    rig = Rig(covered_by=55)
    assert rig.relay(target=77) is RelayResult.SENT
    assert rig.actions[0] == ("set_foreground", 77)
    assert ("set_foreground", 55) not in rig.actions


def test_nothing_is_sent_when_the_target_stays_covered_at_the_input_point():
    rig = Rig(covered_by=55, stays_covered=True)
    assert rig.relay(target=77) is RelayResult.NOT_FOCUSED
    assert not {"click", "key_combo", "type_scancode", "type_unicode", "set_text"} & set(rig.names)
    assert rig.actions[-1] == ("set_foreground", 11)


def test_elevated_target_is_fine_when_we_are_elevated_too():
    rig = Rig(elevated=True, self_elevated=True)
    assert rig.relay() is RelayResult.SENT


def test_no_window_under_the_input_point():
    rig = Rig(target=0)
    assert rig.relay() is RelayResult.NO_WINDOW
    assert rig.names == ["window_at"]


def test_focus_failure_sends_nothing():
    rig = Rig(focus_works=False)
    assert rig.relay() is RelayResult.NOT_FOCUSED
    assert not {"click", "key_combo", "type_scancode", "type_unicode", "set_text", "clear"} & set(rig.names)


def test_target_already_in_front_is_not_refocused_away():
    rig = Rig(previous=77)
    assert rig.relay() is RelayResult.SENT
    assert rig.actions[-1] == ("set_cursor_pos", 5, 6)


def test_delays_use_key_delay_and_wait_before_restoring_the_clipboard():
    rig = Rig()
    rig.relay(cfg=Config(key_delay_ms=30))
    paste = rig.calls.index(("key_combo", "ctrl", "v"))
    assert rig.calls[paste + 1] == ("sleep", 0.1)
    assert sorted(set(rig.sleeps)) == [0.03, 0.1] and rig.sleeps.count(0.1) == 1


def test_paste_settle_time_comes_from_config():
    rig = Rig()
    rig.relay(cfg=Config(paste_settle_ms=400))
    assert rig.calls[rig.calls.index(("key_combo", "ctrl", "v")) + 1] == ("sleep", 0.4)


def test_an_input_error_still_restores_clipboard_pointer_and_focus():
    rig = Rig()

    def boom(*keys):
        raise OSError("SendInput failed")

    rig.inp.key_combo = boom
    with pytest.raises(OSError):
        rig.relay()
    assert rig.actions[-2:] == [("set_cursor_pos", 5, 6), ("set_foreground", 11)]


def test_focus_target_only_changes_foreground():
    rig = Rig()
    assert focus_target(PL, rig.win) is RelayResult.SENT
    assert rig.actions == [("window_at", 100, 153), ("set_foreground", 77)]


def test_focus_target_reports_failure():
    assert focus_target(PL, FakeWindows([], target=0)) is RelayResult.NO_WINDOW
    assert focus_target(PL, FakeWindows([], focus_works=False)) is RelayResult.NOT_FOCUSED


def test_focus_goes_back_to_the_window_named_by_restore_to():
    rig = Rig()
    relay_answer("jrvlv", PL, Config(), rig.inp, rig.win, rig.clip, sleep=lambda s: None, restore_to=42)
    assert rig.actions[-1] == ("set_foreground", 42)


def test_focus_target_uses_a_known_target_window():
    rig = Rig(covered_by=55)
    assert focus_target(PL, rig.win, target=77) is RelayResult.SENT
    assert rig.actions == [("set_foreground", 77)]


INTERACTIVE_PLACEMENT = Placement(Rect(100, 200, 201, 101), Point(100, 200), Point(300, 300))


def test_web_click_maps_normalised_coordinates_to_the_dialog():
    rig = Rig()
    result = rig.interact({"type": "click", "x": 0.5, "y": 1}, INTERACTIVE_PLACEMENT)
    assert result is RelayResult.SENT
    assert rig.actions == [
        ("window_at", 200, 300),
        ("set_foreground", 77),
        ("window_at", 200, 300),
        ("click", 200, 300),
        ("set_cursor_pos", 5, 6),
        ("set_foreground", 11),
    ]


def test_web_drag_is_one_atomic_down_move_up_gesture():
    rig = Rig()
    command = {
        "type": "drag",
        "points": [{"x": 0, "y": 0}, {"x": 0.5, "y": 0.5}, {"x": 1, "y": 1}],
    }
    assert rig.interact(command, INTERACTIVE_PLACEMENT) is RelayResult.SENT
    assert rig.actions == [
        ("window_at", 100, 200),
        ("set_foreground", 77),
        ("window_at", 100, 200),
        ("mouse_down", 100, 200),
        ("mouse_move", 200, 250),
        ("mouse_up", 300, 300),
        ("set_cursor_pos", 5, 6),
        ("set_foreground", 11),
    ]


def test_web_drag_releases_the_mouse_and_restores_the_desktop_after_an_error():
    rig = Rig()

    def boom(x, y):
        raise OSError("SendInput failed")

    rig.inp.mouse_move = boom
    command = {"type": "drag", "points": [{"x": 0, "y": 0}, {"x": 0.5, "y": 0.5}, {"x": 1, "y": 1}]}
    with pytest.raises(OSError):
        rig.interact(command, INTERACTIVE_PLACEMENT)
    assert ("mouse_up", 300, 300) in rig.actions
    assert rig.actions[-2:] == [("set_cursor_pos", 5, 6), ("set_foreground", 11)]


@pytest.mark.parametrize(
    "command",
    [
        {"type": "click", "x": -0.1, "y": 0.5},
        {"type": "click", "x": True, "y": 0.5},
        {"type": "click", "x": float("nan"), "y": 0.5},
        {"type": "drag", "points": [{"x": 0, "y": 0}]},
    ],
)
def test_invalid_web_interaction_is_refused_before_focus_or_input(command):
    rig = Rig()
    with pytest.raises(ValueError):
        rig.interact(command, INTERACTIVE_PLACEMENT)
    assert rig.actions == []


def test_web_interaction_keeps_the_elevation_and_cover_guards():
    elevated = Rig(elevated=True)
    assert elevated.interact({"type": "click", "x": 0, "y": 0}, INTERACTIVE_PLACEMENT) is RelayResult.NEEDS_ADMIN
    assert not {"click", "mouse_down", "mouse_move", "mouse_up"} & set(elevated.names)
    covered = Rig(covered_by=55, stays_covered=True)
    result = covered.interact({"type": "click", "x": 0, "y": 0}, INTERACTIVE_PLACEMENT, target=77)
    assert result is RelayResult.NOT_FOCUSED
    assert not {"click", "mouse_down", "mouse_move", "mouse_up"} & set(covered.names)
