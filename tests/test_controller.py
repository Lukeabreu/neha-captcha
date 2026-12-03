import logging

import numpy as np
import pytest

from neha_captcha.alert import AlertTimer
from neha_captcha.config import Config
from neha_captcha.controller import Controller
from neha_captcha.profiles import Placement, Point, Rect
from neha_captcha.relay import RelayResult
from neha_captcha.watcher import Appeared, Detection, Gone, Missed, Updated

PL = Placement(Rect(0, 0, 10, 10), Point(100, 153), Point(125, 248))


def det(name="daeva"):
    return Detection(name, PL, np.zeros((186, 234, 3), np.uint8), 0.99, 1.0)


class FakePanel:
    def __init__(self):
        self.calls = []
        self.visible = False

    def show(self, title):
        self.calls.append(("show", title))
        self.visible = True

    def hide(self):
        self.calls.append(("hide",))
        self.visible = False

    def update_image(self, bgr):
        self.calls.append(("update_image", bgr.shape))

    def clear(self):
        self.calls.append(("clear",))

    def set_message(self, text):
        self.calls.append(("set_message", text))

    def count(self, name):
        return sum(1 for call in self.calls if call[0] == name)


class Rig:
    def __init__(self, cfg=Config(), result=RelayResult.SENT):
        self.panel = FakePanel()
        self.sounds = 0
        self.relayed = []
        self.targets = []
        self.focused = []
        self.web_commands = []
        self.stays = []
        self.typed = []
        self.web_statuses = []
        self.web_frames = []
        self.sessions = []
        self.now = 0.0
        self.result = result
        self.c = Controller(
            cfg,
            self.panel,
            play_sound=self._sound,
            relay=self._relay,
            focus=self._focus,
            clock=lambda: self.now,
            log=logging.getLogger("test"),
            interact=self._interact,
            type_keys=self._type_keys,
            on_frame=lambda frame_id, detection: self.web_frames.append(
                (frame_id, detection.profile_name if detection else None)
            ),
            on_session=self.sessions.append,
            web_status=self.web_statuses.append,
        )

    def _sound(self):
        self.sounds += 1

    def _relay(self, answer, detection):
        self.relayed.append((answer, detection.placement))
        self.targets.append(detection.hwnd)
        return self.result

    def _focus(self, detection):
        self.focused.append(detection.placement)
        return self.result

    def _interact(self, command, detection, stay):
        self.web_commands.append((command, detection.placement))
        self.stays.append(stay)
        return self.result

    def _type_keys(self, command, detection):
        self.typed.append((command, detection.placement))
        return self.result


def test_alert_timer():
    t = AlertTimer(10)
    assert t.appeared(0.0) is True
    assert t.due(9.9) is False and t.due(10.0) is True and t.due(10.1) is False and t.due(20.0) is True
    t.answered()
    assert t.due(99.0) is False
    t.gone()
    assert t.appeared(100.0) is True and t.due(110.0) is True


def test_alert_timer_zero_never_repeats():
    t = AlertTimer(0)
    assert t.appeared(0.0) is True and t.due(1000.0) is False


def test_appear_plays_sound_and_shows_panel_with_image():
    rig = Rig()
    rig.c.handle([Appeared(det())])
    assert rig.sounds == 1 and rig.panel.visible
    assert ("show", "daeva") in rig.panel.calls and ("update_image", (186, 234, 3)) in rig.panel.calls


def test_update_refreshes_image_without_replaying_sound():
    rig = Rig()
    rig.c.handle([Appeared(det())])
    rig.c.handle([Updated(det())])
    assert rig.sounds == 1 and rig.panel.count("update_image") == 2 and rig.panel.count("show") == 1


def test_sound_repeats_every_ten_seconds_until_answered():
    rig = Rig()
    rig.c.handle([Appeared(det())])
    rig.now = 9.9
    rig.c.handle([Updated(det())])
    assert rig.sounds == 1
    rig.now = 10.0
    rig.c.handle([Updated(det())])
    assert rig.sounds == 2
    rig.c.submit("jrvlv")
    rig.now = 25.0
    rig.c.handle([Updated(det())])
    assert rig.sounds == 2


