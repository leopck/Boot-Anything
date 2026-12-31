"""Run with: python3 -m unittest tests.test_wifi"""

from __future__ import annotations

import json
import shutil
import struct
import sys
import tempfile
import unittest
from pathlib import Path

from bootanything import catalog, menu, settings, wifi

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "linux"))
import build  # noqa: E402  (linux/build.py)



def values(**changes):
    return {"interface": "eth0", "router": "192.168.1.1", "password": "k7mpw3xd",
            "systems": ["ubuntu", "ubuntu-older", "alpine", "memtest", "debian-install"], **changes}


class WifiJsonTest(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)
        for system_id in ("ubuntu", "ubuntu-older"):
            for index, name in enumerate(("vmlinuz", "initrd", "squashfs")):
                path = self.folder / system_id / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"x" * (1000 * (index + 1)))

    def render(self, ready=("ubuntu", "ubuntu-older", "alpine", "memtest"), **changes) -> dict:
        return json.loads(wifi.render_wifi_json(settings.parse(values(**changes)), set(ready), self.folder))

    def test_lists_only_systems_that_can_start_without_a_network(self) -> None:
        document = self.render()
        self.assertEqual([system["id"] for system in document["systems"]], ["ubuntu", "ubuntu-older"])
        self.assertEqual(document["sections"], ["Run", "Repair"])

    def test_leaves_out_programs_for_the_firmware(self) -> None:
        apps = [system.id for system in catalog.SYSTEMS if system.kind is catalog.Kind.APP]
        document = self.render(systems=["ubuntu", "memtest", *apps], ready={"ubuntu", "memtest", *apps})
        self.assertEqual([system["id"] for system in document["systems"]], ["ubuntu"])

    def test_leaves_out_systems_whose_files_are_not_here_yet(self) -> None:
        self.assertEqual([system["id"] for system in self.render(ready={"ubuntu"})["systems"]], ["ubuntu"])

    def test_addresses_are_relative_so_the_dashboard_sees_the_computer(self) -> None:
        system = self.render()["systems"][0]
        urls = [system["kernel"]["url"], *(d["url"] for d in system["initrds"]),
                *(f["url"] for f in system["files"] if f["url"])]
        self.assertTrue(urls)
        for url in urls:
            self.assertFalse(url.startswith(("/", "http")), url)
        self.assertIn("seed/user-data", urls)

    def test_sizes_match_the_files_for_the_progress_bar(self) -> None:
        system = self.render()["systems"][0]
        self.assertEqual(system["kernel"]["bytes"], 1000)
        self.assertEqual(system["initrds"][0]["bytes"], 2000)
        seed = next(f for f in system["files"] if f["url"] == "seed/user-data")
        self.assertEqual(seed["bytes"], len(menu.render_seed("user-data", settings.parse(values())).encode()))

    def test_ubuntu_starts_from_the_image_it_brings(self) -> None:
        system = self.render()["systems"][0]
        self.assertIn("root=/dev/loop0", system["args"])
        self.assertNotIn("${", system["args"])
        paths = {f["path"] for f in system["files"]}
        self.assertIn(wifi.ROOT_IMAGE, paths)
        root_unit = next(f["text"] for f in system["files"] if f["path"].endswith("boot-anything-root.service"))
        self.assertIn(wifi.ROOT_IMAGE, root_unit)

    def test_keeps_the_extra_options_of_the_older_ubuntu(self) -> None:
        older = self.render()["systems"][1]
        self.assertIn("nomodeset", older["args"])

    def test_menu_fields_have_no_tabs_or_newlines(self) -> None:
        # The client splits each menu line at tabs.
        for system in self.render()["systems"]:
            for text in (system["label"], system["description"], *(part for fact in system["facts"] for part in fact)):
                self.assertNotIn("\t", text)
                self.assertNotIn("\n", text)

    def test_shows_the_password_only_when_the_settings_allow_it(self) -> None:
        shown = json.dumps(self.render())
        hidden = json.dumps(self.render(show_password=False))
        self.assertIn("ubuntu / k7mpw3xd", shown)
        self.assertNotIn("ubuntu / k7mpw3xd", hidden)

    def test_own_systems_start_as_written(self) -> None:
        custom = [{"label": "Lab image", "kernel": "http://10.0.0.5/k", "initrd": "http://10.0.0.5/i", "args": "quiet"}]
        system = self.render(custom=custom)["systems"][-1]
        self.assertEqual((system["kernel"]["url"], system["initrds"][0]["url"], system["args"]),
                         ("http://10.0.0.5/k", "http://10.0.0.5/i", "quiet"))


