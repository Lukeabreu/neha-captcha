import ctypes
import threading

import pystray
from pystray._util import win32


class Icon(pystray.Icon):
    """The tray icon, made to survive display changes.

    The stock icon answers every display change by deleting itself and adding
    itself back once, without looking at the result. While the taskbar is
    being rebuilt (a monitor unplugged, powered off or switched to another
    input) that add fails and the icon stays gone. This one never deletes
    itself, and `ensure` puts it back whenever it is found missing.
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        # ensure() runs on another thread than the icon's own message loop.
        self._ensure_lock = threading.Lock()

    def ensure(self) -> str:
        """Makes sure the icon is in the notification area: 'present', 'added' or 'missing'."""
        with self._ensure_lock:
            return self._ensure()

    def _on_display_change(self, wparam, lparam):
        if not self.visible:
            return
        with self._ensure_lock:
            # Redrawn for the new scale, which is what the stock handler deleted the icon for.
            self._release_icon()
            self._ensure()

    def _ensure(self) -> str:
        if not self.visible or not getattr(self, "_hwnd", None):
            return "missing"
        self._assert_icon_handle()
        shown = win32.NIF_ICON | win32.NIF_TIP
        # Modifying an icon that is not there fails, which is how its absence is noticed.
        if self._shell(win32.NIM_MODIFY, shown, hIcon=self._icon_handle, szTip=self.title):
            return "present"
        added = self._shell(
            win32.NIM_ADD,
            win32.NIF_MESSAGE | shown,
            uCallbackMessage=win32.WM_NOTIFY,
            hIcon=self._icon_handle,
            szTip=self.title,
        )
        return "added" if added else "missing"

    def _shell(self, code: int, flags: int, **fields) -> bool:
        data = win32.NOTIFYICONDATAW(
            cbSize=ctypes.sizeof(win32.NOTIFYICONDATAW), hWnd=self._hwnd, hID=id(self), uFlags=flags, **fields
        )
        return bool(win32.Shell_NotifyIcon(code, data))
