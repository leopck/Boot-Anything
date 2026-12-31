"""ISO files: reading them, recognising them, what the menu does with them, and sending them in parts."""

from __future__ import annotations

import http.client
import io
import json
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from bootanything import app, isos, menu, network, remote
from bootanything.iso9660 import IsoError, read_contents
from bootanything.server import Server
from bootanything.settings import Settings

HOME = network.Interface("eth0", "Ethernet", "192.168.1.20", "255.255.255.0", "192.168.1.1")
SETTINGS = Settings("eth0", "192.168.1.1", ("memtest",), "k7mpw3xd")
MAC = "52-54-00-12-34-56"
TAR = shutil.which("bsdtar") or shutil.which("tar") or ""
CAN_MAKE_ISO = bool(TAR) and "bsdtar" in subprocess.run([TAR, "--version"], capture_output=True, text=True).stdout

ARCH = {"arch/boot/x86_64/vmlinuz-linux": b"k", "arch/boot/x86_64/initramfs-linux.img": b"i",
        "arch/boot/amd-ucode.img": b"u", "arch/x86_64/airootfs.sfs": b"s" * 5000}
MINT = {"casper/vmlinuz": b"k", "casper/initrd.lz": b"i", "casper/filesystem.squashfs": b"s"}
UBUNTU_SERVER = {"casper/vmlinuz": b"k", "casper/hwe-vmlinuz": b"k", "casper/initrd": b"i",
                 "casper/ubuntu-server-minimal.squashfs": b"s"}
KALI = {"live/vmlinuz-6.12": b"k", "live/initrd.img-6.12": b"i", "live/filesystem.squashfs": b"s",
        "boot/grub/grub.cfg": b"menuentry x {\n  linux /live/vmlinuz-6.12 boot=live components quiet splash noeject "
                              b"findiso=${iso_path} ip=frommedia username=kali hostname=kali\n}\n"}
FEDORA_LIVE = {"boot/x86_64/loader/linux": b"k", "boot/x86_64/loader/initrd": b"i", "LiveOS/squashfs.img": b"s"}
FEDORA_NET = {"images/pxeboot/vmlinuz": b"k", "images/pxeboot/initrd.img": b"i", "images/install.img": b"s"}
ROCKY = {**FEDORA_NET, "BaseOS/repodata/repomd.xml": b"x"}
PROXMOX = {"boot/linux26": b"k", "boot/initrd.img": b"i", "pve-base.squashfs": b"s"}
DEBIAN = {"install.amd/vmlinuz": b"k", "install.amd/initrd.gz": b"i", ".disk/info": b"Debian 13", "pool/a.deb": b"abc"}
ALPINE = {"boot/vmlinuz-lts": b"k", "boot/initramfs-lts": b"i", "boot/modloop-lts": b"s"}


@unittest.skipUnless(CAN_MAKE_ISO, "needs bsdtar, which can write ISO files")
class IsoCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.folder = self.root / "iso"
        self.folder.mkdir()

    def make(self, name: str, files: dict[str, bytes]) -> Path:
        source = Path(tempfile.mkdtemp(dir=self.root))
        for file, content in files.items():
            (source / file).parent.mkdir(parents=True, exist_ok=True)
            (source / file).write_bytes(content)
        path = self.folder / name
        subprocess.run([TAR, "-cf", str(path), "--format", "iso9660", "-C", str(source), "."], check=True)
        return path

    def start(self, files: dict[str, bytes]) -> isos.Start:
        start = isos.recognise(self.make("x.iso", files)).start
        assert start is not None
        return start


class ReadingTest(IsoCase):
    def test_reads_names_and_contents_in_deep_and_large_folders(self) -> None:
        files = {f"Folder With Space/a-rather-long-name-number-{n:03}.Txt": f"content {n}".encode() for n in range(120)}
        files["one/two/three/four/big.bin"] = bytes(range(256)) * 40
        path = self.make("x.iso", files)
        contents = read_contents(path)
        self.assertEqual(set(contents.files), set(files))
        for name in ("one/two/three/four/big.bin", "Folder With Space/a-rather-long-name-number-119.Txt"):
            pieces = list(contents.files[name].parts)
            self.assertEqual(b"".join(isos.read_range(path, pieces, 0, isos.count_bytes(pieces))), files[name])

    def test_refuses_what_is_no_iso(self) -> None:
        path = self.folder / "x.iso"
        for content in (b"", b"not an iso", b"\0" * 200_000):
            path.write_bytes(content)
            with self.assertRaisesRegex(IsoError, "not an ISO"):
                read_contents(path)

    def test_damaged_folder_is_reported_and_not_followed(self) -> None:
        path = self.make("x.iso", ARCH)
        with path.open("r+b") as file:
            file.seek(16 * 2048 + 156 + 10)
            file.write(b"\xff\xff\xff\x7f")
        with self.assertRaisesRegex(IsoError, "damaged"):
            read_contents(path)
        self.assertIsNone(isos.recognise(path).start)


