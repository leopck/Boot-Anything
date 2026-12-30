"""Tests for the apps that start without an operating system (apps/).

The C parts that do not need UEFI run on this computer, compiled with its own C compiler; those
tests are skipped where there is none.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

APPS = Path(__file__).resolve().parent.parent / "apps"
PLATFORM = APPS / "platform"
COMPILER = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, PLATFORM / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


elf2efi = _load("elf2efi")
fetch_files = _load("fetch_files")


# A small ELF file, as app.ld lays one out

R_X86_64_RELATIVE = 8
R_X86_64_64 = 1


def _elf(text: bytes, data: bytes, bss_size: int, relocations: list[tuple[int, int, int]]) -> bytes:
    """An x86-64 ELF file with .text at 0x1000, .data at 0x2000, .bss after it, and .rela.dyn."""
    rela = b"".join(struct.pack("<QQq", address, kind, addend) for address, kind, addend in relocations)
    names = b"\0.text\0.data\0.bss\0.rela.dyn\0.shstrtab\0"
    contents = [(1, 6, 0x1000, text), (7, 1, 0x2000, data), (13, 8, 0x2000 + len(data), b""),
                (18, 4, 0x3000, rela), (28, 3, 0, names)]
    body = b""
    sections = [struct.pack("<IIQQQQIIQQ", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)]
    offset = 64
    for name, kind, address, content in contents:
        size = bss_size if kind == 8 else len(content)
        sections.append(struct.pack("<IIQQQQIIQQ", name, kind, 0, address, offset, size, 0, 0, 16, 0))
        body += content
        offset += len(content)
    header = b"\x7fELF" + bytes([2, 1, 1]) + bytes(9) + struct.pack(
        "<HHIQQQIHHHHHH", 3, 62, 1, 0x1010, 0, offset, 0, 64, 0, 0, 64, len(sections), len(sections) - 1)
    return header + body + b"".join(sections)


def _pe_sections(pe: bytes) -> dict[str, tuple[int, int, int, int]]:
    """Name to (virtual size, address, raw size, raw offset)."""
    coff = struct.unpack_from("<I", pe, 0x3C)[0] + 4
    count, optional_size = struct.unpack_from("<H", pe, coff + 2)[0], struct.unpack_from("<H", pe, coff + 16)[0]
    table = coff + 20 + optional_size
    result = {}
    for i in range(count):
        name, *values = struct.unpack_from("<8sIIII", pe, table + 40 * i)
        result[name.rstrip(b"\0").decode()] = tuple(values)
    return result


class ElfToEfiTest(unittest.TestCase):
    def test_keeps_addresses_and_entry_point(self) -> None:
        pe = elf2efi.convert(_elf(b"\xc3" * 32, b"\1" * 24, 100, []))
        coff = struct.unpack_from("<I", pe, 0x3C)[0] + 4
        entry = struct.unpack_from("<I", pe, coff + 20 + 16)[0]
        subsystem = struct.unpack_from("<H", pe, coff + 20 + 68)[0]
        sections = _pe_sections(pe)
        self.assertEqual(entry, 0x1010)
        self.assertEqual(subsystem, 10)
        self.assertEqual(sections[".text"][1], 0x1000)
        self.assertEqual(sections[".data"][1], 0x2000)
        # The zeroed .bss follows the data within the same section.
        self.assertEqual(sections[".data"][0], 24 + 100)
        self.assertNotIn(".reloc", sections)

    def test_turns_relocations_into_base_relocations_with_values_in_place(self) -> None:
        relocations = [(0x2000, R_X86_64_RELATIVE, 0x1234), (0x2010, R_X86_64_RELATIVE, 0x2008)]
        pe = elf2efi.convert(_elf(b"\xc3" * 16, bytes(24), 0, relocations))
        sections = _pe_sections(pe)
        _, _, _, data_offset = sections[".data"]
        self.assertEqual(struct.unpack_from("<QQQ", pe, data_offset), (0x1234, 0, 0x2008))
        _, _, _, reloc_offset = sections[".reloc"]
        page, size = struct.unpack_from("<II", pe, reloc_offset)
        entries = struct.unpack_from("<2H", pe, reloc_offset + 8)
        self.assertEqual((page, size), (0x2000, 12))
        self.assertEqual(entries, (0xA000, 0xA010))

    def test_pads_each_relocation_block_to_four_bytes(self) -> None:
        blocks = elf2efi.base_relocations([0x1008, 0x3000, 0x3008, 0x3010])
        first_page, first_size = struct.unpack_from("<II", blocks, 0)
        self.assertEqual((first_page, first_size), (0x1000, 12))
        self.assertEqual(struct.unpack_from("<2H", blocks, 8), (0xA008, 0))
        second_page, second_size = struct.unpack_from("<II", blocks, 12)
        self.assertEqual((second_page, second_size), (0x3000, 16))
        self.assertEqual(len(blocks), 12 + 16)

    def test_rejects_relocations_that_need_symbols(self) -> None:
        with self.assertRaisesRegex(elf2efi.ConversionError, "-fpie"):
            elf2efi.convert(_elf(b"\xc3", bytes(8), 0, [(0x2000, R_X86_64_64 | 5 << 32, 0)]))

    def test_rejects_files_for_other_processors(self) -> None:
        elf = bytearray(_elf(b"\xc3", bytes(8), 0, []))
        struct.pack_into("<H", elf, 18, 183)
        with self.assertRaisesRegex(elf2efi.ConversionError, "x86-64"):
            elf2efi.convert(bytes(elf))


# C code that runs on this computer

def _compile(sources: list[Path], driver: str, folder: Path, freestanding: bool = False) -> Path:
    program = folder / "program"
    driver_file = folder / "driver.c"
    driver_file.write_text(driver)
    options = ["-std=gnu11", "-O1", "-w", f"-I{PLATFORM}", f"-I{APPS / 'gameboy'}"]
    if freestanding:
        # Boot-Anything's C library instead of this computer's.
        builtin = subprocess.run([COMPILER, "-print-file-name=include"], capture_output=True, text=True,
                                 check=True).stdout.strip()
        options += ["-ffreestanding", "-fno-builtin", "-nostdinc", "-isystem", builtin, f"-I{PLATFORM / 'libc' / 'include'}"]
        # Its memory functions and exit() must not replace this computer's, which the test program
        # also runs on.
        options += [f"-D{name}=boot_anything_{name}" for name in ("malloc", "calloc", "realloc", "free", "exit", "abort")]
    # Not captured, so that a failed test shows the compiler's message.
    subprocess.run([COMPILER, *options, "-o", str(program), str(driver_file), *map(str, sources)], check=True)
    return program


@unittest.skipUnless(COMPILER, "needs a C compiler")
class KeyReleaseTest(unittest.TestCase):
    """apps/platform/keys.c makes up key releases from the firmware's repeats."""

    DRIVER = r"""
#include <stdio.h>
#include <string.h>
#include "keys.h"
static struct keys keys;
int main(void) {
    char command[16];
    unsigned long long now, a, b;
    while (scanf("%15s %llu", command, &now) == 2) {
        if (!strcmp(command, "stroke") && scanf("%llu %llu", &a, &b) == 2)
            keys_stroke(&keys, keys_from_firmware((uint16_t)a, (uint16_t)b), now);
        else if (!strcmp(command, "mods") && scanf("%llu %llu", &a, &b) == 2)
            keys_modifiers(&keys, (unsigned)a, (enum keys_modifier_source)b, now);
        else if (!strcmp(command, "next")) {
            struct platform_event event;
            while (keys_next(&keys, now, &event))
                printf("%llu %d %s\n", now, event.key, event.pressed ? "down" : "up");
        }
    }
    return 0;
}
"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.folder.cleanup)
        cls.program = _compile([PLATFORM / "keys.c"], cls.DRIVER, Path(cls.folder.name))

    def run_script(self, script: str) -> list[str]:
        result = subprocess.run([str(self.program)], input=script, capture_output=True, text=True, check=True)
        return result.stdout.splitlines()

    def test_lone_press_is_released_after_the_first_repeat_would_have_come(self) -> None:
        events = self.run_script("stroke 0 0 97 next 0 next 599 next 600")
        self.assertEqual(events, ["0 97 down", "600 97 up"])

    def test_repeats_count_as_presses_and_shorten_the_wait_for_the_release(self) -> None:
        # Arrow up (scan code 1): repeats every 33 ms after half a second.
        script = "stroke 0 1 0 stroke 500 1 0 stroke 533 1 0 stroke 566 1 0 next 566 next 665 next 666"
        self.assertEqual(self.run_script(script), ["566 256 down"] * 4 + ["666 256 up"])

    def test_same_key_with_or_without_shift_pairs_up(self) -> None:
        # 'A' and then 'a', '!' and then '1': the release must belong to the press.
        events = self.run_script("stroke 0 0 65 stroke 500 0 97 stroke 0 0 33 next 600 next 2000")
        self.assertEqual(events, ["600 97 down", "600 97 down", "600 49 down", "600 49 up", "2000 97 up"])

    def test_control_characters_and_function_keys_are_named(self) -> None:
        events = self.run_script("stroke 0 0 1 stroke 0 11 0 stroke 0 22 0 stroke 0 23 0 next 0")
        self.assertEqual(events, ["0 97 down", "0 288 down", "0 299 down", "0 27 down"])

    def test_modifier_reported_as_current_state_stays_down_until_let_go(self) -> None:
        events = self.run_script("mods 0 2 1 next 0 next 10000 mods 10000 0 1 next 10000")
        self.assertEqual(events, ["0 261 down", "10000 261 up"])

    def test_modifier_seen_only_with_keystrokes_is_released_when_they_stop(self) -> None:
        events = self.run_script("mods 0 2 0 stroke 0 1 0 next 0 next 600")
        self.assertEqual(sorted(events), sorted(["0 261 down", "0 256 down", "600 261 up", "600 256 up"]))

    def test_full_queue_drops_presses_without_leaving_keys_down(self) -> None:
        script = "".join(f"stroke 0 0 {97 + i % 26} " for i in range(80)) + "next 0 next 5000"
        events = self.run_script(script)
        downs = {line.split()[1] for line in events if line.endswith("down")}
        ups = {line.split()[1] for line in events if line.endswith("up")}
        self.assertEqual(downs, ups)


@unittest.skipUnless(COMPILER, "needs a C compiler")
class CartridgeTest(unittest.TestCase):
    """apps/gameboy/cartridge.c sorts game files before the emulator gets them."""

    DRIVER = r"""
