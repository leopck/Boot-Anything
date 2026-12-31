"""Follow each computer through its start, and explain where it got stuck.

The evidence is what a computer asks this server for: an address (seen by dnsmasq), the boot file,
the menu, a kernel, and finally the first file that only a running system asks for.
"""

from __future__ import annotations

import enum
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from . import fileshare
from .catalog import BY_ID, Kind

MAX_COMPUTERS = 50
STUCK_AFTER_S = {"asked": 25, "boot_file": 45, "loading": 150, "image": 300}

PXE_REQUEST = re.compile(r"PXE\(\S+\) (?:\S+ )?([0-9a-f]{2}(?::[0-9a-f]{2}){5}) proxy")
FILE_SENT = re.compile(r"sent \S*/(snponly(?:-shim)?\.efi|undionly\.kpxe) to (\S+)")


WINDOWS = BY_ID["windows"].label


class Stage(enum.IntEnum):
    ASKED = 1
    BOOT_FILE = 2
    MENU = 3
    LOADING = 4
    STARTED = 5
    READY = 6


@dataclass
class Computer:
    mac: str
    stage: Stage
    changed_at: float
    """Monotonic time of the last step."""
    seen_at: float
    """Wall-clock time of the last sign of life."""
    address: str = ""
    maker: str = ""
    model: str = ""
    cpu: str = ""
    memory: str = ""
    firmware: str = ""
    system: str = ""
    uses_image: bool = False

    def hint(self, now: float) -> str | None:
        """What to try, once it has waited longer than a healthy start takes."""
        waited_s = now - self.changed_at
        if self.stage is Stage.ASKED and waited_s > STUCK_AFTER_S["asked"]:
            return ("It asked to start but never fetched the boot file. A firewall on this server may block "
                    "UDP ports 67, 69 and 4011.")
        if self.stage is Stage.BOOT_FILE and waited_s > STUCK_AFTER_S["boot_file"]:
            return ("It has the boot file but never opened the menu. Turn off Secure Boot in its BIOS settings, or "
                    "with Boot-Anything's Secure Boot option on, allow Microsoft's \"3rd Party UEFI CA\" there. "
                    "If that is done, check that this server's firewall allows TCP connections.")
        if self.stage is Stage.LOADING and self.uses_image and waited_s > STUCK_AFTER_S["image"]:
            return ("Windows has not found its disk on this server. If this computer has another network adapter than "
                    "the one that made the image, add it with \"Add another kind of computer\" under Desktops.")
        if self.stage is Stage.LOADING and self.system == WINDOWS and waited_s > STUCK_AFTER_S["loading"]:
            return ("The Windows setup has not reached this server's files. Look at the computer's screen, and check "
                    f"that this server's firewall allows TCP port {fileshare.PORT}.")
        if self.stage is Stage.LOADING and waited_s > STUCK_AFTER_S["loading"]:
            return ("It loaded the system, which then went quiet. In the boot menu, open Repair, "
                    "then \"If a system freezes\", and try Safe graphics.")
        return None


