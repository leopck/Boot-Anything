"""Boot-Anything itself: settings, downloads, network boot, and the watch that keeps them in step."""

from __future__ import annotations

import enum
import logging
import os
import secrets
import shutil
import threading
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

from . import cloud, iscsi, media, menu, prepare, remote, settings as settings_module, wake, wifi
from .autoinstall import AutoInstalls
from .catalog import BY_ID, SYSTEMS
from .computers import Computers
from .downloads import WINDOWS, DownloadError, Library
from .fileshare import FileShare, find_samba
from .games import WITH_OWN_FILES, find_files
from .hardware import HardwareStore, ReportError, form_text
from .images import ImageError, Images
from .isos import Isos
from .mcp import BRIDGE_FILE, AiAccess
from .netboot import UEFI_FILE, Dnsmasq
from .network import Interface, find_interface, find_reply_interface, is_computer_at, list_interfaces, web_server_answers
from .rules import COUNTDOWN_S, OneTimeStarts, StartError, Target
from .secureboot import SIGNED_SHIM, SecureBootError, secure_boot_starts
from .settings import BootMethod, Settings
from .signedboot import SignedBoot

log = logging.getLogger(__name__)

BOOT_FILES = Path(__file__).with_name("boot")
CHECK_INTERVAL_S = 5
LOW_SPACE_BYTES = 5 * 10 ** 9
LOW_SPACE = ("This server is almost full. Computers that run from network disks stop working when it is. Delete "
             "systems or images that you no longer need.")
BROWSER = "browser"
"""The system in catalog.py whose folder holds Boot-Anything Linux and its images."""
IN_CONTAINER = os.environ.get("BOOT_ANYTHING_CONTAINER") == "1"


class Service(enum.Enum):
    SETUP = "setup"
    STARTING = "starting"
    RUNNING = "running"
    PAUSED = "paused"
    WRONG_NETWORK = "wrong_network"
    PROBLEM = "problem"


