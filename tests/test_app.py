import logging
import queue
import wave
from pathlib import Path

import cv2
import numpy as np
from helpers import FakeSource, desktop_with_dialog, empty_desktop

from fakes import FakeInput
from neha_captcha.app import MACRO_KEY_HOLD_S, App, ActionPump, build_watcher, main, select_profiles, selfcheck
from neha_captcha.capture import Frame, GuardedSource, ScreenSource, WindowSource
from neha_captcha.config import Config
from neha_captcha.debug import save_debug_frame
from neha_captcha.detect import Match
from neha_captcha.profiles import load_profile

DAEVA = load_profile(Path("profiles/daeva"))
EMPTY = [[Frame(empty_desktop(), 0, 0)]]


def test_selfcheck_passes_from_the_repo(tmp_path):
    assert selfcheck(tmp_path, Path("."), source=FakeSource(EMPTY)) == 0
    assert (tmp_path / "config.toml").exists()
    assert "selfcheck ok" in (tmp_path / "neha-captcha.log").read_text()


def test_selfcheck_fails_without_bundled_profiles(tmp_path):
    assert selfcheck(tmp_path, tmp_path, source=FakeSource(EMPTY)) == 1
    assert "selfcheck failed" in (tmp_path / "neha-captcha.log").read_text()


def test_selfcheck_fails_when_capture_fails(tmp_path):
    assert selfcheck(tmp_path, Path("."), source=FakeSource([RuntimeError("no display")])) == 1


def test_main_selfcheck_flag_returns_its_code(tmp_path, monkeypatch):
    monkeypatch.setattr("neha_captcha.app.app_dir", lambda: tmp_path)
    monkeypatch.setattr("neha_captcha.app.resource_dir", lambda: tmp_path)
    assert main(["--selfcheck"]) == 1


def test_debug_frame_is_written_and_overwritten(tmp_path):
    frame = Frame(desktop_with_dialog(1920, 1080, 700, 300, 1.0), 0, 0)
    path = save_debug_frame(tmp_path / "debug", "daeva", frame, Match(745, 304, 1.0, 0.99), DAEVA)
    assert path == tmp_path / "debug" / "daeva.png" and cv2.imread(str(path)).shape == (1080, 1920, 3)
    marked = cv2.imread(str(path))
    assert (marked != frame.image).any()
    save_debug_frame(tmp_path / "debug", "daeva", frame, None, DAEVA)
    assert len(list((tmp_path / "debug").iterdir())) == 1
    assert (cv2.imread(str(path)) == frame.image).all()


def test_debug_config_wires_the_debug_sink(tmp_path):
    w = build_watcher(Config(debug=True), [DAEVA], tmp_path, logging.getLogger("t"))
    w.source = FakeSource(EMPTY)
    w.tick()
    assert (tmp_path / "daeva.png").exists()


def test_no_debug_sink_by_default(tmp_path):
    w = build_watcher(Config(), [DAEVA], tmp_path, logging.getLogger("t"))
    w.source = FakeSource(EMPTY)
    w.tick()
    assert list(tmp_path.iterdir()) == []


def test_capture_setting_picks_the_source():
    log = logging.getLogger("t")
    screen = build_watcher(Config(), [DAEVA], None, log).source
    assert isinstance(screen, GuardedSource) and isinstance(screen.make_source(), ScreenSource)
    finder = (lambda title: 0, lambda hwnd: None)
    w = build_watcher(Config(capture="window", window_title="game"), [DAEVA], None, log, window_api=finder)
    inner = w.source.make_source()
    assert isinstance(w.source, GuardedSource) and isinstance(inner, WindowSource)
    assert inner.title == "game" and w.search == "center"


def test_alert_wav_is_bundled():
    with wave.open("assets/alert.wav") as f:
        assert f.getnframes() > 0


def test_main_off_windows_says_so(capsys):
    import sys

    if sys.platform == "win32":
        return
    assert main([]) == 1
    assert "runs on Windows only" in capsys.readouterr().out


