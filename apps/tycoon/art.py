#!/usr/bin/env python3
"""

from __future__ import annotationsDraw LAN Lounge's floor tiles, walls, furniture and people into art.c, next to this script.

Usage: art.py [PREVIEW_PNG]

Everything is drawn here as isometric boxes and simple shapes in SVG, rendered with
rsvg-convert (see ../common/sprites.py). PREVIEW_PNG, if given, receives all sprites side by
side for a quick look.
"""

import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "common"))
from sprites import render_svg, write_source  # noqa: E402

TILE_WIDTH, TILE_HEIGHT = 44, 22
# Item pictures are a tile wide; the tile's diamond fills their bottom rows.
ITEM_HEIGHT = 72
WALL_HEIGHT = 58
WALL_SPRITE_HEIGHT = TILE_HEIGHT + WALL_HEIGHT + 2

SHIRTS = ["#3fa7d6", "#e05a6a", "#7bc96f", "#f2c94c", "#9a78f0", "#ece9e2"]
HAIR = ["#2a1d17", "#5a3a22", "#d8b062", "#1a1a1a", "#8a3a1e", "#4a4a52"]
SKIN = ["#f0c8a0", "#c68a5e", "#8a5a3a", "#f5d6b8", "#a86e48", "#e0b088"]

FLOORS = {
    0: ("#646b71", "#5d6469", "#757c82"),
    1: ("#9c6c45", "#946541", "#b07c52"),
    2: ("#2d3c4d", "#2a3848", "#3a4c60"),
}
WALLS = {
    0: ("#8a9298", "#6e767c"),
    1: ("#b8674b", "#9a523a"),
    2: ("#243047", "#1b2436"),
}


def shade(colour: str, factor: float) -> str:
    value = int(colour[1:], 16)
    channels = [min(255, round(((value >> shift) & 0xFF) * factor)) for shift in (16, 8, 0)]
    return "#" + "".join(f"{c:02x}" for c in channels)


class Iso:
    """Shapes in tile coordinates: u runs down to the right, v down to the left, z up, in pixels."""

    def __init__(self, height: int):
        self.height = height
        self.parts: list[str] = []

    def point(self, u: float, v: float, z: float) -> str:
        x = TILE_WIDTH / 2 + (u - v) * TILE_WIDTH / 2
        y = self.height - TILE_HEIGHT + (u + v) * TILE_HEIGHT / 2 - z
        return f"{x:.2f},{y:.2f}"

    def polygon(self, points: list[tuple[float, float, float]], fill: str, extra: str = "") -> None:
        coordinates = " ".join(self.point(*p) for p in points)
        self.parts.append(f'<polygon points="{coordinates}" fill="{fill}" {extra}/>')

    def box(self, u0: float, u1: float, v0: float, v1: float, z0: float, z1: float, colour: str,
            front: str | None = None, side: str | None = None) -> None:
        """A box; `front` colours the face towards the bottom left, `side` the one to the bottom right."""
        self.polygon([(u0, v1, z0), (u1, v1, z0), (u1, v1, z1), (u0, v1, z1)], front or shade(colour, 0.82))
        self.polygon([(u1, v0, z0), (u1, v1, z0), (u1, v1, z1), (u1, v0, z1)], side or shade(colour, 0.66))
        self.polygon([(u0, v0, z1), (u1, v0, z1), (u1, v1, z1), (u0, v1, z1)], shade(colour, 1.12))

    def circle(self, u: float, v: float, z: float, radius: float, fill: str, extra: str = "") -> None:
        x, y = self.point(u, v, z).split(",")
        self.parts.append(f'<circle cx="{x}" cy="{y}" r="{radius}" fill="{fill}" {extra}/>')

    def ellipse(self, u: float, v: float, z: float, rx: float, ry: float, fill: str, extra: str = "") -> None:
        x, y = self.point(u, v, z).split(",")
        self.parts.append(f'<ellipse cx="{x}" cy="{y}" rx="{rx}" ry="{ry}" fill="{fill}" {extra}/>')

    def raw(self, svg: str) -> None:
        self.parts.append(svg)

    def image(self):
        return render_svg(TILE_WIDTH, self.height, "".join(self.parts))


