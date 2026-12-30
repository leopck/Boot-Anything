"""Run with: python3 -m unittest discover tests"""

from __future__ import annotations

import hashlib
import http.client
import json
import re
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from bootanything import __main__ as command, app, catalog, downloads, fileshare, menu, network, settings, signedboot
from bootanything.computers import Computers
from bootanything.server import Server
from tests.test_hardware import make_report

HOME = network.Interface("eth0", "Ethernet", "192.168.1.20", "255.255.255.0", "192.168.1.1")
OFFICE = network.Interface("eth0", "Ethernet", "10.1.0.20", "255.255.0.0", "10.1.0.1")
MAC = "52:54:00:12:34:56"
PC = f"/boot/from/{MAC.replace(':', '-')}"
LOOPBACK = network.Interface("eth0", "Ethernet", "127.0.0.1", "255.0.0.0", None)


def values(**changes):
    return {"interface": "eth0", "router": "192.168.1.1", "systems": ["ubuntu", "memtest", "debian-install"],
            "password": "k7mpw3xd", **changes}


class MenuTest(unittest.TestCase):
    everything = settings.parse(values(
        systems=[s.id for s in catalog.SYSTEMS],
        custom=[{"label": "Lab image", "kernel": "http://10.0.0.5/k", "initrd": "", "args": ""}]))

    def render(self, chosen, ready=downloads.STORED):
        return menu.render_menu(chosen, ready)

    def test_every_choice_and_goto_leads_to_a_label(self):
        script = self.render(self.everything)
        labels = set(re.findall(r"^:(\S+)$", script, re.M))
        targets = set(re.findall(r"\bgoto (\w[\w-]*)", script))
        targets |= set(re.findall(r"^item (?:--key \d )?(\w[\w-]*) ", script, re.M))
        self.assertEqual(targets - labels, set())
        self.assertNotRegex(script, r"(?m)^@")

    def test_network_adapter_is_closed_before_the_system_starts(self):
        script = self.render(self.everything)
        self.assertRegex(script, r"(?s):hand_over\n.*?\|\| ifclose\n[^:]*\nboot ")
        for name in ("start_shim", "start_memtest", "window_windows"):
            block = script.split(f"\n:{name}\n")[1].split("\n:")[0]
            self.assertTrue(block.rstrip().split("\n\n")[0].endswith("goto hand_over"))

    def test_systems_still_downloading_are_left_out(self):
        script = self.render(settings.parse(values()), ready={"memtest"})
        self.assertNotIn("ubuntu_ubuntu ", script)
        self.assertNotIn("item tab_run", script)
        self.assertIn("chip_memtest", script)
        self.assertIn("debian_debian-install", script)

    def test_sections_fit_on_one_page_of_the_graphical_menu(self):
        script = self.render(self.everything)
        for page in script.split("\nmenu ")[1:]:
            self.assertLessEqual(len(re.findall(r"^item --key", page.split("\ngoto ")[0], re.M)), 9)

    def test_autostart_opens_the_section_of_the_system(self):
        script = self.render(settings.parse(values(autostart="memtest", autostart_s=20)))
        self.assertIn("set page repair\nset default chip_memtest\nset timeout 20000\n", script)
        self.assertIn("set timeout 0\n", self.render(settings.parse(values())).split(":theme")[0])

    def test_kernels_get_a_shim_only_when_secure_boot_may_be_on(self):
        chosen = settings.parse(values(secure_boot=True))
        self.assertNotIn("set shim", self.render(chosen))
        script = menu.render_menu(chosen, downloads.STORED, uses_shims=True)
        self.assertIn("set shim ${base}/signed/ubuntu-shimx64.efi\ngoto start_linux", script)

    def test_password_appears_only_when_asked_for(self):
        self.assertIn("ubuntu / k7mpw3xd", self.render(settings.parse(values())))
        self.assertNotIn("k7mpw3xd", self.render(settings.parse(values(show_password=False))))

    def test_user_data_survives_quotes_in_the_password(self):
        text = menu.render_seed("user-data", settings.parse(values(password="a\"b:'c", show_password=False)))
        self.assertEqual(json.loads(text.split("\n", 1)[1])["users"][0]["plain_text_passwd"], "a\"b:'c")


