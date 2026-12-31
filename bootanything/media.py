"""USB sticks, and files for a computer's own disk, that start Boot-Anything without network boot.

A stick is a disk image with a GPT partition table and one FAT32 EFI system partition. There are two
kinds. The small one opens the network boot menu:

    EFI/BOOT/BOOTX64.EFI     iPXE with its own network drivers (ipxe.efi from ipxe/build.sh)
    EFI/BOOT/autoexec.ipxe   finds the Boot-Anything server and opens its menu

The other one starts Boot-Anything Linux, with the web browser, cloud sign-in and Wi-Fi:

    EFI/BOOT/BOOTX64.EFI     boot-anything-linux.efi from linux/build.py
    EFI/BOOT/wifi.img        drivers of Wi-Fi cards, and
    EFI/BOOT/browser.img     the browser; the .efi file accepts only the images it was built with
    EFI/BOOT/boot-anything-linux.txt   settings, which the person can edit

UEFI firmware starts EFI/BOOT/BOOTX64.EFI from any removable disk, and iPXE runs the
autoexec.ipxe that it finds next to itself. The same two files, copied into a folder on a
computer's own EFI system partition, work from there as well.

Everything is written here in Python, so that making a stick needs no root, no mtools and no
mkfs on either Linux or macOS.
"""

from __future__ import annotations

import re
import secrets
import shutil
import struct
import time
import uuid
import zlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Union

SECTOR_BYTES = 512
MIB = 1024 * 1024
MIN_IMAGE_BYTES = 64 * MIB
"""FAT32 needs at least 65525 clusters, about 33 MB; 64 MB is the next round size."""
SPARE_BYTES = 16 * MIB
"""For the partition and allocation tables, and for settings that a computer stores on its stick."""
PARTITION_START = 2048
"""1 MiB, where every partitioning tool starts the first partition."""
LOADER_PATH = "EFI/BOOT/BOOTX64.EFI"
SCRIPT_PATH = "EFI/BOOT/autoexec.ipxe"
LINUX_LOADER = "boot-anything-linux.efi"
LINUX_IMAGES = ("wifi.img", "browser.img")
LINUX_SETTINGS_PATH = "EFI/BOOT/boot-anything-linux.txt"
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
_FAT_MIN_CLUSTERS = 65525
"""With fewer clusters, firmware takes the file system for FAT16."""
_FAT_MAX_SECTORS_PER_CLUSTER = 64
_FAT_END_OF_CHAIN = 0x0FFFFFFF
_FAT_MAX_FILE_BYTES = (1 << 32) - 1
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


def stick_files(loader: Content, script: str) -> dict[str, Content]:
    """The files of a stick, by path. `loader` is ipxe.efi, `script` from render_autoexec()."""
    return {LOADER_PATH: loader, SCRIPT_PATH: script.encode()}


def render_linux_settings(server: str = "") -> str:
    """The settings file of a Linux stick. `server` is an address such as 192.168.1.20:8080."""
    return "\n".join([
        "# Settings of this Boot-Anything stick. Remove the # in front of a line to use it.",
        "# Anyone who has the stick can read this file.",
        "",
        "# What starts by itself: browser, cloud or menu",
        "# start = browser",
        "# page = https://example.org/",
        "",
        "# Wi-Fi to join without asking",
        "# network = Name of the network",
        "# password = its password",
        "",
        "# The Boot-Anything server, as its website shows it",
        f"server = {server}" if server else "# server = 192.168.1.20:8080",
    ]) + "\n"


def linux_stick_files(folder: Path, settings: str, loader: Path | None = None) -> dict[str, Content]:
    """The files of a stick with Boot-Anything Linux from `folder`. `loader` replaces its .efi file, for a signed copy."""
    needed = [folder / name for name in (LINUX_LOADER, *LINUX_IMAGES)]
    if missing := [path.name for path in needed if not path.is_file()]:
        raise MediaError(f"The stick cannot be made without {' and '.join(missing)}. "
                         "Add the web browser under Settings, and wait until it is downloaded.")
    images: dict[str, Content] = {f"EFI/BOOT/{name}": folder / name for name in LINUX_IMAGES}
    return {LOADER_PATH: loader or folder / LINUX_LOADER, LINUX_SETTINGS_PATH: settings.encode(), **images}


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


Content = Union[bytes, Path]
"""What is in a file on the stick, or where that is. Large files are copied while the image is written."""
_Folder = dict[str, "Content | _Folder"]


def _length(content: Content) -> int:
    return content.stat().st_size if isinstance(content, Path) else len(content)


