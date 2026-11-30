from pathlib import Path

import cv2
import numpy as np

REFERENCE = Path("profiles/daeva/reference.png")


def desktop_with_dialog(width: int, height: int, x: int, y: int, scale: float) -> np.ndarray:
    desktop = np.full((height, width, 3), 128, np.uint8)
    dialog = cv2.imread(str(REFERENCE))
    dialog = cv2.resize(dialog, None, fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR)
    h = min(dialog.shape[0], height - y)
    w = min(dialog.shape[1], width - x)
    desktop[y : y + h, x : x + w] = dialog[:h, :w]
    return desktop


def empty_desktop(width: int = 1920, height: int = 1080) -> np.ndarray:
    return np.full((height, width, 3), 128, np.uint8)


def gray(image: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)


class FakeSource:
    """Hands out one prepared grab per call and repeats the last one."""

    def __init__(self, grabs):
        self.grabs = list(grabs)

    def grab(self):
        item = self.grabs.pop(0) if len(self.grabs) > 1 else self.grabs[0]
        if isinstance(item, Exception):
            raise item
        return item
