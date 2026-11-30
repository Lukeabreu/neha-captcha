import tomllib
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

DEFAULT_THRESHOLD = 0.85


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int


@dataclass(frozen=True)
class Point:
    x: int
    y: int


@dataclass(frozen=True, eq=False)
class Profile:
    """A dialog to watch for. Geometry is relative to the anchor's top-left, in reference pixels."""

    name: str
    anchor: np.ndarray
    dialog: Rect
    input: Point
    confirm: Point
    threshold: float


@dataclass(frozen=True)
class Placement:
    dialog: Rect
    input: Point
    confirm: Point


def load_profile(directory: Path) -> Profile:
    data = tomllib.loads((directory / "profile.toml").read_text(encoding="utf-8"))
    anchor = cv2.imdecode(np.fromfile(directory / "anchor.png", dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    if anchor is None:
        raise ValueError(f"{directory / 'anchor.png'} is not an image")
    return Profile(
        name=directory.name,
        anchor=anchor,
        dialog=Rect(*_ints(data["dialog"], 4)),
        input=Point(*_ints(data["input"], 2)),
        confirm=Point(*_ints(data["confirm"], 2)),
        threshold=float(data.get("threshold", DEFAULT_THRESHOLD)),
    )


def load_profiles(
    builtin_dir: Path, override_dir: Path | None, only: tuple[str, ...] = ()
) -> list[Profile]:
    found: dict[str, Profile] = {}
    for base in (builtin_dir, override_dir):
        if base is None or not base.is_dir():
            continue
        for directory in sorted(path for path in base.iterdir() if path.is_dir()):
            try:
                found[directory.name] = load_profile(directory)
            except (OSError, KeyError, TypeError, ValueError):
                continue
    return [profile for name, profile in found.items() if not only or name in only]


def place(profile: Profile, anchor_x: int, anchor_y: int, scale: float) -> Placement:
    def point(p: Point) -> Point:
        return Point(anchor_x + round(p.x * scale), anchor_y + round(p.y * scale))

    d = profile.dialog
    return Placement(
        dialog=Rect(
            anchor_x + round(d.x * scale),
            anchor_y + round(d.y * scale),
            round(d.w * scale),
            round(d.h * scale),
        ),
        input=point(profile.input),
        confirm=point(profile.confirm),
    )


def _ints(values: object, count: int) -> tuple[int, ...]:
    if not isinstance(values, list) or len(values) != count:
        raise ValueError(f"expected {count} numbers, got {values!r}")
    return tuple(int(value) for value in values)
