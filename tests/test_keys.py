import pytest

from neha_captcha.keys import mouse_button_for, parse_hotkey, parse_key_combo, scancode_for, shift_for, to_absolute, virtual_key_for


def test_scancodes():
    assert scancode_for("a") == (0x1E, False) and scancode_for("A") == (0x1E, True)
    assert scancode_for("1") == (0x02, False) and scancode_for("!") == (0x02, True)
    assert scancode_for("v") == (0x2F, False) and scancode_for(" ") == (0x39, False)
    assert scancode_for("z") == (0x2C, False) and scancode_for("0") == (0x0B, False)
    assert scancode_for("?") == (0x35, True) and scancode_for("-") == (0x0C, False)
    assert scancode_for("ç") is None


def test_every_printable_ascii_has_a_scancode():
    assert all(scancode_for(chr(c)) for c in range(32, 127))


def test_parse_hotkey():
    assert parse_hotkey("ctrl+alt+c") == (3, 0x43) and parse_hotkey("Shift+F8") == (4, 0x77)
    assert parse_hotkey(" win + 1 ") == (8, 0x31) and parse_hotkey("ctrl+f12") == (2, 0x7B)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("f13", ("f13",)),
        ("F24", ("f24",)),
        ("ctrl+alt+g", ("ctrl", "alt", "g")),
        ("enter", ("enter",)),
        ("ScrollLock", ("scrolllock",)),
        ("pause", ("pause",)),
        ("mouse4", ("mouse4",)),
        ("Ctrl+Shift+Mouse5", ("ctrl", "shift", "mouse5")),
        ("up", ("up",)),
        ("num0", ("num0",)),
        ("ctrl+-", ("ctrl", "-")),
    ],
)
def test_parse_macro_key_combo(text, expected):
    assert parse_key_combo(text) == expected


@pytest.mark.parametrize("bad", ["", "g2", "ctrl+", "ctrl", "ctrl+ctrl+g", "ctrl+control+g", "f25"])
def test_parse_macro_key_combo_rejects_nonstandard_or_invalid_keys(bad):
    with pytest.raises(ValueError):
        parse_key_combo(bad)


def test_virtual_keys_cover_function_keys_and_names():
    assert virtual_key_for("f13") == 0x7C
    assert virtual_key_for("f24") == 0x87
    assert virtual_key_for("enter") == 0x0D
    assert virtual_key_for("up") == 0x26 and virtual_key_for("num0") == 0x60


def test_mouse_button_names_map_to_hid_button_numbers():
    assert [mouse_button_for(f"mouse{button}") for button in range(1, 6)] == list(range(5))
    assert mouse_button_for("g") is None


@pytest.mark.parametrize("bad", ["", "ctrl+", "ctrl+alt", "hyper+c", "ctrl+cc", "c", "ctrl+f13", "ctrl+ctrl+c"])
def test_parse_hotkey_rejects(bad):
    with pytest.raises(ValueError):
        parse_hotkey(bad)


def test_to_absolute_handles_a_monitor_left_of_the_primary():
    assert to_absolute(-1920, 0, -1920, 0, 3840, 1080) == (0, 0)
    assert to_absolute(1919, 1079, -1920, 0, 3840, 1080) == (65535, 65535)
    assert to_absolute(0, 0, -1920, 0, 3840, 1080) == (32776, 0)


def test_caps_lock_inverts_shift_for_letters_only():
    assert shift_for("a", False, caps_lock=True) is True
    assert shift_for("A", True, caps_lock=True) is False
    assert shift_for("A", True, caps_lock=False) is True
    assert shift_for("1", False, caps_lock=True) is False
    assert shift_for("!", True, caps_lock=True) is True


def test_every_key_a_phone_may_press_has_a_virtual_key():
    from neha_captcha.web import LIVE_KEYS

    assert [virtual_key_for(key) for key in LIVE_KEYS] == [0x08, 0x0D, 0x09, 0x1B]