def test_selfcheck_fails_when_detection_cannot_run(tmp_path):
    broken = [[Frame(np.zeros((10, 10), np.uint8), 0, 0)]]
    assert selfcheck(tmp_path, Path("."), source=FakeSource(broken)) == 1


def test_unknown_profile_names_warn_and_fall_back_to_all(caplog):
    log = logging.getLogger("t")
    chosen = select_profiles(Path("profiles"), None, ("deava",), log)
    assert [p.name for p in chosen] == ["daeva"]
    assert "'deava'" in caplog.text and "watching every profile" in caplog.text


def test_known_profile_names_are_honoured(caplog):
    chosen = select_profiles(Path("profiles"), None, ("daeva", "nope"), logging.getLogger("t"))
    assert [p.name for p in chosen] == ["daeva"] and "'nope'" in caplog.text


class FakeMacroPanel:
    def __init__(self):
        self.paused = None
        self.messages = []

    def set_macro_paused(self, paused):
        self.paused = paused

    def set_message(self, text):
        self.messages.append(text)


class FakeMacroMobile:
    def __init__(self):
        self.macro = None

    def set_macro(self, macro):
        self.macro = macro


def macro_app(inputs, hotkey="ctrl+alt+g"):
    app = App.__new__(App)
    app.cfg = Config(macro_hotkey=hotkey)
    app._inputs = inputs
    app._macro_paused = False
    app.panel = FakeMacroPanel()
    app.mobile = FakeMacroMobile()
    app.log = logging.getLogger("t")
    return app


def test_macro_button_sends_the_configured_combo_and_alternates_only_after_success():
    calls = []
    app = macro_app(FakeInput(calls))
    app._toggle_macro()
    assert calls == [("key_combo", "ctrl", "alt", "g")]
    assert app._macro_paused is True and app.panel.paused is True
    assert "check the macro tool" in app.panel.messages[-1]

    app._toggle_macro()
    assert calls == [("key_combo", "ctrl", "alt", "g"), ("key_combo", "ctrl", "alt", "g")]
    assert app._macro_paused is False and app.panel.paused is False


def test_macro_button_keeps_state_and_reports_a_failed_send(caplog):
    class BlockedInput(FakeInput):
        def key_combo(self, *keys, hold_s=0.0):
            raise OSError("SendInput was blocked")

    app = macro_app(BlockedInput([]))
    replies = []
    app._toggle_macro(replies.append)
    assert app._macro_paused is False and app.panel.paused is None
    assert "not sent" in app.panel.messages[-1] and "SendInput was blocked" in caplog.text
    assert replies == ["error"] and app.mobile.macro is None


def test_a_phone_toggle_presses_the_key_and_tells_every_phone_the_new_state():
    calls = []
    app = macro_app(FakeInput(calls))
    replies = []
    app._toggle_macro(replies.append)
    assert calls == [("key_combo", "ctrl", "alt", "g")]
    assert replies == ["sent"] and app.mobile.macro == "paused" and app.panel.paused is True
    app._toggle_macro(replies.append)
    assert replies == ["sent", "sent"] and app.mobile.macro == "running"


def test_a_phone_toggle_can_send_a_mouse_hotkey():
    calls = []
    app = macro_app(FakeInput(calls), hotkey="ctrl+mouse4")
    app._toggle_macro()
    assert calls == [("key_combo", "ctrl", "mouse4")]


def test_a_phone_toggle_without_a_configured_key_presses_nothing():
    calls = []
    app = macro_app(FakeInput(calls), hotkey="")
    replies = []
    app._toggle_macro(replies.append)
    assert calls == [] and replies == ["macro_off"] and app._macro_paused is False


def test_the_macro_key_is_held_long_enough_for_a_polling_macro_tool():
    holds = []

    class HoldInput(FakeInput):
        def key_combo(self, *keys, hold_s=0.0):
            holds.append(hold_s)

    macro_app(HoldInput([]))._toggle_macro()
    assert holds == [MACRO_KEY_HOLD_S] and holds[0] >= 0.03


