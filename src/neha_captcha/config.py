import json
import os
import tomllib
from dataclasses import dataclass, fields, replace
from pathlib import Path
from urllib.parse import urlsplit

from .keys import parse_hotkey, parse_key_combo


@dataclass(frozen=True)
class Config:
    interval_ms: int = 500
    capture: str = "screen"
    window_title: str = ""
    search: str = "center"
    profiles: tuple[str, ...] = ()
    relay: str = "paste"
    submit: str = "click"
    typing: str = "scancode"
    key_delay_ms: int = 30
    paste_settle_ms: int = 100
    hotkey: str = "ctrl+alt+c"
    macro_hotkey: str = ""
    interactive_view: bool = False
    run_as_admin: bool = False
    stream_fps: int = 12
    push_enabled: bool = False
    push_server: str = "https://ntfy.sh"
    sound_file: str = ""
    sound_repeat_s: int = 10
    update_check: bool = True
    update_repo: str = "Lukeabreu/neha-captcha"
    github_token: str = ""
    debug: bool = False


CHOICES = {
    "capture": ("screen", "window"),
    "search": ("center", "full"),
    "relay": ("paste", "type", "focus"),
    "submit": ("click", "enter", "none"),
    "typing": ("scancode", "unicode"),
}
MINIMUMS = {"interval_ms": 50, "key_delay_ms": 0, "paste_settle_ms": 0, "sound_repeat_s": 0, "stream_fps": 0}
_BOOLEANS = ("interactive_view", "run_as_admin", "push_enabled", "update_check", "debug")

# The explanation written above each key in config.toml, in file order.
_DOCS = (
    ("interval_ms", "How often the screen is checked, in milliseconds (50 or more)."),
    (
        "capture",
        'What is captured: "screen" (every monitor, sees only what is visible) or\n'
        '"window" (one window picked by window_title, also while it is covered).',
    ),
    ("window_title", 'For capture = "window": part of the window\'s title.'),
    ("search", 'Where the dialog is looked for: "center" (middle 60% of each monitor) or "full".'),
    ("profiles", "Profiles to watch. Empty means all of them."),
    (
        "relay",
        'How the answer reaches the dialog: "paste" (clipboard + Ctrl+V), "type"\n'
        '(key by key) or "focus" (nothing is sent; the window is brought to the\n'
        "front and you type there).",
    ),
    ("submit", 'After the answer is entered: "click" (the confirm button), "enter" or "none".'),
    (
        "typing",
        'Only for relay = "type": "scancode" (key positions of a US keyboard) or\n'
        '"unicode" (the characters themselves, for other layouts and ordinary apps).',
    ),
    ("key_delay_ms", "Pause between each click and key, in milliseconds."),
    (
        "paste_settle_ms",
        'Only for relay = "paste": how long the window gets to take the pasted text\n'
        "before the clipboard is put back, in milliseconds. Raise it if the old\n"
        "clipboard content gets pasted instead of the answer.",
    ),
    ("hotkey", "Global hotkey that brings the captcha window forward."),
    (
        "macro_hotkey",
        "Standard key or combo that toggles pause in your external macro tool, such as\n"
        'f13, scrolllock or "ctrl+alt+g". Empty hides the button on the panel and on paired\n'
        "phones. Proprietary Corsair G keys cannot be emitted directly; configure a standard\n"
        "combo in the macro tool instead.",
    ),
    (
        "interactive_view",
        "Allow answers, clicks and drags from the localhost WebSocket view and from\n"
        "paired phones. Off by default; the desktop panel remains the primary interface.\n"
        "Paired phones receive captcha pictures and alerts whether this is on or off;\n"
        "pairing is always available from the Settings window.",
    ),
    (
        "run_as_admin",
        "Start again as administrator when started without it; Windows asks each time.\n"
        "Needed for answers, clicks and keys to reach a program that itself runs as\n"
        "administrator, as many games do: Windows drops them otherwise.",
    ),
    (
        "stream_fps",
        "Pictures of the captcha sent to a connected phone each second while one is on\n"
        "screen, so a click or a key is seen as it lands. At most 30; 0 sends one only\n"
        "on each check. Only the captcha's own rectangle is read, never the whole screen.",
    ),
    (
        "push_enabled",
        "Alert paired phones through ntfy when a captcha appears, also while the phone app\n"
        "is closed. Off by default. Each phone listens on its own private topic in the ntfy\n"
        "app. The alert never contains the captcha image or answer; answering still uses LAN.",
    ),
    (
        "push_server",
        "The ntfy server the alerts are published to. The ntfy app on the phone must use the\n"
        "same one. The public https://ntfy.sh needs no account.",
    ),
    ("sound_file", "Alert sound: a .wav path, or empty for the built-in one."),
    ("sound_repeat_s", "Seconds between repeats of the alert while unanswered. 0 plays it once."),
    (
        "update_check",
        "Look for a newer release on GitHub (20 seconds after start, then every six\n"
        "hours). Nothing is downloaded: the panel and the tray menu link to it.",
    ),
    ("update_repo", "Where releases are published, as owner/name."),
    (
        "github_token",
        "Only for a private update_repo: a GitHub token that can read it (the\n"
        "NEHA_CAPTCHA_GITHUB_TOKEN environment variable works too). Leave empty for a\n"
        "public one: the check then reads github.com directly and does not use the\n"
        "rate-limited GitHub API.",
    ),
    ("debug", "true logs the match score every check and saves the last frame to debug/."),
)


