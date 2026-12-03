import enum
import math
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
    def mouse_down(self, x: int, y: int) -> None: ...
    def mouse_move(self, x: int, y: int) -> None: ...
    def mouse_up(self, x: int, y: int) -> None: ...
    def key_combo(self, *keys: str, hold_s: float = 0.0) -> None: ...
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


# A press and its release, or a jump across the dialog, that land in the same
# rendered frame are read by games as no click or no drag at all.
PRESS_HOLD_S = 0.04
DRAG_STEP_S = 0.012
MAX_DRAG_STEP_S = 0.25
MAX_DRAG_S = 3.0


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
    prepared = _prepare_input(point.x, point.y, cfg, inp, win, sleep, restore_to, target)
    if isinstance(prepared, RelayResult):
        return prepared
    target, back_to, cursor = prepared
    delay = cfg.key_delay_ms / 1000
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
        _restore_input(inp, win, cursor, back_to, target)
    return RelayResult.SENT


def relay_interaction(
    command: dict,
    placement: Placement,
    cfg: Config,
    inp: InputBackend,
    win: WindowBackend,
    sleep: Callable[[float], None] = time.sleep,
    restore_to: int | None = None,
    target: int | None = None,
    stay: bool = False,
) -> RelayResult:
    """Relays one complete click or drag to the latest dialog placement.

    `stay` leaves the pointer and the focus where the gesture put them, for
    someone driving the dialog from another device: giving the focus back to
    the window they left would take it away from the field they just clicked.
    """
    kind = command.get("type")
    if kind == "click":
        points = [_dialog_point(command, placement.dialog)]
    elif kind == "focus_input":
        points = [(placement.input.x, placement.input.y)]
    elif kind == "confirm":
        points = [(placement.confirm.x, placement.confirm.y)]
    elif kind == "drag":
        raw_points = command.get("points")
        if not isinstance(raw_points, list) or not 2 <= len(raw_points) <= 64:
            raise ValueError("invalid drag points")
        points = [_dialog_point(point, placement.dialog) for point in raw_points]
    else:
        raise ValueError("unknown interaction")

    prepared = _prepare_input(*points[0], cfg, inp, win, sleep, restore_to, target)
    if isinstance(prepared, RelayResult):
        return prepared
    target, back_to, cursor = prepared
    try:
        try:
            inp.mouse_down(*points[0])
            sleep(PRESS_HOLD_S)
            if kind == "drag":
                for point, pause in zip(points[1:], _drag_pauses(raw_points), strict=True):
                    inp.mouse_move(*point)
                    sleep(pause)
        finally:
            inp.mouse_up(*points[-1])
    finally:
        if not stay:
            _restore_input(inp, win, cursor, back_to, target)
    return RelayResult.SENT


def relay_keys(
    command: dict,
    placement: Placement,
    cfg: Config,
    inp: InputBackend,
    win: WindowBackend,
    sleep: Callable[[float], None] = time.sleep,
    target: int | None = None,
) -> RelayResult:
    """Types live text or presses one key in the dialog's window, which keeps the focus.

    Nothing is clicked first: the keys go wherever that window's caret is.
    """
    point = placement.input
    target = target or win.window_at(point.x, point.y)
    if not target:
        return RelayResult.NO_WINDOW
    if win.is_elevated(target) and not win.self_elevated():
        return RelayResult.NEEDS_ADMIN
    if win.foreground() != target:
        win.set_foreground(target)
        sleep(cfg.key_delay_ms / 1000)
    if win.foreground() != target:
        return RelayResult.NOT_FOCUSED
    if command.get("type") == "text":
        _type(command["text"], cfg.typing, inp)
    elif command.get("type") == "key":
        inp.key_combo(command["key"])
    else:
        raise ValueError("unknown key command")
    return RelayResult.SENT


def _drag_pauses(raw_points: list) -> list[float]:
    """Seconds to wait after each move, following the gesture's own timing when it was sent.

    Each point may carry `t`, milliseconds since the gesture began. Without usable
    times the moves are evenly paced. A long gesture is compressed to MAX_DRAG_S,
    since the Tk thread relays it and nothing else runs meanwhile.
    """
    times = [point.get("t") for point in raw_points]
    timed = all(
        isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0
        for value in times
    ) and all(later >= earlier for earlier, later in zip(times, times[1:]))
    if timed:
        pauses = [min((later - earlier) / 1000, MAX_DRAG_STEP_S) for earlier, later in zip(times, times[1:])]
    else:
        pauses = [DRAG_STEP_S] * (len(raw_points) - 1)
    total = sum(pauses)
    if total > MAX_DRAG_S:
        pauses = [pause * MAX_DRAG_S / total for pause in pauses]
    # The last pause is the hold before release, so the final position registers.
    pauses[-1] = max(pauses[-1], PRESS_HOLD_S)
    return pauses


def _dialog_point(point: object, dialog) -> tuple[int, int]:
    if not isinstance(point, dict):
        raise ValueError("a point must be an object")
    coordinates = []
    for name, start, size in (("x", dialog.x, dialog.w), ("y", dialog.y, dialog.h)):
        value = point.get(name)
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or not 0 <= value <= 1
        ):
            raise ValueError("coordinates must be between 0 and 1")
        coordinates.append(start + round(value * (size - 1)))
    return coordinates[0], coordinates[1]


def _prepare_input(
    x: int,
    y: int,
    cfg: Config,
    inp: InputBackend,
    win: WindowBackend,
    sleep: Callable[[float], None],
    restore_to: int | None,
    target: int | None,
) -> tuple[int, int | None, tuple[int, int]] | RelayResult:
    target = target or win.window_at(x, y)
    if not target:
        return RelayResult.NO_WINDOW
    # Windows drops synthetic input aimed at a process more privileged than the sender.
    if win.is_elevated(target) and not win.self_elevated():
        return RelayResult.NEEDS_ADMIN

    previous = win.foreground()
    cursor = inp.cursor_pos()
    back_to = restore_to or previous
    if previous != target:
        win.set_foreground(target)
        sleep(cfg.key_delay_ms / 1000)
    # Input goes to whatever is in front at this point, so both must be the target.
    if win.foreground() != target or win.window_at(x, y) != target:
        if back_to and win.foreground() != back_to:
            win.set_foreground(back_to)
        return RelayResult.NOT_FOCUSED
    return target, back_to, cursor


def _restore_input(
    inp: InputBackend, win: WindowBackend, cursor: tuple[int, int], back_to: int | None, target: int
) -> None:
    try:
        inp.set_cursor_pos(*cursor)
    finally:
        if back_to and back_to != target:
            win.set_foreground(back_to)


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
