#!/usr/bin/env python3
"""

from __future__ import annotationsDraw the racing game's cars and roadside props into art.c, next to this script.

Usage: art.py [PREVIEW_PNG]

Everything here is original, drawn as SVG shapes. It needs rsvg-convert and Pillow, like
ipxe/assets.py. PREVIEW_PNG, if given, receives all sprites side by side for a quick look.
"""

import random
import sys
from pathlib import Path

from PIL import Image, ImageFilter

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "common"))
from sprites import render_svg, write_source, write_text  # noqa: E402

# Car body colours: the player's, then the three rivals'.
CAR_COLOURS = {
    "player": ("#ff8a4c", "#e2552a", "#8e2a14"),
    "teal": ("#5fe0cf", "#1fa496", "#0d5a52"),
    "violet": ("#b89cff", "#7a52d6", "#3d2585"),
    "yellow": ("#ffe48a", "#f0b92e", "#8a5f0c"),
}


def gradient(name: str, stops: list[tuple[float, str]], x2: int = 0, y2: int = 1, opacity: list[float] | None = None) -> str:
    parts = "".join(
        f'<stop offset="{offset}" stop-color="{colour}" stop-opacity="{(opacity or [1] * len(stops))[i]}"/>'
        for i, (offset, colour) in enumerate(stops)
    )
    return f'<linearGradient id="{name}" x1="0" y1="0" x2="{x2}" y2="{y2}">{parts}</linearGradient>'


def radial(name: str, stops: list[tuple[float, str, float]]) -> str:
    parts = "".join(f'<stop offset="{o}" stop-color="{c}" stop-opacity="{a}"/>' for o, c, a in stops)
    return f'<radialGradient id="{name}">{parts}</radialGradient>'


def car(colours: tuple[str, str, str], lean: float) -> str:
    """A sports coupe seen from behind, in a 200 x 110 box; `lean` turns it for steering."""
    light, base, dark = colours
    return (
        "<defs>"
        + gradient("body", [(0, light), (0.45, base), (1, dark)])
        + gradient("glass", [(0, "#3a5266"), (0.5, "#16212b"), (1, "#0a0f14")])
        + gradient("lamp", [(0, "#ff8a7a"), (0.5, "#ff2d2d"), (1, "#9e0f18")])
        + "</defs>"
        + '<ellipse cx="100" cy="103" rx="98" ry="7" fill="#000" fill-opacity=".45"/>'
        + f'<g transform="rotate({lean} 100 100) translate({lean * 1.5} 0)">'
        + '<rect x="12" y="66" width="34" height="38" rx="6" fill="#121212"/>'
        + '<rect x="154" y="66" width="34" height="38" rx="6" fill="#121212"/>'
        + '<rect x="16" y="70" width="6" height="30" rx="3" fill="#2c2c2c"/>'
        + '<rect x="178" y="70" width="6" height="30" rx="3" fill="#2c2c2c"/>'
        + f'<path d="M8 62 C8 46 18 39 32 37 L168 37 C182 39 192 46 192 62 L192 82 C192 89 187 93 180 93 '
        f'L20 93 C13 93 8 89 8 82 Z" fill="url(#body)" stroke="{dark}" stroke-width="1.5"/>'
        + f'<path d="M42 39 L58 13 C60 9 64 7 70 7 L130 7 C136 7 140 9 142 13 L158 39 Z" fill="{base}"/>'
        + '<path d="M53 37 L66 15 L134 15 L147 37 Z" fill="url(#glass)"/>'
        + '<path d="M70 17 L80 17 L66 35 L58 35 Z" fill="#fff" fill-opacity=".12"/>'
        + f'<rect x="12" y="30" width="176" height="7" rx="3" fill="{dark}"/>'
        + f'<rect x="36" y="36" width="6" height="6" fill="{dark}"/><rect x="158" y="36" width="6" height="6" fill="{dark}"/>'
        + '<rect x="16" y="48" width="168" height="13" rx="5" fill="#1b0b0d"/>'
        + '<rect x="19" y="50" width="46" height="9" rx="3" fill="url(#lamp)"/>'
        + '<rect x="135" y="50" width="46" height="9" rx="3" fill="url(#lamp)"/>'
        + '<rect x="70" y="53" width="60" height="3" rx="1.5" fill="#ff5a4a" fill-opacity=".7"/>'
        + '<rect x="84" y="67" width="32" height="12" rx="2" fill="#ece9e2"/>'
        + '<rect x="89" y="71" width="22" height="4" rx="1" fill="#55606a"/>'
        + '<path d="M14 46 C40 41 160 41 186 46" stroke="#fff" stroke-opacity=".35" stroke-width="2" fill="none"/>'
        + '<rect x="26" y="84" width="148" height="6" rx="3" fill="#000" fill-opacity=".35"/>'
        + '<circle cx="48" cy="90" r="4" fill="#3a3a3a"/><circle cx="152" cy="90" r="4" fill="#3a3a3a"/>'
        + "</g>"
    )