def render_config(cfg: Config) -> str:
    """config.toml for `cfg`, every key preceded by its explanation."""
    blocks = []
    for key, explanation in _DOCS:
        comment = "\n".join(f"# {line}" for line in explanation.split("\n"))
        blocks.append(f"{comment}\n{key} = {_toml(getattr(cfg, key))}\n")
    return "\n".join(blocks)


def save_config(path: Path, cfg: Config) -> None:
    # Written beside the target and swapped in, so a crash never leaves half a file.
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(render_config(cfg), encoding="utf-8")
    os.replace(temporary, path)


def load_config(path: Path) -> tuple[Config, list[str]]:
    if not path.exists():
        path.write_text(DEFAULT_CONFIG_TOML, encoding="utf-8")
        return Config(), []
    try:
        # utf-8-sig: Notepad saves with a byte order mark, which TOML rejects.
        raw = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError, OSError) as error:
        return Config(), [f"{path.name} could not be read, using defaults: {error}"]
    return validate_values(raw)


def validate_values(raw: dict) -> tuple[Config, list[str]]:
    """A Config from loosely typed values. Each rejected value keeps its default and adds one problem line."""
    known = {field.name for field in fields(Config)}
    cfg = Config()
    problems: list[str] = []
    for key, value in raw.items():
        if key not in known:
            problems.append(f"unknown key '{key}' ignored")
            continue
        problem = _problem(key, value)
        if problem:
            shown = "(hidden)" if key == "github_token" else repr(value)
            problems.append(f"{key} = {shown} {problem}, using {getattr(cfg, key)!r}")
            continue
        cfg = replace(cfg, **{key: tuple(value) if key == "profiles" else value})
    if cfg.capture == "window" and not cfg.window_title.strip():
        problems.append('capture = "window" needs window_title, using "screen"')
        cfg = replace(cfg, capture="screen")
    return cfg, problems


def _problem(key: str, value: object) -> str | None:
    if key in CHOICES:
        if value not in CHOICES[key]:
            return f"is not one of {', '.join(CHOICES[key])}"
        return None
    if key in MINIMUMS:
        if isinstance(value, bool) or not isinstance(value, int):
            return "is not a whole number"
        if value < MINIMUMS[key]:
            return f"is below {MINIMUMS[key]}"
        return None
    if key in _BOOLEANS:
        return None if isinstance(value, bool) else "is not true or false"
    if key == "profiles":
        if isinstance(value, (list, tuple)) and all(isinstance(item, str) for item in value):
            return None
        return "is not a list of names"
    if not isinstance(value, str):
        return "is not text"
    if key == "hotkey":
        try:
            parse_hotkey(value)
        except ValueError:
            return "is not a hotkey like ctrl+alt+c"
    if key == "push_server":
        try:
            push_server_url(value)
        except ValueError:
            return "is not a web address like https://ntfy.sh"
    if key == "macro_hotkey" and value.strip():
        try:
            parse_key_combo(value)
        except ValueError:
            return "is not a standard key or combo like f13 or ctrl+alt+g"
    return None


def push_server_url(value: str) -> str:
    """The server's address without a trailing slash. ValueError unless it is plain http(s)."""
    address = value.strip().rstrip("/")
    try:
        parts = urlsplit(address)
        named = bool(parts.hostname)
    except ValueError:
        named = False
    if not named or parts.scheme not in ("http", "https") or parts.query or parts.fragment or parts.username:
        raise ValueError("not an http(s) server address")
    return address


def _toml(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, tuple):
        return "[" + ", ".join(_toml(item) for item in value) + "]"
    # A JSON string is a valid TOML basic string, except that TOML also wants DEL escaped.
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


DEFAULT_CONFIG_TOML = render_config(Config())
