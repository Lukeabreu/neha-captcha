import json
import logging
import re
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

API = "https://api.github.com/repos/{repo}/releases/latest"
RELEASES_PAGE = "https://github.com/{repo}/releases/latest"
FIRST_CHECK_S = 20
CHECK_EVERY_S = 6 * 60 * 60
_REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")


@dataclass(frozen=True)
class Release:
    version: str
    url: str


class UpdateError(Exception):
    """The newest release could not be read; the message is fit for the log."""


def parse_version(text: str) -> tuple[int, ...] | None:
    text = text.strip()
    if text[:1] in ("v", "V"):
        text = text[1:]
    parts = text.split(".")
    if not all(part.isdigit() for part in parts):
        return None
    return tuple(int(part) for part in parts)


def is_newer(candidate: str, current: str) -> bool:
    new, old = parse_version(candidate), parse_version(current)
    if new is None or old is None:
        return False
    width = max(len(new), len(old))
    return new + (0,) * (width - len(new)) > old + (0,) * (width - len(old))


def fetch_latest(repo: str, token: str = "", opener=urllib.request.urlopen, timeout: float = 15) -> Release:
    """The newest published release of `repo` ("owner/name"). Drafts and prereleases are never returned."""
    if not _REPO.fullmatch(repo) or any(part in (".", "..") for part in repo.split("/")):
        raise UpdateError(f"update_repo '{repo}' is not in the form owner/name")
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "neha-captcha",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(API.format(repo=repo), headers=headers)
    try:
        with opener(request, timeout=timeout) as response:
            payload = json.loads(response.read())
    except urllib.error.HTTPError as error:
        if error.code == 404:
            raise UpdateError(
                f"no releases visible for {repo} (a private repository needs github_token in config.toml)"
            ) from error
        if error.code in (401, 403):
            raise UpdateError(f"GitHub refused the request (HTTP {error.code}): check github_token") from error
        raise UpdateError(f"GitHub answered HTTP {error.code}") from error
    except (OSError, ValueError) as error:
        raise UpdateError(f"GitHub could not be reached: {error}") from error

    tag = payload.get("tag_name") if isinstance(payload, dict) else None
    if not isinstance(tag, str) or not tag:
        raise UpdateError("GitHub's reply has no release tag")
    url = payload.get("html_url")
    # The link ends up in a browser, so only a GitHub address is ever kept.
    if not isinstance(url, str) or not url.startswith("https://github.com/"):
        url = RELEASES_PAGE.format(repo=repo)
    return Release(tag, url)


def check_for_update(
    current: str, repo: str, token: str = "", fetch: Callable[[str, str], Release] = fetch_latest
) -> Release | None:
    release = fetch(repo, token)
    return release if is_newer(release.version, current) else None


def poll_updates(
    check: Callable[[], Release | None],
    on_found: Callable[[Release], None],
    stop,
    log: logging.Logger,
    first_delay: float = FIRST_CHECK_S,
    interval: float = CHECK_EVERY_S,
) -> None:
    """Checks after `first_delay` and then every `interval` until `stop` is set. Each version is reported once."""
    if stop.wait(first_delay):
        return
    reported: str | None = None
    last_problem: str | None = None
    while True:
        try:
            release = check()
            last_problem = None
            if release is not None and release.version != reported:
                reported = release.version
                on_found(release)
        except Exception as error:
            problem = str(error) or type(error).__name__
            if problem != last_problem:
                log.warning("update check: %s", problem)
            last_problem = problem
        if stop.wait(interval):
            return