def test_gone_hides_and_clears():
    rig = Rig()
    rig.c.handle([Appeared(det())])
    rig.c.handle([Gone("daeva")])
    assert not rig.panel.visible and rig.panel.calls[-2:] == [("hide",), ("clear",)]


def test_submit_relays_and_clears_field():
    rig = Rig()
    rig.c.handle([Appeared(det())])
    rig.c.submit("jrvlv")
    assert rig.relayed == [("jrvlv", PL)] and rig.panel.calls[-1] == ("clear",) and rig.panel.visible


def test_submit_trims_whitespace():
    rig = Rig()
    rig.c.handle([Appeared(det())])
    rig.c.submit("  jrvlv \n")
    assert rig.relayed == [("jrvlv", PL)]


@pytest.mark.parametrize("blank", ["", "   "])
def test_submit_with_blank_answer_does_nothing(blank):
    rig = Rig()
    rig.c.handle([Appeared(det())])
    rig.c.submit(blank)
    assert rig.relayed == []


def test_submit_after_the_dialog_is_gone_sends_nothing():
    rig = Rig()
    rig.c.handle([Appeared(det())])
    rig.c.handle([Gone("daeva")])
    rig.c.submit("jrvlv")
    assert rig.relayed == [] and not rig.panel.visible


def test_submit_uses_the_latest_placement():
    moved = Detection("daeva", Placement(Rect(5, 5, 10, 10), Point(300, 400), Point(310, 500)), det().crop, 0.99, 1.0)
    rig = Rig()
    rig.c.handle([Appeared(det())])
    rig.c.handle([Updated(moved)])
    rig.c.submit("jrvlv")
    assert rig.relayed[0][1].input == Point(300, 400)


@pytest.mark.parametrize(
    "result,message",
    [
        (RelayResult.NEEDS_ADMIN, "run neha-captcha as administrator"),
        (RelayResult.NO_WINDOW, "could not focus the window"),
        (RelayResult.NOT_FOCUSED, "could not focus the window"),
    ],
)
def test_relay_failure_shows_message_and_keeps_answer(result, message):
    rig = Rig(result=result)
    rig.c.handle([Appeared(det())])
    before = rig.panel.count("clear")
    rig.c.submit("jrvlv")
    assert ("set_message", message) in rig.panel.calls and rig.panel.count("clear") == before


def test_relay_exception_shows_message_and_does_not_escape():
    rig = Rig()
    rig.c.handle([Appeared(det())])

    def boom(answer, placement):
        raise OSError("SendInput failed")

    rig.c._relay = boom
    rig.c.submit("jrvlv")
    assert ("set_message", "could not send the answer, see the log") in rig.panel.calls


def test_failed_relay_keeps_the_sound_repeating():
    rig = Rig(result=RelayResult.NOT_FOCUSED)
    rig.c.handle([Appeared(det())])
    rig.c.submit("jrvlv")
    rig.now = 10.0
    rig.c.handle([Updated(det())])
    assert rig.sounds == 2


def test_dismiss_hides_until_next_appearance():
    rig = Rig()
    rig.c.handle([Appeared(det())])
    rig.c.dismiss()
    rig.now = 30.0
    rig.c.handle([Updated(det())])
    assert not rig.panel.visible and rig.sounds == 1
    rig.c.handle([Gone("daeva")])
    rig.c.handle([Appeared(det())])
    assert rig.panel.visible and rig.sounds == 2


def test_hotkey_goes_to_the_window_without_relaying_input():
    rig = Rig()
    rig.c.handle([Appeared(det())])
    rig.c.hotkey()
    assert rig.focused == [PL] and rig.relayed == []


def test_hotkey_does_not_reopen_a_dismissed_panel():
    rig = Rig()
    rig.c.handle([Appeared(det())])
    rig.c.dismiss()
    rig.c.hotkey()
    assert not rig.panel.visible and rig.focused == [PL]


