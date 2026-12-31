#!/usr/bin/env python3
"""Build browser.img: Firefox on a full-screen Wayland compositor, for Boot-Anything Linux.

The image is a squashfs file system with a dm-verity hash tree after it. Boot-Anything Linux finds it
next to its .efi file, or downloads it from a Boot-Anything server, mounts it with a tmpfs on top,
and runs /sbin/start-browser in it. Everything in it comes from Alpine Linux packages, apart from
the files in linux/browser/root/.

    linux/browser.py              build out/browser.img and print its verity root hash
    linux/browser.py --update     resolve browser-packages.txt and record every package in browser-packages.lock

The kernel's modules come from packages.lock, the lock of linux/build.py, so that they match the
kernel of boot-anything-linux.efi. The same locks give the same image. Needs python3 3.14 or newer
(for zstd); nothing else.
"""

from __future__ import annotations

import argparse
import fnmatch
import re
import stat
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import build  # noqa: E402
from build import ALPINE, KERNEL_PACKAGE, REPOSITORIES, SOURCE_DATE_EPOCH, BuildError, Kind, Member, Tree  # noqa: E402
from squashfs import Layout, SquashfsError, write_squashfs  # noqa: E402
from verity import Verity, VerityError, append_hash_tree  # noqa: E402

PACKAGE_LIST = HERE / "browser-packages.txt"
LOCK = HERE / "browser-packages.lock"
OUTPUT = HERE / "out" / "browser.img"
OWN_FILES = HERE / "browser" / "root"
START_ORDER = HERE / "browser" / "start-order.txt"
"""Files that starting the browser reads, in that order. Their data go first in the image."""
START_ORDER_IN_IMAGE = "usr/share/boot-anything/start-order.txt"
"""Those that /bin/boot-anything-browser reads ahead, while the network comes up."""
READ_AHEAD_MAX_BYTES = 8 << 20
"""Larger files are read ahead only if they are in READ_AHEAD_WHOLE: of Mesa's LLVM, for example,
starting reads 31 of 189 MB, and fontconfig reads only the start of each font."""
READ_AHEAD_WHOLE = ("usr/lib/firefox/libxul.so",)
"""Firefox itself: starting reads 106 of its 161 MB."""

