"""Run with: python3 -W error -m unittest tests.test_media"""

from __future__ import annotations

import io
import random
import re
import struct
import tempfile
import unittest
import uuid
import zlib
from pathlib import Path

from bootanything import media

SECTOR = media.SECTOR_BYTES
ESP = uuid.UUID("c12a7328-f81f-11d2-ba4b-00a0c93ec93b")
LOADER = b"MZ" + bytes(range(256)) * 600  # About 150 KB, so that it spans many clusters.


def make_image(files: dict[str, media.Content]) -> bytes:
    output = io.BytesIO()
    media.write_image(output, files)
    return output.getvalue()


def read_gpt_header(image: bytes, lba: int) -> dict[str, int]:
    raw = image[lba * SECTOR:lba * SECTOR + 92]
    fields = struct.unpack("<8sIIIIQQQQ16sQIII", raw)
    names = ("signature", "revision", "size", "crc", "reserved", "this", "other", "first_usable", "last_usable",
             "disk", "entries_at", "entry_count", "entry_size", "entries_crc")
    header = dict(zip(names, fields))
    header["computed_crc"] = zlib.crc32(raw[:16] + b"\0\0\0\0" + raw[20:])
    return header


class Fat32Reader:
    """Reads files back the way firmware does: boot sector, cluster chains and long names."""

    def __init__(self, partition: bytes) -> None:
        self.data = partition
        (self.sector, self.per_cluster, reserved, copies, total, self.fat_sectors,
         self.root) = struct.unpack_from("<11xHBHB15xII4xI", partition)
        self.total = total
        self.fat_start = reserved * self.sector
        self.data_start = (reserved + copies * self.fat_sectors) * self.sector

    def chain(self, cluster: int) -> list[int]:
        clusters = []
        while cluster < 0x0FFFFFF8:
            clusters.append(cluster)
            cluster = struct.unpack_from("<I", self.data, self.fat_start + 4 * cluster)[0] & 0x0FFFFFFF
        return clusters

    def content(self, cluster: int) -> bytes:
        size = self.sector * self.per_cluster
        starts = (self.data_start + (c - 2) * size for c in self.chain(cluster))
        return b"".join(self.data[start:start + size] for start in starts)

    def entries(self, cluster: int) -> dict[str, tuple[int, int, int]]:
        """Name to (attributes, first cluster, size), with long names where there are any."""
        found, long_name = {}, ""
        raw = self.content(cluster)
        for offset in range(0, len(raw), 32):
            entry = raw[offset:offset + 32]
            if entry[0] == 0:
                break
            if entry[11] == 0x0F:
                part = (entry[1:11] + entry[14:26] + entry[28:32]).decode("utf-16-le")
                long_name = part.split("\0")[0] + long_name
                continue
            short = entry[:8].decode().rstrip() + ("." + entry[8:11].decode().rstrip() if entry[8:11].strip() else "")
            high, low, size = struct.unpack_from("<H4xHI", entry, 20)
            found[long_name or short] = (entry[11], high << 16 | low, size)
            long_name = ""
        return found

    def read(self, path: str) -> bytes:
        cluster = self.root
        *folders, name = path.split("/")
        for folder in folders:
            attributes, cluster, _ = self.entries(cluster)[folder]
            assert attributes & 0x10, f"{folder} is not a folder"
        _, first, size = self.entries(cluster)[name]
        return self.content(first)[:size]


def partition_of(image: bytes) -> bytes:
    header = read_gpt_header(image, 1)
    entry = image[header["entries_at"] * SECTOR:][:128]
    first, last = struct.unpack_from("<QQ", entry, 32)
    return image[first * SECTOR:(last + 1) * SECTOR]