def test_focus_mode_failure_shows_message():
    rig = Rig(cfg=Config(relay="focus"), result=RelayResult.NOT_FOCUSED)
    rig.c.handle([Appeared(det())])
    rig.c.hotkey()
    assert ("set_message", "could not focus the window") in rig.panel.calls


def test_hotkey_without_a_dialog_does_nothing():
    rig = Rig()
    rig.c.hotkey()
    assert rig.panel.calls == [] and rig.focused == []


def test_paused_ignores_events_and_hides():
    rig = Rig()
    rig.c.handle([Appeared(det())])
    rig.c.paused = True
    assert not rig.panel.visible
    rig.c.handle([Updated(det())])
    assert not rig.panel.visible and rig.sounds == 1
    rig.c.paused = False
    rig.c.handle([Updated(det())])
    assert rig.panel.visible


def test_second_profile_is_ignored_until_the_first_is_gone():
    rig = Rig()
    rig.c.handle([Appeared(det("daeva")), Appeared(det("other"))])
    assert rig.panel.count("show") == 1 and ("show", "daeva") in rig.panel.calls
    rig.c.handle([Gone("other")])
    assert rig.panel.visible
    rig.c.handle([Gone("daeva"), Updated(det("other"))])
    assert ("show", "other") in rig.panel.calls and rig.panel.visible


def test_answer_never_reaches_the_log(caplog):
    caplog.set_level(logging.DEBUG)
    rig = Rig()
    rig.c.handle([Appeared(det())])
    rig.c.submit("jrvlv")
    assert "jrvlv" not in caplog.text and "relay" in caplog.text


def test_submit_while_the_dialog_is_missing_sends_nothing_and_says_so():
    rig = Rig()
    rig.c.handle([Appeared(det())])
    rig.c.handle([Missed("daeva")])
    rig.c.submit("jrvlv")
    assert rig.relayed == [] and ("set_message", "the dialog is not on screen right now") in rig.panel.calls
    rig.c.handle([Updated(det())])
    rig.c.submit("jrvlv")
    assert rig.relayed == [("jrvlv", PL)]


def test_a_miss_for_another_profile_does_not_block_submit():
    rig = Rig()
    rig.c.handle([Appeared(det())])
    rig.c.handle([Missed("other")])
    rig.c.submit("jrvlv")
    assert rig.relayed == [("jrvlv", PL)]


def test_relay_gets_the_window_the_dialog_was_captured_from():
    rig = Rig()
    rig.c.handle([Appeared(Detection("daeva", PL, det().crop, 0.99, 1.0, hwnd=42))])
    rig.c.submit("jrvlv")
    assert rig.targets == [42]


def test_web_frames_get_fresh_ids_and_commands_use_the_latest_detection():
    rig = Rig()
    rig.c.handle([Appeared(det())])
    rig.c.web_input({"type": "click", "frame_id": 1, "x": 0.2, "y": 0.3})
    moved = Detection("daeva", Placement(Rect(5, 5, 10, 10), Point(300, 400), Point(310, 500)), det().crop, 0.99, 1.0)
    rig.c.handle([Updated(moved)])
    rig.c.web_input({"type": "click", "frame_id": 2, "x": 0.2, "y": 0.3})
    assert [command[1] for command in rig.web_commands] == [PL, moved.placement]
    assert rig.web_frames[:2] == [(1, "daeva"), (2, "daeva")]
    assert rig.web_statuses == ["sent", "sent"]


MOVED = Placement(Rect(5, 5, 10, 10), Point(300, 400), Point(310, 500))


def test_web_command_for_an_old_frame_is_rejected_after_the_dialog_moves():
    rig = Rig()
    rig.c.handle([Appeared(det()), Updated(Detection("daeva", MOVED, det().crop, 0.99, 1.0))])
    rig.c.web_input({"type": "click", "frame_id": 1, "x": 0.2, "y": 0.3})
    assert rig.web_commands == [] and rig.web_statuses == ["stale"]