class FirmwareChoiceTest(unittest.TestCase):
    def test_takes_the_newest_intel_firmware_that_the_driver_knows(self) -> None:
        names = {"iwlwifi-so-a0-gf-a0-83.ucode.zst", "iwlwifi-so-a0-gf-a0-89.ucode.zst",
                 "iwlwifi-so-a0-gf-a0-93.ucode.zst", "iwlwifi-so-a0-gf-a0.pnvm.zst"}
        chosen = build.choose_iwlwifi(names, {"iwlwifi-so-a0-gf-a0-89.ucode"})
        self.assertEqual(chosen, {"iwlwifi-so-a0-gf-a0-89.ucode.zst", "iwlwifi-so-a0-gf-a0.pnvm.zst"})

    def test_newer_kind_of_intel_version_counts_as_newer(self) -> None:
        names = {"iwlwifi-bz-b0-fm-c0-92.ucode.zst", "iwlwifi-bz-b0-fm-c0-c101.ucode.zst",
                 "iwlwifi-bz-b0-fm-c0-c106.ucode.zst"}
        chosen = build.choose_iwlwifi(names, {"iwlwifi-bz-b0-fm-c0-c102.ucode"})
        self.assertEqual(chosen, {"iwlwifi-bz-b0-fm-c0-c101.ucode.zst"})

    def test_drops_intel_firmware_that_no_driver_asks_for(self) -> None:
        self.assertEqual(build.choose_iwlwifi({"iwlwifi-gone-a0-5.ucode.zst"}, set()), set())


class ImageTest(unittest.TestCase):
    def test_archive_is_the_same_for_the_same_files(self) -> None:
        first, second = build.Tree(), build.Tree()
        first.add("b/file", b"one")
        first.add_link("a/link", "../b/file")
        second.add_link("a/link", "../b/file")
        second.add("b/file", b"one")
        self.assertEqual(build.cpio(first), build.cpio(second))

    def test_archive_has_parent_folders_before_files(self) -> None:
        tree = build.Tree()
        tree.add("lib/firmware/x.bin", b"1")
        archive = build.cpio(tree)
        self.assertLess(archive.index(b"lib/firmware\0"), archive.index(b"lib/firmware/x.bin\0"))
        self.assertTrue(archive.rstrip(b"\0").endswith(b"TRAILER!!!"))

    @unittest.skipIf(sys.version_info < (3, 14), "The Linux builder uses Python 3.14's zstd.")
    def test_kernel_can_unpack_a_zstd_archive(self) -> None:
        from compression import zstd

        archive = build.cpio(build.Tree())
        self.assertEqual(zstd.decompress(build.compress(archive)), archive)

    def test_new_sections_follow_the_stub_and_grow_the_image(self) -> None:
        from tests.test_secureboot import tiny_pe

        stub = tiny_pe()
        image = build.add_sections(stub, [(".linux", b"K" * 3000), (".initrd", b"I" * 10)])
        pe = struct.unpack_from("<I", image, 0x3C)[0]
        self.assertEqual(struct.unpack_from("<H", image, pe + 6)[0], 4)
        table = pe + 24 + 240
        name, virtual_size, address, raw_size, offset = struct.unpack_from("<8sIIII", image, table + 2 * 40)
        self.assertEqual((name.rstrip(b"\0"), virtual_size, address % 0x1000, offset % 0x200), (b".linux", 3000, 0, 0))
        self.assertEqual(image[offset:offset + 3000], b"K" * 3000)
        size_of_image = struct.unpack_from("<I", image, pe + 24 + 56)[0]
        last_address = struct.unpack_from("<I", image, table + 3 * 40 + 12)[0]
        self.assertGreaterEqual(size_of_image, last_address + 10)

    def test_gzip_members_splits_an_apk(self) -> None:
        import gzip

        parts = [gzip.compress(b"signature"), gzip.compress(b"control"), gzip.compress(b"data")]
        self.assertEqual(build.gzip_members(b"".join(parts)), parts)


if __name__ == "__main__":
    unittest.main()
