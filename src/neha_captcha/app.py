import logging
import os
import queue
import sys
import threading
import time
import webbrowser
from logging.handlers import RotatingFileHandler
from pathlib import Path

import cv2

from . import __version__
from .capture import Frame, ScreenSource, WindowSource
from .config import Config, load_config
from .controller import Controller
from .debug import save_debug_frame
from .detect import Match, best_match, search_region
from .keys import parse_hotkey
from .paths import app_dir, resource_dir
from .profiles import Profile, Rect, load_profiles
from .relay import focus_target, relay_answer
from .update import Release, check_for_update, fetch_latest, is_newer, poll_updates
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


def select_profiles(
    builtin_dir: Path, override_dir: Path | None, only: tuple[str, ...], log: logging.Logger
) -> list[Profile]:
    """The configured profiles; a name that does not exist is reported, never fatal."""
    everything = load_profiles(builtin_dir, override_dir)
    if not only:
        return everything
    known = {profile.name for profile in everything}
    for name in only:
        if name not in known:
            log.warning("profile '%s' does not exist (have: %s)", name, ", ".join(sorted(known)) or "none")
    chosen = [profile for profile in everything if profile.name in only]
    if not chosen:
        log.warning("none of the configured profiles exist, watching every profile")
        return everything
    return chosen


class ActionPump:
    """Runs queued work on the Tk thread. One failing action never stops the rest."""

    def __init__(
        self,
        actions: queue.Queue,
        controller,
        log: logging.Logger,
        on_pause_changed=lambda: None,
        on_update=lambda release: None,
    ) -> None:
        self._actions = actions
        self._controller = controller
        self._log = log
        self._on_pause_changed = on_pause_changed
        self._on_update = on_update

    def process(self) -> bool:
        """False once quit was requested."""
        while True:
            try:
                kind, payload = self._actions.get_nowait()
            except queue.Empty:
                return True
            if kind == "quit":
                return False
            try:
                if kind == "events":
                    self._controller.handle(payload)
                elif kind == "hotkey":
                    self._controller.hotkey()
                elif kind == "pause":
                    self._controller.paused = not self._controller.paused
                    self._log.info("paused" if self._controller.paused else "resumed")
                    self._on_pause_changed()
                elif kind == "update":
                    self._on_update(payload)
            except Exception:
                self._log.exception("%s action failed", kind)


def build_watcher(
    cfg: Config,
    profiles: list[Profile],
    debug_dir: Path | None,
    log: logging.Logger,
    window_api=None,
    mask=None,
    layout=None,
) -> Watcher:
    if cfg.capture == "window":
        if window_api is None:
            from .win32.windows import capture_window, find_window_by_title

            window_api = (find_window_by_title, capture_window)
        source = WindowSource(cfg.window_title, *window_api, log=log)
    else:
        source = ScreenSource(layout=layout)

    on_debug = None
    if cfg.debug and debug_dir is not None:
        by_name = {profile.name: profile for profile in profiles}

        def on_debug(name: str, frame: Frame, match: Match | None) -> None:
            if match is None:
                log.info("debug %s: frame too small for the anchor", name)
            else:
                log.info("debug %s: score %.3f at %.2fx", name, match.score, match.scale)
            save_debug_frame(debug_dir, name, frame, match, by_name[name])

    return Watcher(source, profiles, cfg.search, on_debug=on_debug, log=log, mask=mask)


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
        watcher = build_watcher(cfg, bundled, None, log)
        if source is not None:
            watcher.source = source
        frames = watcher.source.grab()
        # Detection is run directly: Watcher.tick would log an error and carry on.
        for frame in frames:
            gray = cv2.cvtColor(frame.image, cv2.COLOR_BGR2GRAY)
            for profile in bundled:
                best_match(gray, profile.anchor, search_region(gray.shape[1], gray.shape[0], cfg.search))
        if sys.platform == "win32":
            _selfcheck_windows_parts(frames)
        log.info("selfcheck ok (%d frame(s))", len(frames))
        return 0
    except Exception:
        log.exception("selfcheck failed")
        return 1
    finally:
        close_logging(log)


def _selfcheck_windows_parts(frames: list[Frame]) -> None:
    """Builds the panel and the tray icon once, so a missing bundled piece fails here."""
    import tkinter as tk

    from .panel import Panel
    from .win32 import clipboard, hotkey, input, sound, windows  # noqa: F401

    root = tk.Tk()
    try:
        root.withdraw()
        panel = Panel(
            root, "paste", lambda answer: None, lambda: None, lambda: None,
            _show_hook(windows), version=__version__, hotkey="ctrl+alt+c",
        )
        panel.set_update("v9.9.9 available", lambda: None)
        panel.show("selfcheck")
        if frames:
            panel.update_image(frames[0].image[:186, :234])
        root.update()
        panel.hide()
    finally:
        root.destroy()
    _tray_icon(queue.Queue(), None, Path("config.toml"), Path(LOG_NAME), {"release": None})


def _show_hook(windows):
    def hook(hwnd: int) -> None:
        windows.show_no_activate(hwnd)
        windows.round_corners(hwnd)

    return hook


def _update_token(cfg: Config) -> str:
    return cfg.github_token or os.environ.get("NEHA_CAPTCHA_GITHUB_TOKEN", "")


