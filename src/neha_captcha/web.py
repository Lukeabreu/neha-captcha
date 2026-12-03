import asyncio
import gc
import json
import logging
import math
import threading
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

import cv2
from websockets.asyncio.server import ServerConnection, serve
from websockets.datastructures import Headers
from websockets.http11 import Request, Response
from websockets.exceptions import ConnectionClosed

from .outbox import Outbox
from .watcher import Detection

MAX_COMMAND_BYTES = 16_384
MAX_ANSWER = 128
MAX_DRAG_POINTS = 64
MAX_DRAG_MS = 60_000
MAX_LIVE_TEXT = 64
# Keys a phone may press one at a time. No modifiers and no combos: the socket
# is plain LAN traffic and must not become a way to drive the whole PC.
LIVE_KEYS = ("backspace", "enter", "tab", "esc")


def parse_command(raw: str | bytes) -> dict:
    if isinstance(raw, bytes):
        if len(raw) > MAX_COMMAND_BYTES:
            raise ValueError("command is too large")
        raw = raw.decode("utf-8")
    if len(raw.encode("utf-8")) > MAX_COMMAND_BYTES:
        raise ValueError("command is too large")
    value = json.loads(raw)
    if not isinstance(value, dict) or not _frame_id(value.get("frame_id")):
        raise ValueError("a positive frame_id is required")
    kind = value.get("type")
    if kind == "answer":
        answer = value.get("answer")
        if (
            not isinstance(answer, str)
            or not 1 <= len(answer.strip()) <= MAX_ANSWER
            or any(character in answer for character in "\x00\r\n")
        ):
            raise ValueError("invalid answer")
        return {"type": kind, "frame_id": value["frame_id"], "answer": answer.strip()}
    if kind == "click":
        return {"type": kind, "frame_id": value["frame_id"], **_point(value)}
    if kind == "drag":
        points = value.get("points")
        if not isinstance(points, list) or not 2 <= len(points) <= MAX_DRAG_POINTS:
            raise ValueError("invalid drag points")
        return {
            "type": kind,
            "frame_id": value["frame_id"],
            "points": [_point(point, timed=True) for point in points],
        }
    if kind in ("focus_input", "confirm"):
        return {"type": kind, "frame_id": value["frame_id"]}
    if kind == "text":
        text = value.get("text")
        if (
            not isinstance(text, str)
            or not 1 <= len(text) <= MAX_LIVE_TEXT
            or any(ord(character) < 0x20 or ord(character) == 0x7F for character in text)
        ):
            raise ValueError("invalid text")
        return {"type": kind, "frame_id": value["frame_id"], "text": text}
    if kind == "key":
        key = value.get("key")
        if key not in LIVE_KEYS:
            raise ValueError("invalid key")
        return {"type": kind, "frame_id": value["frame_id"], "key": key}
    raise ValueError("unknown command")


