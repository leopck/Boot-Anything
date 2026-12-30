"""Run with: python3 -m unittest tests.test_browser

The image writers need Python 3.14 (compression.zstd); their tests skip on older versions.
"""

from __future__ import annotations

import importlib.util
import gzip
import hashlib
import os
import re
import subprocess
import random
import shutil
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bootanything import catalog, downloads, menu, settings

LINUX = Path(__file__).resolve().parents[1] / "linux"
HAS_ZSTD = sys.version_info >= (3, 14)
needs_zstd = unittest.skipUnless(HAS_ZSTD, "the image writers need Python 3.14")
FILE, FOLDER, LINK = stat.S_IFREG | 0o644, stat.S_IFDIR | 0o755, stat.S_IFLNK | 0o777
MTIME = 1767225600

if HAS_ZSTD:
    sys.path.insert(0, str(LINUX))
    import build  # noqa: E402  (linux/build.py)
    import squashfs  # noqa: E402
    import verity  # noqa: E402

    # linux/browser.py, loaded under another name: "browser" is too common a module name.
    _spec = importlib.util.spec_from_file_location("browser_image", LINUX / "browser.py")
    assert _spec and _spec.loader
    browser = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(browser)


class ImageTest(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)
        self.image = self.folder / "test.img"


@needs_zstd
class SquashfsTest(ImageTest):
    def test_files_named_first_are_stored_first(self) -> None:
        early, late = random.Random(1).randbytes(5000), random.Random(2).randbytes(5000)  # Stored as they are.
        entries = {"a": (FILE, late), "z": (FILE, early)}
        squashfs.write_squashfs(entries, self.image, MTIME, first=["z"])
        data = self.image.read_bytes()
        self.assertLess(data.index(early), data.index(late))

    def test_identical_files_share_their_data(self) -> None:
        text = b"the same contents\n" * 1000
        layout = squashfs.write_squashfs({"one": (FILE, text), "two": (FILE, text)}, self.image, MTIME)
        self.assertGreater(layout.stored_bytes["one"], 0)
        self.assertEqual(layout.stored_bytes["two"], 0)

    def test_the_same_entries_give_the_same_image(self) -> None:
        entries = {"bin": (FOLDER, b""), "bin/sh": (LINK, b"busybox"), "bin/busybox": (FILE | 0o111, b"\x7fELF" * 999)}
        squashfs.write_squashfs(entries, self.image, MTIME)
        again = self.folder / "again.img"
        squashfs.write_squashfs(dict(reversed(entries.items())), again, MTIME)
        self.assertEqual(self.image.read_bytes(), again.read_bytes())

    def test_padded_size_ignores_what_follows(self) -> None:
        layout = squashfs.write_squashfs({"file": (FILE, b"x" * 70000)}, self.image, MTIME)
        with self.image.open("ab") as file:
            file.write(b"\1" * 12345)
        size = squashfs.padded_size(self.image)
        self.assertEqual(size % 4096, 0)
        self.assertTrue(layout.used_bytes <= size < layout.used_bytes + 4096)

    def test_refuses_a_file_without_its_folder(self) -> None:
        with self.assertRaisesRegex(squashfs.SquashfsError, "folder lib is missing"):
            squashfs.write_squashfs({"lib/libc.so": (FILE, b"")}, self.image, MTIME)

    def test_refuses_a_block_size_the_kernel_cannot_read(self) -> None:
        with self.assertRaises(squashfs.SquashfsError):
            squashfs.write_squashfs({"file": (FILE, b"")}, self.image, MTIME, block_size=3 << 16)


@needs_zstd
class VerityTest(ImageTest):
    def write(self) -> verity.Verity:
        squashfs.write_squashfs({"file": (FILE, random.Random(3).randbytes(600_000))}, self.image, MTIME)
        return verity.append_hash_tree(self.image)

    def test_describe_matches_append(self) -> None:
        written = self.write()
        self.assertEqual(verity.describe(self.image), written)
        self.assertEqual(written.data_blocks * 4096, squashfs.padded_size(self.image))

    def test_a_changed_byte_is_found(self) -> None:
        self.write()
        data = bytearray(self.image.read_bytes())
        data[5000] ^= 1
        self.image.write_bytes(bytes(data))
        with self.assertRaises(verity.VerityError):
            verity.describe(self.image)

    def test_table_names_the_device_and_the_tree_after_the_data(self) -> None:
        table = verity.Verity("ab" * 32, 1000).table("/dev/loop1")
        self.assertEqual(table, f"0 8000 verity 1 /dev/loop1 /dev/loop1 4096 4096 1000 1000 sha256 {'ab' * 32} -")

    def test_a_single_block_is_its_own_root(self) -> None:
        block = b"\7" * 4096
        root, levels = verity.hash_tree(block)
        self.assertEqual(levels, [])
        self.assertEqual(root, hashlib.sha256(block).digest())


