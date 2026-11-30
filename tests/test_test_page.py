import tomllib
from pathlib import Path

PAGE = Path("tools/test-dialog.html").read_text(encoding="utf-8")
PROFILE = tomllib.loads(Path("profiles/daeva/profile.toml").read_text(encoding="utf-8"))
ANCHOR_X, ANCHOR_Y = 45, 4


def test_the_field_and_button_sit_where_the_profile_clicks():
    input_x, input_y = ANCHOR_X + PROFILE["input"][0], ANCHOR_Y + PROFILE["input"][1]
    confirm_x, confirm_y = ANCHOR_X + PROFILE["confirm"][0], ANCHOR_Y + PROFILE["confirm"][1]
    assert f"left: {input_x - 88}px; top: {input_y - 12}px; width: 176px; height: 24px" in PAGE
    assert f"left: {confirm_x - 65}px; top: {confirm_y - 11}px; width: 130px; height: 22px" in PAGE


def test_the_page_is_self_contained():
    assert "data:image/png;base64," in PAGE and "{{" not in PAGE
    assert "http://" not in PAGE and "https://" not in PAGE