def test_a_queued_phone_macro_toggle_runs_on_the_action_pump():
    actions = queue.Queue()
    seen = []
    pump = ActionPump(actions, FakeController(), logging.getLogger("t"), on_macro=seen.append)
    reply = object()
    actions.put(("macro_toggle", reply))
    assert pump.process() is True and seen == [reply]


class FakeController:
    def __init__(self):
        self.paused = False
        self.seen = []

    def handle(self, events):
        if events == "boom":
            raise RuntimeError("panel exploded")
        self.seen.append(("events", events))

    def hotkey(self):
        self.seen.append(("hotkey",))

    def web_input(self, command):
        self.seen.append(("web_input", command))

    def mobile_input(self, command, reply):
        self.seen.append(("mobile_input", command))
        reply("stream_off")


def pump_with(*items):
    actions = queue.Queue()
    for item in items:
        actions.put(item)
    controller = FakeController()
    changes = []
    pump = ActionPump(actions, controller, logging.getLogger("t"), on_pause_changed=lambda: changes.append(controller.paused))
    return pump, controller, changes


def test_pump_dispatches_actions_in_order():
    pump, controller, _ = pump_with(("events", ["e"]), ("hotkey", None))
    assert pump.process() is True
    assert controller.seen == [("events", ["e"]), ("hotkey",)]


def test_pump_survives_a_failing_action_and_runs_the_rest(caplog):
    pump, controller, _ = pump_with(("events", "boom"), ("hotkey", None))
    assert pump.process() is True
    assert controller.seen == [("hotkey",)] and "panel exploded" in caplog.text


def test_pump_toggles_pause_and_reports_the_new_state():
    pump, controller, changes = pump_with(("pause", None))
    pump.process()
    assert controller.paused is True and changes == [True]


def test_pump_returns_false_on_quit_and_leaves_later_actions():
    pump, controller, _ = pump_with(("quit", None), ("hotkey", None))
    assert pump.process() is False and controller.seen == []


def test_pump_hands_an_update_to_its_callback():
    from neha_captcha.update import Release

    actions = queue.Queue()
    actions.put(("update", Release("v0.2.0", "u")))
    seen = []
    pump = ActionPump(actions, FakeController(), logging.getLogger("t"), on_update=seen.append)
    assert pump.process() is True and seen == [Release("v0.2.0", "u")]


def test_version_is_the_same_everywhere():
    import tomllib

    import neha_captcha

    project = tomllib.loads(Path("pyproject.toml").read_text())["project"]
    assert project["version"] == neha_captcha.__version__ == "0.6.8"


def test_only_an_installed_public_copy_can_run_the_updater(tmp_path):
    app = App.__new__(App)
    app.base = tmp_path
    app.cfg = Config()
    assert app._can_install_update() is False
    (tmp_path / "installed.flag").touch()
    assert app._can_install_update() is True
    app.cfg = Config(github_token="private")
    assert app._can_install_update() is False


def test_the_downloaded_installer_is_started_and_the_app_closes(tmp_path, monkeypatch):
    from neha_captcha.update import Release

    class Root:
        stopped = False

        def quit(self):
            self.stopped = True

    started = []
    monkeypatch.setattr("neha_captcha.app.subprocess.Popen", lambda args: started.append(args))
    app = App.__new__(App)
    app.log = logging.getLogger("t")
    app.root = Root()
    app._newer = Release("v9.0.0", "u")
    path = tmp_path / "neha-captcha-setup.exe"
    app._install_update(path)
    assert started == [[str(path), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]]
    assert app.root.stopped is True