def _frame_id(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _point(value: object, timed: bool = False) -> dict[str, float]:
    if not isinstance(value, dict):
        raise ValueError("a point must be an object")
    point = {}
    for name in ("x", "y"):
        coordinate = value.get(name)
        if (
            isinstance(coordinate, bool)
            or not isinstance(coordinate, (int, float))
            or not math.isfinite(coordinate)
            or not 0 <= coordinate <= 1
        ):
            raise ValueError("coordinates must be between 0 and 1")
        point[name] = float(coordinate)
    if timed and "t" in value:
        moment = value["t"]
        if (
            isinstance(moment, bool)
            or not isinstance(moment, (int, float))
            or not math.isfinite(moment)
            or not 0 <= moment <= MAX_DRAG_MS
        ):
            raise ValueError("a point time must be milliseconds since the gesture began")
        point["t"] = float(moment)
    return point


class _Client:
    def __init__(self, connection: ServerConnection) -> None:
        self.connection = connection
        self.outgoing = Outbox()
        self.closing: asyncio.Task | None = None


class WebServer:
    """Serves the local interactive view and relays its validated commands."""

    def __init__(
        self,
        html_path: Path,
        on_command: Callable[[dict], None],
        log: logging.Logger | None = None,
    ) -> None:
        self._html_path = html_path
        self._on_command = on_command
        self._log = log or logging.getLogger(__name__)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop_event: asyncio.Event | None = None
        self._server = None
        self._clients: set[_Client] = set()
        self._latest = ({"type": "waiting"}, None)
        self._ready = threading.Event()
        self._failure: BaseException | None = None
        self._thread: threading.Thread | None = None
        self.url: str | None = None

    @property
    def websocket_url(self) -> str | None:
        return self.url.replace("http://", "ws://", 1) + "ws" if self.url else None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._ready.clear()
        self._failure = None
        self._latest = ({"type": "waiting"}, None)
        # Cyclic Tk objects must be finalized on the caller's UI thread, not on the asyncio thread.
        gc.collect()
        self._thread = threading.Thread(target=self._run, name="interactive-view", daemon=True)
        self._thread.start()
        if not self._ready.wait(5):
            self.stop()
            raise RuntimeError("interactive view did not start within 5 s")
        if self._failure is not None:
            self._thread.join(5)
            raise RuntimeError("interactive view could not start") from self._failure

    def stop(self) -> None:
        loop, event, thread = self._loop, self._stop_event, self._thread
        if loop is not None and event is not None and loop.is_running():
            loop.call_soon_threadsafe(event.set)
        if thread is not None and thread is not threading.current_thread():
            thread.join(5)
            if thread.is_alive():
                self._log.warning("interactive view did not stop within 5 s")
        self._thread = None
        self._loop = None
        self._stop_event = None
        self._server = None
        self._clients.clear()
        self.url = None

    def publish(self, frame_id: int | None, detection: Detection | None) -> None:
        if detection is None or frame_id is None:
            self._broadcast(({"type": "waiting"}, None))
            return
        ok, encoded = cv2.imencode(".jpg", detection.crop, [cv2.IMWRITE_JPEG_QUALITY, 88])
        if not ok:
            raise ValueError("could not encode the captcha frame")
        height, width = detection.crop.shape[:2]
        metadata = {
            "type": "frame",
            "frame_id": frame_id,
            "width": width,
            "height": height,
            "profile": detection.profile_name,
        }
        self._broadcast((metadata, encoded.tobytes()))

    def result(self, status: str) -> None:
        self._broadcast(({"type": "result", "status": status}, None))

    def _broadcast(self, message: tuple[dict, bytes | None]) -> None:
        loop = self._loop
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(self._deliver, message)

    def _deliver(self, message: tuple[dict, bytes | None]) -> None:
        # A result is news for whoever is connected, not the state a later viewer starts from.
        if message[0]["type"] != "result":
            self._latest = message
        for client in list(self._clients):
            self._queue(client, message)

    def _queue(self, client: _Client, message: tuple[dict, bytes | None]) -> None:
        if message[0]["type"] == "frame":
            kept = client.outgoing.put_frame(message)
        else:
            kept = client.outgoing.put(message)
        if not kept and client.closing is None:
            self._log.warning("an interactive view stopped reading; its connection is closed")
            self._clients.discard(client)
            client.closing = asyncio.ensure_future(client.connection.close(1013, "too far behind"))

    def _run(self) -> None:
        try:
            asyncio.run(self._serve())
        except BaseException as error:
            self._failure = error
            self._ready.set()
            self._log.error("interactive view stopped: %s", error)

    async def _serve(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._stop_event = asyncio.Event()
        self._server = await serve(
            self._handle,
            "127.0.0.1",
            0,
            process_request=self._process_request,
            compression=None,
            max_size=MAX_COMMAND_BYTES,
            max_queue=4,
        )
        port = self._server.sockets[0].getsockname()[1]
        self.url = f"http://127.0.0.1:{port}/"
        self._ready.set()
        await self._stop_event.wait()
        self._server.close()
        await self._server.wait_closed()

    def _process_request(self, connection: ServerConnection, request: Request) -> Response | None:
        path = urlsplit(request.path).path
        if not self._local_headers(request):
            return connection.respond(403, "Forbidden")
        if path == "/ws":
            return None
        if request.method != "GET":
            return connection.respond(405, "Method Not Allowed")
        if path != "/":
            return connection.respond(404, "Not Found")
        body = self._html_path.read_bytes()
        headers = Headers(
            {
                "Content-Type": "text/html; charset=utf-8",
                "Content-Length": str(len(body)),
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": (
                    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                    "connect-src 'self'; img-src 'self' blob:"
                ),
            }
        )
        return Response(200, "OK", headers, body)

    def _local_headers(self, request: Request) -> bool:
        host = request.headers.get("Host", "")
        if not _local_url("//" + host):
            return False
        origin = request.headers.get("Origin")
        return origin is None or _local_url(origin)

    async def _handle(self, connection: ServerConnection) -> None:
        client = _Client(connection)
        self._clients.add(client)
        self._queue(client, self._latest)
        sender = asyncio.create_task(self._send(client))
        try:
            async for raw in connection:
                try:
                    command = parse_command(raw)
                except (UnicodeDecodeError, ValueError, TypeError, json.JSONDecodeError):
                    self._queue(client, ({"type": "result", "status": "invalid"}, None))
                    continue
                self._on_command(command)
        except ConnectionClosed:
            pass
        finally:
            self._clients.discard(client)
            sender.cancel()
            try:
                await sender
            except (asyncio.CancelledError, ConnectionClosed):
                pass

    async def _send(self, client: _Client) -> None:
        while True:
            metadata, image = await client.outgoing.get()
            await client.connection.send(json.dumps(metadata, separators=(",", ":")))
            if image is not None:
                await client.connection.send(image)


def _local_url(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        return parsed.hostname in {"127.0.0.1", "localhost", "::1"}
    except ValueError:
        return False
