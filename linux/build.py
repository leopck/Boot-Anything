#!/usr/bin/env python3
"""Build Boot-Anything Linux: a small .efi file and the Wi-Fi firmware it reads on demand.

It starts from a USB stick, from the computer's own EFI partition, or from iPXE, joins the network
by cable or Wi-Fi, and starts the systems of a Boot-Anything server with kexec. Everything in it comes
from Alpine Linux packages, apart from the scripts in rootfs/ and the menu in bdmenu/.

    linux/build.py                       build out/boot-anything-linux.efi and out/wifi.img
    linux/build.py --one-file            put Wi-Fi firmware in the .efi file instead
    linux/build.py --images out/browser.img
                                         include the browser's verification key
    linux/build.py --key data/secureboot/key
                                         also sign it with that key, for Secure Boot
    linux/build.py --test-access-point   add a simulated Wi-Fi access point, for testing in QEMU
    linux/build.py --update              take the current Alpine packages into packages.lock

The same lock gives the same file: archive entries are sorted and dated SOURCE_DATE_EPOCH.
Needs python3 3.14 or newer, rsvg-convert and Pillow (as for ipxe/build.sh), and a compiler for
x86-64: x86_64-linux-gnu-gcc or x86_64-elf-gcc.
"""

from __future__ import annotations

import argparse
import base64
import enum
import fnmatch
import gzip
import hashlib
import io
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zlib
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from bootanything.secureboot import SecureBootError, find_key, sign_image  # noqa: E402

ALPINE = "v3.25"
MIRROR = "https://dl-cdn.alpinelinux.org/alpine"
REPOSITORIES = ("main", "community")
PACKAGE_LIST = HERE / "packages.txt"
LOCK = HERE / "packages.lock"
CACHE = Path(os.environ.get("BOOT_ANYTHING_LINUX_CACHE", HERE / "cache"))
"""Downloaded packages; about 450 MB."""
OUTPUT = HERE / "out" / "boot-anything-linux.efi"
WIFI_IMAGE = "wifi.img"
ZSTD_LEVEL = 15
SOURCE_DATE_EPOCH = int(os.environ.get("SOURCE_DATE_EPOCH", "1767225600"))  # 2026-01-01
KERNEL_PACKAGE = "linux-lts"
STUB = "usr/lib/systemd/boot/efi/linuxx64.efi.stub"
# Alpine's kernel turns kexec off unless told otherwise, and starting the next system is what this
# Linux is for. It also leaves the firmware's logo on the screen until something prints text, which
# hides everything that bdmenu draws; nodefer makes it take the screen over at once.
COMMON_OPTIONS = "fbcon=nodefer rdinit=/init kexec_load_disabled=0 usb-storage.delay_use=0"
COMMAND_LINE = f"console=tty0 quiet loglevel=3 {COMMON_OPTIONS}"
TEST_COMMAND_LINE = f"console=ttyS0 console=tty0 loglevel=6 {COMMON_OPTIONS}"
USER_AGENT = "Boot-Anything (+https://github.com/leopck/Boot-Anything)"
TIMEOUT_S = 60

# Kernel modules: everything under these paths, and what they depend on. Wi-Fi and wired network
# adapters of PCs, keyboards, and the disks that a settings file can be on.
RADIO_PATHS = ("drivers/net/wireless/", "net/wireless/", "net/mac80211/", "net/rfkill/")
MODULE_PATHS = (
    *RADIO_PATHS,
    "drivers/net/ethernet/intel/e1000", "drivers/net/ethernet/intel/igb/", "drivers/net/ethernet/intel/igc/",
    "drivers/net/ethernet/realtek/", "drivers/net/ethernet/broadcom/tg3", "drivers/net/ethernet/broadcom/bnx2.",
    "drivers/net/ethernet/marvell/sky2", "drivers/net/ethernet/atheros/", "drivers/net/ethernet/aquantia/",
    "drivers/net/ethernet/amd/", "drivers/net/usb/", "drivers/net/virtio_net",
    "drivers/usb/host/", "drivers/usb/storage/", "drivers/usb/core/", "drivers/usb/common/",
    "drivers/hid/hid-generic", "drivers/hid/usbhid/", "drivers/hid/i2c-hid/", "drivers/input/keyboard/atkbd",
    "drivers/input/serio/", "drivers/nvme/host/nvme", "drivers/ata/ahci", "drivers/ata/libahci",
    "drivers/scsi/sd_mod", "drivers/mmc/host/sdhci", "drivers/mmc/core/", "drivers/virtio/",
    "drivers/block/virtio_blk", "drivers/scsi/virtio_scsi", "fs/fat/", "fs/nls/nls_cp437", "fs/nls/nls_iso8859-1",
    "fs/efivarfs/", "fs/squashfs/", "fs/overlayfs/", "drivers/block/loop", "drivers/md/dm-verity.",
    "net/bridge/", "net/packet/", "crypto/", "lib/crypto/", "arch/x86/crypto/",
)
# Wi-Fi chips of access points and routers, not of PCs.
MODULE_EXCLUDES = (
    "drivers/net/wireless/mediatek/mt76/mt7915/", "drivers/net/wireless/mediatek/mt76/mt7996/",
    "drivers/net/wireless/ath/ath11k/ath11k_ahb", "drivers/net/wireless/ath/ath12k/ath12k_ahb",
)


