import ctypes
import time
from ctypes import wintypes

import numpy as np

from ..capture import Frame

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

GA_ROOT = 2
SW_RESTORE = 9
SW_SHOWNORMAL = 1
HWND_TOPMOST = -1
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x0001, 0x0002, 0x0010, 0x0040
PW_RENDERFULLCONTENT = 0x00000002
DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND = 33, 2
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x0008
TOKEN_ELEVATION = 20
ERROR_ALREADY_EXISTS = 183
DIB_RGB_COLORS, BI_RGB = 0, 0
SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 76, 77, 78, 79
FOCUS_TIMEOUT_S = 0.5

WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


def _declare(function, restype, *argtypes) -> None:
    function.restype = restype
    function.argtypes = argtypes


# Handles are pointer-sized; without explicit types ctypes truncates them to 32 bits.
_declare(user32.GetForegroundWindow, wintypes.HWND)
_declare(user32.SetForegroundWindow, wintypes.BOOL, wintypes.HWND)
_declare(user32.BringWindowToTop, wintypes.BOOL, wintypes.HWND)
_declare(user32.IsIconic, wintypes.BOOL, wintypes.HWND)
_declare(user32.IsWindowVisible, wintypes.BOOL, wintypes.HWND)
_declare(user32.ShowWindow, wintypes.BOOL, wintypes.HWND, ctypes.c_int)
_declare(user32.WindowFromPoint, wintypes.HWND, wintypes.POINT)
_declare(user32.GetAncestor, wintypes.HWND, wintypes.HWND, wintypes.UINT)
_declare(user32.GetWindowThreadProcessId, wintypes.DWORD, wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
_declare(user32.AttachThreadInput, wintypes.BOOL, wintypes.DWORD, wintypes.DWORD, wintypes.BOOL)
_declare(user32.EnumWindows, wintypes.BOOL, WNDENUMPROC, wintypes.LPARAM)
_declare(user32.GetWindowTextLengthW, ctypes.c_int, wintypes.HWND)
_declare(user32.GetWindowTextW, ctypes.c_int, wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
_declare(user32.GetWindowRect, wintypes.BOOL, wintypes.HWND, ctypes.POINTER(wintypes.RECT))
_declare(user32.GetWindowDC, wintypes.HDC, wintypes.HWND)
_declare(user32.ReleaseDC, ctypes.c_int, wintypes.HWND, wintypes.HDC)
_declare(user32.PrintWindow, wintypes.BOOL, wintypes.HWND, wintypes.HDC, wintypes.UINT)
_declare(
    user32.SetWindowPos, wintypes.BOOL, wintypes.HWND, wintypes.HWND,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT,
)
_declare(user32.GetSystemMetrics, ctypes.c_int, ctypes.c_int)
_declare(kernel32.GetCurrentThreadId, wintypes.DWORD)
_declare(kernel32.GetCurrentProcess, wintypes.HANDLE)
_declare(kernel32.OpenProcess, wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
_declare(kernel32.CloseHandle, wintypes.BOOL, wintypes.HANDLE)
_declare(kernel32.CreateMutexW, wintypes.HANDLE, wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
_declare(advapi32.OpenProcessToken, wintypes.BOOL, wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE))
_declare(
    advapi32.GetTokenInformation, wintypes.BOOL, wintypes.HANDLE, ctypes.c_int,
    wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
)
_declare(gdi32.CreateCompatibleDC, wintypes.HDC, wintypes.HDC)
_declare(gdi32.CreateCompatibleBitmap, wintypes.HBITMAP, wintypes.HDC, ctypes.c_int, ctypes.c_int)
_declare(gdi32.SelectObject, wintypes.HGDIOBJ, wintypes.HDC, wintypes.HGDIOBJ)
_declare(gdi32.DeleteObject, wintypes.BOOL, wintypes.HGDIOBJ)
_declare(gdi32.DeleteDC, wintypes.BOOL, wintypes.HDC)
_declare(
    gdi32.GetDIBits, ctypes.c_int, wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
    wintypes.LPVOID, ctypes.POINTER(BITMAPINFOHEADER), wintypes.UINT,
)

_held_mutexes: list[int] = []


def set_dpi_aware() -> None:
    """Per-monitor awareness, so capture and input coordinates are the same physical pixels."""
    try:
        _declare(user32.SetProcessDpiAwarenessContext, wintypes.BOOL, wintypes.HANDLE)
        if user32.SetProcessDpiAwarenessContext(wintypes.HANDLE(-4)):
            return
    except AttributeError:
        pass
    try:
        ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
    except (OSError, AttributeError):
        user32.SetProcessDPIAware()


def process_elevated() -> bool:
    return _token_elevated(kernel32.GetCurrentProcess())


def run_elevated(program: str, parameters: str) -> bool:
    """Starts `program` as administrator, behind the Windows consent prompt. False when refused."""
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shell32.ShellExecuteW.argtypes = (
        wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_int,
    )
    shell32.ShellExecuteW.restype = ctypes.c_void_p
    # Above 32 is success; anything else is an error code, 5 when the prompt is declined.
    return (shell32.ShellExecuteW(None, "runas", program, parameters, None, SW_SHOWNORMAL) or 0) > 32


def single_instance(name: str) -> bool:
    handle = kernel32.CreateMutexW(None, False, name)
    if not handle:
        return True
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return False
    _held_mutexes.append(handle)
    return True


def virtual_desktop() -> tuple[int, int, int, int]:
    return (
        user32.GetSystemMetrics(SM_XVIRTUALSCREEN),
        user32.GetSystemMetrics(SM_YVIRTUALSCREEN),
        user32.GetSystemMetrics(SM_CXVIRTUALSCREEN),
        user32.GetSystemMetrics(SM_CYVIRTUALSCREEN),
    )


def find_window_by_title(substring: str) -> int:
    wanted = substring.strip().lower()
    if not wanted:
        return 0
    found: list[int] = []

    def visit(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        if wanted in buffer.value.lower():
            found.append(hwnd)
            return False
        return True

    user32.EnumWindows(WNDENUMPROC(visit), 0)
    return found[0] if found else 0


def capture_window(hwnd: int) -> Frame | None:
    if user32.IsIconic(hwnd):
        return None
    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None
    width, height = rect.right - rect.left, rect.bottom - rect.top
    if width <= 0 or height <= 0:
        return None

    window_dc = user32.GetWindowDC(hwnd)
    if not window_dc:
        return None
    memory_dc = gdi32.CreateCompatibleDC(window_dc)
    bitmap = gdi32.CreateCompatibleBitmap(window_dc, width, height)
    previous = gdi32.SelectObject(memory_dc, bitmap)
    try:
        if not user32.PrintWindow(hwnd, memory_dc, PW_RENDERFULLCONTENT):
            return None
        header = BITMAPINFOHEADER()
        header.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        header.biWidth = width
        # Negative height asks for rows top to bottom.
        header.biHeight = -height
        header.biPlanes = 1
        header.biBitCount = 32
        header.biCompression = BI_RGB
        buffer = ctypes.create_string_buffer(width * height * 4)
        gdi32.SelectObject(memory_dc, previous)
        rows = gdi32.GetDIBits(memory_dc, bitmap, 0, height, buffer, ctypes.byref(header), DIB_RGB_COLORS)
        if rows != height:
            return None
        pixels = np.frombuffer(buffer, dtype=np.uint8).reshape(height, width, 4)
        return Frame(np.ascontiguousarray(pixels[:, :, :3]), rect.left, rect.top)
    finally:
        gdi32.SelectObject(memory_dc, previous)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(memory_dc)
        user32.ReleaseDC(hwnd, window_dc)


def show_no_activate(hwnd: int) -> None:
    user32.SetWindowPos(
        hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW
    )


def round_corners(hwnd: int) -> None:
    """Rounded corners for a borderless window. Windows 11 only; earlier versions keep square ones."""
    try:
        dwmapi = ctypes.WinDLL("dwmapi")
        dwmapi.DwmSetWindowAttribute.argtypes = (wintypes.HWND, wintypes.DWORD, wintypes.LPCVOID, wintypes.DWORD)
        preference = ctypes.c_int(DWMWCP_ROUND)
        dwmapi.DwmSetWindowAttribute(
            hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(preference), ctypes.sizeof(preference)
        )
    except (OSError, AttributeError):
        pass


def dark_title_bar(hwnd: int) -> None:
    """A dark title bar for a normal window, to match the dark content. Windows 10 2004 and later."""
    try:
        dwmapi = ctypes.WinDLL("dwmapi")
        dwmapi.DwmSetWindowAttribute.argtypes = (wintypes.HWND, wintypes.DWORD, wintypes.LPCVOID, wintypes.DWORD)
        enabled = ctypes.c_int(1)
        dwmapi.DwmSetWindowAttribute(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(enabled), ctypes.sizeof(enabled))
    except (OSError, AttributeError):
        pass


class Windows:
    def foreground(self) -> int:
        return user32.GetForegroundWindow() or 0

    def set_foreground(self, hwnd: int) -> bool:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        user32.SetForegroundWindow(hwnd)
        if self._wait_foreground(hwnd):
            return True
        # Windows refuses the switch unless the caller shares input state with
        # the thread that currently owns the foreground.
        current = kernel32.GetCurrentThreadId()
        owner = user32.GetWindowThreadProcessId(self.foreground(), None)
        attached = bool(owner and owner != current and user32.AttachThreadInput(current, owner, True))
        try:
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if attached:
                user32.AttachThreadInput(current, owner, False)
        return self._wait_foreground(hwnd)

    def window_at(self, x: int, y: int) -> int:
        hwnd = user32.WindowFromPoint(wintypes.POINT(x, y))
        if not hwnd:
            return 0
        return user32.GetAncestor(hwnd, GA_ROOT) or hwnd

    def is_elevated(self, hwnd: int) -> bool:
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        process = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not process:
            # A process we may not even query is more privileged than we are.
            return True
        try:
            return _token_elevated(process)
        finally:
            kernel32.CloseHandle(process)

    def self_elevated(self) -> bool:
        return _token_elevated(kernel32.GetCurrentProcess())

    def _wait_foreground(self, hwnd: int) -> bool:
        deadline = time.monotonic() + FOCUS_TIMEOUT_S
        while time.monotonic() < deadline:
            if self.foreground() == hwnd:
                return True
            time.sleep(0.01)
        return self.foreground() == hwnd


def _token_elevated(process) -> bool:
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(process, TOKEN_QUERY, ctypes.byref(token)):
        return True
    try:
        elevation = wintypes.DWORD()
        size = wintypes.DWORD()
        ok = advapi32.GetTokenInformation(
            token, TOKEN_ELEVATION, ctypes.byref(elevation), ctypes.sizeof(elevation), ctypes.byref(size)
        )
        return bool(ok and elevation.value)
    finally:
        kernel32.CloseHandle(token)
