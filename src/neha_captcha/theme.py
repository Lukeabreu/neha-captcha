"""Colours and type shared by the panel and the icon (the dark palette of vibe-coder-deck)."""

BG = "#000000"
PANEL = "#1f2023"
PANEL_2 = "#2a2b2f"
FG = "#f4f4f5"
MUTED = "#a1a1aa"
BORDER = "#2e2f33"
NAV_ACTIVE = "#302d46"
BRAND = "#8b7bff"
BRAND_ACTIVE = "#7566e0"
HOT = "#f5c542"
OK = "#22c55e"
WARN = "#f59e0b"

FONT = "Segoe UI"
MONO = "Consolas"


def eyebrow(text: str) -> str:
    """Upper case with hair spaces between letters: Tk fonts have no letter-spacing."""
    return " ".join(text.upper())


def rgb(colour: str) -> tuple[int, int, int]:
    return tuple(int(colour[index : index + 2], 16) for index in (1, 3, 5))
