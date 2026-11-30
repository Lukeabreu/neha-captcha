from pathlib import Path

import numpy as np
from PIL import Image

from neha_captcha.icon import draw_icon


def test_icon_is_drawn_at_the_requested_size_with_transparent_corners():
    icon = draw_icon(256)
    assert icon.size == (256, 256) and icon.mode == "RGBA"
    assert icon.getpixel((0, 0))[3] == 0 and icon.getpixel((128, 20))[3] == 255


def test_icon_uses_the_brand_colour():
    pixels = np.asarray(draw_icon(64)).reshape(-1, 4)
    assert (pixels == (139, 123, 255, 255)).all(axis=1).any()


def test_icon_files_are_bundled():
    assert Image.open("assets/icon.png").size == (512, 512)
    assert Path("assets/icon.ico").stat().st_size > 1000
