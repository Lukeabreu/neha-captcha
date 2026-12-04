import dataclasses
import json
import urllib.error
import urllib.request

import pytest

from neha_captcha import __version__
from neha_captcha.config import Config
from neha_captcha.settings import FIELDS, SettingsWindow
from neha_captcha.update import Release


def make_settings(cfg=Config(), on_pair=None, log_path=None, **options):
    saved = []
    window = SettingsWindow(cfg, saved.append, on_pair=on_pair, log_path=log_path, web_dir=None, **options)
    return window, saved


def request(window, path="", body=None, host=None):
    headers = {"Host": host} if host else {}
    data = json.dumps(body).encode() if body is not None else None
    if data:
        headers["Content-Type"] = "application/json"
    return urllib.request.urlopen(urllib.request.Request(window.url + path, data=data, headers=headers), timeout=3)


def post(window, path, body):
    return request(window, path, body)


@pytest.fixture
def settings():
    window, saved = make_settings()
    yield window, saved
    window.cancel()


def test_every_setting_has_a_control_and_nothing_else_does():
    assert sorted(field.key for field in FIELDS) == sorted(f.name for f in dataclasses.fields(Config))


def test_choice_fields_offer_exactly_the_allowed_values():
    choices = {field.key: field.choices for field in FIELDS if field.kind == "choice"}
    assert choices == {
        "capture": ("screen", "window"),
        "search": ("center", "full"),
        "relay": ("paste", "type", "focus"),
        "submit": ("click", "enter", "none"),
        "typing": ("scancode", "unicode"),
    }


def test_state_contains_the_current_values_and_field_metadata():
    cfg = Config(interval_ms=250, relay="type", profiles=("daeva", "x"), debug=True, window_title="Game")
    window, _ = make_settings(cfg)
    try:
        with request(window, "api/state") as response:
            state = json.load(response)
        assert state["version"] == __version__
        assert state["config"]["interval_ms"] == 250 and state["config"]["relay"] == "type"
        assert state["config"]["profiles"] == ["daeva", "x"]
        assert state["config"]["debug"] is True and state["config"]["window_title"] == "Game"
        assert {field["key"] for field in state["fields"]} == {field.key for field in FIELDS}
    finally:
        window.cancel()


def test_save_without_changes_returns_the_same_config(settings):
    window, saved = settings
    with request(window, "api/state") as response:
        raw = json.load(response)["config"]
    with post(window, "api/save", raw) as response:
        assert response.status == 200 and json.load(response)["ok"] is True
    assert saved == [Config()]


def test_save_returns_the_edited_values(settings):
    window, saved = settings
    raw = dataclasses.asdict(Config())
    raw.update(capture="window", window_title="  AION2  ", interval_ms=300, profiles="ignored")
    raw["profiles"] = ["daeva", "other"]
    raw["update_check"] = False
    raw["interactive_view"] = True
    with post(window, "api/save", raw):
        pass
    cfg = saved[0]
    assert (cfg.capture, cfg.window_title, cfg.interval_ms) == ("window", "AION2", 300)
    assert cfg.profiles == ("daeva", "other") and cfg.update_check is False and cfg.interactive_view is True


@pytest.mark.parametrize(
    "key,value,mention",
    [("interval_ms", "fast", "interval_ms"), ("interval_ms", "10", "interval_ms"), ("key_delay_ms", "-1", "key_delay_ms"), ("hotkey", "ctrl+", "hotkey"), ("macro_hotkey", "g2", "macro_hotkey")],
)
def test_an_invalid_value_is_reported_and_nothing_is_saved(settings, key, value, mention):
    window, saved = settings
    raw = dataclasses.asdict(Config())
    raw[key] = value
    with pytest.raises(urllib.error.HTTPError) as failure:
        post(window, "api/save", raw)
    assert failure.value.code == 422 and mention in failure.value.read().decode()
    assert saved == [] and window.is_open


def test_window_capture_needs_a_title(settings):
    window, saved = settings
    raw = dataclasses.asdict(Config(capture="window"))
    with pytest.raises(urllib.error.HTTPError) as failure:
        post(window, "api/save", raw)
    assert failure.value.code == 422 and "window_title" in failure.value.read().decode()
    assert saved == []


def test_cancel_stops_the_local_server():
    window, _ = make_settings()
    window.cancel()
    assert not window.is_open
    with pytest.raises(urllib.error.URLError):
        request(window)


def test_the_page_uses_the_reference_theme(settings):
    window, _ = settings
    with request(window, "settings.css") as response:
        css = response.read().decode()
    assert "--bg: #000000" in css and "--brand: #8b7bff" in css
    assert "border-radius: 10px" in css and "input.toggle" in css


def test_secret_fields_become_password_controls(settings):
    window, _ = settings
    with request(window, "settings.js") as response:
        javascript = response.read().decode()
    assert "field.kind === 'secret' ? 'password'" in javascript


def test_macro_hotkey_has_a_keyboard_and_mouse_recorder(settings):
    window, _ = settings
    assert next(field for field in FIELDS if field.key == "macro_hotkey").kind == "hotkey"
    with request(window, "settings.js") as response:
        javascript = response.read().decode()
    assert "event.code" in javascript and "`mouse${event.button + 1}`" in javascript
    assert "field.kind === 'hotkey'" in javascript and "stopRecording" in javascript