def scaled(width: int, height: int, design_width: float, design_height: float, body: str) -> Image.Image:
    return render_svg(
        width, height,
        f'<g transform="scale({width / design_width} {height / design_height})">{body}</g>',
    )


def palm() -> Image.Image:
    leaves = []
    for angle, length, droop in ((-160, 78, 30), (-130, 84, 26), (-95, 70, 14), (-60, 82, 22),
                                 (-25, 86, 30), (5, 74, 34), (175, 70, 34), (-200, 60, 28)):
        leaves.append(
            f'<g transform="translate(96 66) rotate({angle})">'
            f'<path d="M0 0 Q{length * 0.5} {-droop} {length} {droop * 0.6} Q{length * 0.45} {-droop * 0.35} 0 6 Z" '
            'fill="url(#leaf)" stroke="#1d5a26" stroke-width="1"/>'
            f'<path d="M2 2 Q{length * 0.5} {-droop * 0.7} {length * 0.95} {droop * 0.5}" stroke="#d9f2a0" '
            'stroke-opacity=".45" stroke-width="1.2" fill="none"/></g>'
        )
    return scaled(
        160, 256, 160, 256,
        "<defs>" + gradient("leaf", [(0, "#8fd45a"), (1, "#2f8a3a")])
        + gradient("trunk", [(0, "#a7764a"), (1, "#6b4527")], x2=1, y2=0) + "</defs>"
        + '<ellipse cx="74" cy="250" rx="26" ry="5" fill="#000" fill-opacity=".3"/>'
        + '<path d="M66 252 C70 190 76 130 92 70 L101 72 C88 130 84 190 82 252 Z" fill="url(#trunk)"/>'
        + "".join(
            f'<path d="M{68 + i * 0.12} {240 - i * 11} q8 -3 15 0" stroke="#5a3a20" stroke-width="1.6" fill="none"/>'
            for i in range(16)
        )
        + "".join(leaves)
        + '<circle cx="92" cy="74" r="6" fill="#6b4a2a"/><circle cx="101" cy="76" r="6" fill="#7d5531"/>'
        + '<circle cx="96" cy="80" r="5.5" fill="#5a3c22"/>',
    )


def tree() -> Image.Image:
    blobs = [(96, 70, 52), (60, 98, 42), (132, 100, 44), (96, 118, 48), (72, 60, 34), (124, 62, 34)]
    return scaled(
        192, 224, 192, 224,
        "<defs>" + radial("crown", [(0, "#9ad86a", 1), (0.7, "#4f9e3c", 1), (1, "#2c6b2c", 1)])
        + gradient("bark", [(0, "#8a5a36"), (1, "#5a3a22")], x2=1, y2=0) + "</defs>"
        + '<ellipse cx="96" cy="216" rx="46" ry="7" fill="#000" fill-opacity=".3"/>'
        + '<path d="M86 216 L90 130 L102 130 L106 216 Z" fill="url(#bark)"/>'
        + '<path d="M94 160 L74 132 M98 150 L118 128" stroke="#6b4527" stroke-width="5" stroke-linecap="round"/>'
        + "".join(f'<circle cx="{x}" cy="{y + 6}" r="{r}" fill="#24582a"/>' for x, y, r in blobs)
        + "".join(f'<circle cx="{x}" cy="{y}" r="{r}" fill="url(#crown)"/>' for x, y, r in blobs),
    )


