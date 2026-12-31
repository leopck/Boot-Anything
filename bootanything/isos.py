"""ISO files that somebody puts on this server, and how each one starts over the network.

A disc's own boot loader would look for the disc in a drive, and there is none. So Boot-Anything
starts the kernel itself, and tells it where the rest is in the way that its family of systems
understands. An unknown disc is offered to the computer as a drive that iPXE reads over HTTP. That is
enough for programs that run on the firmware, but Linux loses sight of such a drive as it starts.

Nothing is unpacked: files inside the disc are sent straight out of it, see iso9660.py.
"""

from __future__ import annotations

import hashlib
import logging
import math
import os
import re
import secrets
import shutil
import threading
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO
from urllib.parse import quote

from .catalog import NET_NAME
from .iso9660 import IsoContents, IsoError, IsoFile, read_contents

log = logging.getLogger(__name__)

DISC = "disc.iso"
"""The name under which computers ask for the whole disc."""
TREE = "tree.cpio"
"""The disc's files under /cdrom, as an archive that a kernel unpacks into memory."""
CHUNK_BYTES = 1 << 20
RESERVED_BYTES = 2 * 10 ** 9
"""What an upload leaves free, because network disks fail when the server is full."""
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._()+~-]{0,150}\.iso", re.I)
MAX_CONFIG_BYTES = 1 << 20
MEMORY_FOR_SYSTEM_GB = 2
"""What a system needs besides the files it keeps in memory. An estimate."""


class UploadError(Exception):
    """An upload that cannot be kept, explained for the person at the website."""


@dataclass(frozen=True)
class Start:
    """How to start a disc. In `args`, {files} is the URL of the disc's files and {disc} that of the disc."""

    family: str
    icon: str = "disk"
    kernel: str = ""
    """A path on the disc. Empty for a disc that starts as a drive."""
    initrd: str = ""
    args: str = ""
    memory_bytes: int = 0
    """What the system copies into memory."""
    added: tuple[str, str] | None = None
    """One more file for the kernel to unpack: DISC or TREE, and where it goes. TREE has its own places."""

    @property
    def memory_gb(self) -> int:
        return math.ceil(self.memory_bytes / 1e9 + MEMORY_FOR_SYSTEM_GB) if self.memory_bytes else 0


@dataclass(frozen=True)
class Iso:
    id: str
    file: str
    path: Path
    size: int
    contents: IsoContents | None
    start: Start | None
    note: str = ""
    """Why it cannot start, or what to expect."""
    is_windows: bool = False

    @property
    def label(self) -> str:
        return re.sub(r"[^ -~]|[${}|]", " ", self.path.stem)[:48].strip()


# Recognising discs


def _find(files: Iterable[str], pattern: str) -> list[str]:
    """Paths that match, the shortest first: `vmlinuz` before `vmlinuz-hwe`."""
    return sorted((name for name in files if re.fullmatch(pattern, name, re.I)), key=lambda name: (len(name), name))


def _first(files: Iterable[str], pattern: str) -> str:
    return next(iter(_find(files, pattern)), "")


CONFIG_FILES = r"(?:.*/)?(?:grub|loopback|kernels|isolinux|live|txt|archiso\w*|entries/.*)\.(?:cfg|conf)"
# Options that say where the disc is, which the network start replaces, and those that hide messages.
REPLACED_OPTIONS = re.compile(
    r"(?:root|boot|ip|file|findiso|fromiso|iso-scan/filename|live-media|cdrom-detect/.*|inst\.stage2|inst\.repo|install"
    r"|initrd|BOOT_IMAGE|vga|splash|bgrt\w*|(?:arch|m)iso(?:label|searchuuid|device|_http_srv)|cow_label|cow_device"
    r")(?:=.*)?|quiet|splash|rhgb|---?|toram|persistent|persistence|components|rd\.live\.image|rd\.live\.check")
