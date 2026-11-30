import tomllib
from dataclasses import dataclass, fields, replace
from pathlib import Path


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
    sound_file: str = ""
    sound_repeat_s: int = 10
    update_check: bool = True
    update_repo: str = "Lukeabreu/neha-captcha"
    github_token: str = ""
    debug: bool = False


DEFAULT_CONFIG_TOML = """\
# How often the screen is checked, in milliseconds (50 or more).
interval_ms = 500

# What is captured: "screen" (every monitor, sees only what is visible) or
# "window" (one window picked by window_title, also while it is covered).
capture = "screen"
window_title = ""

# Where the dialog is looked for: "center" (middle 60% of each monitor) or "full".
search = "center"

# Profiles to watch. Empty means all of them.
profiles = []

# How the answer reaches the dialog: "paste" (clipboard + Ctrl+V), "type"
# (key by key) or "focus" (nothing is sent; the window is brought to the
# front and you type there).
relay = "paste"

# After the answer is entered: "click" (the confirm button), "enter" or "none".
submit = "click"

# Only for relay = "type": "scancode" (key positions of a US keyboard) or
# "unicode" (the characters themselves, for other layouts and ordinary apps).
typing = "scancode"

# Pause between each click and key, in milliseconds.
key_delay_ms = 30

# Only for relay = "paste": how long the window gets to take the pasted text
# before the clipboard is put back, in milliseconds. Raise it if the old
# clipboard content gets pasted instead of the answer.
paste_settle_ms = 100

# Global hotkey that jumps to the panel (or to the window in "focus" mode).
hotkey = "ctrl+alt+c"

# Alert sound: a .wav path, or empty for the built-in one.
sound_file = ""

# Seconds between repeats of the alert while unanswered. 0 plays it once.
sound_repeat_s = 10

# Look for a newer release on GitHub (20 seconds after start, then every six
# hours). Nothing is downloaded: the panel and the tray menu link to it.
update_check = true
update_repo = "Lukeabreu/neha-captcha"

# Only for a private update_repo: a GitHub token that can read it (the
# NEHA_CAPTCHA_GITHUB_TOKEN environment variable works too). Leave empty for a
# public one: the check then reads github.com directly and does not use the
# rate-limited GitHub API.
github_token = ""

# true logs the match score every check and saves the last frame to debug/.
debug = false
"""

_CHOICES = {
    "capture": ("screen", "window"),
    "search": ("center", "full"),
    "relay": ("paste", "type", "focus"),
    "submit": ("click", "enter", "none"),
    "typing": ("scancode", "unicode"),
}
_MINIMUMS = {"interval_ms": 50, "key_delay_ms": 0, "paste_settle_ms": 0, "sound_repeat_s": 0}


def load_config(path: Path) -> tuple[Config, list[str]]:
    if not path.exists():
        path.write_text(DEFAULT_CONFIG_TOML, encoding="utf-8")
        return Config(), []
    try:
        # utf-8-sig: Notepad saves with a byte order mark, which TOML rejects.
        raw = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError, OSError) as error:
        return Config(), [f"{path.name} could not be read, using defaults: {error}"]

    known = {field.name for field in fields(Config)}
    cfg = Config()
    warnings: list[str] = []
    for key, value in raw.items():
        if key not in known:
            warnings.append(f"unknown key '{key}' ignored")
            continue
        problem = _problem(key, value)
        if problem:
            warnings.append(f"{key} = {value!r} {problem}, using {getattr(cfg, key)!r}")
            continue
        cfg = replace(cfg, **{key: tuple(value) if key == "profiles" else value})
    if cfg.capture == "window" and not cfg.window_title.strip():
        warnings.append('capture = "window" needs window_title, using "screen"')
        cfg = replace(cfg, capture="screen")
    return cfg, warnings


def _problem(key: str, value: object) -> str | None:
    if key in _CHOICES:
        if value not in _CHOICES[key]:
            return f"is not one of {', '.join(_CHOICES[key])}"
        return None
    if key in _MINIMUMS:
        if isinstance(value, bool) or not isinstance(value, int):
            return "is not a whole number"
        if value < _MINIMUMS[key]:
            return f"is below {_MINIMUMS[key]}"
        return None
    if key in ("debug", "update_check"):
        return None if isinstance(value, bool) else "is not true or false"
    if key == "profiles":
        if isinstance(value, list) and all(isinstance(item, str) for item in value):
            return None
        return "is not a list of names"
    return None if isinstance(value, str) else "is not text"
