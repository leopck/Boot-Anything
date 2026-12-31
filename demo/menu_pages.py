"""The boot menu of the example PC as data for menu.js: the real menu.ipxe that bootanything/menu.py
writes for the example, read back into pages, rows and what each choice does.

The format is the one that menu.ipxe.in describes: `menu TITLE` and then `item` lines make a page.
Pages that end with `goto show` get the sections of :show as tabs and its last line as the status
line. Fields within an item are separated by tabs once iPXE has filled in ${t}, ${f} and ${v}.
"""

from __future__ import annotations

import re
from typing import Any

from bootanything import menu
from bootanything.images import Kind as ImageKind

from example import READY, STARTING, example_images, example_isos, example_settings

# What iPXE would know about the example PC. Any other ${name} on screen stops the build.
VARIABLES = {
    "t": "\t", "f": "\t", "v": "\t", "tab": "\t", "space": " ",
    "manufacturer": STARTING["maker"], "product": STARTING["model"], "serial": "EXAMPLE-M70Q",
    "smbios/0.5.0": "M2WKT4AA", "smbios/0.8.0": "05/12/2025", "cpumodel": STARTING["cpu"],
    "memory": STARTING["memory"], "netX/mac": STARTING["mac"], "netX/ip": STARTING["address"],
    "netX/gateway": "192.168.1.1", "internet": "Not checked yet",
}
VARIABLE = re.compile(r"\$\{([^}]+)\}")
ITEM = re.compile(r"item(?: --key (?P<key>\S+))? (?P<name>(?!--)\S+)(?: (?P<text>.*))?")
GAP = re.compile(r"item --gap(?: (?P<text>.*))?")
LABEL = re.compile(r":(\S+)")
SHOW = "show"
TAB_PREFIX = "tab_"


class MenuFormatError(ValueError):
    """The menu script has a shape that this reader does not know."""


def fill_in(text: str) -> str:
    def value(match: re.Match[str]) -> str:
        if match[1] not in VARIABLES:
            raise MenuFormatError(f"the menu shows ${{{match[1]}}}, which demo/menu_pages.py does not fill in")
        return VARIABLES[match[1]]
    return VARIABLE.sub(value, text)


def render_example_menu() -> str:
    """The script that the example PC gets, as BootAnything.menu() makes it."""
    windows = [image for image in example_images() if image.kind is ImageKind.WINDOWS]
    return menu.render_menu(example_settings(), set(READY), windows, STARTING["mac"],
                            isos=[iso for iso in example_isos() if iso.start])


def _read_row(line: str) -> dict[str, Any]:
    """A row of a page: a choice, a name and a value, or an empty space."""
    if gap := GAP.fullmatch(line):
        fields = fill_in(gap["text"] or "").split("\t")
        if not fields[0].strip():
            return {"kind": "space"}
        return {"kind": "value", "label": fields[0], "value": "\t".join(fields[1:])}
    match = ITEM.fullmatch(line)
    if not match:
        raise MenuFormatError(f"cannot read the item line: {line}")
    fields = fill_in(match["text"] or "").split("\t")
    label, description, *facts = fields + [""] if len(fields) == 1 else fields
    key = match["key"] or ""
    return {"kind": "choice", "name": match["name"], "key": key if len(key) == 1 else "", "label": label,
            "description": description, "facts": [facts[index:index + 2] for index in range(0, len(facts) - 1, 2)]}


def _blocks(lines: list[str]) -> dict[str, list[str]]:
    """The lines after each :label, up to the next label."""
    blocks: dict[str, list[str]] = {}
    current: list[str] = []
    for line in lines:
        if label := LABEL.fullmatch(line):
            current = blocks.setdefault(label[1], [])
        elif line and not line.startswith("#"):
            current.append(line)
    return blocks


def _items(block: list[str], start: int) -> list[str]:
    end = start
    while end < len(block) and block[end].startswith("item "):
        end += 1
    return block[start:end]


def _page(block: list[str]) -> dict[str, Any] | None:
    """A page from the lines of a label that has a menu, or None."""
    starts = [index for index, line in enumerate(block) if line.startswith("menu ")]
    if not starts:
        return None
    items = _items(block, starts[0] + 1)
    after = block[starts[0] + 1 + len(items)] if len(block) > starts[0] + 1 + len(items) else ""
    back = re.search(r"goto (\S+)$", after)
    return {"title": fill_in(block[starts[0]].removeprefix("menu ")), "rows": [_read_row(line) for line in items],
            "has_tabs": after == f"goto {SHOW}", "back": None if after == f"goto {SHOW}" or not back else back[1]}


def _target(name: str, blocks: dict[str, list[str]], pages: dict[str, Any]) -> str | None:
    """The page that a choice opens, or None for a choice that starts something."""
    if name in pages:
        return name
    first = blocks.get(name, [""])[0]
    for pattern in (r"set page (\S+)", r"goto (\S+)"):
        if (match := re.fullmatch(pattern, first)) and match[1] in pages:
            return match[1]
    return None


def _first_setting(lines: list[str], name: str) -> str:
    for line in lines:
        if line.startswith(f"set {name} "):
            return line.removeprefix(f"set {name} ")
    raise MenuFormatError(f"the menu never sets {name}")


def read_menu(script: str) -> dict[str, Any]:
    """Pages, tabs, the status line, pictures, and where each choice leads."""
    lines = [line.strip() for line in script.splitlines()]
    blocks = _blocks(lines)
    pages = {label: page for label, block in blocks.items() if (page := _page(block))}
    show = [_read_row(line) for line in _items(blocks.get(SHOW, []), 0)]
    if not pages or not show:
        raise MenuFormatError("the menu has no pages, or no :show with sections")
    tabs = [row for row in show if row["kind"] == "choice"]
    status = [row for row in show if row["kind"] == "value"]
    choices = [row for page in pages.values() for row in page["rows"] if row["kind"] == "choice"] + tabs
    pictures = dict(re.findall(r"^set picture\.(\S+) \$\{base\}/(pictures/\S+\.png)$", script, re.M))
    return {
        "start": _first_setting(lines, "page"),
        "tabs": [{"page": _target(row["name"], blocks, pages), "label": row["label"]} for row in tabs],
        "status": [field for row in status[-1:] for field in (row["label"], *row["value"].split("\t")) if field],
        "pages": pages,
        "targets": {row["name"]: target for row in choices if (target := _target(row["name"], blocks, pages))},
        "pictures": pictures,
    }
