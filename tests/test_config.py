import tomllib

import pytest

from neha_captcha.config import Config, load_config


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
        ("debug = 1", "debug"),
        ('profiles = "daeva"', "profiles"),
    ],
)
def test_invalid_value_falls_back_with_warning(tmp_path, line, key):
    (tmp_path / "config.toml").write_text(line + "\n")
    cfg, warnings = load_config(tmp_path / "config.toml")
    assert getattr(cfg, key) == getattr(Config(), key)
    assert len(warnings) == 1 and key in warnings[0]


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
