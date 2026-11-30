MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN = 1, 2, 4, 8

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
