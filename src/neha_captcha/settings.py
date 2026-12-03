import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass
from tkinter import filedialog

from . import theme
from .config import CHOICES, Config, validate_values
from .panel import FlatButton


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    kind: str  # choice, int, text, list, bool, secret or file
    hint: str = ""

    @property
    def choices(self) -> tuple[str, ...]:
        return CHOICES.get(self.key, ())


# Two columns of sections, top to bottom.
LAYOUT: tuple[tuple[tuple[str, tuple[Field, ...]], ...], ...] = (
    (
        (
            "Detection",
            (
                Field("capture", "Capture", "choice", "screen: what is visible on any monitor. window: one window, also while covered"),
                Field("window_title", "Window title", "text", "part of the title, for capture = window"),
                Field("search", "Search area", "choice", "center: middle 60% of each frame"),
                Field("interval_ms", "Check every (ms)", "int"),
                Field("profiles", "Profiles", "list", "comma separated; empty watches all"),
            ),
        ),
        (
            "Alert",
            (
                Field("sound_file", "Sound file", "file", "a .wav; empty uses the built-in alert"),
                Field("sound_repeat_s", "Repeat every (s)", "int", "0 plays it once"),
            ),
        ),
        (
            "Phone",
            (
                Field(
                    "interactive_view", "Allow answers", "bool",
                    "lets the localhost view and paired phones send answers, clicks and drags; "
                    "pictures and alerts reach paired phones either way",
                ),
                Field(
                    "run_as_admin", "Run as administrator", "bool",
                    "restarts elevated when started; needed when the game itself runs as administrator",
                ),
                Field("stream_fps", "Live picture (fps)", "int", "pictures a second to a connected phone; 0 sends one per check"),
                Field(
                    "push_enabled", "Remote alerts", "bool",
                    "alerts paired phones through ntfy, also while the app is closed; "
                    "no captcha image or answer is sent",
                ),
                Field("push_server", "ntfy server", "text", "the ntfy app on the phone must use the same one"),
            ),
        ),
        ("Diagnostics", (Field("debug", "Debug log and frames", "bool"),)),
    ),
    (
        (
            "Optional web relay",
            (
                Field("relay", "Relay", "choice", "focus sends nothing: it brings the window forward"),
                Field("submit", "Then", "choice"),
                Field("typing", "Typing", "choice", "for relay = type"),
                Field("key_delay_ms", "Key delay (ms)", "int"),
                Field("paste_settle_ms", "Paste settle (ms)", "int", "raise it if the old clipboard gets pasted"),
                Field("hotkey", "Hotkey", "text", "like ctrl+alt+c"),
            ),
        ),
        (
            "Macro",
            (
                Field(
                    "macro_hotkey", "Pause/resume key", "text",
                    "standard key or combo, like f13 or ctrl+alt+g; empty hides the button on the panel and on phones",
                ),
            ),
        ),
        (
            "Updates",
            (
                Field("update_check", "Check for updates", "bool"),
                Field("update_repo", "Repository", "text", "owner/name"),
                Field("github_token", "GitHub token", "secret", "only for a private repository"),
            ),
        ),
    ),
)
FIELDS: tuple[Field, ...] = tuple(field for column in LAYOUT for _, section in column for field in section)


