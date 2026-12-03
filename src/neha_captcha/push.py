import hashlib
import logging
import socket
import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

from .mobile import PairedDevices, PushRegistration

_FIREBASE_LOCK = threading.Lock()
_FIREBASE_APPS = {}


class PushNotifier:
    """Queues metadata-only captcha alerts without blocking the Tk or watcher threads."""

    def __init__(
        self,
        store: PairedDevices,
        name: str | None = None,
        log: logging.Logger | None = None,
        send: Callable[..., list[PushRegistration]] | None = None,
    ) -> None:
        self._store = store
        self._name = name if name is not None else socket.gethostname()
        self._log = log or logging.getLogger(__name__)
        self._send = send or _send_fcm
        self._enabled = False
        self._credentials_path = ""
        self._closed = False
        self._lock = threading.Lock()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="captcha-push")

    def configure(self, enabled: bool, credentials_path: str) -> None:
        with self._lock:
            self._enabled = enabled
            self._credentials_path = credentials_path.strip()

    def notify(self, session_id: int, expires_at_ms: int) -> None:
        with self._lock:
            if self._closed or not self._enabled:
                return
            credentials_path = self._credentials_path
        registrations = self._store.push_registrations()
        if not registrations:
            return
        try:
            future = self._executor.submit(
                self._deliver, credentials_path, registrations, session_id, expires_at_ms
            )
        except RuntimeError:
            return
        future.add_done_callback(self._finished)

    def _deliver(
        self,
        credentials_path: str,
        registrations: list[PushRegistration],
        session_id: int,
        expires_at_ms: int,
    ) -> None:
        stale = self._send(
            credentials_path=credentials_path,
            registrations=registrations,
            pc_id=self._store.pc_id,
            pc_name=self._name,
            session_id=session_id,
            expires_at_ms=expires_at_ms,
        )
        for registration in stale:
            self._store.clear_push_token(registration.device_id, registration.token)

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


def _firebase_app(credentials_path: str):
    if not credentials_path or not Path(credentials_path).is_file():
        raise ValueError("a readable Firebase service-account JSON is required")
    import firebase_admin
    from firebase_admin import credentials

    name = "neha-captcha-" + hashlib.sha256(credentials_path.encode("utf-8")).hexdigest()[:16]
    with _FIREBASE_LOCK:
        try:
            return firebase_admin.get_app(name)
        except ValueError:
            app = firebase_admin.initialize_app(credentials.Certificate(credentials_path), name=name)
            _FIREBASE_APPS[name] = app
            return app


def _send_fcm(
    *,
    credentials_path: str,
    registrations: list[PushRegistration],
    pc_id: str,
    pc_name: str,
    session_id: int,
    expires_at_ms: int,
) -> list[PushRegistration]:
    remaining_ms = expires_at_ms - _now_ms()
    if remaining_ms <= 0:
        return []
    from firebase_admin import messaging

    app = _firebase_app(credentials_path)
    data = {
        "pc_id": pc_id,
        "session_id": str(session_id),
        "expires_at": str(expires_at_ms),
    }
    messages = [
        messaging.Message(
            fid=registration.token,
            notification=messaging.Notification(
                title="Captcha appeared",
                body=f"{pc_name} needs a captcha solved. Open Neha Captcha.",
            ),
            data=data,
            android=messaging.AndroidConfig(
                priority="HIGH",
                ttl=timedelta(milliseconds=remaining_ms),
                collapse_key=f"captcha-{pc_id}",
                notification=messaging.AndroidNotification(
                    channel_id="captcha-alerts",
                    sound="default",
                ),
            ),
            apns=messaging.APNSConfig(
                headers={
                    "apns-expiration": str(expires_at_ms // 1000),
                    "apns-collapse-id": f"captcha-{pc_id}"[:64],
                },
                payload=messaging.APNSPayload(
                    aps=messaging.Aps(sound="default", thread_id=f"captcha-{pc_id}")
                ),
            ),
        )
        for registration in registrations
    ]
    responses = messaging.send_each(messages, app=app).responses
    stale = []
    for registration, response in zip(registrations, responses, strict=True):
        error = response.exception
        code = getattr(error, "code", "") if error is not None else ""
        if code in ("messaging/registration-token-not-registered", "messaging/invalid-registration-token"):
            stale.append(registration)
        elif error is not None:
            logging.getLogger(__name__).warning(
                "a remote captcha alert failed for one device: %s", code or type(error).__name__
            )
    return stale


def _now_ms() -> int:
    import time

    return int(time.time() * 1000)