class FirefoxSettingsTest(unittest.TestCase):
    FIREFOX = LINUX / "browser" / "root" / "usr" / "lib" / "firefox"

    def test_settings_are_in_the_file_that_firefox_reads_after_its_own_defaults(self) -> None:
        early = re.findall(r'^\w+\("([^"]+)"', (self.FIREFOX / "defaults/pref/boot-anything.js").read_text(), re.M)
        self.assertEqual([name for name in early if not name.startswith("general.config.")],
                         ["browser.dom.window.dump.enabled"])
        late = (self.FIREFOX / "boot-anything.cfg").read_text()
        self.assertTrue(late.startswith("//"), "Firefox skips the first line")
        for name in ("browser.warnOnQuitShortcut", "datareporting.policy.dataSubmissionEnabled", "browser.region.update.enabled"):
            self.assertIn(f'defaultPref("{name}", false);', late)

    def test_the_browser_knows_the_name_of_its_pc(self) -> None:
        init = (LINUX / "rootfs" / "init").read_text()
        name = re.search(r"echo (\S+) > /proc/sys/kernel/hostname", init)
        self.assertIsNotNone(name)
        hosts = (LINUX / "browser" / "root" / "etc" / "hosts").read_text().split()
        self.assertIn(name[1], hosts)


@needs_zstd
class BrowserImageTest(unittest.TestCase):
    def test_resolve_follows_libraries_to_the_preferred_provider(self) -> None:
        index = {
            "firefox": {"D": "so:libGL.so.1 gtk"},
            "gtk": {"D": "!gtk-old"},
            "libglvnd": {"p": "so:libGL.so.1=1", "k": "100"},
            "mesa-gl": {"p": "so:libGL.so.1=1", "k": "10"},
        }
        self.assertEqual(browser.resolve(["firefox"], index), ["firefox", "gtk", "libglvnd"])

    def test_resolve_names_what_nothing_provides(self) -> None:
        with self.assertRaisesRegex(build.BuildError, "so:libfoo.so.1, which firefox needs"):
            browser.resolve(["firefox"], {"firefox": {"D": "so:libfoo.so.1"}})

    def test_only_the_newest_gsp_firmware_is_kept(self) -> None:
        names = {"nvidia/ga102/gsp/gsp-535.113.01.bin", "nvidia/ga102/gsp/gsp-570.144.bin",
                 "nvidia/ga102/gsp/booter_load-570.144.bin", "nvidia/gb202/gsp/fmc-570.144.bin", "amdgpu/x.bin"}
        self.assertEqual(browser.newest_versions(names), names - {"nvidia/ga102/gsp/gsp-535.113.01.bin"})

    def test_firmware_behind_a_folder_link_comes_with_the_link(self) -> None:
        members = {path: build.Member(path, 0o644, data=b"x", target=target) for path, target in (
            ("lib/firmware/nvidia/ad102/gsp/gsp-570.144.bin.zst", ""),
            ("lib/firmware/nvidia/ad103", "ad102"),
            ("lib/firmware/nvidia/tu102/unused.bin.zst", ""),
        )}
        tree = build.Tree()
        browser.add_firmware(tree, {"linux-firmware-nvidia": members}, {"nvidia/ad103/gsp/gsp-570.144.bin"})
        self.assertEqual({path for path, (kind, _, _) in tree.entries.items() if kind is not build.Kind.DIRECTORY},
                         {"lib/firmware/nvidia/ad103", "lib/firmware/nvidia/ad102/gsp/gsp-570.144.bin.zst"})

    def test_fonts_keep_regular_and_bold_only(self) -> None:
        kept = [name for name in ("NotoSans-Regular.ttf", "NotoSans-BoldItalic.ttf", "NotoSansArabic-Condensed.ttf",
                                  "NotoSansCJK-Bold.ttc", "NotoSerifCJK-Regular.ttc", "NotoColorEmoji.ttf")
                if not browser.is_left_out(f"usr/share/fonts/noto/{name}")]
        self.assertEqual(kept, ["NotoSans-Regular.ttf", "NotoSans-BoldItalic.ttf", "NotoSansCJK-Bold.ttc",
                                "NotoColorEmoji.ttf"])

    def test_the_network_menu_passes_the_command_line_of_the_build(self) -> None:
        self.assertIn(build.COMMAND_LINE, catalog.BY_ID["browser"].args)


