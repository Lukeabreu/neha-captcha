import time
import tkinter as tk
from collections.abc import Callable

from PIL import Image, ImageTk

from . import theme
from .mobile import PairingError
from .panel import FlatButton


class PairingWindow:
    """The QR code that pairs a phone. A fresh code is generated on open and
    again whenever the five-minute validity runs out while the window is open.
    Pairing does not touch the settings and already paired phones stay paired."""

    def __init__(
        self,
        root: tk.Misc,
        make_pairing: Callable[[], tuple[dict, Image.Image]],
        on_window: Callable[[int], None] | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._make_pairing = make_pairing
        self._clock = clock
        self.is_open = True
        self._photo: ImageTk.PhotoImage | None = None
        self._expires_at = 0.0

        self.window = tk.Toplevel(root, bg=theme.PANEL, padx=22, pady=18)
        self.window.title("Pair phone")
        self.window.resizable(False, False)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Escape>", lambda event: self.close())

        tk.Label(
            self.window, text="Pair phone", bg=theme.PANEL, fg=theme.FG, font=(theme.FONT, 16, "bold"), anchor="w"
        ).pack(fill="x", pady=(0, 6))
        self.qr = tk.Label(self.window, bg=theme.PANEL)
        self.qr.pack()
        self.info = tk.Label(
            self.window, bg=theme.PANEL, fg=theme.FG, font=(theme.FONT, 9), anchor="w", justify="left"
        )
        self.info.pack(fill="x", pady=(8, 0))
        self.expiry = tk.Label(
            self.window, bg=theme.PANEL, fg=theme.MUTED, font=(theme.FONT, 8), anchor="w", justify="left"
        )
        self.expiry.pack(fill="x", pady=(2, 0))
        tk.Label(
            self.window,
            text="Scan with the neha-captcha mobile app. The phone and this PC must be on the\n"
            "same Wi-Fi network, and Windows Firewall may need to allow neha-captcha.",
            bg=theme.PANEL, fg=theme.MUTED, font=(theme.FONT, 8), anchor="w", justify="left",
        ).pack(fill="x", pady=(8, 0))
        FlatButton(self.window, "close", self.close, primary=False).pack(pady=(14, 0), ipady=7)

        self._reload()
        self.window.update_idletasks()
        x = (self.window.winfo_screenwidth() - self.window.winfo_reqwidth()) // 2
        y = (self.window.winfo_screenheight() - self.window.winfo_reqheight()) // 3
        self.window.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        if on_window is not None:
            on_window(int(self.window.wm_frame(), 16))
        self._tick()

    def close(self) -> None:
        if self.is_open:
            self.is_open = False
            self.window.destroy()

    def lift(self) -> None:
        self.window.deiconify()
        self.window.lift()
        self.window.focus_force()

    def _reload(self) -> None:
        try:
            payload, image = self._make_pairing()
        except PairingError as error:
            self._expires_at = 0.0
            self.qr.config(image="")
            self.info.config(text=str(error), fg=theme.WARN)
            self.expiry.config(text="")
            return
        self._expires_at = float(payload["expires_at"])
        # The code is drawn in screen pixels, which shrink on a high-density display.
        scale = max(1, round(self.window.winfo_fpixels("1i") / 96))
        if scale > 1:
            image = image.resize((image.width * scale, image.height * scale), Image.NEAREST)
        self._photo = ImageTk.PhotoImage(image)
        self.qr.config(image=self._photo)
        self.info.config(text=f"PC: {payload['name']}", fg=theme.FG)

    def _tick(self) -> None:
        if not self.is_open:
            return
        if self._expires_at:
            remaining = int(self._expires_at - self._clock())
            if remaining <= 0:
                self._reload()  # the shown code has expired; offer a fresh one
                remaining = int(self._expires_at - self._clock())
            self.expiry.config(text=f"this code is valid for another {remaining // 60}:{remaining % 60:02d}")
        self.window.after(1000, self._tick)
