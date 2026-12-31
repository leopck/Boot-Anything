"""The online demo in demo/: its stand-in server must answer everything the website asks for.

Run with: python3 -m unittest tests.test_demo
"""

from __future__ import annotations

import dataclasses
import importlib.util
import re
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from bootanything import app
from bootanything.settings import Settings

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "demo"
WEB = ROOT / "bootanything" / "web"
sys.path.insert(0, str(DEMO))
import example  # noqa: E402  demo/ is not a package
import menu_pages  # noqa: E402

# demo/build.py, loaded under another name: tests.test_browser imports linux/build.py as "build".
_spec = importlib.util.spec_from_file_location("demo_build", DEMO / "build.py")
assert _spec and _spec.loader
build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build)

# A path in the website's JavaScript, in quotes or backquotes, up to its end or a query.
WEB_PATH = re.compile(r"""["`](/api/[^"`?\s]*)""")
TEMPLATE_PART = re.compile(r"\$\{[^}]*\}")
DEMO_ROUTE = re.compile(r"""\["(GET|POST|PUT)", "(/api/[^"]*)\"""")
# Files that the website links to for downloading; demo.js answers clicks on them with a note.
DOWNLOAD = re.compile(r"\.img$")
# Parts of the real state that are a fixed set of keys, not a list or a map by network address.
FIXED_PARTS = ("service", "windows", "secure_boot", "autoinstall", "remote", "cloud", "ai")


def website_paths() -> set[str]:
    """Every server address that bootanything/web asks for, with "*" where JavaScript fills in a part."""
    paths = set()
    for script in sorted(WEB.glob("*.js")):
        for path in WEB_PATH.findall(script.read_text()):
            if not DOWNLOAD.search(path):
                paths.add(TEMPLATE_PART.sub("*", path))
    return paths


def demo_routes() -> list[str]:
    return [path for _, path in DEMO_ROUTE.findall((DEMO / "site" / "demo.js").read_text())]


def is_answered(path: str, route: str) -> bool:
    """A route answers a path when each part matches: ":name" in the route and "*" in the path match anything."""
    parts, route_parts = path.strip("/").split("/"), route.strip("/").split("/")
    return len(parts) == len(route_parts) and all(
        part == "*" or route_part.startswith(":") or part == route_part for part, route_part in zip(parts, route_parts))


class StandInServerTest(unittest.TestCase):
    def test_demo_answers_every_address_that_the_website_asks_for(self):
        routes = demo_routes()
        paths = website_paths()
        self.assertIn("/api/state", paths)
        for path in sorted(paths):
            with self.subTest(path=path):
                self.assertTrue(any(is_answered(path, route) for route in routes),
                                f"the website asks for {path}, which demo/site/demo.js does not answer")

    def test_a_new_address_on_the_website_is_noticed(self):
        self.assertFalse(any(is_answered("/api/computers/*/reinstall", route) for route in demo_routes()))
        self.assertFalse(any(is_answered("/api/backups", route) for route in demo_routes()))


class ExampleTest(unittest.TestCase):
    def real_state(self) -> dict[str, Any]:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for target, replacement in (("bootanything.app.Dnsmasq", mock.MagicMock()),
                                    ("bootanything.app.list_interfaces", lambda: [])):
            patch = mock.patch(target, replacement)
            patch.start()
            self.addCleanup(patch.stop)
        return app.BootAnything(Path(folder.name), 0).state()

    def test_example_has_every_part_of_the_real_state(self):
        real, shown = self.real_state(), example.example_state()
        self.assertEqual(set(shown), set(real))
        for part in FIXED_PARTS:
            with self.subTest(part=part):
                self.assertEqual(set(shown[part]), set(real[part]))
        self.assertEqual(set(shown["cloud"]["upload"]), set(real["cloud"]["upload"]))
        self.assertEqual(set(shown["settings"]), {field.name for field in dataclasses.fields(Settings)})
        self.assertEqual([system["id"] for system in shown["systems"]], [system["id"] for system in real["systems"]])
        for shown_system, real_system in zip(shown["systems"], real["systems"]):
            with self.subTest(system=real_system["id"]):
                self.assertEqual(set(shown_system), set(real_system))
                if "download" in real_system:
                    self.assertEqual(set(shown_system["download"]), set(real_system["download"]))

    def test_example_shows_a_stuck_pc_and_a_missing_memory_module(self):
        state = example.example_state()
        self.assertTrue(any(computer["hint"] for computer in state["computers"]))
        changes = [change["text"] for report in state["hardware"].values() for change in report["changes"]]
        self.assertTrue(any("memory module" in text and "missing" in text for text in changes))

    def test_example_uses_only_invented_addresses(self):
        text = str(example.example())
        for address in re.findall(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", text):
            with self.subTest(address=address):
                self.assertTrue(address.startswith("192.168.1.") or address == "255.255.255.0")
        for mac in re.findall(r"\b[0-9a-f]{2}(?::[0-9a-f]{2}){5}\b", text):
            with self.subTest(mac=mac):
                self.assertTrue(mac.startswith("02:00:5e:"))


class MenuTest(unittest.TestCase):
    def test_every_section_of_the_example_menu_has_choices(self):
        menu = menu_pages.read_menu(menu_pages.render_example_menu())
        self.assertIn(menu["start"], menu["pages"])
        self.assertIn("ISO", [tab["label"] for tab in menu["tabs"]])
        for tab in menu["tabs"]:
            with self.subTest(section=tab["label"]):
                rows = menu["pages"][tab["page"]]["rows"]
                self.assertTrue(any(row["kind"] == "choice" for row in rows))
        self.assertEqual(menu["status"][0], f"{example.STARTING['maker']} {example.STARTING['model']}")

    def test_a_setting_that_the_demo_does_not_know_stops_the_build(self):
        with self.assertRaisesRegex(menu_pages.MenuFormatError, r"\$\{uuid\}"):
            menu_pages.fill_in("Serial${tab}${uuid}")


class BuildTest(unittest.TestCase):
    def test_site_runs_demo_js_first_and_uses_no_paths_from_the_root(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "site"
            build.build_website(output)
            build.write_menu(output, {})
            index = (output / "index.html").read_text()
            pages = index + (output / "menu.html").read_text()
            self.assertLess(index.index('src="demo.js"'), index.index('src="app.js"'))
            self.assertEqual(re.findall(r"""(?:href|src)="/[^/]""", pages), [])
            self.assertTrue((output / "isos.js").exists())
            self.assertFalse((output / "locked.html").exists())

    def test_build_never_replaces_a_folder_that_it_did_not_make(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "notes.txt").write_text("keep me")
            with self.assertRaises(build.BuildError):
                build.prepare_output(Path(folder))
            self.assertEqual((Path(folder) / "notes.txt").read_text(), "keep me")


if __name__ == "__main__":
    unittest.main()
