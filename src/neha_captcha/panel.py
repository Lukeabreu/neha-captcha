import tkinter as tk
from collections.abc import Callable

import numpy as np
from PIL import Image, ImageTk

from .profiles import Rect

MARGIN = 16
MAX_IMAGE_WIDTH = 360
BACKGROUND = "#1e1f22"
FIELD = "#2b2d31"
TEXT = "#f2f3f5"
MUTED = "#949ba4"
WARNING = "#f0b232"


def fit_image(bgr: np.ndarray, max_width: int = MAX_IMAGE_WIDTH) -> Image.Image:
    height, width = bgr.shape[:2]
    if width == 0 or height == 0:
        return Image.new("RGB", (1, 1))
    factor = min(max_width / width, 2.0)
    size = (max(1, round(width * factor)), max(1, round(height * factor)))
    image = Image.fromarray(np.ascontiguousarray(bgr[:, :, ::-1]))
    return image.resize(size, Image.LANCZOS if factor < 1 else Image.BICUBIC)


class Panel:
    """Borderless always-on-top window in the top-right corner of the primary monitor."""

    def __init__(
        self,
        root: tk.Tk,
        relay_mode: str,
        on_submit: Callable[[str], None],
        on_dismiss: Callable[[], None],
        on_focus: Callable[[], None],
        show_no_activate: Callable[[int], None] | None = None,
    ) -> None:
        self._on_submit = on_submit
        self._on_dismiss = on_dismiss
        self._show_no_activate = show_no_activate
        self._photo: ImageTk.PhotoImage | None = None
        self.visible = False

        self.window = tk.Toplevel(root, bg=BACKGROUND, padx=10, pady=8)
        self.window.withdraw()
        # Borderless also keeps Tk from activating the window when it is shown.
        self.window.overrideredirect(True)
        self.window.attributes("-topmost", True)

        header = tk.Frame(self.window, bg=BACKGROUND)
        header.pack(fill="x")
        self.title = tk.Label(header, bg=BACKGROUND, fg=TEXT, font=("Segoe UI", 10, "bold"), anchor="w")
        self.title.pack(side="left", fill="x", expand=True)
        close = tk.Label(header, text="×", bg=BACKGROUND, fg=MUTED, font=("Segoe UI", 12), cursor="hand2")
        close.pack(side="right")
        close.bind("<Button-1>", lambda event: self._on_dismiss())

        self.image_label = tk.Label(self.window, bg=BACKGROUND, bd=0)
        self.image_label.pack(pady=(6, 6))

        self.entry: tk.Entry | None = None
        self.focus_button: tk.Button | None = None
        if relay_mode == "focus":
            self.focus_button = tk.Button(
                self.window, text="go to window", command=on_focus, bg=FIELD, fg=TEXT,
                activebackground=FIELD, activeforeground=TEXT, relief="flat", font=("Segoe UI", 10),
            )
            self.focus_button.pack(fill="x")
        else:
            self.entry = tk.Entry(
                self.window, bg=FIELD, fg=TEXT, insertbackground=TEXT, relief="flat",
                font=("Consolas", 16), justify="center",
            )
            self.entry.pack(fill="x", ipady=4)
            self.entry.bind("<Return>", self._submit)
        # Bound on the window only: it also fires for keys pressed in the entry.
        self.window.bind("<Escape>", lambda event: self._on_dismiss())

        self.message = tk.Label(self.window, bg=BACKGROUND, fg=WARNING, font=("Segoe UI", 9), anchor="w")
        self.message.pack(fill="x", pady=(4, 0))

    def show(self, title: str) -> None:
        self.title.config(text=title)
        self._place()
        self.window.deiconify()
        if self._show_no_activate is not None:
            self._show_no_activate(self.hwnd())
        self.visible = True

    def hide(self) -> None:
        self.window.withdraw()
        self.visible = False

    def update_image(self, bgr: np.ndarray) -> None:
        self._photo = ImageTk.PhotoImage(fit_image(bgr), master=self.window)
        self.image_label.config(image=self._photo)
        self._place()

    def focus_entry(self) -> None:
        if self.entry is None:
            return
        self.window.lift()
        self.window.focus_force()
        self.entry.focus_set()
        self.entry.icursor("end")

    def clear(self) -> None:
        if self.entry is not None:
            self.entry.delete(0, "end")
        self.message.config(text="")

    def set_message(self, text: str) -> None:
        self.message.config(text=text)

    def _submit(self, event: tk.Event) -> str:
        self._on_submit(self.entry.get())
        return "break"

    def _place(self) -> None:
        self.window.update_idletasks()
        x = self.window.winfo_screenwidth() - self.window.winfo_reqwidth() - MARGIN
        self.window.geometry(f"+{max(x, 0)}+{MARGIN}")

    def screen_rect(self) -> Rect | None:
        """Where the panel is on screen, or None while hidden."""
        if not self.visible:
            return None
        return Rect(
            self.window.winfo_rootx(), self.window.winfo_rooty(),
            self.window.winfo_width(), self.window.winfo_height(),
        )

    def hwnd(self) -> int:
        return int(self.window.wm_frame(), 16)