class BrowserMenuTest(unittest.TestCase):
    def test_the_menu_starts_the_linux_file_with_the_browser_and_this_server(self) -> None:
        chosen = settings.parse({"interface": "eth0", "router": "192.168.1.1", "password": "k7mpw3xd",
                                 "systems": ["browser"]})
        script = menu.render_menu(chosen, {"browser"})
        self.assertIn("set kernel ${files}/browser/boot-anything-linux.efi", script)
        self.assertRegex(script, r"set args .* boot-anything\.start=browser boot-anything\.server=\$\{base\}\n")
        self.assertNotIn("globe_browser", menu.render_menu(chosen, set()))

    def test_the_files_come_from_one_release(self) -> None:
        checksums = "".join(f"{index:064x}  {name}\n" for index, name in enumerate(downloads.LINUX_FILES, 1))
        redirect = mock.MagicMock()
        redirect.__enter__.return_value.geturl.return_value = f"{downloads.OWN_RELEASES}/tag/v1.1.0"
        with mock.patch.object(downloads, "_open", return_value=redirect), \
                mock.patch.object(downloads, "_read", return_value=checksums) as read:
            release = downloads.RELEASES["browser"]()
        read.assert_called_once_with(f"{downloads.OWN_RELEASES}/download/v1.1.0/SHA256SUMS")
        self.assertEqual(release.version, "v1.1.0")
        self.assertEqual(release.files["browser.img"], downloads.RemoteFile(
            f"{downloads.OWN_RELEASES}/download/v1.1.0/browser.img", f"{3:064x}"))
        self.assertEqual(set(release.files), set(downloads.LINUX_FILES))


# Lists every file of the image on the second disk; the test compares the list with what it wrote.
CHECK_INIT = """#!/bin/busybox sh
/bin/busybox --install -s /bin
mount -t proc proc /proc; mount -t sysfs sysfs /sys; mount -t devtmpfs devtmpfs /dev
while read -r module; do insmod "/modules/$module"; done < /modules/order
mount -t squashfs -o ro /dev/vda /mnt && cd /mnt && {
    find . | xargs stat -c '%n %f %s %N'
    find . -type f -print0 | xargs -0 sha256sum
} > /dev/vdb
poweroff -f
"""
CHECK_MODULES = ("kernel/drivers/virtio/virtio_pci.ko.gz", "kernel/drivers/block/virtio_blk.ko.gz",
                 "kernel/fs/squashfs/squashfs.ko.gz")


def varied_entries() -> dict[str, tuple[int, bytes]]:
    """Files that reach every limit of the format: many entries, long names, large folders,
    blocks of zeros, data that does not compress, and inode numbers far apart."""
    generator = random.Random(1)
    entries: dict[str, tuple[int, bytes]] = {}
    for folder in ("a", "a/empty", "big", "many", "wide", "deep", "deep/1", "deep/1/2", "links", "gap", "gap/sub"):
        entries[folder] = (FOLDER, b"")
    text = b"".join(b"line %d of a long text\n" % number for number in range(200_000))
    entries.update({
        "a/hello": (FILE, b"hello\n"), "a/empty-file": (FILE, b""), "a/program": (FILE | 0o111, b"#!/bin/sh\n"),
        "a/setuid": (stat.S_IFREG | 0o4755, b"x"), "big/text": (FILE, text), "big/same": (FILE, text),
        "big/random": (FILE, generator.randbytes(3_000_017)), "big/zeros": (FILE, bytes(2 << 20) + b"end"),
        "deep/1/2/" + "n" * 255: (FILE, b"long name"), "links/relative": (LINK, b"../a/hello"),
        "links/absolute": (LINK, b"/a/hello"), "links/dangling": (LINK, b"nowhere"), "links/long": (LINK, b"x" * 1000),
        "gap/first": (FILE, b"first"), "gap/last": (FILE, b"last"),
    })
    entries.update({f"many/{number:04d}": (FILE, b"%d\n" % number * (number % 13)) for number in range(700)})
    entries.update({f"wide/{number:05d}-{'x' * 20}": (FILE, b"") for number in range(2600)})  # Over 64 KiB of entries.
    entries.update({f"gap/sub/{number:05d}": (FILE, b"") for number in range(34_000)})
    return entries


