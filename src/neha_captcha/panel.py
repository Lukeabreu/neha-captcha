import tkinter as tk
from collections.abc import Callable

import numpy as np
from PIL import Image, ImageTk

from . import theme
from .profiles import Rect

MARGIN = 16
MAX_IMAGE_WIDTH = 360


def fit_image(bgr: np.ndarray, max_width: int = MAX_IMAGE_WIDTH) -> Image.Image:
    height, width = bgr.shape[:2]
    if width == 0 or height == 0:
        return Image.new("RGB", (1, 1))
    factor = min(max_width / width, 2.0)
    size = (max(1, round(width * factor)), max(1, round(height * factor)))
    image = Image.fromarray(np.ascontiguousarray(bgr[:, :, ::-1]))
    return image.resize(size, Image.LANCZOS if factor < 1 else Image.BICUBIC)


class FlatButton(tk.Label):
    """A label that behaves like a button: native buttons ignore colours on some platforms."""

    def __init__(self, parent: tk.Misc, label: str, command: Callable[[], object], primary: bool = True) -> None:
        resting = theme.BRAND if primary else theme.PANEL_2
        hovered = theme.BRAND_ACTIVE if primary else theme.BORDER
        super().__init__(
            parent, text=theme.eyebrow(label), bg=resting, fg="#ffffff" if primary else theme.FG,
            font=(theme.FONT, 8, "bold"), cursor="hand2", padx=16,
        )
        self._command = command
        self.bind("<Button-1>", lambda event: self.invoke())
        self.bind("<Enter>", lambda event: self.config(bg=hovered))
        self.bind("<Leave>", lambda event: self.config(bg=resting))

    def invoke(self) -> None:
        self._command()


class Panel:
    """Borderless always-on-top card in the top-right corner of the primary monitor."""

    def __init__(
        self,
        root: tk.Tk,
        relay_mode: str,
        on_submit: Callable[[str], None],
        on_dismiss: Callable[[], None],
        on_focus: Callable[[], None],
        show_no_activate: Callable[[int], None] | None = None,
        version: str = "",
        hotkey: str = "",
    ) -> None:
        self._on_submit = on_submit
        self._on_dismiss = on_dismiss
        self._show_no_activate = show_no_activate
        self._on_update_click: Callable[[], None] | None = None
        self._photo: ImageTk.PhotoImage | None = None
        self.visible = False

        # The window itself is the one-pixel border around the card.
        self.window = tk.Toplevel(root, bg=theme.BORDER, padx=1, pady=1)
        self.window.withdraw()
        # Borderless also keeps Tk from activating the window when it is shown.
        self.window.overrideredirect(True)
        self.window.attributes("-topmost", True)

        self.card = tk.Frame(self.window, bg=theme.PANEL, padx=14, pady=12)
        self.card.pack(fill="both", expand=True)

        header = tk.Frame(self.card, bg=theme.PANEL)
        header.pack(fill="x")
        dot = tk.Canvas(header, width=14, height=14, bg=theme.PANEL, highlightthickness=0)
        dot.create_oval(1, 1, 13, 13, fill="#1f3d2a", outline="")
        dot.create_oval(4, 4, 10, 10, fill=theme.OK, outline="")
        dot.pack(side="left", padx=(0, 8))
        self.title = tk.Label(header, bg=theme.PANEL, fg=theme.FG, font=(theme.FONT, 9, "bold"), anchor="w")
        self.title.pack(side="left", fill="x", expand=True)
        close = tk.Label(
            header, text="✕", bg=theme.PANEL, fg=theme.MUTED, font=(theme.FONT, 10), cursor="hand2", padx=4
        )
        close.pack(side="right")
        close.bind("<Button-1>", lambda event: self._on_dismiss())
        close.bind("<Enter>", lambda event: close.config(fg=theme.FG))
        close.bind("<Leave>", lambda event: close.config(fg=theme.MUTED))

        picture = tk.Frame(self.card, bg=theme.BORDER, padx=1, pady=1)
        picture.pack(pady=(10, 10))
        self.image_label = tk.Label(picture, bg=theme.BG, bd=0)
        self.image_label.pack()

        self.entry: tk.Entry | None = None
        self.send_button: FlatButton | None = None
        self.focus_button: FlatButton | None = None
        if relay_mode == "focus":
            self.focus_button = FlatButton(self.card, "go to window", on_focus)
            self.focus_button.pack(fill="x", ipady=9)
            hints = ["Esc hides"]
            if hotkey:
                hints.append(f"{hotkey} goes to the window")
        else:
            row = tk.Frame(self.card, bg=theme.PANEL)
            row.pack(fill="x")
            self.send_button = FlatButton(row, "send", self._submit)
            self.send_button.pack(side="right", fill="y", padx=(8, 0))
            self.entry = tk.Entry(
                row, bg=theme.PANEL_2, fg=theme.FG, insertbackground=theme.FG, relief="flat", bd=0,
                font=(theme.MONO, 16), justify="center", width=12,
                highlightthickness=2, highlightbackground=theme.BORDER, highlightcolor=theme.BRAND,
            )
            self.entry.pack(side="left", fill="x", expand=True, ipady=5)
            self.entry.bind("<Return>", self._submit)
            hints = ["Enter sends", "Esc hides"]
            if hotkey:
                hints.append(f"{hotkey} jumps here")
        # Bound on the window only: it also fires for keys pressed in the entry.
        self.window.bind("<Escape>", lambda event: self._on_dismiss())

        tk.Label(
            self.card, text="  ·  ".join(hints), bg=theme.PANEL, fg=theme.MUTED, font=(theme.FONT, 8), anchor="w"
        ).pack(fill="x", pady=(8, 0))
        self.message = tk.Label(self.card, bg=theme.PANEL, fg=theme.WARN, font=(theme.FONT, 9), anchor="w")
        self.message.pack(fill="x", pady=(2, 0))

        footer = tk.Frame(self.card, bg=theme.PANEL)
        footer.pack(fill="x", pady=(4, 0))
        self.version_label = tk.Label(
            footer, text=f"v{version}" if version else "", bg=theme.PANEL, fg=theme.MUTED, font=(theme.FONT, 8)
        )
        self.version_label.pack(side="left")
        self.update_label = tk.Label(
            footer, bg=theme.PANEL, fg=theme.HOT, font=(theme.FONT, 8, "bold"), cursor="hand2"
        )
        self.update_label.pack(side="right")
        self.update_label.bind("<Button-1>", self._update_clicked)

    def show(self, title: str) -> None:
        self.title.config(text=theme.eyebrow(title))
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

    def set_update(self, text: str | None, on_click: Callable[[], None] | None = None) -> None:
        """Shows (or with None, removes) the clickable notice that a newer version exists."""
        self._on_update_click = on_click if text else None
        self.update_label.config(text=text or "")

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

    def _submit(self, event: tk.Event | None = None) -> str:
        self._on_submit(self.entry.get())
        return "break"

    def _update_clicked(self, event: tk.Event) -> None:
        if self._on_update_click is not None:
            self._on_update_click()

    def _place(self) -> None:
        self.window.update_idletasks()
        x = self.window.winfo_screenwidth() - self.window.winfo_reqwidth() - MARGIN
        self.window.geometry(f"+{max(x, 0)}+{MARGIN}")
