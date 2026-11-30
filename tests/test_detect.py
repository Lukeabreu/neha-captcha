import time
from pathlib import Path

import numpy as np
import pytest
from helpers import desktop_with_dialog, gray

from neha_captcha.detect import SCALES, SWEEP_ORDER, Presence, best_match, match_scales, refine, search_region
from neha_captcha.profiles import Rect, load_profile

ANCHOR = load_profile(Path("profiles/daeva")).anchor


def test_scales_cover_half_to_two_and_a_half():
    assert SCALES[0] == 0.5 and SCALES[-1] == 2.5 and len(SCALES) == 21


@pytest.mark.parametrize("scale", [0.5, 0.8, 1.0, 1.3, 2.0, 2.5])
def test_finds_dialog_at_scale(scale):
    frame = gray(desktop_with_dialog(1920, 1080, 700, 300, scale))
    m = best_match(frame, ANCHOR, search_region(1920, 1080, "full"))
    assert m.score >= 0.85 and abs(m.scale - scale) <= 0.1
    assert abs(m.x - (700 + 45 * scale)) <= 3 and abs(m.y - (300 + 4 * scale)) <= 3


def test_finds_dialog_between_scale_steps():
    frame = gray(desktop_with_dialog(1920, 1080, 700, 300, 1.25))
    m = best_match(frame, ANCHOR, search_region(1920, 1080, "full"))
    assert m.score >= 0.85


def test_empty_desktop_scores_below_threshold():
    frame = np.full((1080, 1920), 128, np.uint8)
    assert best_match(frame, ANCHOR, search_region(1920, 1080, "full")).score < 0.85


def test_noise_scores_below_threshold():
    frame = np.random.default_rng(7).integers(0, 255, (1080, 1920), dtype=np.uint8)
    assert best_match(frame, ANCHOR, search_region(1920, 1080, "full")).score < 0.85


def test_center_region_is_central_sixty_percent():
    assert search_region(1000, 500, "center") == Rect(200, 100, 600, 300)
    assert search_region(1000, 500, "full") == Rect(0, 0, 1000, 500)


def test_corner_dialog_only_found_with_full_search():
    frame = gray(desktop_with_dialog(1920, 1080, 0, 0, 1.0))
    assert best_match(frame, ANCHOR, search_region(1920, 1080, "center")).score < 0.85
    assert best_match(frame, ANCHOR, search_region(1920, 1080, "full")).score >= 0.85


def test_match_coordinates_are_frame_coordinates_not_region_coordinates():
    frame = gray(desktop_with_dialog(1920, 1080, 800, 400, 1.0))
    m = best_match(frame, ANCHOR, search_region(1920, 1080, "center"))
    assert abs(m.x - 845) <= 2 and abs(m.y - 404) <= 2


def test_region_smaller_than_anchor_returns_none():
    assert best_match(np.zeros((20, 20), np.uint8), ANCHOR, Rect(0, 0, 20, 20)) is None


def test_prefer_scale_that_no_longer_matches_falls_back_to_the_sweep():
    frame = gray(desktop_with_dialog(1920, 1080, 700, 300, 2.0))
    m = best_match(frame, ANCHOR, search_region(1920, 1080, "full"), prefer_scale=0.7)
    assert m.score >= 0.85 and abs(m.scale - 2.0) <= 0.1


@pytest.mark.parametrize("scale", [1.0, 2.0])
def test_4k_frame_matches_within_budget(scale):
    frame = gray(desktop_with_dialog(3840, 2160, 1700, 900, scale))
    region = search_region(3840, 2160, "center")
    started = time.perf_counter()
    m = best_match(frame, ANCHOR, region)
    cold = time.perf_counter() - started
    started = time.perf_counter()
    best_match(frame, ANCHOR, region, prefer_scale=m.scale)
    warm = time.perf_counter() - started
    print(f"scale {scale}: cold {cold:.3f}s warm {warm:.3f}s")
    assert m.score >= 0.85 and cold < 8.0 and warm < 1.0


def test_presence_needs_two_hits_to_appear_and_three_misses_to_go():
    p = Presence()
    assert [p.update(h) for h in (True, True, True)] == [None, "appeared", None]
    assert [p.update(h) for h in (False, False, True, False, False, False)] == [
        None, None, None, None, None, "gone",
    ]
    assert p.present is False


def test_a_single_hit_between_misses_does_not_appear():
    p = Presence()
    assert [p.update(h) for h in (True, False, True, False)] == [None, None, None, None]
    assert p.present is False


FULL = search_region(1920, 1080, "full")


def test_match_scales_returns_the_best_of_the_given_scales():
    frame = gray(desktop_with_dialog(1920, 1080, 700, 300, 2.0))
    assert match_scales(frame, ANCHOR, FULL, [1.0, 2.0, 0.7]).scale == 2.0
    assert match_scales(frame, ANCHOR, FULL, []) is None


def test_refine_moves_an_off_scale_match_to_the_true_scale():
    frame = gray(desktop_with_dialog(1920, 1080, 700, 300, 1.25))
    rough = match_scales(frame, ANCHOR, FULL, [1.3])
    fine = refine(frame, ANCHOR, FULL, rough)
    assert fine.score > rough.score and fine.score >= 0.95 and abs(fine.scale - 1.25) <= 0.026


def test_sweep_order_visits_every_scale_once_and_mixes_sizes():
    assert sorted(SWEEP_ORDER) == list(SCALES)
    assert max(SWEEP_ORDER[:3]) - min(SWEEP_ORDER[:3]) >= 1.0
