import enum
import time
from collections.abc import Callable
from typing import Protocol

from .config import Config
from .keys import scancode_for
from .profiles import Placement


class InputBackend(Protocol):
    def cursor_pos(self) -> tuple[int, int]: ...
    def set_cursor_pos(self, x: int, y: int) -> None: ...
    def click(self, x: int, y: int) -> None: ...
    def key_combo(self, *keys: str) -> None: ...
    def type_scancode(self, text: str) -> None: ...
    def type_unicode(self, text: str) -> None: ...


class WindowBackend(Protocol):
    def foreground(self) -> int: ...
    def set_foreground(self, hwnd: int) -> bool: ...
    def window_at(self, x: int, y: int) -> int: ...
    def is_elevated(self, hwnd: int) -> bool: ...
    def self_elevated(self) -> bool: ...


class ClipboardBackend(Protocol):
    def snapshot(self) -> object: ...
    def restore(self, snapshot: object) -> None: ...
    def set_text(self, text: str) -> None: ...


class RelayResult(enum.Enum):
    SENT = "sent"
    NEEDS_ADMIN = "needs_admin"
    NO_WINDOW = "no_window"
    NOT_FOCUSED = "not_focused"


def focus_target(placement: Placement, win: WindowBackend, target: int | None = None) -> RelayResult:
    target = target or win.window_at(placement.input.x, placement.input.y)
    if not target:
        return RelayResult.NO_WINDOW
    win.set_foreground(target)
    return RelayResult.SENT if win.foreground() == target else RelayResult.NOT_FOCUSED


def relay_answer(
    answer: str,
    placement: Placement,
    cfg: Config,
    inp: InputBackend,
    win: WindowBackend,
    clip: ClipboardBackend,
    sleep: Callable[[float], None] = time.sleep,
    restore_to: int | None = None,
    target: int | None = None,
) -> RelayResult:
    """Enters `answer` into the dialog at `placement`.

    `target` is the window the dialog was captured from, when known; otherwise
    it is the window under the input point. `restore_to` names the window that
    gets focus back; by default the one that had it.
    """
    point = placement.input
    target = target or win.window_at(point.x, point.y)
    if not target:
        return RelayResult.NO_WINDOW
    # Windows drops synthetic input aimed at a process more privileged than the sender.
    if win.is_elevated(target) and not win.self_elevated():
        return RelayResult.NEEDS_ADMIN

    delay = cfg.key_delay_ms / 1000
    previous = win.foreground()
    cursor = inp.cursor_pos()
    back_to = restore_to or previous
    if previous != target:
        win.set_foreground(target)
        sleep(delay)
    # Clicks and keys go to whatever is in front at the input point, so both
    # the foreground window and the window at that point have to be the target.
    if win.foreground() != target or win.window_at(point.x, point.y) != target:
        if back_to and win.foreground() != back_to:
            win.set_foreground(back_to)
        return RelayResult.NOT_FOCUSED

    try:
        inp.click(point.x, point.y)
        sleep(delay)
        inp.key_combo("ctrl", "a")
        sleep(delay)
        if cfg.relay == "paste":
            _paste(answer, inp, clip, sleep, delay, cfg.paste_settle_ms / 1000)
        else:
            _type(answer, cfg.typing, inp)
        sleep(delay)
        if cfg.submit == "click":
            inp.click(placement.confirm.x, placement.confirm.y)
            sleep(delay)
        elif cfg.submit == "enter":
            inp.key_combo("enter")
            sleep(delay)
    finally:
        inp.set_cursor_pos(*cursor)
        if back_to and back_to != target:
            win.set_foreground(back_to)
    return RelayResult.SENT


def _paste(answer: str, inp: InputBackend, clip: ClipboardBackend, sleep, delay: float, settle: float) -> None:
    saved = clip.snapshot()
    clip.set_text(answer)
    try:
        sleep(delay)
        inp.key_combo("ctrl", "v")
        # The target reads the clipboard after it handles the key, not during.
        sleep(settle)
    finally:
        clip.restore(saved)


def _type(answer: str, typing: str, inp: InputBackend) -> None:
    if typing == "unicode":
        inp.type_unicode(answer)
        return
    run, run_is_scancode = "", True
    for character in answer:
        is_scancode = scancode_for(character) is not None
        if run and is_scancode != run_is_scancode:
            _send_run(run, run_is_scancode, inp)
            run = ""
        run += character
        run_is_scancode = is_scancode
    if run:
        _send_run(run, run_is_scancode, inp)


def _send_run(run: str, is_scancode: bool, inp: InputBackend) -> None:
    if is_scancode:
        inp.type_scancode(run)
    else:
        inp.type_unicode(run)
