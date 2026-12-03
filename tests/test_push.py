import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from neha_captcha.mobile import PairedDevices
from neha_captcha.push import PRIORITY, PushNotifier, send_ntfy


EXPIRES = 1_790_000_120_000
TOPIC = "neha-" + "a" * 32
OTHER_TOPIC = "neha-" + "b" * 32


def paired_store(tmp_path):
    store = PairedDevices(tmp_path / "paired_devices.json")
    store.set_token("phone-1", "auth-token")
    return store, store.enable_push("phone-1")


def test_disabled_push_does_not_call_the_sender(tmp_path):
    calls = []
    notifier = PushNotifier(paired_store(tmp_path)[0], send=lambda **kwargs: calls.append(kwargs))
    notifier.notify(1, EXPIRES)
    notifier.close()
    assert calls == []


def test_alert_is_asynchronous_and_contains_only_metadata(tmp_path):
    store, topic = paired_store(tmp_path)
    delivered = threading.Event()
    calls = []

    def send(**kwargs):
        calls.append(kwargs)
        delivered.set()

    notifier = PushNotifier(store, name="TEST-PC", send=send)
    notifier.configure(True, "https://ntfy.example.org")
    notifier.notify(7, EXPIRES)
    assert delivered.wait(2)
    notifier.close()
    assert calls[0]["server"] == "https://ntfy.example.org"
    assert calls[0]["title"] == "Captcha appeared"
    assert calls[0]["message"] == "TEST-PC needs a captcha solved. Open Neha Captcha."
    assert calls[0]["expires_at_ms"] == EXPIRES
    assert calls[0]["topics"] == [topic]
    assert "image" not in calls[0] and "answer" not in calls[0]


def test_a_sender_failure_is_logged_without_the_topic(tmp_path, caplog):
    store, topic = paired_store(tmp_path)
    failed = threading.Event()

    def send(**kwargs):
        failed.set()
        raise RuntimeError(f"must not leak {topic}")

    notifier = PushNotifier(store, log=logging.getLogger("test-push"), send=send)
    notifier.configure(True, "https://ntfy.example.org")
    with caplog.at_level(logging.ERROR, "test-push"):
        notifier.notify(1, EXPIRES)
        assert failed.wait(2)
        for _ in range(100):
            if "remote captcha alerts were not sent" in caplog.text:
                break
            threading.Event().wait(0.01)
    notifier.close()
    assert "RuntimeError" in caplog.text and topic not in caplog.text


class PushServer:
    """A local stand-in for an ntfy server: records what was published and answers as told."""

    def __init__(self, statuses=()):
        self.requests = []
        statuses = list(statuses)
        recorded = self.requests

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                recorded.append((self.command, self.path, self.headers["Content-Type"], json.loads(body)))
                status = statuses.pop(0) if statuses else 200
                self.send_response(status)
                if 300 <= status < 400:
                    self.send_header("Location", "/elsewhere")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self):
                recorded.append((self.command, self.path, None, None))
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_port}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self):
        self._server.shutdown()
        self._server.server_close()


@pytest.fixture
def push_server(request):
    server = PushServer(getattr(request, "param", ()))
    yield server
    server.close()


def send(server_url, topics, expires_at_ms=None, log=None):
    return send_ntfy(
        server=server_url,
        topics=topics,
        title="Captcha appeared",
        message="TEST-PC needs a captcha solved. Open Neha Captcha.",
        expires_at_ms=expires_at_ms if expires_at_ms is not None else 2**62,
        log=log or logging.getLogger("test-push"),
    )


PHONES = [TOPIC, OTHER_TOPIC]


def test_each_phone_gets_one_urgent_alert_on_its_own_topic(push_server):
    send(push_server.url + "/", PHONES)
    assert [request[:3] for request in push_server.requests] == [("POST", "/", "application/json")] * 2
    first, second = (request[3] for request in push_server.requests)
    assert first == {
        "topic": TOPIC,
        "title": "Captcha appeared",
        "message": "TEST-PC needs a captcha solved. Open Neha Captcha.",
        "priority": PRIORITY,
        "tags": ["rotating_light"],
    }
    assert second["topic"] == OTHER_TOPIC


def test_an_expired_captcha_is_not_announced(push_server, monkeypatch):
    monkeypatch.setattr("neha_captcha.push._now_ms", lambda: EXPIRES)
    send(push_server.url, PHONES, expires_at_ms=EXPIRES)
    assert push_server.requests == []


