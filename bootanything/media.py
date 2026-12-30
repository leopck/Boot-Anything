"""USB sticks, and files for a computer's own disk, that open Boot-Anything's menu without network boot.

A stick is a disk image with a GPT partition table and one FAT32 EFI system partition:

    EFI/BOOT/BOOTX64.EFI     iPXE with its own network drivers (ipxe.efi from ipxe/build.sh)
    EFI/BOOT/autoexec.ipxe   finds the Boot-Anything server and opens its menu

UEFI firmware starts EFI/BOOT/BOOTX64.EFI from any removable disk, and iPXE runs the
autoexec.ipxe that it finds next to itself. The same two files, copied into a folder on a
computer's own EFI system partition, work from there as well.

Everything is written here in Python, so that making a stick needs no root, no mtools and no
mkfs on either Linux or macOS.
"""

from __future__ import annotations

import re
import secrets
import struct
import time
import uuid
import zlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import BinaryIO

SECTOR_BYTES = 512
IMAGE_BYTES = 64 * 1024 * 1024
"""FAT32 needs at least 65525 clusters, about 33 MB; 64 MB is the next round size."""
PARTITION_START = 2048
"""1 MiB, where every partitioning tool starts the first partition."""
LOADER_PATH = "EFI/BOOT/BOOTX64.EFI"
SCRIPT_PATH = "EFI/BOOT/autoexec.ipxe"
VOLUME_LABEL = "BOOT-ANY"
MENU_TIMEOUT_MS = 20_000
"""How long one address may take to send the menu, including a TLS handshake over the internet."""
RETRY_TIMEOUT_MS = 60_000
"""How long the stick waits for a key after it found no server, before the computer goes on to its disk."""
BASE_URL = re.compile(r"https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?(/[A-Za-z0-9._~%@-]+)*")
"""Only characters that need no quoting in an iPXE script; the token alphabet of remote.py fits."""

_ESP_TYPE = uuid.UUID("c12a7328-f81f-11d2-ba4b-00a0c93ec93b")
_GPT_ENTRIES = 128
_GPT_ENTRY_BYTES = 128
_GPT_ENTRY_SECTORS = _GPT_ENTRIES * _GPT_ENTRY_BYTES // SECTOR_BYTES
_FAT_RESERVED_SECTORS = 32
_FAT_COPIES = 2
_FAT_END_OF_CHAIN = 0x0FFFFFFF
_ATTRIBUTE_DIRECTORY = 0x10
_ATTRIBUTE_ARCHIVE = 0x20
_ATTRIBUTE_VOLUME_LABEL = 0x08
_ATTRIBUTE_LONG_NAME = 0x0F
_SHORT_NAME_CHARACTERS = re.compile(r"[A-Z0-9_$~!#%&'()@^`{}-]+")

# Older BIOS computers run this instead of booting: it prints the message, waits for a key and
# asks the BIOS for the next boot device (int 18h).
_BIOS_MESSAGE = b"This Boot-Anything stick needs a UEFI computer. Press a key to go on.\r\n\0"
_BIOS_CODE = bytes.fromhex(
    "31c0"      # xor ax, ax
    "8ed8"      # mov ds, ax
    "be1f7c"    # mov si, 0x7c1f (the message, right after this code)
    "fc"        # cld
    "ac"        # lodsb
    "84c0"      # test al, al
    "7409"      # jz +9
    "b40e"      # mov ah, 0x0e
    "bb0700"    # mov bx, 7
    "cd10"      # int 0x10
    "ebf2"      # jmp back to lodsb
    "31c0"      # xor ax, ax
    "cd16"      # int 0x16: wait for a key
    "cd18"      # int 0x18: next boot device
    "f4"        # hlt
    "ebfd"      # jmp back to hlt
) + _BIOS_MESSAGE


class MediaError(ValueError):
    """Something that cannot go on a stick, explained for the person at the website."""


@dataclass(frozen=True)
class Servers:
    """Where a stick looks for Boot-Anything, in this order."""

    bases: tuple[str, ...]
    """Base URLs of the boot files, such as http://192.168.1.20:8080/boot or an internet link from remote.py."""
    port: int | None = None
    """Boot-Anything's port, to try the server that answers network boot first. None for sticks that must
    only ever use the listed addresses, such as sticks for other places."""

    def __post_init__(self) -> None:
        if not self.bases and self.port is None:
            raise MediaError("Give the stick at least one address of the Boot-Anything server.")
        for base in self.bases:
            if not BASE_URL.fullmatch(base):
                raise MediaError(f"{base} is not an address that the stick can use. Use one like "
                                 "http://192.168.1.20:8080/boot, with no spaces.")
        if self.port is not None and not 0 < self.port < 65536:
            raise MediaError(f"{self.port} is not a port number.")


