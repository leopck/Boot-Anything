"""Run with: python3 -W error -m unittest tests.test_remote"""

from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bootanything import catalog, menu, remote, settings

MAC = "52-54-00-12-34-56"


def everything(**changes) -> settings.Settings:
    return settings.parse({
        "interface": "eth0", "router": "192.168.1.1", "systems": [s.id for s in catalog.SYSTEMS],
        "password": "k7mpw3xd",
        "custom": [{"label": "Lab image", "kernel": "http://10.0.0.5/k", "initrd": "", "args": ""}], **changes})


def read_cpio(archive: bytes) -> dict[str, tuple[int, bytes]]:
    """Name to (mode, content), the way Linux unpacks a "newc" archive."""
    found, offset = {}, 0
    while True:
        assert archive[offset:offset + 6] == b"070701", offset
        fields = [int(archive[offset + 6 + 8 * i:offset + 14 + 8 * i], 16) for i in range(13)]
        mode, size, name_size = fields[1], fields[6], fields[11]
        name_start = offset + 110
        name = archive[name_start:name_start + name_size - 1].decode()
        data_start = name_start + name_size + (-(110 + name_size) % 4)
        if name == "TRAILER!!!":
            return found
        found[name] = (mode, archive[data_start:data_start + size])
        offset = data_start + size + (-size % 4)


class LinksTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = Path(self.folder.name) / "remote.json"
        self.links = remote.RemoteLinks(self.path)

    def tearDown(self):
        self.folder.cleanup()

    def test_a_link_opens_only_the_files_a_computer_elsewhere_needs(self):
        token = self.links.create("Office").token
        allowed = ["menu.png", "ipxe.efi", "autoexec.ipxe", f"from/{MAC}/menu.ipxe", f"from/{MAC}/report",
                   f"from/{MAC}/started",
                   f"from/{MAC}/seed/user-data", f"from/{MAC}/systems/ubuntu/squashfs",
                   f"from/{MAC}/systems/memtest/memtest86plus"]
        for rest in allowed:
            with self.subTest(rest=rest):
                request = self.links.open(f"/remote/{token}/boot/{rest}")
                self.assertIsNotNone(request)
                self.assertEqual(request.boot_path, f"/boot/{rest}")
        refused = [f"from/{MAC}/windows/boot-anything.cmd", f"from/{MAC}/images/0a1b/start.ipxe",
                   f"from/{MAC}/systems/windows/wimboot", f"from/{MAC}/systems/debian-live/vmlinuz",
                   f"from/{MAC}/systems/ubuntu/../../remote.json", "snponly.efi", "undionly.kpxe", ""]
        for rest in refused:
            with self.subTest(rest=rest):
                self.assertIsNone(self.links.open(f"/remote/{token}/boot/{rest}"))

    def test_a_removed_link_is_refused_at_once(self):
        link = self.links.create("Lost stick")
        kept = self.links.create("Office")
        self.links.remove(link.id)
        self.assertIsNone(self.links.open(f"/remote/{link.token}/boot/from/{MAC}/menu.ipxe"))
        self.assertIsNotNone(self.links.open(f"/remote/{kept.token}/boot/from/{MAC}/menu.ipxe"))
        reloaded = remote.RemoteLinks(self.path)
        self.assertIsNone(reloaded.find(link.token))
        self.assertEqual(reloaded.find(kept.token), kept)

    def test_unknown_and_malformed_tokens_are_refused(self):
        token = self.links.create("Office").token
        for path in (f"/remote/{token[:-1]}x/boot/menu.png", f"/remote/{token[:-1]}/boot/menu.png",
                     "/remote//boot/menu.png", f"/boot/{token}/menu.png", f"/remote/{token}"):
            with self.subTest(path=path):
                self.assertIsNone(self.links.open(path))

    def test_tokens_are_long_random_and_different_for_each_link(self):
        first, second = self.links.create("A"), self.links.create("B")
        self.assertRegex(first.token, r"^[A-Za-z0-9_-]{43}$")
        self.assertNotEqual(first.token, second.token)
        self.assertNotEqual(first.id, second.id)
        self.assertNotIn(first.token, first.id)

    def test_only_the_owner_can_read_the_saved_tokens(self):
        self.links.create("Office")
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
        self.assertEqual(json.loads(self.path.read_text())["links"][0]["name"], "Office")

    def test_names_that_do_not_fit_are_refused(self):
        for name in ("", "   ", "x" * (remote.MAX_NAME_LENGTH + 1), "Büro", None):
            with self.subTest(name=name), self.assertRaises(remote.RemoteError):
                self.links.create(name)

    def test_firmware_https_boot_gets_a_script_that_uses_only_its_own_link(self):
        link = self.links.create("Office")
        self.assertIsNone(self.links.render_autoexec(link))
        self.links.set_address("https://boot-anything.example.ts.net")
        script = self.links.render_autoexec(link)
        self.assertIn(f"set base https://boot-anything.example.ts.net/remote/{link.token}/boot", script)
        self.assertNotIn("proxydhcp", script)
        self.assertNotIn("http://", script)

    def test_the_address_must_be_https_without_a_path(self):
        self.links.set_address("https://boot-anything.example.ts.net/")
        self.assertEqual(remote.RemoteLinks(self.path).address, "https://boot-anything.example.ts.net")
        link = self.links.create("Office")
        self.assertEqual(link.base(self.links.address),
                         f"https://boot-anything.example.ts.net/remote/{link.token}/boot")
        for address in ("http://boot-anything.example.org", "https://boot-anything.example.org/boot",
                        "https://user@boot-anything.example.org", "https://boot deck.org", "boot-anything.example.org"):
            with self.subTest(address=address), self.assertRaises(remote.RemoteError):
                self.links.set_address(address)


