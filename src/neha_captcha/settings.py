import os
import tkinter as tk
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from tkinter import filedialog

from . import __version__, theme
from .config import CHOICES, Config, validate_values
from .panel import FlatButton


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    kind: str
    hint: str = ""

    @property
    def choices(self) -> tuple[str, ...]:
        return CHOICES.get(self.key, ())


DETECTION_FIELDS = (
    Field("capture", "Capture", "choice", "Screen sees every visible monitor; Window also works while covered"),
    Field("window_title", "Window title", "text", "Part of the title, for capture = window"),
    Field("search", "Search area", "choice", "Center checks the middle 60%; Full checks the whole frame"),
    Field("interval_ms", "Check every (ms)", "int", "How often the selected source is checked"),
    Field("profiles", "Profiles", "list", "Comma separated; empty watches every bundled and custom profile"),
)
GENERAL_FIELDS = (
    Field("sound_file", "Alert sound", "file", "A .wav file; empty uses the built-in alert"),
    Field("sound_repeat_s", "Repeat alert every (s)", "int", "0 plays the alert only once"),
)
PHONE_FIELDS = (
    Field("interactive_view", "Allow answers", "bool", "Lets the localhost view and paired phones send answers, clicks and drags"),
    Field("stream_fps", "Live picture (fps)", "int", "Pictures a second to a connected phone; 0 sends one per check"),
    Field("push_enabled", "Remote alerts", "bool", "Alerts paired phones through ntfy, also while this app is closed"),
    Field("push_server", "ntfy server", "text", "The ntfy app on the phone must use this same server"),
)
INPUT_FIELDS = (
    Field("relay", "Relay", "choice", "Focus sends nothing and brings the dialog window forward"),
    Field("submit", "After the answer", "choice"),
    Field("typing", "Typing", "choice", "Used only when relay = type"),
    Field("key_delay_ms", "Key delay (ms)", "int"),
    Field("paste_settle_ms", "Paste settle (ms)", "int", "Raise it if the previous clipboard content gets pasted"),
    Field("hotkey", "Global hotkey", "text", "Brings the captcha window forward, for example ctrl+alt+c"),
    Field("macro_hotkey", "Macro pause/resume key", "text", "Standard key or combo, like f13 or ctrl+alt+g; empty hides the macro button"),
)
UPDATE_FIELDS = (
    Field("update_check", "Check for updates", "bool", "Checks GitHub after startup and then every six hours"),
    Field("update_repo", "Repository", "text", "owner/name"),
    Field("github_token", "GitHub token", "secret", "Only for a private repository"),
)
FIELDS: tuple[Field, ...] = DETECTION_FIELDS + GENERAL_FIELDS + PHONE_FIELDS + INPUT_FIELDS + UPDATE_FIELDS + (
    Field("debug", "Debug mode", "bool", "Log match scores and save the last captured frame for each profile"),
)


class Switch(tk.Canvas):
    def __init__(self, parent: tk.Misc, variable: tk.BooleanVar) -> None:
        super().__init__(
            parent, width=52, height=28, bg=theme.BG, bd=0, highlightthickness=1,
            highlightbackground=theme.BG, cursor="hand2",
        )
        self.variable = variable
        self.bind("<Button-1>", lambda event: self.toggle())
        self.bind("<Return>", lambda event: self.toggle())
        self.bind("<space>", lambda event: self.toggle())
        self.bind("<FocusIn>", lambda event: self.config(highlightbackground=theme.BRAND))
        self.bind("<FocusOut>", lambda event: self.config(highlightbackground=theme.BG))
        variable.trace_add("write", lambda *args: self._draw())
        self._draw()

    def toggle(self) -> str:
        self.variable.set(not bool(self.variable.get()))
        return "break"

    def _draw(self) -> None:
        self.delete("all")
        on = bool(self.variable.get())
        self.create_oval(0, 0, 28, 28, fill=theme.BRAND if on else theme.PANEL_2, outline="")
        self.create_rectangle(14, 0, 38, 28, fill=theme.BRAND if on else theme.PANEL_2, outline="")
        self.create_oval(24, 0, 52, 28, fill=theme.BRAND if on else theme.PANEL_2, outline=theme.BORDER)
        x = 27 if on else 3
        self.create_oval(x, 3, x + 22, 25, fill="#ffffff", outline="")