# The script on the stick


def _attempt(base: str) -> list[str]:
    return [
        f"set base {base}",
        "echo Looking for Boot-Anything at ${base}",
        f"chain --timeout {MENU_TIMEOUT_MS} --autofree ${{base}}/from/${{netX/mac:hexhyp}}/menu.ipxe && exit 1 ||",
    ]


def render_autoexec(servers: Servers, name: str) -> str:
    """The autoexec.ipxe of a stick called `name`.

    The menu exits with success when somebody chooses "Start from disk". The script then fails on
    purpose, so that the firmware goes on to its next boot device, as it does after network boot.
    """
    lines = [
        "#!ipxe",
        f"# Boot-Anything: {_one_line(name)}. It finds the Boot-Anything server and opens its menu. The first",
        "# address that answers wins; add more lines like the ones below if the server moves.",
        ":start",
        "dhcp || goto no_network",
    ]
    if servers.port is not None:
        # dnsmasq's proxy DHCP answer comes from Boot-Anything itself, wherever it is now.
        lines += [
            "isset ${proxydhcp/dhcp-server} || goto listed",
            *_attempt(f"http://${{proxydhcp/dhcp-server}}:{servers.port}/boot"),
            ":listed",
        ]
    for base in servers.bases:
        lines += _attempt(base)
    retry = (f"prompt --timeout {RETRY_TIMEOUT_MS} Press any key to try again. Otherwise this computer starts "
             "from its disk in a minute. && goto start || exit 1")
    lines += [
        "echo",
        "echo Boot-Anything did not answer. Check that the server is on and that this computer has a network cable.",
        retry,
        ":no_network",
        "echo",
        "echo This computer got no network address. Connect a network cable to the router.",
        retry,
    ]
    return "\n".join(lines) + "\n"


def _one_line(text: str) -> str:
    return " ".join(text.split()) or "a stick"


def stick_files(loader: bytes, script: str) -> dict[str, bytes]:
    """The files of a stick, by path. `loader` is ipxe.efi, `script` from render_autoexec()."""
    return {LOADER_PATH: loader, SCRIPT_PATH: script.encode()}


# GPT


def _crc32(data: bytes) -> int:
    return zlib.crc32(data) & 0xFFFFFFFF


def _protective_mbr(total_sectors: int) -> bytes:
    entry = struct.pack("<B3sB3sII", 0, b"\x00\x02\x00", 0xEE, b"\xff\xff\xff", 1,
                        min(total_sectors - 1, 0xFFFFFFFF))
    return _BIOS_CODE.ljust(446, b"\0") + entry + bytes(48) + b"\x55\xaa"


def _gpt_entries(first: int, last: int, partition_id: uuid.UUID) -> bytes:
    name = "EFI system partition".encode("utf-16-le").ljust(72, b"\0")
    entry = _ESP_TYPE.bytes_le + partition_id.bytes_le + struct.pack("<QQQ", first, last, 0) + name
    return entry.ljust(_GPT_ENTRIES * _GPT_ENTRY_BYTES, b"\0")


def _gpt_header(this: int, other: int, entries_at: int, total_sectors: int, disk_id: uuid.UUID, entries: bytes) -> bytes:
    def pack(crc: int) -> bytes:
        return struct.pack(
            "<8sIIIIQQQQ16sQIII", b"EFI PART", 0x00010000, 92, crc, 0, this, other,
            _GPT_ENTRY_SECTORS + 2, total_sectors - _GPT_ENTRY_SECTORS - 2, disk_id.bytes_le,
            entries_at, _GPT_ENTRIES, _GPT_ENTRY_BYTES, _crc32(entries))

    return pack(_crc32(pack(0))).ljust(SECTOR_BYTES, b"\0")


# FAT32


