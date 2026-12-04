MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN = 1, 2, 4, 8

_MOUSE_BUTTONS = {"mouse1": 0, "mouse2": 1, "mouse3": 2, "mouse4": 3, "mouse5": 4}


def mouse_button_for(name: str) -> int | None:
    """Zero-based HID button number, or None for a keyboard key."""
    return _MOUSE_BUTTONS.get(name.strip().lower())


_MODIFIERS = {
    "alt": MOD_ALT,
    "ctrl": MOD_CONTROL,
    "control": MOD_CONTROL,
    "shift": MOD_SHIFT,
    "win": MOD_WIN,
}

# Set-1 scan codes for a US layout, as (unshifted, shifted) characters per key.
_KEY_ROWS = (
    (0x02, "1!2@3#4$5%6^7&8*9(0)-_=+"),
    (0x10, "qQwWeErRtTyYuUiIoOpP[{]}"),
    (0x1E, "aAsSdDfFgGhHjJkKlL;:'\"`~"),
    (0x2B, "\\|zZxXcCvVbBnNmM,<.>/?"),
)
_SCANCODES: dict[str, tuple[int, bool]] = {" ": (0x39, False)}
for _first, _characters in _KEY_ROWS:
    for _index in range(0, len(_characters), 2):
        _code = _first + _index // 2
        _SCANCODES[_characters[_index]] = (_code, False)
        _SCANCODES[_characters[_index + 1]] = (_code, True)


def scancode_for(character: str) -> tuple[int, bool] | None:
    """Scan code and whether Shift is held, or None when a US keyboard has no such key."""
    return _SCANCODES.get(character)


_NAMED_KEYS = {
    "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B,
    "enter": 0x0D, "esc": 0x1B, "tab": 0x09, "space": 0x20, "backspace": 0x08,
    "pause": 0x13, "scrolllock": 0x91, "capslock": 0x14, "printscreen": 0x2C,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "insert": 0x2D, "delete": 0x2E, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "contextmenu": 0x5D, "numlock": 0x90,
    "numadd": 0x6B, "numsubtract": 0x6D, "nummultiply": 0x6A,
    "numdivide": 0x6F, "numdecimal": 0x6E, "numenter": 0x0D,
    ";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF,
    "`": 0xC0, "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE,
    **{f"num{number}": 0x60 + number for number in range(10)},
}


def virtual_key_for(name: str) -> int:
    """A Windows virtual-key code for a standard keyboard key name."""
    name = name.strip().lower()
    if name in _NAMED_KEYS:
        return _NAMED_KEYS[name]
    if len(name) == 1 and name.isascii() and name.isalnum():
        return ord(name.upper())
    if name.startswith("f") and name[1:].isdigit() and 1 <= int(name[1:]) <= 24:
        return 0x70 + int(name[1:]) - 1
    raise ValueError(f"unknown standard key '{name}'")


def parse_key_combo(text: str) -> tuple[str, ...]:
    """A single standard key or a modifier combo suitable for Input.key_combo."""
    parts = [part.strip().lower() for part in text.split("+")]
    if not parts or any(not part for part in parts):
        raise ValueError("key combo has an empty part")
    *modifier_names, key = parts
    if key in {"ctrl", "control", "shift", "alt", "win"}:
        raise ValueError("key combo needs a non-modifier key")
    seen = set()
    for name in modifier_names:
        canonical = "ctrl" if name == "control" else name
        if canonical not in {"ctrl", "shift", "alt", "win"} or canonical in seen:
            raise ValueError(f"unknown or repeated modifier '{name}'")
        seen.add(canonical)
    if mouse_button_for(key) is None:
        virtual_key_for(key)
    return tuple(parts)


def parse_hotkey(text: str) -> tuple[int, int]:
    """'ctrl+alt+c' -> (modifier flags, virtual-key code)."""
    parts = [part.strip().lower() for part in text.split("+")]
    *modifier_names, key = parts
    if not modifier_names or not key:
        raise ValueError(f"hotkey '{text}' needs at least one modifier and a key")
    modifiers = 0
    for name in modifier_names:
        flag = _MODIFIERS.get(name)
        if flag is None or modifiers & flag:
            raise ValueError(f"hotkey '{text}' has an unknown or repeated modifier '{name}'")
        modifiers |= flag
    if len(key) == 1 and key.isascii() and key.isalnum():
        return modifiers, ord(key.upper())
    if key.startswith("f") and key[1:].isdigit() and 1 <= int(key[1:]) <= 12:
        return modifiers, 0x70 + int(key[1:]) - 1
    raise ValueError(f"hotkey '{text}' has an unsupported key '{key}'")


def to_absolute(x: int, y: int, vleft: int, vtop: int, vwidth: int, vheight: int) -> tuple[int, int]:
    """Screen pixel -> the 0..65535 range SendInput uses across the virtual desktop."""
    return (
        round((x - vleft) * 65535 / max(vwidth - 1, 1)),
        round((y - vtop) * 65535 / max(vheight - 1, 1)),
    )


def shift_for(character: str, shift: bool, caps_lock: bool) -> bool:
    """Whether Shift must be held so `character` comes out right with Caps Lock in that state."""
    return shift != caps_lock if character.isalpha() else shift