class NavButton(tk.Canvas):
    def __init__(self, parent: tk.Misc, key: str, label: str, icon: str, command: Callable[[str], None]) -> None:
        super().__init__(parent, width=190, height=46, bg=theme.BG, bd=0, highlightthickness=0, cursor="hand2")
        self.key = key
        self.label = label
        self.icon = icon
        self.command = command
        self.active = False
        self.hovered = False
        self.bind("<Button-1>", lambda event: self.command(self.key))
        self.bind("<Return>", lambda event: self.command(self.key))
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self._draw()

    def set_active(self, active: bool) -> None:
        self.active = active
        self._draw()

    def _enter(self, event) -> None:
        self.hovered = True
        self._draw()

    def _leave(self, event) -> None:
        self.hovered = False
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        background = theme.NAV_ACTIVE if self.active else theme.PANEL if self.hovered else theme.BG
        if self.active or self.hovered:
            points = (10, 0, 180, 0, 190, 0, 190, 10, 190, 36, 190, 46, 180, 46,
                      10, 46, 0, 46, 0, 36, 0, 10, 0, 0, 10, 0)
            self.create_polygon(points, smooth=True, splinesteps=36, fill=background, outline="")
        colour = theme.BRAND if self.active else theme.FG
        self._icon(colour)
        self.create_text(48, 23, text=self.label, fill=colour, font=(theme.FONT, 11), anchor="w")

    def _icon(self, colour: str) -> None:
        if self.icon == "home":
            self.create_line(14, 22, 25, 12, 36, 22, fill=colour, width=2)
            self.create_rectangle(17, 21, 33, 34, outline=colour, width=2)
        elif self.icon == "detect":
            self.create_oval(15, 13, 35, 33, outline=colour, width=2)
            self.create_oval(22, 20, 28, 26, outline=colour, width=2)
            self.create_line(25, 10, 25, 15, 25, 31, 25, 36, 12, 23, 17, 23, 33, 23, 38, 23, fill=colour, width=1)
        elif self.icon == "phone":
            self.create_rectangle(17, 10, 33, 36, outline=colour, width=2)
            self.create_line(22, 32, 28, 32, fill=colour, width=2)
        elif self.icon == "input":
            self.create_rectangle(10, 15, 40, 32, outline=colour, width=2)
            for y in (20, 25):
                for x in (16, 23, 30):
                    self.create_rectangle(x, y, x + 2, y + 2, fill=colour, outline="")
        elif self.icon == "updates":
            self.create_arc(13, 11, 37, 35, start=35, extent=285, style="arc", outline=colour, width=2)
            self.create_line(33, 10, 38, 15, 31, 17, fill=colour, width=2)
        elif self.icon == "logs":
            self.create_rectangle(15, 10, 35, 36, outline=colour, width=2)
            self.create_line(20, 18, 30, 18, 20, 24, 30, 24, 20, 30, 27, 30, fill=colour, width=1)
        else:
            self.create_oval(13, 11, 37, 35, outline=colour, width=2)
            self.create_text(25, 24, text="i", fill=colour, font=(theme.FONT, 13, "bold"))


class ScrollablePage(tk.Frame):
    def __init__(self, parent: tk.Misc, title: str) -> None:
        super().__init__(parent, bg=theme.BG)
        self.canvas = tk.Canvas(self, bg=theme.BG, bd=0, highlightthickness=0)
        self.scrollbar = tk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self._scroll)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.content = tk.Frame(self.canvas, bg=theme.BG, padx=38, pady=30)
        self.window_id = self.canvas.create_window((0, 0), window=self.content, anchor="nw")
        self.content.bind("<Configure>", self._content_resized)
        self.canvas.bind("<Configure>", self._canvas_resized)
        tk.Label(
            self.content, text=title, bg=theme.BG, fg=theme.FG,
            font=(theme.FONT, 22, "bold"), anchor="w",
        ).pack(fill="x", pady=(0, 20))

    def _content_resized(self, event) -> None:
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _scroll(self, first: str, last: str) -> None:
        self.scrollbar.set(first, last)
        if float(first) <= 0 and float(last) >= 1:
            self.scrollbar.pack_forget()
        elif not self.scrollbar.winfo_ismapped():
            self.scrollbar.pack(side="right", fill="y")

    def _canvas_resized(self, event) -> None:
        self.canvas.itemconfigure(self.window_id, width=event.width)

    def activate(self) -> None:
        self.canvas.bind_all("<MouseWheel>", self._wheel)
        self.canvas.bind_all("<Button-4>", self._wheel)
        self.canvas.bind_all("<Button-5>", self._wheel)

    def deactivate(self) -> None:
        for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.canvas.unbind_all(sequence)

    def _wheel(self, event) -> str:
        direction = -1 if getattr(event, "num", None) == 4 or getattr(event, "delta", 0) > 0 else 1
        self.canvas.yview_scroll(direction, "units")
        return "break"


