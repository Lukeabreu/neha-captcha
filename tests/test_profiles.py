import shutil
from pathlib import Path

import numpy as np

from neha_captcha.profiles import Point, Rect, load_profile, load_profiles, place

DAEVA = Path("profiles/daeva")


def test_daeva_loads():
    p = load_profile(DAEVA)
    assert p.name == "daeva" and p.anchor.shape == (48, 160) and p.anchor.dtype == np.uint8
    assert p.threshold == 0.85 and p.dialog == Rect(-37, -4, 234, 186)
    assert p.input == Point(55, 149) and p.confirm == Point(80, 244)


def test_place_at_scale_one_lands_on_reference_pixels():
    pl = place(load_profile(DAEVA), 45, 4, 1.0)
    assert pl.dialog == Rect(8, 0, 234, 186)
    assert pl.input == Point(100, 153) and pl.confirm == Point(125, 248)


def test_place_scales_offsets_and_sizes():
    pl = place(load_profile(DAEVA), 1000, 500, 2.0)
    assert pl.dialog == Rect(926, 492, 468, 372) and pl.input == Point(1110, 798)


def test_override_replaces_builtin_and_bad_folder_is_skipped(tmp_path):
    shutil.copytree(DAEVA, tmp_path / "daeva")
    (tmp_path / "daeva" / "profile.toml").write_text(
        "threshold = 0.5\ndialog=[0,0,1,1]\ninput=[0,0]\nconfirm=[0,0]\n"
    )
    (tmp_path / "broken").mkdir()
    ps = load_profiles(Path("profiles"), tmp_path)
    assert [p.name for p in ps] == ["daeva"] and ps[0].threshold == 0.5


def test_only_filters_by_name():
    assert load_profiles(Path("profiles"), None, only=("nope",)) == []
    assert [p.name for p in load_profiles(Path("profiles"), None, only=("daeva",))] == ["daeva"]


def test_missing_override_dir_is_fine(tmp_path):
    assert [p.name for p in load_profiles(Path("profiles"), tmp_path / "absent")] == ["daeva"]


def test_threshold_defaults_when_absent(tmp_path):
    shutil.copytree(DAEVA, tmp_path / "x")
    (tmp_path / "x" / "profile.toml").write_text("dialog=[0,0,1,1]\ninput=[0,0]\nconfirm=[0,0]\n")
    assert load_profile(tmp_path / "x").threshold == 0.85
