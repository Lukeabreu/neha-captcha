import datetime
import faulthandler
import importlib
import logging
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from collections.abc import Callable
from dataclasses import replace
from logging.handlers import RotatingFileHandler
from pathlib import Path

import cv2

from . import __version__
from .capture import Frame, GuardedSource, ScreenSource, WindowSource
from .config import Config, load_config, push_server_url, save_config
from .controller import Controller
from .debug import save_debug_frame, save_lost_frames
from .detect import Match, best_match, search_region
from .keys import parse_hotkey, parse_key_combo
from .mobile import (
    DEVICES_FILE,
    MACRO_NONE,
    MACRO_PAUSED,
    MACRO_RUNNING,
    MobileServer,
    PairedDevices,
    PairingError,
)
from .paths import app_dir, resource_dir
from .profiles import Profile, Rect, load_profiles
from .push import PushNotifier
from .relay import focus_target, relay_answer, relay_interaction, relay_keys
from .stream import LiveStream
from .update import Release, check_for_update, download_installer, fetch_latest, is_newer, poll_updates
from .watcher import Watcher
from .web import WebServer

APP_NAME = "neha-captcha"
LOG_NAME = f"{APP_NAME}.log"
POLL_MS = 50
# Long enough for a macro tool that polls the keyboard to see the key down.
MACRO_KEY_HOLD_S = 0.05
CRASH_LOG_NAME = f"{APP_NAME}-crash.log"