def _dos_time(moment: time.struct_time) -> tuple[int, int]:
    date = (max(moment.tm_year - 1980, 0) << 9) | (moment.tm_mon << 5) | moment.tm_mday
    clock = (moment.tm_hour << 11) | (moment.tm_min << 5) | (moment.tm_sec // 2)
    return date, clock


def _short_entry(name: bytes, attributes: int, cluster: int, size: int, moment: time.struct_time) -> bytes:
    date, clock = _dos_time(moment)
    return struct.pack("<11sBBBHHHHHHHI", name, attributes, 0, 0, clock, date, date, cluster >> 16,
                       clock, date, cluster & 0xFFFF, size)


def _short_name_checksum(name: bytes) -> int:
    total = 0
    for byte in name:
        total = (((total & 1) << 7) + (total >> 1) + byte) & 0xFF
    return total


def _long_name_entries(name: str, short: bytes) -> list[bytes]:
    """VFAT long name entries for `name`, in the order they are stored: last part first."""
    characters = name.encode("utf-16-le")
    count = -(-len(name) // 13)
    padded = (characters + b"\0\0").ljust(count * 26, b"\xff") if len(name) % 13 else characters
    checksum = _short_name_checksum(short)
    entries = []
    for index in range(count):
        part = padded[index * 26:(index + 1) * 26]
        order = (index + 1) | (0x40 if index == count - 1 else 0)
        entries.append(struct.pack("<B10sBBB12sH4s", order, part[:10], _ATTRIBUTE_LONG_NAME, 0, checksum,
                                   part[10:22], 0, part[22:26]))
    return entries[::-1]


def _plain_short_name(name: str) -> bytes | None:
    """The 8.3 name for `name` when it needs no long name, or None."""
    stem, _, extension = name.partition(".")
    is_short = len(stem) <= 8 and len(extension) <= 3 and _SHORT_NAME_CHARACTERS.fullmatch(stem)
    if not is_short or (extension and not _SHORT_NAME_CHARACTERS.fullmatch(extension)):
        return None
    return stem.ljust(8).encode() + extension.ljust(3).encode()


def _short_name_part(text: str, length: int) -> str:
    return "".join(c for c in text.upper() if _SHORT_NAME_CHARACTERS.fullmatch(c))[:length]


def _alias(name: str, taken: set[bytes]) -> bytes:
    """A unique 8.3 name, such as AUTOEX~1.IPX, to go with a long name."""
    stem, _, extension = name.rpartition(".") if "." in name else (name, "", "")
    for number in range(1, 1000):
        suffix = f"~{number}"
        alias = (_short_name_part(stem, 8 - len(suffix)) + suffix).ljust(8) + _short_name_part(extension, 3).ljust(3)
        if alias.encode() not in taken:
            return alias.encode()
    raise MediaError(f"Too many files with names like {name} in one folder.")


_Folder = dict[str, "bytes | _Folder"]


def _tree(files: Mapping[str, bytes]) -> _Folder:
    root: _Folder = {}
    for path, content in files.items():
        *folders, name = path.split("/")
        node = root
        for folder in folders:
            node = node.setdefault(folder, {})
            if not isinstance(node, dict):
                raise MediaError(f"{path} is inside a file.")
        node[name] = content
    return root


class _Fat32:
    """A FAT32 file system with one sector per cluster, as Windows makes it for this size."""

    def __init__(self, sectors: int, first_sector: int) -> None:
        self.sectors = sectors
        self.first_sector = first_sector
        self.fat_sectors = self._fat_size(sectors)
        self.cluster_count = sectors - _FAT_RESERVED_SECTORS - _FAT_COPIES * self.fat_sectors
        if self.cluster_count < 65525:
            raise MediaError("The image is too small for FAT32.")
        self.fat = [0x0FFFFFF8, _FAT_END_OF_CHAIN]
        self.data = bytearray()
        self.moment = time.localtime()

    @staticmethod
    def _fat_size(sectors: int) -> int:
        size = 1
        while True:
            clusters = sectors - _FAT_RESERVED_SECTORS - _FAT_COPIES * size
            needed = -(-(clusters + 2) * 4 // SECTOR_BYTES)
            if needed <= size:
                return size
            size = needed

    def _allocate(self, size: int) -> int:
        count = max(1, -(-size // SECTOR_BYTES))
        first = len(self.fat)
        if first + count > self.cluster_count + 2:
            raise MediaError("The files do not fit on the stick.")
        self.fat += [*range(first + 1, first + count), _FAT_END_OF_CHAIN]
        self.data += bytes(count * SECTOR_BYTES)
        return first

    def _write(self, cluster: int, content: bytes) -> None:
        start = (cluster - 2) * SECTOR_BYTES
        self.data[start:start + len(content)] = content

    def add_root(self, tree: _Folder) -> None:
        """Place the root directory, which must come first, at cluster 2, and everything in it."""
        root = self._allocate(self._directory_bytes(tree))
        label = _short_entry(VOLUME_LABEL.ljust(11).encode(), _ATTRIBUTE_VOLUME_LABEL, 0, 0, self.moment)
        # Entries for ".." name the root as cluster 0.
        self._write(root, label + self._fill(tree, 0))

    @staticmethod
    def _directory_bytes(tree: _Folder) -> int:
        entries = 2  # The volume label in the root, "." and ".." elsewhere; one slot to spare in the root.
        for name in tree:
            entries += 1 + (0 if _plain_short_name(name) else -(-len(name) // 13))
        return (entries + 1) * 32  # A free entry after the last one, for tools that look for it.

    def _fill(self, tree: _Folder, here: int) -> bytes:
        """The entries of the directory `here`, after placing what it contains."""
        entries: list[bytes] = []
        taken: set[bytes] = set()
        for name, content in tree.items():
            if isinstance(content, dict):
                child = self._allocate(self._directory_bytes(content))
                dots = (_short_entry(b".".ljust(11), _ATTRIBUTE_DIRECTORY, child, 0, self.moment)
                        + _short_entry(b"..".ljust(11), _ATTRIBUTE_DIRECTORY, here, 0, self.moment))
                self._write(child, dots + self._fill(content, child))
                attributes, size = _ATTRIBUTE_DIRECTORY, 0
            else:
                child = self._allocate(len(content)) if content else 0
                if content:
                    self._write(child, content)
                attributes, size = _ATTRIBUTE_ARCHIVE, len(content)
            short = _plain_short_name(name)
            if short is None:
                short = _alias(name, taken)
                entries += _long_name_entries(name, short)
            taken.add(short)
            entries.append(_short_entry(short, attributes, child, size, self.moment))
        return b"".join(entries)

    def boot_sector(self, volume_id: int) -> bytes:
        bpb = struct.pack(
            "<3s8sHBHBHHBHHHIIIHHIHH12sBBBI11s8s", b"\xeb\x58\x90", b"MSWIN4.1", SECTOR_BYTES, 1,
            _FAT_RESERVED_SECTORS, _FAT_COPIES, 0, 0, 0xF8, 0, 63, 255, self.first_sector, self.sectors,
            self.fat_sectors, 0, 0, 2, 1, 6, bytes(12), 0x80, 0, 0x29, volume_id,
            VOLUME_LABEL.ljust(11).encode(), b"FAT32   ")
        return bpb.ljust(510, b"\0") + b"\x55\xaa"

    def info_sector(self) -> bytes:
        free = self.cluster_count + 2 - len(self.fat)
        return (struct.pack("<I480sIII", 0x41615252, bytes(480), 0x61417272, free, len(self.fat))
                + bytes(12) + struct.pack("<I", 0xAA550000))

    def reserved_region(self) -> bytes:
        boot = self.boot_sector(secrets.randbits(32))
        signature_only = bytes(510) + b"\x55\xaa"
        sectors = [bytes(SECTOR_BYTES)] * _FAT_RESERVED_SECTORS
        sectors[0:3] = [boot, self.info_sector(), signature_only]
        sectors[6:9] = sectors[0:3]  # The backup that BPB_BkBootSec points to.
        return b"".join(sectors)

    def fat_region(self) -> bytes:
        table = struct.pack(f"<{len(self.fat)}I", *self.fat).ljust(self.fat_sectors * SECTOR_BYTES, b"\0")
        return table * _FAT_COPIES


# The image


def image_size() -> int:
    """Size in bytes of every image that write_image() makes, for a Content-Length header."""
    return IMAGE_BYTES


def write_image(output: BinaryIO, files: Mapping[str, bytes]) -> None:
    """Write a USB stick image with `files`, by path, on its EFI system partition.

    It is written front to back, so `output` can be a network connection.
    """
    total = IMAGE_BYTES // SECTOR_BYTES
    # The partition ends on a MiB boundary too, before the backup partition table.
    last = (total - _GPT_ENTRY_SECTORS - 1) // PARTITION_START * PARTITION_START - 1
    fat = _Fat32(last - PARTITION_START + 1, PARTITION_START)
    fat.add_root(_tree(files))
    entries = _gpt_entries(PARTITION_START, last, uuid.uuid4())
    disk_id = uuid.uuid4()

    output.write(_protective_mbr(total))
    output.write(_gpt_header(1, total - 1, 2, total, disk_id, entries))
    output.write(entries)
    _write_zeros(output, (PARTITION_START - 2 - _GPT_ENTRY_SECTORS) * SECTOR_BYTES)
    written = 0
    for region in (fat.reserved_region(), fat.fat_region(), fat.data):
        output.write(region)
        written += len(region)
    backup_entries_at = total - 1 - _GPT_ENTRY_SECTORS
    _write_zeros(output, (backup_entries_at - PARTITION_START) * SECTOR_BYTES - written)
    output.write(entries)
    output.write(_gpt_header(total - 1, 1, backup_entries_at, total, disk_id, entries))


def _write_zeros(output: BinaryIO, count: int) -> None:
    chunk = memoryview(bytes(min(count, 1 << 20)))
    while count > 0:
        output.write(chunk[:count])
        count -= len(chunk)


def make_stick(output: BinaryIO, loader: bytes, servers: Servers, name: str) -> None:
    """Write a whole stick called `name` that finds Boot-Anything at `servers`."""
    write_image(output, stick_files(loader, render_autoexec(servers, name)))


def local_bases(addresses: Sequence[str], port: int) -> tuple[str, ...]:
    """Base URLs for this server's addresses on the local network."""
    return tuple(f"http://{address}:{port}/boot" for address in addresses)