class SettingsTest(unittest.TestCase):
    def rejects(self, field, **changes):
        with self.assertRaises(settings.SettingsError) as caught:
            settings.parse(values(**changes))
        self.assertEqual(caught.exception.field, field)

    def test_rejects_text_that_would_change_the_boot_script(self):
        custom = {"label": "x", "kernel": "http://a/k"}
        self.rejects("custom", custom=[{**custom, "label": "x\nshell"}])
        self.rejects("custom", custom=[{**custom, "args": "quiet || shell"}])
        self.rejects("custom", custom=[{**custom, "args": "${net0/mac}"}])
        self.rejects("custom", custom=[{**custom, "kernel": "file:///etc/passwd"}])

    def test_rejects_unusable_choices(self):
        self.rejects("systems", systems=[])
        self.rejects("systems", systems=["beos"])
        self.rejects("password", password="a b c d")
        self.rejects("autostart", autostart="gparted")
        self.rejects("ssh_keys", ssh_keys="-----BEGIN OPENSSH PRIVATE KEY-----")

    def test_settings_saved_before_http_boot_keep_pxe_and_secure_boot(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "settings.json")
            path.write_text(json.dumps(values(secure_boot=True)))
            saved = settings.load(path)
            self.assertIs(saved.boot_method, settings.BootMethod.PXE)
            self.assertTrue(saved.secure_boot)
            self.assertEqual(saved.router, HOME.router)

    def test_rejects_unknown_boot_methods_and_unsigned_http_boot_with_secure_boot(self) -> None:
        self.rejects("boot_method", boot_method="other")
        self.rejects("boot_method", boot_method="http", secure_boot=True)

    def test_saved_file_is_private_and_reads_back(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "settings.json")
            saved = settings.parse(values(ssh_keys="ssh-ed25519 AAAAC3Nz me@home\n", autostart="disk"))
            settings.save(path, saved)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(settings.load(path), saved)


class NetworkTest(unittest.TestCase):
    def test_linux_skips_containers_and_vpns(self):
        def link(name, address, *flags):
            return {"ifname": name, "flags": ["UP", *flags],
                    "addr_info": [{"family": "inet", "local": address, "prefixlen": 24}]}
        addresses = json.dumps([link("lo", "127.0.0.1"), link("eno1", "192.168.1.20"),
                                link("docker0", "172.17.0.1"), link("corp", "10.9.0.2", "POINTOPOINT")])
        routes = json.dumps([{"dev": "corp"}, {"dev": "eno1", "gateway": "192.168.1.9", "metric": 600},
                             {"dev": "eno1", "gateway": "192.168.1.1", "metric": 100}])
        self.assertEqual(network.parse_linux(addresses, routes),
                         [network.Interface("eno1", "eno1", "192.168.1.20", "255.255.255.0", "192.168.1.1")])

    def test_macos_skips_inactive_and_vpns(self):
        text = (
            "lo0: flags=8049<UP,LOOPBACK> mtu 16384\n\tinet 127.0.0.1 netmask 0xff000000\n"
            "en0: flags=8863<UP> mtu 1500\n\tinet 192.168.1.20 netmask 0xffffff00 broadcast 192.168.1.255\n\tstatus: active\n"
            "en5: flags=8863<UP> mtu 1500\n\tinet 10.0.0.3 netmask 0xffffff00\n\tstatus: inactive\n"
            "utun4: flags=8051<UP,POINTOPOINT> mtu 1400\n\tinet 10.8.0.2 --> 10.8.0.2 netmask 0xffffffff\n")
        self.assertEqual(network.parse_ifconfig(text), [("en0", "192.168.1.20", "255.255.255.0")])