def _tree(files: Mapping[str, Content]) -> _Folder:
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
    """A FAT32 file system whose files are stored in one piece each, in the order they are added.

    Clusters are as large as FAT32 allows for the size, because firmware follows the list of
    clusters one by one when it loads a file.
    """

    def __init__(self, sectors: int, first_sector: int) -> None:
        self.sectors = sectors
        self.first_sector = first_sector
        self.sectors_per_cluster = _FAT_MAX_SECTORS_PER_CLUSTER
        while self._measure() < _FAT_MIN_CLUSTERS:
            if self.sectors_per_cluster == 1:
                raise MediaError("The image is too small for FAT32.")
            self.sectors_per_cluster //= 2
        self.fat = [0x0FFFFFF8, _FAT_END_OF_CHAIN]
        self.contents: dict[int, Content] = {}
        self.moment = time.localtime()

    @property
    def cluster_bytes(self) -> int:
        return self.sectors_per_cluster * SECTOR_BYTES

    def _measure(self) -> int:
        """Set the sizes of the regions for this cluster size, and return the number of clusters."""
        self.fat_sectors = 1
        while True:
            tables = _FAT_RESERVED_SECTORS + _FAT_COPIES * self.fat_sectors
            # Files start on 4 KB boundaries, as flash memory likes it.
            self.reserved_sectors = _FAT_RESERVED_SECTORS + -tables % 8
            space = self.sectors - self.reserved_sectors - _FAT_COPIES * self.fat_sectors
            self.cluster_count = space // self.sectors_per_cluster
            needed = -(-(self.cluster_count + 2) * 4 // SECTOR_BYTES)
            if needed <= self.fat_sectors:
                return self.cluster_count
            self.fat_sectors = needed

    def _allocate(self, size: int) -> int:
        count = max(1, -(-size // self.cluster_bytes))
        first = len(self.fat)
        if first + count > self.cluster_count + 2:
            raise MediaError("The files do not fit on the stick.")
        self.fat += [*range(first + 1, first + count), _FAT_END_OF_CHAIN]
        return first

    def add_root(self, tree: _Folder) -> None:
        """Place the root directory, which must come first, at cluster 2, and everything in it."""
        root = self._allocate(self._directory_bytes(tree))
        label = _short_entry(VOLUME_LABEL.ljust(11).encode(), _ATTRIBUTE_VOLUME_LABEL, 0, 0, self.moment)
        # Entries for ".." name the root as cluster 0.
        self.contents[root] = label + self._fill(tree, 0)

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
                self.contents[child] = dots + self._fill(content, child)
                attributes, size = _ATTRIBUTE_DIRECTORY, 0
            else:
                size = _length(content)
                if size > _FAT_MAX_FILE_BYTES:
                    raise MediaError(f"{name} is larger than 4 GB, which a stick of this kind cannot store.")
                child = self._allocate(size) if size else 0
                if size:
                    self.contents[child] = content
                attributes = _ATTRIBUTE_ARCHIVE
            short = _plain_short_name(name)
            if short is None:
                short = _alias(name, taken)
                entries += _long_name_entries(name, short)
            taken.add(short)
            entries.append(_short_entry(short, attributes, child, size, self.moment))
        return b"".join(entries)

    def boot_sector(self, volume_id: int) -> bytes:
        bpb = struct.pack(
            "<3s8sHBHBHHBHHHIIIHHIHH12sBBBI11s8s", b"\xeb\x58\x90", b"MSWIN4.1", SECTOR_BYTES,
            self.sectors_per_cluster, self.reserved_sectors, _FAT_COPIES, 0, 0, 0xF8, 0, 63, 255, self.first_sector, self.sectors,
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
        sectors = [bytes(SECTOR_BYTES)] * self.reserved_sectors
        sectors[0:3] = [boot, self.info_sector(), signature_only]
        sectors[6:9] = sectors[0:3]  # The backup that BPB_BkBootSec points to.
        return b"".join(sectors)

    def fat_region(self) -> bytes:
        table = struct.pack(f"<{len(self.fat)}I", *self.fat).ljust(self.fat_sectors * SECTOR_BYTES, b"\0")
        return table * _FAT_COPIES

    def write(self, output: BinaryIO) -> int:
        """Write everything up to the end of the last file, and return how many bytes that is."""
        output.write(self.reserved_region())
        output.write(self.fat_region())
        # Clusters are handed out in ascending order, so this is the order on the disk.
        for cluster in sorted(self.contents):
            _write_content(output, self.contents[cluster], self.cluster_bytes)
        tables = (self.reserved_sectors + _FAT_COPIES * self.fat_sectors) * SECTOR_BYTES
        return tables + (len(self.fat) - 2) * self.cluster_bytes


def _write_content(output: BinaryIO, content: Content, cluster_bytes: int) -> None:
    """Write a file, and zeros up to the end of its last cluster."""
    if isinstance(content, Path):
        length = _length(content)
        with content.open("rb") as file:
            shutil.copyfileobj(file, output, MIB)
            if file.tell() != length:
                raise MediaError(f"{content.name} changed while it was copied. Try again.")
    else:
        length = len(content)
        output.write(content)
    _write_zeros(output, -length % cluster_bytes)


# The image


def image_size(files: Mapping[str, Content]) -> int:
    """Size in bytes of the image that write_image() makes, for a Content-Length header."""
    needed = sum(map(_length, files.values())) + SPARE_BYTES
    return max(MIN_IMAGE_BYTES, -(-needed // MIB) * MIB)


def write_image(output: BinaryIO, files: Mapping[str, Content]) -> None:
    """Write a USB stick image with `files`, by path, on its EFI system partition.

    It is written front to back, so `output` can be a network connection.
    """
    total = image_size(files) // SECTOR_BYTES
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
    written = fat.write(output)
    backup_entries_at = total - 1 - _GPT_ENTRY_SECTORS
    _write_zeros(output, (backup_entries_at - PARTITION_START) * SECTOR_BYTES - written)
    output.write(entries)
    output.write(_gpt_header(total - 1, 1, backup_entries_at, total, disk_id, entries))


def _write_zeros(output: BinaryIO, count: int) -> None:
    chunk = memoryview(bytes(min(count, 1 << 20)))
    while count > 0:
        output.write(chunk[:count])
        count -= len(chunk)


def local_bases(addresses: Sequence[str], port: int) -> tuple[str, ...]:
    """Base URLs for this server's addresses on the local network."""
    return tuple(f"http://{address}:{port}/boot" for address in addresses)
