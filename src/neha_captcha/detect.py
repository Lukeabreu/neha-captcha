from collections.abc import Iterable
from dataclasses import dataclass

import cv2
import numpy as np

from .profiles import Rect

SCALES: tuple[float, ...] = tuple(round(0.5 + 0.1 * step, 2) for step in range(21))
# Small scales are the expensive ones (the search area is enlarged for them),
# so the sweep interleaves small, medium and large to even out the cost of
# checking a few scales per tick.
SWEEP_ORDER: tuple[float, ...] = tuple(
    SCALES[start + offset] for start in range(7) for offset in (0, 7, 14)
)
CENTER_FRACTION = 0.6
_REFINE_OFFSETS = (-0.1, -0.05, 0.05, 0.1)
# Resampling to another scale softens text, which a sharp anchor then scores
# poorly against. Blurring both sides keeps a true match above 0.95 across
# scales while unrelated text stays below 0.6.
_BLUR_SIGMA = 1.2


@dataclass(frozen=True)
class Match:
    """Where the anchor was found: its top-left in frame coordinates."""

    x: int
    y: int
    scale: float
    score: float


def search_region(width: int, height: int, mode: str) -> Rect:
    if mode != "center":
        return Rect(0, 0, width, height)
    w = round(width * CENTER_FRACTION)
    h = round(height * CENTER_FRACTION)
    return Rect((width - w) // 2, (height - h) // 2, w, h)


def match_scales(
    frame_gray: np.ndarray, anchor: np.ndarray, region: Rect, scales: Iterable[float]
) -> Match | None:
    """Best match over the given scales, or None when the anchor fits at none of them."""
    area = frame_gray[region.y : region.y + region.h, region.x : region.x + region.w]
    blurred = cv2.GaussianBlur(anchor, (0, 0), _BLUR_SIGMA)
    best: Match | None = None
    for scale in scales:
        candidate = _match_at(area, blurred, region, scale)
        if candidate is not None and (best is None or candidate.score > best.score):
            best = candidate
    return best


def refine(frame_gray: np.ndarray, anchor: np.ndarray, region: Rect, match: Match) -> Match:
    nearby = [round(match.scale + offset, 3) for offset in _REFINE_OFFSETS]
    better = match_scales(frame_gray, anchor, region, [scale for scale in nearby if scale > 0])
    return better if better is not None and better.score > match.score else match


def best_match(
    frame_gray: np.ndarray,
    anchor: np.ndarray,
    region: Rect,
    prefer_scale: float | None = None,
    threshold: float = 0.85,
) -> Match | None:
    """Full sweep. `prefer_scale` is tried first and returned at once when it reaches `threshold`."""
    if prefer_scale is not None:
        preferred = match_scales(frame_gray, anchor, region, [prefer_scale])
        if preferred is not None and preferred.score >= threshold:
            return preferred
    best = match_scales(frame_gray, anchor, region, SCALES)
    return None if best is None else refine(frame_gray, anchor, region, best)


def _match_at(area: np.ndarray, blurred_anchor: np.ndarray, region: Rect, scale: float) -> Match | None:
    # The search area is shrunk by the scale instead of growing the anchor, so
    # a dialog drawn larger costs less to look for, not more.
    width = round(area.shape[1] / scale)
    height = round(area.shape[0] / scale)
    if width < blurred_anchor.shape[1] or height < blurred_anchor.shape[0]:
        return None
    interpolation = cv2.INTER_AREA if scale > 1 else cv2.INTER_LINEAR
    resized = area if scale == 1 else cv2.resize(area, (width, height), interpolation=interpolation)
    resized = cv2.GaussianBlur(resized, (0, 0), _BLUR_SIGMA)
    scores = cv2.matchTemplate(resized, blurred_anchor, cv2.TM_CCOEFF_NORMED)
    # A flat area has zero variance and yields NaN or huge values.
    scores[~np.isfinite(scores) | (np.abs(scores) > 1.001)] = 0.0
    _, score, _, location = cv2.minMaxLoc(scores)
    return Match(
        x=region.x + round(location[0] * scale),
        y=region.y + round(location[1] * scale),
        scale=scale,
        score=float(score),
    )


class Presence:
    """Debounces per-frame hits into appear and gone transitions."""

    def __init__(self, appear_after: int = 2, gone_after: int = 3) -> None:
        self.appear_after = appear_after
        self.gone_after = gone_after
        self.present = False
        self._hits = 0
        self._misses = 0

    def update(self, hit: bool) -> str | None:
        if hit:
            self._hits += 1
            self._misses = 0
            if not self.present and self._hits >= self.appear_after:
                self.present = True
                return "appeared"
            return None
        self._misses += 1
        self._hits = 0
        if self.present and self._misses >= self.gone_after:
            self.present = False
            return "gone"
        return None
