import itertools
import logging
import time
from collections.abc import Callable
from typing import Protocol

import numpy as np

from .alert import AlertTimer
from .config import Config
from .relay import RelayResult
from .watcher import Appeared, Detection, Gone, Missed, Updated

MESSAGES = {
    RelayResult.NEEDS_ADMIN: "run neha-captcha as administrator",
    RelayResult.NO_WINDOW: "could not focus the window",
    RelayResult.NOT_FOCUSED: "could not focus the window",
}
RELAY_ERROR_MESSAGE = "could not send the answer, see the log"
NOT_ON_SCREEN_MESSAGE = "the dialog is not on screen right now"


class PanelPort(Protocol):
    visible: bool

    def show(self, title: str) -> None: ...
    def hide(self) -> None: ...
    def update_image(self, bgr: np.ndarray) -> None: ...
    def clear(self) -> None: ...
    def set_message(self, text: str) -> None: ...


class Controller:
    """Turns watcher events and panel actions into sound, panel and relay calls.

    One dialog is tracked at a time; another profile's events wait until it is gone.
    """

    def __init__(
        self,
        cfg: Config,
        panel: PanelPort,
        play_sound: Callable[[], None],
        relay: Callable[[str, Detection], RelayResult],
        focus: Callable[[Detection], RelayResult],
        clock: Callable[[], float] = time.monotonic,
        log: logging.Logger | None = None,
        interact: Callable[[dict, Detection, bool], RelayResult] | None = None,
        type_keys: Callable[[dict, Detection], RelayResult] | None = None,
        on_frame: Callable[[int | None, Detection | None], None] | None = None,
        on_session: Callable[[str], None] | None = None,
        web_status: Callable[[str], None] | None = None,
    ) -> None:
        self._cfg = cfg
        self._panel = panel
        self._play_sound = play_sound
        self._relay = relay
        self._focus = focus
        self._interact = interact
        self._type_keys = type_keys
        self._on_frame = on_frame or (lambda frame_id, detection: None)
        # "appeared" marks a genuinely new captcha session, "gone" its end; a
        # transient Missed fires neither, so mobile countdowns stay put.
        self._on_session = on_session or (lambda event: None)
        self._web_status = web_status or (lambda status: None)
        self._clock = clock
        self._log = log or logging.getLogger(__name__)
        self._alert = AlertTimer(cfg.sound_repeat_s)
        self._frame_ids = itertools.count(1)
        self._frame_id: int | None = None
        # The oldest frame that shows the dialog where it is now. A remote
        # command aims at normalized dialog coordinates, so any frame from here
        # on is still a true picture of where its input lands.
        self._placed_since: int | None = None
        self._current: Detection | None = None
        # False while the dialog was not seen on the latest tick; nothing is
        # relayed then, since it may already have closed.
        self._seen = False
        self._dismissed = False
        self._paused = False

    @property
    def paused(self) -> bool:
        return self._paused

    @paused.setter
    def paused(self, value: bool) -> None:
        self._paused = value
        if value:
            self._forget()

    def handle(self, events: list[Appeared | Updated | Missed | Gone]) -> None:
        if self._paused:
            return
        for event in events:
            if isinstance(event, Missed):
                if self._current is not None and self._current.profile_name == event.profile_name:
                    self._seen = False
                    self._frame_id = None
                    self._on_frame(None, None)
            elif isinstance(event, Gone):
                if self._current is not None and self._current.profile_name == event.profile_name:
                    self._log.info("%s gone", event.profile_name)
                    self._forget()
            elif self._current is None:
                self._adopt(event.detection)
            elif self._current.profile_name == event.detection.profile_name:
                self._refresh(event.detection)

    def submit(self, answer: str) -> None:
        answer = answer.strip()
        if not answer:
            return
        if self._current is None:
            if self._panel.visible:
                self._panel.hide()
            return
        if not self._seen:
            self._panel.set_message(NOT_ON_SCREEN_MESSAGE)
            return
        try:
            result = self._relay(answer, self._current)
        except Exception:
            # The answer is deliberately not part of any log line.
            self._log.exception("relay failed")
            self._panel.set_message(RELAY_ERROR_MESSAGE)
            return
        self._log.info("relay result: %s", result.value)
        self._finish(result, clear=True)

    def web_input(self, command: dict) -> None:
        self._remote_input(command, self._web_status, phone=False)

    def mobile_input(self, command: dict, status: Callable[[str], None]) -> None:
        """A command from a paired phone. The switch is re-checked here, on the Tk
        thread, so a command queued while the stream was on cannot inject input
        after it was switched off."""
        if not self._cfg.interactive_view:
            status("stream_off")
            return
        self._remote_input(command, status, phone=True)

    def _remote_input(self, command: dict, status: Callable[[str], None], phone: bool) -> None:
        """`phone` says the sender is away from this PC: its gestures keep the
        focus in the dialog's window, and only it may type there key by key."""
        frame_id = command.get("frame_id")
        if (
            self._current is None
            or not self._seen
            or self._frame_id is None
            or self._placed_since is None
            or not isinstance(frame_id, int)
            or not self._placed_since <= frame_id <= self._frame_id
        ):
            status("stale")
            return
        if self._cfg.relay == "focus":
            status("focus_mode")
            return
        kind = command.get("type")
        try:
            if kind == "answer":
                result = self._relay(command["answer"], self._current)
            elif kind in {"click", "drag"} and self._interact is not None:
                result = self._interact(command, self._current, phone)
            elif kind in {"focus_input", "confirm"} and phone and self._interact is not None:
                result = self._interact(command, self._current, True)
            elif kind in {"text", "key"} and phone and self._type_keys is not None:
                result = self._type_keys(command, self._current)
            else:
                status("invalid")
                return
        except Exception:
            self._log.exception("web relay failed")
            status("error")
            return
        self._log.info("web relay result: %s", result.value)
        if kind == "answer":
            self._finish(result, clear=True)
        status(result.value)

    def go_to_window(self) -> None:
        if self._current is None:
            return
        try:
            result = self._focus(self._current)
        except Exception:
            self._log.exception("focus failed")
            self._panel.set_message(MESSAGES[RelayResult.NOT_FOCUSED])
            return
        self._log.info("focus result: %s", result.value)
        self._finish(result, clear=False)

    def dismiss(self) -> None:
        self._dismissed = True
        self._panel.hide()

    def hotkey(self) -> None:
        if self._current is not None:
            self.go_to_window()

    def _finish(self, result: RelayResult, clear: bool) -> None:
        if result is RelayResult.SENT:
            self._alert.answered()
            if clear:
                self._panel.clear()
        else:
            self._panel.set_message(MESSAGES[result])

    def _adopt(self, detection: Detection) -> None:
        self._log.info(
            "%s appeared (score %.2f, scale %.2f)", detection.profile_name, detection.score, detection.scale
        )
        self._current = detection
        self._seen = True
        self._frame_id = next(self._frame_ids)
        self._placed_since = self._frame_id
        self._on_session("appeared")
        self._on_frame(self._frame_id, detection)
        self._dismissed = False
        self._alert.appeared(self._clock())
        self._play_sound()
        self._panel.show(detection.profile_name)
        self._panel.update_image(detection.crop)

    def _refresh(self, detection: Detection) -> None:
        moved = detection.placement != self._current.placement
        self._current = detection
        self._seen = True
        self._frame_id = next(self._frame_ids)
        if moved or self._placed_since is None:
            self._placed_since = self._frame_id
        self._on_frame(self._frame_id, detection)
        if self._dismissed:
            return
        self._panel.update_image(detection.crop)
        if self._alert.due(self._clock()):
            self._play_sound()

    def _forget(self) -> None:
        self._current = None
        self._frame_id = None
        self._placed_since = None
        self._on_session("gone")
        self._on_frame(None, None)
        self._dismissed = False
        self._alert.gone()
        if self._panel.visible:
            self._panel.hide()
        self._panel.clear()