def floor(venue: int, alternate: bool):
    base, other, edge = FLOORS[venue]
    iso = Iso(TILE_HEIGHT)
    iso.polygon([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], other if alternate else base)
    iso.raw(f'<polyline points="{iso.point(0, 1, 0)} {iso.point(0, 0, 0)} {iso.point(1, 0, 0)}" '
            f'fill="none" stroke="{edge}" stroke-width="1"/>')
    if venue == 1:
        for step in (0.25, 0.5, 0.75):
            iso.raw(f'<line x1="{iso.point(step, 0, 0).split(",")[0]}" y1="{iso.point(step, 0, 0).split(",")[1]}" '
                    f'x2="{iso.point(step, 1, 0).split(",")[0]}" y2="{iso.point(step, 1, 0).split(",")[1]}" '
                    'stroke="#7d5234" stroke-width="0.8"/>')
    if venue == 2:
        iso.circle(0.5, 0.5, 0, 1.6, "#f2a65a", 'fill-opacity=".35"')
    return iso.image()


def entrance():
    iso = Iso(TILE_HEIGHT)
    iso.polygon([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], "#3a4246")
    iso.polygon([(0.12, 0.12, 0), (0.88, 0.12, 0), (0.88, 0.88, 0), (0.12, 0.88, 0)], "#c4553b")
    iso.polygon([(0.22, 0.22, 0), (0.78, 0.22, 0), (0.78, 0.78, 0), (0.22, 0.78, 0)], "#d8704f")
    return iso.image()


def wall(venue: int, along_u: bool, decoration: bool):
    """The wall on a tile's back edge: along u (top right) or along v (top left)."""
    light, dark = WALLS[venue]
    colour = light if along_u else dark
    iso = Iso(WALL_SPRITE_HEIGHT)
    if along_u:
        corners = [(0, 0, 0), (1, 0, 0), (1, 0, WALL_HEIGHT), (0, 0, WALL_HEIGHT)]
    else:
        corners = [(0, 0, 0), (0, 1, 0), (0, 1, WALL_HEIGHT), (0, 0, WALL_HEIGHT)]
    iso.polygon(corners, colour)

    def at(t: float, z: float):
        return (t, 0, z) if along_u else (0, t, z)

    iso.polygon([at(0, WALL_HEIGHT - 3), at(1, WALL_HEIGHT - 3), at(1, WALL_HEIGHT), at(0, WALL_HEIGHT)],
                shade(colour, 1.25))
    iso.polygon([at(0, 0), at(1, 0), at(1, 4), at(0, 4)], shade(colour, 0.7))
    if venue == 1:
        for z in range(8, WALL_HEIGHT - 4, 7):
            iso.polygon([at(0, z), at(1, z), at(1, z + 0.8), at(0, z + 0.8)], shade(colour, 1.18))
    if venue == 2:
        iso.polygon([at(0, 40), at(1, 40), at(1, 42.5), at(0, 42.5)], "#f2a65a")
    if decoration and venue == 0:
        iso.polygon([at(0.2, 22), at(0.8, 22), at(0.8, 44), at(0.2, 44)], "#ece9e2")
        iso.polygon([at(0.26, 26), at(0.74, 26), at(0.74, 40), at(0.26, 40)], "#3fa7d6")
        iso.polygon([at(0.26, 26), at(0.5, 26), at(0.5, 33), at(0.26, 33)], "#f2a65a")
    if decoration and venue == 1:
        iso.polygon([at(0.12, 14), at(0.88, 14), at(0.88, 46), at(0.12, 46)], "#ece9e2")
        iso.polygon([at(0.18, 17), at(0.82, 17), at(0.82, 43), at(0.18, 43)], "#9fd8f2")
        iso.polygon([at(0.18, 30), at(0.82, 30), at(0.82, 31), at(0.18, 31)], "#ece9e2")
    if decoration and venue == 2:
        iso.polygon([at(0.12, 14), at(0.88, 14), at(0.88, 34), at(0.12, 34)], "#14101f")
        for t0, t1, colour2 in ((0.2, 0.36, "#7ff3ff"), (0.42, 0.58, "#ff4fd8"), (0.64, 0.8, "#f2a65a")):
            iso.polygon([at(t0, 18), at(t1, 18), at(t1, 30), at(t0, 30)], colour2)
    return iso.image()


def chair(iso: Iso, colour: str, back: bool) -> None:
    iso.box(0.38, 0.66, 0.62, 0.86, 8, 10, colour)
    iso.box(0.5, 0.54, 0.72, 0.76, 0, 8, "#2a2a2a")
    if back:
        iso.box(0.38, 0.66, 0.86, 0.9, 10, 26, colour)


