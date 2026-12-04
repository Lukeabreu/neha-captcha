"""Renders the local settings web app with a headless Chromium browser."""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import cv2  # noqa: E402

from neha_captcha.config import Config  # noqa: E402
from neha_captcha.settings import SettingsWindow  # noqa: E402


def browser() -> str:
    candidates = []
    if sys.platform == "win32":
        for variable in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            base = os.environ.get(variable)
            if base:
                candidates.extend([
                    Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe",
                    Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
                ])
    elif sys.platform == "darwin":
        candidates = [
            Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
            Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
        ]
        candidates.extend(sorted((Path.home() / ".agent-browser" / "browsers").glob(
            "chrome-*/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"
        )))
    else:
        candidates = [Path("/usr/bin/google-chrome"), Path("/usr/bin/chromium"), Path("/usr/bin/chromium-browser")]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    raise RuntimeError("a Chrome, Edge or Chromium installation is needed to render the settings preview")


output = Path(sys.argv[1]).resolve()
settings = SettingsWindow(
    Config(window_title="AION2", profiles=("daeva",)), print,
    on_pair=lambda: None, log_path=ROOT / "neha-captcha.log", web_dir=ROOT / "web",
)
try:
    if shutil.which("agent-browser"):
        session = f"neha-preview-{os.getpid()}"
        try:
            for arguments in (
                ["open", settings.url],
                ["set", "viewport", "1440", "900"],
                ["wait", "--fn", 'document.documentElement.dataset.ready === "true"'],
                ["screenshot", str(output)],
            ):
                subprocess.run(["agent-browser", "--session", session, *arguments], check=True, timeout=30)
        finally:
            subprocess.run(["agent-browser", "--session", session, "close"], check=False, timeout=10)
    else:
        with tempfile.TemporaryDirectory(prefix="neha-settings-preview-") as profile:
            subprocess.run([
                browser(), "--headless=new", "--disable-gpu", "--hide-scrollbars",
                "--disable-background-networking", "--disable-component-update", "--disable-default-apps",
                "--disable-extensions", "--disable-sync", "--no-first-run", "--no-default-browser-check",
                "--virtual-time-budget=3000",
                f"--user-data-dir={profile}", "--window-size=1440,900", f"--screenshot={output}", settings.url,
            ], check=True, timeout=30)
finally:
    settings.cancel()
image = cv2.imread(str(output))
if image is None:
    raise RuntimeError("the browser did not create a screenshot")
print(f"saved {output} ({image.shape[1]}x{image.shape[0]})")
