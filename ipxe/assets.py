#!/usr/bin/env python3
"""Render the fonts and icons of the graphical menu into C arrays, and the plain background picture.

Usage: assets.py MENU_HEADER CONSOLE_HEADER BACKGROUND_PNG [WEB_ICON_FOLDER]

Every pixel becomes one byte of coverage (0 = background, 255 = text colour), which is what lets
iPXE draw smooth edges instead of its usual one-bit glyphs. Fonts and icons are drawn once for each
screen scale and compressed; the menu unpacks the one scale it needs.

The palette and the pairs of colours that text uses are here too, so that a test can check that all
text stays readable.
"""

from __future__ import annotations

import io
import subprocess
import sys
import zlib
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).parent
PRINTABLE = range(0x20, 0x7F)
# Menu glyphs are drawn this much larger and then shrunk, which avoids snapping to whole pixels.
ENLARGEMENT = 8

# The same colours as bootanything/web/style.css.
PALETTE = {
    "background": 0x0E1214,
    "panel": 0x151B1E,
    "raised": 0x1B2226,
    "selected": 0x222B2F,
    "line": 0x2A3438,
    "control": 0x3A474D,
    "text": 0xECE9E2,
    "muted": 0xA3AEB2,
    "accent": 0xF2A65A,
    "good": 0x8FCF9F,
    "bad": 0xF28B82,
}
# Every combination of text colour and the surface behind it that the menu draws.
TEXT_ON_SURFACE = [
    (text, surface)
    for text in ("text", "muted", "accent", "bad", "good")
    for surface in ("background", "panel", "raised", "selected")
] + [("background", "accent")]
MINIMUM_CONTRAST = 4.5

# Screen scales in quarters: 4 for 1024x768, 6 for 1920x1080, 8 for 2560x1600 and larger.
SCALES = (4, 6, 8)