@dataclass(frozen=True)
class Vendor:
    name: str
    packages: tuple[str, ...]
    patterns: tuple[str, ...]
    """Firmware paths under lib/firmware/ to keep, as shell patterns."""
    excludes: tuple[str, ...] = ()


VENDORS = (
    Vendor("Intel", ("linux-firmware-intel",), ("intel/iwlwifi/iwlwifi-*", "iwlwifi-*")),
    Vendor("Realtek", ("linux-firmware-rtlwifi", "linux-firmware-rtw88", "linux-firmware-rtw89"),
           ("rtlwifi/*", "rtw88/*", "rtw89/*")),
    Vendor("MediaTek", ("linux-firmware-mediatek",), ("mediatek/*", "mt7*"),
           ("mediatek/BT_*", "*mt7915*", "*mt7916*", "*mt7981*", "*mt7986*", "*mt7988*", "*mt7990*", "*mt7992*",
            "*mt7996*", "mediatek/mt8*", "mediatek/sof*", "mediatek/*vpu*", "mediatek/*scp*")),
    # Only the chips that PCs have; the rest are in access points.
    Vendor("Qualcomm", ("linux-firmware-ath9k_htc", "linux-firmware-ath10k", "linux-firmware-ath11k",
                        "linux-firmware-ath12k"),
           ("ath9k_htc/*", "htc_*", "ath10k/QCA6174/*", "ath10k/QCA9377/*", "ath10k/QCA988X/*",
            "ath10k/QCA9887/*", "ath11k/WCN6855/*", "ath11k/QCA6390/*", "ath12k/WCN7850/*")),
    # PCIe and USB cards; SDIO ones sit on small Arm boards.
    Vendor("Broadcom", ("linux-firmware-brcm",), ("brcm/brcmfmac*-pcie*", "brcm/brcmfmac*-usb*")),
)
WIRED = Vendor("Realtek Ethernet", ("linux-firmware-rtl_nic",), ("rtl_nic/*",))
VENDOR_NAMES = tuple(vendor.name.lower() for vendor in VENDORS)
IWLWIFI_NAME = re.compile(r"iwlwifi-(.+)-(c?)(\d+)\.ucode")
# Programs, by package: paths in the package.
PROGRAMS = {
    "wpa_supplicant": ("sbin/wpa_supplicant", "sbin/wpa_cli"),
    "kexec-tools": ("usr/sbin/kexec",),
    "jq": ("usr/bin/jq",),
    "curl": ("usr/bin/curl",),
    "ca-certificates-bundle": ("etc/ssl/certs/ca-certificates.crt",),
    "device-mapper": ("sbin/dmsetup",),
}
TEST_PROGRAMS = {"hostapd": ("usr/sbin/hostapd",)}
LIBRARIES = ("musl", "libnl3", "libssl3", "libcrypto3", "dbus-libs", "pcsc-lite-libs", "xz-libs", "zlib",
             "zstd-libs", "oniguruma", "libcurl", "c-ares", "nghttp2-libs", "libpsl", "libidn2",
             "libunistring", "brotli-libs", "device-mapper-libs")
BUILD_ONLY = ("musl-dev", "linux-headers", "systemd-efistub")
TEST_ONLY = ("hostapd",)


class BuildError(Exception):
    pass


# Packages


@dataclass(frozen=True)
class Package:
    repository: str
    name: str
    version: str
    sha256: str

    @property
    def filename(self) -> str:
        return f"{self.name}-{self.version}.apk"

    @property
    def url(self) -> str:
        return f"{MIRROR}/{ALPINE}/{self.repository}/x86_64/{self.filename}"