@pytest.mark.parametrize("push_server", [(429,)], indirect=True)
def test_a_refused_alert_is_explained_and_the_next_phone_is_still_alerted(push_server, caplog):
    with caplog.at_level(logging.WARNING, "test-push"):
        send(push_server.url, PHONES)
    assert [request[3]["topic"] for request in push_server.requests] == [TOPIC, OTHER_TOPIC]
    assert "message limit" in caplog.text
    assert TOPIC not in caplog.text and OTHER_TOPIC not in caplog.text


@pytest.mark.parametrize("push_server", [(301,)], indirect=True)
def test_a_redirect_is_reported_instead_of_followed_without_the_message(push_server, caplog):
    with caplog.at_level(logging.WARNING, "test-push"):
        send(push_server.url, PHONES[:1])
    assert [request[0] for request in push_server.requests] == ["POST"]
    assert "redirected" in caplog.text


def test_an_unreachable_server_is_logged_without_the_topic(caplog):
    closed = PushServer()
    closed.close()
    with caplog.at_level(logging.WARNING, "test-push"):
        send(closed.url, PHONES[:1])
    assert "did not reach the push server" in caplog.text and TOPIC not in caplog.text


@pytest.mark.parametrize("address", ["file:///etc/passwd", "ntfy.sh", "ftp://ntfy.sh", "https://user:pw@ntfy.sh", ""])
def test_only_a_plain_web_address_is_ever_opened(address):
    with pytest.raises(ValueError):
        send(address, PHONES[:1])


def test_a_phone_without_remote_alerts_is_never_published_to(tmp_path):
    store = PairedDevices(tmp_path / "paired_devices.json")
    store.set_token("phone-1", "auth-token")
    calls = []
    notifier = PushNotifier(store, send=lambda **kwargs: calls.append(kwargs))
    notifier.configure(True, "https://ntfy.example.org")
    notifier.notify(1, EXPIRES)
    notifier.close()
    assert calls == []


def test_a_test_alert_goes_to_that_one_phone_only_while_alerts_are_on(tmp_path):
    store, topic = paired_store(tmp_path)
    store.set_token("phone-2", "other")
    store.enable_push("phone-2")
    delivered = threading.Event()
    calls = []

    def send(**kwargs):
        calls.append(kwargs)
        delivered.set()

    notifier = PushNotifier(store, name="TEST-PC", send=send)
    assert notifier.test(topic) is False
    notifier.configure(True, "https://ntfy.example.org")
    assert notifier.test(topic) is True
    assert delivered.wait(2)
    notifier.close()
    assert len(calls) == 1 and calls[0]["topics"] == [topic]
    assert calls[0]["title"] == "Test alert" and "TEST-PC" in calls[0]["message"]


def test_sending_says_how_many_alerts_the_server_took(push_server):
    assert send(push_server.url, PHONES) == 2


@pytest.mark.parametrize("push_server", [(429,)], indirect=True)
def test_a_refused_alert_does_not_count_and_is_not_tried_again(push_server):
    assert send(push_server.url, PHONES[:1]) == 0
    assert len(push_server.requests) == 1


def test_a_network_failure_is_tried_once_more_before_giving_up(monkeypatch, caplog):
    attempts = []

    class Flaky:
        def open(self, request, timeout):
            attempts.append(timeout)
            if len(attempts) == 1:
                raise TimeoutError("timed out")
            return _Closing()

    class _Closing:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr("neha_captcha.push._OPENER", Flaky())
    assert send("https://ntfy.example.org", PHONES[:1]) == 1 and len(attempts) == 2

    class Down:
        def open(self, request, timeout):
            attempts.append(timeout)
            raise TimeoutError("timed out")

    attempts.clear()
    monkeypatch.setattr("neha_captcha.push._OPENER", Down())
    with caplog.at_level(logging.WARNING, "test-push"):
        assert send("https://ntfy.example.org", PHONES[:1]) == 0
    assert len(attempts) == 2 and "after 2 tries: TimeoutError" in caplog.text


def test_a_test_alert_reports_whether_the_server_took_it(tmp_path):
    store, topic = paired_store(tmp_path)
    outcomes = []
    reported = threading.Event()

    def done(delivered):
        outcomes.append(delivered)
        reported.set()

    for taken, raises in ((1, False), (0, False), (0, True)):
        def sender(taken=taken, raises=raises, **kwargs):
            if raises:
                raise RuntimeError("boom")
            return taken

        notifier = PushNotifier(store, send=sender, log=logging.getLogger("test-push"))
        notifier.configure(True, "https://ntfy.example.org")
        reported.clear()
        assert notifier.test(topic, done) is True
        assert reported.wait(2)
        notifier.close()
    assert outcomes == [True, False, False]
