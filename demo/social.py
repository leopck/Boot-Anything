#!/usr/bin/env python3
"""Draw docs/images/social.png, the picture that sites show for a shared link to Boot-Anything.

Usage: python3 demo/social.py    (needs Pillow: python3 -m pip install Pillow)

1280x640, with the website's colours and typeface (ipxe/assets.py) and two real screenshots from
docs/images: the stick's home menu in front of the web browser that it starts. The text stays
readable when the picture is shown 400 pixels wide.
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "ipxe"))
import assets  # noqa: E402  ipxe/assets.py; ipxe/ is not a package

IMAGES = ROOT / "docs" / "images"
OUTPUT = IMAGES / "social.png"
SIZE = (1280, 640)
MARGIN = 72
TEXT_WIDTH = 520
NAME = "Boot-Anything"
SUMMARY = "One USB stick turns any PC into a web browser in seconds. Or start a whole room from your network."
ADDRESS = "github.com/leopck/Boot-Anything"
SHOT_WIDTH = 540
CORNER = 14
SHADOW_BLUR = 24
# The browser behind, and the stick's home menu in front of it, by their top-left corners.
SHOTS = (("browser.png", (700, 56)), ("home.png", (640, 262)))


def rgb(name: str) -> tuple[int, int, int]:
    value = assets.PALETTE[name]
    return (value >> 16, (value >> 8) & 0xFF, value & 0xFF)


def wrap(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, width: int) -> list[str]:
    lines: list[str] = []
    for word in text.split():
        if lines and draw.textlength(f"{lines[-1]} {word}", font=font) <= width:
            lines[-1] = f"{lines[-1]} {word}"
        else:
            lines.append(word)
    return lines


def framed(path: Path) -> Image.Image:
    """A screenshot with rounded corners and a thin edge, as the website draws panels."""
    shot = Image.open(path).convert("RGB")
    shot = shot.resize((SHOT_WIDTH, round(shot.height * SHOT_WIDTH / shot.width)), Image.LANCZOS)
    mask = Image.new("L", shot.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, shot.width - 1, shot.height - 1), CORNER, fill=255)
    edge = ImageDraw.Draw(shot)
    edge.rounded_rectangle((0, 0, shot.width - 1, shot.height - 1), CORNER, outline=rgb("line"), width=2)
    shot.putalpha(mask)
    return shot


def paste_with_shadow(canvas: Image.Image, shot: Image.Image, corner: tuple[int, int]) -> None:
    shadow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    shadow.paste((0, 0, 0, 170), (corner[0] + 6, corner[1] + 14), shot.getchannel("A"))
    canvas.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(SHADOW_BLUR)))
    canvas.alpha_composite(shot, corner)


def draw_text(canvas: Image.Image) -> None:
    draw = ImageDraw.Draw(canvas)
    name = assets.load_font("Figtree.ttf", 80, 700)
    summary = assets.load_font("Figtree.ttf", 42, 500)
    address = assets.load_font("Figtree.ttf", 28, 500)
    draw.text((MARGIN, 120), NAME, font=name, fill=rgb("accent"))
    y = 248
    for line in wrap(draw, SUMMARY, summary, TEXT_WIDTH):
        draw.text((MARGIN, y), line, font=summary, fill=rgb("text"))
        y += 56
    draw.text((MARGIN, SIZE[1] - MARGIN - 28), ADDRESS, font=address, fill=rgb("muted"))


def main() -> None:
    canvas = Image.new("RGBA", SIZE, rgb("background") + (255,))
    for name, corner in SHOTS:
        paste_with_shadow(canvas, framed(IMAGES / name), corner)
    draw_text(canvas)
    canvas.convert("RGB").save(OUTPUT, optimize=True)
    print(f"Wrote {OUTPUT.relative_to(ROOT)}, {OUTPUT.stat().st_size // 1000} kB")


if __name__ == "__main__":
    main()
