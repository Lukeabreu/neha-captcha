import base64
import re
import tomllib
from pathlib import Path

import cv2
import numpy as np

from neha_captcha.detect import best_match, search_region
from neha_captcha.profiles import load_profile, place

PAGE = Path("tools/test-dialog.html").read_text(encoding="utf-8")
PROFILE = tomllib.loads(Path("profiles/daeva/profile.toml").read_text(encoding="utf-8"))
ANCHOR_X, ANCHOR_Y = 45, 4
GAME_PAGE = Path("tools/test-game.html").read_text(encoding="utf-8")


def test_the_field_and_button_sit_where_the_profile_clicks():
    input_x, input_y = ANCHOR_X + PROFILE["input"][0], ANCHOR_Y + PROFILE["input"][1]
    confirm_x, confirm_y = ANCHOR_X + PROFILE["confirm"][0], ANCHOR_Y + PROFILE["confirm"][1]
    assert f"left: {input_x - 88}px; top: {input_y - 12}px; width: 176px; height: 24px" in PAGE
    assert f"left: {confirm_x - 65}px; top: {confirm_y - 11}px; width: 130px; height: 22px" in PAGE


def test_the_page_is_self_contained():
    assert "data:image/png;base64," in PAGE and "{{" not in PAGE
    assert "http://" not in PAGE and "https://" not in PAGE


def _spot(name: str) -> tuple[int, int, int, int]:
    found = re.search(rf'id="{name}"[^>]*data-rect="(\d+),(\d+),(\d+),(\d+)"', GAME_PAGE)
    assert found, f"the game page has no {name}"
    return tuple(int(value) for value in found.groups())


def _inside(point, spot: tuple[int, int, int, int]) -> bool:
    left, top, width, height = spot
    return left < point.x < left + width and top < point.y < top + height


def test_the_game_page_puts_its_field_and_button_where_the_relay_clicks():
    encoded = re.search(r'src="data:image/jpeg;base64,([^"]+)"', GAME_PAGE).group(1)
    scene = cv2.imdecode(np.frombuffer(base64.b64decode(encoded), np.uint8), cv2.IMREAD_GRAYSCALE)
    height, width = scene.shape
    profile = load_profile(Path("profiles/daeva"))

    match = best_match(scene, profile.anchor, search_region(width, height, "full"), threshold=profile.threshold)

    assert match is not None and match.score >= profile.threshold
    placement = place(profile, match.x, match.y, match.scale)
    assert _inside(placement.input, _spot("answer"))
    assert _inside(placement.confirm, _spot("confirm"))
    # The picture a phone gets is the whole dialog, so a tap on any of these reaches it.
    dialog = placement.dialog
    for name in ("picture", "refresh", "answer", "confirm"):
        left, top, spot_width, spot_height = _spot(name)
        assert dialog.x <= left and left + spot_width <= dialog.x + dialog.w, name
        assert dialog.y <= top and top + spot_height <= dialog.y + dialog.h, name


def test_the_game_page_is_self_contained():
    assert "{{" not in GAME_PAGE
    assert "http://" not in GAME_PAGE and "https://" not in GAME_PAGE
