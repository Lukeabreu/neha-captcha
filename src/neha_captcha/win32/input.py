import ctypes
import time
from ctypes import wintypes

from ..keys import scancode_for, shift_for, to_absolute, virtual_key_for

user32 = ctypes.WinDLL("user32", use_last_error=True)

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
KEYEVENTF_KEYUP, KEYEVENTF_UNICODE, KEYEVENTF_SCANCODE = 0x0002, 0x0004, 0x0008
MOUSEEVENTF_MOVE, MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0001, 0x0002, 0x0004
MOUSEEVENTF_VIRTUALDESK, MOUSEEVENTF_ABSOLUTE = 0x4000, 0x8000
MAPVK_VK_TO_VSC = 0
SHIFT_SCANCODE = 0x2A
VK_CAPITAL = 0x14
SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 76, 77, 78, 79

ULONG_PTR = ctypes.c_size_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
user32.SendInput.restype = wintypes.UINT
user32.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
user32.GetCursorPos.restype = wintypes.BOOL
user32.SetCursorPos.argtypes = (ctypes.c_int, ctypes.c_int)
user32.SetCursorPos.restype = wintypes.BOOL
user32.MapVirtualKeyW.argtypes = (wintypes.UINT, wintypes.UINT)
user32.MapVirtualKeyW.restype = wintypes.UINT
user32.GetSystemMetrics.argtypes = (ctypes.c_int,)
user32.GetSystemMetrics.restype = ctypes.c_int
user32.GetKeyState.argtypes = (ctypes.c_int,)
user32.GetKeyState.restype = wintypes.SHORT


def _send(*events: INPUT) -> int:
    array = (INPUT * len(events))(*events)
    return user32.SendInput(len(events), array, ctypes.sizeof(INPUT))


def _mouse(flags: int, dx: int = 0, dy: int = 0) -> INPUT:
    return INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(dx, dy, 0, flags, 0, 0))


def _key(vk: int, scan: int, flags: int) -> INPUT:
    return INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(vk, scan, flags, 0, 0))


def send_input_available() -> bool:
    """False in sessions without an input desktop (services, some CI runners)."""
    return _send(_mouse(MOUSEEVENTF_MOVE)) == 1


class Input:
    def __init__(self, key_delay_ms: int = 30) -> None:
        self._delay = key_delay_ms / 1000

    def set_key_delay(self, key_delay_ms: int) -> None:
        self._delay = key_delay_ms / 1000

    def cursor_pos(self) -> tuple[int, int]:
        point = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(point))
        return point.x, point.y

    def set_cursor_pos(self, x: int, y: int) -> None:
        user32.SetCursorPos(x, y)

    def _mouse_position(self, x: int, y: int) -> tuple[int, int, int]:
        ax, ay = to_absolute(
            x,
            y,
            user32.GetSystemMetrics(SM_XVIRTUALSCREEN),
            user32.GetSystemMetrics(SM_YVIRTUALSCREEN),
            user32.GetSystemMetrics(SM_CXVIRTUALSCREEN),
            user32.GetSystemMetrics(SM_CYVIRTUALSCREEN),
        )
        return ax, ay, MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK

    def click(self, x: int, y: int) -> None:
        ax, ay, position = self._mouse_position(x, y)
        self._emit(_mouse(MOUSEEVENTF_MOVE | position, ax, ay))
        self._emit(_mouse(MOUSEEVENTF_LEFTDOWN | position, ax, ay))
        self._emit(_mouse(MOUSEEVENTF_LEFTUP | position, ax, ay))

    def mouse_down(self, x: int, y: int) -> None:
        ax, ay, position = self._mouse_position(x, y)
        self._emit(_mouse(MOUSEEVENTF_MOVE | position, ax, ay))
        self._emit(_mouse(MOUSEEVENTF_LEFTDOWN | position, ax, ay))

    def mouse_move(self, x: int, y: int) -> None:
        ax, ay, position = self._mouse_position(x, y)
        self._emit(_mouse(MOUSEEVENTF_MOVE | position, ax, ay))

    def mouse_up(self, x: int, y: int) -> None:
        ax, ay, position = self._mouse_position(x, y)
        self._emit(_mouse(MOUSEEVENTF_MOVE | position, ax, ay))
        self._emit(_mouse(MOUSEEVENTF_LEFTUP | position, ax, ay))

    def key_combo(self, *keys: str, hold_s: float = 0.0) -> None:
        """Presses the keys together. `hold_s` is the least time they stay down."""
        codes = [self._virtual_key(key) for key in keys]
        held: list[INPUT] = []
        try:
            for vk in codes:
                scan = user32.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC)
                self._emit(_key(vk, scan, 0))
                held.append(_key(vk, scan, KEYEVENTF_KEYUP))
            if hold_s > self._delay:
                time.sleep(hold_s - self._delay)
        finally:
            self._release(held)

    def caps_lock(self) -> bool:
        return bool(user32.GetKeyState(VK_CAPITAL) & 1)

    def type_scancode(self, text: str) -> None:
        caps_lock = self.caps_lock()
        for character in text:
            mapped = scancode_for(character)
            if mapped is None:
                self.type_unicode(character)
                continue
            code, shift = mapped
            held: list[INPUT] = []
            try:
                if shift_for(character, shift, caps_lock):
                    self._emit(_key(0, SHIFT_SCANCODE, KEYEVENTF_SCANCODE))
                    held.append(_key(0, SHIFT_SCANCODE, KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP))
                self._emit(_key(0, code, KEYEVENTF_SCANCODE))
                held.append(_key(0, code, KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP))
            finally:
                self._release(held)

    def _release(self, key_ups: list[INPUT]) -> None:
        """Releases every held key, last pressed first, even if a release fails: a key left down outlives the app."""
        failure: OSError | None = None
        for key_up in reversed(key_ups):
            try:
                self._emit(key_up)
            except OSError as error:
                failure = failure or error
        if failure is not None:
            raise failure

    def type_unicode(self, text: str) -> None:
        units = text.encode("utf-16-le")
        for index in range(0, len(units), 2):
            unit = int.from_bytes(units[index : index + 2], "little")
            self._emit(_key(0, unit, KEYEVENTF_UNICODE))
            self._emit(_key(0, unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))

    def _emit(self, event: INPUT) -> None:
        if _send(event) != 1:
            raise OSError(ctypes.get_last_error(), "SendInput was blocked")
        if self._delay:
            time.sleep(self._delay)

    @staticmethod
    def _virtual_key(name: str) -> int:
        return virtual_key_for(name)