def test_check_update_now_logs_a_newer_release(tmp_path):
    from neha_captcha.app import check_update_now
    from neha_captcha.update import Release

    code = check_update_now(tmp_path, fetch=lambda repo, token: Release("v99.0.0", "https://github.com/a/b/releases/tag/v99.0.0"))
    log = (tmp_path / "neha-captcha.log").read_text()
    assert code == 0 and "v99.0.0 is available" in log


def test_check_update_now_logs_when_current(tmp_path):
    from neha_captcha.app import check_update_now
    from neha_captcha.update import Release

    code = check_update_now(tmp_path, fetch=lambda repo, token: Release("v0.0.1", "u"))
    assert code == 0 and "is the newest" in (tmp_path / "neha-captcha.log").read_text()


def test_check_update_now_reports_failure_without_the_token(tmp_path):
    from neha_captcha.app import check_update_now
    from neha_captcha.update import UpdateError

    (tmp_path / "config.toml").write_text('github_token = "sekret"\n')

    def fetch(repo, token):
        assert token == "sekret"
        raise UpdateError("GitHub could not be reached: offline")

    code = check_update_now(tmp_path, fetch=fetch)
    log = (tmp_path / "neha-captcha.log").read_text()
    assert code == 1 and "offline" in log and "sekret" not in log


def test_pump_opens_settings_on_request():
    actions = queue.Queue()
    actions.put(("settings", None))
    opened = []
    pump = ActionPump(actions, FakeController(), logging.getLogger("t"), on_settings=lambda: opened.append(1))
    assert pump.process() is True and opened == [1]


def test_pump_applies_web_settings_and_pairing_on_the_ui_thread():
    saved = []
    paired = []
    actions = queue.Queue()
    cfg = Config(relay="focus")
    actions.put(("settings_save", cfg))
    actions.put(("pair", None))
    pump = ActionPump(
        actions, FakeController(), logging.getLogger("t"),
        on_settings_save=saved.append, on_pair=lambda: paired.append(True),
    )
    assert pump.process() is True and saved == [cfg] and paired == [True]


def test_pump_uses_the_controller_it_currently_has():
    actions = queue.Queue()
    first, second = FakeController(), FakeController()
    pump = ActionPump(actions, first, logging.getLogger("t"))
    pump.controller = second
    actions.put(("hotkey", None))
    pump.process()
    assert first.seen == [] and second.seen == [("hotkey",)]


def test_crash_reporting_writes_python_errors_from_any_thread_to_the_log(tmp_path):
    import threading

    from neha_captcha.app import close_logging, install_crash_reporting, setup_logging

    log = setup_logging(tmp_path)
    previous = threading.excepthook
    try:
        crash_file = install_crash_reporting(tmp_path, log)

        def boom():
            raise RuntimeError("thread exploded")

        thread = threading.Thread(target=boom, name="doomed")
        thread.start()
        thread.join()
    finally:
        threading.excepthook = previous
        import faulthandler

        faulthandler.disable()
        crash_file.close()
        close_logging(log)
    text = (tmp_path / "neha-captcha.log").read_text()
    assert "thread exploded" in text and "doomed" in text
    assert (tmp_path / "neha-captcha-crash.log").exists()


def test_lost_frames_are_saved_as_small_pictures_named_after_their_area(tmp_path):
    import datetime

    from neha_captcha.debug import save_lost_frames

    captured = [Frame(empty_desktop(2560, 1440), 0, 0), Frame(empty_desktop(1920, 1080), -1920, 360)]
    when = datetime.datetime(2026, 11, 30, 15, 8, 38)
    paths = save_lost_frames(tmp_path, "daeva", captured, when)
    assert [p.name for p in paths] == [
        "lost-20261130-150838-daeva-1-2560x1440-at-0_0.jpg",
        "lost-20261130-150838-daeva-2-1920x1080-at-m1920_360.jpg",
    ]
    assert cv2.imread(str(paths[0])).shape == (1440, 2560, 3) and paths[0].stat().st_size < 400_000


