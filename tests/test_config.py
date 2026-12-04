import tomllib

import pytest

from neha_captcha.config import Config, load_config, render_config, save_config, validate_values


def test_missing_file_is_written_with_defaults(tmp_path):
    cfg, warnings = load_config(tmp_path / "config.toml")
    assert cfg == Config()
    assert warnings == []
    assert tomllib.loads((tmp_path / "config.toml").read_text())["relay"] == "paste"


def test_default_file_round_trips_to_defaults(tmp_path):
    load_config(tmp_path / "config.toml")
    cfg, warnings = load_config(tmp_path / "config.toml")
    assert cfg == Config() and warnings == []


def test_overrides_are_read(tmp_path):
    (tmp_path / "config.toml").write_text('relay = "type"\ninterval_ms = 250\nprofiles = ["daeva"]\n')
    cfg, _ = load_config(tmp_path / "config.toml")
    assert (cfg.relay, cfg.interval_ms, cfg.profiles) == ("type", 250, ("daeva",))


@pytest.mark.parametrize(
    "line,key",
    [
        ('relay = "telepathy"', "relay"),
        ('capture = "x"', "capture"),
        ('search = "x"', "search"),
        ('submit = "x"', "submit"),
        ('typing = "x"', "typing"),
        ('interval_ms = "fast"', "interval_ms"),
        ("interval_ms = 0", "interval_ms"),
        ("key_delay_ms = -1", "key_delay_ms"),
        ("paste_settle_ms = -5", "paste_settle_ms"),
        ("debug = 1", "debug"),
        ("interactive_view = 1", "interactive_view"),
        ("push_enabled = 1", "push_enabled"),
        ('push_server = "ntfy.sh"', "push_server"),
        ('push_server = "file:///etc/passwd"', "push_server"),
        ('push_server = "https://ntfy.sh/?auth=x"', "push_server"),
        ('push_server = ""', "push_server"),
        ('macro_hotkey = "g2"', "macro_hotkey"),
        ('profiles = "daeva"', "profiles"),
        ('update_check = "yes"', "update_check"),
        ("github_token = 5", "github_token"),
    ],
)
def test_invalid_value_falls_back_with_warning(tmp_path, line, key):
    (tmp_path / "config.toml").write_text(line + "\n")
    cfg, warnings = load_config(tmp_path / "config.toml")
    assert getattr(cfg, key) == getattr(Config(), key)
    assert len(warnings) == 1 and key in warnings[0]


def test_mouse_macro_hotkeys_are_valid(tmp_path):
    (tmp_path / "config.toml").write_text('macro_hotkey = "ctrl+mouse4"\n')
    cfg, warnings = load_config(tmp_path / "config.toml")
    assert cfg.macro_hotkey == "ctrl+mouse4" and warnings == []


def test_unparseable_file_gives_defaults_and_warning(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("relay = = =")
    cfg, warnings = load_config(path)
    assert cfg == Config() and len(warnings) == 1
    assert path.read_text() == "relay = = ="


def test_unknown_key_is_ignored_with_warning(tmp_path):
    (tmp_path / "config.toml").write_text('rellay = "type"\n')
    cfg, warnings = load_config(tmp_path / "config.toml")
    assert cfg == Config() and "rellay" in warnings[0]


def test_a_byte_order_mark_does_not_discard_the_file(tmp_path):
    (tmp_path / "config.toml").write_bytes(b"\xef\xbb\xbf" + b'relay = "type"\n')
    cfg, warnings = load_config(tmp_path / "config.toml")
    assert cfg.relay == "type" and warnings == []


def test_window_capture_without_a_title_falls_back_to_screen(tmp_path):
    (tmp_path / "config.toml").write_text('capture = "window"\n')
    cfg, warnings = load_config(tmp_path / "config.toml")
    assert cfg.capture == "screen" and len(warnings) == 1 and "window_title" in warnings[0]


def test_window_capture_with_a_title_is_kept(tmp_path):
    (tmp_path / "config.toml").write_text('capture = "window"\nwindow_title = "game"\n')
    cfg, warnings = load_config(tmp_path / "config.toml")
    assert cfg.capture == "window" and warnings == []


def test_update_settings_default_to_checking_this_project(tmp_path):
    cfg, _ = load_config(tmp_path / "config.toml")
    assert cfg.update_check is True and cfg.update_repo == "Lukeabreu/neha-captcha" and cfg.github_token == ""


def test_update_settings_are_read(tmp_path):
    (tmp_path / "config.toml").write_text('update_check = false\ngithub_token = "abc"\n')
    cfg, warnings = load_config(tmp_path / "config.toml")
    assert cfg.update_check is False and cfg.github_token == "abc" and warnings == []


TRICKY = Config(
    interval_ms=250,
    capture="window",
    window_title='Game "beta" — ação',
    search="full",
    profiles=("daeva", "other one"),
    relay="type",
    submit="enter",
    typing="unicode",
    key_delay_ms=0,
    paste_settle_ms=400,
    hotkey="ctrl+shift+f9",
    macro_hotkey="ctrl+alt+g",
    interactive_view=True,
    stream_fps=20,
    push_enabled=True,
    push_server="https://ntfy.example.org:8443",
    sound_file="C:\\Users\\me\\sounds\\beep \"1\".wav",
    sound_repeat_s=0,
    update_check=False,
    update_repo="someone/thing",
    github_token="github_pat_abc\x7f",
    debug=True,
)


def test_saved_config_reads_back_identically(tmp_path):
    path = tmp_path / "config.toml"
    save_config(path, TRICKY)
    cfg, warnings = load_config(path)
    assert cfg == TRICKY and warnings == []


def test_rendered_config_keeps_the_explanations():
    text = render_config(Config())
    assert text.count("\n# ") >= 15 and 'relay = "paste"' in text and "debug = false" in text
    assert "interactive_view = false" in text


def test_save_replaces_the_file_and_leaves_no_temporary_file(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("relay = = broken")
    save_config(path, Config(relay="focus"))
    assert load_config(path)[0].relay == "focus"
    assert [p.name for p in tmp_path.iterdir()] == ["config.toml"]


def test_validate_values_accepts_a_complete_set():
    raw = {"interval_ms": 300, "relay": "type", "profiles": ["daeva"], "debug": True}
    cfg, problems = validate_values(raw)
    assert problems == [] and (cfg.interval_ms, cfg.relay, cfg.profiles, cfg.debug) == (300, "type", ("daeva",), True)


def test_validate_values_reports_every_problem():
    cfg, problems = validate_values({"interval_ms": 1, "relay": "nope", "capture": "window"})
    assert len(problems) == 3 and cfg.interval_ms == 500 and cfg.relay == "paste" and cfg.capture == "screen"


def test_the_live_picture_rate_is_a_whole_number_and_zero_switches_it_off(tmp_path):
    (tmp_path / "config.toml").write_text("stream_fps = 0\n")
    assert load_config(tmp_path / "config.toml")[0].stream_fps == 0
    cfg, problems = validate_values({"stream_fps": -1})
    assert cfg.stream_fps == 12 and len(problems) == 1
    cfg, problems = validate_values({"stream_fps": 12.5})
    assert cfg.stream_fps == 12 and len(problems) == 1
