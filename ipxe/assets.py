#!/usr/bin/env python3
"""Render the fonts and icons into C arrays, and the plain background that text screens use.

Usage: assets.py OUTPUT_HEADER OUTPUT_BACKGROUND_PNG

Every pixel becomes one byte of coverage (0 = background, 255 = text colour), which is what
lets iPXE draw smooth edges instead of its usual one-bit glyphs.
"""

import io
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).parent
BACKGROUND = 0x0E1214
CANVAS_SIZE = (1024, 768)
PRINTABLE = range(0x20, 0x7F)
# Menu glyphs are drawn this much larger and then shrunk, which avoids snapping to whole pixels.
ENLARGEMENT = 8

# Menu fonts: name -> (size in pixels, weight, horizontal positions per pixel).
# Small text is stored at quarter-pixel positions, or its letter spacing looks uneven.
MENU_FONTS = {
    "title": (38, 600, 1),
    "heading": (25, 600, 4),
    "item": (20, 500, 4),
    "body": (18, 400, 4),
    "small": (15, 500, 4),
}

# Console font, used while files load: every glyph fills one cell of this size.
CELL_WIDTH, CELL_HEIGHT = 10, 24
CELL_BASELINE = 17
CELL_FONT_SIZE = CELL_WIDTH / 0.6  # JetBrains Mono advances 0.6 em per character.
CELL_WEIGHTS = (400, 700)

ICON_SIZES = {"row": 24, "panel": 56}
# Logos in icons/ (from Simple Icons, CC0), with colours lightened where needed on a dark page.
LOGO_COLOURS = {
    "ubuntu": 0xF0703F,
    "debian": 0xE5537A,
    "fedora": 0x62AEE6,
    "arch": 0x2FA8E8,
    "alpine": 0x5B9BD0,
    "opensuse": 0x82C832,
}
ICON_TEMPLATE = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#fff" '
    'stroke-width="{stroke}" stroke-linecap="round" stroke-linejoin="round">{shapes}</svg>'
)
MONITOR = '<rect x="3" y="4" width="18" height="12.500" rx="2"/><path d="M9 20.500h6M12 16.500v4"/>'
POWER = '<path d="M12 3v8.500M7.300 6.200a7.800 7.800 0 1 0 9.400 0"/>'
# An item in bootdeck/menu.ipxe.in named "chip_memtest" gets the icon "chip".
ICONS = {
    "lifebuoy": '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="3.700"/>'
    '<path d="M5.700 5.700l3.700 3.700M18.300 5.700l-3.700 3.700M5.700 18.300l3.700-3.700M18.300 18.300l-3.700-3.700"/>',
    "chip": '<rect x="6" y="6" width="12" height="12" rx="2"/><rect x="10" y="10" width="4" height="4" rx=".6"/>'
    '<path d="M9.500 2.800V6M14.500 2.800V6M9.500 18v3.200M14.500 18v3.200M2.800 9.500H6M2.800 14.500H6M18 9.500h3.200M18 14.500h3.200"/>',
    "partitions": '<rect x="3" y="6" width="18" height="12" rx="2.200"/><path d="M10 6v12M15.500 6v12"/>',
    "copy": '<rect x="8.500" y="8.500" width="12" height="12" rx="2.200"/><path d="M15.500 5.700A2.200 2.200 0 0 0 13.300 3.500H5.700A2.200 2.200 0 0 0 3.500 5.700v7.600a2.200 2.200 0 0 0 2.200 2.200"/>',
    "question": '<circle cx="12" cy="12" r="9"/><path d="M9.400 9.500a2.700 2.700 0 1 1 3.900 2.400c-.9.500-1.300 1-1.300 1.900M12 16.800v.1"/>',
    "globe": '<circle cx="12" cy="12" r="9"/><ellipse cx="12" cy="12" rx="3.900" ry="9"/><path d="M3.500 9.200h17M3.500 14.800h17"/>',
    "disk": '<ellipse cx="12" cy="6" rx="8" ry="2.900"/><path d="M4 6v12c0 1.600 3.600 2.900 8 2.900s8-1.300 8-2.900V6M4 12c0 1.600 3.600 2.900 8 2.900s8-1.300 8-2.900"/>',
    "power": POWER,
    "sliders": '<path d="M4 7.500h8.500M17.500 7.500H20M4 16.500h2.500M11.500 16.500H20"/><circle cx="15" cy="7.500" r="2.500"/><circle cx="9" cy="16.500" r="2.500"/>',
    "restart": '<path d="M19.800 12a7.800 7.800 0 1 1-2.300-5.500L20 9M20 4.200V9h-4.800"/>',
    "shell": '<rect x="3" y="4.500" width="18" height="15" rx="2.200"/><path d="M7.300 9.300l2.900 2.700l-2.900 2.700M12.700 15h4"/>',
    "back": '<path d="M19.500 12h-15M10.500 6l-6 6l6 6"/>',
    "monitor": MONITOR,
    "window": '<rect x="3.500" y="3.500" width="17" height="17" rx="2"/><path d="M12 3.500v17M3.500 12h17"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 6.800V12l3.400 2.200"/>',
    "bolt": '<path d="M13.200 2.800L5 13.700h6.200l-.9 7.500L18.800 10h-6.400z"/>',
    # Key hints in the status line, drawn by menu_gui.c itself.
    "leftright": '<path d="M10 12H2.500M5.500 9l-3 3l3 3M14 12h7.500M18.500 9l3 3l-3 3"/>',
    "updown": '<path d="M8 17V7M5 10l3-3l3 3M16 7v10M13 14l3 3l3-3"/>',
}