def test_pair_button_calls_the_callback_without_saving():
    pairs = []
    window, saved = make_settings(on_pair=lambda: pairs.append(1))
    try:
        with post(window, "api/pair", {}) as response:
            assert json.load(response)["ok"] is True
        assert pairs == [1] and saved == [] and window.is_open
    finally:
        window.cancel()


def test_pair_is_unavailable_without_a_callback(settings):
    window, _ = settings
    with pytest.raises(urllib.error.HTTPError) as failure:
        post(window, "api/pair", {})
    assert failure.value.code == 409


def test_state_reads_the_real_log(tmp_path):
    path = tmp_path / "neha-captcha.log"
    path.write_text("first line\nselfcheck ok\n")
    window, _ = make_settings(log_path=path)
    try:
        with request(window, "api/state") as response:
            state = json.load(response)
        assert "selfcheck ok" in state["log"] and state["logPath"] == str(path)
    finally:
        window.cancel()


def test_nonlocal_hosts_and_unknown_addresses_are_refused(settings):
    window, _ = settings
    with pytest.raises(urllib.error.HTTPError) as forbidden:
        request(window, host="attacker.example")
    assert forbidden.value.code == 403
    forbidden.value.close()
    with urllib.request.urlopen(window.url, timeout=3) as response:
        prefix = response.url.rstrip("/")
    with pytest.raises(urllib.error.HTTPError) as missing:
        urllib.request.urlopen(prefix + "-wrong/", timeout=3)
    assert missing.value.code == 404
    missing.value.close()


def test_page_has_csp_and_no_sensitive_referrer(settings):
    window, _ = settings
    with request(window) as response:
        html = response.read().decode()
        assert response.headers["Referrer-Policy"] == "no-referrer"
        assert "default-src 'self'" in response.headers["Content-Security-Policy"]
    assert "NEHA CAPTCHA" in html and 'data-page="updates"' in html and 'id="settings-form"' in html


def test_malformed_json_is_rejected(settings):
    window, _ = settings
    req = urllib.request.Request(window.url + "api/save", data=b"{", headers={"Content-Type": "application/json"})
    with pytest.raises(urllib.error.HTTPError) as failure:
        urllib.request.urlopen(req, timeout=3)
    assert failure.value.code == 400


def test_update_check_reports_when_current():
    window, _ = make_settings(on_check_update=lambda: None)
    try:
        with post(window, "api/update/check", {}) as response:
            result = json.load(response)
        assert result["status"] == "current" and result["current"] == __version__
    finally:
        window.cancel()


def test_update_check_offers_and_installs_a_release_for_an_installed_copy():
    release = Release("v99.0.0", "https://github.com/a/b/releases/tag/v99.0.0")
    installed = []
    window, _ = make_settings(
        on_check_update=lambda: release,
        on_install_update=installed.append,
        can_install_update=lambda: True,
    )
    try:
        with post(window, "api/update/check", {}) as response:
            result = json.load(response)
        assert result["status"] == "available" and result["release"]["version"] == "v99.0.0"
        assert result["canInstall"] is True
        with post(window, "api/update/install", {}) as response:
            assert json.load(response)["status"] == "installing"
        assert installed == [release]
    finally:
        window.cancel()


def test_a_portable_update_opens_the_release_page(monkeypatch):
    release = Release("v99.0.0", "https://github.com/a/b/releases/tag/v99.0.0")
    opened = []
    monkeypatch.setattr("neha_captcha.settings.webbrowser.open", opened.append)
    window, _ = make_settings(on_check_update=lambda: release)
    try:
        post(window, "api/update/check", {}).close()
        with post(window, "api/update/install", {}) as response:
            assert json.load(response)["status"] == "opened"
        assert opened == [release.url]
    finally:
        window.cancel()


def test_update_failures_are_reported_without_affecting_settings(settings):
    window, saved = settings

    def unavailable():
        raise RuntimeError("GitHub is offline")

    window._on_check_update = unavailable
    with pytest.raises(urllib.error.HTTPError) as failure:
        post(window, "api/update/check", {})
    assert failure.value.code == 502 and b"offline" in failure.value.read()
    with pytest.raises(urllib.error.HTTPError) as missing:
        post(window, "api/update/install", {})
    assert missing.value.code == 409 and saved == []


def test_settings_window_uses_the_embedded_wails_shell_and_closes_with_the_app(monkeypatch, tmp_path):
    import sys

    processes = []

    class Process:
        def __init__(self, command):
            self.command = command
            self.returncode = None
            self.terminated = False

        def poll(self):
            return self.returncode

        def terminate(self):
            self.terminated = True
            self.returncode = 0

        def wait(self, timeout):
            return self.returncode

    def popen(command, stdout, stderr):
        processes.append(Process(command))
        return processes[-1]

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr("neha_captcha.settings.resource_dir", lambda: tmp_path / "bundle")
    monkeypatch.setattr("neha_captcha.settings.subprocess.Popen", popen)
    window, _ = make_settings(log_path=tmp_path / "neha-captcha.log")
    try:
        window.lift()
        window.lift()
        assert len(processes) == 1
        shell = tmp_path / "bundle" / "neha-settings.exe"
        assert processes[0].command == [str(shell), "--url", window.url]
    finally:
        window.cancel()
    assert processes[0].terminated and window._process is None
