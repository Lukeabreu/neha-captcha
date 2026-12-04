import json
import os
import secrets
import subprocess
import sys
import threading
import webbrowser
from collections.abc import Callable
from dataclasses import asdict, dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from . import __version__
from .config import CHOICES, Config, validate_values
from .paths import resource_dir
from .update import Release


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
    Field("sound_file", "Alert sound", "file", "Full path to a .wav file; empty uses the built-in alert"),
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
    Field("macro_hotkey", "Macro pause/resume key", "hotkey", "Click, then press a key/combo or mouse button; Esc cancels. Clear hides the macro button"),
)
UPDATE_FIELDS = (
    Field("update_check", "Check for updates", "bool", "Checks GitHub after startup and then every six hours"),
    Field("update_repo", "Repository", "text", "owner/name"),
    Field("github_token", "GitHub token", "secret", "Only for a private repository"),
)
DEBUG_FIELD = Field("debug", "Debug mode", "bool", "Log match scores and save the last captured frame for each profile")
FIELDS: tuple[Field, ...] = DETECTION_FIELDS + GENERAL_FIELDS + PHONE_FIELDS + INPUT_FIELDS + UPDATE_FIELDS + (DEBUG_FIELD,)
FIELD_PAGES = {
    **{field.key: "general" for field in GENERAL_FIELDS},
    **{field.key: "detection" for field in DETECTION_FIELDS},
    **{field.key: "phone" for field in PHONE_FIELDS},
    **{field.key: "input" for field in INPUT_FIELDS},
    **{field.key: "updates" for field in UPDATE_FIELDS},
    "debug": "logs",
}


def _settings_shell() -> Path:
    if getattr(sys, "frozen", False):
        return resource_dir() / "neha-settings.exe"
    return Path(__file__).resolve().parents[2] / "dist" / "neha-settings.exe"


class SettingsWindow:
    def __init__(
        self,
        cfg: Config,
        on_save: Callable[[Config], None],
        on_pair: Callable[[], None] | None = None,
        log_path: Path | None = None,
        web_dir: Path | None = None,
        on_check_update: Callable[[], Release | None] | None = None,
        on_install_update: Callable[[Release], None] | None = None,
        can_install_update: Callable[[], bool] = lambda: False,
    ) -> None:
        self.cfg = cfg
        self._on_save = on_save
        self._on_pair = on_pair
        self.log_path = log_path
        self.web_dir = web_dir or Path("web")
        self._on_check_update = on_check_update
        self._on_install_update = on_install_update
        self._can_install_update = can_install_update
        self._release: Release | None = None
        self.is_open = True
        self._lock = threading.Lock()
        self._token = secrets.token_urlsafe(24)
        self._process: subprocess.Popen | None = None
        self._server = _SettingsServer(self)
        self.url = self._server.url

    def lift(self) -> None:
        if not self.is_open:
            return
        if self._process is not None and self._process.poll() is None:
            return
        shell = _settings_shell()
        directory = self.log_path.parent if self.log_path is not None else shell.parent
        with (directory / "settings-window-error.log").open("a", encoding="utf-8") as output:
            self._process = subprocess.Popen(
                [str(shell), "--url", self.url], stdout=output, stderr=subprocess.STDOUT,
            )

    def cancel(self) -> None:
        if not self.is_open:
            return
        self.is_open = False
        self._server.stop()
        if self._process is not None and self._process.poll() is None:
            self._process.terminate()
            try:
                self._process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self._process.kill()
        self._process = None

    def save(self, raw: dict) -> tuple[Config | None, list[str]]:
        cleaned = {key: value.strip() if isinstance(value, str) else value for key, value in raw.items()}
        cfg, problems = validate_values(cleaned)
        if problems:
            return None, problems
        with self._lock:
            self.cfg = cfg
            self._release = None
        self._on_save(cfg)
        return cfg, []

    def state(self) -> dict:
        with self._lock:
            config = asdict(self.cfg)
        return {
            "config": config,
            "version": __version__,
            "fields": [
                {
                    "key": field.key, "label": field.label, "kind": field.kind,
                    "hint": field.hint, "choices": field.choices, "page": FIELD_PAGES[field.key],
                }
                for field in FIELDS
            ],
            "log": self._read_log(),
            "logPath": str(self.log_path) if self.log_path is not None else "",
            "canPair": self._on_pair is not None,
            "canInstall": self._can_install_update(),
        }

    def check_update(self) -> dict:
        if self._on_check_update is None:
            raise RuntimeError("update checks are unavailable")
        with self._lock:
            self._release = self._on_check_update()
            release = self._release
        return {
            "status": "available" if release is not None else "current",
            "current": __version__,
            "release": asdict(release) if release is not None else None,
            "canInstall": self._can_install_update(),
        }

    def install_update(self) -> dict:
        with self._lock:
            release = self._release
        if release is None:
            raise RuntimeError("check for an update first")
        if self._can_install_update() and self._on_install_update is not None:
            self._on_install_update(release)
            return {"status": "installing"}
        webbrowser.open(release.url)
        return {"status": "opened"}

    def pair(self) -> bool:
        if self._on_pair is None:
            return False
        self._on_pair()
        return True

    def open_log(self) -> bool:
        if self.log_path is None or not self.log_path.is_file():
            return False
        if os.name == "nt":
            os.startfile(self.log_path)
        else:
            webbrowser.open(self.log_path.resolve().as_uri())
        return True

    def _read_log(self) -> str:
        if self.log_path is None:
            return "Log is available in the desktop app."
        try:
            return self.log_path.read_text(encoding="utf-8", errors="replace")[-128_000:]
        except OSError as error:
            return f"Log unavailable: {error}"