def bush() -> Image.Image:
    blobs = [(34, 40, 22), (64, 32, 28), (96, 40, 24), (50, 48, 18), (82, 50, 18)]
    flowers = [(40, 30), (70, 20), (92, 34), (58, 42), (80, 44), (28, 46), (104, 46)]
    return scaled(
        128, 64, 128, 64,
        "<defs>" + radial("bush", [(0, "#8ed160", 1), (0.8, "#3f8a34", 1), (1, "#2a6428", 1)]) + "</defs>"
        + '<ellipse cx="64" cy="60" rx="54" ry="4" fill="#000" fill-opacity=".3"/>'
        + "".join(f'<circle cx="{x}" cy="{y}" r="{r}" fill="url(#bush)"/>' for x, y, r in blobs)
        + "".join(f'<circle cx="{x}" cy="{y}" r="2.6" fill="#ffd1e8"/>' for x, y in flowers),
    )


def house() -> Image.Image:
    windows = "".join(
        f'<rect x="{x}" y="96" width="34" height="34" rx="3" fill="url(#window)" stroke="#fff" stroke-width="3"/>'
        f'<path d="M{x + 17} 96 V130 M{x} 113 H{x + 34}" stroke="#fff" stroke-width="2"/>'
        for x in (40, 182)
    )
    return scaled(
        256, 192, 256, 192,
        "<defs>" + gradient("wall", [(0, "#fff6e4"), (1, "#e9d6b4")])
        + gradient("roof", [(0, "#e8735a"), (1, "#a8402c")])
        + gradient("window", [(0, "#a8e0ff"), (1, "#4a8fc4")]) + "</defs>"
        + '<ellipse cx="128" cy="186" rx="124" ry="6" fill="#000" fill-opacity=".3"/>'
        + '<rect x="22" y="72" width="212" height="112" fill="url(#wall)"/>'
        + "".join(f'<rect x="22" y="{y}" width="212" height="2" fill="#d9c39c"/>' for y in range(84, 184, 12))
        + '<path d="M8 78 L128 14 L248 78 Z" fill="url(#roof)"/>'
        + '<path d="M8 78 L248 78" stroke="#7a2e20" stroke-width="5"/>'
        + '<circle cx="128" cy="52" r="11" fill="#fff6e4" stroke="#7a2e20" stroke-width="3"/>'
        + windows
        + '<rect x="108" y="116" width="40" height="68" rx="3" fill="#3d7fa8"/>'
        + '<circle cx="140" cy="152" r="3" fill="#f2d14a"/>'
        + '<rect x="100" y="110" width="56" height="6" fill="#7a2e20"/>',
    )


def cactus() -> Image.Image:
    return scaled(
        128, 192, 128, 192,
        "<defs>" + gradient("cactus", [(0, "#8fcf6a"), (0.5, "#4f9a44"), (1, "#2a5e2e")], x2=1, y2=0) + "</defs>"
        + '<ellipse cx="64" cy="188" rx="40" ry="5" fill="#000" fill-opacity=".3"/>'
        + '<path d="M36 112 C18 112 16 100 16 86 L16 56 C16 46 30 46 30 56 L30 92 C30 98 34 98 40 98 Z" fill="url(#cactus)"/>'
        + '<path d="M90 92 C108 92 112 80 112 66 L112 40 C112 30 98 30 98 40 L98 74 C98 80 94 80 88 80 Z" fill="url(#cactus)"/>'
        + '<rect x="44" y="20" width="40" height="170" rx="20" fill="url(#cactus)"/>'
        + "".join(f'<path d="M{x} 30 V186" stroke="#2a5e2e" stroke-width="2" stroke-opacity=".6"/>' for x in (54, 64, 74))
        + "".join(f'<circle cx="{x}" cy="{y}" r="1.4" fill="#f6f0c0"/>' for x, y in
                  ((50, 50), (78, 64), (58, 90), (72, 120), (52, 150), (76, 168), (22, 70), (106, 54))),
    )