class SettingsWindow:
    def __init__(
        self,
        root: tk.Misc,
        cfg: Config,
        on_save: Callable[[Config], None],
        on_window: Callable[[int], None] | None = None,
        on_pair: Callable[[], None] | None = None,
        log_path: Path | None = None,
    ) -> None:
        self._on_save = on_save
        self._on_pair = on_pair
        self.log_path = log_path
        self.vars: dict[str, tk.Variable] = {}
        self.entries: dict[str, tk.Entry] = {}
        self.pages: dict[str, ScrollablePage] = {}
        self.nav: dict[str, NavButton] = {}
        self.is_open = True
        self.current_page = "general"

        self.window = tk.Toplevel(root, bg=theme.BG)
        self.window.title("neha-captcha settings")
        self.window.minsize(900, 620)
        self.window.protocol("WM_DELETE_WINDOW", self.cancel)
        self.window.bind("<Escape>", lambda event: self.cancel())

        self._header()
        self._notice()
        body = tk.Frame(self.window, bg=theme.BG)
        body.pack(fill="both", expand=True)
        sidebar = tk.Frame(body, bg=theme.BG, width=220, padx=16, pady=20)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)
        tk.Frame(body, bg=theme.BORDER, width=1).pack(side="left", fill="y")
        main = tk.Frame(body, bg=theme.BG)
        main.pack(side="left", fill="both", expand=True)

        for key, label, icon in (
            ("general", "General", "home"),
            ("detection", "Detection", "detect"),
            ("phone", "Phone", "phone"),
            ("input", "Input", "input"),
            ("updates", "Updates", "updates"),
            ("logs", "Logs", "logs"),
            ("about", "About", "about"),
        ):
            button = NavButton(sidebar, key, label, icon, self.show_page)
            button.pack(fill="x", pady=3)
            self.nav[key] = button

        self._general_page(main, cfg)
        self._fields_page(main, "detection", "Detection", DETECTION_FIELDS, cfg)
        self._fields_page(main, "phone", "Phone", PHONE_FIELDS, cfg)
        self._pair_row(self.pages["phone"].content)
        self._fields_page(main, "input", "Input & relay", INPUT_FIELDS, cfg)
        self._fields_page(main, "updates", "Updates", UPDATE_FIELDS, cfg)
        self._logs_page(main, cfg)
        self._about_page(main)
        self._footer()
        self.show_page("general")

        width = min(1100, max(900, self.window.winfo_screenwidth() - 80))
        height = min(780, max(620, self.window.winfo_screenheight() - 100))
        self.window.update_idletasks()
        x = (self.window.winfo_screenwidth() - width) // 2
        y = (self.window.winfo_screenheight() - height) // 3
        self.window.geometry(f"{width}x{height}+{max(x, 0)}+{max(y, 0)}")
        if on_window is not None:
            on_window(int(self.window.wm_frame(), 16))

    def _header(self) -> None:
        header = tk.Frame(self.window, bg=theme.BG, padx=28, pady=18)
        header.pack(fill="x")
        tk.Label(
            header, text="NEHA CAPTCHA", bg=theme.BG, fg=theme.FG,
            font=(theme.FONT, 20, "bold"), anchor="w",
        ).pack(side="left")
        status = tk.Label(
            header, text="●  Watching for captcha", bg=theme.BG, fg=theme.MUTED,
            font=(theme.FONT, 10), anchor="w",
        )
        status.pack(side="left", padx=30)
        version = tk.Label(
            header, text=f"DESKTOP  ·  v{__version__}", bg=theme.PANEL, fg=theme.FG,
            font=(theme.FONT, 9, "bold"), padx=14, pady=7,
        )
        version.pack(side="right")

    def _notice(self) -> None:
        frame = tk.Frame(self.window, bg=theme.PANEL, padx=16, pady=10)
        frame.pack(fill="x", padx=28, pady=(0, 1))
        self._note = "Changes apply as soon as you save."
        self.error = tk.Label(
            frame, text=self._note, bg=theme.PANEL, fg=theme.MUTED,
            font=(theme.FONT, 9), anchor="w", justify="left",
        )
        self.error.pack(side="left", fill="x", expand=True)

    def _footer(self) -> None:
        footer = tk.Frame(self.window, bg=theme.BG, padx=28, pady=16)
        footer.pack(fill="x", side="bottom")
        tk.Frame(footer, bg=theme.BORDER, height=1).pack(fill="x", pady=(0, 14))
        buttons = tk.Frame(footer, bg=theme.BG)
        buttons.pack(side="right")
        self.cancel_button = FlatButton(buttons, "cancel", self.cancel, primary=False)
        self.cancel_button.pack(side="left", ipady=7, padx=(0, 10))
        self.save_button = FlatButton(buttons, "save changes", self.save)
        self.save_button.pack(side="left", ipady=7)

    def _new_page(self, parent: tk.Misc, key: str, title: str) -> ScrollablePage:
        page = ScrollablePage(parent, title)
        self.pages[key] = page
        return page

    def _general_page(self, parent: tk.Misc, cfg: Config) -> None:
        page = self._new_page(parent, "general", "General Settings")
        tk.Label(
            page.content, text="Desktop alerts and remote captcha handling.",
            bg=theme.BG, fg=theme.MUTED, font=(theme.FONT, 10), anchor="w",
        ).pack(fill="x", pady=(0, 12))
        for field in GENERAL_FIELDS:
            self._row(page.content, field, getattr(cfg, field.key))

    def _fields_page(self, parent: tk.Misc, key: str, title: str, fields: tuple[Field, ...], cfg: Config) -> None:
        page = self._new_page(parent, key, title)
        for field in fields:
            self._row(page.content, field, getattr(cfg, field.key))

    def _logs_page(self, parent: tk.Misc, cfg: Config) -> None:
        page = self._new_page(parent, "logs", "Logs")
        self._row(page.content, FIELDS[-1], cfg.debug)
        self.log_text = tk.Text(
            page.content, height=20, wrap="word", bg=theme.PANEL, fg=theme.FG,
            insertbackground=theme.FG, relief="flat", bd=0, font=(theme.MONO, 9),
            highlightthickness=1, highlightbackground=theme.BORDER, padx=12, pady=12,
        )
        self.log_text.pack(fill="both", expand=True, pady=(12, 16))
        buttons = tk.Frame(page.content, bg=theme.BG)
        buttons.pack(fill="x")
        FlatButton(buttons, "copy", self._copy_log, primary=False).pack(side="left", ipady=6)
        FlatButton(buttons, "open log file", self._open_log, primary=False).pack(side="left", padx=10, ipady=6)
        path = str(self.log_path) if self.log_path is not None else "Log is available in the desktop app"
        tk.Label(buttons, text=path, bg=theme.BG, fg=theme.MUTED, font=(theme.FONT, 8), anchor="w").pack(side="left")

    def _about_page(self, parent: tk.Misc) -> None:
        page = self._new_page(parent, "about", "About")
        for title, subtitle in (
            ("Neha Captcha", "Notices the captcha, alerts you and shows a live picture on desktop and phone"),
            ("Version", f"v{__version__}"),
            ("Source and releases", "github.com/Lukeabreu/neha-captcha"),
        ):
            row = tk.Frame(page.content, bg=theme.BG)
            row.pack(fill="x", pady=12)
            labels = tk.Frame(row, bg=theme.BG)
            labels.pack(side="left", fill="x", expand=True)
            tk.Label(labels, text=title, bg=theme.BG, fg=theme.FG, font=(theme.FONT, 11), anchor="w").pack(fill="x")
            tk.Label(labels, text=subtitle, bg=theme.BG, fg=theme.MUTED, font=(theme.FONT, 9), anchor="w").pack(fill="x")
        FlatButton(
            page.content, "open github", lambda: webbrowser.open("https://github.com/Lukeabreu/neha-captcha"), primary=False,
        ).pack(anchor="e", ipady=6)

    def _pair_row(self, parent: tk.Frame) -> None:
        if self._on_pair is None:
            return
        row = tk.Frame(parent, bg=theme.BG)
        row.pack(fill="x", pady=10)
        labels = tk.Frame(row, bg=theme.BG)
        labels.pack(side="left", fill="x", expand=True)
        tk.Label(labels, text="Pair phone", bg=theme.BG, fg=theme.FG, font=(theme.FONT, 11), anchor="w").pack(fill="x")
        tk.Label(
            labels, text="Shows a QR code, valid for five minutes; pairing needs no save",
            bg=theme.BG, fg=theme.MUTED, font=(theme.FONT, 9), anchor="w", wraplength=520, justify="left",
        ).pack(fill="x")
        FlatButton(row, "pair phone", self._on_pair, primary=False).pack(side="right", ipady=5)

    def _row(self, parent: tk.Frame, field: Field, value: object) -> None:
        row = tk.Frame(parent, bg=theme.BG)
        row.pack(fill="x", pady=9)
        labels = tk.Frame(row, bg=theme.BG)
        labels.pack(side="left", fill="x", expand=True, padx=(0, 24))
        tk.Label(
            labels, text=field.label, bg=theme.BG, fg=theme.FG,
            font=(theme.FONT, 11), anchor="w",
        ).pack(fill="x")
        if field.hint:
            tk.Label(
                labels, text=field.hint, bg=theme.BG, fg=theme.MUTED, font=(theme.FONT, 9),
                anchor="w", justify="left", wraplength=560,
            ).pack(fill="x", pady=(3, 0))

        controls = tk.Frame(row, bg=theme.BG)
        controls.pack(side="right")
        if field.kind == "bool":
            variable: tk.Variable = tk.BooleanVar(self.window, value=bool(value))
            Switch(controls, variable).pack()
        elif field.kind == "choice":
            variable = tk.StringVar(self.window, value=str(value))
            menu = tk.OptionMenu(controls, variable, *field.choices)
            menu.config(
                bg=theme.PANEL, fg=theme.FG, activebackground=theme.PANEL_2, activeforeground=theme.FG,
                highlightthickness=1, highlightbackground=theme.BORDER, bd=0, relief="flat",
                font=(theme.FONT, 10), width=18, anchor="w", cursor="hand2", padx=8, pady=6,
            )
            menu["menu"].config(
                bg=theme.PANEL, fg=theme.FG, activebackground=theme.BRAND, activeforeground="#ffffff",
                bd=0, font=(theme.FONT, 10),
            )
            menu.pack()
        else:
            text = ", ".join(value) if field.kind == "list" else str(value)
            variable = tk.StringVar(self.window, value=text)
            entry = tk.Entry(
                controls, textvariable=variable, bg=theme.PANEL, fg=theme.FG, insertbackground=theme.FG,
                relief="flat", bd=0, font=(theme.FONT, 10), width=25,
                highlightthickness=1, highlightbackground=theme.BORDER, highlightcolor=theme.BRAND,
                show="•" if field.kind == "secret" else "",
            )
            entry.pack(side="left", ipady=7)
            self.entries[field.key] = entry
            if field.kind == "file":
                FlatButton(controls, "browse", lambda: self._browse(variable), primary=False).pack(
                    side="left", padx=(8, 0), ipady=5,
                )
        self.vars[field.key] = variable

    def show_page(self, key: str) -> None:
        if key not in self.pages:
            return
        if self.current_page in self.pages:
            self.pages[self.current_page].deactivate()
        self.current_page = key
        for name, page in self.pages.items():
            page.pack_forget()
            self.nav[name].set_active(name == key)
        self.pages[key].pack(fill="both", expand=True)
        self.pages[key].activate()
        if key == "logs":
            self._refresh_logs()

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
            if self.current_page in self.pages:
                self.pages[self.current_page].deactivate()
            self.window.destroy()

    def _collect(self) -> dict:
        raw: dict[str, object] = {}
        for field in FIELDS:
            value = self.vars[field.key].get()
            if field.kind == "bool":
                raw[field.key] = bool(value)
            elif field.kind == "int":
                text = value.strip()
                raw[field.key] = int(text) if text.lstrip("-").isdigit() else text
            elif field.kind == "list":
                raw[field.key] = [part.strip() for part in value.split(",") if part.strip()]
            else:
                raw[field.key] = value.strip()
        return raw

    def _browse(self, variable: tk.Variable) -> None:
        path = filedialog.askopenfilename(
            parent=self.window, title="Alert sound", filetypes=[("Wave sound", "*.wav"), ("All files", "*.*")],
        )
        if path:
            variable.set(path)

    def _refresh_logs(self) -> None:
        if self.log_path is None:
            text = "The log viewer is available in the desktop app."
        else:
            try:
                text = self.log_path.read_text(encoding="utf-8", errors="replace")[-128_000:]
            except OSError as error:
                text = f"Log unavailable: {error}"
        self.log_text.config(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.insert("1.0", text)
        self.log_text.see("end")
        self.log_text.config(state="disabled")

    def _copy_log(self) -> None:
        self.window.clipboard_clear()
        self.window.clipboard_append(self.log_text.get("1.0", "end-1c"))
        self.error.config(text="Log copied to the clipboard.", fg=theme.MUTED)

    def _open_log(self) -> None:
        if self.log_path is None:
            return
        if os.name == "nt":
            os.startfile(self.log_path)
        else:
            webbrowser.open(self.log_path.resolve().as_uri())
