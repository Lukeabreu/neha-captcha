from PIL import Image, ImageDraw

from . import theme

_SUPERSAMPLE = 4


def draw_icon(size: int) -> Image.Image:
    """The app icon: a dark rounded tile with a brand-coloured ring and tick."""
    big = size * _SUPERSAMPLE
    image = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    margin = round(big * 0.06)
    ring = max(round(big * 0.08), 1)
    draw.rounded_rectangle(
        (margin, margin, big - margin, big - margin),
        radius=round(big * 0.22),
        fill=theme.rgb(theme.PANEL) + (255,),
        outline=theme.rgb(theme.BRAND) + (255,),
        width=ring,
    )
    tick = [(0.29, 0.53), (0.44, 0.68), (0.72, 0.36)]
    draw.line(
        [(round(big * x), round(big * y)) for x, y in tick],
        fill=theme.rgb(theme.BRAND) + (255,),
        width=round(big * 0.1),
        joint="curve",
    )
    radius = round(big * 0.05)
    for x, y in (tick[0], tick[-1]):
        cx, cy = round(big * x), round(big * y)
        draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=theme.rgb(theme.BRAND) + (255,))
    return image.resize((size, size), Image.LANCZOS)
