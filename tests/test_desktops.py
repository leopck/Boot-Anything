"""Windows and games on network disks. Run with: python3 -m unittest discover tests"""

from __future__ import annotations

import random
import re
import socket
import struct
import tempfile
import time
import unittest
import xml.etree.ElementTree as ElementTree
from dataclasses import replace
from pathlib import Path
from unittest import mock

from bootanything import fileshare, images, iscsi, menu, network, prepare, settings
from bootanything.computers import Computers
from bootanything.images import ImageError, Images, Task
from bootanything.layers import BLOCK_BYTES, Layer, LayeredDisk

MAC, OTHER_MAC = "52:54:00:12:34:56", "52:54:00:12:34:57"
SECTOR = 512


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)


class LayersTest(Folder):
    def test_reads_what_was_written_through_any_number_of_layers(self):
        size = 1 << 20
        model = bytearray(size)
        chance = random.Random(1)
        for depth in range(4):
            layers = [Layer(self.folder / str(i), size) for i in range(depth)]
            disk = LayeredDisk([*layers, Layer.create(self.folder / str(depth), size)], size)
            for _ in range(200):
                start = chance.randrange(size)
                length = min(size - start, chance.choice([1, SECTOR, BLOCK_BYTES, 5000, 70_000]))
                if chance.random() < 0.5:
                    data = bytes(chance.randrange(256) for _ in range(16)) * (length // 16 + 1)
                    disk.write(start, memoryview(data)[:length])
                    model[start:start + length] = data[:length]
                self.assertEqual(disk.read(start, length), model[start:start + length])
            disk.close()

    def test_absorbing_a_layer_changes_nothing_for_those_who_read_both(self):
        size = 64 * BLOCK_BYTES
        lower, upper = (Layer.create(self.folder / name, size) for name in "ab")
        lower.write_blocks(0, memoryview(b"a" * 8 * BLOCK_BYTES))
        upper.write_blocks(4 * BLOCK_BYTES, memoryview(b"b" * 8 * BLOCK_BYTES))
        before = LayeredDisk([lower, upper], size).read(0, size)
        lower.absorb(upper, size)
        self.assertEqual(LayeredDisk([lower, upper], size).read(0, size), before)
        self.assertEqual(LayeredDisk([lower], size).read(0, size), before)
        lower.close()
        upper.close()


class Client:
    """Just enough iSCSI to use a disk like a computer does."""

    def __init__(self, port, target):
        self.socket = socket.create_connection(("127.0.0.1", port), timeout=10)
        self.number = 1
        text = f"InitiatorName=iqn.test\0TargetName={target}\0SessionType=Normal\0AuthMethod=None\0".encode()
        self.send(0x43, 0x87, text)
        header, _ = self.receive()
        self.status = struct.unpack(">H", header[36:38])[0]

    def send(self, code, flags, data=b"", command=bytes(16), expected=0, unit=0):
        self.socket.sendall(struct.pack(
            ">BBHI", code, flags, 0, len(data)) + struct.pack(
            ">H6xIIII", unit, self.number, expected, self.number, 0) + command + data + bytes(-len(data) % 4))

    def receive(self):
        header = self.read_exactly(48)
        length = int.from_bytes(header[5:8], "big")
        return header, self.read_exactly(length + -length % 4)[:length]

    def read_exactly(self, length):
        data = b""
        while len(data) < length:
            part = self.socket.recv(length - len(data))
            if not part:
                raise ConnectionResetError
            data += part
        return data

    def read(self, sector, count, unit=0):
        self.send(0x01, 0xC0, command=struct.pack(">BBIBHB6x", 0x28, 0, sector, 0, count, 0),
                  expected=count * SECTOR, unit=unit)
        self.number += 1
        data = b""
        while True:
            header, part = self.receive()
            data += part
            if header[0] == 0x21 or header[1] & 1:
                return data, header[3]

    def write(self, sector, data, unit=0):
        """Half of the data goes with the command, and the rest when the server asks for it."""
        count = len(data) // SECTOR
        half = count // 2 * SECTOR
        self.send(0x01, 0xA0, data[:half], struct.pack(">BBIBHB6x", 0x2A, 0, sector, 0, count, 0), len(data), unit)
        self.number += 1
        header, _ = self.receive()
        if header[0] == 0x31:
            offset, length = struct.unpack(">II", header[40:48])
            part = data[offset:offset + length]
            self.socket.sendall(
                struct.pack(">BBHI", 0x05, 0x80, 0, len(part)) + header[8:24] + bytes(12)
                + struct.pack(">III", 0, offset, 0) + part)
            header, _ = self.receive()
        return header[3]

    def close(self):
        self.socket.close()


class ImageCase(Folder):
    """Images on a disk server that this computer connects to."""

    def setUp(self):
        super().setUp()
        # Sparse files make the usual sizes free on most systems, but not on all of them.
        for change in (mock.patch.dict(images.MIN_SIZE_GB, windows=1, games=1), mock.patch.object(images, "GIB", 1 << 22)):
            change.start()
            self.addCleanup(change.stop)
        self.started = []
        self.open_images()

    def open_images(self):
        self.images = Images(self.folder, self.started.append)
        self.server = iscsi.DiskServer(self.images, port=0)
        self.server.serve("127.0.0.1")
        self.port = self.server._listener.getsockname()[1]
        self.addCleanup(self.images.stop)
        self.addCleanup(self.server.stop)

    def boot(self, image_id, mac=MAC):
        """Start a computer the way the menu does."""
        client = self.connect(self.images.target_name(self.images.start(image_id, mac)))
        self.assertEqual(client.status, 0)
        client.read(0, 1)  # The server counts a computer just after its login, and before its first answer.
        return client

    def connect(self, target):
        client = Client(self.port, target)
        self.addCleanup(client.close)
        return client

    def shut_down(self, client):
        client.close()
        for _ in range(100):
            if not any(image["computers"] for image in self.images.list()):
                return
            time.sleep(0.02)
        self.fail("the server did not notice that the computer left")

    def make(self, kind="windows", name="Lab"):
        """An image whose preparation just finished."""
        self.images.create(name, kind, 1, 6, MAC)
        image = next(i for i in self.images.list() if i["name"] == name)
        session = self.images.start(image["id"] if kind == "windows" else self.images.startable()[0].id, MAC)
        (self.images.reports_folder / f"{session.token}.txt").write_text("done \n")
        self.images.collect_reports()
        return image["id"]

    def version(self, image_id, content):
        """Write to the image from its computer, and save that as a version."""
        client = self.boot(image_id)
        self.assertEqual(client.write(0, content * SECTOR * 8), 0)
        self.shut_down(client)
        self.images.save(image_id)


class ImagesTest(ImageCase):
    def test_every_start_is_fresh_and_no_computer_sees_what_another_writes(self):
        lab = self.make()
        self.version(lab, b"1")
        first, second = self.boot(lab), self.boot(lab, OTHER_MAC)
        self.assertEqual(first.write(3, b"x" * SECTOR * 2), 0)
        self.assertEqual(first.read(0, 8)[0], b"1" * SECTOR * 3 + b"x" * SECTOR * 2 + b"1" * SECTOR * 3)
        self.assertEqual(second.read(0, 8)[0], b"1" * SECTOR * 8)
        self.assertEqual(self.boot(lab).read(0, 8)[0], b"1" * SECTOR * 8)

    def test_changes_survive_restarts_until_they_are_saved(self):
        lab = self.make()
        self.version(lab, b"1")
        self.images.change(lab, MAC)
        self.assertEqual(self.boot(lab).write(0, b"2" * SECTOR * 8), 0)
        editor = self.boot(lab)
        self.assertEqual(editor.read(0, 8)[0], b"2" * SECTOR * 8)
        running = self.boot(lab, OTHER_MAC)
        self.assertEqual(running.read(0, 8)[0], b"1" * SECTOR * 8)
        with self.assertRaisesRegex(ImageError, "Shut down"):
            self.images.save(lab)
        editor.close()
        time.sleep(0.2)
        self.images.save(lab)
        # A computer that is running stays on its version, and gets the new one at its next start.
        self.assertEqual(running.read(0, 8)[0], b"1" * SECTOR * 8)
        self.assertEqual(self.boot(lab, OTHER_MAC).read(0, 8)[0], b"2" * SECTOR * 8)

    def test_merging_old_versions_keeps_their_content(self):
        lab = self.make()
        for number in range(images.KEPT_VERSIONS + 3):
            if number:
                self.images.change(lab, MAC)
            client = self.boot(lab)
            client.write(number * 8, bytes([65 + number]) * SECTOR * 8)
            self.shut_down(client)
            self.images.save(lab)
        self.assertEqual(len(self.images.list()[0]["versions"]), images.KEPT_VERSIONS)
        client = self.boot(lab)
        for number in range(images.KEPT_VERSIONS + 3):
            self.assertEqual(client.read(number * 8, 8)[0], bytes([65 + number]) * SECTOR * 8)

    def test_going_back_needs_an_unused_image(self):
        lab = self.make()
        self.version(lab, b"1")
        self.images.change(lab, MAC)
        self.version(lab, b"2")
        client = self.boot(lab)
        for refused in (self.images.go_back, self.images.remove):
            with self.assertRaisesRegex(ImageError, "using this image"):
                refused(lab)
        self.shut_down(client)
        self.images.go_back(lab)
        self.assertEqual(self.boot(lab).read(0, 8)[0], b"1" * SECTOR * 8)
        with self.assertRaisesRegex(ImageError, "no earlier version"):
            self.images.go_back(lab)

    def test_game_disk_comes_with_windows_and_is_changed_separately(self):
        lab = self.make()
        games = self.make("games", "Games")
        client = self.boot(lab)
        client.write(0, b"g" * SECTOR * 8, unit=1)
        self.shut_down(client)
        self.images.save(lab)
        self.images.save(games)
        player = self.boot(lab, OTHER_MAC)
        self.assertEqual(player.read(0, 8, unit=1)[0], b"g" * SECTOR * 8)
        self.assertEqual(player.read(0, 1, unit=2)[1], 2)  # There is no third disk.
        with self.assertRaisesRegex(ImageError, "game disk already"):
            self.images.create("More games", "games", 1, 0, MAC)

    def test_computers_carry_on_after_the_server_restarted(self):
        lab = self.make()
        self.version(lab, b"1")
        name = self.images.target_name(self.images.start(lab, MAC))
        client = self.connect(name)
        client.write(0, b"x" * SECTOR * 8)
        self.server.stop()
        self.images.stop()
        self.open_images()
        self.assertEqual(self.connect(name).read(0, 8)[0], b"x" * SECTOR * 8)

    def test_disks_need_the_name_that_the_menu_got(self):
        lab = self.make()
        self.version(lab, b"1")
        name = self.images.target_name(self.images.start(lab, MAC))
        self.assertEqual(self.connect(name[:-1] + ("0" if name[-1] != "0" else "1")).status, 0x0203)
        with self.assertRaisesRegex(ImageError, "not finished"):
            self.images.create("New", "windows", 1, 6, MAC)
            self.images.start(self.images.list()[-1]["id"], OTHER_MAC)

    def test_windows_takes_over_from_the_menu(self):
        lab = self.make()
        self.version(lab, b"1")
        name = self.images.target_name(self.images.start(lab, MAC))
        menu_client = self.connect(name)
        menu_client.read(0, 1)
        self.assertEqual(self.started, [])
        self.connect(name).read(0, 1)
        self.assertEqual(self.started, [MAC])
        with self.assertRaises(OSError):
            menu_client.read(0, 1)

    def test_a_write_with_a_missing_part_is_not_stored(self):
        lab = self.make()
        self.version(lab, b"1")
        client = self.boot(lab)
        client.send(0x01, 0xA0, b"", struct.pack(">BBIBHB6x", 0x2A, 0, 0, 0, 8, 0), 8 * SECTOR)
        header, _ = client.receive()
        self.assertEqual(header[0], 0x31)
        client.socket.sendall(struct.pack(">BBHI", 0x05, 0x80, 0, SECTOR) + header[8:24] + bytes(12)
                              + struct.pack(">III", 1, SECTOR, 0) + b"x" * SECTOR)
        with self.assertRaises(OSError):
            client.receive()

    def test_running_computers_keep_their_version_while_old_ones_are_merged(self):
        lab = self.make()
        for content in (b"1", b"2"):
            if content != b"1":
                self.images.change(lab, MAC)
            self.version(lab, content)
        running = self.boot(lab, OTHER_MAC)
        for number in range(images.KEPT_VERSIONS + 1):
            self.images.change(lab, MAC)
            editor = self.boot(lab)
            editor.write(0, bytes([97 + number]) * SECTOR * 8)
            editor.close()
            time.sleep(0.1)
            self.images.save(lab)
        self.assertEqual(running.read(0, 8)[0], b"2" * SECTOR * 8)

    def test_a_save_that_was_interrupted_is_finished_at_the_next_start(self):
        lab = self.make()
        self.version(lab, b"1")
        self.images.change(lab, MAC)
        editor = self.boot(lab)
        editor.write(0, b"2" * SECTOR * 8)
        self.shut_down(editor)
        with mock.patch.object(Images, "_save", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.images.save(lab)
        self.server.stop()
        self.images.stop()
        self.open_images()
        self.assertEqual([len(i["versions"]) for i in self.images.list()], [2])
        self.assertEqual(self.boot(lab).read(0, 8)[0], b"2" * SECTOR * 8)

    def test_server_survives_connections_that_break_at_once(self):
        lab = self.make()
        self.version(lab, b"1")
        for _ in range(100):
            client = socket.create_connection(("127.0.0.1", self.port))
            client.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            client.close()  # Sends a reset.
        self.assertEqual(self.boot(lab).read(0, 8)[0], b"1" * SECTOR * 8)

    def test_preparation_ends_with_its_report(self):
        self.images.create("Lab", "windows", 1, 6, MAC)
        lab = self.images.list()[0]["id"]
        with self.assertRaisesRegex(ImageError, "no changes to save"):
            self.images.save(lab)
        session = self.images.start(lab, MAC)
        self.assertEqual(self.images.find_preparation(MAC), (session, (Task.INSTALL,), 6))
        self.assertIsNone(self.images.find_preparation(OTHER_MAC))
        report = self.images.reports_folder / f"{session.token}.txt"
        report.write_text("Copying Windows \n")
        self.images.collect_reports()
        self.assertEqual(self.images.list()[0]["report"], "Copying Windows")
        report.write_text("done \n")
        self.images.collect_reports()
        self.assertIsNone(self.images.list()[0]["task"])
        self.assertIsNone(self.images.find_preparation(MAC))


class DesktopMenuTest(ImageCase):
    chosen = settings.parse({"interface": "eth0", "systems": ["memtest"], "password": "k7mpw3xd"})

    def render(self, mac, **changes):
        return menu.render_menu(replace(self.chosen, **changes), {"memtest"}, self.images.startable(), mac)

    def test_only_the_computer_that_makes_an_image_sees_it_before_the_first_version(self):
        lab = self.make()
        script = self.render(MAC)
        self.assertIn(f"set page desktops\nset default desktop_image-{lab}\nset timeout 10000\n", script)
        self.assertNotIn("menu Desktops", self.render(OTHER_MAC))
        self.version(lab, b"1")
        self.assertIn("set timeout 0\n", self.render(OTHER_MAC).split(":theme")[0])
        script = self.render(OTHER_MAC, autostart=f"image:{lab}")
        self.assertIn(f"set default desktop_image-{lab}\nset timeout 15000\n", script)
        labels = set(re.findall(r"^:(\S+)$", script, re.M))
        self.assertEqual(set(re.findall(r"^item (?:--key \d )?(\w[\w-]*) ", script, re.M)) - labels, set())


class PreparationTest(Folder):
    def render(self, *tasks):
        share = fileshare.FileShare(*(self.folder / name for name in ("samba", "windows", "drivers", "reports")), None)
        share._address = "192.168.1.20"
        return share.render("boot-anything.cmd", prepare.SCRIPT, **prepare.render_values(tasks, "ab12", 6, "install.wim"))

    def test_script_calls_only_what_it_contains(self):
        for tasks in ((Task.INSTALL, Task.FORMAT), (Task.ADAPT,), (Task.FORMAT,)):
            script = self.render(*tasks)
            labels = set(re.findall(r"^:(\w+)", script, re.M))
            used = set(re.findall(r"\b(?:call :|goto )(\w+)", script))
            self.assertEqual(used - labels, set())
            self.assertNotIn("@{", script)
            self.assertEqual("call :install_windows\r\n" in script, Task.INSTALL in tasks)

    def test_script_erases_only_disks_that_it_recognised(self):
        """Every `clean` follows the selection of a disk that :look found by Boot-Anything's name."""
        script = self.render(Task.INSTALL, Task.FORMAT).replace("\r", "")
        parts = re.findall(r"\n\(\n(.*?)\n\) >X:\\diskpart\.txt", script, re.S)
        cleaning = [part for part in parts if "echo clean" in part]
        self.assertEqual(len(cleaning), 2)
        for part, name in zip(cleaning, ("games", "windows")):
            self.assertTrue(part.lstrip().startswith(f"echo select disk %{name}%"))
            block = script[:script.index(part)].rsplit("\n:", 1)[1]
            self.assertIn(f"if not defined {name} call :stop", block)
        self.assertIn('find "Boot-Any Windows"', script)

    def test_script_copies_only_files_that_the_menu_hands_over(self):
        copied = set(re.findall(r"System32\\([\w-]+\.xml)", self.render(Task.INSTALL)))
        self.assertEqual(copied, set(prepare.FILES))
        start = menu.render_image_start("525400123456", "192.168.1.20", 3260, "iqn.x:t", True, "0a1b")
        for name in prepare.FILES:
            self.assertIn(f"initrd --name {name} ${{own}}/{name} {name} ||", start)
            ElementTree.fromstring(prepare.FILES[name].split("?>")[-1])

    def test_reads_the_editions_of_windows(self):
        text = ("<WIM><IMAGE INDEX=\"1\"><NAME>Windows 11 Home</NAME></IMAGE>"
                "<IMAGE INDEX=\"6\"><DISPLAYNAME>Windows 11 Pro</DISPLAYNAME></IMAGE></WIM>").encode("utf-16")
        header = b"MSWIM\0\0\0".ljust(72, b"\0") + struct.pack("<QQQ", len(text) | 2 << 56, 300, len(text))
        (self.folder / "install.wim").write_bytes(header.ljust(300, b"\0") + text)
        self.assertEqual(prepare.read_editions(self.folder), [
            {"number": 1, "name": "Windows 11 Home"}, {"number": 6, "name": "Windows 11 Pro"}])
        self.assertEqual(prepare.read_editions(self.folder / "missing"), [])


class ClaimTest(unittest.TestCase):
    """A computer may only ask for its own disks."""

    def is_at(self, system, output, address="192.168.1.50"):
        answers = {"arp": output, "ip": output, "ifconfig": ""}
        with mock.patch.object(network.platform, "system", return_value=system), \
                mock.patch.object(network, "_output", side_effect=lambda command, *_: answers[command]), \
                mock.patch.object(network, "list_interfaces", return_value=[]):
            return network.is_computer_at("52:54:00:12:04:56", address)

    def test_compares_the_claim_with_the_table_of_the_server(self):
        self.assertTrue(self.is_at("Linux", "192.168.1.50 dev eth0 lladdr 52:54:00:12:04:56 REACHABLE"))
        self.assertTrue(self.is_at("Darwin", "? (192.168.1.50) at 52:54:0:12:4:56 on en0 ifscope [ethernet]"))
        self.assertFalse(self.is_at("Linux", "192.168.1.50 dev eth0 lladdr 52:54:00:99:99:99 REACHABLE"))
        self.assertFalse(self.is_at("Linux", "192.168.1.50 dev eth0 FAILED"))
        self.assertFalse(self.is_at("Darwin", "192.168.1.50 (192.168.1.50) -- no entry"))


class DesktopProgressTest(unittest.TestCase):
    def test_follows_windows_from_the_menu_to_its_disk(self):
        now = [0.0]
        computers = Computers(clock=lambda: now[0])
        computers.start_image(MAC, "192.168.1.50", "Lab")
        computers.request_file(MAC, "192.168.1.50", "windows", "media/sources/boot.wim")
        self.assertEqual(computers.list()[0]["system"], "Lab")
        now[0] = 400
        self.assertIn("another network adapter", computers.list()[0]["hint"])
        computers.image_started(MAC)
        self.assertEqual((computers.list()[0]["stage"], computers.list()[0]["hint"]), ("started", None))


if __name__ == "__main__":
    unittest.main()