def check_update_now(app_directory: Path, fetch=fetch_latest) -> int:
    """One update check, with the outcome written to the log. 1 when the release could not be read."""
    log = setup_logging(app_directory)
    try:
        cfg, _ = load_config(app_directory / "config.toml")
        release = fetch(cfg.update_repo, _update_token(cfg))
        if is_newer(release.version, __version__):
            log.info("update check: %s is available (running v%s): %s", release.version, __version__, release.url)
        else:
            log.info("update check: v%s is the newest (latest release %s)", __version__, release.version)
        return 0
    except Exception as error:
        log.error("update check failed: %s", error)
        return 1
    finally:
        close_logging(log)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if "--selfcheck" in args:
        return selfcheck(app_dir(), resource_dir())
    if "--check-update" in args:
        return check_update_now(app_dir())
    if sys.platform != "win32":
        print(f"{APP_NAME} runs on Windows only")
        return 1
    return _run()


def _run() -> int:
    import tkinter as tk

    from .panel import Panel
    from .win32 import sound
    from .win32 import windows as windows_api
    from .win32.clipboard import Clipboard
    from .win32.hotkey import HotkeyThread
    from .win32.input import Input
    from .win32.windows import Windows, set_dpi_aware, single_instance, virtual_desktop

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

    profiles = select_profiles(resource_dir() / "profiles", base / "profiles", cfg.profiles, log)
    if not profiles:
        log.error("no profiles to watch, exiting")
        return 1
    log.info(
        "started v%s: watching %s, capture=%s, relay=%s",
        __version__, [p.name for p in profiles], cfg.capture, cfg.relay,
    )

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
    # Read by the watcher thread, written on the Tk thread.
    panel_area: dict[str, Rect | None] = {"rect": None}

    panel = Panel(
        root,
        cfg.relay,
        on_submit=lambda answer: controller.submit(answer),
        on_dismiss=lambda: controller.dismiss(),
        on_focus=lambda: controller.go_to_window(),
        show_no_activate=_show_hook(windows_api),
        version=__version__,
        hotkey=cfg.hotkey,
    )
    controller = Controller(
        cfg,
        panel,
        play_sound,
        relay=lambda answer, detection: relay_answer(
            answer, detection.placement, cfg, inputs, windows, clipboard,
            restore_to=last_external["hwnd"] or None, target=detection.hwnd,
        ),
        focus=lambda detection: focus_target(detection.placement, windows, target=detection.hwnd),
        log=log,
    )

    watcher = build_watcher(
        cfg, profiles, base / "debug", log, mask=lambda: panel_area["rect"], layout=virtual_desktop
    )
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

    newer: dict[str, Release | None] = {"release": None}
    icon = _tray_icon(actions, controller, config_path, base / LOG_NAME, newer)

    def update_found(release: Release) -> None:
        log.info("version %s is available: %s", release.version, release.url)
        newer["release"] = release
        panel.set_update(f"{release.version} available", lambda: webbrowser.open(release.url))
        icon.update_menu()
        try:
            icon.notify(f"Version {release.version} is available. Open the tray menu to get it.", APP_NAME)
        except Exception:
            log.debug("tray notifications are not available", exc_info=True)

    pump = ActionPump(actions, controller, log, on_pause_changed=icon.update_menu, on_update=update_found)

    if cfg.update_check:
        token = _update_token(cfg)
        threading.Thread(
            target=poll_updates,
            args=(
                lambda: check_for_update(__version__, cfg.update_repo, token),
                lambda release: actions.put(("update", release)),
                stop,
                log,
            ),
            name="updates",
            daemon=True,
        ).start()

    def drain() -> None:
        keep_running = True
        try:
            foreground = windows.foreground()
            if foreground and foreground != panel.hwnd():
                last_external["hwnd"] = foreground
            keep_running = pump.process()
            panel_area["rect"] = panel.screen_rect()
        except Exception:
            log.exception("event loop error")
        finally:
            # Always rescheduled: without it the panel and the tray stop responding.
            if keep_running:
                root.after(POLL_MS, drain)
            else:
                root.quit()

    def run_tray() -> None:
        try:
            icon.run()
        except Exception:
            log.exception("tray icon failed")

    threading.Thread(target=watch, name="watcher", daemon=True).start()
    threading.Thread(target=run_tray, name="tray", daemon=True).start()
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


def _tray_icon(
    actions: queue.Queue, controller: Controller | None, config_path: Path, log_path: Path, newer: dict
):
    import pystray

    from .icon import draw_icon

    def open_release() -> None:
        if newer["release"] is not None:
            webbrowser.open(newer["release"].url)

    menu = pystray.Menu(
        pystray.MenuItem(f"{APP_NAME} v{__version__}", None, enabled=False),
        pystray.MenuItem(
            lambda item: f"Get {newer['release'].version}" if newer["release"] else "",
            open_release,
            visible=lambda item: newer["release"] is not None,
        ),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem(
            lambda item: "Resume" if controller is not None and controller.paused else "Pause",
            lambda: actions.put(("pause", None)),
        ),
        pystray.MenuItem("Open config", lambda: os.startfile(config_path)),
        pystray.MenuItem("Open log", lambda: os.startfile(log_path)),
        pystray.MenuItem("Quit", lambda: actions.put(("quit", None))),
    )
    return pystray.Icon(APP_NAME, draw_icon(64), APP_NAME, menu)
