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