def screen_face(iso: Iso, u0: float, u1: float, v: float, z0: float, z1: float, busy: bool, glow: str) -> None:
    if busy:
        iso.polygon([(u0, v, z0), (u1, v, z0), (u1, v, z1), (u0, v, z1)], "url(#game)")
        iso.polygon([(u0 + (u1 - u0) * 0.15, v, z0 + 2), (u0 + (u1 - u0) * 0.45, v, z0 + 2),
                     (u0 + (u1 - u0) * 0.45, v, z0 + 6), (u0 + (u1 - u0) * 0.15, v, z0 + 6)], glow)
    else:
        iso.polygon([(u0, v, z0), (u1, v, z0), (u1, v, z1), (u0, v, z1)], "#1b2228")
        iso.circle((u0 + u1) / 2, v, (z0 + z1) / 2, 1.2, "#3a4a55")


GAME_GRADIENT = (
    '<defs><linearGradient id="game" x1="0" y1="0" x2="0" y2="1">'
    '<stop offset="0" stop-color="#7fd8ff"/><stop offset="0.6" stop-color="#3f7fd8"/>'
    '<stop offset="1" stop-color="#2fa860"/></linearGradient></defs>'
)


def desk(tier: int, busy: bool):
    iso = Iso(ITEM_HEIGHT)
    iso.raw(GAME_GRADIENT)
    iso.ellipse(0.5, 0.45, 0, 16, 7, "#000", 'fill-opacity=".18"')
    top, chair_colour = [("#d9c4a0", "#5d7a8a"), ("#2b2f36", "#c4423a"), ("#1d2128", "#f2a65a")][tier]
    iso.box(0.06, 0.94, 0.06, 0.52, 0, 14, top)
    if tier == 0:
        iso.box(0.72, 0.9, 0.12, 0.42, 14, 30, "#cfc8b8")
        iso.box(0.44, 0.52, 0.18, 0.24, 14, 18, "#8a8a80")
        iso.box(0.22, 0.66, 0.14, 0.22, 18, 34, "#d6d0c0")
        screen_face(iso, 0.25, 0.63, 0.22, 20, 32, busy, "#f2d14a")
    elif tier == 1:
        iso.box(0.74, 0.92, 0.1, 0.44, 14, 34, "#15181d", side="#3fd0e8")
        iso.box(0.42, 0.5, 0.18, 0.24, 14, 18, "#2a2a2a")
        iso.box(0.12, 0.72, 0.14, 0.2, 18, 34, "#15181d")
        screen_face(iso, 0.15, 0.69, 0.2, 20, 32.5, busy, "#ff4fd8")
        iso.box(0.06, 0.94, 0.52, 0.53, 2, 3, "#ff4fd8")
    else:
        iso.box(0.76, 0.94, 0.08, 0.46, 14, 40, "#15181d", side="#9a78f0")
        for u0, u1 in ((0.06, 0.4), (0.4, 0.74)):
            iso.box(u0, u1, 0.14, 0.2, 18, 34, "#101318")
            screen_face(iso, u0 + 0.03, u1 - 0.03, 0.2, 20, 32.5, busy, "#f2a65a")
        iso.box(0.06, 0.94, 0.52, 0.53, 2, 3, "#f2a65a")
    iso.box(0.3, 0.62, 0.34, 0.46, 14, 15, "#3a3f46")
    chair(iso, chair_colour, back=not busy)
    return iso.image()


def person(look: int):
    """Someone sitting at a desk, seen from behind, with the chair's back in front of them."""
    iso = Iso(ITEM_HEIGHT)
    shirt, hair, skin = SHIRTS[look], HAIR[look], SKIN[look]
    x, y = (float(c) for c in iso.point(0.52, 0.78, 0).split(","))
    iso.raw(f'<path d="M{x - 8} {y - 12} C{x - 8} {y - 24} {x + 8} {y - 24} {x + 8} {y - 12} Z" fill="{shirt}"/>')
    iso.raw(f'<rect x="{x - 9}" y="{y - 21}" width="4" height="9" rx="2" fill="{shade(shirt, 0.85)}" transform="rotate(-25 {x - 7} {y - 16})"/>')
    iso.raw(f'<rect x="{x + 5}" y="{y - 21}" width="4" height="9" rx="2" fill="{shade(shirt, 0.85)}" transform="rotate(25 {x + 7} {y - 16})"/>')
    iso.raw(f'<circle cx="{x}" cy="{y - 27}" r="5.2" fill="{skin}"/>')
    iso.raw(f'<path d="M{x - 5.4} {y - 27} C{x - 5.4} {y - 35} {x + 5.4} {y - 35} {x + 5.4} {y - 27} '
            f'C{x + 3} {y - 25} {x - 3} {y - 25} {x - 5.4} {y - 27} Z" fill="{hair}"/>')
    iso.raw(f'<path d="M{x - 6} {y - 26} C{x - 6} {y - 32} {x + 6} {y - 32} {x + 6} {y - 26}" stroke="#2a2a2a" stroke-width="1.4" fill="none"/>')
    iso.box(0.38, 0.66, 0.86, 0.9, 10, 22, ["#5d7a8a", "#c4423a", "#f2a65a"][look % 3])
    return iso.image()