class SettingsWindow:
    """Edits every setting. `on_save` gets the new Config only when all of it is valid."""

    def __init__(
        self,
        root: tk.Misc,
        cfg: Config,
        on_save: Callable[[Config], None],
        on_window: Callable[[int], None] | None = None,
        on_pair: Callable[[], None] | None = None,
    ) -> None:
        self._on_save = on_save
        self._on_pair = on_pair
        self.vars: dict[str, tk.Variable] = {}
        self.entries: dict[str, tk.Entry] = {}
        self.is_open = True

        self.window = tk.Toplevel(root, bg=theme.PANEL, padx=22, pady=18)
        self.window.title("neha-captcha settings")
        self.window.resizable(False, False)
        self.window.protocol("WM_DELETE_WINDOW", self.cancel)
        self.window.bind("<Escape>", lambda event: self.cancel())

        tk.Label(
            self.window, text="Settings", bg=theme.PANEL, fg=theme.FG, font=(theme.FONT, 16, "bold"), anchor="w"
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))

        for index, column in enumerate(LAYOUT):
            frame = tk.Frame(self.window, bg=theme.PANEL)
            frame.grid(row=1, column=index, sticky="n", padx=(0, 28) if index == 0 else 0)
            for title, section in column:
                self._section(frame, title, section, cfg)

        footer = tk.Frame(self.window, bg=theme.PANEL)
        footer.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(14, 0))
        self.save_button = FlatButton(footer, "save", self.save)
        self.save_button.pack(side="right", ipady=7)
        self.cancel_button = FlatButton(footer, "cancel", self.cancel, primary=False)
        self.cancel_button.pack(side="right", ipady=7, padx=(0, 8))
        self.error = tk.Label(
            footer, bg=theme.PANEL, fg=theme.WARN, font=(theme.FONT, 9), anchor="w", justify="left", wraplength=520
        )
        self.error.pack(side="left", fill="x", expand=True)
        self._note = "Changes apply as soon as you save."
        self.error.config(text=self._note, fg=theme.MUTED)

        self.window.update_idletasks()
        x = (self.window.winfo_screenwidth() - self.window.winfo_reqwidth()) // 2
        y = (self.window.winfo_screenheight() - self.window.winfo_reqheight()) // 3
        self.window.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        if on_window is not None:
            on_window(int(self.window.wm_frame(), 16))

    def save(self) -> None:
        cfg, problems = validate_values(self._collect())
        if problems:
            self.error.config(text="\n".join(problems[:3]), fg=theme.WARN)
            return
        self._close()
        self._on_save(cfg)

    def cancel(self) -> None:
        self._close()

    def lift(self) -> None:
        self.window.deiconify()
        self.window.lift()
        self.window.focus_force()

    def _close(self) -> None:
        if self.is_open:
            self.is_open = False
            self.window.destroy()

    def _collect(self) -> dict:
        raw: dict[str, object] = {}
        for field in FIELDS:
            value = self.vars[field.key].get()
            if field.kind == "bool":
                raw[field.key] = bool(value)
            elif field.kind == "int":
                text = value.strip()
                # Left as text when it is not a number, so validation names the field.
                raw[field.key] = int(text) if text.lstrip("-").isdigit() else text
            elif field.kind == "list":
                raw[field.key] = [part.strip() for part in value.split(",") if part.strip()]
            else:
                raw[field.key] = value.strip()
        return raw

    def _section(self, parent: tk.Frame, title: str, section: tuple[Field, ...], cfg: Config) -> None:
        tk.Label(
            parent, text=theme.eyebrow(title), bg=theme.PANEL, fg=theme.MUTED, font=(theme.FONT, 8, "bold"), anchor="w"
        ).pack(fill="x", pady=(12, 2))
        tk.Frame(parent, bg=theme.BORDER, height=1).pack(fill="x", pady=(0, 6))
        for field in section:
            self._row(parent, field, getattr(cfg, field.key))
        if title == "Phone" and self._on_pair is not None:
            row = tk.Frame(parent, bg=theme.PANEL)
            row.pack(fill="x", pady=3)
            tk.Label(
                row, text="Phone", bg=theme.PANEL, fg=theme.FG, font=(theme.FONT, 9), anchor="w", width=19
            ).pack(side="left")
            FlatButton(row, "pair phone", self._on_pair, primary=False).pack(side="left", ipady=4)
            tk.Label(
                parent, text="shows a QR code, valid for five minutes; pairing needs no save",
                bg=theme.PANEL, fg=theme.MUTED, font=(theme.FONT, 8),
                anchor="w", justify="left", wraplength=330,
            ).pack(fill="x", padx=(2, 0))

    def _row(self, parent: tk.Frame, field: Field, value: object) -> None:
        row = tk.Frame(parent, bg=theme.PANEL)
        row.pack(fill="x", pady=3)
        tk.Label(
            row, text=field.label, bg=theme.PANEL, fg=theme.FG, font=(theme.FONT, 9), anchor="w", width=19
        ).pack(side="left")

        if field.kind == "bool":
            variable: tk.Variable = tk.BooleanVar(self.window, value=bool(value))
            tk.Checkbutton(
                row, variable=variable, bg=theme.PANEL, activebackground=theme.PANEL, selectcolor=theme.PANEL_2,
                fg=theme.FG, activeforeground=theme.FG, highlightthickness=0, bd=0, cursor="hand2",
            ).pack(side="left")
        elif field.kind == "choice":
            variable = tk.StringVar(self.window, value=str(value))
            menu = tk.OptionMenu(row, variable, *field.choices)
            menu.config(
                bg=theme.PANEL_2, fg=theme.FG, activebackground=theme.BORDER, activeforeground=theme.FG,
                highlightthickness=0, bd=0, relief="flat", font=(theme.FONT, 9), width=18, anchor="w", cursor="hand2",
            )
            menu["menu"].config(
                bg=theme.PANEL_2, fg=theme.FG, activebackground=theme.BRAND, activeforeground="#ffffff",
                bd=0, font=(theme.FONT, 9),
            )
            menu.pack(side="left")
        else:
            text = ", ".join(value) if field.kind == "list" else str(value)
            variable = tk.StringVar(self.window, value=text)
            entry = tk.Entry(
                row, textvariable=variable, bg=theme.PANEL_2, fg=theme.FG, insertbackground=theme.FG,
                relief="flat", bd=0, font=(theme.FONT, 9), width=18 if field.kind == "file" else 24,
                highlightthickness=1, highlightbackground=theme.BORDER, highlightcolor=theme.BRAND,
                show="•" if field.kind == "secret" else "",
            )
            entry.pack(side="left", ipady=4)
            self.entries[field.key] = entry
            if field.kind == "file":
                FlatButton(row, "browse", lambda: self._browse(variable), primary=False).pack(
                    side="left", padx=(6, 0), ipady=4
                )
        self.vars[field.key] = variable

        if field.hint:
            tk.Label(
                parent, text=field.hint, bg=theme.PANEL, fg=theme.MUTED, font=(theme.FONT, 8),
                anchor="w", justify="left", wraplength=330,
            ).pack(fill="x", padx=(2, 0))

    def _browse(self, variable: tk.Variable) -> None:
        path = filedialog.askopenfilename(
            parent=self.window, title="Alert sound", filetypes=[("Wave sound", "*.wav"), ("All files", "*.*")]
        )
        if path:
            variable.set(path)
