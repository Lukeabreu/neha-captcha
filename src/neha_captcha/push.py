import json
import logging
import socket
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor

from .config import push_server_url
from .mobile import PairedDevices

SEND_TIMEOUT_S = 10
TEST_TTL_MS = 60_000
# ntfy's highest: sound and a pop-over even while the phone is in use.
PRIORITY = 5


class PushNotifier:
    """Queues metadata-only captcha alerts without blocking the Tk or watcher threads."""

    def __init__(
        self,
        store: PairedDevices,
        name: str | None = None,
        log: logging.Logger | None = None,
        send: Callable[..., None] | None = None,
    ) -> None:
        self._store = store
        self._name = name if name is not None else socket.gethostname()
        self._log = log or logging.getLogger(__name__)
        self._send = send or send_ntfy
        self._enabled = False
        self._server = ""
        self._closed = False
        self._lock = threading.Lock()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="captcha-push")

    def configure(self, enabled: bool, server: str) -> None:
        with self._lock:
            self._enabled = enabled
            self._server = server

    def notify(self, session_id: int, expires_at_ms: int) -> None:
        with self._lock:
            if self._closed or not self._enabled:
                return
            server = self._server
        # Every registered phone is alerted, connected or not: a suspended phone
        # keeps its socket for a while and would otherwise be skipped.
        topics = self._store.push_topics()
        if topics:
            self._publish(
                server, topics, "Captcha appeared",
                f"{self._name} needs a captcha solved. Open Neha Captcha.", expires_at_ms,
            )

    def test(self, topic: str) -> bool:
        """Alerts one phone so its owner can see the setup works. False while alerts are off."""
        with self._lock:
            if self._closed or not self._enabled:
                return False
            server = self._server
        self._publish(
            server, [topic], "Test alert",
            f"Remote alerts from {self._name} reach this phone.", _now_ms() + TEST_TTL_MS,
        )
        return True

    def _publish(self, server: str, topics: list[str], title: str, message: str, expires_at_ms: int) -> None:
        try:
            future = self._executor.submit(
                self._send,
                server=server,
                topics=topics,
                title=title,
                message=message,
                expires_at_ms=expires_at_ms,
                log=self._log,
            )
        except RuntimeError:
            return
        future.add_done_callback(self._finished)

    def _finished(self, future: Future) -> None:
        if future.cancelled():
            return
        error = future.exception()
        if error is not None:
            self._log.error("remote captcha alerts were not sent: %s", type(error).__name__)

    def close(self) -> None:
        with self._lock:
            self._closed = True
        self._executor.shutdown(wait=False, cancel_futures=True)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    # urllib turns a redirected POST into a GET, which would look delivered and alert nobody.
    def redirect_request(self, *args, **kwargs):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def send_ntfy(
    *,
    server: str,
    topics: list[str],
    title: str,
    message: str,
    expires_at_ms: int,
    log: logging.Logger,
) -> None:
    """Publishes one alert to each phone's topic. A failure for one phone does not stop the others."""
    # The topic travels in the body, so it never shows up in a URL, a proxy log or an error.
    url = push_server_url(server) + "/"
    for topic in topics:
        if expires_at_ms <= _now_ms():
            return
        body = json.dumps(
            {
                "topic": topic,
                "title": title,
                "message": message,
                "priority": PRIORITY,
                "tags": ["rotating_light"],
            }
        ).encode("utf-8")
        request = urllib.request.Request(
            url, data=body, headers={"Content-Type": "application/json"}, method="POST"
        )
        try:
            with _OPENER.open(request, timeout=SEND_TIMEOUT_S):
                pass
        except urllib.error.HTTPError as error:
            error.close()
            log.warning("a remote captcha alert was not accepted: %s", _refusal(error.code))
        except (urllib.error.URLError, OSError) as error:
            # Only the kind of failure: its text can quote the server's reply.
            cause = getattr(error, "reason", error)
            log.warning("a remote captcha alert did not reach the push server: %s", type(cause).__name__)


def _refusal(status: int) -> str:
    if status == 429:
        return "the push server's message limit was reached, try again later"
    if 300 <= status < 400:
        return f"the push server redirected (HTTP {status}), check its address in Settings"
    return f"HTTP {status}"


def _now_ms() -> int:
    return int(time.time() * 1000)