def standing(look: int, vest: bool = False):
    """Someone standing, facing the viewer: in the queue, or a technician at work."""
    width, height = 20, 40
    shirt = "#f2a65a" if vest else SHIRTS[look]
    hair, skin = HAIR[look], SKIN[look]
    body = (
        '<ellipse cx="10" cy="38" rx="7" ry="2.4" fill="#000" fill-opacity=".25"/>'
        '<rect x="6" y="24" width="3.6" height="14" rx="1.6" fill="#2f3a4a"/>'
        '<rect x="10.4" y="24" width="3.6" height="14" rx="1.6" fill="#2f3a4a"/>'
        f'<path d="M4 26 C4 14 16 14 16 26 Z" fill="{shirt}"/>'
        f'<rect x="2.6" y="16" width="3.4" height="11" rx="1.7" fill="{shade(shirt, 0.85)}"/>'
        f'<rect x="14" y="16" width="3.4" height="11" rx="1.7" fill="{shade(shirt, 0.85)}"/>'
        f'<circle cx="10" cy="10" r="5" fill="{skin}"/>'
    )
    if vest:
        body += ('<path d="M7 16 L7 26 M13 16 L13 26" stroke="#fff3c4" stroke-width="1.2"/>'
                 '<path d="M4.6 8 C4.6 2 15.4 2 15.4 8 Z" fill="#2a3438"/><rect x="9" y="6" width="9" height="2" rx="1" fill="#2a3438"/>')
    else:
        body += f'<path d="M4.8 9 C4.8 3 15.2 3 15.2 9 C13 7 7 7 4.8 9 Z" fill="{hair}"/>'
    return render_svg(width, height, body)


def snack_bar():
    iso = Iso(ITEM_HEIGHT)
    iso.ellipse(0.5, 0.5, 0, 18, 8, "#000", 'fill-opacity=".18"')
    iso.box(0.56, 0.94, 0.06, 0.34, 0, 40, "#d8dde2", front="#9fe3f2")
    for z in (12, 22, 32):
        iso.box(0.6, 0.9, 0.33, 0.34, z, z + 1, "#ffffff")
        for i, colour in enumerate(("#e05a6a", "#f2c94c", "#7bc96f")):
            iso.box(0.62 + i * 0.09, 0.68 + i * 0.09, 0.3, 0.33, z + 1, z + 6, colour)
    iso.box(0.06, 0.94, 0.4, 0.82, 0, 16, "#9a6a44", front="#b07c52")
    iso.box(0.04, 0.96, 0.38, 0.84, 16, 18, "#ece9e2")
    for i, colour in enumerate(("#f2a65a", "#e05a6a", "#3fa7d6", "#7bc96f")):
        iso.box(0.12 + i * 0.2, 0.24 + i * 0.2, 0.5, 0.62, 18, 23, colour)
    return iso.image()


def air_conditioner():
    iso = Iso(ITEM_HEIGHT)
    iso.ellipse(0.5, 0.5, 0, 12, 6, "#000", 'fill-opacity=".18"')
    iso.box(0.28, 0.72, 0.3, 0.7, 0, 42, "#e8ecef")
    for z in range(10, 38, 4):
        iso.polygon([(0.32, 0.7, z), (0.68, 0.7, z), (0.68, 0.7, z + 1.4), (0.32, 0.7, z + 1.4)], "#9aa6ae")
    iso.circle(0.62, 0.7, 6, 1.4, "#3fd0e8")
    x, y = (float(c) for c in iso.point(0.5, 0.95, 30).split(","))
    for i in range(3):
        iso.raw(f'<path d="M{x - 10 + i * 2} {y + i * 5} q6 -4 12 0 t12 0" stroke="#9fe3f2" '
                'stroke-width="1.4" fill="none" stroke-opacity=".7"/>')
    return iso.image()


