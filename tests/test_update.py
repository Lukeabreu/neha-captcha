import json
import logging
import urllib.error

import pytest

from neha_captcha.update import (
    Release,
    UpdateError,
    check_for_update,
    download_installer,
    fetch_latest,
    is_newer,
    parse_version,
    poll_updates,
)


class FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def read(self):
        return json.dumps(self._payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


def opener_returning(payload, seen):
    def opener(request, timeout):
        seen.append(request)
        return FakeResponse(payload)

    return opener


def test_parse_version():
    assert parse_version("v0.1.0") == (0, 1, 0) and parse_version("1.2") == (1, 2)
    assert parse_version(" V2.0.10 ") == (2, 0, 10)
    assert parse_version("nightly") is None and parse_version("") is None and parse_version("v1.x") is None


def test_is_newer():
    assert is_newer("v0.2.0", "0.1.0") and is_newer("0.10.0", "0.9.9") and is_newer("1.0", "0.9.9")
    assert not is_newer("v0.1.0", "0.1.0") and not is_newer("0.1", "0.1.0") and not is_newer("0.0.9", "0.1.0")
    assert not is_newer("garbage", "0.1.0") and not is_newer("0.2.0", "dev")


def web(status, location):
    return lambda url, timeout: (status, location)


def test_without_a_token_the_tag_comes_from_the_releases_redirect_not_the_api():
    asked = []

    def redirect(url, timeout):
        asked.append(url)
        return 302, "https://github.com/someone/thing/releases/tag/v0.2.0"

    def api(request, timeout):
        raise AssertionError("the REST API must not be called without a token")

    release = fetch_latest("someone/thing", opener=api, redirect=redirect)
    assert release == Release("v0.2.0", "https://github.com/someone/thing/releases/tag/v0.2.0")
    assert asked == ["https://github.com/someone/thing/releases/latest"]


def test_redirect_to_the_release_list_means_nothing_is_published():
    with pytest.raises(UpdateError, match="no release"):
        fetch_latest("someone/thing", redirect=web(302, "https://github.com/someone/thing/releases"))


def test_redirect_not_found_points_at_the_token():
    with pytest.raises(UpdateError, match="github_token"):
        fetch_latest("someone/thing", redirect=web(404, None))


@pytest.mark.parametrize("status,location", [(200, None), (302, None), (302, ""), (500, None), (429, None)])
def test_an_unexpected_answer_to_the_redirect_is_an_error(status, location):
    with pytest.raises(UpdateError):
        fetch_latest("someone/thing", redirect=web(status, location))


def test_the_link_is_built_from_the_repository_never_taken_from_the_redirect():
    release = fetch_latest("someone/thing", redirect=web(302, "https://evil.example/x/releases/tag/v0.3.0"))
    assert release == Release("v0.3.0", "https://github.com/someone/thing/releases/tag/v0.3.0")


def test_a_tag_with_odd_characters_is_decoded_and_requoted_in_the_link():
    release = fetch_latest("a/b", redirect=web(302, "https://github.com/a/b/releases/tag/v1.0%2Bbuild%201"))
    assert release.version == "v1.0+build 1"
    assert release.url == "https://github.com/a/b/releases/tag/v1.0%2Bbuild%201"


@pytest.mark.parametrize("error", [urllib.error.URLError("no route"), TimeoutError("slow"), OSError("reset")])
def test_network_errors_on_the_redirect_become_update_errors(error):
    def redirect(url, timeout):
        raise error

    with pytest.raises(UpdateError):
        fetch_latest("someone/thing", redirect=redirect)


def test_the_real_redirect_reader_does_not_follow_the_redirect():
    import http.server
    import threading

    from neha_captcha.update import read_redirect

    hits = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append((self.path, self.headers.get("User-Agent")))
            if self.path == "/start":
                self.send_response(302)
                self.send_header("Location", "/releases/tag/v7.0.0")
            else:
                self.send_response(404 if self.path == "/missing" else 200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        assert read_redirect(base + "/start", 5) == (302, "/releases/tag/v7.0.0")
        assert read_redirect(base + "/missing", 5) == (404, None)
        assert read_redirect(base + "/plain", 5) == (200, None)
    finally:
        server.shutdown()
        server.server_close()
    assert [path for path, _ in hits] == ["/start", "/missing", "/plain"]
    assert hits[0][1] == "neha-captcha"


def test_with_a_token_the_api_is_used_and_the_token_sent():
    seen = []
    payload = {"tag_name": "v0.2.0", "html_url": "https://github.com/someone/thing/releases/tag/v0.2.0"}

    def redirect(url, timeout):
        raise AssertionError("the web redirect must not be used with a token")

    release = fetch_latest("someone/thing", token="secret", opener=opener_returning(payload, seen), redirect=redirect)
    assert release == Release("v0.2.0", "https://github.com/someone/thing/releases/tag/v0.2.0")
    request = seen[0]
    assert request.full_url == "https://api.github.com/repos/someone/thing/releases/latest"
    assert request.get_header("User-agent") == "neha-captcha"
    assert request.get_header("Authorization") == "Bearer secret"


def test_an_api_link_that_is_not_on_github_is_replaced():
    release = fetch_latest(
        "someone/thing", token="t", opener=opener_returning({"tag_name": "v1", "html_url": "https://evil.example/x"}, [])
    )
    assert release.url == "https://github.com/someone/thing/releases/latest"


def test_api_not_found_points_at_the_token():
    def opener(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, None)

    with pytest.raises(UpdateError, match="github_token"):
        fetch_latest("someone/thing", token="t", opener=opener)


@pytest.mark.parametrize("code", [403, 429])
def test_api_rate_limit_or_refusal_is_reported_as_such(code):
    def opener(request, timeout):
        raise urllib.error.HTTPError(request.full_url, code, "Forbidden", {}, None)

    with pytest.raises(UpdateError, match="rate limit"):
        fetch_latest("someone/thing", token="t", opener=opener)


@pytest.mark.parametrize("error", [urllib.error.URLError("no route"), TimeoutError("slow"), ValueError("bad json")])
def test_api_network_and_format_errors_become_update_errors(error):
    def opener(request, timeout):
        raise error

    with pytest.raises(UpdateError):
        fetch_latest("someone/thing", token="t", opener=opener)


def test_an_api_reply_without_a_tag_is_an_error():
    with pytest.raises(UpdateError):
        fetch_latest("someone/thing", token="t", opener=opener_returning({"message": "hi"}, []))


@pytest.mark.parametrize("repo", ["", "nothing", "a/b/c", "a b/c", "../x"])
def test_a_malformed_repository_name_is_refused_before_any_request(repo):
    asked = []
    with pytest.raises(UpdateError):
        fetch_latest(repo, redirect=lambda url, timeout: asked.append(url) or (302, "x"))
    with pytest.raises(UpdateError):
        fetch_latest(repo, token="t", opener=opener_returning({"tag_name": "v9"}, asked))
    assert asked == []


def test_check_for_update_returns_only_newer_releases():
    newer = Release("v0.2.0", "u")
    assert check_for_update("0.1.0", "a/b", fetch=lambda repo, token: newer) == newer
    assert check_for_update("0.2.0", "a/b", fetch=lambda repo, token: newer) is None


class FakeStop:
    """wait() returns False for the given number of calls, then True."""

    def __init__(self, rounds):
        self.rounds = rounds
        self.waits = []

    def wait(self, seconds):
        self.waits.append(seconds)
        self.rounds -= 1
        return self.rounds < 0


def test_poll_waits_first_then_reports_each_new_version_once():
    found = []
    releases = iter([Release("v0.2.0", "u"), Release("v0.2.0", "u"), Release("v0.3.0", "u")])
    stop = FakeStop(3)
    poll_updates(lambda: next(releases), found.append, stop, logging.getLogger("t"), first_delay=20, interval=600)
    assert [r.version for r in found] == ["v0.2.0", "v0.3.0"]
    assert stop.waits == [20, 600, 600, 600]


def test_poll_logs_a_repeated_failure_once_and_keeps_going(caplog):
    outcomes = iter([UpdateError("offline"), UpdateError("offline"), Release("v0.2.0", "u")])

    def check():
        outcome = next(outcomes)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    found = []
    poll_updates(check, found.append, FakeStop(3), logging.getLogger("t"), first_delay=0, interval=1)
    assert caplog.text.count("offline") == 1 and [r.version for r in found] == ["v0.2.0"]


def test_poll_does_nothing_when_stopped_during_the_first_wait():
    calls = []
    poll_updates(lambda: calls.append(1), calls.append, FakeStop(0), logging.getLogger("t"))
    assert calls == []


class BinaryResponse:
    def __init__(self, payload, status=200):
        self.payload = payload
        self.status = status
        self.offset = 0

    def read(self, size=-1):
        if size < 0:
            size = len(self.payload) - self.offset
        chunk = self.payload[self.offset:self.offset + size]
        self.offset += len(chunk)
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


def test_installer_download_uses_the_release_asset_and_checks_the_exe(tmp_path):
    seen = []

    def opener(request, timeout):
        seen.append((request, timeout))
        return BinaryResponse(b"MZ" + b"setup" * 100_000)

    release = Release("v0.6.0", "https://github.com/a/b/releases/tag/v0.6.0")
    path = download_installer("a/b", release, tmp_path, opener=opener, timeout=30)
    assert path == tmp_path / "neha-captcha-setup.exe"
    assert path.read_bytes() == b"MZ" + b"setup" * 100_000
    request, timeout = seen[0]
    assert request.full_url == "https://github.com/a/b/releases/download/v0.6.0/neha-captcha-setup.exe"
    assert timeout == 30 and not list(tmp_path.glob("*.part"))


def test_installer_download_rejects_an_error_page_and_removes_the_partial_file(tmp_path):
    with pytest.raises(UpdateError, match="not a Windows executable"):
        download_installer("a/b", Release("v1.0.0", "u"), tmp_path, opener=lambda *args, **kwargs: BinaryResponse(b"<html>"))
    assert list(tmp_path.iterdir()) == []


def test_installer_download_rejects_a_bad_release_tag_before_the_network(tmp_path):
    asked = []
    with pytest.raises(UpdateError, match="not a version"):
        download_installer(
            "a/b", Release("../../bad", "u"), tmp_path,
            opener=lambda *args: asked.append(args),
        )
    assert asked == [] and list(tmp_path.iterdir()) == []