class ImageTest(unittest.TestCase):
    files = media.stick_files(LOADER, "#!ipxe\necho hello\n")
    image = make_image(files)

    def test_image_has_the_announced_size(self):
        self.assertEqual(len(self.image), media.image_size(self.files))

    def test_both_partition_tables_are_valid_and_point_at_each_other(self):
        last = len(self.image) // SECTOR - 1
        primary, backup = read_gpt_header(self.image, 1), read_gpt_header(self.image, last)
        for header in (primary, backup):
            self.assertEqual(header["signature"], b"EFI PART")
            self.assertEqual(header["crc"], header["computed_crc"])
            entries = self.image[header["entries_at"] * SECTOR:][:header["entry_count"] * header["entry_size"]]
            self.assertEqual(zlib.crc32(entries), header["entries_crc"])
        self.assertEqual((primary["this"], primary["other"]), (1, last))
        self.assertEqual((backup["this"], backup["other"]), (last, 1))
        self.assertEqual(backup["entries_at"] + 32, last)

    def test_the_only_partition_is_an_aligned_efi_system_partition(self):
        header = read_gpt_header(self.image, 1)
        entries = self.image[header["entries_at"] * SECTOR:][:128 * 128]
        kind = uuid.UUID(bytes_le=entries[:16])
        first, last = struct.unpack_from("<QQ", entries, 32)
        self.assertEqual(kind, ESP)
        self.assertEqual(first % 2048, 0)
        self.assertTrue(header["first_usable"] <= first < last <= header["last_usable"])
        self.assertEqual(entries[128:], bytes(127 * 128))

    def test_protective_mbr_covers_the_disk_for_older_tools(self):
        mbr = self.image[:SECTOR]
        self.assertEqual(mbr[510:], b"\x55\xaa")
        self.assertEqual(mbr[446 + 4], 0xEE)
        self.assertEqual(struct.unpack_from("<I", mbr, 446 + 8)[0], 1)

    def test_file_system_counts_as_fat32_for_firmware(self):
        partition = partition_of(self.image)
        reader = Fat32Reader(partition)
        clusters = (reader.total * reader.sector - reader.data_start) // (reader.sector * reader.per_cluster)
        # Firmware decides the FAT type by the number of clusters alone.
        self.assertGreaterEqual(clusters, 65525)
        self.assertEqual(partition[82:90], b"FAT32   ")
        self.assertEqual(partition[510:512], b"\x55\xaa")
        # The backup boot sector that repair tools fall back to.
        self.assertEqual(partition[6 * SECTOR:7 * SECTOR], partition[:SECTOR])

    def test_firmware_finds_the_loader_and_the_script_with_its_long_name(self):
        reader = Fat32Reader(partition_of(self.image))
        self.assertEqual(reader.read(media.LOADER_PATH), LOADER)
        self.assertEqual(reader.read(media.SCRIPT_PATH), b"#!ipxe\necho hello\n")

    def test_free_space_summary_matches_the_allocation_table(self):
        partition = partition_of(self.image)
        reader = Fat32Reader(partition)
        free_in_summary = struct.unpack_from("<I", partition, SECTOR + 488)[0]
        table = struct.unpack_from(f"<{reader.fat_sectors * reader.sector // 4}I", partition, reader.fat_start)
        clusters = (reader.total * reader.sector - reader.data_start) // (reader.sector * reader.per_cluster)
        self.assertEqual(free_in_summary, sum(1 for value in table[2:clusters + 2] if value == 0))

    def test_similar_long_names_in_a_folder_that_spans_clusters_stay_apart(self):
        files = {f"EFI/Boot-Anything/autoexec-{number:02}.ipxe": f"script {number}".encode() for number in range(30)}
        reader = Fat32Reader(partition_of(make_image(files)))
        folder = reader.entries(reader.entries(reader.root)["EFI"][1])["Boot-Anything"][1]
        self.assertGreater(len(reader.chain(folder)), 1)
        for path, content in files.items():
            self.assertEqual(reader.read(path), content)

    def test_large_files_are_copied_from_disk_into_larger_clusters(self):
        with tempfile.TemporaryDirectory() as folder:
            browser = Path(folder) / "browser.img"
            browser.write_bytes(random.Random(1).randbytes((1 << 20) + 1) * 300)
            files = {"EFI/BOOT/BOOTX64.EFI": LOADER, "EFI/BOOT/browser.img": browser, "EFI/BOOT/empty.txt": b"",
                     "EFI/BOOT/settings.txt": b"start = browser\n"}
            image = make_image(files)
            self.assertEqual(len(image), media.image_size(files))
            reader = Fat32Reader(partition_of(image))
            self.assertGreaterEqual(reader.per_cluster * reader.sector, 4096)
            self.assertGreaterEqual((reader.total * reader.sector - reader.data_start) // 4096, 65525)
            self.assertEqual(reader.data_start % 4096, 0)
            self.assertEqual(reader.read("EFI/BOOT/BOOTX64.EFI"), LOADER)
            self.assertEqual(reader.read("EFI/BOOT/settings.txt"), b"start = browser\n")
            self.assertEqual(reader.read("EFI/BOOT/empty.txt"), b"")
            self.assertTrue(reader.read("EFI/BOOT/browser.img") == browser.read_bytes())

    def test_a_linux_stick_holds_the_images_next_to_the_loader_and_knows_its_server(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            for file in (media.LINUX_LOADER, *media.LINUX_IMAGES):
                (folder / file).write_bytes(file.encode() * 500)
            files = media.linux_stick_files(folder, media.render_linux_settings("192.168.1.20:8080"))
            reader = Fat32Reader(partition_of(make_image(files)))
            self.assertEqual(reader.read("EFI/BOOT/BOOTX64.EFI"), b"boot-anything-linux.efi" * 500)
            self.assertEqual(reader.read("EFI/BOOT/browser.img"), b"browser.img" * 500)
            settings = reader.read("EFI/BOOT/boot-anything-linux.txt").decode().splitlines()
            self.assertEqual([line for line in settings if line and not line.startswith("#")],
                             ["server = 192.168.1.20:8080"])

    def test_a_linux_stick_without_the_browser_image_says_what_is_missing(self):
        with tempfile.TemporaryDirectory() as name:
            for file in (media.LINUX_LOADER, "wifi.img"):
                Path(name, file).write_bytes(b"x")
            with self.assertRaisesRegex(media.MediaError, "without browser.img"):
                media.linux_stick_files(Path(name), "")

    def test_a_file_that_fat32_cannot_store_is_refused_by_name(self):
        with tempfile.TemporaryDirectory() as folder:
            huge = Path(folder) / "huge.img"
            with huge.open("wb") as file:
                file.truncate(1 << 32)
            with self.assertRaisesRegex(media.MediaError, "huge.img is larger than 4 GB"):
                media.write_image(io.BytesIO(), {"huge.img": huge})


class ScriptTest(unittest.TestCase):
    def test_proxy_answer_comes_before_the_listed_addresses(self):
        script = media.render_autoexec(media.Servers(("http://192.168.1.20:8080/boot",), port=8080), "Home")
        proxy = script.index("http://${proxydhcp/dhcp-server}:8080/boot")
        listed = script.index("set base http://192.168.1.20:8080/boot")
        self.assertLess(proxy, listed)
        self.assertEqual(script.count("chain --timeout"), 2)

    def test_sticks_for_elsewhere_never_follow_a_proxy_answer(self):
        script = media.render_autoexec(media.Servers(("https://boot-anything.example.ts.net/remote/abc/boot",)), "Office")
        self.assertNotIn("proxydhcp", script)
        self.assertIn("set base https://boot-anything.example.ts.net/remote/abc/boot", script)

    def test_every_goto_leads_to_a_label(self):
        script = media.render_autoexec(media.Servers(("http://10.0.0.2:8080/boot",), port=8080), "Home")
        labels = set(re.findall(r"^:(\S+)$", script, re.M))
        self.assertEqual(set(re.findall(r"\bgoto (\S+)", script)) - labels, set())

    def test_choosing_start_from_disk_hands_back_to_the_firmware(self):
        # The menu exits with success for "Start from disk"; the stick must then fail, so that the
        # firmware moves on to the next boot device instead of stopping.
        script = media.render_autoexec(media.Servers(("http://10.0.0.2:8080/boot",)), "Home")
        for line in script.splitlines():
            if line.startswith("chain "):
                self.assertTrue(line.endswith("&& exit 1 ||"))

    def test_a_name_cannot_add_commands_to_the_script(self):
        script = media.render_autoexec(media.Servers(("http://10.0.0.2:8080/boot",)), "Lab\nshell")
        self.assertNotIn("\nshell", script)

    def test_addresses_that_would_break_the_script_are_refused(self):
        for base in ("http://10.0.0.2:8080/boot ${x}", "ftp://10.0.0.2/boot", "http://10.0.0.2/boot||shell",
                     "http://10.0.0.2/boot/", ""):
            with self.subTest(base=base), self.assertRaises(media.MediaError):
                media.Servers((base,))

    def test_a_stick_needs_somewhere_to_look(self):
        with self.assertRaisesRegex(media.MediaError, "at least one address"):
            media.Servers(())
        self.assertEqual(media.Servers((), port=8080).bases, ())


if __name__ == "__main__":
    unittest.main()