PLAIN_OPTION = re.compile(r"[\w.,:=/+@%-]+")


def _own_options(read: _Reader, contents: IsoContents, kernel: str) -> str:
    """The options that the disc's own boot menu gives this kernel, without those about finding the disc."""
    for name in _find(contents.files, CONFIG_FILES):
        for line in read(contents.files[name]).splitlines():
            words = line.replace("\t", " ").split()
            # The kernel is on the same line in GRUB's files. Others name it on a line of its own.
            if not words or words[0].lower() not in ("linux", "linuxefi", "$linux", "append", "options"):
                continue
            if words[0].lower().lstrip("$").startswith("linux"):
                if not any(word.lstrip("/").endswith(kernel) for word in words[1:3]):
                    continue
                words = words[1:]
            return " ".join(word for word in words[1:]
                            if PLAIN_OPTION.fullmatch(word) and not REPLACED_OPTIONS.fullmatch(word))
    return ""


class _Reader:
    """Reads small text files of a disc."""

    def __init__(self, file: BinaryIO) -> None:
        self._file = file

    def __call__(self, entry: IsoFile) -> str:
        if entry.size > MAX_CONFIG_BYTES:
            return ""
        return b"".join(_read_part(self._file, *part) for part in entry.parts).decode("utf-8", "replace")


def _read_part(file: BinaryIO, offset: int, length: int) -> bytes:
    file.seek(offset)
    return file.read(length)


def _arch(contents: IsoContents, read: _Reader) -> Start | None:
    """Arch Linux and what is built like it: SystemRescue, EndeavourOS, CachyOS."""
    system = _first(contents.files, r"[^/]+/x86_64/airootfs\.(?:sfs|erofs|img)")
    folder = system.split("/")[0]
    kernel = _first(contents.files, rf"{re.escape(folder)}/boot/x86_64/vmlinuz[^/]*")
    initrd = next((name for name in _find(contents.files, rf"{re.escape(folder)}/boot/x86_64/[^/]+\.img")
                   if "ucode" not in name and "fallback" not in name), "")
    if not system or not kernel or not initrd:
        return None
    options = " ".join(option for option in _own_options(read, contents, kernel).split()
                       if not option.startswith("archisobasedir="))
    return Start("Arch Linux", "arch", kernel, initrd,
                 f"archisobasedir={folder} archiso_http_srv={{files}}/ {NET_NAME} {options}",
                 contents.files[system].size)


def _ubuntu(contents: IsoContents, read: _Reader) -> Start | None:
    """Ubuntu, Linux Mint and others whose system is in the folder casper."""
    kernel = _first(contents.files, r"casper[^/]*/vmlinuz[^/]*")
    initrd = _first(contents.files, r"casper[^/]*/initrd[^/]*")
    if not kernel or not initrd:
        return None
    # Ubuntu renamed url to iso-url, because cloud-init read the old one as well. Mint keeps both names away
    # from cloud-init, which it does not have.
    has_cloud_init = any("server" in name for name in contents.files if name.startswith("casper/"))
    old_name = "" if has_cloud_init else "url={disc} "
    options = _own_options(read, contents, kernel)
    return Start("Ubuntu", "ubuntu", kernel, initrd,
                 f"boot=casper ip=dhcp iso-url={{disc}} {old_name}{MORE_ROOM} {options}", contents.size * 2)


def _debian_live(contents: IsoContents, read: _Reader) -> Start | None:
    """Debian's live systems and what is built like them: Kali, GParted, Clonezilla."""
    system = _first(contents.files, r"live/filesystem\.squashfs") or _first(contents.files, r"live/[^/]+\.squashfs")
    kernel = _first(contents.files, r"live/vmlinuz[^/]*")
    initrd = _first(contents.files, r"live/initrd[^/]*")
    if not system or not kernel or not initrd:
        return None
    # No ip=dhcp here: it asks for an address by itself, and would take "dhcp" for one.
    return Start("Debian live", "debian", kernel, initrd,
                 f"boot=live components fetch={{files}}/{system} {_own_options(read, contents, kernel)}",
                 contents.files[system].size)


