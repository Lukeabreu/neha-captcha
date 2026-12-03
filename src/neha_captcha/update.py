import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

API = "https://api.github.com/repos/{repo}/releases/latest"
RELEASES_PAGE = "https://github.com/{repo}/releases/latest"
RELEASE_PAGE = "https://github.com/{repo}/releases/tag/{tag}"
USER_AGENT = "neha-captcha"
INSTALLER_ASSET = "neha-captcha-setup.exe"
FIRST_CHECK_S = 20
CHECK_EVERY_S = 6 * 60 * 60
_REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
_TAG_MARKER = "/releases/tag/"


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


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def read_redirect(url: str, timeout: float) -> tuple[int, str | None]:
    """Asks for `url` without following a redirect: the status and, for a redirect, where it points."""
    opener = urllib.request.build_opener(_NoRedirect)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"})
    try:
        with opener.open(request, timeout=timeout) as response:
            return response.status, None
    except urllib.error.HTTPError as error:
        location = error.headers.get("Location") if 300 <= error.code < 400 else None
        return error.code, location


def fetch_latest(
    repo: str,
    token: str = "",
    opener=urllib.request.urlopen,
    timeout: float = 15,
    redirect: Callable[[str, float], tuple[int, str | None]] = read_redirect,
) -> Release:
    """The newest published release of `repo` ("owner/name"). Drafts and prereleases are never returned.

    The REST API allows 60 requests an hour per IP address without a token,
    which a shared network uses up. So without a token (a public repository)
    the tag is read from github.com's /releases/latest redirect instead; the
    API is used only with a token, which a private repository needs anyway.
    """
    if not _REPO.fullmatch(repo) or any(part in (".", "..") for part in repo.split("/")):
        raise UpdateError(f"update_repo '{repo}' is not in the form owner/name")
    if token:
        return _latest_from_api(repo, token, opener, timeout)
    return _latest_from_redirect(repo, timeout, redirect)


def _latest_from_redirect(repo: str, timeout: float, redirect) -> Release:
    try:
        status, location = redirect(RELEASES_PAGE.format(repo=repo), timeout)
    except (OSError, ValueError) as error:
        raise UpdateError(f"GitHub could not be reached: {error}") from error
    if status == 404:
        raise UpdateError(
            f"no releases visible for {repo} (a private repository needs github_token in config.toml)"
        )
    if not 300 <= status < 400 or not location:
        raise UpdateError(f"GitHub answered HTTP {status} for the latest release")
    # With nothing published, GitHub redirects to the plain release list.
    if _TAG_MARKER not in location:
        raise UpdateError(f"{repo} has no release published")
    tag = urllib.parse.unquote(location.split(_TAG_MARKER, 1)[1].split("?", 1)[0].strip("/"))
    if not tag:
        raise UpdateError(f"{repo} has no release published")
    # The link ends up in a browser, so it is built here and never taken from the reply.
    return Release(tag, RELEASE_PAGE.format(repo=repo, tag=urllib.parse.quote(tag, safe="")))


def _latest_from_api(repo: str, token: str, opener, timeout: float) -> Release:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": USER_AGENT,
        "X-GitHub-Api-Version": "2022-11-28",
        "Authorization": f"Bearer {token}",
    }
    request = urllib.request.Request(API.format(repo=repo), headers=headers)
    try:
        with opener(request, timeout=timeout) as response:
            payload = json.loads(response.read())
    except urllib.error.HTTPError as error:
        if error.code == 404:
            raise UpdateError(
                f"no releases visible for {repo} (a private repository needs a github_token that can read it)"
            ) from error
        if error.code in (401, 403, 429):
            raise UpdateError(
                f"GitHub refused the request (HTTP {error.code}): API rate limit reached or github_token not accepted"
            ) from error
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


def download_installer(
    repo: str,
    release: Release,
    directory: Path,
    opener=urllib.request.urlopen,
    timeout: float = 120,
) -> Path:
    """Downloads the installer attached to a public GitHub release, without executing it."""
    if not _REPO.fullmatch(repo) or any(part in (".", "..") for part in repo.split("/")):
        raise UpdateError(f"update_repo '{repo}' is not in the form owner/name")
    if parse_version(release.version) is None:
        raise UpdateError(f"release tag '{release.version}' is not a version")
    tag = urllib.parse.quote(release.version, safe="")
    url = f"https://github.com/{repo}/releases/download/{tag}/{INSTALLER_ASSET}"
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/octet-stream"})
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / INSTALLER_ASSET
    temporary = target.with_name(target.name + ".part")
    try:
        with opener(request, timeout=timeout) as response:
            status = getattr(response, "status", 200)
            if status != 200:
                raise UpdateError(f"GitHub answered HTTP {status} for the installer")
            with temporary.open("wb") as output:
                first = response.read(64 * 1024)
                if not first.startswith(b"MZ"):
                    raise UpdateError("the downloaded installer is not a Windows executable")
                output.write(first)
                while chunk := response.read(1024 * 1024):
                    output.write(chunk)
        temporary.replace(target)
        return target
    except UpdateError:
        temporary.unlink(missing_ok=True)
        raise
    except (OSError, ValueError) as error:
        temporary.unlink(missing_ok=True)
        raise UpdateError(f"the installer could not be downloaded: {error}") from error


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