#include <stdio.h>
#include "cartridge.h"
int main(int argc, char **argv) {
    static uint8_t rom[1 << 16];
    FILE *file = fopen(argv[1], "rb");
    size_t size = fread(rom, 1, sizeof(rom), file);
    printf("%d", cartridge_kind(rom, size));
    return 0;
}
"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.folder.cleanup)
        cls.program = _compile([APPS / "gameboy" / "cartridge.c"], cls.DRIVER, Path(cls.folder.name))

    def kind(self, rom: bytes) -> int:
        path = Path(self.folder.name) / "game.gb"
        path.write_bytes(rom)
        return int(subprocess.run([str(self.program), str(path)], capture_output=True, text=True, check=True).stdout)

    @staticmethod
    def rom(colour_flag: int) -> bytearray:
        rom = bytearray(0x8000)
        rom[0x134:0x13A] = b"BOOTDK"
        rom[0x143] = colour_flag
        checksum = 0
        for byte in rom[0x134:0x14D]:
            checksum = (checksum - byte - 1) & 0xFF
        rom[0x14D] = checksum
        return rom

    def test_original_and_colour_enhanced_games_run(self) -> None:
        self.assertEqual(self.kind(bytes(self.rom(0x00))), 0)
        self.assertEqual(self.kind(bytes(self.rom(0x80))), 0)

    def test_colour_only_games_are_told_apart(self) -> None:
        self.assertEqual(self.kind(bytes(self.rom(0xC0))), 1)

    def test_wrong_header_checksum_or_short_file_counts_as_damaged(self) -> None:
        rom = self.rom(0x00)
        rom[0x134] ^= 1
        self.assertEqual(self.kind(bytes(rom)), 2)
        self.assertEqual(self.kind(bytes(self.rom(0x00))[:0x100]), 2)


