"""The graphical boot menu's assets: readable colours, known icons, and the website's copies.

Run with: python3 -m unittest tests.test_menu_gui
"""

from __future__ import annotations

import importlib.util
import re
import sys
import unittest
from pathlib import Path

from bootanything import catalog, downloads, menu, settings

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "ipxe"))
import assets  # noqa: E402  ipxe/ is not a package

HAS_PILLOW = importlib.util.find_spec("PIL") is not None
# Sections that a menu may show at once; the row must fit on a 1024x768 screen.
SEVEN_SECTIONS = ["Desktops", "Run", "Install", "Repair", "Games", "This computer", "Power"]
SCREEN_WIDTH = 1024
MARGIN = 64  # MARGIN in menu_gui.c
TAB_PADDING = 18  # TAB_PADDING in menu_gui.c, the widest spacing that it tries first
TAB_INSET = 4  # TAB_INSET in menu_gui.c


def rendered_item_names() -> list[str]:
    """Names of all items in a menu with every system and a system of one's own."""
    chosen = settings.parse({
        "interface": "eth0", "router": "192.168.1.1", "password": "k7mpw3xd",
        "systems": [system.id for system in catalog.SYSTEMS],
        "custom": [{"label": "Lab image", "kernel": "http://10.0.0.5/k", "initrd": "", "args": ""}],
    })
    script = menu.render_menu(chosen, downloads.STORED)
    return re.findall(r"^item (?:--key \S+ )?(?!--)(\S+)", script, re.M)


class PaletteTest(unittest.TestCase):
    def test_all_text_has_a_contrast_of_at_least_4_5_to_1(self):
        for text, surface in assets.TEXT_ON_SURFACE:
            ratio = assets.contrast_ratio(assets.PALETTE[text], assets.PALETTE[surface])
            with self.subTest(text=text, surface=surface):
                self.assertGreaterEqual(ratio, assets.MINIMUM_CONTRAST)

    def test_menu_uses_the_websites_colours(self):
        style = (ROOT / "bootanything" / "web" / "style.css").read_text()
        for name in ("background", "panel", "selected", "line", "text", "muted", "accent", "good", "bad"):
            with self.subTest(name=name):
                self.assertIn(f"--{name}: #{assets.PALETTE[name]:06x};", style)


class IconTest(unittest.TestCase):
    def test_every_item_in_the_menu_has_an_icon(self):
        known = set(assets.icon_names())
        for name in rendered_item_names():
            if name.startswith("tab_"):
                continue
            with self.subTest(item=name):
                self.assertIn(name.split("_")[0], known)

    def test_every_system_in_the_catalog_has_an_icon(self):
        known = set(assets.icon_names())
        for system in catalog.SYSTEMS:
            with self.subTest(system=system.id):
                self.assertIn(system.icon, known)

    def test_the_website_has_the_same_icons_as_the_menu(self):
        folder = ROOT / "bootanything" / "web" / "icons"
        for name in assets.icon_names():
            if name in assets.KEY_ICONS or name in assets.PAGE_ICONS:
                continue
            with self.subTest(icon=name):
                drawn = (folder / f"{name}.svg").read_text().strip()
                self.assertEqual(drawn, assets.icon_svg(name, assets.ICON_SIZES["row"]).strip())

    def test_each_scale_has_its_own_icon_and_font_sizes(self):
        self.assertEqual([assets.scaled(24, scale) for scale in assets.SCALES], [24, 36, 48])
        self.assertEqual([assets.scaled(15, scale) for scale in assets.SCALES], [15, 23, 30])


@unittest.skipUnless(HAS_PILLOW, "needs Pillow to measure text")
class SectionRowTest(unittest.TestCase):
    def test_seven_sections_fit_in_one_row_on_the_smallest_screen(self):
        item = assets.MENU_FONTS["item"]
        font = assets.load_font("Figtree.ttf", item.size, item.weight)
        width = 2 * TAB_INSET + sum(round(font.getlength(label)) + 2 * TAB_PADDING for label in SEVEN_SECTIONS)
        self.assertLessEqual(width, SCREEN_WIDTH - 2 * MARGIN)


if __name__ == "__main__":
    unittest.main()