class BootAnything:
    def __init__(self, folder: Path, port: int) -> None:
        self.folder = folder
        self.port = port
        self.systems_folder = folder / "systems"
        self._tftp_folder = folder / "tftp"
        iso_folder, drivers_folder = folder / "iso", folder / "drivers"
        self._settings_file = folder / "settings.json"
        for path in (self.systems_folder, self._tftp_folder, iso_folder, drivers_folder):
            path.mkdir(parents=True, exist_ok=True)
        self.games_folder = folder / "games"
        for game in WITH_OWN_FILES:
            (self.games_folder / game).mkdir(parents=True, exist_ok=True)
        self.key = self._load_key()
        self.computers = Computers()
        self.library = Library(self.systems_folder, iso_folder)
        self.isos = Isos(iso_folder)
        self.images = Images(folder, self.computers.image_started)
        self.hardware = HardwareStore(folder / "hardware")
        self.one_time_starts = OneTimeStarts(folder / "one-time-starts.json")
        self.autoinstalls = AutoInstalls(folder / "autoinstall.json")
        self._disk_server = iscsi.DiskServer(self.images)
        self._setup_files = self.systems_folder / WINDOWS / "media"
        self.file_share = FileShare(
            folder / "samba", self._setup_files, drivers_folder, self.images.reports_folder,
            self.computers.connect_windows)
        self.settings = settings_module.load(self._settings_file)
        self.signed_boot = SignedBoot(self._tftp_folder, folder / "secureboot", BOOT_FILES)
        self._is_signed = False
        self.remote = remote.RemoteLinks(folder / "remote.json")
        self.cloud = cloud.Cloud(folder, self.systems_folder, self._cloud_offer)
        self.ai = AiAccess(folder / "ai-assistants.json", None if IN_CONTAINER else BRIDGE_FILE)
        self._dnsmasq = Dnsmasq(folder, self._tftp_folder, self.computers.read_dnsmasq_line)
        self._lock = threading.RLock()
        self._serving: Interface | None = None
        self._paused = False
        self._problem = ""
        self._disk_problem = ""
        self._firewall_problem: str | None = None
        self._service = Service.SETUP
        self._fetch_missing()

    def _load_key(self) -> str:
        """The key in the setup link. It stays the same between starts."""
        if key := os.environ.get("BOOT_ANYTHING_KEY"):
            return key
        path = self.folder / "key"
        if not path.exists():
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT, 0o600)
            with os.fdopen(descriptor, "w") as file:
                file.write(secrets.token_urlsafe(18))
        return path.read_text().strip()

    # Network boot

    def watch(self, stopped: threading.Event) -> None:
        """Keep network boot in step with the network, and the cloud folder with its systems, until
        `stopped` is set."""
        self.cloud.start()
        while True:
            try:
                self._check()
            except Exception:  # The watch must survive, and says what went wrong.
                log.exception("Checking the network failed")
            if stopped.wait(CHECK_INTERVAL_S):
                break
        self.cloud.stop()
        with self._lock:
            self._dnsmasq.stop()
            self.file_share.stop()
            self._disk_server.stop()
            self.images.stop()

    def _set(self, service: Service, problem: str = "") -> None:
        if (service, problem) != (self._service, self._problem):
            log.info("Network boot: %s%s", service.value, f" ({problem})" if problem else "")
        self._service, self._problem = service, problem

    def _halt(self, service: Service, problem: str = "") -> None:
        self._serving = None
        self._dnsmasq.stop()
        self.file_share.stop()
        if service is Service.SETUP:  # Otherwise computers that run already keep their disks.
            self._disk_server.stop()
        self._set(service, problem)

    def _check(self) -> None:
        with self._lock:
            if self.settings is None:
                return self._halt(Service.SETUP)
            interface = find_interface(self.settings.interface)
            if interface is None:
                return self._halt(
                    Service.PROBLEM, f"This server's network connection ({self.settings.interface}) is down.")
            if interface.router != self.settings.router:
                # Never answer on a network that nobody chose, such as an office.
                return self._halt(
                    Service.WRONG_NETWORK, f"This is a different network: its router is {interface.router or 'missing'}, "
                    f"not {self.settings.router or 'missing'}.")
            reply_interface = find_reply_interface(interface)
            if reply_interface not in (None, interface.name):
                return self._halt(
                    Service.PROBLEM, f"A VPN redirects this network through {reply_interface}, so replies would never "
                    "reach the computers. Disconnect the VPN, or allow local network access in its settings.")
            if self._paused:
                # A PC already loading may still need its files, Windows share or network disk.
                self._dnsmasq.stop()
                self._serving = interface
                return self._set(Service.PAUSED)
            if self.settings.boot_method is BootMethod.HTTP:
                return self._serve_http(interface)
            if self._serving != interface or self._is_signed != self._wants_signed_files():
                return self._serve(interface)
            if failure := self._dnsmasq.check_failure():
                return self._set(Service.PROBLEM, failure)
            self._serve_windows(interface)
            self._set(
                Service.STARTING if self._dnsmasq.is_waiting else Service.RUNNING,
                "Type your password in the terminal window where Boot-Anything runs."
                if self._dnsmasq.is_waiting and os.geteuid() else "")

    def _serve_http(self, interface: Interface) -> None:
        if self._serving != interface:
            self._dnsmasq.stop()
            self._is_signed = False
            # Only at the start: later, a server that is busy with many PCs may answer late.
            if not web_server_answers(interface, self.port):
                return self._halt(Service.PROBLEM, f"The website did not answer at {interface.address}:{self.port}. "
                                  f"Check that the firewall allows TCP port {self.port}.")
            self._serving = interface
        self._serve_windows(interface)
        self._set(Service.RUNNING)

    def _serve_windows(self, interface: Interface) -> None:
        """Share what Windows needs: its setup files, and the disks of images."""
        self.images.collect_reports()
        self.images.end_forgotten_sessions()
        if WINDOWS in self._offered() or self.images.needs_setup_files and find_samba():
            self.file_share.serve(interface)
        else:
            self.file_share.stop()
        self._firewall_problem = self.file_share.check_firewall()
        if not self.images:
            return self._disk_server.stop()
        try:
            self._disk_server.serve(interface.address)
            self._disk_problem = ""
        except OSError as error:
            log.warning("Network disks: %s", error)
            self._disk_problem = (f"Another program on this server uses TCP port {iscsi.PORT}, which network disks need. "
                                  "Stop it, and Boot-Anything tries again by itself.")

    def _wants_signed_files(self) -> bool:
        """Whether to start computers with the signed files. They are fetched when they are missing."""
        if self.settings is None or not self.settings.secure_boot:
            return False
        if not self.signed_boot.is_ready:
            self.signed_boot.fetch()
        return self.signed_boot.is_ready

    def _serve(self, interface: Interface) -> None:
        for name in ("snponly.efi", "undionly.kpxe"):
            shutil.copyfile(BOOT_FILES / name, self._tftp_folder / name)
        (self._tftp_folder / "autoexec.ipxe").write_text(menu.render_autoexec(self._base_url(interface)))
        self._is_signed = self._wants_signed_files()
        if self._is_signed:
            self.signed_boot.write_scripts(self._base_url(interface))
        self._serving = interface
        try:
            self._dnsmasq.start(interface, SIGNED_SHIM if self._is_signed else UEFI_FILE)
        except FileNotFoundError as error:
            return self._halt(Service.PROBLEM, str(error))
        self._set(Service.STARTING)

    def _offered(self) -> set[str]:
        """Stored systems that the menu can offer. Windows also needs its file share."""
        chosen = self.library.ready() & set(self.settings.systems if self.settings else ())
        return chosen if find_samba() else chosen - {WINDOWS}

    def _base_url(self, interface: Interface) -> str:
        return f"http://{interface.address}:{self.port}/boot"

    # USB sticks and links for computers elsewhere

    def stick(self, link_id: str | None) -> tuple[media.Servers, str]:
        """Where a stick looks for Boot-Anything, and its name: this network, or with `link_id` only that link."""
        if link_id is None:
            if self.settings and self.settings.boot_method is BootMethod.HTTP:
                if self._serving is None:
                    raise remote.RemoteError("Connect this server to the chosen network before making a stick.")
                return media.Servers((self._base_url(self._serving),)), "this network"
            interface = find_interface(self.settings.interface) if self.settings else None
            addresses = [interface.address] if interface else []
            return media.Servers(media.local_bases(addresses, self.port), self.port), "this network"
        link = self.remote.get(link_id)
        if self.remote.address is None:
            raise remote.RemoteError("Enter this server's internet address first.")
        return media.Servers((link.base(self.remote.address),)), link.name

    def linux_stick(self) -> dict[str, media.Content]:
        """The files of a stick with the web browser, cloud sign-in and Wi-Fi, which knows this server."""
        interface = find_interface(self.settings.interface) if self.settings else None
        server = f"{interface.address}:{self.port}" if interface else ""
        folder = self.systems_folder / BROWSER
        files = media.linux_stick_files(folder, media.render_linux_settings(server))
        if signed := self.signed_boot.sign_linux(folder / media.LINUX_LOADER):
            files[media.LOADER_PATH] = signed
        return files

    # What the website can do

    def change_settings(self, values: dict[str, Any]) -> None:
        """Save new settings, fetch what they need, and serve them."""
        interface = find_interface(str(values.get("interface")))
        if interface is None:
            raise settings_module.SettingsError("interface", "Choose a network that is connected.")
        new = replace(settings_module.parse(values), router=interface.router)
        with self._lock:
            settings_module.save(self._settings_file, new)
            self.settings = new
            self._paused = False
            self._serving = None
            self._fetch_missing()
        self._check()

    def _fetch_missing(self) -> None:
        """Download what the menu should offer, small systems first, so that it fills up soon."""
        chosen = self.settings.systems if self.settings else ()
        for system_id in sorted(chosen, key=lambda system_id: BY_ID[system_id].size_mb):
            if BY_ID[system_id].is_downloaded and system_id not in {*self.library.ready(), WINDOWS}:
                self.library.request(system_id)

    def add_windows(self, link: str, file: str) -> None:
        try:
            self.library.request_windows(link, file)
        except DownloadError as error:
            raise settings_module.SettingsError("windows", str(error)) from error

    def change_image(self, action: str, image_id: str, values: dict[str, Any]) -> None:
        """Do what a button under Desktops asks for."""
        images = self.images
        try:
            if action in ("create", "change"):
                self._require_setup_files()
                editor = str(values.get("editor") or "")
                if editor not in {computer["mac"] for computer in self.computers.list()}:
                    raise ImageError("Choose the computer that will do this.")
            if action == "create":
                images.create(str(values.get("name") or "").strip(), str(values.get("kind")),
                              int(values.get("size_gb") or 0), int(values.get("edition") or 0), editor)
            elif action == "change":
                images.change(image_id, editor, bool(values.get("adapt")))
            else:
                {"save": images.save, "discard": images.discard, "back": images.go_back,
                 "remove": images.remove}[action](image_id)
        except ImageError as error:
            raise settings_module.SettingsError("images", str(error)) from error
        self._check()

    def create_signing_key(self) -> None:
        """Make the key that lets computers with Secure Boot on show the graphical menu."""
        try:
            self.signed_boot.create_key()
        except SecureBootError as error:
            raise settings_module.SettingsError("secure_boot", str(error)) from error
        with self._lock:
            self._serving = None
        self._check()

    def _cloud_offer(self) -> tuple[Settings | None, set[str]]:
        """What the cloud folder can hold: the systems that are ready here, with this server's settings."""
        return self.settings, self.library.ready()

    def choose_cloud_systems(self, values: dict[str, Any]) -> None:
        systems = values.get("systems")
        self.cloud.choose([str(item) for item in systems] if isinstance(systems, list) else [],
                          str(values.get("password") or ""), self.settings.password if self.settings else "")

    def wifi_menu(self) -> str | None:
        """What the one-file Linux shows on computers without a network cable."""
        return wifi.render_wifi_json(self.settings, self._offered(), self.systems_folder) if self.settings else None

    def _require_setup_files(self) -> None:
        if WINDOWS not in self.library.ready():
            raise ImageError("Add Windows 11 to the systems first. Images are made from its setup files.")
        if find_samba() is None:
            raise ImageError("Samba is not installed on this server, and Windows needs it to prepare disks.")

    def accept_network(self) -> None:
        """Serve the network this computer is on now."""
        if self.settings:
            self.change_settings(asdict(self.settings))

    def wake(self, mac: str) -> None:
        """Send wake-on-LAN packets for a computer through the network that Boot-Anything serves."""
        interface = self._serving or (find_interface(self.settings.interface) if self.settings else None)
        if interface is None:
            raise settings_module.SettingsError("wake", "This server is not connected to the computers' network.")
        try:
            wake.send_wake(mac, interface)
        except wake.WakeError as error:
            raise settings_module.SettingsError("wake", str(error)) from error

    def start_once(self, mac: str, values: dict[str, Any]) -> None:
        """Start a system, an image or the disk once, at this computer's next start, and wake it if asked."""
        try:
            target = Target.parse(str(values.get("target") or ""))
            self.one_time_starts.plan(mac, target, int(values.get("countdown_s") or COUNTDOWN_S))
        except (StartError, ValueError) as error:
            raise settings_module.SettingsError("start_once", str(error)) from error
        if values.get("wake"):
            self.wake(mac)

    def change_autoinstall(self, action: str, rule_id: str, values: dict[str, Any]) -> None:
        """Do what a button under Automatic installs asks for. RuleError reaches the website as it is."""
        installs = self.autoinstalls
        if action == "save":
            installs.save_rule(values)
        elif action in ("enable", "disable"):
            installs.enable(rule_id, action == "enable")
        elif action == "move":
            installs.move(rule_id, int(values.get("position") or 0))
        elif action == "remove":
            installs.remove(rule_id)

    def record_hardware(self, mac: str, address: str, body: bytes) -> bool:
        """Keep the hardware report that the menu posted. False if it is no good or not from that computer."""
        if not is_computer_at(mac, address):
            log.warning("Hardware: %s sent a report for %s, which is not its address", address, mac)
            return False
        try:
            self.hardware.record(mac, form_text(body))
        except ReportError as error:
            log.warning("Hardware: the report from %s is no good: %s", mac, error)
            return False
        return True

    def pause(self, paused: bool) -> None:
        with self._lock:
            self._paused = paused
            if not paused:
                self._serving = None
        self._check()

    def state(self) -> dict[str, Any]:
        """Everything the website shows."""
        interfaces = list_interfaces()
        computers = self.computers.list()
        disk = shutil.disk_usage(self.systems_folder)
        systems = []
        starts = secure_boot_starts()
        for system in SYSTEMS:
            entry = {
                "id": system.id, "section": system.section.value, "icon": system.icon, "label": system.label,
                "description": system.description, "size_mb": system.size_mb, "memory_gb": system.memory_gb,
                "needs_internet": system.needs_internet, "recommended": system.recommended,
                "is_bundled": system.is_bundled, "secure_boot": starts[system.id].support.value,
                "secure_boot_note": starts[system.id].note,
            }
            if system.is_downloaded:
                progress = self.library.progress(system.id)
                entry["download"] = {
                    "state": progress.state.value, "done_bytes": progress.done_bytes,
                    "total_bytes": progress.total_bytes, "version": progress.version, "error": progress.error,
                }
            systems.append(entry)
        return {
            "service": {
                "state": self._service.value,
                "problem": self._problem,
                "url": self._base_url(self._serving) if self._serving else None,
            },
            "settings": asdict(self.settings) if self.settings else None,
            "interfaces": [
                {**asdict(i), "container": IN_CONTAINER and i.looks_like_container_network()} for i in interfaces
            ],
            "systems": systems,
            "windows": {
                "iso_files": self.isos.windows_files(),
                "samba": find_samba() is not None,
                "firewall": self._firewall_problem,
            },
            "isos": [
                {"id": iso.id, "label": iso.label, "file": iso.file, "size_bytes": iso.size, "note": iso.note,
                 "family": iso.start.family if iso.start else "", "icon": iso.start.icon if iso.start else "disk",
                 "memory_gb": iso.start.memory_gb if iso.start else 0, "is_known": bool(iso.start and iso.start.kernel),
                 "is_in_menu": iso.start is not None, "is_windows": iso.is_windows}
                for iso in self.isos.list()
            ],
            "images": self.images.list(),
            "disk_problem": self._disk_problem or (LOW_SPACE if disk.free < LOW_SPACE_BYTES else ""),
            "editions": prepare.read_editions(self._setup_files / "sources"),
            "computers": computers,
            "hardware": {computer["mac"]: self.hardware.summary(computer["mac"]) for computer in computers},
            "secure_boot": self.signed_boot.state(),
            "one_time_starts": self.one_time_starts.list(),
            "autoinstall": self.autoinstalls.state(),
            "remote": {
                "address": self.remote.address,
                "links": [
                    {"id": link.id, "name": link.name, "created": link.created,
                     "url": link.base(self.remote.address) if self.remote.address else None}
                    for link in self.remote.list()
                ],
            },
            "cloud": self.cloud.state(),
            "ai": self.ai.state(),
            "free_bytes": disk.free,
            "log": list(self._dnsmasq.lines)[-60:],
        }

    # What booting computers read

    def serves_boot_file(self, address: str, path: str) -> bool:
        """Check the server address a PC reached, not the PC's own subnet."""
        interface = self._serving
        if interface is None or address not in (interface.address, "127.0.0.1"):
            return False
        return not self._paused or not (
            path in ("/boot/ipxe.efi", "/boot/autoexec.ipxe", "/boot/wifi.json") or path.endswith("/menu.ipxe"))

    def local_autoexec(self) -> str | None:
        interface = self._serving
        return menu.render_autoexec(self._base_url(interface)) if interface else None

    def menu(self, mac: str) -> str | None:
        if self.settings is None:
            return None
        self.images.collect_reports()
        files = {game: find_files(game, self.systems_folder / game, self.games_folder / game) for game in WITH_OWN_FILES}
        # A one-time start is somebody's explicit wish for this start, so it goes before any rule.
        once = self.one_time_starts.take(mac)
        plan = None if once else self.autoinstalls.plan(mac, self.hardware.get(mac))
        return menu.render_menu(self.settings, self._offered(), self.images.startable(), mac, files, once, plan,
                                uses_shims=self._is_signed, isos=self.isos.startable())

    def remote_menu(self, mac: str) -> str | None:
        """The menu for a computer elsewhere: no Windows, no network disks, no systems of your own."""
        if self.settings is None:
            return None
        return menu.render_menu(remote.limit_settings(self.settings), self._offered(), (), mac)

    def start_image(self, image_id: str, mac: str, address: str) -> str:
        """The script that starts a computer from an image."""
        if self._serving is None:
            return menu.render_refusal("Boot-Anything is not ready yet")
        if not is_computer_at(mac, address):
            # Everybody on the network can ask for any URL, and this one ends the disks that are in use.
            log.warning("Disks: %s asked for the disks of %s and got nothing", address, mac)
            return menu.render_refusal("This computer does not have the network address it says it has")
        try:
            self.images.collect_reports()
            session = self.images.start(image_id, mac)
            image = self.images.get(image_id)
        except ImageError as error:
            return menu.render_refusal(str(error))
        self.computers.start_image(mac, address, image.name)
        return menu.render_image_start(
            mac.replace(":", ""), self._serving.address, iscsi.PORT, self.images.target_name(session),
            self.images.find_preparation(mac) is not None, image_id)

    def preparation_file(self, name: str, mac: str) -> str | None:
        """A file for Microsoft's setup system while it prepares a disk, or None if there is no such file."""
        preparation = self.images.find_preparation(mac)
        install_file = prepare.find_install_file(self._setup_files / "sources")
        if preparation is None or install_file is None:
            return None
        if name in prepare.FILES:
            return prepare.FILES[name].replace("\n", "\r\n")
        session, tasks, edition = preparation
        return self.file_share.render(
            name, prepare.SCRIPT, **prepare.render_values(tasks, session.token, edition, install_file.name))

    def seed(self, name: str) -> str | None:
        return menu.render_seed(name, self.settings) if self.settings else None