def rock() -> Image.Image:
    return scaled(
        192, 128, 192, 128,
        '<ellipse cx="96" cy="122" rx="92" ry="6" fill="#000" fill-opacity=".3"/>'
        + '<path d="M8 122 L22 60 L60 26 L118 18 L160 44 L184 122 Z" fill="#a85a32"/>'
        + '<path d="M22 60 L60 26 L118 18 L96 58 L40 72 Z" fill="#e39a5e"/>'
        + '<path d="M118 18 L160 44 L184 122 L120 122 L96 58 Z" fill="#7e3f24"/>'
        + '<path d="M40 72 L96 58 L120 122 L30 122 Z" fill="#c4703e"/>'
        + '<path d="M50 90 L80 84 M130 70 L150 96" stroke="#6a3420" stroke-width="3" stroke-linecap="round"/>',
    )


def mesa_sign() -> Image.Image:
    image = scaled(
        192, 160, 192, 160,
        '<rect x="40" y="70" width="12" height="90" fill="#6b4527"/><rect x="140" y="70" width="12" height="90" fill="#6b4527"/>'
        + '<rect x="8" y="10" width="176" height="84" rx="8" fill="#f2deb0" stroke="#7a4a2a" stroke-width="6"/>'
        + '<path d="M150 70 L170 52 L150 34 Z" fill="#c4553b"/>',
    )
    write_text(image, (88, 40), "RED CANYON", 22, "#5a3018", 900)
    write_text(image, (88, 68), "NEXT EXIT 6 MI", 15, "#8a4a2a", 700)
    return image


def lamp() -> Image.Image:
    return scaled(
        96, 256, 96, 256,
        "<defs>" + radial("glow", [(0, "#fff4c8", 0.95), (0.35, "#ffd36a", 0.55), (1, "#ffb347", 0)])
        + gradient("pole", [(0, "#6d7a86"), (1, "#2c343c")], x2=1, y2=0) + "</defs>"
        + '<circle cx="48" cy="34" r="46" fill="url(#glow)"/>'
        + '<rect x="44" y="40" width="8" height="216" fill="url(#pole)"/>'
        + '<rect x="36" y="238" width="24" height="18" rx="3" fill="#2c343c"/>'
        + '<path d="M30 30 L66 30 L60 42 L36 42 Z" fill="#3a434c"/>'
        + '<rect x="36" y="40" width="24" height="5" rx="2" fill="#fff8d8"/>',
    )


def tower(seed: int) -> Image.Image:
    rng = random.Random(seed)
    windows = []
    for row in range(22):
        for column in range(6):
            roll = rng.random()
            colour = "#ffd27a" if roll < 0.32 else "#8fe3ff" if roll < 0.42 else "#1b2436"
            windows.append(f'<rect x="{26 + column * 24}" y="{52 + row * 15}" width="14" height="9" fill="{colour}"/>')
    return scaled(
        192, 384, 192, 384,
        "<defs>" + gradient("facade", [(0, "#2a3550"), (1, "#121827")], x2=1, y2=0) + "</defs>"
        + '<rect x="12" y="36" width="168" height="348" fill="url(#facade)"/>'
        + '<rect x="12" y="36" width="168" height="6" fill="#3b4a6b"/>'
        + '<rect x="40" y="16" width="60" height="22" fill="#1a2234"/>'
        + '<path d="M120 36 V4" stroke="#55627a" stroke-width="3"/><circle cx="120" cy="4" r="4" fill="#ff4a4a"/>'
        + "".join(windows),
    )


def neon_sign() -> Image.Image:
    board = render_svg(
        192, 192,
        '<rect x="88" y="110" width="16" height="82" fill="#2c343c"/>'
        '<rect x="10" y="14" width="172" height="100" rx="14" fill="#14101f"/>',
    )
    glow = Image.new("RGBA", (192, 192))
    border = render_svg(192, 192, '<rect x="18" y="22" width="156" height="84" rx="10" fill="none" stroke="#ff4fd8" stroke-width="5"/>')
    glow.alpha_composite(border)
    write_text(glow, (96, 52), "ARCADE", 34, "#7ff3ff", 900)
    write_text(glow, (96, 84), "OPEN ALL NIGHT", 14, "#ffd27a", 800)
    board.alpha_composite(glow.filter(ImageFilter.GaussianBlur(5)))
    board.alpha_composite(glow)
    return board