@dataclass(frozen=True)
class MenuFont:
    size: int
    """Pixels per em at scale 4."""
    weight: int
    phases: int
    """Horizontal positions per pixel at which glyphs are stored at scale 4. Small text needs
    quarter pixels, or its letter spacing looks uneven; larger scales need half as many."""

    def scaled_phases(self, scale: int) -> int:
        return self.phases if scale == 4 else max(1, self.phases // 2)


# The order is the order of enum gui_font_id in the header.
MENU_FONTS = {
    "title": MenuFont(38, 600, 1),
    "heading": MenuFont(26, 600, 2),
    "item": MenuFont(20, 500, 4),
    "body": MenuFont(18, 400, 4),
    "small": MenuFont(15, 500, 4),
}


@dataclass(frozen=True)
class ConsoleFont:
    """JetBrains Mono for text after the menu: every glyph fills one cell."""

    width: int
    height: int
    baseline: int

    @property
    def size(self) -> float:
        return self.width / 0.6  # JetBrains Mono advances 0.6 em per character.


# One per screen scale; iPXE picks one by the screen's height, like the menu.
CONSOLE_FONTS = (ConsoleFont(10, 24, 17), ConsoleFont(15, 36, 26), ConsoleFont(20, 48, 34))
CONSOLE_WEIGHTS = (400, 700)

# Icon sizes at scale 4: in list rows, and large in the panel.
ICON_SIZES = {"row": 24, "hero": 72}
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
# An item in bootanything/menu.ipxe.in named "chip_memtest" gets the icon "chip".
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
    "desktop": '<rect x="2.500" y="3.500" width="19" height="13.500" rx="2"/><path d="M8.500 21h7M12 17v4"/>'
    '<path d="M8.300 7.200h7.400v6.600H8.300zM12 7.200v6.600M8.300 10.500h7.400"/>',
    "gamepad": '<path d="M7.600 6.800h8.800a4.300 4.300 0 0 1 4.200 3.500l1 5.400a2.500 2.500 0 0 1-4.400 2L15.300 15.600H8.700l-1.900 2.100a2.500 2.500 0 0 1-4.400-2l1-5.400a4.300 4.300 0 0 1 4.200-3.500z"/>'
    '<path d="M8 9.600v3.400M6.300 11.300h3.400M15.300 10.300v.1M17.300 12.300v.1"/>',
    "car": '<path d="M5.100 16.500H3.600a.6.6 0 0 1-.6-.6v-2.100a1.600 1.600 0 0 1 1.200-1.500l3.900-1L11.600 9a3 3 0 0 1 1.700-.5h2.300a2.400 2.400 0 0 1 1.800.8l2 2.200 1.700.4a1.600 1.600 0 0 1 1.200 1.500v2.500a.6.6 0 0 1-.6.6h-1.200M8.900 16.500h6.200"/>'
    '<path d="M2.800 9.300h3.400M4.500 9.300v2.600"/><circle cx="7" cy="16.500" r="1.900"/><circle cx="17" cy="16.500" r="1.900"/>',
    "cafe": '<path d="M4.500 9.500h12v4.800a5.200 5.200 0 0 1-5.200 5.200H9.700a5.200 5.200 0 0 1-5.200-5.200z"/>'
    '<path d="M16.500 11h1.200a2.400 2.400 0 0 1 0 4.800h-1.500M8.200 3.500c-.8.900-.8 2 0 3M12.200 3.500c-.8.900-.8 2 0 3"/>',
    "shop": '<path d="M4.500 11v9h15v-9M10 20v-5h4v5"/>'
    '<path d="M5 4h14l2 5.300a2.700 2.700 0 0 1-5 .900 2.800 2.800 0 0 1-4 0 2.800 2.800 0 0 1-4 0 2.700 2.700 0 0 1-5-.900z"/>',
    "handheld": '<rect x="5.500" y="2.500" width="13" height="19" rx="2.200"/><rect x="8" y="5" width="8" height="6.500" rx="1"/>'
    '<path d="M9.500 14.300v3M8 15.800h3M15.200 15v.1M13.800 17v.1"/>',
    "alarm": '<circle cx="12" cy="13" r="7.500"/><path d="M12 9.300V13l2.500 1.800M3.800 6.300l3.400-3M20.200 6.300l-3.400-3M7.200 19.300l-1.600 1.900M16.800 19.300l1.600 1.900"/>',
    "usb": '<path d="M9 9.500h6a1 1 0 0 1 1 1v8.300a2.700 2.700 0 0 1-2.700 2.700h-2.600A2.700 2.700 0 0 1 8 18.800v-8.300a1 1 0 0 1 1-1z"/>'
    '<path d="M9.500 9.500V3h5v6.500M11 5.800v.1M13 5.800v.1"/>',
    "wifi": '<path d="M2.800 9.200a13.300 13.300 0 0 1 18.400 0M5.900 12.400a8.900 8.900 0 0 1 12.200 0M9 15.600a4.400 4.400 0 0 1 6 0M12 19.200v.1"/>',
    "shield": '<path d="M12 2.800l7.500 2.900v5.600c0 4.500-3.100 8.200-7.500 9.900-4.400-1.700-7.500-5.400-7.500-9.900V5.700z"/>'
    '<path d="M8.800 12.100l2.200 2.200 4.200-4.300"/>',
    "wand": '<path d="M4 20l10.500-10.500M12.800 7.800l3.400 3.400"/>'
    '<path d="M18 2.800v3.400M16.300 4.500h3.400M19.800 10.500v2.400M18.600 11.700H21M9.500 3v2.400M8.300 4.200h2.400"/>',
    "memory": '<rect x="2.500" y="6.500" width="19" height="9.500" rx="1.500"/>'
    '<path d="M6.500 9.800v3M10 9.800v3M14 9.800v3M17.500 9.800v3M5 16v2.800M9 16v2.800M15 16v2.800M19 16v2.800"/>',
    "network": '<rect x="9" y="3" width="6" height="5" rx="1.200"/><rect x="3" y="16" width="6" height="5" rx="1.200"/>'
    '<rect x="15" y="16" width="6" height="5" rx="1.200"/><path d="M12 8v4M6 16v-2a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v2"/>',
    "info": '<circle cx="12" cy="12" r="9"/><path d="M12 11v5.500M12 7.800v.1"/>',
    "alert": '<path d="M10.300 4.300L2.900 17.200a2 2 0 0 0 1.700 3h14.800a2 2 0 0 0 1.700-3L13.700 4.300a2 2 0 0 0-3.400 0z"/><path d="M12 9.500v4M12 17v.1"/>',
    "download": '<path d="M12 3.500v11M7.500 10l4.500 4.500l4.500-4.500M4 16.500v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"/>',
    # Key hints in the status line, drawn by menu_gui.c itself.
    "leftright": '<path d="M10 12H2.500M5.500 9l-3 3l3 3M14 12h7.500M18.500 9l3 3l-3 3"/>',
    "updown": '<path d="M8 17V7M5 10l3-3l3 3M16 7v10M13 14l3 3l3-3"/>',
}
# Only menu_gui.c draws these, so the website has no use for them.
KEY_ICONS = ("leftright", "updown")
# The page that text continues on after a choice: loading, or something went wrong.
PAGE_ICONS = ("download", "alert")