class RecognisingTest(IsoCase):
    def test_arch_ignores_processor_updates_as_initrd(self) -> None:
        start = self.start(ARCH)
        self.assertEqual((start.kernel, start.initrd),
                         ("arch/boot/x86_64/vmlinuz-linux", "arch/boot/x86_64/initramfs-linux.img"))
        self.assertIn("archisobasedir=arch archiso_http_srv={files}/ ", start.args)

    def test_ubuntu_server_never_gets_the_option_that_cloud_init_reads(self) -> None:
        start = self.start(UBUNTU_SERVER)
        self.assertEqual(start.kernel, "casper/vmlinuz")
        self.assertIn("iso-url={disc}", start.args)
        self.assertNotIn(" url=", start.args)
        self.assertIn(" url={disc}", self.start(MINT).args)

    def test_debian_live_keeps_the_options_of_the_discs_own_menu(self) -> None:
        args = self.start(KALI).args
        self.assertIn("fetch={files}/live/filesystem.squashfs", args)
        self.assertIn("username=kali hostname=kali", args)
        self.assertNotIn("findiso", args)
        self.assertNotIn("ip=", args)  # live-boot takes the word dhcp for an address.
        self.assertNotIn("quiet", args)

    def test_red_hat_installers_use_packages_on_the_disc_when_there_are_any(self) -> None:
        self.assertIn("inst.stage2={files}/", self.start(FEDORA_NET).args)
        self.assertNotIn("inst.repo", self.start(FEDORA_NET).args)
        self.assertIn("inst.repo={files}/", self.start(ROCKY).args)
        self.assertIn("root=live:{files}/LiveOS/squashfs.img", self.start(FEDORA_LIVE).args)

    def test_unknown_layout_with_the_same_kernel_name_is_not_taken_for_opensuse(self) -> None:
        self.assertEqual(self.start({"boot/x86_64/loader/linux": b"k", "boot/x86_64/loader/initrd": b"i"}).kernel, "")

    def test_hostile_disc_cannot_add_commands_to_the_menu(self) -> None:
        hostile = {**KALI, "boot/grub/grub.cfg": b"linux /live/vmlinuz-6.12 ok=1 ${netX/mac} && poweroff || a|b `x`\n"}
        args = self.start(hostile).args
        self.assertIn("ok=1", args)
        for text in ("${netX", "&&", "||", "`"):
            self.assertNotIn(text, args)

    def test_disc_that_cannot_start_says_why_and_stays_out_of_the_menu(self) -> None:
        self.make("alpine.iso", ALPINE)
        partial = self.make("partial.iso", ARCH)
        with partial.open("r+b") as file:
            file.truncate(partial.stat().st_size - 4096)
        found = {iso.file: iso for iso in isos.Isos(self.folder).list()}
        self.assertIn("network drivers", found["alpine.iso"].note)
        self.assertIn("not complete", found["partial.iso"].note)
        self.assertEqual(isos.Isos(self.folder).startable(), [])

    def test_windows_disc_is_sent_to_the_windows_setup(self) -> None:
        path = self.folder / "Win11.iso"
        sector = b"\0NSR02" + b"\0" * 2042
        path.write_bytes(b"\0" * 2048 * 16 + b"\0BEA01" + b"\0" * 2042 + sector + b"\0" * 4096)
        found = isos.Isos(self.folder)
        self.assertTrue(found.list()[0].is_windows)
        self.assertEqual(found.windows_files(), ["Win11.iso"])

    def test_archive_of_the_disc_unpacks_to_the_same_files(self) -> None:
        iso = isos.recognise(self.make("debian.iso", DEBIAN))
        pieces = isos.find_pieces(iso, isos.TREE)
        assert pieces is not None
        archive = b"".join(isos.read_range(iso.path, pieces, 0, isos.count_bytes(pieces)))
        self.assertEqual(len(archive), isos.count_bytes(pieces))
        target = self.root / "unpacked"
        target.mkdir()
        subprocess.run([TAR, "-xf", "-", "-C", str(target)], input=archive, check=True)
        self.assertEqual((target / "cdrom/.disk/info").read_bytes(), b"Debian 13")
        self.assertEqual((target / "cdrom/pool/a.deb").read_bytes(), b"abc")