def test_web_command_for_an_earlier_frame_is_relayed_while_the_dialog_stays_put():
    # A new frame goes out on every check, so a tap usually names one that is a check or two old.
    rig = Rig()
    rig.c.handle([Appeared(det()), Updated(det()), Updated(det())])
    rig.c.web_input({"type": "click", "frame_id": 1, "x": 0.2, "y": 0.3})
    assert [command[1] for command in rig.web_commands] == [PL]
    assert rig.web_statuses == ["sent"]


def test_web_command_from_before_a_move_stays_rejected_after_later_frames():
    rig = Rig()
    moved = Detection("daeva", MOVED, det().crop, 0.99, 1.0)
    rig.c.handle([Appeared(det()), Updated(moved), Updated(moved)])
    rig.c.web_input({"type": "click", "frame_id": 1, "x": 0.2, "y": 0.3})
    rig.c.web_input({"type": "click", "frame_id": 2, "x": 0.2, "y": 0.3})
    assert [command[1] for command in rig.web_commands] == [MOVED]
    assert rig.web_statuses == ["stale", "sent"]


@pytest.mark.parametrize("frame_id", [4, 0, -1, None, "1", 1.0])
def test_web_command_for_a_frame_that_was_never_sent_is_rejected(frame_id):
    rig = Rig()
    rig.c.handle([Appeared(det()), Updated(det())])
    rig.c.web_input({"type": "click", "frame_id": frame_id, "x": 0.2, "y": 0.3})
    assert rig.web_commands == [] and rig.web_statuses == ["stale"]


def test_web_command_from_an_earlier_session_is_rejected():
    rig = Rig()
    rig.c.handle([Appeared(det())])
    rig.c.handle([Gone("daeva")])
    rig.c.handle([Appeared(det())])
    rig.c.web_input({"type": "click", "frame_id": 1, "x": 0.2, "y": 0.3})
    assert rig.web_commands == [] and rig.web_statuses == ["stale"]


def test_web_command_is_rejected_when_the_latest_check_missed_or_went_gone():
    rig = Rig()
    rig.c.handle([Appeared(det()), Missed("daeva")])
    rig.c.web_input({"type": "click", "frame_id": 1, "x": 0.2, "y": 0.3})
    rig.c.handle([Updated(det())])
    rig.c.handle([Gone("daeva")])
    rig.c.web_input({"type": "click", "frame_id": 2, "x": 0.2, "y": 0.3})
    assert rig.web_commands == [] and rig.web_statuses == ["stale", "stale"]
    assert rig.web_frames[-1] == (None, None)


def test_web_answer_uses_the_existing_relay_without_logging_the_answer(caplog):
    caplog.set_level(logging.DEBUG)
    rig = Rig()
    rig.c.handle([Appeared(det())])
    rig.c.web_input({"type": "answer", "frame_id": 1, "answer": "jrvlv"})
    assert rig.relayed == [("jrvlv", PL)] and rig.web_statuses == ["sent"]
    assert "jrvlv" not in caplog.text


def test_focus_mode_keeps_the_web_view_read_only():
    rig = Rig(cfg=Config(relay="focus"))
    rig.c.handle([Appeared(det())])
    rig.c.web_input({"type": "answer", "frame_id": 1, "answer": "jrvlv"})
    rig.c.web_input({"type": "click", "frame_id": 1, "x": 0.2, "y": 0.3})
    assert rig.relayed == [] and rig.web_commands == []
    assert rig.web_statuses == ["focus_mode", "focus_mode"]


def test_streaming_keeps_the_desktop_panel_primary():
    rig = Rig()
    rig.c.handle([Appeared(det()), Updated(det())])
    assert rig.sounds == 1 and rig.web_frames == [(1, "daeva"), (2, "daeva")]
    assert rig.panel.visible and rig.panel.count("update_image") == 2


def test_mobile_session_ignores_transient_misses_and_ends_only_when_gone():
    rig = Rig()
    rig.c.handle([Appeared(det()), Updated(det()), Missed("daeva"), Updated(det())])
    assert rig.sessions == ["appeared"]
    rig.c.handle([Gone("daeva"), Appeared(det())])
    assert rig.sessions == ["appeared", "gone", "appeared"]