def contrast_ratio(foreground: int, background: int) -> float:
    """WCAG 2 contrast between two colours given as 0xRRGGBB."""

    def luminance(colour: int) -> float:
        channels = [((colour >> shift) & 0xFF) / 255 for shift in (16, 8, 0)]
        linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    lighter, darker = sorted((luminance(foreground), luminance(background)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def scaled(size: int, scale: int) -> int:
    return (size * scale + 2) // 4


def line_icon(shapes: str, size: int) -> str:
    """Strokes stay about 1.7 pixels wide at list size and get relatively thinner when larger."""
    return ICON_TEMPLATE.format(shapes=shapes, stroke=1.7 if size <= 24 else 1.3)


def icon_svg(name: str, size: int) -> str:
    if name in LOGO_COLOURS:
        return (HERE / "icons" / f"{name}.svg").read_text()
    return line_icon(ICONS[name], size)


def c_bytes(name: str, data: bytes) -> str:
    rows = (data[i : i + 24] for i in range(0, len(data), 24))
    body = "\n".join("\t" + ",".join(map(str, row)) + "," for row in rows)
    return f"static const uint8_t {name}[] = {{\n{body}\n}};\n"


def load_font(filename: str, size: float, weight: int):
    from PIL import ImageFont

    font = ImageFont.truetype(HERE / "fonts" / filename, size)
    font.set_variation_by_axes([weight])
    return font


def draw_glyph(enlarged_font, size: int, character: str, shift: int):
    """Draw one character, `shift` enlarged pixels right of the pen, and shrink it to `size`.

    Returns the image with its left and top offsets from the pen position.
    """
    from PIL import Image, ImageDraw

    margin = 8
    side = 2 * (margin + size)
    baseline = margin + size
    enlarged = Image.new("L", (side * ENLARGEMENT, side * ENLARGEMENT))
    pen = (margin * ENLARGEMENT + shift, baseline * ENLARGEMENT)
    ImageDraw.Draw(enlarged).text(pen, character, font=enlarged_font, fill=255, anchor="ls")
    image = enlarged.reduce(ENLARGEMENT)
    box = image.getbbox() or (margin, baseline, margin, baseline)
    return image.crop(box), box[0] - margin, box[1] - baseline


def menu_font(name: str, font: MenuFont, scale: int, coverage: bytearray) -> tuple[str, str]:
    """Add the font's coverage to `coverage`; return its glyph table and its entry in the pack."""
    size = scaled(font.size, scale)
    phases = font.scaled_phases(scale)
    enlarged_font = load_font("Figtree.ttf", size * ENLARGEMENT, font.weight)
    glyphs = []
    for character in map(chr, PRINTABLE):
        advance = round(enlarged_font.getlength(character) * 64 / ENLARGEMENT)
        for phase in range(phases):
            image, left, top = draw_glyph(enlarged_font, size, character, phase * ENLARGEMENT // phases)
            glyphs.append(f"\t{{ {len(coverage)}, {left}, {top}, {image.width}, {image.height}, {advance} }},")
            coverage += image.tobytes()
    ascent, descent = enlarged_font.getmetrics()
    rows = "\n".join(glyphs)
    table = f"glyphs_{name}_{scale}"
    return (
        f"static const struct gui_glyph {table}[] = {{\n{rows}\n}};\n",
        f"{{ {table}, {phases}, {size}, {round(ascent / ENLARGEMENT)}, {round(descent / ENLARGEMENT)} }}",
    )


def svg_coverage(svg: str, size: int) -> bytes:
    from PIL import Image

    png = subprocess.run(
        ["rsvg-convert", "--width", str(size), "--height", str(size)],
        input=svg.encode(), capture_output=True, check=True,
    ).stdout
    return Image.open(io.BytesIO(png)).convert("RGBA").getchannel("A").tobytes()


def icon_names() -> list[str]:
    return [*ICONS, *LOGO_COLOURS]


def pack(scale: int) -> str:
    """Everything that one scale needs, compressed into one array."""
    coverage = bytearray()
    tables = []
    fonts = []
    for name, font in MENU_FONTS.items():
        table, entry = menu_font(name, font, scale, coverage)
        tables.append(table)
        fonts.append(entry)
    icons = []
    for name in icon_names():
        for kind, size in ICON_SIZES.items():
            if kind == "hero" and name in KEY_ICONS:
                icons.append("ICON_MISSING")
                continue
            icons.append(str(len(coverage)))
            coverage += svg_coverage(icon_svg(name, scaled(size, scale)), scaled(size, scale))
    data = f"pack_{scale}_data"
    return "".join(tables) + c_bytes(data, zlib.compress(bytes(coverage), 9)) + (
        f"static const struct gui_font pack_{scale}_fonts[] = {{\n\t" + ",\n\t".join(fonts) + "\n};\n"
        f"static const uint32_t pack_{scale}_icons[] = {{ {', '.join(icons)} }};\n"
        f"static const struct gui_pack pack_{scale} = {{\n"
        f"\t{scale}, {data}, sizeof ( {data} ), {len(coverage)}, pack_{scale}_fonts,\n"
        f"\t{scaled(ICON_SIZES['row'], scale)}, {scaled(ICON_SIZES['hero'], scale)}, pack_{scale}_icons\n}};\n"
    )


def icon_table() -> str:
    colours = dict.fromkeys(ICONS, 0) | LOGO_COLOURS
    rows = "\n".join(f'\t{{ "{name}", {colour:#08x} }},' for name, colour in colours.items())
    return f"static const struct gui_icon icons[] = {{\n{rows}\n}};\n"


def menu_header() -> str:
    palette = "".join(f"#define COLOUR_{name.upper()} {rgb:#08x}\n" for name, rgb in PALETTE.items())
    font_ids = ", ".join(f"FONT_{name.upper()}" for name in MENU_FONTS)
    return (
        "/* Generated by assets.py. */\n"
        + palette
        + f"enum gui_font_id {{ {font_ids} }};\n"
        + "enum gui_icon_kind { " + ", ".join(f"ICON_{kind.upper()}" for kind in ICON_SIZES) + ", ICON_KINDS };\n"
        + "".join(pack(scale) for scale in SCALES)
        + "static const struct gui_pack *packs[] = { "
        + ", ".join(f"&pack_{scale}" for scale in SCALES)
        + " };\n"
        + icon_table()
    )


def console_font(font: ConsoleFont) -> bytes:
    from PIL import Image, ImageDraw

    coverage = bytearray()
    for weight in CONSOLE_WEIGHTS:
        face = load_font("JetBrainsMono.ttf", font.size, weight)
        for code in PRINTABLE:
            cell = Image.new("L", (font.width, font.height))
            ImageDraw.Draw(cell).text((0, font.baseline), chr(code), font=face, fill=255, anchor="ls")
            coverage += cell.tobytes()
    return bytes(coverage)


def console_header() -> str:
    arrays = []
    entries = []
    for index, font in enumerate(CONSOLE_FONTS):
        name = f"console_font_{index}"
        arrays.append(c_bytes(name, zlib.compress(console_font(font), 9)))
        entries.append(f"\t{{ {font.width}, {font.height}, {name}, sizeof ( {name} ) }},")
    return (
        "/* Generated by assets.py. */\n"
        + "".join(arrays)
        + "static const struct efifb_packed_font efifb_fonts[] = {\n" + "\n".join(entries) + "\n};\n"
    )


def background_png(path: Path) -> None:
    from PIL import Image

    rgb = tuple(PALETTE["background"].to_bytes(3, "big"))
    Image.new("RGB", (1024, 768), rgb).save(path, optimize=True)


def write_web_icons(folder: Path) -> None:
    """The website shows the same icons as the menu, coloured by CSS masks."""
    for name in ICONS:
        if name in KEY_ICONS or name in PAGE_ICONS:
            continue
        (folder / f"{name}.svg").write_text(line_icon(ICONS[name], ICON_SIZES["row"]) + "\n")
    for name in LOGO_COLOURS:
        (folder / f"{name}.svg").write_bytes((HERE / "icons" / f"{name}.svg").read_bytes())


def main(header: Path, console: Path, background: Path, web_icons: Path | None) -> None:
    header.write_text(menu_header())
    console.write_text(console_header())
    background_png(background)
    if web_icons:
        write_web_icons(web_icons)


if __name__ == "__main__":
    if len(sys.argv) not in (4, 5):
        sys.exit("usage: assets.py MENU_HEADER CONSOLE_HEADER BACKGROUND_PNG [WEB_ICON_FOLDER]")
    paths = [Path(argument) for argument in sys.argv[1:]]
    main(paths[0], paths[1], paths[2], paths[3] if len(paths) == 4 else None)