class RequestsTest(unittest.TestCase):
    def test_requests_through_a_proxy_are_recognised(self):
        self.assertFalse(remote.is_forwarded({"Host": "192.168.1.20:8080"}))
        for header in ("X-Forwarded-For", "Forwarded", "Tailscale-Funnel-Request", "CF-Connecting-IP"):
            with self.subTest(header=header):
                self.assertTrue(remote.is_forwarded({header: "203.0.113.7"}))

    def test_the_dashboard_shows_the_address_that_the_proxy_saw(self):
        self.assertEqual(remote.client_address({"X-Forwarded-For": "203.0.113.7, 10.0.0.1"}, "127.0.0.1"),
                         "203.0.113.7")
        self.assertEqual(remote.client_address({}, "127.0.0.1"), "127.0.0.1")

    def test_logs_never_show_a_token(self):
        line = '"GET /remote/CoG-7DoUenprJveUxMc3QCpg6SILo7Yx7THjQjjDhKI/boot/menu.png HTTP/1.1" 200'
        self.assertEqual(remote.redact(line), '"GET /remote/…/boot/menu.png HTTP/1.1" 200')


class RemoteMenuTest(unittest.TestCase):
    def test_menu_elsewhere_offers_no_windows_no_systems_of_your_own_and_no_local_only_systems(self):
        limited = remote.limit_settings(everything())
        self.assertNotIn("windows", limited.systems)
        self.assertNotIn("debian-live", limited.systems)
        self.assertNotIn("racing", limited.systems)
        self.assertEqual(limited.custom, ())
        self.assertLessEqual({"ubuntu", "memtest", "debian-install"}, set(limited.systems))
        script = menu.render_menu(limited, {"ubuntu", "memtest", "windows", "debian-live"}, (), MAC.replace("-", ":"))
        self.assertNotIn("window_windows", script)
        self.assertNotIn("debian_debian-live", script)
        self.assertNotIn("monitor_custom", script)
        self.assertIn("ubuntu_ubuntu", script)

    def test_a_system_that_starts_by_itself_is_dropped_when_it_is_not_offered_elsewhere(self):
        self.assertIsNone(remote.limit_settings(everything(autostart="debian-live")).autostart)
        self.assertEqual(remote.limit_settings(everything(autostart="memtest")).autostart, "memtest")
        self.assertEqual(remote.limit_settings(everything(autostart="disk")).autostart, "disk")

    def test_every_system_offered_elsewhere_exists(self):
        self.assertLessEqual(remote.REMOTE_SYSTEMS | remote.CA_BUNDLE_SYSTEMS, set(catalog.BY_ID))


class CertificateAuthoritiesTest(unittest.TestCase):
    def test_linux_finds_the_list_where_ubuntus_curl_looks(self):
        archive = remote.cpio_file(remote.CA_BUNDLE_PATH, b"-----BEGIN CERTIFICATE-----\n")
        files = read_cpio(archive)
        self.assertEqual(files[remote.CA_BUNDLE_PATH], (0o100644, b"-----BEGIN CERTIFICATE-----\n"))
        for folder in ("etc", "etc/ssl", "etc/ssl/certs"):
            self.assertEqual(files[folder][0], 0o040755)
        self.assertEqual(len(archive) % 4, 0)

    def test_the_list_follows_the_ubuntu_initrd_on_a_four_byte_boundary(self):
        for size in (100, 101, 102, 103):
            with self.subTest(size=size):
                suffix = remote.initrd_suffix("ubuntu", "initrd", size, b"pem")
                self.assertEqual((size + suffix.index(b"070701")) % 4, 0)
                self.assertEqual(set(suffix[:suffix.index(b"070701")]), set() if size % 4 == 0 else {0})
        self.assertEqual(remote.initrd_suffix("ubuntu", "vmlinuz", 100, b"pem"), b"")
        self.assertEqual(remote.initrd_suffix("memtest", "initrd", 100, b"pem"), b"")

    def test_ssl_cert_file_chooses_the_list(self):
        with tempfile.NamedTemporaryFile(suffix=".pem") as bundle, \
                mock.patch.dict(os.environ, {"SSL_CERT_FILE": bundle.name}):
            self.assertEqual(remote.find_ca_bundle(), Path(bundle.name))


if __name__ == "__main__":
    unittest.main()
