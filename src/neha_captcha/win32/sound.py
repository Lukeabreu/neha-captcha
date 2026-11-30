import winsound
from pathlib import Path


def play(path: Path) -> None:
    """Starts the sound and returns at once."""
    winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
