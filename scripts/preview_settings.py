"""Opens the settings window and saves a picture of it. Usage: python scripts/preview_settings.py OUTPUT.png"""
import sys
import time
import tkinter as tk
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import cv2  # noqa: E402

from neha_captcha.config import Config  # noqa: E402
from neha_captcha.settings import SettingsWindow  # noqa: E402

output = Path(sys.argv[1])
hook = None
if sys.platform == "win32":
    from neha_captcha.win32 import windows

    windows.set_dpi_aware()
    hook = windows.dark_title_bar

root = tk.Tk()
root.withdraw()
settings = SettingsWindow(root, Config(window_title="AION2", profiles=("daeva",)), print, on_window=hook, on_pair=lambda: None)
settings.lift()
deadline = time.monotonic() + 1.0
while time.monotonic() < deadline:
    root.update()
    time.sleep(0.02)

window = settings.window
if sys.platform == "win32":
    image = windows.capture_window(int(window.wm_frame(), 16)).image
else:
    import mss
    import numpy as np

    area = {"left": window.winfo_rootx(), "top": window.winfo_rooty(), "width": window.winfo_width(), "height": window.winfo_height()}
    with mss.MSS() as grabber:
        image = np.asarray(grabber.grab(area))[:, :, :3]
cv2.imwrite(str(output), image)
print(f"saved {output} ({image.shape[1]}x{image.shape[0]})")
root.destroy()