def billboard() -> Image.Image:
    image = scaled(
        256, 160, 256, 160,
        '<rect x="50" y="100" width="12" height="60" fill="#4a535c"/><rect x="194" y="100" width="12" height="60" fill="#4a535c"/>'
        + '<rect x="6" y="6" width="244" height="108" rx="10" fill="#151b1e" stroke="#f2a65a" stroke-width="6"/>'
        + '<rect x="24" y="84" width="208" height="3" rx="1.5" fill="#2a3438"/>',
    )
    write_text(image, (128, 52), "BOOT-ANYTHING", 25, "#f2a65a", 900)
    write_text(image, (128, 100), "start any PC from the network", 14, "#ece9e2", 600)
    return image


def chevron(pointing_left: bool) -> Image.Image:
    arrows = "M60 20 L36 48 L60 76 L72 76 L48 48 L72 20 Z M36 20 L12 48 L36 76 L48 76 L24 48 L48 20 Z"
    flip = "" if pointing_left else "translate(96 0) scale(-1 1)"
    return scaled(
        96, 96, 96, 96,
        '<rect x="44" y="70" width="8" height="26" fill="#4a535c"/>'
        + '<rect x="4" y="12" width="88" height="72" rx="8" fill="#ffd23f" stroke="#1a1a1a" stroke-width="4"/>'
        + f'<g transform="{flip}"><path d="{arrows}" fill="#1a1a1a" transform="translate(10 0)"/></g>',
    )


def start_arch() -> Image.Image:
    checks = "".join(
        f'<rect x="{40 + i * 12}" y="{20 + (i % 2) * 8}" width="12" height="8" fill="#ece9e2"/>'
        f'<rect x="{40 + i * 12}" y="{68 + ((i + 1) % 2) * 8}" width="12" height="8" fill="#ece9e2"/>'
        for i in range(36)
    )
    image = scaled(
        512, 256, 512, 256,
        "<defs>" + gradient("post", [(0, "#8a96a0"), (1, "#3c454c")], x2=1, y2=0) + "</defs>"
        + '<rect x="6" y="14" width="30" height="242" fill="url(#post)"/>'
        + '<rect x="476" y="14" width="30" height="242" fill="url(#post)"/>'
        + '<rect x="36" y="20" width="440" height="64" fill="#151b1e"/>'
        + '<rect x="36" y="20" width="440" height="16" fill="#151b1e"/>' + checks
        + '<rect x="36" y="36" width="440" height="32" fill="#151b1e"/>',
    )
    write_text(image, (256, 53), "START  \u2022  FINISH", 26, "#f2a65a", 900)
    return image


def sprites() -> dict[str, Image.Image]:
    art = {
        "prop_palm": palm(),
        "prop_tree": tree(),
        "prop_bush": bush(),
        "prop_house": house(),
        "prop_cactus": cactus(),
        "prop_rock": rock(),
        "prop_mesa_sign": mesa_sign(),
        "prop_lamp": lamp(),
        "prop_tower": tower(7),
        "prop_neon_sign": neon_sign(),
        "prop_billboard": billboard(),
        "prop_chevron_left": chevron(True),
        "prop_chevron_right": chevron(False),
        "prop_start_arch": start_arch(),
    }
    for name, colours in CAR_COLOURS.items():
        if name == "player":
            for lean_name, lean in (("left", -5), ("straight", 0), ("right", 5)):
                art[f"car_player_{lean_name}"] = scaled(208, 114, 200, 110, car(colours, lean))
        else:
            art[f"car_{name}"] = scaled(160, 88, 200, 110, car(colours, 0))
    return art


def main() -> None:
    preview = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    write_source(HERE / "art.c", "art.py", sprites(), preview)


if __name__ == "__main__":
    main()
