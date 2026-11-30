"""Writes tools/test-dialog.html: the daeva reference dialog with a real text field and button on top.

The positions of the field and the button come from the profile, so the page
always matches what the relay will click.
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
