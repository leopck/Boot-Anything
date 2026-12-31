#!/usr/bin/env python3
"""Build the online demo: Boot-Anything's own website, answered by demo/site/demo.js in the browser
instead of a server, the boot menu, and the two games of Boot-Anything's own for the web.

Usage: python3 demo/build.py OUTPUT_FOLDER [--without-games]

The website's files come from bootanything/web at build time, the menu from bootanything/menu.py,
and its layout, colours and fonts from ipxe/, so the demo shows what this checkout would. All paths
are relative, so the folder works under any address, such as https://USER.github.io/Boot-Anything/.

The games need clang with the wasm32 target and wasm-ld, and wasm-opt from Binaryen:
on Debian or Ubuntu, sudo apt install clang lld binaryen. --without-games leaves them out.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(ROOT), str(ROOT / "ipxe"), str(HERE)]

import assets  # noqa: E402  ipxe/assets.py; ipxe/ is not a package
from bootanything.catalog import BY_ID, Kind  # noqa: E402

import example  # noqa: E402
import menu_pages  # noqa: E402

WEB = ROOT / "bootanything" / "web"
SITE = HERE / "site"
APPS = ROOT / "apps"
MENU_GUI = ROOT / "ipxe" / "menu_gui.c"
PICTURES = ROOT / "bootanything" / "boot" / "pictures"
SOCIAL_PICTURE = ROOT / "docs" / "images" / "social.png"
# Pages of the website that only make sense with a server behind them.
LEFT_OUT = {"locked.html", "pc-report.css", "pc-report.js"}
# Icons that only menu_gui.c draws, so bootanything/web/icons does not have them.
MENU_ONLY_ICONS = (*assets.KEY_ICONS, *assets.PAGE_ICONS)
MARKER = ".boot-anything-demo"
"""A file in the output folder that says it is a demo build, which a new build may replace."""

REPOSITORY = "https://github.com/leopck/Boot-Anything"
PAGES_URL = "https://leopck.github.io/Boot-Anything/"
SUMMARY = "One USB stick turns any PC into a web browser in seconds. Or start a whole room from your network."
DEMO_BAR = f"""<div class="demo-bar" role="note">
<p><strong>Online demo</strong> with invented PCs and data. Nothing is kept.</p>
<nav aria-label="Demo"><a href="./">Dashboard</a> <a href="./?setup">Setup</a> <a href="menu.html">Boot menu</a> <a href="{REPOSITORY}">GitHub</a> <a href="{REPOSITORY}#quick-start">Quick start</a></nav>
<p id="demo-note" class="demo-note" role="status" hidden></p>
</div>"""
HEAD = f"""<title>Boot-Anything online demo</title>
<meta name="description" content="{SUMMARY}">
<meta property="og:title" content="Boot-Anything">
<meta property="og:description" content="{SUMMARY}">
<meta property="og:type" content="website">
<meta property="og:url" content="{PAGES_URL}">
<meta property="og:image" content="{PAGES_URL}social.png">
<meta property="og:image:width" content="1280">
<meta property="og:image:height" content="640">
<meta name="twitter:card" content="summary_large_image">"""

GAMES = {system.id: system.item for system in BY_ID.values() if system.kind is Kind.APP and system.is_bundled}
"""Boot-Anything's own games, which need no files, by the menu item that starts them."""
WASM_FEATURES = ("bulk-memory", "mutable-globals", "sign-ext", "nontrapping-fptoint")
GAME_CFLAGS = ("--target=wasm32", "-mcpu=mvp", *(f"-m{feature}" for feature in WASM_FEATURES), "-std=gnu11", "-O2",
               "-ffreestanding", "-nostdlib", "-Wall", "-Wextra", "-Wno-unused-parameter")
GAME_LDFLAGS = ("-Wl,--no-entry", "-Wl,--strip-all", "-Wl,-z,stack-size=1048576")
# web_sleep() and web_present() in demo/games/web_platform.c may pause the game.
ASYNCIFY = ("--asyncify", "--pass-arg=asyncify-imports@env.sleep,env.present")
WASM_OPT_FEATURES = tuple(f"--enable-{feature.replace('nontrapping-fptoint', 'nontrapping-float-to-int')}"
                          for feature in WASM_FEATURES)


class BuildError(Exception):
    """The demo cannot be built from this checkout."""


def replace_once(text: str, old: str, new: str) -> str:
    """Change a part of a file that must be there exactly once, so that a changed file stops the build."""
    if text.count(old) != 1:
        raise BuildError(f"expected {old!r} once in bootanything/web/index.html; adapt demo/build.py")
    return text.replace(old, new)


def demo_index() -> str:
    """The website's index.html, with the demo's bar and with demo.js before app.js."""
    page = (WEB / "index.html").read_text()
    page = replace_once(page, "<title>Boot-Anything</title>", HEAD)
    page = replace_once(page, '<link rel="stylesheet" href="style.css">',
                        '<link rel="stylesheet" href="style.css">\n<link rel="stylesheet" href="demo.css">')
    page = replace_once(page, '<a class="brand" href="/">', '<a class="brand" href="./">')
    page = replace_once(page, "<body>", f"<body>\n{DEMO_BAR}")
    return replace_once(page, '<script type="module" src="app.js"></script>',
                        '<script src="demo.js"></script>\n<script type="module" src="app.js"></script>')


