import dataclasses

import pytest

from neha_captcha import theme
from neha_captcha.config import Config
from neha_captcha.panel import FlatButton
from neha_captcha.settings import FIELDS, SettingsWindow


def open_settings(tk_root, cfg=Config()):
    saved = []
    window = SettingsWindow(tk_root, cfg, saved.append)
    tk_root.update()
    return window, saved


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


def test_controls_start_with_the_current_values(tk_root):
    cfg = Config(interval_ms=250, relay="type", profiles=("daeva", "x"), debug=True, window_title="Game")
    window, _ = open_settings(tk_root, cfg)
    assert window.vars["interval_ms"].get() == "250" and window.vars["relay"].get() == "type"
    assert window.vars["profiles"].get() == "daeva, x" and window.vars["debug"].get() is True
    assert window.vars["window_title"].get() == "Game"


def test_save_without_changes_returns_the_same_config(tk_root):
    cfg = Config(profiles=("daeva",), sound_file="C:\\x.wav", github_token="t")
    window, saved = open_settings(tk_root, cfg)
    window.save()
    assert saved == [cfg] and not window.is_open


def test_save_returns_the_edited_values(tk_root):
    window, saved = open_settings(tk_root)
    window.vars["capture"].set("window")
    window.vars["window_title"].set("  AION2  ")
    window.vars["interval_ms"].set(" 300 ")
    window.vars["profiles"].set("daeva ,  other,")
    window.vars["update_check"].set(False)
    window.vars["interactive_view"].set(True)
    window.save()
    cfg = saved[0]
    assert (cfg.capture, cfg.window_title, cfg.interval_ms) == ("window", "AION2", 300)
    assert cfg.profiles == ("daeva", "other") and cfg.update_check is False
    assert cfg.interactive_view is True


@pytest.mark.parametrize(
    "key,value,mention",
    [("interval_ms", "fast", "interval_ms"), ("interval_ms", "10", "interval_ms"), ("key_delay_ms", "-1", "key_delay_ms"), ("hotkey", "ctrl+", "hotkey"), ("macro_hotkey", "g2", "macro_hotkey")],
)
def test_an_invalid_value_is_reported_and_nothing_is_saved(tk_root, key, value, mention):
    window, saved = open_settings(tk_root)
    window.vars[key].set(value)
    window.save()
    assert saved == [] and window.is_open and mention in window.error.cget("text")


def test_window_capture_needs_a_title(tk_root):
    window, saved = open_settings(tk_root)
    window.vars["capture"].set("window")
    window.save()
    assert saved == [] and "window_title" in window.error.cget("text")


def test_cancel_saves_nothing_and_closes(tk_root):
    window, saved = open_settings(tk_root)
    window.vars["relay"].set("focus")
    window.cancel()
    assert saved == [] and not window.is_open


def test_the_token_is_masked(tk_root):
    window, _ = open_settings(tk_root, Config(github_token="secret"))
    assert window.entries["github_token"].cget("show") != ""


def test_the_window_uses_the_theme(tk_root):
    window, _ = open_settings(tk_root)
    assert window.window.cget("bg") == theme.BG and window.save_button.cget("bg") == theme.BRAND


def _buttons(window):
    found = []

    def walk(widget):
        for child in widget.winfo_children():
            if isinstance(child, FlatButton):
                found.append(child)
            walk(child)

    walk(window.window)
    return found


def test_pair_button_calls_the_callback_without_saving(tk_root):
    pairs = []
    window = SettingsWindow(tk_root, Config(), lambda cfg: None, on_pair=lambda: pairs.append(1))
    tk_root.update()
    button = next(b for b in _buttons(window) if b.cget("text") == theme.eyebrow("pair phone"))
    button.invoke()
    assert pairs == [1] and window.is_open


def test_no_pair_button_without_a_callback(tk_root):
    window, _ = open_settings(tk_root)
    assert all("pair" not in b.cget("text").lower() for b in _buttons(window))


def test_sidebar_switches_pages_and_marks_the_active_item(tk_root):
    window, _ = open_settings(tk_root)
    window.show_page("updates")
    tk_root.update()
    assert window.current_page == "updates" and window.nav["updates"].active is True
    assert window.nav["general"].active is False
    assert window.pages["updates"].winfo_ismapped() and not window.pages["general"].winfo_ismapped()


def test_logs_page_reads_the_real_log(tk_root, tmp_path):
    path = tmp_path / "neha-captcha.log"
    path.write_text("first line\nselfcheck ok\n")
    window = SettingsWindow(tk_root, Config(), lambda cfg: None, log_path=path)
    window.show_page("logs")
    tk_root.update()
    assert "selfcheck ok" in window.log_text.get("1.0", "end")


def test_switch_control_updates_the_existing_boolean_variable(tk_root):
    from neha_captcha.settings import Switch

    window, saved = open_settings(tk_root)
    assert window.vars["debug"].get() is False

    def find_switch(widget):
        if isinstance(widget, Switch):
            return widget
        for child in widget.winfo_children():
            found = find_switch(child)
            if found is not None:
                return found

    find_switch(window.pages["logs"].content).toggle()
    window.save()
    assert saved[0].debug is True
