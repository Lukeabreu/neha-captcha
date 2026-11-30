"""Writes assets/icon.png and assets/icon.ico from the drawing in neha_captcha.icon."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from neha_captcha.icon import draw_icon  # noqa: E402

assets = ROOT / "assets"
assets.mkdir(exist_ok=True)
draw_icon(512).save(assets / "icon.png")
draw_icon(256).save(assets / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
