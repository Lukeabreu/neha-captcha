import json
import logging
import urllib.error

import pytest

from neha_captcha.update import (
    Release,
    UpdateError,
    check_for_update,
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


def test_fetch_latest_reads_the_release_and_identifies_itself():
    seen = []
    payload = {"tag_name": "v0.2.0", "html_url": "https://github.com/someone/thing/releases/tag/v0.2.0"}
    release = fetch_latest("someone/thing", opener=opener_returning(payload, seen))
    assert release == Release("v0.2.0", "https://github.com/someone/thing/releases/tag/v0.2.0")
    request = seen[0]
    assert request.full_url == "https://api.github.com/repos/someone/thing/releases/latest"
    assert request.get_header("User-agent") == "neha-captcha"
    assert request.get_header("Authorization") is None


def test_fetch_latest_sends_the_token_when_given():
    seen = []
    fetch_latest("someone/thing", token="secret", opener=opener_returning({"tag_name": "v1", "html_url": ""}, seen))
    assert seen[0].get_header("Authorization") == "Bearer secret"


def test_a_link_that_is_not_on_github_is_replaced():
    release = fetch_latest(
        "someone/thing", opener=opener_returning({"tag_name": "v1", "html_url": "https://evil.example/x"}, [])
    )
    assert release.url == "https://github.com/someone/thing/releases/latest"


def test_not_found_points_at_the_token():
    def opener(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, None)

    with pytest.raises(UpdateError, match="github_token"):
        fetch_latest("someone/thing", opener=opener)


@pytest.mark.parametrize("error", [urllib.error.URLError("no route"), TimeoutError("slow"), ValueError("bad json")])
def test_network_and_format_errors_become_update_errors(error):
    def opener(request, timeout):
        raise error

    with pytest.raises(UpdateError):
        fetch_latest("someone/thing", opener=opener)


def test_a_reply_without_a_tag_is_an_error():
    with pytest.raises(UpdateError):
        fetch_latest("someone/thing", opener=opener_returning({"message": "hi"}, []))


@pytest.mark.parametrize("repo", ["", "nothing", "a/b/c", "a b/c", "../x"])
def test_a_malformed_repository_name_is_refused_before_any_request(repo):
    seen = []
    with pytest.raises(UpdateError):
        fetch_latest(repo, opener=opener_returning({"tag_name": "v9"}, seen))
    assert seen == []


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