def test_mobile_command_rechecks_the_switch_on_the_tk_thread():
    rig = Rig(cfg=Config(interactive_view=False))
    replies = []
    rig.c.handle([Appeared(det())])
    rig.c.mobile_input({"type": "click", "frame_id": 1, "x": 0.2, "y": 0.3}, replies.append)
    assert rig.web_commands == [] and replies == ["stream_off"]

    rig = Rig(cfg=Config(interactive_view=True))
    rig.c.handle([Appeared(det())])
    rig.c.mobile_input({"type": "click", "frame_id": 1, "x": 0.2, "y": 0.3}, replies.append)
    assert len(rig.web_commands) == 1 and replies[-1] == "sent"


def test_a_phone_gesture_keeps_the_focus_and_a_local_view_gesture_gives_it_back():
    rig = Rig(cfg=Config(interactive_view=True))
    rig.c.handle([Appeared(det())])
    click = {"type": "click", "frame_id": 1, "x": 0.2, "y": 0.3}
    rig.c.mobile_input(click, lambda status: None)
    rig.c.web_input(click)
    assert rig.stays == [True, False]


def test_a_phone_types_live_and_focuses_the_answer_field():
    rig = Rig(cfg=Config(interactive_view=True))
    replies = []
    rig.c.handle([Appeared(det())])
    rig.c.mobile_input({"type": "focus_input", "frame_id": 1}, replies.append)
    rig.c.mobile_input({"type": "text", "frame_id": 1, "text": "ab"}, replies.append)
    rig.c.mobile_input({"type": "key", "frame_id": 1, "key": "enter"}, replies.append)
    rig.c.mobile_input({"type": "confirm", "frame_id": 1}, replies.append)
    assert replies == ["sent", "sent", "sent", "sent"]
    assert [command["type"] for command, _ in rig.web_commands] == ["focus_input", "confirm"]
    assert rig.stays == [True, True]
    assert [command["type"] for command, _ in rig.typed] == ["text", "key"]
    assert rig.relayed == [] and rig.panel.visible


def test_live_typing_obeys_the_frame_the_switch_and_focus_mode():
    off = Rig(cfg=Config(interactive_view=False))
    replies = []
    off.c.handle([Appeared(det())])
    off.c.mobile_input({"type": "text", "frame_id": 1, "text": "a"}, replies.append)
    stale = Rig(cfg=Config(interactive_view=True))
    stale.c.handle([Appeared(det())])
    stale.c.mobile_input({"type": "text", "frame_id": 7, "text": "a"}, replies.append)
    focus = Rig(cfg=Config(interactive_view=True, relay="focus"))
    focus.c.handle([Appeared(det())])
    focus.c.mobile_input({"type": "key", "frame_id": 1, "key": "enter"}, replies.append)
    assert replies == ["stream_off", "stale", "focus_mode"]
    assert off.typed == stale.typed == focus.typed == []


def test_the_local_view_cannot_type_live_into_the_game():
    rig = Rig(cfg=Config(interactive_view=True))
    rig.c.handle([Appeared(det())])
    for command in (
        {"type": "text", "frame_id": 1, "text": "a"},
        {"type": "key", "frame_id": 1, "key": "enter"},
        {"type": "focus_input", "frame_id": 1},
        {"type": "confirm", "frame_id": 1},
    ):
        rig.c.web_input(command)
    assert rig.typed == [] and rig.web_commands == [] and rig.web_statuses == ["invalid"] * 4


def test_a_live_typing_failure_is_reported_without_the_text(caplog):
    rig = Rig(cfg=Config(interactive_view=True))

    def boom(command, detection):
        raise OSError("SendInput was blocked")

    rig.c._type_keys = boom
    replies = []
    rig.c.handle([Appeared(det())])
    rig.c.mobile_input({"type": "text", "frame_id": 1, "text": "s3cret"}, replies.append)
    assert replies == ["error"] and "s3cret" not in caplog.text