def test_only_the_latest_lost_events_are_kept(tmp_path):
    import datetime

    from neha_captcha.debug import save_lost_frames

    captured = [Frame(empty_desktop(320, 200), 0, 0), Frame(empty_desktop(320, 200), 320, 0)]
    for minute in range(7):
        save_lost_frames(tmp_path, "daeva", captured, datetime.datetime(2026, 11, 30, 15, minute, 0), keep=3)
    names = sorted(p.name for p in tmp_path.iterdir())
    assert len(names) == 6 and names[0].startswith("lost-20261130-150400") and names[-1].startswith("lost-20261130-150600")


def test_lost_pictures_are_only_wired_in_debug_mode(tmp_path):
    log = logging.getLogger("t")
    assert build_watcher(Config(), [DAEVA], tmp_path, log).on_lost is None
    assert build_watcher(Config(debug=True), [DAEVA], tmp_path, log).on_lost is not None
    assert build_watcher(Config(debug=True), [DAEVA], None, log).on_lost is None


class FakeTray:
    def __init__(self, states):
        self.states = list(states)
        self.calls = 0

    def ensure(self):
        self.calls += 1
        return self.states.pop(0) if len(self.states) > 1 else self.states[0]


def test_tray_keeper_checks_on_its_interval_only():
    from neha_captcha.app import TrayKeeper

    tray = FakeTray(["present"])
    keeper = TrayKeeper(tray, logging.getLogger("t"), every_s=5)
    for now in (0.0, 1.0, 4.9, 5.0, 5.1, 10.0):
        keeper.tick(now)
    assert tray.calls == 2


def test_tray_keeper_gives_the_icon_one_interval_to_appear_before_checking(caplog):
    from neha_captcha.app import TrayKeeper

    tray = FakeTray(["missing", "present"])
    keeper = TrayKeeper(tray, logging.getLogger("t"), every_s=5)
    keeper.tick(100.0)
    keeper.tick(104.0)
    assert tray.calls == 0 and caplog.text == ""


def test_tray_keeper_logs_when_the_icon_had_to_be_put_back(caplog):
    from neha_captcha.app import TrayKeeper

    keeper = TrayKeeper(FakeTray(["present", "added", "present"]), logging.getLogger("t"), every_s=1)
    for now in (0.0, 1.0, 2.0):
        keeper.tick(now)
    assert caplog.text.count("tray icon was gone and has been put back") == 1


def test_tray_keeper_logs_a_missing_icon_once_and_its_return(caplog):
    from neha_captcha.app import TrayKeeper

    caplog.set_level(logging.INFO)
    keeper = TrayKeeper(FakeTray(["missing", "missing", "missing", "added"]), logging.getLogger("t"), every_s=1)
    for now in (0.0, 1.0, 2.0, 3.0, 4.0):
        keeper.tick(now)
    assert caplog.text.count("tray icon could not be shown") == 1
    assert caplog.text.count("tray icon was gone and has been put back") == 1


def test_tray_keeper_survives_an_error_from_the_icon(caplog):
    from neha_captcha.app import TrayKeeper

    class Broken:
        def ensure(self):
            raise OSError("shell is restarting")

    keeper = TrayKeeper(Broken(), logging.getLogger("t"), every_s=1)
    for now in (0.0, 1.0, 2.0, 3.0):
        keeper.tick(now)
    assert caplog.text.count("shell is restarting") == 1


def test_pump_runs_web_input_on_the_tk_action_queue():
    command = {"type": "click", "frame_id": 1, "x": 0.2, "y": 0.3}
    pump, controller, _ = pump_with(("web_input", command))
    assert pump.process() is True
    assert controller.seen == [("web_input", command)]


def test_pump_runs_mobile_input_and_its_reply_on_the_tk_action_queue():
    command = {"type": "answer", "frame_id": 1, "answer": "abc"}
    replies = []
    pump, controller, _ = pump_with(("mobile_input", (command, replies.append)))
    assert pump.process() is True
    assert controller.seen == [("mobile_input", command)] and replies == ["stream_off"]
