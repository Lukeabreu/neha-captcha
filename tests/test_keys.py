import pytest

from neha_captcha.keys import parse_hotkey, scancode_for, shift_for, to_absolute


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