class MenuTest(IsoCase):
    def script(self, files: dict[str, bytes], name: str = "My disc 1.0.iso") -> str:
        self.make(name, files)
        return menu.render_menu(SETTINGS, {"memtest"}, isos=isos.Isos(self.folder).startable())

    def test_known_disc_starts_its_kernel_with_the_address_of_its_files(self) -> None:
        script = self.script(ARCH)
        iso_id = isos.Isos(self.folder).list()[0].id
        self.assertIn("item tab_iso ISO", script)
        self.assertIn("My disc 1.0${t}Arch Linux", script)
        self.assertIn(f"set kernel ${{iso}}/{iso_id}/files/arch/boot/x86_64/vmlinuz-linux", script)
        self.assertIn(f"archiso_http_srv=${{iso}}/{iso_id}/files/ ", script)

    def test_proxmox_gets_the_disc_and_debian_gets_its_files_in_memory(self) -> None:
        self.assertRegex(self.script(PROXMOX), r"initrd --name added \$\{iso\}/\w+/disc\.iso /proxmox\.iso ")
        self.assertRegex(self.script(DEBIAN), r"initrd --name added \$\{iso\}/\w+/tree\.cpio ")

    def test_unknown_disc_starts_as_a_drive(self) -> None:
        self.assertRegex(self.script({"EFI/BOOT/BOOTX64.EFI": b"x"}), r"sanboot .* \$\{iso\}/\w+/disc\.iso ")

    def test_menu_without_iso_files_has_no_such_page(self) -> None:
        self.assertNotIn("tab_iso", menu.render_menu(SETTINGS, {"memtest"}))

    def test_name_of_a_file_cannot_add_commands(self) -> None:
        self.assertNotIn("${", isos.recognise(self.make("a${x}|b.iso", ARCH)).label)