@unittest.skipUnless(COMPILER, "needs a C compiler")
class TextFormattingTest(unittest.TestCase):
    """The C library in apps/platform/libc, which Doom prints and parses its settings with."""

    DRIVER = r"""
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
long write(int file, const void *data, unsigned long size);
void _exit(int status);
/* What the C library asks of the platform, for running here. */
bool efi_screen_is_open(void) { return true; }
void efi_print(const char *text) {}
void efi_leave(unsigned long long status) { for (;;) ; }
size_t efi_allocated_size(const void *memory) { return 0; }
const uint8_t *platform_file(const char *name, size_t *size) { return NULL; }
void platform_fail(const char *message) { for (;;) ; }
void platform_free(void *memory) {}
void *platform_allocate(size_t size) { static char heap[1 << 16]; static size_t used; void *p = heap + used; used += (size + 15) & ~15; return memset(p, 0, size); }
static void say(const char *text) { write(1, text, strlen(text)); write(1, "\n", 1); }
int main(void) {
    char out[128];
    snprintf(out, sizeof(out), "[%5d|%-5d|%05d|%+d|%x|%#X|%lld]", 42, 42, -42, 7, 255, 255, -1234567890123LL); say(out);
    snprintf(out, sizeof(out), "[%s|%8s|%-8s|%.2s|%c|%%|%zu]", "doom", "e1m1", "e1m1", "wad", 'k', (size_t)99); say(out);
    snprintf(out, sizeof(out), "[%f|%.2f|%5.1f|%.0f]", 138.232513, -2.006, 3.14159, 2.7); say(out);
    snprintf(out, 6, "%s", "truncated"); say(out);
    snprintf(out, sizeof(out), "%d", snprintf(NULL, 0, "%s-%d", "abc", 12345)); say(out);
    int number = 0, hex = 0; char word[16] = "", rest[32] = "";
    int count = sscanf("  key_up 0x48 \"hello world\"", "%15s %x %31[^\n]", word, &hex, rest);
    snprintf(out, sizeof(out), "%d|%s|%d|%s", count, word, hex, rest); say(out);
    count = sscanf("17 apples", "%d %d", &number, &hex);
    snprintf(out, sizeof(out), "%d|%d", count, number); say(out);
    snprintf(out, sizeof(out), "%d", sscanf("", "%d", &number)); say(out);
    snprintf(out, sizeof(out), "%ld|%ld|%lu|%d", strtol("-0x1F", NULL, 16), strtol("077", NULL, 0), strtoul("12abc", NULL, 10), atoi("  -8")); say(out);
    _exit(0);
}
"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.folder.cleanup)
        libc = PLATFORM / "libc"
        program = _compile([libc / "stdio.c", libc / "scan.c", libc / "string.c", libc / "stdlib.c"], cls.DRIVER,
                           Path(cls.folder.name), freestanding=True)
        cls.lines = subprocess.run([str(program)], capture_output=True, text=True, check=True,
                                   timeout=10).stdout.splitlines()

    def test_integers_with_widths_flags_and_sizes(self) -> None:
        self.assertEqual(self.lines[0], "[   42|42   |-0042|+7|ff|0XFF|-1234567890123]")

    def test_text_with_widths_and_precision(self) -> None:
        self.assertEqual(self.lines[1], "[doom|    e1m1|e1m1    |wa|k|%|99]")

    def test_fractions_round_to_the_precision(self) -> None:
        self.assertEqual(self.lines[2], "[138.232513|-2.01|  3.1|3]")

    def test_output_is_cut_to_the_buffer_and_the_full_length_is_returned(self) -> None:
        self.assertEqual(self.lines[3], "trunc")
        self.assertEqual(self.lines[4], "9")

    def test_scanning_words_numbers_and_character_sets(self) -> None:
        self.assertEqual(self.lines[5], '3|key_up|72|"hello world"')
        self.assertEqual(self.lines[6], "1|17")
        self.assertEqual(self.lines[7], "-1")

    def test_number_parsing_follows_the_base_rules(self) -> None:
        self.assertEqual(self.lines[8], "-31|63|12|-8")


class FetchFilesTest(unittest.TestCase):
    """apps/platform/fetch_files.py, which gets game data from each project's release."""

    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)

    def remote(self, name: str, content: bytes) -> tuple[str, str]:
        path = self.folder / name
        path.write_bytes(content)
        return path.as_uri(), hashlib.sha256(content).hexdigest()

    def test_takes_a_file_out_of_a_checked_archive(self) -> None:
        archive = self.folder / "release.zip"
        with zipfile.ZipFile(archive, "w") as contents:
            contents.writestr("game-1.0/game.wad", b"IWAD data")
        url, checksum = archive.as_uri(), hashlib.sha256(archive.read_bytes()).hexdigest()
        target = self.folder / "out"
        fetch_files.fetch([fetch_files.AppFile("game.wad", url, checksum, "game-1.0/game.wad")], target)
        self.assertEqual((target / "game.wad").read_bytes(), b"IWAD data")

    def test_refuses_a_file_that_does_not_match_its_checksum(self) -> None:
        url, _ = self.remote("game.gb", b"changed upstream")
        target = self.folder / "out"
        with self.assertRaisesRegex(fetch_files.FetchError, "does not match its checksum"):
            fetch_files.fetch([fetch_files.AppFile("game.gb", url, "0" * 64)], target)
        self.assertEqual(list(target.iterdir()), [])

    def test_manifest_names_must_not_reach_other_folders(self) -> None:
        manifest = self.folder / "files.json"
        manifest.write_text(json.dumps({"files": [{"name": "../menu.ipxe", "url": "x", "sha256": "0"}]}))
        with self.assertRaisesRegex(fetch_files.FetchError, "plain file name"):
            fetch_files.load_manifest(manifest)

    def test_every_manifest_names_files_the_apps_look_for(self) -> None:
        doom = {file.name for file in fetch_files.load_manifest(APPS / "doom" / "files.json")}
        games = [file.name for file in fetch_files.load_manifest(APPS / "gameboy" / "files.json")]
        self.assertIn("freedoom1.wad", doom)
        self.assertTrue(games and all(name.endswith(".gb") for name in games))


if __name__ == "__main__":
    unittest.main()
