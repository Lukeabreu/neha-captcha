import logging
import threading

from neha_captcha.mobile import PairedDevices, PushRegistration
from neha_captcha.push import PushNotifier, _send_fcm


EXPIRES = 1_790_000_120_000


def paired_store(tmp_path):
    store = PairedDevices(tmp_path / "paired_devices.json")
    store.set_token("phone-1", "auth-token")
    store.set_push_token("phone-1", "secret-fcm-token", "ios")
    return store


def test_disabled_push_does_not_call_the_sender(tmp_path):
    calls = []
    notifier = PushNotifier(paired_store(tmp_path), send=lambda **kwargs: calls.append(kwargs) or [])
    notifier.notify(1, EXPIRES)
    notifier.close()
    assert calls == []


def test_alert_is_asynchronous_and_contains_only_metadata(tmp_path):
    store = paired_store(tmp_path)
    delivered = threading.Event()
    calls = []

    def send(**kwargs):
        calls.append(kwargs)
        delivered.set()
        return []

    notifier = PushNotifier(store, name="TEST-PC", send=send)
    notifier.configure(True, "/private/firebase.json")
    notifier.notify(7, EXPIRES)
    assert delivered.wait(2)
    notifier.close()
    assert calls[0]["pc_id"] == store.pc_id
    assert calls[0]["pc_name"] == "TEST-PC"
    assert calls[0]["session_id"] == 7
    assert calls[0]["expires_at_ms"] == EXPIRES
    assert calls[0]["registrations"] == [PushRegistration("phone-1", "secret-fcm-token", "ios")]
    assert "image" not in calls[0] and "answer" not in calls[0]


def test_invalid_tokens_are_removed_without_removing_a_refreshed_token(tmp_path):
    store = paired_store(tmp_path)
    stale = PushRegistration("phone-1", "secret-fcm-token", "ios")
    removed = threading.Event()
    original_clear = store.clear_push_token

    def clear_and_refresh(device_id, token=None):
        store.set_push_token(device_id, "refreshed-token", "ios")
        original_clear(device_id, token)
        removed.set()

    store.clear_push_token = clear_and_refresh
    notifier = PushNotifier(store, send=lambda **kwargs: [stale])
    notifier.configure(True, "/private/firebase.json")
    notifier.notify(1, EXPIRES)
    assert removed.wait(2)
    notifier.close()
    assert store.push_registrations() == [("phone-1", "refreshed-token", "ios")]


def test_a_sender_failure_is_logged_without_the_token(tmp_path, caplog):
    store = paired_store(tmp_path)
    failed = threading.Event()

    def send(**kwargs):
        failed.set()
        raise RuntimeError("must not leak secret-fcm-token")

    notifier = PushNotifier(store, log=logging.getLogger("test-push"), send=send)
    notifier.configure(True, "/private/firebase.json")
    with caplog.at_level(logging.ERROR, "test-push"):
        notifier.notify(1, EXPIRES)
        assert failed.wait(2)
        for _ in range(100):
            if "remote captcha alerts were not sent" in caplog.text:
                break
            threading.Event().wait(0.01)
    notifier.close()
    assert "RuntimeError" in caplog.text and "secret-fcm-token" not in caplog.text


def test_expired_alert_is_not_sent_to_firebase(monkeypatch):
    monkeypatch.setattr("neha_captcha.push._now_ms", lambda: EXPIRES)
    assert _send_fcm(
        credentials_path="unused",
        registrations=[PushRegistration("phone-1", "token", "ios")],
        pc_id="pc-1", pc_name="PC", session_id=1, expires_at_ms=EXPIRES,
    ) == []


def test_fcm_message_has_sound_expiry_and_metadata_and_forgets_invalid_tokens(monkeypatch):
    from types import SimpleNamespace
    from firebase_admin import messaging

    monkeypatch.setattr("neha_captcha.push._firebase_app", lambda path: object())
    monkeypatch.setattr("neha_captcha.push._now_ms", lambda: EXPIRES - 60_000)
    captured = {}

    def send_each(messages, app):
        captured["messages"] = messages
        return SimpleNamespace(responses=[
            SimpleNamespace(exception=None),
            SimpleNamespace(exception=SimpleNamespace(code="messaging/registration-token-not-registered")),
        ])

    monkeypatch.setattr(messaging, "send_each", send_each)
    valid = PushRegistration("phone-1", "valid-token", "ios")
    invalid = PushRegistration("phone-2", "invalid-token", "android")
    stale = _send_fcm(
        credentials_path="not-read-by-the-fake", registrations=[valid, invalid],
        pc_id="pc-1", pc_name="TEST-PC", session_id=7, expires_at_ms=EXPIRES,
    )
    assert stale == [invalid]
    message = captured["messages"][0]
    assert message.data == {"pc_id": "pc-1", "session_id": "7", "expires_at": str(EXPIRES)}
    assert message.notification.title == "Captcha appeared"
    assert "TEST-PC" in message.notification.body
    assert message.android.priority == "HIGH"
    assert message.android.ttl.total_seconds() == 60
    assert message.android.notification.channel_id == "captcha-alerts"
    assert message.android.notification.sound == "default"
    assert message.apns.headers["apns-expiration"] == str(EXPIRES // 1000)
    assert message.apns.payload.aps.sound == "default"
    assert not hasattr(message, "image")
