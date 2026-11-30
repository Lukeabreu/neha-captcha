import datetime
from pathlib import Path

import cv2

from .capture import Frame
from .detect import Match
from .profiles import Profile, place

ANCHOR_COLOUR = (0, 255, 0)
DIALOG_COLOUR = (0, 255, 255)


def save_debug_frame(
    directory: Path, profile_name: str, frame: Frame, match: Match | None, profile: Profile
) -> Path:
    """Writes the frame with the matched anchor and dialog outlined, replacing the previous one."""
    image = frame.image
    if match is not None:
        image = image.copy()
        height, width = profile.anchor.shape[:2]
        cv2.rectangle(
            image,
            (match.x, match.y),
            (match.x + round(width * match.scale), match.y + round(height * match.scale)),
            ANCHOR_COLOUR,
            2,
        )
        dialog = place(profile, match.x, match.y, match.scale).dialog
        cv2.rectangle(image, (dialog.x, dialog.y), (dialog.x + dialog.w, dialog.y + dialog.h), DIALOG_COLOUR, 2)
        cv2.putText(
            image, f"{match.score:.3f} @ {match.scale:.2f}x", (match.x, max(match.y - 8, 16)),
            cv2.FONT_HERSHEY_SIMPLEX, 0.6, ANCHOR_COLOUR, 2,
        )
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{profile_name}.png"
    ok, encoded = cv2.imencode(".png", image)
    if not ok:
        raise OSError(f"could not encode {path}")
    # imwrite cannot open non-ASCII paths on Windows; writing the bytes can.
    encoded.tofile(path)
    return path


def save_lost_frames(
    directory: Path, profile_name: str, frames: list[Frame], when: datetime.datetime, keep: int = 5
) -> list[Path]:
    """Pictures of every captured area at the moment a dialog stopped being found.

    The per-check debug picture is overwritten half a second later, so this is
    what shows afterwards where the dialog went. Only the latest `keep` events stay.
    """
    directory.mkdir(parents=True, exist_ok=True)
    stamp = when.strftime("lost-%Y%m%d-%H%M%S")
    paths = []
    for index, frame in enumerate(frames, start=1):
        height, width = frame.image.shape[:2]
        origin = f"{frame.left}_{frame.top}".replace("-", "m")
        path = directory / f"{stamp}-{profile_name}-{index}-{width}x{height}-at-{origin}.jpg"
        ok, encoded = cv2.imencode(".jpg", frame.image, [cv2.IMWRITE_JPEG_QUALITY, 80])
        if not ok:
            raise OSError(f"could not encode {path}")
        encoded.tofile(path)
        paths.append(path)

    events = sorted({path.name[:20] for path in directory.glob("lost-*.jpg")})
    for old in events[:-keep] if keep > 0 else events:
        for path in directory.glob(f"{old}*.jpg"):
            path.unlink(missing_ok=True)
    return paths
