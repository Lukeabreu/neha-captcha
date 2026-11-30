import ctypes
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
# Formats whose handle is not a block of global memory and so cannot be copied byte for byte.
_HANDLE_FORMATS = {2, 3, 9, 14, 0x80, 0x82, 0x83, 0x8E}
_PRIVATE_AND_GDI_RANGE = range(0x200, 0x400)
# A snapshot is held in memory for under a second; anything larger is left out of it.
SNAPSHOT_LIMIT_BYTES = 64 * 1024 * 1024
OPEN_ATTEMPTS = 5
OPEN_RETRY_S = 0.02

user32.OpenClipboard.argtypes = (wintypes.HWND,)
user32.OpenClipboard.restype = wintypes.BOOL
user32.CloseClipboard.restype = wintypes.BOOL
user32.EmptyClipboard.restype = wintypes.BOOL
user32.IsClipboardFormatAvailable.argtypes = (wintypes.UINT,)
user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
user32.GetClipboardData.argtypes = (wintypes.UINT,)
user32.GetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.argtypes = (wintypes.UINT, wintypes.HANDLE)
user32.SetClipboardData.restype = wintypes.HANDLE
kernel32.GlobalAlloc.argtypes = (wintypes.UINT, ctypes.c_size_t)
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalLock.argtypes = (wintypes.HGLOBAL,)
kernel32.GlobalLock.restype = wintypes.LPVOID
kernel32.GlobalUnlock.argtypes = (wintypes.HGLOBAL,)
kernel32.GlobalUnlock.restype = wintypes.BOOL
kernel32.GlobalFree.argtypes = (wintypes.HGLOBAL,)
kernel32.GlobalFree.restype = wintypes.HGLOBAL
kernel32.GlobalSize.argtypes = (wintypes.HGLOBAL,)
kernel32.GlobalSize.restype = ctypes.c_size_t
user32.EnumClipboardFormats.argtypes = (wintypes.UINT,)
user32.EnumClipboardFormats.restype = wintypes.UINT


class _Open:
    def __enter__(self):
        # Another program may hold the clipboard for a moment.
        for _ in range(OPEN_ATTEMPTS):
            if user32.OpenClipboard(None):
                return self
            time.sleep(OPEN_RETRY_S)
        raise OSError(ctypes.get_last_error(), "the clipboard is in use by another program")

    def __exit__(self, *exc_info):
        user32.CloseClipboard()


class Clipboard:
    def get_text(self) -> str | None:
        with _Open():
            if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
                return None
            handle = user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return None
            pointer = kernel32.GlobalLock(handle)
            if not pointer:
                return None
            try:
                return ctypes.wstring_at(pointer)
            finally:
                kernel32.GlobalUnlock(handle)

    def set_text(self, text: str) -> None:
        self.set_raw({CF_UNICODETEXT: text.encode("utf-16-le") + b"\x00\x00"})

    def snapshot(self) -> dict[int, bytes]:
        """Everything on the clipboard that is plain memory (text, images, file lists, rich text)."""
        saved: dict[int, bytes] = {}
        total = 0
        with _Open():
            clipboard_format = user32.EnumClipboardFormats(0)
            while clipboard_format:
                data = self._read(clipboard_format)
                if data is not None and total + len(data) <= SNAPSHOT_LIMIT_BYTES:
                    saved[clipboard_format] = data
                    total += len(data)
                clipboard_format = user32.EnumClipboardFormats(clipboard_format)
        return saved

    def restore(self, snapshot: dict[int, bytes]) -> None:
        self.set_raw(snapshot)

    def set_raw(self, formats: dict[int, bytes]) -> None:
        """Replaces the clipboard content with the given formats."""
        with _Open():
            user32.EmptyClipboard()
            for clipboard_format, data in formats.items():
                handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, max(len(data), 1))
                if not handle:
                    raise OSError(ctypes.get_last_error(), "GlobalAlloc failed")
                pointer = kernel32.GlobalLock(handle)
                ctypes.memmove(pointer, data, len(data))
                kernel32.GlobalUnlock(handle)
                # On success the system owns the memory; on failure it is still ours.
                if not user32.SetClipboardData(clipboard_format, handle):
                    kernel32.GlobalFree(handle)
                    raise OSError(ctypes.get_last_error(), "SetClipboardData failed")

    @staticmethod
    def _read(clipboard_format: int) -> bytes | None:
        if clipboard_format in _HANDLE_FORMATS or clipboard_format in _PRIVATE_AND_GDI_RANGE:
            return None
        handle = user32.GetClipboardData(clipboard_format)
        if not handle:
            return None
        size = kernel32.GlobalSize(handle)
        pointer = kernel32.GlobalLock(handle)
        if not size or not pointer:
            return None
        try:
            return ctypes.string_at(pointer, size)
        finally:
            kernel32.GlobalUnlock(handle)

    def clear(self) -> None:
        with _Open():
            user32.EmptyClipboard()
