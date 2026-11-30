"""Shows the panel with the bundled reference dialog and saves a picture of it.

Usage: python scripts/preview_panel.py OUTPUT.png
On Windows the picture is the panel window itself; elsewhere it is a screen grab of its area.
"""
import sys
import time
import tkinter as tk
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import cv2  # noqa: E402

from neha_captcha import __version__  # noqa: E402
from neha_captcha.panel import Panel  # noqa: E402
from neha_captcha.profiles import load_profile, place  # noqa: E402

output = Path(sys.argv[1])
profile = load_profile(ROOT / "profiles" / "daeva")
reference = cv2.imread(str(ROOT / "profiles" / "daeva" / "reference.png"))
dialog = place(profile, 45, 4, 1.0).dialog
crop = reference[dialog.y : dialog.y + dialog.h, dialog.x : dialog.x + dialog.w]

hook = None
if sys.platform == "win32":
    from neha_captcha.win32 import windows

    windows.set_dpi_aware()

    def hook(hwnd):
        windows.show_no_activate(hwnd)
        windows.round_corners(hwnd)


root = tk.Tk()
root.withdraw()
panel = Panel(root, "paste", print, root.quit, lambda: None, hook, version=__version__, hotkey="ctrl+alt+c")
panel.set_update("v9.9.9 available", lambda: None)
panel.show("daeva")
panel.update_image(crop)
panel.focus_entry()
panel.entry.insert(0, "jrvlv")
panel.set_message("could not focus the window")
deadline = time.monotonic() + 1.0
while time.monotonic() < deadline:
    root.update()
    time.sleep(0.02)

rect = panel.screen_rect()
if sys.platform == "win32":
    image = windows.capture_window(panel.hwnd()).image
else:
    import mss
    import numpy as np

    with mss.MSS() as grabber:
        shot = grabber.grab({"left": rect.x, "top": rect.y, "width": rect.w, "height": rect.h})
    image = np.asarray(shot)[:, :, :3]
cv2.imwrite(str(output), image)
print(f"saved {output} ({image.shape[1]}x{image.shape[0]})")
root.destroy()