class Computers:
    """Every computer seen since the server started, by the address of its network adapter."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._by_mac: dict[str, Computer] = {}
        self._last_mac = ""

    def _step(self, mac: str, stage: Stage) -> Computer:
        computer = self._by_mac.pop(mac, None) or Computer(mac, stage, 0, 0)
        computer.stage, computer.changed_at, computer.seen_at = stage, self._clock(), time.time()
        computer.uses_image = False
        self._by_mac[mac] = computer  # Moves it to the end: most recent last.
        while len(self._by_mac) > MAX_COMPUTERS:
            del self._by_mac[next(iter(self._by_mac))]
        return computer

    def read_dnsmasq_line(self, line: str) -> None:
        with self._lock:
            if request := PXE_REQUEST.search(line):
                self._last_mac = request[1]
                # The menu's own iPXE asks again while it starts; that is not a new start.
                known = self._by_mac.get(request[1])
                if not known or known.stage is not Stage.BOOT_FILE:
                    self._step(request[1], Stage.ASKED)
            elif sent := FILE_SENT.search(line):
                # dnsmasq names only the IP address here, so match it to the latest request.
                known = self._by_mac.get(self._last_mac)
                if known and known.stage is Stage.ASKED:
                    self._step(known.mac, Stage.BOOT_FILE).address = sent[2]

    def report(self, mac: str, address: str, details: dict[str, str]) -> None:
        """The menu opened and sent what it knows about the computer."""
        with self._lock:
            computer = self._step(mac, Stage.MENU)
            computer.address, computer.system = address, ""
            for name in ("maker", "model", "cpu", "memory", "firmware"):
                setattr(computer, name, details.get(name, "").strip("\0 ")[:80])

    def request_file(self, mac: str, address: str, system_id: str, name: str) -> None:
        """A file of a system was asked for, either by the menu or by the system itself."""
        system = BY_ID.get(system_id)
        if system is None:
            return
        with self._lock:
            known = self._by_mac.get(mac)
            if system.kind is Kind.MEMTEST or name == system.first_file:
                stage = Stage.STARTED
            elif known and known.stage >= Stage.STARTED and known.system == system.label:
                return  # Later files of a system that already runs.
            elif known and known.stage is Stage.LOADING and known.uses_image:
                return  # Microsoft's setup system, which prepares the image.
            else:
                stage = Stage.LOADING
            computer = self._step(mac, stage)
            computer.address, computer.system = address, system.label

    def start_elsewhere(self, mac: str, address: str, name: str) -> None:
        """The menu starts a system that this server does not hold, so nothing more will be seen."""
        with self._lock:
            computer = self._step(mac, Stage.STARTED)
            computer.address, computer.system = address, name[:80]

    def request_iso_file(self, mac: str, address: str, label: str, is_first_part: bool) -> None:
        """A computer asked for a part of an ISO file. The menu loads the kernel and the initrd; whatever
        comes after them is for the system on the disc."""
        with self._lock:
            known = self._by_mac.get(mac)
            stage = Stage.LOADING if is_first_part else Stage.STARTED
            if known and known.system == label and known.stage >= stage:
                known.seen_at = time.time()
                return
            computer = self._step(mac, stage)
            computer.address, computer.system = address, label

    def start_image(self, mac: str, address: str, name: str) -> None:
        """The menu starts Windows from a network disk."""
        with self._lock:
            computer = self._step(mac, Stage.LOADING)
            computer.address, computer.system, computer.uses_image = address, name, True

    def image_started(self, mac: str) -> None:
        """Windows took over the network disk from the menu."""
        with self._lock:
            known = self._by_mac.get(mac)
            if known and known.stage is Stage.LOADING:
                self._step(mac, Stage.STARTED)

    def connect_windows(self, address: str) -> None:
        """The Windows setup opened the file share. It may use another address than the menu did."""
        with self._lock:
            waiting = [c for c in self._by_mac.values() if c.stage is Stage.LOADING and c.system == WINDOWS]
            for computer in sorted(waiting, key=lambda c: c.address != address)[:1]:
                self._step(computer.mac, Stage.STARTED).address = address

    def request_seed(self, mac: str, address: str) -> None:
        """Ubuntu asked for its settings, which it does just before its login screen."""
        with self._lock:
            self._step(mac, Stage.READY).address = address

    def list(self) -> list[dict]:
        """Computers for the dashboard, most recent first."""
        now = self._clock()
        with self._lock:
            return [
                {
                    "mac": c.mac, "stage": c.stage.name.lower(), "address": c.address, "maker": c.maker,
                    "model": c.model, "cpu": c.cpu, "memory": c.memory, "firmware": c.firmware,
                    "system": c.system, "seen_at": c.seen_at, "hint": c.hint(now),
                }
                for c in reversed(list(self._by_mac.values()))
            ]