class ComputersTest(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.computers = Computers(clock=lambda: self.now)

    def one(self):
        [computer] = self.computers.list()
        return computer

    def ask(self):
        self.computers.read_dnsmasq_line(f"dnsmasq-dhcp[1]: 3390436962 PXE(en0) {MAC} proxy\n")

    def test_follows_a_start_to_the_login_screen(self):
        self.ask()
        self.assertEqual(self.one()["stage"], "asked")
        self.computers.read_dnsmasq_line("dnsmasq-tftp[1]: sent /data/tftp/snponly.efi to 192.168.1.50\n")
        self.assertEqual(self.one()["stage"], "boot_file")
        self.ask()  # iPXE asks again while it opens the menu.
        self.assertEqual(self.one()["stage"], "boot_file")
        self.computers.report(MAC, "192.168.1.50", {"maker": "LENOVO", "model": "82LU", "cpu": "i7\0\0"})
        self.assertEqual((self.one()["stage"], self.one()["cpu"]), ("menu", "i7"))
        for name, stage in (("vmlinuz", "loading"), ("initrd", "loading"), ("squashfs", "started"),
                            ("squashfs.verity", "started")):
            self.computers.request_file(MAC, "192.168.1.51", "ubuntu", name)
            self.assertEqual(self.one()["stage"], stage)
        self.computers.request_seed(MAC, "192.168.1.51")
        self.assertEqual((self.one()["stage"], self.one()["address"]), ("ready", "192.168.1.51"))
        self.now = 9999
        self.assertIsNone(self.one()["hint"])

    def test_explains_where_a_computer_is_stuck(self):
        self.ask()
        self.assertIsNone(self.one()["hint"])
        self.now += 60
        self.assertIn("firewall", self.one()["hint"])
        self.computers.read_dnsmasq_line("dnsmasq-tftp[1]: sent /data/tftp/snponly.efi to 192.168.1.50")
        self.now += 60
        self.assertIn("Secure Boot", self.one()["hint"])
        self.computers.request_file(MAC, "192.168.1.50", "ubuntu", "initrd")
        self.now += 200
        self.assertIn("Safe graphics", self.one()["hint"])

    def test_follows_windows_to_its_file_share(self):
        self.computers.request_file(MAC, "192.168.1.50", "windows", "media/sources/boot.wim")
        self.now += 200
        self.assertIn("4450", self.one()["hint"])
        # Windows often gets another address than iPXE had.
        self.computers.connect_windows("192.168.1.61")
        self.assertEqual((self.one()["stage"], self.one()["address"]), ("started", "192.168.1.61"))


class WindowsTest(unittest.TestCase):
    link = "https://software.download.prss.microsoft.com/dbazure/Windows11_x64.iso?t=1&P1=2"

    def test_accepts_only_links_from_microsoft(self):
        self.assertEqual(downloads.check_windows_link(f" {self.link}\n").name, "Windows11_x64.iso")
        for link in ("", self.link.replace("https", "http"), "https://microsoft.com.evil.example/w.iso",
                     "https://evilmicrosoft.com/w.iso", "https://www.microsoft.com/software-download/windows11"):
            with self.assertRaises(downloads.DownloadError, msg=link):
                downloads.check_windows_link(link)

    def test_setup_script_connects_to_this_server(self):
        with tempfile.TemporaryDirectory() as folder:
            share = fileshare.FileShare(Path(folder, "samba"), Path(folder), Path(folder), Path(folder), lambda address: None)
            share._address = "192.168.1.20"
            script = share.render("boot-anything.cmd")
            password = Path(folder, "samba", "password").read_text()
        self.assertIn(rf"set account=/user:boot-anything {password} /persistent:no /TCPPORT:4450", script)
        self.assertIn(r"set share=Z: \\192.168.1.20\windows %account%", script)
        self.assertNotRegex(script, r"[{}]|[^\r]\n")
        self.assertIsNone(share.render("password"))

    def test_recognises_a_computer_in_the_log_of_samba(self):
        line = (r"  Auth: [SMB2,(null)] user [WORKGROUP]\[boot-anything] at [Mon, 28 Dec 2026 10:07:28.737396 UTC] with "
                r"[NTLMv2] status [NT_STATUS_OK] workstation [MININT] remote host [ipv4:10.0.0.7:49700] became [LAB]")
        self.assertEqual(fileshare.SIGNED_IN.search(line)[1], "10.0.0.7")
        self.assertIsNone(fileshare.SIGNED_IN.search(line.replace("STATUS_OK", "STATUS_LOGON_FAILURE")))


class DownloadTest(unittest.TestCase):
    content = b"system image " * 200_000

    def setUp(self):
        test = self

        class Origin(BaseHTTPRequestHandler):
            requests: list = []

            def do_GET(self):
                self.requests.append(self.headers.get("Range"))
                start = int((self.headers.get("Range") or "bytes=0-")[6:-1])
                self.send_response(206 if start else 200)
                self.send_header("Content-Length", str(len(test.content) - start))
                self.end_headers()
                # The first answer breaks off half way.
                end = len(test.content) // 2 if len(self.requests) == 1 else None
                self.wfile.write(test.content[start:end])

            def log_message(self, *_):
                pass

        self.origin = Origin
        self.server = HTTPServer(("127.0.0.1", 0), Origin)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.folder = tempfile.TemporaryDirectory()
        self.target = Path(self.folder.name, "image")
        self.url = f"http://127.0.0.1:{self.server.server_port}/image"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.folder.cleanup()

    def test_continues_after_a_broken_connection(self):
        remote = downloads.RemoteFile(self.url, hashlib.sha512(self.content).hexdigest())
        downloads.fetch(remote, self.target, lambda _: None)
        self.assertEqual(self.target.read_bytes(), self.content)
        self.assertEqual(self.origin.requests, [None, f"bytes={len(self.content) // 2}-"])

    def test_deletes_a_file_with_the_wrong_checksum(self):
        with self.assertRaisesRegex(downloads.DownloadError, "does not match"):
            downloads.fetch(downloads.RemoteFile(self.url, "0" * 64), self.target, lambda _: None)
        self.assertFalse(self.target.exists())

    def test_reads_every_style_of_checksum_list(self):
        checksum = "ab" * 32
        for line in (f"{checksum}  a.iso", f"{checksum} *a.iso", f"{checksum}  v9.20/a.iso", f"<p>{checksum}  a.iso</p>"):
            self.assertEqual(downloads.find_checksum(f"{'cd' * 32}  a.iso.zip\n{line}\n", "a.iso"), checksum)
        with self.assertRaises(downloads.DownloadError):
            downloads.find_checksum(f"{checksum}  b.iso", "a.iso")


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.interface = HOME
        for target, replacement in (
            ("bootanything.app.find_interface", lambda name: self.interface),
            ("bootanything.app.list_interfaces", lambda: [self.interface]),
            ("bootanything.app.find_reply_interface", lambda interface: interface.name),
            ("bootanything.app.Library.request", lambda library, system_id: None),
        ):
            patch = mock.patch(target, replacement)
            patch.start()
            self.addCleanup(patch.stop)
        dnsmasq = mock.patch("bootanything.app.Dnsmasq")
        self.dnsmasq = dnsmasq.start().return_value
        self.dnsmasq.check_failure.return_value = None
        self.dnsmasq.is_waiting = False
        self.dnsmasq.lines = []
        self.addCleanup(dnsmasq.stop)
        self.bootanything = app.BootAnything(Path(self.folder.name), 0)
        self.server = Server(self.bootanything)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.folder.cleanup)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def ask(self, method, path, body=None, signed_in=True, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        if signed_in:
            headers["Cookie"] = f"boot_anything_key={self.bootanything.key}"
        connection.request(method, path, json.dumps(body) if body is not None else None, headers)
        response = connection.getresponse()
        content = response.read().decode("utf-8", "replace")
        connection.close()
        return response, content

    def test_website_needs_the_key(self):
        self.assertEqual(self.ask("GET", "/api/state", signed_in=False)[0].status, 401)
        self.assertEqual(self.ask("POST", "/api/settings", values(), signed_in=False)[0].status, 401)
        self.assertIn("Open the setup link", self.ask("GET", "/", signed_in=False)[1])
        self.assertIn("Open the setup link", self.ask("GET", "/?key=wrong", signed_in=False)[1])
        response, _ = self.ask("GET", f"/?key={self.bootanything.key}", signed_in=False)
        self.assertEqual((response.status, response.headers["Location"]), (303, "/"))
        self.assertIn("HttpOnly; SameSite=Strict", response.headers["Set-Cookie"])

    def test_other_websites_cannot_use_the_sign_in(self):
        response, _ = self.ask("POST", "/api/settings", values(), Origin="http://evil.example")
        self.assertEqual(response.status, 401)
        self.assertIsNone(self.bootanything.settings)

    def test_private_files_stay_private(self):
        self.ask("POST", "/api/settings", values())
        for path in ("/../settings.json", "/%2e%2e/app.py", f"/boot/from/{MAC.replace(':', '-')}/systems/ubuntu/../../key",
                     f"/boot/from/{MAC.replace(':', '-')}/systems/../settings.json"):
            response, content = self.ask("GET", path, signed_in=False)
            self.assertEqual(response.status, 404, path)
            self.assertNotIn(self.bootanything.key, content)

    def test_pc_report_needs_the_key(self):
        self.bootanything.hardware.record(MAC, make_report())
        self.assertEqual(self.ask("GET", f"/report?pc={MAC}", signed_in=False)[0].status, 401)
        response, _ = self.ask("GET", f"/report?pc={MAC}")
        page = response.headers["Location"]
        self.assertEqual(self.ask("GET", page, signed_in=False)[0].status, 401)
        response, content = self.ask("GET", page)
        self.assertEqual((response.status, response.headers["Content-Type"]), (200, "text/html; charset=utf-8"))
        self.assertIn("default-src 'none'", response.headers["Content-Security-Policy"])
        self.assertIn("<h1>Boot-Anything Lab Test PC 3000</h1>", content)
        response, content = self.ask("GET", f"{page}.json")
        self.assertEqual(json.loads(content)["pc"]["model"], "Test PC 3000")

    def test_browser_can_ask_for_everything_at_once(self):
        self.assertGreaterEqual(self.server.request_queue_size, 64)
        response, content = self.ask("GET", "/Figtree.ttf", signed_in=False)
        self.assertEqual((response.status, response.headers["Content-Type"]), (200, "font/ttf"))

    def test_notices_another_server_on_the_same_port(self):
        self.assertTrue(command.is_port_taken(self.server.server_port, ["127.0.0.1"]))
        self.server.shutdown()
        self.server.server_close()
        self.assertFalse(command.is_port_taken(self.server.server_port, ["127.0.0.1"]))

    def test_setup_makes_the_menu_available(self):
        self.assertEqual(self.ask("GET", f"/boot/from/{MAC.replace(':', '-')}/menu.ipxe", signed_in=False)[0].status, 404)
        response, content = self.ask("POST", "/api/settings", values(password="x"))
        self.assertEqual((response.status, json.loads(content)["field"]), (400, "password"))
        self.assertEqual(self.ask("POST", "/api/settings", values())[0].status, 200)
        self.assertIn("menu Install", self.ask("GET", f"/boot/from/{MAC.replace(':', '-')}/menu.ipxe", signed_in=False)[1])
        self.dnsmasq.start.assert_called_once_with(HOME, "snponly.efi")

    def test_http_boot_serves_the_full_loader_and_the_same_address_to_the_stick(self) -> None:
        self.interface = LOOPBACK
        for path in ("/boot/ipxe.efi", "/boot/autoexec.ipxe"):
            self.assertEqual(self.ask("GET", path, signed_in=False)[0].status, 404)
        response, body = self.ask("POST", "/api/settings", values(boot_method="http"))
        self.assertEqual(response.status, 200)
        base = f"http://127.0.0.1:{self.server.server_port}/boot"
        self.assertEqual(json.loads(body)["service"], {"state": "running", "problem": "", "url": base})
        self.assertEqual(settings.load(Path(self.folder.name, "settings.json")).boot_method, settings.BootMethod.HTTP)
        response, _ = self.ask("HEAD", "/boot/ipxe.efi", signed_in=False)
        self.assertEqual(response.status, 200)
        self.assertEqual(int(response.headers["Content-Length"]), (app.BOOT_FILES / "ipxe.efi").stat().st_size)
        _, script = self.ask("GET", "/boot/autoexec.ipxe", signed_in=False, Host="foreign.example")
        self.assertEqual(script, menu.render_autoexec(base))
        self.assertIn("menu Install", self.ask("GET", f"{PC}/menu.ipxe", signed_in=False)[1])
        stick, _ = self.bootanything.stick(None)
        self.assertEqual(stick.bases, (base,))
        self.assertIsNone(stick.port)
        self.dnsmasq.start.assert_not_called()
        self.assertFalse(Path(self.folder.name, "tftp", "autoexec.ipxe").exists())

    def test_switching_to_http_stops_pxe_and_ignores_its_old_failure(self) -> None:
        self.interface = LOOPBACK
        self.bootanything.change_settings(values())
        self.dnsmasq.check_failure.return_value = "dnsmasq failed"
        self.bootanything.change_settings(values(boot_method="http"))
        self.dnsmasq.stop.assert_called()
        self.bootanything._check()
        self.assertEqual(self.bootanything.state()["service"]["state"], "running")
        self.dnsmasq.start.assert_called_once_with(LOOPBACK, "snponly.efi")
        self.bootanything.change_settings(values(boot_method="pxe"))
        self.assertEqual(self.dnsmasq.start.call_count, 2)

    def test_http_boot_needs_a_reply_on_the_chosen_network(self) -> None:
        self.interface = LOOPBACK
        self.bootanything.change_settings(values(boot_method="http"))
        with mock.patch("bootanything.app.find_reply_interface", return_value="utun1"):
            self.bootanything._check()
            self.assertIn("VPN", self.bootanything.state()["service"]["problem"])
            self.assertEqual(self.ask("GET", "/boot/autoexec.ipxe", signed_in=False)[0].status, 404)
        self.server.shutdown()
        self.server.server_close()
        self.bootanything._check()
        self.assertEqual(self.bootanything.state()["service"]["state"], "problem")
        self.assertIn(str(self.server.server_port), self.bootanything.state()["service"]["problem"])
        self.dnsmasq.start.assert_not_called()

    def test_a_late_answer_of_the_busy_website_does_not_stop_pcs_that_are_loading(self) -> None:
        self.interface = LOOPBACK
        self.bootanything.change_settings(values(boot_method="http"))
        with mock.patch("bootanything.app.web_server_answers", return_value=False):
            self.bootanything._check()
        self.assertEqual(self.bootanything.state()["service"]["state"], "running")
        self.assertEqual(self.ask("GET", "/boot/autoexec.ipxe", signed_in=False)[0].status, 200)

    def test_pause_keeps_files_for_a_pc_already_loading_without_using_its_next_start(self) -> None:
        self.interface = LOOPBACK
        self.bootanything.change_settings(values(boot_method="http"))
        self.assertEqual(self.ask("GET", f"{PC}/menu.ipxe", signed_in=False)[0].status, 200)
        ubuntu = self.bootanything.systems_folder / "ubuntu"
        ubuntu.mkdir(exist_ok=True)
        (ubuntu / "vmlinuz").write_text("kernel")
        self.bootanything.start_once(MAC, {"target": "disk"})
        self.bootanything.pause(True)
        for path in ("/boot/ipxe.efi", "/boot/autoexec.ipxe", "/boot/wifi.json", f"{PC}/menu.ipxe"):
            self.assertEqual(self.ask("GET", path, signed_in=False)[0].status, 404, path)
        self.assertEqual(self.ask("GET", f"{PC}/systems/ubuntu/vmlinuz", signed_in=False)[1], "kernel")
        seed = self.ask("GET", f"{PC}/seed/user-data", signed_in=False)[1]
        self.assertEqual(json.loads(seed.split("\n", 1)[1])["users"][0]["name"], "ubuntu")
        self.assertEqual(self.bootanything.one_time_starts.list()[0]["state"], "waiting")
        self.bootanything.pause(False)
        self.assertEqual(self.ask("GET", f"{PC}/menu.ipxe", signed_in=False)[0].status, 200)
        self.assertEqual(self.bootanything.one_time_starts.list()[0]["state"], "used")

    def test_pause_keeps_the_image_script_for_a_pc_that_already_got_the_menu(self) -> None:
        self.bootanything.change_settings(values())
        images = self.bootanything.images
        self.addCleanup(images.stop)
        with mock.patch("bootanything.images.GIB", 1 << 22):
            images.create("Lab", "windows", 40, 6, MAC)
            image_id = images.list()[0]["id"]
            path = f"images/{image_id}/start.ipxe"
            self.assertIn(path, self.ask("GET", f"{PC}/menu.ipxe", signed_in=False)[1])
            self.bootanything.pause(True)
            _, script = self.ask("GET", f"{PC}/{path}", signed_in=False)
            self.assertIn(f"iscsi:{HOME.address}::", script)

    def test_wrong_network_stops_all_local_files_even_while_paused_but_not_remote_links(self) -> None:
        self.interface = LOOPBACK
        self.bootanything.change_settings(values(boot_method="http"))
        for path in ("/boot/ipxe.efi", "/boot/autoexec.ipxe"):
            response, _ = self.ask("GET", path, signed_in=False, Forwarded="for=203.0.113.7")
            self.assertEqual(response.status, 403)
        self.bootanything.pause(True)
        self.interface = OFFICE
        self.bootanything._check()
        self.assertEqual(self.bootanything.state()["service"]["state"], "wrong_network")
        for path in ("/boot/ipxe.efi", "/boot/autoexec.ipxe", "/boot/menu.png", f"{PC}/menu.ipxe",
                     f"{PC}/seed/user-data", f"{PC}/report"):
            self.assertEqual(self.ask("GET", path, signed_in=False)[0].status, 404, path)
        self.assertEqual(self.ask("POST", f"{PC}/hardware", signed_in=False)[0].status, 404)
        remote = self.bootanything.remote
        remote.set_address("https://boot.example.org")
        token = remote.create("Away").token
        path = f"/remote/{token}/boot"
        response, script = self.ask("GET", f"{path}/autoexec.ipxe", signed_in=False, Forwarded="for=203.0.113.7")
        self.assertEqual(response.status, 200)
        self.assertIn(f"set base https://boot.example.org{path}", script)
        self.assertEqual(self.ask("HEAD", f"{path}/ipxe.efi", signed_in=False)[0].status, 200)
        self.assertEqual(self.ask("HEAD", "/remote/invalid/boot/ipxe.efi", signed_in=False)[0].status, 404)

    def test_hands_out_signed_files_once_they_are_here(self):
        signed = self.bootanything.signed_boot
        with mock.patch.object(signedboot.secureboot, "fetch_signed_files") as fetch:
            self.bootanything.change_settings(values(secure_boot=True))
            self.dnsmasq.start.assert_called_with(HOME, "snponly.efi")
            signed._fetching.join()
            fetch.assert_called()
            signed.folder.mkdir(exist_ok=True)
            for file in signedboot.secureboot.OFFICIAL_FILES:
                (signed.folder / file.name).write_bytes(b"MZ")
            self.bootanything._check()
        self.dnsmasq.start.assert_called_with(HOME, "signed/snponly-shim.efi")
        self.assertIn("set base http://192.168.1.20:", (signed.folder / "autoexec.ipxe").read_text())

    def test_follows_a_new_address_but_stops_on_a_different_network(self):
        self.ask("POST", "/api/settings", values())
        moved = network.Interface("eth0", "Ethernet", "192.168.1.77", "255.255.255.0", "192.168.1.1")
        self.interface = moved
        self.bootanything._check()
        self.dnsmasq.start.assert_called_with(moved, "snponly.efi")
        self.assertIn("192.168.1.77", Path(self.folder.name, "tftp", "autoexec.ipxe").read_text())

        self.interface = OFFICE
        self.bootanything._check()
        self.assertEqual(self.bootanything.state()["service"]["state"], "wrong_network")
        self.assertEqual(self.ask("GET", f"{PC}/seed/user-data", signed_in=False)[0].status, 404)
        self.dnsmasq.start.assert_called_with(moved, "snponly.efi")
        self.ask("POST", "/api/network/accept", {})
        self.dnsmasq.start.assert_called_with(OFFICE, "snponly.efi")


if __name__ == "__main__":
    unittest.main()