def _fedora_live(contents: IsoContents, read: _Reader) -> Start | None:
    """Fedora Workstation, and others whose system is in the folder LiveOS."""
    system = _first(contents.files, r"LiveOS/(?:squashfs|rootfs)\.img")
    kernel = (_first(contents.files, r"images/pxeboot/vmlinuz") or _first(contents.files, r"boot/[^/]+/loader/linux")
              or _first(contents.files, r"boot/(?:[^/]+/)?vmlinuz[^/]*"))
    initrd = (_first(contents.files, r"images/pxeboot/initrd\.img") or _first(contents.files, r"boot/[^/]+/loader/initrd")
              or _first(contents.files, r"boot/(?:[^/]+/)?initr[^/]*"))
    if not system or not kernel or not initrd:
        return None
    return Start("Fedora live", "fedora" if "fedora" in contents.label.lower() else "disk", kernel, initrd,
                 f"root=live:{{files}}/{system} rd.live.image ip=dhcp rd.neednet=1 {_own_options(read, contents, kernel)}",
                 contents.files[system].size)


def _fedora_installer(contents: IsoContents, _: _Reader) -> Start | None:
    """The installer of Fedora, Red Hat, AlmaLinux and Rocky Linux."""
    installer = _first(contents.files, r"images/install\.img")
    kernel = _first(contents.files, r"images/pxeboot/vmlinuz")
    initrd = _first(contents.files, r"images/pxeboot/initrd\.img")
    if not installer or not kernel or not initrd:
        return None
    # A disc with packages is the source of the installation too. The small ones fetch them from the internet.
    has_packages = any(name.endswith("repodata/repomd.xml") for name in contents.files)
    return Start("Fedora or Red Hat installer", "fedora" if "fedora" in contents.label.lower() else "disk", kernel,
                 initrd, "inst.stage2={files}/ ip=dhcp" + (" inst.repo={files}/" if has_packages else ""),
                 contents.files[installer].size)


def _suse_installer(contents: IsoContents, _: _Reader) -> Start | None:
    kernel = _first(contents.files, r"boot/x86_64/loader/linux")
    initrd = _first(contents.files, r"boot/x86_64/loader/initrd")
    if not kernel or not initrd or "suse" not in contents.label.lower():
        return None
    # The small disc has the whole installer in its initrd, and knows where the packages are on the internet.
    installer = contents.files.get("boot/x86_64/root")
    return Start("openSUSE installer", "opensuse", kernel, initrd,
                 "ifcfg=*=dhcp" + (" install={files}/" if installer else ""),
                 installer.size if installer else contents.files[initrd].size)


def _proxmox(contents: IsoContents, _: _Reader) -> Start | None:
    """Proxmox's installers, which look for the disc in memory."""
    if "boot/linux26" not in contents.files or "boot/initrd.img" not in contents.files:
        return None
    return Start("Proxmox installer", "disk", "boot/linux26", "boot/initrd.img",
                 "ro ramdisk_size=16777216 rw splash=silent", contents.size * 2, (DISC, "/proxmox.iso"))


def _debian_installer(contents: IsoContents, _: _Reader) -> Start | None:
    """Debian's installer, which takes a disc whose files are at /cdrom already."""
    kernel = _first(contents.files, r"install\.(?:amd|x86)/vmlinuz")
    initrd = _first(contents.files, r"install\.(?:amd|x86)/initrd\.gz")
    if not kernel or not initrd or ".disk/info" not in contents.files:
        return None
    # Seen with a disc of 0.8 GB: a PC with 4 GB of memory stops at a black screen, and one with 6 GB works.
    return Start("Debian installer", "debian", kernel, initrd, "", contents.size * 4, (TREE, ""))


