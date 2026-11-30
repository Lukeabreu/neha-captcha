import logging
import os
import queue
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .capture import Frame, ScreenSource, WindowSource
from .config import Config, load_config
from .controller import Controller
from .debug import save_debug_frame
from .detect import Match
from .keys import parse_hotkey
from .paths import app_dir, resource_dir
from .profiles import Profile, load_profiles
from .relay import focus_target, relay_answer
from .watcher import Watcher

APP_NAME = "neha-captcha"
LOG_NAME = f"{APP_NAME}.log"
POLL_MS = 50


def setup_logging(directory: Path) -> logging.Logger:
    log = logging.getLogger(APP_NAME)
    log.setLevel(logging.INFO)
    handler = RotatingFileHandler(directory / LOG_NAME, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(handler)
    return log


def close_logging(log: logging.Logger) -> None:
    for handler in list(log.handlers):
        handler.close()
        log.removeHandler(handler)


def build_watcher(
    cfg: Config, profiles: list[Profile], debug_dir: Path | None, log: logging.Logger, window_api=None
) -> Watcher:
    if cfg.capture == "window":
        if window_api is None:
            from .win32.windows import capture_window, find_window_by_title

            window_api = (find_window_by_title, capture_window)
        source = WindowSource(cfg.window_title, *window_api)
    else:
        source = ScreenSource()

    on_debug = None
    if cfg.debug and debug_dir is not None:
        by_name = {profile.name: profile for profile in profiles}

        def on_debug(name: str, frame: Frame, match: Match | None) -> None:
            if match is None:
                log.info("debug %s: frame too small for the anchor", name)
            else:
                log.info("debug %s: score %.3f at %.2fx", name, match.score, match.scale)
            save_debug_frame(debug_dir, name, frame, match, by_name[name])

    return Watcher(source, profiles, cfg.search, on_debug=on_debug, log=log)


def selfcheck(app_directory: Path, resource_directory: Path, source=None) -> int:
    """Proves a build is whole: config, bundled files, imports and one capture + detection pass."""
    log = setup_logging(app_directory)
    try:
        cfg, warnings = load_config(app_directory / "config.toml")
        for warning in warnings:
            log.warning("config: %s", warning)
        bundled = load_profiles(resource_directory / "profiles", None)
        if not any(profile.name == "daeva" for profile in bundled):
            raise RuntimeError("the bundled profiles are missing")
        if not (resource_directory / "assets" / "alert.wav").is_file():
            raise RuntimeError("the bundled alert sound is missing")
        if sys.platform == "win32":
            import tkinter  # noqa: F401

            import pystray  # noqa: F401

            from .win32 import clipboard, hotkey, input, sound, windows  # noqa: F401

        watcher = build_watcher(cfg, bundled, None, log)
        if source is not None:
            watcher.source = source
        frames = watcher.source.grab()
        watcher.source = _Replay(frames)
        watcher.tick()
        log.info("selfcheck ok (%d frame(s))", len(frames))
        return 0
    except Exception:
        log.exception("selfcheck failed")
        return 1
    finally:
        close_logging(log)


class _Replay:
    def __init__(self, frames: list[Frame]) -> None:
        self._frames = frames

    def grab(self) -> list[Frame]:
        return self._frames


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if "--selfcheck" in args:
        return selfcheck(app_dir(), resource_dir())
    if sys.platform != "win32":
        print(f"{APP_NAME} runs on Windows only")
        return 1
    return _run()


def _run() -> int:
    import tkinter as tk

    from .panel import Panel
    from .win32 import sound
    from .win32.clipboard import Clipboard
    from .win32.hotkey import HotkeyThread
    from .win32.input import Input
    from .win32.windows import Windows, set_dpi_aware, show_no_activate, single_instance

    set_dpi_aware()
    if not single_instance(APP_NAME):
        return 0

    base = app_dir()
    log = setup_logging(base)
    config_path = base / "config.toml"
    cfg, warnings = load_config(config_path)
    if cfg.debug:
        log.setLevel(logging.DEBUG)
    for warning in warnings:
        log.warning("config: %s", warning)

    profiles = load_profiles(resource_dir() / "profiles", base / "profiles", cfg.profiles)
    if not profiles:
        log.error("no profiles to watch, exiting")
        return 1
    log.info("started: watching %s, capture=%s, relay=%s", [p.name for p in profiles], cfg.capture, cfg.relay)

    windows, inputs, clipboard = Windows(), Input(cfg.key_delay_ms), Clipboard()
    custom_sound = Path(cfg.sound_file) if cfg.sound_file else None
    sound_path = custom_sound if custom_sound and custom_sound.is_file() else resource_dir() / "assets" / "alert.wav"
    if custom_sound and sound_path != custom_sound:
        log.warning("sound_file %s not found, using the built-in sound", custom_sound)

    def play_sound() -> None:
        try:
            sound.play(sound_path)
        except Exception:
            log.exception("could not play the alert sound")

    root = tk.Tk()
    root.withdraw()
    root.report_callback_exception = lambda *exc_info: log.error("panel error", exc_info=exc_info)

    # The window the person was working in, so focus can go back there after a relay.
    last_external = {"hwnd": 0}

    panel = Panel(
        root,
        cfg.relay,
        on_submit=lambda answer: controller.submit(answer),
        on_dismiss=lambda: controller.dismiss(),
        on_focus=lambda: controller.go_to_window(),
        show_no_activate=show_no_activate,
    )
    controller = Controller(
        cfg,
        panel,
        play_sound,
        relay=lambda answer, placement: relay_answer(
            answer, placement, cfg, inputs, windows, clipboard, restore_to=last_external["hwnd"] or None
        ),
        focus=lambda placement: focus_target(placement, windows),
        log=log,
    )

    watcher = build_watcher(cfg, profiles, base / "debug", log)
    actions: queue.Queue = queue.Queue()
    stop = threading.Event()

    def watch() -> None:
        interval = cfg.interval_ms / 1000
        while not stop.is_set():
            started = time.monotonic()
            if not controller.paused:
                events = watcher.tick()
                if events:
                    actions.put(("events", events))
            stop.wait(max(0.0, interval - (time.monotonic() - started)))

    hotkey = None
    try:
        hotkey = HotkeyThread(*parse_hotkey(cfg.hotkey), lambda: actions.put(("hotkey", None)))
        hotkey.start()
        if not hotkey.registered:
            log.warning("hotkey %s is taken by another program, continuing without it", cfg.hotkey)
    except ValueError as error:
        log.warning("%s, continuing without a hotkey", error)

    icon = _tray_icon(actions, controller, config_path, base / LOG_NAME)

    def drain() -> None:
        foreground = windows.foreground()
        if foreground and foreground != panel.hwnd():
            last_external["hwnd"] = foreground
        while True:
            try:
                kind, payload = actions.get_nowait()
            except queue.Empty:
                break
            if kind == "events":
                controller.handle(payload)
            elif kind == "hotkey":
                controller.hotkey()
            elif kind == "pause":
                controller.paused = not controller.paused
                log.info("paused" if controller.paused else "resumed")
            elif kind == "quit":
                root.quit()
                return
        root.after(POLL_MS, drain)

    threading.Thread(target=watch, name="watcher", daemon=True).start()
    threading.Thread(target=icon.run, name="tray", daemon=True).start()
    root.after(POLL_MS, drain)
    try:
        root.mainloop()
    finally:
        stop.set()
        icon.stop()
        if hotkey is not None:
            hotkey.stop()
        log.info("stopped")
        close_logging(log)
    return 0


def _tray_icon(actions: queue.Queue, controller: Controller, config_path: Path, log_path: Path):
    import pystray
    from PIL import Image, ImageDraw

    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((4, 4, 60, 60), radius=12, fill=(43, 45, 49, 255), outline=(240, 178, 50, 255), width=4)
    draw.line((18, 34, 28, 44, 46, 20), fill=(240, 178, 50, 255), width=6, joint="curve")

    menu = pystray.Menu(
        pystray.MenuItem(lambda item: "Resume" if controller.paused else "Pause", lambda: actions.put(("pause", None))),
        pystray.MenuItem("Open config", lambda: os.startfile(config_path)),
        pystray.MenuItem("Open log", lambda: os.startfile(log_path)),
        pystray.MenuItem("Quit", lambda: actions.put(("quit", None))),
    )
    return pystray.Icon(APP_NAME, image, APP_NAME, menu)