# Kernel modules: everything under these paths, and what they depend on. Graphics, sound, the
# touchpads and keyboards of laptops, and webcams.
MODULE_PATHS = (
    "drivers/gpu/", "drivers/acpi/video", "drivers/video/", "drivers/platform/x86/", "drivers/i2c/",
    "drivers/mfd/intel-lpss", "drivers/pinctrl/intel/", "drivers/hid/", "drivers/input/",
    "drivers/media/usb/uvc/", "sound/",
)
# Firmware whose names the kernel builds at run time, so that no module declares them.
FIRMWARE_PATTERNS = ("intel/sof*", "amd/sof*", "cirrus/*")
FIRMWARE_PACKAGES = ("linux-firmware-", "sof-firmware")
# nouveau declares the firmware of two versions of NVIDIA's GSP, 50 MB each, and takes the newest.
VERSIONED_FIRMWARE = re.compile(r"(nvidia/.+/gsp/[a-z_]+)-([\d.]+)\.bin")
# Only these styles of each font: pages ask for others, and fontconfig makes them from these.
FONT_STYLES = re.compile(r"-(Regular|Bold|Italic|BoldItalic)\.|^NotoColorEmoji\.")
FONT_FOLDER = "usr/share/fonts/"
# Files that no program reads at run time.
LEFT_OUT = (
    "usr/share/doc/*", "usr/share/man/*", "usr/share/info/*", "usr/include/*", "*.a", "usr/lib/pkgconfig/*",
    "usr/share/pkgconfig/*", "usr/share/gtk-doc/*", "usr/share/locale/*", "usr/share/bash-completion/*",
    "usr/share/zsh/*", "usr/share/fish/*", "usr/share/aclocal/*", "usr/share/gir-1.0/*", "usr/lib/cmake/*",
    "etc/init.d/*", "etc/conf.d/*", "usr/share/applications/*", "usr/share/metainfo/*",
    # Chinese, Japanese and Korean pages fall back to the sans-serif font, which is half the size.
    f"{FONT_FOLDER}noto/NotoSerifCJK-*",
    # Turns network devices' names into udev's; the small Linux has already named them.
    "usr/lib/udev/rules.d/80-net-name-slot.rules", "usr/lib/udev/rules.d/75-net-description.rules",
)
# Parts of the image, for the size table: a path's part is the first one whose patterns match.
PARTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Firefox", ("usr/lib/firefox/*",)),
    ("Graphics (Mesa, LLVM)", ("usr/lib/libLLVM*", "usr/lib/libgallium*", "usr/lib/dri/*", "usr/lib/libEGL*",
                               "usr/lib/libgbm*", "usr/lib/libGL*", "usr/lib/libglapi*", "usr/lib/libSPIRV*",
                               "usr/lib/libspirv*", "usr/lib/libSPIRV-Tools*", "usr/lib/libLLVMSPIRV*",
                               "usr/lib/libdrm*", "usr/lib/libxcb*")),
    ("Video and audio codecs", ("usr/lib/libav*", "usr/lib/libsw*", "usr/lib/libx26*", "usr/lib/libaom*",
                                "usr/lib/libSvt*", "usr/lib/librav1e*", "usr/lib/libdav1d*", "usr/lib/libvpx*",
                                "usr/lib/libjxl*", "usr/lib/libopus*", "usr/lib/libvorbis*", "usr/lib/libogg*")),
    ("Fonts", (f"{FONT_FOLDER}*",)),
    ("Kernel modules", ("lib/modules/*",)),
    ("Firmware: AMD graphics", ("lib/firmware/amdgpu/*", "lib/firmware/radeon/*")),
    ("Firmware: NVIDIA graphics", ("lib/firmware/nvidia/*",)),
    ("Firmware: Intel graphics", ("lib/firmware/i915/*", "lib/firmware/xe/*")),
    ("Firmware: sound", ("lib/firmware/intel/*", "lib/firmware/amd/*", "lib/firmware/cirrus/*")),
    ("Firmware: other", ("lib/firmware/*",)),
    ("Icons, keyboard layouts, certificates", ("usr/share/icons/*", "usr/share/X11/*", "etc/ssl/*",
                                               "usr/share/ca-certificates/*")),
    ("Other libraries and programs", ("*",)),
)


# The lock


def _dependency_name(dependency: str) -> str:
    return re.split(r"[=<>~]", dependency, maxsplit=1)[0]


def resolve(roots: Iterable[str], index: Mapping[str, Mapping[str, str]]) -> list[str]:
    """`roots` and every package they need, as apk would install them, sorted by name.

    A dependency such as so:libGL.so.1 goes to the package of that name, or else to the provider
    with the highest priority, and among those to the first by name.
    """
    providers: dict[str, list[tuple[int, str]]] = {}
    for name, fields in index.items():
        for provided in fields.get("p", "").split():
            providers.setdefault(_dependency_name(provided), []).append((-int(fields.get("k", "0")), name))

    def provider(dependency: str, needed_by: str) -> str:
        if dependency in index:
            return dependency
        if dependency not in providers:
            raise BuildError(f"No Alpine {ALPINE} package provides {dependency}, which {needed_by} needs.")
        return min(providers[dependency])[1]

    result: set[str] = set()
    pending = [(root, "browser-packages.txt") for root in roots]
    while pending:
        name, needed_by = pending.pop()
        name = provider(name, needed_by)
        if name in result:
            continue
        result.add(name)
        pending += [(_dependency_name(d), name) for d in index[name].get("D", "").split() if not d.startswith("!")]
    return sorted(result)


def update_lock() -> None:
    index: dict[str, dict[str, str]] = {}
    for repository in REPOSITORIES:
        for name, fields in build.read_index(repository).items():
            index.setdefault(name, fields)
    names = resolve(build.read_names(PACKAGE_LIST), index)
    build.lock_packages(names, LOCK, f"# Alpine Linux {ALPINE}, x86_64. Written by linux/browser.py --update.")


# What goes into the image


def is_browser_module(path: str) -> bool:
    return path.removeprefix("kernel/").startswith(MODULE_PATHS)


def is_left_out(path: str) -> bool:
    if path.startswith(FONT_FOLDER) and not FONT_STYLES.search(PurePosixPath(path).name):
        return True
    return any(fnmatch.fnmatch(path, pattern) for pattern in LEFT_OUT)


def is_firmware_package(name: str) -> bool:
    return name.startswith(FIRMWARE_PACKAGES)


def add_packages(tree: Tree, packages: Mapping[str, Mapping[str, Member]]) -> None:
    """Everything of each package that programs read at run time, as apk would install it."""
    for name, members in packages.items():
        if not is_firmware_package(name):
            for path, member in members.items():
                if not is_left_out(path):
                    tree.add_member(member)


def _firmware_name(path: str) -> str:
    return path.removeprefix("lib/firmware/").removesuffix(".zst").removesuffix(".xz")


def newest_versions(names: set[str]) -> set[str]:
    """`names` without the firmware of older versions where VERSIONED_FIRMWARE finds several."""
    newest: dict[str, tuple[int, ...]] = {}
    for name in names:
        if match := VERSIONED_FIRMWARE.fullmatch(name):
            version = tuple(int(part) for part in match[2].split("."))
            newest[match[1]] = max(newest.get(match[1], version), version)
    return {name for name in names if not (match := VERSIONED_FIRMWARE.fullmatch(name))
            or tuple(int(part) for part in match[2].split(".")) == newest[match[1]]}


def _normalise(path: str) -> str:
    """`path` without "." and ".." parts; a relative link's target, seen from the image's root."""
    parts: list[str] = []
    for part in path.split("/"):
        if part == "..":
            parts.pop()
        elif part not in ("", "."):
            parts.append(part)
    return "/".join(parts)


def _link_target(member: Member) -> str:
    if member.target.startswith("/"):
        return _normalise(member.target)
    return _normalise(f"{PurePosixPath(member.path).parent}/{member.target}")


def _resolve(path: str, candidates: Mapping[str, Member], kept: set[str]) -> str:
    """`path` with every link in it followed, keeping the links it passes in `kept`; nothing for a missing file."""
    for _ in range(40):  # Linux follows at most 40 links.
        parts = path.split("/")
        for index in range(1, len(parts) + 1):
            prefix = "/".join(parts[:index])
            member = candidates.get(prefix) or candidates.get(f"{prefix}.zst")
            if member and member.is_link:
                kept.add(member.path)
                path = "/".join([_link_target(member), *parts[index:]])
                break
        else:
            return next((p for p in (path, f"{path}.zst") if p in candidates), "")
    return ""


def add_firmware(tree: Tree, packages: Mapping[str, Mapping[str, Member]], declared: set[str]) -> None:
    """The firmware that the image's modules declare, and the sound firmware that they look up by name."""
    candidates = {path: member for name, members in packages.items() if is_firmware_package(name)
                  for path, member in members.items() if path.startswith("lib/firmware/")}
    wanted = {f"lib/firmware/{name}" for name in newest_versions(declared)}
    wanted |= {path for path in candidates
               if any(fnmatch.fnmatch(_firmware_name(path), pattern) for pattern in FIRMWARE_PATTERNS)}
    kept: set[str] = set()
    for path in wanted:
        if file := _resolve(path.removesuffix(".zst"), candidates, kept):
            kept.add(file)
    for path in sorted(kept):
        tree.add_member(candidates[path])


def add_own_files(tree: Tree) -> None:
    for path in sorted(OWN_FILES.rglob("*")):
        if path.is_file():
            mode = 0o755 if path.stat().st_mode & stat.S_IXUSR else 0o644
            tree.add(path.relative_to(OWN_FILES).as_posix(), path.read_bytes(), mode)
    for folder, mode in (("proc", 0o755), ("sys", 0o755), ("dev", 0o755), ("run", 0o755), ("home", 0o755),
                         ("var/cache", 0o755), ("tmp", 0o1777), ("var/tmp", 0o1777)):
        tree.add_directories(f"{folder}/")
        tree.entries[folder] = (Kind.DIRECTORY, mode, b"")


def licences(infos: Mapping[str, Mapping[str, str]], kernel: Mapping[str, str]) -> bytes:
    lines = ["Files in this image come from these Alpine Linux packages, under these licences.",
             "Their sources are at https://gitlab.alpinelinux.org/alpine/aports and the projects' own sites.",
             "Firmware files carry the terms in WHENCE of https://gitlab.com/kernel-firmware/linux-firmware.", "",
             f"{KERNEL_PACKAGE} {kernel['pkgver']} (modules): {kernel['license']}"]
    lines += [f"{name} {info['pkgver']}: {info['license']}" for name, info in sorted(infos.items())]
    lines += ["", "/sbin/start-browser and the browser's settings: Boot-Anything, GPL-2.0-or-later."]
    return ("\n".join(lines) + "\n").encode()


def read_start_order(tree: Tree) -> list[str]:
    """The files of `tree` that START_ORDER names, in its order."""
    lines = (line.split("#", 1)[0].strip().lstrip("/") for line in START_ORDER.read_text().splitlines())
    return [path for path in dict.fromkeys(lines) if path in tree.entries and tree.entries[path][0] is Kind.FILE]


def part_of(path: str) -> str:
    return next(name for name, patterns in PARTS if any(fnmatch.fnmatch(path, p) for p in patterns))


def size_table(tree: Tree, layout: Layout) -> str:
    """Unpacked and stored size of each part, as a Markdown table."""
    unpacked: dict[str, int] = {name: 0 for name, _ in PARTS}
    stored: dict[str, int] = {name: 0 for name, _ in PARTS}
    for path, (kind, _, data) in tree.entries.items():
        if kind is Kind.FILE:
            unpacked[part_of(path)] += len(data)
            stored[part_of(path)] += layout.stored_bytes[path]
    rows = ["| Part | Unpacked | In browser.img |", "|---|---:|---:|"]
    rows += [f"| {name} | {unpacked[name] / 1e6:.1f} MB | {stored[name] / 1e6:.1f} MB |" for name, _ in PARTS]
    rows.append(f"| Total | {sum(unpacked.values()) / 1e6:.1f} MB | {sum(stored.values()) / 1e6:.1f} MB |")
    return "\n".join(rows)


def build_tree() -> Tree:
    lock = build.read_lock(LOCK)
    kernel_members, kernel_info = build.read_apk(build.fetch(build.read_lock()[KERNEL_PACKAGE]))
    packages: dict[str, dict[str, Member]] = {}
    infos: dict[str, dict[str, str]] = {}
    for name in lock:
        packages[name], infos[name] = build.read_apk(build.fetch(lock[name]))
    tree = Tree()
    add_packages(tree, packages)
    build.add_modules(tree, kernel_members, is_browser_module)
    add_firmware(tree, packages, build.declared_firmware(tree))
    add_own_files(tree)
    tree.add("usr/share/licences.txt", licences(infos, kernel_info))
    read_ahead = [path for path in read_start_order(tree) if not path.startswith(FONT_FOLDER)
                  and (len(tree.entries[path][2]) <= READ_AHEAD_MAX_BYTES or path in READ_AHEAD_WHOLE)]
    tree.add(START_ORDER_IN_IMAGE, "".join(f"{path}\n" for path in read_ahead).encode())
    build.check_libraries(tree)
    return tree


def build_image(output: Path) -> Verity:
    tree = build_tree()
    entries = {path: (kind.value | mode, data) for path, (kind, mode, data) in tree.entries.items()}
    layout = write_squashfs(entries, output, SOURCE_DATE_EPOCH, read_start_order(tree))
    root = append_hash_tree(output)
    print(size_table(tree, layout))
    print(f"{output}: {output.stat().st_size / 1e6:.1f} MB, {root.data_blocks} blocks, root sha256 {root.root_hash}")
    return root


def main() -> int:
    parser = argparse.ArgumentParser(description="Build browser.img for Boot-Anything Linux.")
    parser.add_argument("--output", type=Path, default=OUTPUT, help="the image to write (default: %(default)s)")
    parser.add_argument("--update", action="store_true", help="record the current Alpine packages in browser-packages.lock")
    arguments = parser.parse_args()
    try:
        if arguments.update:
            update_lock()
        else:
            build_image(arguments.output)
    except (BuildError, SquashfsError, VerityError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