def listed(output: bytes) -> tuple[dict[str, str], dict[str, str]]:
    """What the virtual PC wrote: stat lines and checksums, by path without "./"."""
    stats, sums = {}, {}
    for line in output.split(b"\0", 1)[0].decode().splitlines():
        if len(line) > 68 and line[64:68] == "  ./":
            sums[line[68:]] = line[:64]
        elif line.startswith("."):
            name, _, rest = line.partition(" ")
            stats[name[2:]] = rest
    return stats, sums


@unittest.skipUnless(HAS_ZSTD and os.environ.get("BOOT_ANYTHING_QEMU_TESTS") and shutil.which("qemu-system-x86_64"),
                     "set BOOT_ANYTHING_QEMU_TESTS=1; needs qemu-system-x86_64 and Alpine's packages")
class RealKernelTest(ImageTest):
    """Alpine's kernel mounts the images in a virtual PC; every file must read back as written. About 10 minutes."""

    def start_kernel(self) -> tuple[Path, Path]:
        lock = build.read_lock()
        kernel, _ = build.read_apk(build.fetch(lock[build.KERNEL_PACKAGE]))
        busybox, _ = build.read_apk(build.fetch(lock["busybox-static"]))
        folder = next(path for path in kernel if path.endswith("/modules.dep")).rsplit("/", 1)[0]
        depends = {line.partition(":")[0]: line.partition(":")[2].split()
                   for line in kernel[f"{folder}/modules.dep"].data.decode().splitlines()}
        order: list[str] = []

        def visit(module: str) -> None:
            if module not in order:
                for needed in depends[module]:
                    visit(needed)
                order.append(module)

        for module in CHECK_MODULES:
            visit(module)
        tree = build.Tree()
        tree.add("bin/busybox", busybox["bin/busybox.static"].data, 0o755)
        tree.add("init", CHECK_INIT.encode(), 0o755)
        names = [Path(module).name.removesuffix(".gz") for module in order]
        for module, name in zip(order, names):
            tree.add(f"modules/{name}", gzip.decompress(kernel[f"{folder}/{module}"].data))
        tree.add("modules/order", "".join(f"{name}\n" for name in names).encode())
        for path in ("proc", "sys", "dev", "mnt"):
            tree.entries[path] = (build.Kind.DIRECTORY, 0o755, b"")
        (self.folder / "vmlinuz").write_bytes(kernel["boot/vmlinuz-lts"].data)
        (self.folder / "initrd").write_bytes(gzip.compress(build.cpio(tree), 1))
        return self.folder / "vmlinuz", self.folder / "initrd"

    def read_back(self, image: Path) -> tuple[dict[str, str], dict[str, str]]:
        kernel, initrd = self.start_kernel()
        output = self.folder / "output"
        output.write_bytes(bytes(64 << 20))
        subprocess.run([
            "qemu-system-x86_64", "-m", "1024", "-smp", "2", "-cpu", "max", "-nographic", "-no-reboot",
            "-kernel", str(kernel), "-initrd", str(initrd), "-append", "console=ttyS0 rdinit=/init quiet",
            "-drive", f"file={image},format=raw,if=virtio,readonly=on",
            "-drive", f"file={output},format=raw,if=virtio",
        ], check=True, capture_output=True, timeout=1800)
        return listed(output.read_bytes())

    def check(self, block_size: int) -> None:
        entries = varied_entries()
        squashfs.write_squashfs(entries, self.image, MTIME, first=["big/random", "a/hello"], block_size=block_size)
        stats, sums = self.read_back(self.image)
        self.assertEqual(set(stats) - {""}, set(entries))
        for path, (mode, data) in entries.items():
            raw_mode, size, *link = stats[path].split(" ", 2)
            self.assertEqual(int(raw_mode, 16), mode, path)
            if stat.S_ISREG(mode):
                self.assertEqual((int(size), sums[path]), (len(data), hashlib.sha256(data).hexdigest()), path)
            if stat.S_ISLNK(mode):
                self.assertTrue(link[0].endswith(f"-> '{data.decode()}'"), path)

    def test_every_file_reads_back_with_blocks_of_128_kib(self) -> None:
        self.check(128 << 10)

    def test_every_file_reads_back_with_blocks_of_1_mib(self) -> None:
        self.check(1 << 20)
