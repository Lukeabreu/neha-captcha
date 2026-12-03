"""Writes the pages a tester opens in a browser in place of the game.

tools/test-dialog.html is the daeva reference dialog with a real text field and
button on top. The positions of the field and the button come from the profile,
so the page always matches what the relay will click.

tools/test-game.html is a screenshot of the dialog over the game, with the same
real field and button laid over the ones in the picture.
"""
import base64
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

profile_dir = ROOT / "profiles" / "daeva"
profile = tomllib.loads((profile_dir / "profile.toml").read_text(encoding="utf-8"))
image = base64.b64encode((profile_dir / "reference.png").read_bytes()).decode("ascii")

# anchor.png is reference.png[4:52, 45:205]; profile points are relative to that corner.
ANCHOR_X, ANCHOR_Y = 45, 4
input_x, input_y = ANCHOR_X + profile["input"][0], ANCHOR_Y + profile["input"][1]
confirm_x, confirm_y = ANCHOR_X + profile["confirm"][0], ANCHOR_Y + profile["confirm"][1]

page = (ROOT / "scripts" / "test_page_template.html").read_text(encoding="utf-8")
replacements = {
    "{{IMAGE}}": image,
    "{{INPUT_LEFT}}": str(input_x - 88),
    "{{INPUT_TOP}}": str(input_y - 12),
    "{{CONFIRM_LEFT}}": str(confirm_x - 65),
    "{{CONFIRM_TOP}}": str(confirm_y - 11),
}
for marker, value in replacements.items():
    page = page.replace(marker, value)
target = ROOT / "tools" / "test-dialog.html"
target.parent.mkdir(exist_ok=True)
target.write_text(page, encoding="utf-8")
print(f"wrote {target} ({target.stat().st_size // 1024} KB)")


# Where the controls are in scripts/test_game_scene.jpg: left, top, width, height in its pixels.
SCENE_SIZE = (1280, 725)
SCENE_SPOTS = {
    "PICTURE": (510, 284, 225, 75),
    "REFRESH": (742, 302, 26, 26),
    # Stops before the countdown painted in the picture.
    "FIELD": (508, 374, 212, 27),
    "CONFIRM": (565, 485, 150, 26),
}


def _percent(part: int, whole: int) -> str:
    return f"{100 * part / whole:.4f}%"


page = (ROOT / "scripts" / "test_game_page_template.html").read_text(encoding="utf-8")
scene = base64.b64encode((ROOT / "scripts" / "test_game_scene.jpg").read_bytes()).decode("ascii")
replacements = {"{{IMAGE}}": scene, "{{WIDTH}}": str(SCENE_SIZE[0]), "{{HEIGHT}}": str(SCENE_SIZE[1])}
for name, (left, top, width, height) in SCENE_SPOTS.items():
    replacements["{{" + name + "}}"] = f"{left},{top},{width},{height}"
    replacements["{{" + name + "_STYLE}}"] = (
        f"left: {_percent(left, SCENE_SIZE[0])}; top: {_percent(top, SCENE_SIZE[1])}; "
        f"width: {_percent(width, SCENE_SIZE[0])}; height: {_percent(height, SCENE_SIZE[1])}"
    )
for marker, value in replacements.items():
    page = page.replace(marker, value)
target = ROOT / "tools" / "test-game.html"
target.write_text(page, encoding="utf-8")
print(f"wrote {target} ({target.stat().st_size // 1024} KB)")