def plant():
    iso = Iso(ITEM_HEIGHT)
    iso.ellipse(0.5, 0.5, 0, 9, 4.5, "#000", 'fill-opacity=".2"')
    iso.box(0.36, 0.64, 0.36, 0.64, 0, 11, "#c4703e")
    iso.box(0.38, 0.62, 0.38, 0.62, 11, 12, "#5a3a22")
    for u, v, z, r, colour in ((0.5, 0.5, 20, 7, "#3f8a34"), (0.38, 0.5, 26, 6, "#4f9e3c"),
                               (0.6, 0.44, 28, 6, "#5fae4d"), (0.5, 0.56, 33, 5.5, "#7bc96f"),
                               (0.46, 0.4, 36, 4.5, "#8ed160")):
        iso.circle(u, v, z, r, colour)
    return iso.image()


def sofa():
    iso = Iso(ITEM_HEIGHT)
    iso.ellipse(0.5, 0.55, 0, 18, 8, "#000", 'fill-opacity=".18"')
    fabric = "#2fa89a"
    iso.box(0.08, 0.92, 0.18, 0.34, 2, 24, fabric)
    iso.box(0.08, 0.92, 0.34, 0.86, 2, 11, fabric)
    iso.box(0.1, 0.5, 0.36, 0.84, 11, 14, shade(fabric, 1.15))
    iso.box(0.5, 0.9, 0.36, 0.84, 11, 14, shade(fabric, 1.08))
    iso.box(0.02, 0.12, 0.18, 0.86, 2, 17, shade(fabric, 0.9))
    iso.box(0.88, 0.98, 0.18, 0.86, 2, 17, shade(fabric, 0.9))
    iso.box(0.2, 0.36, 0.36, 0.48, 14, 22, "#f2a65a")
    return iso.image()


def broken():
    iso = Iso(ITEM_HEIGHT)
    for u, v, z, r in ((0.45, 0.2, 38, 5), (0.55, 0.18, 44, 6.5), (0.42, 0.16, 50, 5.5), (0.6, 0.12, 54, 4)):
        iso.circle(u, v, z, r, "#6a7076", 'fill-opacity=".8"')
    x, y = (float(c) for c in iso.point(0.2, 0.6, 30).split(","))
    iso.raw(f'<path d="M{x} {y - 9} L{x + 8} {y + 5} L{x - 8} {y + 5} Z" fill="#e5484d" stroke="#fff" stroke-width="1.2" stroke-linejoin="round"/>'
            f'<rect x="{x - 0.9}" y="{y - 4}" width="1.8" height="5" fill="#fff"/><circle cx="{x}" cy="{y + 2.8}" r="1" fill="#fff"/>')
    return iso.image()


def spanner():
    return render_svg(
        16, 16,
        '<circle cx="8" cy="8" r="7.5" fill="#f2a65a"/>'
        '<path d="M5 11 L9.4 6.6 M9.2 4.2 a2.6 2.6 0 1 0 2.6 2.6 l-1.6 0 l-1 -1 z" stroke="#151b1e" '
        'stroke-width="1.8" stroke-linecap="round" fill="#151b1e"/>',
    )


def cursor():
    iso = Iso(TILE_HEIGHT)
    iso.polygon([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], "#f2a65a",
                'fill-opacity=".22" stroke="#f2a65a" stroke-width="2" stroke-linejoin="round"')
    return iso.image()


def sprites() -> dict:
    art = {}
    for venue in FLOORS:
        art[f"floor_{venue}_a"] = floor(venue, False)
        art[f"floor_{venue}_b"] = floor(venue, True)
        for along, name in ((True, "u"), (False, "v")):
            art[f"wall_{venue}_{name}"] = wall(venue, along, False)
            art[f"wall_{venue}_{name}_deco"] = wall(venue, along, True)
    art["entrance"] = entrance()
    for tier, name in enumerate(("office", "gaming", "pro")):
        art[f"desk_{name}_idle"] = desk(tier, False)
        art[f"desk_{name}_busy"] = desk(tier, True)
    art["snack_bar"] = snack_bar()
    art["air_conditioner"] = air_conditioner()
    art["plant"] = plant()
    art["sofa"] = sofa()
    for look in range(6):
        art[f"person_{look}"] = person(look)
        art[f"standing_{look}"] = standing(look)
    art["technician"] = standing(1, vest=True)
    art["broken"] = broken()
    art["spanner"] = spanner()
    art["cursor"] = cursor()
    return art


def main() -> None:
    preview = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    write_source(HERE / "art.c", "art.py", sprites(), preview)


if __name__ == "__main__":
    main()
