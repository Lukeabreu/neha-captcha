"""Authenticated mobile companion service (protocol v1).

A WebSocket server bound to the LAN that pairs phones over a short-lived QR
code and then streams captcha pictures to them. This is trusted-LAN transport,
not internet hosting: `ws://` is plaintext, so it is only safe on a network
where every device is trusted. The QR payload, pairing tokens, auth tokens and
captcha answers are never logged.
"""

import asyncio
import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import re
import secrets
import socket
import stat
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit

import cv2
import numpy as np
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response

from .outbox import Outbox
from .watcher import Detection
from .web import MAX_COMMAND_BYTES, parse_command

PREFERRED_PORT = 8765
PAIRING_TTL_S = 300
CAPTCHA_TTL_MS = 120_000
HANDSHAKE_TIMEOUT_S = 10
MAX_HANDSHAKE_FAILURES = 5
FAILURE_WINDOW_S = 60
MAX_DEVICE_ID = 128
MAX_DEVICES = 64
# The shape of the ntfy topics made here, checked again when the file is read back.
PUSH_TOPIC = re.compile(r"neha-[0-9a-f]{32}")
PROTOCOL = 1
# Screen pixels per QR module. A phone reads this easily off a monitor at arm's
# length; the library's default of 10 fills a third of the screen.
QR_MODULE_PX = 4

# The macro pause key as paired phones see it. Which of the last two holds is a
# guess from the presses sent here; the macro tool's own state cannot be read.
MACRO_NONE = "none"
MACRO_RUNNING = "running"
MACRO_PAUSED = "paused"

DEVICES_FILE = "paired_devices.json"


class PairingError(Exception):
    """A QR code cannot be offered right now; the message is shown to the user."""


def lan_ipv4() -> str:
    """The private LAN address a phone can reach, or a PairingError. No traffic is sent."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 80))  # TEST-NET-1; UDP connect sends nothing
            address = probe.getsockname()[0]
    except OSError as error:
        raise PairingError(
            "no network route found; connect this PC to the same Wi-Fi network as the phone"
        ) from error
    try:
        ip = ipaddress.ip_address(address)
    except ValueError as error:
        raise PairingError("could not determine this PC's LAN address") from error
    private_networks = (
        ipaddress.ip_network("10.0.0.0/8"),
        ipaddress.ip_network("172.16.0.0/12"),
        ipaddress.ip_network("192.168.0.0/16"),
    )
    if ip.version != 4 or not any(ip in network for network in private_networks):
        raise PairingError(
            f"this PC has no private LAN address (found {address}); "
            "connect it to the same Wi-Fi network as the phone"
        )
    return address


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class PairedDevices:
    """Atomic owner-only store for auth-token hashes and each device's alert topic."""

    def __init__(self, path: Path, log: logging.Logger | None = None) -> None:
        self._path = path
        self._log = log or logging.getLogger(__name__)
        self._lock = threading.Lock()
        self._pc_id, self._tokens, self._push_topics = self._load()

    @property
    def pc_id(self) -> str:
        return self._pc_id

    def verify(self, device_id: str, token: str) -> bool:
        with self._lock:
            expected = self._tokens.get(device_id)
        return expected is not None and hmac.compare_digest(expected, hash_token(token))

    def set_token(self, device_id: str, token: str) -> None:
        """Stores only the hash; re-pairing rotates auth and forgets the alert topic."""
        with self._lock:
            self._tokens.pop(device_id, None)
            self._tokens[device_id] = hash_token(token)
            self._push_topics.pop(device_id, None)
            while len(self._tokens) > MAX_DEVICES:
                evicted = next(iter(self._tokens))
                self._tokens.pop(evicted)
                self._push_topics.pop(evicted, None)
            self._save()

    def enable_push(self, device_id: str) -> str:
        """The ntfy topic this PC alerts the device on, made on first use.

        Whoever knows a topic can read its alerts, so it is random, one per
        device, and never logged.
        """
        with self._lock:
            if device_id not in self._tokens:
                raise ValueError("device is not paired")
            topic = self._push_topics.get(device_id)
            if topic is None:
                topic = f"neha-{secrets.token_hex(16)}"
                self._push_topics[device_id] = topic
                self._save()
            return topic

    def disable_push(self, device_id: str) -> None:
        with self._lock:
            if self._push_topics.pop(device_id, None) is not None:
                self._save()

    def push_topic(self, device_id: str) -> str | None:
        with self._lock:
            return self._push_topics.get(device_id)

    def push_topics(self) -> list[str]:
        with self._lock:
            return list(self._push_topics.values())

    def _load(self) -> tuple[str, dict[str, str], dict[str, str]]:
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            pc_id = raw["pc_id"]
            devices = raw["devices"]
            if not isinstance(pc_id, str) or not pc_id:
                raise ValueError("bad pc_id")
            if not isinstance(devices, dict) or not all(
                isinstance(key, str) and isinstance(value, str) for key, value in devices.items()
            ):
                raise ValueError("bad devices")
            # Damaged topics only switch remote alerts off; the pairings stay.
            topics = raw.get("push_topics")
            topics = {
                key: value
                for key, value in (topics.items() if isinstance(topics, dict) else ())
                if key in devices and isinstance(value, str) and PUSH_TOPIC.fullmatch(value)
            }
            return pc_id, dict(devices), topics
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as error:
            # A damaged file must not stop the app; phones simply pair again.
            self._log.warning("%s could not be read, starting unpaired: %s", self._path.name, error)
        pc_id = f"pc-{secrets.token_hex(8)}"
        self._tokens = {}
        self._push_topics = {}
        self._pc_id = pc_id
        self._save()
        return pc_id, {}, {}

    def _save(self) -> None:
        # Lock is held by the caller. Written beside the target and swapped in.
        body = json.dumps(
            {"pc_id": self._pc_id, "devices": self._tokens, "push_topics": self._push_topics}, indent=1
        )
        temporary = self._path.with_name(self._path.name + ".tmp")
        try:
            temporary.write_text(body, encoding="utf-8")
            try:
                temporary.chmod(stat.S_IRUSR | stat.S_IWUSR)
            except OSError:
                pass  # Windows maps permissions onto ACLs instead
            temporary.replace(self._path)
        except OSError:
            self._log.exception("could not write %s; the pairing applies until the app closes", self._path)