def setup_logging(directory: Path) -> logging.Logger:
    log = logging.getLogger(APP_NAME)
    log.setLevel(logging.INFO)
    handler = RotatingFileHandler(directory / LOG_NAME, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(handler)
    return log


def install_crash_reporting(directory: Path, log: logging.Logger):
    """Leaves a trace when the process dies or a thread fails, which a windowed exe otherwise does silently.

    A crash inside native code (a graphics call, for one) is written by
    faulthandler to its own file; a Python error on any thread goes to the log.
    Returns the crash file, which has to stay open for as long as the process runs.
    """
    crash_file = open(directory / CRASH_LOG_NAME, "a", encoding="utf-8")
    faulthandler.enable(file=crash_file, all_threads=True)

    def thread_failed(args: threading.ExceptHookArgs) -> None:
        name = args.thread.name if args.thread is not None else "unknown"
        log.error("thread %s failed", name, exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

    def main_failed(exc_type, exc_value, traceback) -> None:
        log.error("unhandled error", exc_info=(exc_type, exc_value, traceback))

    threading.excepthook = thread_failed
    sys.excepthook = main_failed
    return crash_file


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
        on_settings=lambda: None,
        on_settings_save=lambda cfg: None,
        on_pair=lambda: None,
        on_macro=lambda reply: None,
        on_update_start=lambda release: None,
        on_update_ready=lambda path: None,
        on_update_error=lambda release: None,
    ) -> None:
        self._actions = actions
        # Public: saving settings rebuilds the controller and swaps it in here.
        self.controller = controller
        self._log = log
        self._on_pause_changed = on_pause_changed
        self._on_update = on_update
        self._on_settings = on_settings
        self._on_settings_save = on_settings_save
        self._on_pair = on_pair
        self._on_macro = on_macro
        self._on_update_start = on_update_start
        self._on_update_ready = on_update_ready
        self._on_update_error = on_update_error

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
                    self.controller.handle(payload)
                elif kind == "hotkey":
                    self.controller.hotkey()
                elif kind == "web_input":
                    self.controller.web_input(payload)
                elif kind == "mobile_input":
                    command, reply = payload
                    self.controller.mobile_input(command, reply)
                elif kind == "pause":
                    self.controller.paused = not self.controller.paused
                    self._log.info("paused" if self.controller.paused else "resumed")
                    self._on_pause_changed()
                elif kind == "update":
                    self._on_update(payload)
                elif kind == "settings":
                    self._on_settings()
                elif kind == "settings_save":
                    self._on_settings_save(payload)
                elif kind == "pair":
                    self._on_pair()
                elif kind == "macro_toggle":
                    self._on_macro(payload)
                elif kind == "update_start":
                    self._on_update_start(payload)
                elif kind == "update_ready":
                    self._on_update_ready(payload)
                elif kind == "update_error":
                    self._on_update_error(payload)
            except Exception:
                self._log.exception("%s action failed", kind)


class TrayKeeper:
    """Checks every few seconds that the tray icon is still there, and says so in the log when it was not."""

    def __init__(self, icon, log: logging.Logger, every_s: float = 5.0) -> None:
        self._icon = icon
        self._log = log
        self._every_s = every_s
        self._next: float | None = None
        self._state = "present"

    def tick(self, now: float) -> None:
        if self._next is None:
            # The icon is created on its own thread; it gets one interval to appear.
            self._next = now + self._every_s
            return
        if now < self._next:
            return
        self._next = now + self._every_s
        try:
            state = self._icon.ensure()
        except Exception as error:
            state = f"error: {error}"
        if state == "added":
            self._log.warning("tray icon was gone and has been put back")
            state = "present"
        elif state == "missing" and self._state != "missing":
            self._log.warning("tray icon could not be shown; trying again every %g s", self._every_s)
        elif state.startswith("error") and state != self._state:
            self._log.warning("tray icon check failed: %s", state[7:])
        self._state = state


def _capture_window(hwnd: int) -> Frame | None:
    from .win32.windows import capture_window

    return capture_window(hwnd)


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
        def make_source():
            return WindowSource(cfg.window_title, *window_api, log=log)
    else:
        def make_source():
            return ScreenSource(layout=layout)

    # Guarded: a screen read can hang while a monitor is switched away, and must not take the watcher with it.
    source = GuardedSource(make_source, log=log)

    by_name = {profile.name: profile for profile in profiles}

    def debug_sink(name: str, frame: Frame, match: Match | None) -> None:
        if match is None:
            log.info("debug %s: frame too small for the anchor", name)
        else:
            log.info("debug %s: score %.3f at %.2fx", name, match.score, match.scale)
        save_debug_frame(debug_dir, name, frame, match, by_name[name])

    def lost_sink(name: str, frames: list[Frame]) -> None:
        paths = save_lost_frames(debug_dir, name, frames, datetime.datetime.now())
        log.info("%s lost: %d picture(s) of the screen saved as %s*", name, len(paths), paths[0].name[:20] if paths else "")

    debugging = cfg.debug and debug_dir is not None
    return Watcher(
        source, profiles, cfg.search, log=log, mask=mask,
        on_debug=debug_sink if debugging else None,
        on_lost=lost_sink if debugging else None,
    )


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
        if not (resource_directory / "web" / "index.html").is_file():
            raise RuntimeError("the bundled interactive view is missing")
        # The pairing QR needs qrcode; a build that misses it would only fail on the phone.
        importlib.import_module("qrcode")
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
            _selfcheck_windows_parts(app_directory, resource_directory, cfg, log, frames)
        log.info("selfcheck ok (%d frame(s))", len(frames))
        return 0
    except Exception:
        log.exception("selfcheck failed")
        return 1
    finally:
        close_logging(log)


def _selfcheck_windows_parts(base: Path, resources: Path, cfg: Config, log: logging.Logger, frames: list[Frame]) -> None:
    """Builds the whole app, rebuilds it as saving settings does, and opens the settings window, without running it."""
    app = App(base, resources, log)
    try:
        app.apply(replace(cfg, interactive_view=True))
        if app.web.url is None:
            raise RuntimeError("the bundled interactive view could not start")
        if not app.mobile.running:
            raise RuntimeError("the mobile service could not start")
        try:
            payload, _qr = app._make_pairing()
            log.info("pairing QR ok: %s", payload["url"])
        except PairingError as error:
            log.warning("pairing QR unavailable here: %s", error)
        app.panel.set_update("v9.9.9 available", lambda: None)
        app.panel.show("selfcheck")
        if frames:
            app.panel.update_image(frames[0].image[:186, :234])
        app.root.update()
        app.panel.hide()
        app.apply(cfg)
        app.open_settings()
        app.root.update()
        time.sleep(2)
        process = app.settings._process
        if process is None or process.poll() is not None:
            raise RuntimeError("the native Wails v3 settings window could not start")
        app.settings.cancel()
    finally:
        app.close()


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
    from .win32.windows import set_dpi_aware, single_instance

    set_dpi_aware()
    if not single_instance(APP_NAME):
        return 0
    base = app_dir()
    log = setup_logging(base)
    crash_file = install_crash_reporting(base, log)
    try:
        cfg, warnings = load_config(base / "config.toml")
        for warning in warnings:
            log.warning("config: %s", warning)
        app = App(base, resource_dir(), log)
        app.apply(cfg)
        app.run()
    except Exception:
        log.exception("fatal error")
        return 1
    finally:
        log.info("stopped")
        close_logging(log)
        faulthandler.disable()
        crash_file.close()
    return 0


class App:
    """The running app. Tk, the tray and the threads live as long as it does;
    everything built from the settings is rebuilt by `apply`."""

    def __init__(self, base: Path, resources: Path, log: logging.Logger) -> None:
        import tkinter as tk

        from .win32 import windows as win
        from .win32.clipboard import Clipboard

        self.base = base
        self.resources = resources
        self.log = log
        self.config_path = base / "config.toml"
        self._win = win
        self._windows = win.Windows()
        self._clipboard = Clipboard()

        self.root = tk.Tk()
        self.root.withdraw()
        self.root.report_callback_exception = lambda *exc_info: log.error("window error", exc_info=exc_info)

        self.actions: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        # The window the person was working in, so focus can go back there after a relay.
        self._last_external = 0
        # Read by the watcher thread, written on the Tk thread.
        self._panel_rect: Rect | None = None
        self._newer: Release | None = None
        self._updating = False
        self._sound_path = resources / "assets" / "alert.wav"
        self._hotkey = None
        self._macro_paused = False
        self._inputs = None
        self._running = False
        self._stall_reported = False

        self.cfg: Config | None = None
        self.panel = None
        self.controller: Controller | None = None
        self.watcher: Watcher | None = None
        self.settings = None
        self.pairing = None
        self._mobile_fresh = False
        self.web = WebServer(
            self.resources / "web" / "index.html",
            lambda command: self.actions.put(("web_input", command)),
            self.log,
        )
        mobile_store = PairedDevices(self.base / DEVICES_FILE, self.log)
        self.push = PushNotifier(mobile_store, log=self.log)
        self.mobile = MobileServer(
            mobile_store,
            lambda command, reply: self.actions.put(("mobile_input", (command, reply))),
            log=self.log,
            on_appeared=self.push.notify,
            on_macro=lambda reply: self.actions.put(("macro_toggle", reply)),
            on_push_test=self.push.test,
            pointer=lambda: self._inputs.cursor_pos() if self._inputs is not None else None,
        )
        self.stream = LiveStream(
            self.mobile.publish_live,
            wanted=lambda: self.mobile.has_viewers() and self.controller is not None and not self.controller.paused,
            capture_window=_capture_window,
            log=self.log,
        )

        self.icon = self._tray_icon()
        self._tray_keeper = TrayKeeper(self.icon, log)
        self.pump = ActionPump(
            self.actions,
            None,
            log,
            on_pause_changed=self.icon.update_menu,
            on_update=self._update_found,
            on_settings=self.open_settings,
            on_settings_save=self._settings_saved,
            on_pair=self.open_pairing,
            on_macro=self._toggle_macro,
            on_update_start=self._start_update,
            on_update_ready=self._install_update,
            on_update_error=self._update_failed,
        )

    def apply(self, cfg: Config) -> None:
        """(Re)builds the panel, controller, watcher and hotkey for `cfg`. Tk thread only."""
        from .panel import Panel
        from .win32.hotkey import HotkeyThread
        from .win32.input import Input
        from .viiper import ViiperClient, ViiperInput

        was_paused = self.controller.paused if self.controller is not None else False
        if self._hotkey is not None:
            self._hotkey.stop()
            self._hotkey = None
        if self.panel is not None:
            self.panel.window.destroy()
            self._panel_rect = None

        self.cfg = cfg
        self.log.setLevel(logging.DEBUG if cfg.debug else logging.INFO)
        self.push.configure(cfg.push_enabled, cfg.push_server)
        # The mobile service runs whenever the app runs; the switch only controls interaction.
        if not self.mobile.running:
            try:
                self.mobile.start()
                self.log.info("mobile service: port %d", self.mobile.port)
            except Exception:
                self.log.exception("mobile service is unavailable; the desktop panel still works")
        self.mobile.set_interactive(cfg.interactive_view)
        self.mobile.set_push_server(push_server_url(cfg.push_server) if cfg.push_enabled else None)
        self.mobile.set_macro(self._macro_state())
        if cfg.interactive_view:
            if self.web.url is None:
                try:
                    self.web.start()
                    self.log.info("interactive view: %s", self.web.url)
                except Exception:
                    self.log.exception("interactive view is unavailable; the desktop panel still works")
        else:
            self.web.stop()
        profiles = select_profiles(self.resources / "profiles", self.base / "profiles", cfg.profiles, self.log)
        if not profiles:
            self.log.error("no profiles to watch")

        custom_sound = Path(cfg.sound_file) if cfg.sound_file else None
        self._sound_path = self.resources / "assets" / "alert.wav"
        if custom_sound is not None:
            if custom_sound.is_file():
                self._sound_path = custom_sound
            else:
                self.log.warning("sound_file %s not found, using the built-in sound", custom_sound)

        previous_inputs = self._inputs
        if getattr(previous_inputs, "backend", None) == "viiper":
            inputs = previous_inputs
            inputs.set_key_delay(cfg.key_delay_ms)
        else:
            inputs = Input(cfg.key_delay_ms)
            try:
                viiper = ViiperClient(self.resources / "viiper.exe", self.base, self.log)
                viiper.start()
                inputs = ViiperInput(viiper, inputs, cfg.key_delay_ms)
                self.log.info("input backend: VIIPER virtual USB HID")
            except (OSError, ValueError, KeyError) as error:
                self.log.warning("VIIPER unavailable: %s; using SendInput", error)
            self._inputs = inputs
            if previous_inputs is not None:
                close = getattr(previous_inputs, "close", None)
                if close is not None:
                    try:
                        close()
                    except OSError:
                        self.log.exception("could not close the previous input backend")
        self.panel = Panel(
            self.root,
            on_dismiss=lambda: self.controller.dismiss(),
            on_focus=lambda: self.controller.go_to_window(),
            show_no_activate=self._panel_shown,
            version=__version__,
            hotkey=cfg.hotkey,
            macro_hotkey=cfg.macro_hotkey,
            on_macro_toggle=self._toggle_macro,
            macro_paused=self._macro_paused,
        )
        self.controller = Controller(
            cfg,
            self.panel,
            self._play_sound,
            relay=lambda answer, detection: relay_answer(
                answer, detection.placement, cfg, inputs, self._windows, self._clipboard,
                restore_to=self._last_external or None, target=detection.hwnd,
            ),
            focus=lambda detection: focus_target(detection.placement, self._windows, target=detection.hwnd),
            interact=lambda command, detection, stay: relay_interaction(
                command, detection.placement, cfg, inputs, self._windows,
                restore_to=self._last_external or None, target=detection.hwnd, stay=stay,
            ),
            type_keys=lambda command, detection: relay_keys(
                command, detection.placement, cfg, inputs, self._windows, target=detection.hwnd,
            ),
            on_frame=self._publish_web_frame,
            on_session=self._mobile_session,
            web_status=self.web.result,
            log=self.log,
        )
        self.controller.paused = was_paused
        self.pump.controller = self.controller
        if self._newer is not None:
            self._show_update_notice()
        self.watcher = build_watcher(
            cfg, profiles, self.base / "debug", self.log,
            mask=lambda: self._panel_rect, layout=self._win.virtual_desktop,
        )

        try:
            self._hotkey = HotkeyThread(*parse_hotkey(cfg.hotkey), lambda: self.actions.put(("hotkey", None)))
            self._hotkey.start()
            if not self._hotkey.registered:
                self.log.warning("hotkey %s is taken by another program, continuing without it", cfg.hotkey)
        except ValueError as error:
            self.log.warning("%s, continuing without a hotkey", error)

        self.log.info(
            "running v%s: watching %s, capture=%s, search=%s, relay=%s, stream=%s, desktop=%s",
            __version__, [p.name for p in profiles], cfg.capture, cfg.search, cfg.relay,
            cfg.interactive_view, "%dx%d at %d,%d" % (self._win.virtual_desktop()[2:] + self._win.virtual_desktop()[:2]),
        )
        self.icon.update_menu()

    def _macro_state(self) -> str:
        if self.cfg is None or not self.cfg.macro_hotkey:
            return MACRO_NONE
        return MACRO_PAUSED if self._macro_paused else MACRO_RUNNING

    def _toggle_macro(self, reply: Callable[[str], None] = lambda status: None) -> None:
        """Presses the macro pause key, for the panel's button or a paired phone. Tk thread only."""
        if self.cfg is None or not self.cfg.macro_hotkey or self._inputs is None:
            reply("macro_off")
            return
        try:
            self._inputs.key_combo(*parse_key_combo(self.cfg.macro_hotkey), hold_s=MACRO_KEY_HOLD_S)
        except (OSError, ValueError) as error:
            self.log.error("macro toggle key was not sent: %s", error)
            self.panel.set_message(f"macro key was not sent: {error}")
            reply("error")
            return
        self._macro_paused = not self._macro_paused
        self.panel.set_macro_paused(self._macro_paused)
        self.mobile.set_macro(self._macro_state())
        reply("sent")
        self.panel.set_message(
            "macro pause key sent; check the macro tool before typing"
            if self._macro_paused
            else "macro resume key sent; check that the macro resumed"
        )
        self.log.info("macro %s key sent", "pause" if self._macro_paused else "resume")

    def open_settings(self, show: bool = True) -> None:
        from .settings import SettingsWindow

        if self.settings is not None and self.settings.is_open:
            if show:
                self.settings.lift()
            return
        self.settings = SettingsWindow(
            self.cfg, lambda cfg: self.actions.put(("settings_save", cfg)),
            on_pair=lambda: self.actions.put(("pair", None)),
            log_path=self.base / LOG_NAME, web_dir=self.resources / "web",
            on_check_update=self._manual_update_check,
            on_install_update=lambda release: self.actions.put(("update_start", release)),
            can_install_update=self._can_install_update,
        )
        if show:
            self.settings.lift()

    def run(self) -> None:
        self._running = True
        threading.Thread(target=self._watch, name="watcher", daemon=True).start()
        threading.Thread(target=self._run_tray, name="tray", daemon=True).start()
        threading.Thread(
            target=self.stream.run,
            args=(self._stop, lambda: self.cfg.stream_fps if self.cfg is not None else 0),
            name="live-stream",
            daemon=True,
        ).start()
        threading.Thread(
            target=poll_updates,
            args=(self._check_update, lambda release: self.actions.put(("update", release)), self._stop, self.log),
            name="updates",
            daemon=True,
        ).start()
        self.root.after(POLL_MS, self._drain)
        try:
            self.root.mainloop()
        finally:
            self.close()

    def close(self) -> None:
        self._stop.set()
        if self._running:
            self._running = False
            try:
                self.icon.stop()
            except Exception:
                self.log.debug("tray icon did not stop cleanly", exc_info=True)
        if self._hotkey is not None:
            self._hotkey.stop()
            self._hotkey = None
        if self.settings is not None:
            self.settings.cancel()
        self.web.stop()
        self.mobile.stop()
        self.push.close()
        if self._inputs is not None:
            close = getattr(self._inputs, "close", None)
            if close is not None:
                try:
                    close()
                except OSError:
                    self.log.exception("could not close the input backend")
            self._inputs = None
        try:
            self.root.destroy()
        except Exception:
            pass

    def _settings_saved(self, cfg: Config) -> None:
        try:
            save_config(self.config_path, cfg)
            self.log.info("settings saved")
        except OSError:
            # Still applied: the person asked for these settings, and the log says they will not survive a restart.
            self.log.exception("settings could not be written to %s; they apply until the app closes", self.config_path)
        self.apply(cfg)

    def _find_update(self) -> Release | None:
        cfg = self.cfg
        if cfg is None:
            return None
        return check_for_update(__version__, cfg.update_repo, _update_token(cfg))

    def _check_update(self) -> Release | None:
        return self._find_update() if self.cfg is not None and self.cfg.update_check else None

    def _manual_update_check(self) -> Release | None:
        release = self._find_update()
        if release is not None:
            self.actions.put(("update", release))
        return release

    def _update_found(self, release: Release) -> None:
        self.log.info("version %s is available: %s", release.version, release.url)
        self._newer = release
        self._show_update_notice()
        self.icon.update_menu()
        try:
            self.icon.notify(f"Version {release.version} is available. Open the tray menu to get it.", APP_NAME)
        except Exception:
            self.log.debug("tray notifications are not available", exc_info=True)

    def _can_install_update(self) -> bool:
        return (
            self.cfg is not None
            and (self.base / "installed.flag").is_file()
            and not _update_token(self.cfg)
        )

    def _show_update_notice(self) -> None:
        release = self._newer
        if release is None:
            return
        if self._updating:
            self.panel.set_update(f"downloading {release.version}...", lambda: None)
        elif self._can_install_update():
            self.panel.set_update(f"install {release.version}", lambda: self._start_update(release))
        else:
            self.panel.set_update(f"{release.version} available", lambda: webbrowser.open(release.url))

    def _start_update(self, release: Release) -> None:
        if self._updating or self._newer != release or not self._can_install_update():
            return
        self._updating = True
        self._show_update_notice()
        threading.Thread(
            target=self._download_update,
            args=(release, self.cfg.update_repo),
            name="update-download",
            daemon=True,
        ).start()

    def _download_update(self, release: Release, repo: str) -> None:
        try:
            path = download_installer(repo, release, Path(tempfile.gettempdir()) / APP_NAME / "updates")
        except Exception as error:
            self.log.error("update download failed: %s", error)
            self.actions.put(("update_error", release))
        else:
            self.actions.put(("update_ready", path))

    def _install_update(self, path: Path) -> None:
        try:
            subprocess.Popen([
                str(path), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
            ])
        except OSError as error:
            self.log.error("update installer could not start: %s", error)
            self._update_failed(self._newer)
            return
        self.log.info("update installer started; closing so it can replace the exe")
        self.root.quit()

    def _update_failed(self, release: Release | None) -> None:
        if release is None or release != self._newer:
            return
        self._updating = False
        self.panel.set_message("update could not be downloaded; use the release page")
        self.panel.set_update(f"get {release.version}", lambda: webbrowser.open(release.url))

    def _publish_web_frame(self, frame_id: int | None, detection) -> None:
        if self.web.url is not None:
            try:
                self.web.publish(frame_id, detection)
            except Exception:
                self.log.exception("could not publish the interactive frame")
        if detection is None or frame_id is None:
            # A miss hides the local frame but must not touch the mobile session.
            self.stream.hide()
            return
        try:
            if self._mobile_fresh:
                self._mobile_fresh = False
                self.mobile.publish_appeared(frame_id, detection)
            else:
                self.mobile.publish_updated(frame_id, detection)
            self.stream.show(frame_id, detection)
        except Exception:
            self.log.exception("could not publish the mobile frame")

    def _mobile_session(self, event: str) -> None:
        if event == "appeared":
            self._mobile_fresh = True
            return
        self._mobile_fresh = False
        self.stream.hide()
        try:
            self.mobile.publish_gone()
        except Exception:
            self.log.exception("could not publish the mobile session end")

    def open_pairing(self) -> None:
        from .pairing import PairingWindow

        if self.pairing is not None and self.pairing.is_open:
            self.pairing.lift()
            return
        self.pairing = PairingWindow(self.root, self._make_pairing, on_window=self._win.dark_title_bar)

    def _make_pairing(self):
        try:
            return self.mobile.make_pairing()
        except PairingError:
            raise
        except Exception as error:
            self.log.exception("could not create the pairing QR code")
            raise PairingError("the QR code could not be created; see the log") from error

    def _open_web(self) -> None:
        if self.web.url is not None:
            webbrowser.open(self.web.url)

    def _panel_shown(self, hwnd: int) -> None:
        self._win.show_no_activate(hwnd)
        self._win.round_corners(hwnd)

    def _play_sound(self) -> None:
        from .win32 import sound

        try:
            sound.play(self._sound_path)
        except Exception:
            self.log.exception("could not play the alert sound")

    def _watch(self) -> None:
        current: Watcher | None = None
        while not self._stop.is_set():
            started = time.monotonic()
            watcher, controller, cfg = self.watcher, self.controller, self.cfg
            if watcher is not current:
                # The screen grabber belongs to this thread, so the old one is released here.
                close = getattr(getattr(current, "source", None), "close", None)
                if close is not None:
                    close()
                current = watcher
            if watcher is not None and controller is not None and not controller.paused:
                events = watcher.tick()
                if events:
                    self.actions.put(("events", events))
            interval = (cfg.interval_ms if cfg is not None else 500) / 1000
            self._stop.wait(max(0.0, interval - (time.monotonic() - started)))

    def _drain(self) -> None:
        keep_running = True
        try:
            foreground = self._windows.foreground()
            if foreground and self.panel is not None and foreground != self.panel.hwnd():
                self._last_external = foreground
            keep_running = self.pump.process()
            self._panel_rect = self.panel.screen_rect() if self.panel is not None else None
            self._report_stall()
            if self._running:
                self._tray_keeper.tick(time.monotonic())
        except Exception:
            self.log.exception("event loop error")
        finally:
            # Always rescheduled: without it the panel and the tray stop responding.
            if keep_running:
                self.root.after(POLL_MS, self._drain)
            else:
                self.root.quit()

    def _report_stall(self) -> None:
        # The watcher cannot log while it is stuck inside a capture call, so this thread says it once.
        stuck = self.watcher.stalled(time.monotonic()) if self.watcher is not None else None
        if stuck is not None and not self._stall_reported:
            self.log.warning("no check has finished: stuck in %s", stuck)
        self._stall_reported = stuck is not None

    def _run_tray(self) -> None:
        try:
            self.icon.run()
        except Exception:
            self.log.exception("tray icon failed")

    def _tray_icon(self):
        import pystray

        from .icon import draw_icon
        from .win32.tray import Icon

        def open_release() -> None:
            if self._newer is not None:
                if self._can_install_update():
                    self.actions.put(("update_start", self._newer))
                else:
                    webbrowser.open(self._newer.url)

        def paused() -> bool:
            return self.controller is not None and self.controller.paused

        menu = pystray.Menu(
            pystray.MenuItem(f"{APP_NAME} v{__version__}", None, enabled=False),
            pystray.MenuItem(
                lambda item: f"Get {self._newer.version}" if self._newer is not None else "",
                open_release,
                visible=lambda item: self._newer is not None,
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "Open interactive view", self._open_web,
                visible=lambda item: self.web.url is not None,
            ),
            pystray.MenuItem("Settings", lambda: self.actions.put(("settings", None)), default=True),
            pystray.MenuItem(lambda item: "Resume" if paused() else "Pause", lambda: self.actions.put(("pause", None))),
            pystray.MenuItem("Open config", lambda: os.startfile(self.config_path)),
            pystray.MenuItem("Open log", lambda: os.startfile(self.base / LOG_NAME)),
            pystray.MenuItem("Quit", lambda: self.actions.put(("quit", None))),
        )
        return Icon(APP_NAME, draw_icon(64), APP_NAME, menu)