class _SettingsServer:
    def __init__(self, settings: SettingsWindow) -> None:
        self.settings = settings
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.httpd.daemon_threads = True
        self.httpd.settings = settings
        self.port = self.httpd.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}/{settings._token}/"
        self.thread = threading.Thread(target=self.httpd.serve_forever, name="settings-web", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        if self.thread is not threading.current_thread():
            self.thread.join(5)


class _Handler(BaseHTTPRequestHandler):
    server: ThreadingHTTPServer

    def do_GET(self) -> None:
        if not self._local_host():
            return
        route = self._route()
        if route is None:
            self._json({"error": "not found"}, 404)
            return
        settings = self.server.settings
        files = {
            "/": ("settings.html", "text/html; charset=utf-8"),
            "/settings.css": ("settings.css", "text/css; charset=utf-8"),
            "/settings.js": ("settings.js", "text/javascript; charset=utf-8"),
        }
        if route in files:
            name, content_type = files[route]
            try:
                body = (settings.web_dir / name).read_bytes()
            except OSError:
                self._json({"error": "not found"}, 404)
                return
            self._send(body, 200, content_type)
            return
        if route == "/api/state":
            self._json(settings.state())
            return
        self._json({"error": "not found"}, 404)

    def do_POST(self) -> None:
        if not self._local_host():
            return
        route = self._route()
        if route is None:
            self._json({"error": "not found"}, 404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 128_000:
                raise ValueError("invalid body size")
            raw = json.loads(self.rfile.read(length))
            if not isinstance(raw, dict):
                raise ValueError("expected an object")
        except (ValueError, json.JSONDecodeError, UnicodeDecodeError):
            self._json({"error": "invalid request"}, 400)
            return
        settings = self.server.settings
        if route == "/api/save":
            _cfg, problems = settings.save(raw)
            if problems:
                self._json({"error": "\n".join(problems[:3])}, 422)
            else:
                self._json({"ok": True, "config": asdict(settings.cfg)})
            return
        if route == "/api/pair":
            self._json({"ok": settings.pair()}, 200 if settings._on_pair is not None else 409)
            return
        if route == "/api/update/check":
            try:
                self._json(settings.check_update())
            except Exception as error:
                self._json({"error": str(error) or type(error).__name__}, 502)
            return
        if route == "/api/update/install":
            try:
                self._json(settings.install_update())
            except Exception as error:
                self._json({"error": str(error) or type(error).__name__}, 409)
            return
        if route == "/api/log/open":
            opened = settings.open_log()
            self._json({"ok": opened}, 200 if opened else 404)
            return
        self._json({"error": "not found"}, 404)

    def _route(self) -> str | None:
        path = urlsplit(self.path).path
        prefix = f"/{self.server.settings._token}"
        if path == prefix:
            return "/"
        if not path.startswith(prefix + "/"):
            return None
        route = path[len(prefix):]
        if ".." in route or "\\" in route:
            return None
        return route

    def _local_host(self) -> bool:
        expected = {f"127.0.0.1:{self.server.settings._server.port}", f"localhost:{self.server.settings._server.port}"}
        if self.headers.get("Host") not in expected:
            self._json({"error": "forbidden"}, 403)
            return False
        return True

    def _json(self, value: object, status: int = 200) -> None:
        self._send(json.dumps(value).encode("utf-8"), status, "application/json; charset=utf-8")

    def _send(self, body: bytes, status: int, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args) -> None:
        pass