FAMILIES = (_arch, _ubuntu, _debian_live, _fedora_live, _fedora_installer, _suse_installer, _proxmox,
            _debian_installer)
MORE_ROOM = "initramfs_options=size=90%"
"""The first system in memory may use only half of it, which is little for a whole disc. Linux 6.17 can
change that; older ones ignore this, so the menu still names twice the size of the disc."""
AS_DRIVE = ("Boot-Anything does not know this disc, so it starts as a drive. That works for small tools. Most Linux "
            "systems do not find the rest of themselves that way.")


IS_ALPINE = r"boot/modloop-[^/]+"
ALPINE_NOTE = ("Alpine's disc has no network drivers at the point where it needs them. Add Alpine Linux under Settings "
               "instead: that one is made for starting over the network.")


def recognise(path: Path) -> Iso:
    """Find out how to start an ISO file."""
    size = path.stat().st_size
    iso_id = hashlib.sha256(path.name.encode()).hexdigest()[:10]

    def result(contents: IsoContents | None, start: Start | None, note: str = "", is_windows: bool = False) -> Iso:
        return Iso(iso_id, path.name, path, size, contents, start, note, is_windows)

    try:
        contents = read_contents(path)
        if size < contents.size:
            return result(None, None, "This file is not complete yet.")
        if contents.is_udf and not _find(contents.files, r"(?:casper|live|liveos|arch)/.*"):
            return result(None, None, "This looks like Microsoft's setup disc. Add Windows 11 under Settings, and use "
                          "this file there.", True)
        if _first(contents.files, IS_ALPINE):
            return result(contents, None, ALPINE_NOTE)
        with path.open("rb") as file:
            for family in FAMILIES:
                if start := family(contents, _Reader(file)):
                    return result(contents, start)
    except IsoError as error:
        return result(None, None, str(error))
    return result(contents, Start("Unknown disc"), AS_DRIVE)


# The disc's files as an archive


def _cpio_header(name: str, size: int, inode: int, mode: int) -> bytes:
    raw_name = name.encode() + b"\0"
    fields = (inode, mode, 0, 0, 1, 0, size, 0, 0, 0, 0, len(raw_name), 0)
    header = b"070701" + b"".join(b"%08x" % field for field in fields) + raw_name
    return header + b"\0" * (-len(header) % 4)


def _tree_entries(contents: IsoContents) -> Iterator[tuple[bytes, IsoFile | None]]:
    """The archive in order: a header, and the file after it."""
    folders = {"cdrom"}
    for name in contents.files:
        parts = f"cdrom/{name}".split("/")[:-1]
        folders.update("/".join(parts[:count]) for count in range(1, len(parts) + 1))
    inode = 1
    for folder in sorted(folders):
        yield _cpio_header(folder, 0, inode, 0o040755), None
        inode += 1
    for name, entry in sorted(contents.files.items()):
        yield _cpio_header(f"cdrom/{name}", entry.size, inode, 0o100644), entry
        inode += 1
    yield _cpio_header("TRAILER!!!", 0, 0, 0), None


# A list of pieces is what one download consists of: bytes to send as they are, or the offset and
# length of a part of the ISO file.


def _tree(contents: IsoContents) -> list[bytes | tuple[int, int]]:
    pieces: list[bytes | tuple[int, int]] = []
    for header, entry in _tree_entries(contents):
        pieces.append(header)
        if entry:
            pieces.extend(entry.parts)
            pieces.append(b"\0" * (-entry.size % 4))
    return pieces


def find_pieces(iso: Iso, name: str) -> list[bytes | tuple[int, int]] | None:
    """What a computer gets for `name`: the disc, its archive, or a file on it. None if there is no such file."""
    if name == DISC:
        return [(0, iso.size)]
    if iso.contents is None:
        return None
    if name == TREE:
        return _tree(iso.contents) if iso.start and iso.start.added == (TREE, "") else None
    path = name.removeprefix("files/")
    entry = iso.contents.files.get(path) if name.startswith("files/") else None
    return list(entry.parts) if entry else None


