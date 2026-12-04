import sys
import threading
import time

import pytest

if sys.platform != "win32":
    pytest.skip("Windows only", allow_module_level=True)

import tkinter as tk

from neha_captcha.capture import ScreenSource
from neha_captcha.config import Config
from neha_captcha.keys import parse_hotkey
from neha_captcha.panel import Panel
from neha_captcha.profiles import Placement, Point, Rect
from neha_captcha.relay import RelayResult, relay_answer
import neha_captcha.win32.input as input_module
from neha_captcha.win32.clipboard import Clipboard
from neha_captcha.win32.hotkey import HotkeyThread
from neha_captcha.win32.input import Input, send_input_available
from neha_captcha.win32.windows import (
    Windows,
    capture_window,
    find_window_by_title,
    round_corners,
    set_dpi_aware,
    show_no_activate,
    single_instance,
    virtual_desktop,
)

pytestmark = pytest.mark.win32

set_dpi_aware()


def pump(root, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        root.update()
        time.sleep(0.01)


@pytest.fixture(scope="session")
def real_input():
    if not send_input_available():
        pytest.skip("SendInput is not available in this session")


def test_clipboard_round_trip():
    clipboard = Clipboard()
    clipboard.set_text("olá ✓")
    assert clipboard.get_text() == "olá ✓"
    clipboard.clear()
    assert clipboard.get_text() is None


def test_windows_basics():
    windows = Windows()
    assert isinstance(windows.foreground(), int) and isinstance(windows.self_elevated(), bool)
    _, _, width, height = virtual_desktop()
    assert width > 0 and height > 0


def test_single_instance_refuses_the_second_holder():
    assert single_instance("neha-captcha-test") is True
    assert single_instance("neha-captcha-test") is False


def test_screen_source_returns_a_frame():
    frames = ScreenSource().grab()
    assert frames and frames[0].image.ndim == 3 and frames[0].image.shape[2] == 3


def test_capture_window_returns_the_window_pixels(tk_root):
    top = tk.Toplevel(tk_root, bg="#ff0000")
    top.title("neha-captcha-test-red")
    top.geometry("300x200+120+120")
    pump(tk_root, 0.5)
    hwnd = find_window_by_title("NEHA-captcha-test-red")
    assert hwnd
    frame = capture_window(hwnd)
    assert frame is not None and frame.image.shape[0] >= 200 and frame.image.shape[1] >= 300
    blue, green, red = frame.image[frame.image.shape[0] // 2, frame.image.shape[1] // 2]
    assert red > 200 and green < 60 and blue < 60
    assert Windows().is_elevated(hwnd) == Windows().self_elevated()


def test_find_window_by_title_misses_cleanly():
    assert find_window_by_title("no-such-window-neha-captcha") == 0
    assert find_window_by_title("") == 0


def test_window_at_resolves_to_the_top_level_window(tk_root):
    top = tk.Toplevel(tk_root)
    top.title("neha-captcha-test-at")
    top.geometry("300x200+150+150")
    top.attributes("-topmost", True)
    tk.Entry(top).pack(padx=20, pady=40, fill="x")
    pump(tk_root, 0.5)
    hwnd = find_window_by_title("neha-captcha-test-at")
    assert Windows().window_at(top.winfo_rootx() + 150, top.winfo_rooty() + 60) == hwnd


def test_panel_show_does_not_take_the_foreground(tk_root):
    other = tk.Toplevel(tk_root)
    other.geometry("300x100+100+100")
    other.focus_force()
    pump(tk_root, 0.5)
    before = Windows().foreground()
    panel = Panel(tk_root, lambda: None, lambda: None, show_no_activate=show_no_activate)
    panel.show("daeva")
    pump(tk_root, 0.5)
    assert Windows().foreground() == before
    assert panel.window.attributes("-topmost")


@pytest.mark.parametrize(
    "cfg",
    [
        Config(submit="none"),
        Config(relay="type", submit="none"),
        Config(relay="type", typing="unicode", submit="none"),
        Config(submit="enter"),
    ],
    ids=["paste", "type-scancode", "type-unicode", "paste-enter"],
)
def test_relay_lands_in_a_real_text_field(tk_root, real_input, cfg):
    submitted = []
    top = tk.Toplevel(tk_root)
    top.title("neha-captcha-test-target")
    top.geometry("400x120+200+200")
    top.attributes("-topmost", True)
    entry = tk.Entry(top, font=("Consolas", 16))
    entry.pack(padx=20, pady=40, fill="x")
    entry.insert(0, "stale")
    entry.bind("<Control-a>", lambda event: (entry.select_range(0, "end"), "break")[1])
    entry.bind("<Return>", lambda event: submitted.append(entry.get()))
    pump(tk_root, 0.5)

    x = entry.winfo_rootx() + entry.winfo_width() // 2
    y = entry.winfo_rooty() + entry.winfo_height() // 2
    placement = Placement(Rect(0, 0, 1, 1), Point(x, y), Point(x, y))
    clipboard = Clipboard()
    clipboard.set_text("kept")
    outcome = []

    def run():
        try:
            outcome.append(relay_answer("jrvlv", placement, cfg, Input(30), Windows(), clipboard))
        except Exception as error:
            outcome.append(error)

    thread = threading.Thread(target=run)
    thread.start()
    while thread.is_alive():
        tk_root.update()
        time.sleep(0.01)
    pump(tk_root, 0.3)

    assert outcome == [RelayResult.SENT]
    assert entry.get() == "jrvlv"
    assert clipboard.get_text() == "kept"
    assert submitted == (["jrvlv"] if cfg.submit == "enter" else [])


def test_hotkey_thread_registers_and_stops():
    thread = HotkeyThread(*parse_hotkey("ctrl+alt+f11"), lambda: None)
    thread.start()
    assert thread.registered
    thread.stop()


def test_clipboard_snapshot_restores_text():
    clipboard = Clipboard()
    clipboard.set_text("before")
    saved = clipboard.snapshot()
    clipboard.set_text("answer")
    clipboard.restore(saved)
    assert clipboard.get_text() == "before"


def test_clipboard_snapshot_restores_non_text_formats():
    import ctypes

    clipboard = Clipboard()
    custom = ctypes.windll.user32.RegisterClipboardFormatW("neha-captcha-test-format")
    clipboard.set_raw({custom: b"\x01\x02\x03\x04payload"})
    saved = clipboard.snapshot()
    clipboard.set_text("answer")
    assert custom not in clipboard.snapshot()
    clipboard.restore(saved)
    assert clipboard.snapshot()[custom].startswith(b"\x01\x02\x03\x04payload")
    assert clipboard.get_text() is None


def test_clipboard_snapshot_of_an_empty_clipboard_restores_to_empty():
    clipboard = Clipboard()
    clipboard.clear()
    saved = clipboard.snapshot()
    clipboard.set_text("answer")
    clipboard.restore(saved)
    assert clipboard.get_text() is None and clipboard.snapshot() == {}


def test_a_failed_send_mid_combo_still_releases_the_held_key(monkeypatch):
    sent = []

    def flaky(*events):
        sent.append((events[0].ki.wVk, bool(events[0].ki.dwFlags & input_module.KEYEVENTF_KEYUP)))
        return 0 if len(sent) == 2 else 1

    monkeypatch.setattr(input_module, "_send", flaky)
    with pytest.raises(OSError):
        Input(0).key_combo("ctrl", "v")
    assert sent[0] == (0x11, False) and (0x11, True) in sent


def test_mouse_macro_combo_emits_modifier_and_xbutton_down_and_up(monkeypatch):
    sent = []
    monkeypatch.setattr(input_module, "_send", lambda *events: sent.append(events[0]) or 1)
    Input(0).key_combo("ctrl", "mouse4")
    assert sent[0].ki.wVk == 0x11 and sent[-1].ki.dwFlags == input_module.KEYEVENTF_KEYUP
    assert [event.mi.dwFlags for event in sent[1:3]] == [input_module.MOUSEEVENTF_XDOWN, input_module.MOUSEEVENTF_XUP]
    assert [event.mi.mouseData for event in sent[1:3]] == [input_module.XBUTTON1, input_module.XBUTTON1]


def test_round_corners_is_harmless_on_any_window(tk_root):
    top = tk.Toplevel(tk_root)
    top.overrideredirect(True)
    top.geometry("200x100+300+300")
    pump(tk_root, 0.2)
    round_corners(int(top.wm_frame(), 16))
    pump(tk_root, 0.1)
    assert top.winfo_exists()


@pytest.fixture
def tray_icon():
    from neha_captcha.icon import draw_icon
    from neha_captcha.win32.tray import Icon

    icon = Icon("neha-captcha-test", draw_icon(64), "neha-captcha test")
    thread = threading.Thread(target=icon.run, daemon=True)
    thread.start()
    # The first icon of a session can take a while: the shell builds its notification area on demand.
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and icon.ensure() == "missing":
        time.sleep(0.1)
    if icon.ensure() == "missing":
        icon.stop()
        pytest.skip("this session has no notification area to put a tray icon in")
    yield icon
    icon.stop()
    thread.join(5)


def test_tray_icon_reports_present_while_it_is_there(tray_icon):
    assert tray_icon.ensure() == "present"


def test_a_tray_icon_that_was_removed_is_put_back(tray_icon):
    tray_icon._hide()
    assert tray_icon.ensure() == "added"
    assert tray_icon.ensure() == "present"


def test_a_display_change_leaves_the_tray_icon_in_place(tray_icon):
    tray_icon._on_display_change(0, 0)
    assert tray_icon.ensure() == "present"


def test_ensure_before_the_icon_runs_does_nothing():
    from neha_captcha.icon import draw_icon
    from neha_captcha.win32.tray import Icon

    assert Icon("neha-captcha-test", draw_icon(64), "x").ensure() == "missing"


def test_drag_primitives_emit_absolute_move_down_and_up(monkeypatch):
    sent = []
    monkeypatch.setattr(input_module, "_send", lambda *events: sent.append(events[0]) or 1)
    inp = Input(0)
    inp._mouse_position = lambda x, y: (x + 10, y + 20, input_module.MOUSEEVENTF_ABSOLUTE)
    inp.mouse_down(1, 2)
    inp.mouse_move(3, 4)
    inp.mouse_up(5, 6)
    flags = [event.mi.dwFlags for event in sent]
    assert flags == [
        input_module.MOUSEEVENTF_MOVE | input_module.MOUSEEVENTF_ABSOLUTE,
        input_module.MOUSEEVENTF_LEFTDOWN | input_module.MOUSEEVENTF_ABSOLUTE,
        input_module.MOUSEEVENTF_MOVE | input_module.MOUSEEVENTF_ABSOLUTE,
        input_module.MOUSEEVENTF_MOVE | input_module.MOUSEEVENTF_ABSOLUTE,
        input_module.MOUSEEVENTF_LEFTUP | input_module.MOUSEEVENTF_ABSOLUTE,
    ]
    assert [(event.mi.dx, event.mi.dy) for event in sent] == [(11, 22), (11, 22), (13, 24), (15, 26), (15, 26)]
