import logging
import wave
from pathlib import Path

import cv2
from helpers import FakeSource, desktop_with_dialog, empty_desktop

from neha_captcha.app import build_watcher, main, selfcheck
from neha_captcha.capture import Frame, ScreenSource, WindowSource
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
    assert isinstance(build_watcher(Config(), [DAEVA], None, log).source, ScreenSource)
    finder = (lambda title: 0, lambda hwnd: None)
    w = build_watcher(Config(capture="window", window_title="game"), [DAEVA], None, log, window_api=finder)
    assert isinstance(w.source, WindowSource) and w.source.title == "game" and w.search == "center"


def test_alert_wav_is_bundled():
    with wave.open("assets/alert.wav") as f:
        assert f.getnframes() > 0


def test_main_off_windows_says_so(capsys):
    import sys

    if sys.platform == "win32":
        return
    assert main([]) == 1
    assert "runs on Windows only" in capsys.readouterr().out
