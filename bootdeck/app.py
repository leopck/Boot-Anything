"""BootDeck itself: settings, downloads, network boot, and the watch that keeps them in step."""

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

from . import menu, settings as settings_module
from .catalog import BY_ID, SYSTEMS
from .computers import Computers
from .downloads import WINDOWS, DownloadError, Library
from .fileshare import FileShare, find_samba
from .netboot import Dnsmasq
from .network import Interface, find_interface, find_reply_interface, list_interfaces
from .settings import Settings

log = logging.getLogger(__name__)

BOOT_FILES = Path(__file__).with_name("boot")
CHECK_INTERVAL_S = 5
IN_CONTAINER = os.environ.get("BOOTDECK_CONTAINER") == "1"


class Service(enum.Enum):
    SETUP = "setup"
    STARTING = "starting"
    RUNNING = "running"
    PAUSED = "paused"
    WRONG_NETWORK = "wrong_network"
    PROBLEM = "problem"


class BootDeck:
    def __init__(self, folder: Path, port: int) -> None:
        self.folder = folder
        self.port = port
        self.systems_folder = folder / "systems"
        self._tftp_folder = folder / "tftp"
        iso_folder, drivers_folder = folder / "iso", folder / "drivers"
        self._settings_file = folder / "settings.json"
        for path in (self.systems_folder, self._tftp_folder, iso_folder, drivers_folder):
            path.mkdir(parents=True, exist_ok=True)
        self.key = self._load_key()
        self.computers = Computers()
        self.library = Library(self.systems_folder, iso_folder)
        self.file_share = FileShare(
            folder / "samba", self.systems_folder / WINDOWS / "media", drivers_folder, self.computers.connect_windows)
        self.settings = settings_module.load(self._settings_file)
        self._dnsmasq = Dnsmasq(folder, self._tftp_folder, self.computers.read_dnsmasq_line)
        self._lock = threading.RLock()
        self._serving: Interface | None = None
        self._paused = False
        self._problem = ""
        self._service = Service.SETUP
        self._fetch_missing()

    def _load_key(self) -> str:
        """The key in the setup link. It stays the same between starts."""
        if key := os.environ.get("BOOTDECK_KEY"):
            return key
        path = self.folder / "key"
        if not path.exists():
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT, 0o600)
            with os.fdopen(descriptor, "w") as file:
                file.write(secrets.token_urlsafe(18))
        return path.read_text().strip()

    # Network boot

    def watch(self, stopped: threading.Event) -> None:
        """Keep network boot in step with the network until `stopped` is set."""
        while True:
            try:
                self._check()
            except Exception:  # The watch must survive, and says what went wrong.
                log.exception("Checking the network failed")
            if stopped.wait(CHECK_INTERVAL_S):
                break
        with self._lock:
            self._dnsmasq.stop()
            self.file_share.stop()

    def _set(self, service: Service, problem: str = "") -> None:
        if (service, problem) != (self._service, self._problem):
            log.info("Network boot: %s%s", service.value, f" ({problem})" if problem else "")
        self._service, self._problem = service, problem

    def _halt(self, service: Service, problem: str = "") -> None:
        self._dnsmasq.stop()
        self.file_share.stop()
        self._serving = None
        self._set(service, problem)

    def _check(self) -> None:
        with self._lock:
            if self.settings is None:
                return self._halt(Service.SETUP)
            if self._paused:
                return self._halt(Service.PAUSED)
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
            if self._serving != interface:
                return self._serve(interface)
            if failure := self._dnsmasq.check_failure():
                return self._set(Service.PROBLEM, failure)
            if WINDOWS in self._offered():
                self.file_share.serve(interface)
            else:
                self.file_share.stop()
            self._set(
                Service.STARTING if self._dnsmasq.is_waiting else Service.RUNNING,
                "Type your password in the terminal window where BootDeck runs."
                if self._dnsmasq.is_waiting and os.geteuid() else "")

    def _serve(self, interface: Interface) -> None:
        for name in ("snponly.efi", "undionly.kpxe"):
            shutil.copyfile(BOOT_FILES / name, self._tftp_folder / name)
        (self._tftp_folder / "autoexec.ipxe").write_text(menu.render_autoexec(self._base_url(interface)))
        self._serving = interface
        try:
            self._dnsmasq.start(interface)
        except FileNotFoundError as error:
            return self._halt(Service.PROBLEM, str(error))
        self._set(Service.STARTING)

    def _offered(self) -> set[str]:
        """Stored systems that the menu can offer. Windows also needs its file share."""
        chosen = self.library.ready() & set(self.settings.systems if self.settings else ())
        return chosen if find_samba() else chosen - {WINDOWS}

    def _base_url(self, interface: Interface) -> str:
        return f"http://{interface.address}:{self.port}/boot"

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

    def accept_network(self) -> None:
        """Serve the network this computer is on now."""
        if self.settings:
            self.change_settings(asdict(self.settings))

    def pause(self, paused: bool) -> None:
        with self._lock:
            self._paused = paused
            self._serving = None
        self._check()

    def state(self) -> dict[str, Any]:
        """Everything the website shows."""
        interfaces = list_interfaces()
        disk = shutil.disk_usage(self.systems_folder)
        systems = []
        for system in SYSTEMS:
            entry = {
                "id": system.id, "section": system.section.value, "icon": system.icon, "label": system.label,
                "description": system.description, "size_mb": system.size_mb, "memory_gb": system.memory_gb,
                "needs_internet": system.needs_internet, "recommended": system.recommended,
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
                "iso_files": self.library.iso_files(),
                "samba": find_samba() is not None,
            },
            "computers": self.computers.list(),
            "free_bytes": disk.free,
            "log": list(self._dnsmasq.lines)[-60:],
        }

    # What booting computers read

    def menu(self) -> str | None:
        return menu.render_menu(self.settings, self._offered()) if self.settings else None

    def seed(self, name: str) -> str | None:
        return menu.render_seed(name, self.settings) if self.settings else None