class ServingTest(IsoCase):
    def setUp(self) -> None:
        super().setUp()
        for target, replacement in (
            ("bootanything.app.find_interface", lambda name: HOME),
            ("bootanything.app.list_interfaces", lambda: [HOME]),
            ("bootanything.app.find_reply_interface", lambda interface: interface.name),
            ("bootanything.app.Library.request", lambda library, system_id: None),
            ("bootanything.app.Dnsmasq", mock.MagicMock()),
        ):
            patch = mock.patch(target, replacement)
            patch.start()
            self.addCleanup(patch.stop)
        self.path = self.make("arch.iso", ARCH)
        self.bootanything = app.BootAnything(self.root, 0)
        self.bootanything.change_settings(
            {"interface": "eth0", "router": "192.168.1.1", "systems": ["memtest"], "password": "k7mpw3xd"})
        self.server = Server(self.bootanything)
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"/boot/from/{MAC}/iso/{self.bootanything.isos.list()[0].id}"

    def ask(self, method: str, path: str, body: bytes | None = None, signed_in: bool = False,
            **headers: str) -> tuple[int, bytes, http.client.HTTPResponse]:
        if signed_in:
            headers["Cookie"] = f"boot_anything_key={self.bootanything.key}"
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        self.addCleanup(connection.close)
        connection.request(method, path, body, headers)
        response = connection.getresponse()
        return response.status, response.read(), response

    def test_sends_the_parts_that_a_drive_asks_for(self) -> None:
        whole = self.path.read_bytes()
        disc = f"{self.base}/disc.iso"
        self.assertEqual(self.ask("GET", disc)[:2], (200, whole))
        status, body, response = self.ask("GET", disc, Range="bytes=2048-4095")
        self.assertEqual((status, body), (206, whole[2048:4096]))
        self.assertEqual(response.headers["Content-Range"], f"bytes 2048-4095/{len(whole)}")
        self.assertEqual(self.ask("GET", disc, Range="bytes=-10")[:2], (206, whole[-10:]))
        self.assertEqual(self.ask("GET", disc, Range=f"bytes={len(whole) - 5}-99999999")[:2], (206, whole[-5:]))
        self.assertEqual(self.ask("GET", disc, Range=f"bytes={len(whole)}-")[0], 200)
        self.assertEqual(self.ask("HEAD", disc)[2].headers["Content-Length"], str(len(whole)))

    def test_sends_files_on_the_disc_and_nothing_else(self) -> None:
        system = f"{self.base}/files/arch/x86_64/airootfs.sfs"
        self.assertEqual(self.ask("GET", system)[:2], (200, b"s" * 5000))
        self.assertEqual(self.ask("GET", system, Range="bytes=4990-")[:2], (206, b"s" * 10))
        for path in ("files/../../key", "files/none", "tree.cpio", "", "files/"):
            self.assertEqual(self.ask("GET", f"{self.base}/{path}")[0], 404, path)
        self.assertEqual(self.ask("GET", f"/boot/from/{MAC}/iso/0000000000/disc.iso")[0], 404)

    def test_dashboard_follows_a_start(self) -> None:
        def stage() -> tuple[str, str]:
            computer = self.bootanything.computers.list()[0]
            return computer["stage"], computer["system"]

        self.ask("GET", f"{self.base}/files/arch/boot/x86_64/vmlinuz-linux")
        self.assertEqual(stage(), ("loading", "arch"))
        self.ask("GET", f"{self.base}/files/arch/x86_64/airootfs.sfs")
        self.assertEqual(stage(), ("started", "arch"))
        self.ask("GET", f"{self.base}/files/arch/boot/x86_64/vmlinuz-linux")
        self.assertEqual(stage(), ("started", "arch"))

    def test_upload_joins_the_menu_and_can_be_deleted(self) -> None:
        content = self.path.read_bytes()
        status, body, _ = self.ask("PUT", "/api/isos/My%20Arch.iso", content, signed_in=True)
        self.assertEqual(status, 200)
        uploaded = next(iso for iso in json.loads(body)["isos"] if iso["file"] == "My Arch.iso")
        self.assertTrue(uploaded["is_in_menu"])
        self.assertEqual((self.folder / "My Arch.iso").read_bytes(), content)
        self.assertEqual(self.ask("POST", f"/api/isos/{uploaded['id']}/remove", b"{}", signed_in=True)[0], 200)
        self.assertEqual([path.name for path in self.folder.iterdir()], ["arch.iso"])

    def test_upload_needs_the_key_and_a_harmless_name(self) -> None:
        self.assertEqual(self.ask("PUT", "/api/isos/x.iso", b"abc")[0], 401)
        self.assertEqual(self.ask("PUT", "/api/isos/x.iso", b"abc", signed_in=True, Origin="http://evil.example")[0], 401)
        for name in ("..%2Fx.iso", "x.txt", ".x.iso", "a%0Ab.iso", "a%2Fb.iso"):
            self.assertEqual(self.ask("PUT", f"/api/isos/{name}", b"abc", signed_in=True)[0], 400, name)
        self.assertEqual([path.name for path in self.folder.iterdir()], ["arch.iso"])

    def test_broken_or_too_large_upload_leaves_nothing_behind(self) -> None:
        with self.assertRaisesRegex(isos.UploadError, "too early"):
            self.bootanything.isos.store("x.iso", io.BytesIO(b"abc"), 10)
        with self.assertRaisesRegex(isos.UploadError, "free space"):
            self.bootanything.isos.store("x.iso", io.BytesIO(b"abc"), 10 ** 18)
        self.assertEqual([path.name for path in self.folder.iterdir()], ["arch.iso"])

    def test_iso_files_stay_off_the_internet(self) -> None:
        self.assertNotIn("tab_iso", self.bootanything.remote_menu(MAC.replace("-", ":")) or "")
        link = self.bootanything.remote.create("House")
        link = link or self.bootanything.remote.list()[0]
        self.assertIsNone(self.bootanything.remote.open(f"{remote.PREFIX}{link.token}{self.base}/disc.iso"))


if __name__ == "__main__":
    unittest.main()