class _HandshakeFailed(Exception):
    def __init__(self, status: str) -> None:
        super().__init__(status)
        self.status = status


class _Client:
    def __init__(self, connection: ServerConnection, device_id: str) -> None:
        self.connection = connection
        self.device_id = device_id
        self.outgoing = Outbox()
        self.closing: asyncio.Task | None = None


class MobileServer:
    """The always-on authenticated `/mobile` WebSocket service for paired phones.

    `on_command(command, reply)` is called on the asyncio thread with a validated
    command whose switch check passed; it must enqueue the command on the Tk
    action queue and eventually call `reply(status)` from there. `on_macro(reply)`
    is the same for a request to press the macro pause key. `on_push_test(topic, done)`
    queues a test alert to one phone and says whether remote alerts are on; it calls
    `done(delivered)` from any thread once the push server took the alert or did not.
    """

    def __init__(
        self,
        store: PairedDevices,
        on_command: Callable[[dict, Callable[[str], None]], None],
        name: str | None = None,
        host: str = "0.0.0.0",
        port: int = PREFERRED_PORT,
        log: logging.Logger | None = None,
        clock: Callable[[], float] = time.time,
        on_appeared: Callable[[int, int], None] | None = None,
        on_macro: Callable[[Callable[[str], None]], None] | None = None,
        on_push_test: Callable[[str, Callable[[bool], None]], bool] | None = None,
        pointer: Callable[[], tuple[int, int] | None] | None = None,
    ) -> None:
        self._store = store
        self._pointer = pointer
        self._on_command = on_command
        self._on_appeared = on_appeared
        self._on_macro = on_macro
        self._on_push_test = on_push_test
        self._name = name if name is not None else socket.gethostname()
        self._host = host
        self._preferred_port = port
        self._log = log or logging.getLogger(__name__)
        self._clock = clock
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop_event: asyncio.Event | None = None
        self._server = None
        self._clients: set[_Client] = set()
        self._failures: dict[str, deque] = {}
        self._ready = threading.Event()
        self._failure: BaseException | None = None
        self._thread: threading.Thread | None = None
        self.port: int | None = None
        # Swapped as whole objects, so the asyncio thread always reads one consistent value.
        self._pairing: tuple[str, float] | None = None  # (current pairing token, expiry)
        self._interactive = False
        self._macro = MACRO_NONE
        self._push_server: str | None = None
        self._session_id = 0
        self._expires_at_ms = 0
        # Pictures come from the Tk thread and from the live stream's own thread.
        self._publishing = threading.Lock()
        self._live_sent: tuple[np.ndarray, dict | None] | None = None
        self._session_active = False
        self._latest_state: dict = {"type": "waiting", "interactive": False}

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._ready.clear()
        self._failure = None
        self._thread = threading.Thread(target=self._run, name="mobile-service", daemon=True)
        self._thread.start()
        if not self._ready.wait(5):
            self.stop()
            raise RuntimeError("mobile service did not start within 5 s")
        if self._failure is not None:
            self._thread.join(5)
            raise RuntimeError("mobile service could not start") from self._failure

    def stop(self) -> None:
        loop, event, thread = self._loop, self._stop_event, self._thread
        if loop is not None and event is not None and loop.is_running():
            loop.call_soon_threadsafe(event.set)
        if thread is not None and thread is not threading.current_thread():
            thread.join(5)
            if thread.is_alive():
                self._log.warning("mobile service did not stop within 5 s")
        self._thread = None
        self._loop = None
        self._stop_event = None
        self._server = None
        self._clients.clear()
        self.port = None

    # -- QR pairing (Tk thread) --

    def make_pairing(self) -> tuple[dict, object]:
        """A fresh pairing payload valid for five minutes, and its QR image.

        Existing paired devices are untouched: only the short-lived pairing token
        is replaced. Raises PairingError with a message to show when no QR can be offered.
        """
        if self.port is None:
            raise PairingError("the mobile service is not running; see the log for why")
        import qrcode

        address = lan_ipv4()
        token = secrets.token_urlsafe(24)
        expires_at = int(self._clock()) + PAIRING_TTL_S
        self._pairing = (token, expires_at)
        payload = {
            "v": PROTOCOL,
            "kind": "neha-captcha-pair",
            "url": f"ws://{address}:{self.port}/mobile",
            "pc_id": self._store.pc_id,
            "name": self._name,
            "pairing_token": token,
            "expires_at": expires_at,
        }
        qr = qrcode.make(json.dumps(payload, separators=(",", ":")), border=2, box_size=QR_MODULE_PX)
        return payload, qr.get_image()

    # -- state and frames (Tk thread) --

    def set_interactive(self, interactive: bool) -> None:
        interactive = bool(interactive)
        if interactive == self._interactive:
            return
        self._interactive = interactive
        with self._publishing:
            self._latest_state = {**self._latest_state, "interactive": interactive}
        self._broadcast({"type": "state", **self._settings()})

    def set_macro(self, macro: str) -> None:
        """What the phone's macro button shows: MACRO_NONE hides it."""
        if macro == self._macro:
            return
        self._macro = macro
        self._broadcast({"type": "state", **self._settings()})

    def set_push_server(self, server: str | None) -> None:
        """The ntfy server remote alerts go through, or None while they are off."""
        if server == self._push_server:
            return
        self._push_server = server
        self._broadcast({"type": "state", **self._settings()})

    def _settings(self) -> dict:
        return {"interactive": self._interactive, "macro": self._macro, "push_server": self._push_server}

    def has_viewers(self) -> bool:
        """True while at least one paired phone is connected. Any thread."""
        return bool(self._clients)

    def publish_appeared(self, frame_id: int, detection: Detection) -> None:
        with self._publishing:
            self._session_id += 1
            self._expires_at_ms = int(self._clock() * 1000) + CAPTCHA_TTL_MS
            self._session_active = True
            self._send_picture("appeared", frame_id, detection)
        if self._on_appeared is not None:
            try:
                self._on_appeared(self._session_id, self._expires_at_ms)
            except Exception:
                self._log.exception("could not queue remote captcha alerts")

    def publish_updated(self, frame_id: int, detection: Detection) -> None:
        with self._publishing:
            if self._session_active:
                self._send_picture("updated", frame_id, detection)
                return
        self.publish_appeared(frame_id, detection)

    def publish_live(self, frame_id: int, detection: Detection, image: np.ndarray) -> None:
        """A fresh picture of the dialog between two checks, for the live stream's thread.

        It never starts a session, and a picture that shows nothing new is not sent.
        """
        with self._publishing:
            if not self._session_active:
                return
            pointer = self._pointer_over(detection.placement.dialog)
            if self._live_sent is not None:
                sent_image, sent_pointer = self._live_sent
                if sent_pointer == pointer and np.array_equal(sent_image, image):
                    return
            self._send_picture("updated", frame_id, replace(detection, crop=image), pointer)

    def publish_gone(self) -> None:
        with self._publishing:
            if not self._session_active:
                return
            self._session_active = False
            self._live_sent = None
            message = {
                "type": "captcha", "event": "gone", "session_id": self._session_id, "interactive": self._interactive,
            }
            self._latest_state = {"type": "waiting", "interactive": self._interactive}
            self._broadcast(message)

    def _send_picture(self, event: str, frame_id: int, detection: Detection, pointer: dict | None = None) -> None:
        if pointer is None:
            pointer = self._pointer_over(detection.placement.dialog)
        message = self._captcha_message(event, frame_id, detection, pointer)
        self._live_sent = (detection.crop, pointer)
        self._latest_state = message
        self._broadcast(message)

    def _captcha_message(self, event: str, frame_id: int, detection: Detection, pointer: dict | None) -> dict:
        ok, encoded = cv2.imencode(".jpg", detection.crop, [cv2.IMWRITE_JPEG_QUALITY, 88])
        if not ok:
            raise ValueError("could not encode the captcha frame")
        height, width = detection.crop.shape[:2]
        message = {
            "type": "captcha",
            "event": event,
            "session_id": self._session_id,
            "frame_id": frame_id,
            "width": width,
            "height": height,
            "profile": detection.profile_name,
            "interactive": self._interactive,
            "expires_at": self._expires_at_ms,
            "image": base64.b64encode(encoded.tobytes()).decode("ascii"),
        }
        if pointer is not None:
            message["pointer"] = pointer
        return message

    def _pointer_over(self, dialog) -> dict | None:
        """Where the PC's pointer is over the dialog, as fractions of it, for a phone
        that drives it: the picture is a screen capture, which leaves the pointer out."""
        if self._pointer is None or not self._interactive:
            return None
        try:
            position = self._pointer()
        except OSError:
            return None
        if position is None:
            return None
        x, y = position
        if not (dialog.x <= x < dialog.x + dialog.w and dialog.y <= y < dialog.y + dialog.h):
            return None
        return {
            "x": round((x - dialog.x) / max(dialog.w - 1, 1), 4),
            "y": round((y - dialog.y) / max(dialog.h - 1, 1), 4),
        }

    def _broadcast(self, message: dict) -> None:
        loop = self._loop
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(self._deliver, message)

    def _deliver(self, message: dict) -> None:
        for client in list(self._clients):
            self._queue(client, message)

    def _queue(self, client: _Client, message: dict) -> None:
        if message.get("type") == "captcha" and message.get("event") != "gone":
            kept = client.outgoing.put_frame(message, _keep_appearance)
        else:
            kept = client.outgoing.put(message)
        if not kept and client.closing is None:
            # It reconnects and is sent the current state, which is all it missed.
            self._log.warning("a mobile client stopped reading; its connection is closed")
            self._clients.discard(client)
            client.closing = asyncio.ensure_future(client.connection.close(1013, "too far behind"))

    def _reply(self, client: _Client, status: str) -> None:
        """Hands a command result back to the asyncio thread; called from the Tk thread."""
        loop = self._loop
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(self._queue, client, {"type": "result", "status": status})

    # -- asyncio thread --

    def _run(self) -> None:
        try:
            asyncio.run(self._serve())
        except BaseException as error:
            self._failure = error
            self._ready.set()
            self._log.error("mobile service stopped: %s", error)

    async def _serve(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._stop_event = asyncio.Event()
        try:
            self._server = await serve(
                self._handle, self._host, self._preferred_port,
                process_request=self._process_request,
                compression=None,
                max_size=MAX_COMMAND_BYTES,
                max_queue=4,
            )
        except OSError:
            if self._preferred_port == 0:
                raise
            self._server = await serve(
                self._handle, self._host, 0,
                process_request=self._process_request,
                compression=None,
                max_size=MAX_COMMAND_BYTES,
                max_queue=4,
            )
            self._log.warning(
                "port %d is occupied; the mobile service uses ephemeral port %d instead",
                self._preferred_port, self._server.sockets[0].getsockname()[1],
            )
        self.port = self._server.sockets[0].getsockname()[1]
        self._log.info("mobile service listening on port %d (LAN, /mobile)", self.port)
        self._ready.set()
        await self._stop_event.wait()
        self._server.close()
        await self._server.wait_closed()

    @staticmethod
    def _process_request(connection: ServerConnection, request: Request) -> Response | None:
        if urlsplit(request.path).path != "/mobile":
            return connection.respond(404, "Not Found")
        return None

    def _limited(self, address: str, now: float) -> bool:
        failures = self._failures.get(address)
        if failures is None:
            return False
        while failures and now - failures[0] > FAILURE_WINDOW_S:
            failures.popleft()
        return len(failures) >= MAX_HANDSHAKE_FAILURES

    def _record_failure(self, address: str, now: float) -> None:
        self._failures.setdefault(address, deque()).append(now)
        if len(self._failures) > 256:
            self._failures.pop(next(iter(self._failures)))

    def _check(self, condition: bool, status: str) -> None:
        if not condition:
            raise _HandshakeFailed(status)

    def _handshake(self, first: str | bytes, now: float) -> tuple[str, list[dict]]:
        """Validates the first message; returns the device id and the messages to answer with."""
        try:
            message = json.loads(first)
        except (UnicodeDecodeError, ValueError, TypeError) as error:
            raise _HandshakeFailed("unauthorized") from error
        self._check(isinstance(message, dict), "unauthorized")
        self._check(message.get("v") == PROTOCOL, "unauthorized")
        self._check(message.get("pc_id") == self._store.pc_id, "unauthorized")
        device_id = message.get("device_id")
        self._check(
            isinstance(device_id, str) and 1 <= len(device_id) <= MAX_DEVICE_ID, "unauthorized"
        )
        kind = message.get("type")
        welcome: list[dict] = []
        if kind == "pair":
            pairing_token = message.get("pairing_token")
            device_name = message.get("device_name")
            current = self._pairing
            valid = (
                isinstance(pairing_token, str)
                and current is not None
                and now <= current[1]
                and hmac.compare_digest(pairing_token, current[0])
            )
            self._check(valid, "pairing_failed")
            auth_token = secrets.token_urlsafe(32)
            self._store.set_token(device_id, auth_token)
            shown = device_name[:64] if isinstance(device_name, str) else "Phone"
            self._log.info("paired a device: %s", shown)
            welcome.append(
                {
                    "type": "paired", "v": PROTOCOL, "pc_id": self._store.pc_id, "name": self._name,
                    "auth_token": auth_token, "interactive": self._interactive,
                }
            )
        elif kind == "auth":
            token = message.get("token")
            self._check(isinstance(token, str) and self._store.verify(device_id, token), "unauthorized")
        else:
            raise _HandshakeFailed("unauthorized")
        welcome.append(
            {
                "type": "ready", "v": PROTOCOL, "pc_id": self._store.pc_id, "name": self._name,
                **self._settings(), "push_topic": self._store.push_topic(device_id),
            }
        )
        welcome.append(self._latest_state)
        return device_id, welcome

    async def _handle(self, connection: ServerConnection) -> None:
        peer = connection.remote_address
        address = str(peer[0]) if peer else "unknown"
        now = self._clock()
        if self._limited(address, now):
            self._log.warning("too many failed handshakes from %s; connection refused", address)
            await connection.close()
            return
        try:
            try:
                first = await asyncio.wait_for(connection.recv(), HANDSHAKE_TIMEOUT_S)
            except (TimeoutError, ConnectionClosed):
                return
            try:
                device_id, welcome = self._handshake(first, now)
            except _HandshakeFailed as failure:
                self._record_failure(address, now)
                self._log.info("rejected a handshake from %s: %s", address, failure.status)
                await connection.send(json.dumps({"type": "error", "status": failure.status}))
                await connection.close()
                return
            client = _Client(connection, device_id)
            for message in welcome:
                await connection.send(json.dumps(message, separators=(",", ":")))
            self._clients.add(client)
            sender = asyncio.create_task(self._send(client))
            try:
                async for raw in connection:
                    self._command(client, raw)
            except ConnectionClosed:
                pass
            finally:
                self._clients.discard(client)
                sender.cancel()
                try:
                    await sender
                except (asyncio.CancelledError, ConnectionClosed):
                    pass
        except ConnectionClosed:
            pass
        except Exception:
            # One broken client must never take the server down.
            self._log.exception("mobile client %s failed", address)

    def _toggle_macro(self, client: _Client) -> None:
        # Not behind the interaction switch: the key is one the user configured for
        # exactly this, and pausing matters most when the answer is typed at the PC.
        if self._on_macro is None or self._macro == MACRO_NONE:
            self._queue(client, {"type": "result", "status": "macro_off"})
            return
        try:
            self._on_macro(lambda status: self._reply(client, status))
        except Exception:
            self._log.exception("could not enqueue a macro toggle")
            self._queue(client, {"type": "result", "status": "error"})

    def _command(self, client: _Client, raw: str | bytes) -> None:
        try:
            value = json.loads(raw)
            if isinstance(value, dict) and value.get("type") in ("push_register", "push_unregister"):
                if value["type"] == "push_register":
                    topic = self._store.enable_push(client.device_id)
                else:
                    self._store.disable_push(client.device_id)
                    topic = None
                self._queue(client, {"type": "push", "topic": topic})
                return
            if isinstance(value, dict) and value.get("type") == "macro_toggle":
                self._toggle_macro(client)
                return
            if isinstance(value, dict) and value.get("type") == "push_test":
                topic = self._store.push_topic(client.device_id)
                queued = (
                    topic is not None
                    and self._on_push_test is not None
                    and self._on_push_test(
                        topic, lambda delivered: self._reply(client, "sent" if delivered else "push_failed")
                    )
                )
                if not queued:
                    self._queue(client, {"type": "result", "status": "push_off"})
                return
            command = parse_command(raw)
        except (UnicodeDecodeError, ValueError, TypeError, json.JSONDecodeError):
            self._queue(client, {"type": "result", "status": "invalid"})
            return
        if not self._interactive:
            self._queue(client, {"type": "result", "status": "stream_off"})
            return
        try:
            self._on_command(command, lambda status: self._reply(client, status))
        except Exception:
            self._log.exception("could not enqueue a mobile command")
            self._queue(client, {"type": "result", "status": "error"})

    async def _send(self, client: _Client) -> None:
        while True:
            message = await client.outgoing.get()
            await client.connection.send(json.dumps(message, separators=(",", ":")))


def _keep_appearance(unsent: dict, latest: dict) -> dict:
    """A phone alerts only on "appeared", so the frame that replaces an unsent one carries it on."""
    if unsent.get("event") == "appeared" and unsent.get("session_id") == latest.get("session_id"):
        return {**latest, "event": "appeared"}
    return latest