def copy_website(output: Path) -> None:
    for path in WEB.iterdir():
        if path.name in LEFT_OUT or path.name == "index.html":
            continue
        if path.is_dir():
            shutil.copytree(path, output / path.name)
        else:
            shutil.copy2(path, output / path.name)
    (output / "index.html").write_text(demo_index())
    for name in MENU_ONLY_ICONS:
        (output / "icons" / f"{name}.svg").write_text(assets.icon_svg(name, assets.ICON_SIZES["row"]))


def copy_demo_files(output: Path) -> None:
    for path in SITE.iterdir():
        text = path.read_text()
        if path.suffix == ".html":
            text = replace_once(text, "<!-- DEMO_BAR -->", DEMO_BAR)
        (output / path.name).write_text(text)
    if SOCIAL_PICTURE.exists():
        shutil.copy2(SOCIAL_PICTURE, output / "social.png")


def menu_gui_sizes() -> dict[str, int]:
    """The layout numbers of the graphical menu: its #defines, in pixels at scale 4."""
    return {name: int(value) for name, value in re.findall(r"^#define ([A-Z_]+) (\d+)$", MENU_GUI.read_text(), re.M)}


def check_sizes(sizes: dict[str, int]) -> None:
    """Every size that menu.js and menu.css use must still exist in menu_gui.c."""
    used = set(re.findall(r"\bgui\.([A-Z_]+)", (SITE / "menu.js").read_text()))
    used |= set(re.findall(r"var\(--([A-Z_]+)\)", (SITE / "menu.css").read_text()))
    if missing := sorted(used - set(sizes)):
        raise BuildError(f"ipxe/menu_gui.c no longer defines {', '.join(missing)}, which demo/site/menu.* use")


def colour(value: int) -> str:
    return f"#{value:06x}"


def write_menu(output: Path, games: dict[str, str]) -> None:
    """menu.json for menu.js, and the pictures that its panel shows."""
    data: dict[str, Any] = menu_pages.read_menu(menu_pages.render_example_menu())
    sizes = menu_gui_sizes()
    check_sizes(sizes)
    (output / "pictures").mkdir()
    for path in data["pictures"].values():
        shutil.copy2(PICTURES / Path(path).name, output / path)
    data.update({
        "layout": sizes,
        "palette": {name: colour(value) for name, value in assets.PALETTE.items()},
        "logos": {name: colour(value) for name, value in assets.LOGO_COLOURS.items()},
        "fonts": {name: {"size": font.size, "weight": font.weight} for name, font in assets.MENU_FONTS.items()},
        "games": games,
    })
    (output / "menu.json").write_text(json.dumps(data, indent=1))


def run_tool(command: list[str]) -> None:
    try:
        subprocess.run(command, check=True)
    except FileNotFoundError as error:
        raise BuildError(f"{command[0]} is missing. The games need clang with the wasm32 target, wasm-ld and "
                         "wasm-opt (on Debian or Ubuntu: sudo apt install clang lld binaryen), or build with "
                         "--without-games.") from error
    except subprocess.CalledProcessError as error:
        raise BuildError(f"{command[0]} failed while building the games; see above") from error


def build_game(game: str, folder: Path, work: Path) -> Path:
    """One game as WebAssembly, with Asyncify so that its loop can pause."""
    linked, finished = work / f"{game}.linked.wasm", folder / f"{game}.wasm"
    sources = [HERE / "games" / "web_platform.c", *sorted((APPS / "common").glob("*.c")),
               *sorted((APPS / game).glob("*.c"))]
    includes = [f"-I{APPS / name}" for name in ("platform", "common", game)]
    run_tool(["clang", *GAME_CFLAGS, *includes, *GAME_LDFLAGS, "-o", str(linked), *map(str, sources)])
    run_tool(["wasm-opt", "-O2", *WASM_OPT_FEATURES, *ASYNCIFY, str(linked), "-o", str(finished)])
    return finished


def build_games(output: Path) -> dict[str, str]:
    """The games, by the menu item that starts them, with their address in the site."""
    folder = output / "games"
    folder.mkdir()
    with tempfile.TemporaryDirectory() as work:
        return {item: build_game(game, folder, Path(work)).relative_to(output).as_posix()
                for game, item in sorted(GAMES.items())}


def prepare_output(output: Path) -> None:
    """Start from an empty folder. Only an earlier demo build is removed, never anything else."""
    if output.exists():
        if any(output.iterdir()) and not (output / MARKER).exists():
            raise BuildError(f"{output} is not empty and not an earlier demo build; choose another folder")
        shutil.rmtree(output)
    output.mkdir(parents=True)
    (output / MARKER).write_text("Built by demo/build.py, which replaces this folder.\n")


def build_website(output: Path) -> None:
    """Everything but the menu and the games."""
    prepare_output(output)
    copy_website(output)
    copy_demo_files(output)
    (output / "example.json").write_text(json.dumps(example.example(), indent=1))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("output", type=Path, help="folder for the site; replaced if it holds an earlier build")
    parser.add_argument("--without-games", action="store_true", help="leave out the games, which need clang")
    arguments = parser.parse_args()
    output = arguments.output.resolve()
    try:
        build_website(output)
        write_menu(output, {} if arguments.without_games else build_games(output))
    except BuildError as error:
        sys.exit(f"demo/build.py: {error}")
    print(f"Built the demo in {arguments.output}")


if __name__ == "__main__":
    main()