def _download(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
        return response.read()


def read_names(path: Path = PACKAGE_LIST) -> list[str]:
    lines = (line.split("#", 1)[0].strip() for line in path.read_text().splitlines())
    return [line for line in lines if line]


def read_lock(path: Path = LOCK) -> dict[str, Package]:
    if not path.exists():
        raise BuildError(f"{path} is missing. Run the builder with --update first.")
    packages = {}
    for line in path.read_text().splitlines():
        if line and not line.startswith("#"):
            repository, name, version, sha256 = line.split()
            packages[name] = Package(repository, name, version, sha256)
    return packages


def gzip_members(data: bytes) -> list[bytes]:
    """The compressed gzip members of an .apk file: signature, control and data."""
    members = []
    while data:
        decompressor = zlib.decompressobj(31)
        decompressor.decompress(data)
        used = len(data) - len(decompressor.unused_data)
        members.append(data[:used])
        data = decompressor.unused_data
    return members


def read_index(repository: str) -> dict[str, dict[str, str]]:
    archive = tarfile.open(fileobj=io.BytesIO(_download(f"{MIRROR}/{ALPINE}/{repository}/x86_64/APKINDEX.tar.gz")))
    member = archive.extractfile("APKINDEX")
    assert member is not None
    entries = {}
    for block in member.read().decode().split("\n\n"):
        fields: dict[str, str] = {}
        for line in block.splitlines():
            key, _, value = line.partition(":")
            fields.setdefault(key, value)
        if "P" in fields:
            entries[fields["P"]] = fields
    return entries


def lock_packages(names: Sequence[str], path: Path, title: str) -> None:
    """Record the current version of each package. The index comes over HTTPS from Alpine's mirror,
    and each package must match the checksum of its control part that the index lists."""
    indexes = {repository: read_index(repository) for repository in REPOSITORIES}
    lines = [title, "# repository name version sha256"]
    for name in names:
        repository = next((r for r in REPOSITORIES if name in indexes[r]), None)
        if repository is None:
            raise BuildError(f"Alpine {ALPINE} has no package called {name}.")
        entry = indexes[repository][name]
        package = Package(repository, name, entry["V"], "")
        data = _download(package.url)
        control = hashlib.sha1(gzip_members(data)[1]).digest()
        if entry["C"] != "Q1" + base64.b64encode(control).decode():
            raise BuildError(f"{package.filename} does not match Alpine's index.")
        cached = CACHE / package.filename
        cached.parent.mkdir(parents=True, exist_ok=True)
        cached.write_bytes(data)
        lines.append(f"{repository} {name} {entry['V']} {hashlib.sha256(data).hexdigest()}")
        print(f"  {name} {entry['V']}")
    path.write_text("\n".join(lines) + "\n")


def update_lock() -> None:
    lock_packages(read_names(), LOCK, f"# Alpine Linux {ALPINE}, x86_64. Written by linux/build.py --update.")


def fetch(package: Package) -> Path:
    path = CACHE / package.filename
    if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != package.sha256:
        print(f"  downloading {package.filename}")
        data = _download(package.url)
        if hashlib.sha256(data).hexdigest() != package.sha256:
            raise BuildError(f"{package.filename} does not match packages.lock.")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return path


@dataclass(frozen=True)
class Member:
    path: str
    mode: int
    data: bytes = b""
    target: str = ""
    """For a symbolic link."""

    @property
    def is_link(self) -> bool:
        return bool(self.target)


def read_apk(path: Path) -> tuple[dict[str, Member], dict[str, str]]:
    """The files and links of a package, and the fields of its .PKGINFO."""
    members = {}
    info: dict[str, str] = {}
    with tarfile.open(fileobj=io.BytesIO(gzip.decompress(path.read_bytes())), ignore_zeros=True) as archive:
        for entry in archive:
            if entry.name == ".PKGINFO":
                text = archive.extractfile(entry).read().decode()  # type: ignore[union-attr]
                for line in text.splitlines():
                    key, _, value = line.partition(" = ")
                    info.setdefault(key, value)
            elif entry.name.startswith("."):
                continue
            elif entry.issym():
                members[entry.name] = Member(entry.name, 0o777, target=entry.linkname)
            elif entry.isfile():
                members[entry.name] = Member(entry.name, entry.mode, archive.extractfile(entry).read())  # type: ignore[union-attr]
    return members, info


# The initramfs


class Kind(enum.Enum):
    FILE = stat.S_IFREG
    DIRECTORY = stat.S_IFDIR
    LINK = stat.S_IFLNK


@dataclass
class Tree:
    """Files of the initramfs by path, without the leading slash."""

    entries: dict[str, tuple[Kind, int, bytes]] = field(default_factory=dict)

    def add_directories(self, path: str) -> None:
        parts = path.split("/")[:-1]
        for index in range(1, len(parts) + 1):
            self.entries.setdefault("/".join(parts[:index]), (Kind.DIRECTORY, 0o755, b""))

    def add(self, path: str, data: bytes, mode: int = 0o644) -> None:
        self.add_directories(path)
        self.entries[path] = (Kind.FILE, mode & 0o7777, data)

    def add_link(self, path: str, target: str) -> None:
        self.add_directories(path)
        self.entries[path] = (Kind.LINK, 0o777, target.encode())

    def add_member(self, member: Member, path: str = "") -> None:
        if member.is_link:
            self.add_link(path or member.path, member.target)
        else:
            self.add(path or member.path, member.data, member.mode)

    def size(self, prefix: str) -> int:
        return sum(len(data) for path, (_, _, data) in self.entries.items() if path.startswith(prefix))


def cpio(tree: Tree) -> bytes:
    """A newc archive with fixed owners and dates, in path order."""
    output = io.BytesIO()

    def write(number: int, name: str, mode: int, data: bytes) -> None:
        encoded = name.encode() + b"\0"
        fields = (number, mode, 0, 0, 1, SOURCE_DATE_EPOCH, len(data), 0, 0, 0, 0, len(encoded), 0)
        header = b"070701" + b"".join(b"%08X" % value for value in fields)
        output.write(header + encoded + b"\0" * (-(len(header) + len(encoded)) % 4))
        output.write(data + b"\0" * (-len(data) % 4))

    for number, path in enumerate(sorted(tree.entries), 1):
        kind, mode, data = tree.entries[path]
        write(number, path, kind.value | mode, data)
    write(0, "TRAILER!!!", 0, b"")
    return output.getvalue()


def compress(archive: bytes) -> bytes:
    from compression import zstd

    return zstd.compress(archive, level=ZSTD_LEVEL)


# What goes into it


def module_closure(modules_dep: str, chosen: set[str]) -> set[str]:
    """`chosen` and every module that one of them needs, as paths relative to the module folder."""
    depends = {}
    for line in modules_dep.splitlines():
        module, _, needed = line.partition(":")
        depends[module] = needed.split()
    result: set[str] = set()
    pending = list(chosen)
    while pending:
        module = pending.pop()
        if module not in result:
            result.add(module)
            pending.extend(depends.get(module, ()))
    return result


def is_chosen_module(path: str) -> bool:
    relative = path.split("/", 1)[1]  # Without "kernel/".
    return relative.startswith(MODULE_PATHS) and not relative.startswith(MODULE_EXCLUDES)


def add_modules(tree: Tree, members: dict[str, Member], is_chosen: Callable[[str], bool]) -> tuple[str, set[str]]:
    """Add unpacked drivers and their lookup tables. Return the kernel version and Alpine module paths."""
    folder = next(path for path in members if path.endswith("/modules.dep")).rsplit("/", 1)[0]
    version = folder.rsplit("/", 1)[1]
    modules_dep = members[f"{folder}/modules.dep"].data.decode()
    paths = (line.partition(":")[0] for line in modules_dep.splitlines())
    chosen = {path for path in paths if is_chosen(path)}
    modules = module_closure(modules_dep, chosen)
    unpacked = {module: module.removesuffix(".gz") for module in modules}
    for module, name in unpacked.items():
        tree.add(f"lib/modules/{version}/{name}", gzip.decompress(members[f"{folder}/{module}"].data))
    dep_lines = []
    for line in modules_dep.splitlines():
        module, _, needed = line.partition(":")
        if module in modules:
            dep_lines.append(f"{unpacked[module]}:" + "".join(f" {unpacked[n]}" for n in needed.split()))
    tree.add(f"lib/modules/{version}/modules.dep", ("\n".join(sorted(dep_lines)) + "\n").encode())
    names = {Path(module).name.split(".")[0].replace("-", "_") for module in modules}
    aliases = [line for line in members[f"{folder}/modules.alias"].data.decode().splitlines()
               if line.startswith("alias ") and line.split()[-1].replace("-", "_") in names]
    tree.add(f"lib/modules/{version}/modules.alias", ("\n".join(aliases) + "\n").encode())
    for name in ("modules.builtin", "modules.builtin.modinfo", "modules.softdep", "modules.order"):
        if f"{folder}/{name}" in members:
            tree.add(f"lib/modules/{version}/{name}", members[f"{folder}/{name}"].data)
    return version, modules


def defer_radios(tree: Tree, folder: str, modules: set[str], target: Tree | None) -> None:
    """Move only modules not needed by a cable, keyboard, disk or the test access point."""
    dep = tree.entries[f"{folder}/modules.dep"][2].decode()
    names = {m.removesuffix(".gz") for m in modules}
    early = {m for m in names if is_chosen_module(m) and not m.removeprefix("kernel/").startswith(RADIO_PATHS)}
    if "bin/boot-anything-test-ap" in tree.entries:
        early.update(m for m in names if m.endswith("/mac80211_hwsim.ko"))
    for module in names - module_closure(dep, early):
        path = f"{folder}/{module}"
        if target is not None:
            _, mode, data = tree.entries[path]
            target.add(path, data, mode)
        tree.add_link(path, f"/run/wifi/{path}")


def add_kernel(tree: Tree, members: dict[str, Member], radio_files: Tree | None) -> tuple[bytes, str]:
    """Leave links into wifi.img for radio modules, unless everything goes in one file."""
    version, modules = add_modules(tree, members, is_chosen_module)
    folder = f"lib/modules/{version}"
    if radio_files is not tree:
        defer_radios(tree, folder, modules, radio_files)
    # PCI and USB aliases begin with the vendor and product IDs. modprobe still checks
    # the complete alias after the radio drivers become available.
    wireless = {Path(m).name.split(".")[0].replace("-", "_") for m in modules if "/drivers/net/wireless/" in m}
    aliases = tree.entries[f"{folder}/modules.alias"][2].decode().splitlines()
    radios = {alias.partition("*")[0] for _, alias, name in map(str.split, aliases) if name.replace("-", "_") in wireless}
    tree.add("etc/boot-anything/radios", ("\n".join(sorted(radios)) + "\n").encode())
    return members["boot/vmlinuz-lts"].data, version


def declared_firmware(tree: Tree) -> set[str]:
    """The firmware names that the modules in `tree` declare."""
    names: set[str] = set()
    for path, (_, _, data) in tree.entries.items():
        if path.endswith(".ko"):
            names.update(match.decode() for match in re.findall(rb"firmware=([^\0]+)", data))
    return names


def iwlwifi_version(name: str) -> tuple[str, int] | None:
    """The family and interface version of an Intel firmware file; "c" versions are the newer kind."""
    match = IWLWIFI_NAME.fullmatch(name.removesuffix(".zst"))
    return (match[1], (1000 if match[2] else 0) + int(match[3])) if match else None


def choose_iwlwifi(names: set[str], declared: set[str]) -> set[str]:
    """For each family, the newest firmware that the driver can use.

    The driver declares the newest version it knows, and tries that and then older ones. Newer
    files would be useless, and older ones are never reached.
    """
    limits: dict[str, int] = {}
    for name in declared:
        version = iwlwifi_version(name)
        if version:
            limits[version[0]] = max(limits.get(version[0], 0), version[1])
    best: dict[str, tuple[int, str]] = {}
    for name in names:
        version = iwlwifi_version(name)
        if version and version[1] <= limits.get(version[0], -1) and version[1] > best.get(version[0], (-1, ""))[0]:
            best[version[0]] = (version[1], name)
    return {name for name in names if iwlwifi_version(name) is None} | {name for _, name in best.values()}


def add_firmware(tree: Tree, vendor: Vendor, packages: dict[str, dict[str, Member]], declared: set[str]) -> None:
    candidates: dict[str, Member] = {}
    for name in vendor.packages:
        for path, member in packages[name].items():
            relative = path.removeprefix("lib/firmware/") if path.startswith("lib/firmware/") else ""
            if (relative and any(fnmatch.fnmatch(relative, pattern) for pattern in vendor.patterns)
                    and not any(fnmatch.fnmatch(relative, pattern) for pattern in vendor.excludes)):
                candidates[path] = member
    names = {path.rsplit("/", 1)[1] for path in candidates}
    if vendor.name == "Intel":
        names = choose_iwlwifi(names, declared)
    kept = [path for path in candidates if path.rsplit("/", 1)[1] in names]
    # A kept link needs what it points to.
    for path in list(kept):
        member = candidates[path]
        if member.is_link:
            target = os.path.normpath(os.path.join(os.path.dirname(path), member.target))
            if target in candidates and target not in kept:
                kept.append(target)
    for path in sorted(kept):
        tree.add_member(candidates[path])


def add_libraries(tree: Tree, packages: dict[str, dict[str, Member]], names: tuple[str, ...]) -> None:
    for name in names:
        for path, member in packages[name].items():
            if path.startswith("usr/lib/libbrotlienc.so"):
                continue
            if path.startswith(("lib/", "usr/lib/")) and ".so" in path.rsplit("/", 1)[1]:
                tree.add_member(member)


def needed_libraries(program: bytes) -> list[str]:
    """The DT_NEEDED entries of a 64-bit ELF file; empty for static programs and other files."""
    if program[:5] != b"\x7fELF\x02":
        return []
    header_offset, = struct.unpack_from("<Q", program, 0x20)
    header_size, header_count = struct.unpack_from("<HH", program, 0x36)
    loads, dynamic = [], None
    for index in range(header_count):
        kind, _, offset, address, _, size = struct.unpack_from("<IIQQQQ", program, header_offset + index * header_size)
        if kind == 1:  # PT_LOAD
            loads.append((address, offset, size))
        elif kind == 2:  # PT_DYNAMIC
            dynamic = (offset, size)
    if dynamic is None:
        return []
    entries = [struct.unpack_from("<qQ", program, dynamic[0] + position) for position in range(0, dynamic[1], 16)]
    table = next(value for tag, value in entries if tag == 5)  # DT_STRTAB
    table_offset = next(offset + table - address for address, offset, size in loads if address <= table < address + size)
    names = []
    for tag, value in entries:
        if tag == 1:  # DT_NEEDED
            end = program.index(b"\0", table_offset + value)
            names.append(program[table_offset + value:end].decode())
    return names


def check_libraries(tree: Tree) -> None:
    """Every program and library finds the libraries it needs, or the build stops."""
    present = {path.rsplit("/", 1)[1] for path in tree.entries if path.startswith(("lib/", "usr/lib/"))}
    for path, (kind, _, data) in sorted(tree.entries.items()):
        if kind is Kind.FILE and not path.startswith("lib/modules/"):
            missing = [name for name in needed_libraries(data) if name not in present]
            if missing:
                raise BuildError(f"{path} needs {', '.join(missing)}, which no package in packages.txt provides.")


def add_programs(tree: Tree, packages: dict[str, dict[str, Member]], programs: dict[str, tuple[str, ...]]) -> None:
    for name, paths in programs.items():
        for path in paths:
            tree.add_member(packages[name][path])


def add_own_files(tree: Tree, test_access_point: bool) -> None:
    root = HERE / "rootfs"
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        if path.is_file() and (test_access_point or not relative.startswith("bin/boot-anything-test")):
            tree.add(relative, path.read_bytes(), 0o755 if os.access(path, os.X_OK) else 0o644)


def find_compiler() -> str:
    for prefix in ("x86_64-linux-gnu-", "x86_64-alpine-linux-musl-", "x86_64-elf-"):
        if shutil.which(f"{prefix}gcc"):
            return f"{prefix}gcc"
    raise BuildError("No compiler for x86-64 found. Install x86_64-linux-gnu-gcc (Debian, Ubuntu) or "
                     "x86_64-elf-gcc (macOS, Homebrew).")


def build_bdmenu(packages: dict[str, dict[str, Member]], work: Path) -> bytes:
    """Compile the menu against Alpine's own C library, as one static program."""
    sysroot = work / "sysroot"
    for name in ("musl-dev", "linux-headers", "musl", "qrcodegen-dev"):
        for path, member in packages[name].items():
            target = sysroot / path
            target.parent.mkdir(parents=True, exist_ok=True)
            if not member.is_link:
                target.write_bytes(member.data)
    subprocess.run([sys.executable, str(HERE / "bdmenu" / "assets.py"), str(work / "bdmenu_assets.h")], check=True)
    compiler = find_compiler()
    library = sysroot / "usr" / "lib"
    builtin = subprocess.run([compiler, "-print-file-name=include"], capture_output=True, text=True, check=True)
    libgcc = subprocess.run([compiler, "-print-libgcc-file-name"], capture_output=True, text=True, check=True)
    program = work / "bdmenu"
    subprocess.run([
        compiler, "-std=gnu11", "-Os", "-Wall", "-static", "-nostdinc", "-nostdlib", "-fno-stack-protector",
        "-fno-pie", "-no-pie", "-isystem", str(sysroot / "usr" / "include"), "-isystem", builtin.stdout.strip(),
        "-I", str(work), "-Wl,-z,noexecstack", "-Wl,--build-id=none", "-s", "-o", str(program),
        str(library / "crt1.o"), str(library / "crti.o"), str(HERE / "bdmenu" / "bdmenu.c"),
        str(library / "libqrcodegen.a"), str(library / "libc.a"), libgcc.stdout.strip(), str(library / "crtn.o"),
    ], check=True)
    return program.read_bytes()


# The one .efi file


IMAGE_SCN_INITIALIZED_READ = 0x40000040


def _align(value: int, alignment: int) -> int:
    return (value + alignment - 1) // alignment * alignment


def add_sections(stub: bytes, sections: list[tuple[str, bytes]]) -> bytes:
    """`stub`, a UEFI program, with more read-only data sections after its own."""
    image = bytearray(stub)
    pe = struct.unpack_from("<I", image, 0x3C)[0]
    count, optional_size = struct.unpack_from("<H", image, pe + 6)[0], struct.unpack_from("<H", image, pe + 20)[0]
    optional = pe + 24
    section_alignment, file_alignment = struct.unpack_from("<II", image, optional + 32)
    headers_size = struct.unpack_from("<I", image, optional + 60)[0]
    table = optional + optional_size
    if table + 40 * (count + len(sections)) > headers_size:
        raise BuildError("The stub has no room for more sections.")
    end_virtual = end_file = 0
    for index in range(count):
        virtual_size, address, raw_size, raw_offset = struct.unpack_from("<IIII", image, table + 40 * index + 8)
        end_virtual = max(end_virtual, address + virtual_size)
        end_file = max(end_file, raw_offset + raw_size)
    del image[end_file:]
    for name, data in sections:
        address = _align(end_virtual, section_alignment)
        offset = _align(len(image), file_alignment)
        image += b"\0" * (offset - len(image)) + data + b"\0" * (-len(data) % file_alignment)
        header = struct.pack("<8sIIIIIIHHI", name.encode(), len(data), address, _align(len(data), file_alignment),
                             offset, 0, 0, 0, 0, IMAGE_SCN_INITIALIZED_READ)
        image[table + 40 * count:table + 40 * count + 40] = header
        count += 1
        end_virtual = address + len(data)
    struct.pack_into("<H", image, pe + 6, count)
    struct.pack_into("<I", image, optional + 56, _align(end_virtual, section_alignment))
    return bytes(image)


def os_release(kernel_version: str) -> bytes:
    return (f'NAME="Boot-Anything Linux"\nID=boot-anything-linux\nPRETTY_NAME="Boot-Anything Linux (Alpine Linux {ALPINE}, '
            f'kernel {kernel_version})"\n').encode()


# Putting it together


def licences(infos: dict[str, dict[str, str]], used: list[str]) -> bytes:
    lines = ["Files in this initramfs come from these Alpine Linux packages, under these licences.",
             "Their sources are at https://gitlab.alpinelinux.org/alpine/aports and the projects' own sites.", ""]
    lines += [f"{name} {infos[name]['pkgver']}: {infos[name]['license']}" for name in used]
    lines += ["", "bdmenu, /init and /bin/boot-anything-*: Boot-Anything, GPL-2.0-or-later.",
              "The menu's fonts: Figtree and JetBrains Mono, SIL Open Font License 1.1."]
    return ("\n".join(lines) + "\n").encode()


def add_images(tree: Tree, images: list[Path], firmware: Tree, output: Path) -> None:
    from squashfs import write_squashfs
    from verity import VerityError, append_hash_tree, describe

    try:
        roots = {path.name: describe(path) for path in images}
        if firmware.entries:
            entries = {path: (kind.value | mode, data) for path, (kind, mode, data) in firmware.entries.items()}
            write_squashfs(entries, output, SOURCE_DATE_EPOCH)
            roots[WIFI_IMAGE] = append_hash_tree(output)
            print(f"{output}: {output.stat().st_size / 1e6:.1f} MB of Wi-Fi drivers and firmware")
    except VerityError as error:
        raise BuildError(str(error)) from error
    records = []
    for name, root in sorted(roots.items()):
        print(f"{name}: {root.data_blocks} blocks, root sha256 {root.root_hash}")
        records.append(f"{name} {root.root_hash} {root.data_blocks}\n")
    tree.add("etc/images", "".join(records).encode())


def build(*, output: Path, key_folder: Path | None, test_access_point: bool, makers: tuple[str, ...],
          one_file: bool, images: list[Path]) -> None:
    lock = read_lock()
    output.parent.mkdir(parents=True, exist_ok=True)
    external_wifi = any(path.name == WIFI_IMAGE for path in images)
    vendors = [vendor for vendor in VENDORS if not external_wifi and vendor.name.lower() in makers]
    firmware = {name for vendor in VENDORS for name in vendor.packages}
    chosen_firmware = {name for vendor in vendors for name in vendor.packages}
    wanted = [name for name in lock if (test_access_point or name not in TEST_ONLY)
              and (name not in firmware or name in chosen_firmware)]
    contents: dict[str, dict[str, Member]] = {}
    infos: dict[str, dict[str, str]] = {}
    for name in wanted:
        contents[name], infos[name] = read_apk(fetch(lock[name]))
    tree = Tree()
    add_own_files(tree, test_access_point)
    separate = Tree()
    radio_files = tree if one_file or not vendors else separate
    kernel, kernel_version = add_kernel(tree, contents[KERNEL_PACKAGE], None if external_wifi else radio_files)
    declared = declared_firmware(radio_files) if vendors else set()
    add_firmware(tree, WIRED, contents, declared)
    sizes = {}
    for vendor in vendors:
        before = radio_files.size("lib/firmware/")
        add_firmware(radio_files, vendor, contents, declared)
        sizes[vendor.name] = radio_files.size("lib/firmware/") - before
    programs = {**PROGRAMS, **(TEST_PROGRAMS if test_access_point else {})}
    add_libraries(tree, contents, (*LIBRARIES, *programs))
    add_programs(tree, contents, programs)
    tree.add("bin/busybox", contents["busybox-static"]["bin/busybox.static"].data, 0o755)
    add_images(tree, images, separate, output.with_name(WIFI_IMAGE))
    with tempfile.TemporaryDirectory() as temporary:
        tree.add("bin/bdmenu", build_bdmenu(contents, Path(temporary)), 0o755)
    used = [name for name in wanted if name not in BUILD_ONLY]
    notice = contents["qrcodegen-dev"]["usr/include/qrcodegen/qrcodegen.h"].data.split(b"*/", 1)[0] + b"*/\n"
    tree.add("usr/share/licences.txt", licences(infos, used) + notice)
    tree.add("etc/boot-anything/built", f"{SOURCE_DATE_EPOCH}\n".encode())
    tree.add("etc/boot-anything/cloud_apps.json", (HERE.parent / "bootanything/cloud_apps.json").read_bytes())
    for path in ("proc", "sys", "dev", "run", "tmp", "etc/resolv.conf"):
        if path.startswith("etc/"):
            tree.add(path, b"")
        else:
            tree.entries[path] = (Kind.DIRECTORY, 0o755, b"")
    check_libraries(tree)
    initramfs = compress(cpio(tree))
    command_line = TEST_COMMAND_LINE if test_access_point else COMMAND_LINE
    stub = contents["systemd-efistub"][STUB].data
    image = add_sections(stub, [
        (".osrel", os_release(kernel_version)),
        (".cmdline", command_line.encode() + b"\0"),
        (".uname", kernel_version.encode()),
        (".initrd", initramfs),
        (".linux", kernel),
    ])
    if key_folder:
        key = find_key(key_folder)
        if key is None:
            raise BuildError(f"There is no signing key in {key_folder}.")
        image = sign_image(image, key)
    output.write_bytes(image)
    print(f"{output}: {len(image) / 1e6:.1f} MB, kernel {kernel_version}, initramfs {len(initramfs) / 1e6:.1f} MB "
          f"compressed, sha256 {hashlib.sha256(image).hexdigest()}")
    if sizes:
        print("Firmware, unpacked: " + ", ".join(f"{name} {size / 1e6:.1f} MB" for name, size in sizes.items()))


def main() -> int:
    parser = argparse.ArgumentParser(description="Build Boot-Anything Linux.")
    parser.add_argument("--one-file", action="store_true", help="include Wi-Fi firmware in the .efi instead of wifi.img")
    parser.add_argument("--images", type=Path, nargs="+", default=[], help="pin an existing browser.img or wifi.img")
    parser.add_argument("--output", type=Path, default=OUTPUT, help="the .efi file to write (default: %(default)s)")
    parser.add_argument("--key", type=Path, help="sign with the key in this folder, made by Boot-Anything")
    parser.add_argument("--test-access-point", action="store_true",
                        help="add a simulated access point and serial output, for tests in QEMU")
    parser.add_argument("--wifi", default=",".join(VENDOR_NAMES),
                        help="makers of Wi-Fi cards to include, separated by commas (default: %(default)s)")
    parser.add_argument("--update", action="store_true", help="record the current Alpine packages in packages.lock")
    arguments = parser.parse_args()
    names = [path.name for path in arguments.images]
    if len(set(names)) != len(names) or set(names) - {WIFI_IMAGE, "browser.img"}:
        parser.error("--images accepts only browser.img and wifi.img, once each")
    if arguments.one_file and WIFI_IMAGE in names:
        parser.error("--one-file puts the Wi-Fi firmware in the .efi; omit wifi.img from --images")
    makers = tuple(maker.strip().lower() for maker in arguments.wifi.split(",") if maker.strip())
    unknown = set(makers) - set(VENDOR_NAMES)
    if unknown:
        parser.error(f"unknown maker {', '.join(sorted(unknown))}; choose from {', '.join(VENDOR_NAMES)}")
    try:
        if arguments.update:
            update_lock()
        else:
            build(output=arguments.output, key_folder=arguments.key, test_access_point=arguments.test_access_point,
                  makers=makers, one_file=arguments.one_file, images=arguments.images)
    except (BuildError, SecureBootError, subprocess.CalledProcessError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
