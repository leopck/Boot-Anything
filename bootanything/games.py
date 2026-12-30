"""Find the files that a game needs: those that Boot-Anything downloaded, and those that people add."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

DOOM, GAMEBOY = "doom", "gameboy"
WITH_OWN_FILES = (DOOM, GAMEBOY)
DOOM_FILES = ("doom.wad", "doom1.wad", "freedoom1.wad")
"""In this order: somebody who adds the original game wants to play that one."""
MAX_ROMS = 60
"""The menu loads all of them into the computer's memory before the Game Boy starts."""
MAX_ROM_BYTES = 8 << 20


@dataclass(frozen=True)
class GameFile:
    name: str
    """What the game knows it as."""
    url: str
    """Below the address of the computer that boots: /boot/from/MAC/."""


def clean_rom_name(name: str) -> str:
    """A name that is safe in an iPXE script. The Game Boy shows underscores as spaces."""
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", name[:-3]).strip("_.") or "game"
    return f"{stem[:60]}.gb"


def find_files(system_id: str, stored: Path, own: Path) -> list[GameFile]:
    """The files of a game, from Boot-Anything's own folder for it and from the one that people fill."""
    if system_id == DOOM:
        for name in DOOM_FILES:
            for folder, prefix in ((own, "games"), (stored, "systems")):
                if (folder / name).is_file():
                    return [GameFile(name, f"{prefix}/{DOOM}/{name}")]
    if system_id == GAMEBOY:
        found: dict[str, GameFile] = {}
        for folder, prefix in ((stored, "systems"), (own, "games")):
            for path in sorted(folder.glob("*.[gG][bB]")):
                if path.is_file() and path.stat().st_size <= MAX_ROM_BYTES:
                    name = clean_rom_name(path.name)
                    found[name] = GameFile(name, f"{prefix}/{GAMEBOY}/{quote(path.name)}")
        return sorted(found.values(), key=lambda file: file.name.lower())[:MAX_ROMS]
    return []