def count_bytes(pieces: list[bytes | tuple[int, int]]) -> int:
    return sum(len(piece) if isinstance(piece, bytes) else piece[1] for piece in pieces)


def read_range(path: Path, pieces: list[bytes | tuple[int, int]], first: int, length: int) -> Iterator[bytes]:
    """`length` bytes from `first` on, of the pieces put together."""
    with path.open("rb") as file:
        for piece in pieces:
            size = len(piece) if isinstance(piece, bytes) else piece[1]
            if first >= size:
                first -= size
                continue
            take = min(size - first, length)
            if isinstance(piece, bytes):
                yield piece[first:first + take]
            else:
                file.seek(piece[0] + first)
                left = take
                while left:
                    chunk = file.read(min(CHUNK_BYTES, left))
                    if not chunk:
                        raise OSError(f"{path.name} became shorter while it was sent")
                    left -= len(chunk)
                    yield chunk
            length -= take
            first = 0
            if not length:
                return


# The folder


class Isos:
    """The ISO files on this server. Files put into the folder by hand show up by themselves."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self._lock = threading.Lock()
        self._known: dict[tuple[str, int, int], Iso] = {}
        for part in folder.glob(".upload-*"):  # Left over from a server that stopped.
            part.unlink()

    def list(self) -> list[Iso]:
        with self._lock:
            known: dict[tuple[str, int, int], Iso] = {}
            for path in sorted(self.folder.glob("*.[iI][sS][oO]"), key=lambda path: path.name.lower()):
                try:
                    status = path.stat()
                    key = (path.name, status.st_size, status.st_mtime_ns)
                    known[key] = self._known.get(key) or recognise(path)
                except OSError as error:
                    log.warning("%s: %s", path.name, error)
            self._known = known
            return list(known.values())

    def startable(self) -> list[Iso]:
        return [iso for iso in self.list() if iso.start]

    def find(self, iso_id: str) -> Iso | None:
        with self._lock:
            found = next((iso for iso in self._known.values() if iso.id == iso_id), None)
        return found or next((iso for iso in self.list() if iso.id == iso_id), None)

    def windows_files(self) -> list[str]:
        return [iso.file for iso in self.list() if iso.is_windows]

    def store(self, name: str, source: BinaryIO, length: int) -> None:
        """Keep an uploaded ISO file. It appears only once it is complete."""
        if not NAME.fullmatch(name):
            raise UploadError("Choose a file whose name ends in .iso and has only letters, digits, spaces and . _ - +")
        if length <= 0:
            raise UploadError("The file is empty.")
        if shutil.disk_usage(self.folder).free - length < RESERVED_BYTES:
            raise UploadError("There is not enough free space on this server for this file.")
        part = self.folder / f".upload-{secrets.token_hex(8)}"
        try:
            with part.open("wb") as file:
                left = length
                while left:
                    chunk = source.read(min(CHUNK_BYTES, left))
                    if not chunk:
                        raise UploadError("The upload stopped too early. Try again.")
                    file.write(chunk)
                    left -= len(chunk)
            os.replace(part, self.folder / name)
        finally:
            part.unlink(missing_ok=True)
        log.info("ISO files: %s was uploaded", name)

    def remove(self, iso_id: str) -> None:
        if iso := self.find(iso_id):
            iso.path.unlink(missing_ok=True)


def disc_url(iso: Iso, name: str = DISC) -> str:
    """Where the menu finds the disc, or another NAME of find_pieces(). iPXE fills in ${iso}."""
    return f"${{iso}}/{iso.id}/{quote(name)}"


def kernel_options(iso: Iso, start: Start) -> str:
    return start.args.replace("{files}", disc_url(iso, "files")).replace("{disc}", disc_url(iso)).strip()