def load_font(filename: str, size: float, weight: int) -> ImageFont.FreeTypeFont:
    font = ImageFont.truetype(HERE / "fonts" / filename, size)
    font.set_variation_by_axes([weight])
    return font


def c_bytes(name: str, data: bytes) -> str:
    rows = (data[i : i + 24] for i in range(0, len(data), 24))
    body = "\n".join("\t" + ",".join(map(str, row)) + "," for row in rows)
    return f"static const uint8_t {name}[] = {{\n{body}\n}};\n"


def draw_glyph(
    enlarged_font: ImageFont.FreeTypeFont, size: int, character: str, shift: int
) -> tuple[Image.Image, int, int]:
    """Draw one character, `shift` enlarged pixels right of the pen, and shrink it to `size`.

    Returns the image with its left and top offsets from the pen position.
    """
    margin = 8
    side = 2 * (margin + size)
    baseline = margin + size
    enlarged = Image.new("L", (side * ENLARGEMENT, side * ENLARGEMENT))
    pen = (margin * ENLARGEMENT + shift, baseline * ENLARGEMENT)
    ImageDraw.Draw(enlarged).text(pen, character, font=enlarged_font, fill=255, anchor="ls")
    image = enlarged.reduce(ENLARGEMENT)
    box = image.getbbox() or (margin, baseline, margin, baseline)
    return image.crop(box), box[0] - margin, box[1] - baseline


def menu_font(name: str, size: int, weight: int, phases: int) -> str:
    enlarged_font = load_font("Figtree.ttf", size * ENLARGEMENT, weight)
    coverage = bytearray()
    glyphs = []
    for character in map(chr, PRINTABLE):
        advance = round(enlarged_font.getlength(character) * 64 / ENLARGEMENT)
        for phase in range(phases):
            image, left, top = draw_glyph(enlarged_font, size, character, phase * ENLARGEMENT // phases)
            glyphs.append(f"\t{{ {len(coverage)}, {left}, {top}, {image.width}, {image.height}, {advance} }},")
            coverage += image.tobytes()
    glyph_rows = "\n".join(glyphs)
    return (
        c_bytes(f"{name}_coverage", bytes(coverage))
        + f"static const struct gui_glyph {name}_glyphs[] = {{\n{glyph_rows}\n}};\n"
        + f"static const struct gui_font font_{name} = {{ {name}_glyphs, {name}_coverage, {phases} }};\n"
    )


def console_font() -> str:
    coverage = bytearray()
    for weight in CELL_WEIGHTS:
        font = load_font("JetBrainsMono.ttf", CELL_FONT_SIZE, weight)
        for code in PRINTABLE:
            cell = Image.new("L", (CELL_WIDTH, CELL_HEIGHT))
            ImageDraw.Draw(cell).text((0, CELL_BASELINE), chr(code), font=font, fill=255, anchor="ls")
            coverage += cell.tobytes()
    return (
        f"#define CONSOLE_CELL_WIDTH {CELL_WIDTH}\n#define CONSOLE_CELL_HEIGHT {CELL_HEIGHT}\n"
        + c_bytes("console_coverage", bytes(coverage))
    )


def line_icon(shapes: str, size: int) -> str:
    return ICON_TEMPLATE.format(shapes=shapes, stroke=1.7 if size == ICON_SIZES["row"] else 1.3)


def svg_coverage(svg: str, size: int) -> bytes:
    png = subprocess.run(
        ["rsvg-convert", "--width", str(size), "--height", str(size)],
        input=svg.encode(), capture_output=True, check=True,
    ).stdout
    return Image.open(io.BytesIO(png)).convert("RGBA").getchannel("A").tobytes()


def icons() -> str:
    arrays = [
        c_bytes(f"icon_{name}_{kind}", svg_coverage(line_icon(shapes, size), size))
        for name, shapes in ICONS.items()
        for kind, size in ICON_SIZES.items()
    ] + [
        c_bytes(f"icon_{name}_{kind}", svg_coverage((HERE / "icons" / f"{name}.svg").read_text(), size))
        for name in LOGO_COLOURS
        for kind, size in ICON_SIZES.items()
    ]
    colours = dict.fromkeys(ICONS, 0) | LOGO_COLOURS
    table = "\n".join(
        f'\t{{ "{name}", icon_{name}_row, icon_{name}_panel, {colour:#08x} }},'
        for name, colour in colours.items()
    )
    sizes = "".join(f"#define ICON_{kind.upper()} {size}\n" for kind, size in ICON_SIZES.items())
    return sizes + "".join(arrays) + f"static const struct gui_icon icons[] = {{\n{table}\n}};\n"


def main(header: Path, console_header: Path, background: Path) -> None:
    generated = "/* Generated by assets.py. */\n"
    menu = "".join(menu_font(name, *settings) for name, settings in MENU_FONTS.items())
    header.write_text(f"{generated}#define GUI_BACKGROUND {BACKGROUND:#08x}\n{menu}{icons()}")
    console_header.write_text(generated + console_font())
    rgb = tuple(BACKGROUND.to_bytes(3, "big"))
    Image.new("RGB", CANVAS_SIZE, rgb).save(background, optimize=True)


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit("usage: assets.py MENU_HEADER CONSOLE_HEADER BACKGROUND_PNG")
    main(*map(Path, sys.argv[1:]))
