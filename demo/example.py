"""The invented example that the online demo shows: a small lab with a few PCs.

All times are seconds relative to the moment the page opens (negative is in the past); demo.js adds
the visitor's clock to them. Addresses are 192.168.1.x and network adapters 02:00:5e:xx, which no
real adapter has. Systems, settings, menu items and hints come from Boot-Anything's own code, so
that the demo shows what the real server would.
"""

from __future__ import annotations

import hashlib
from dataclasses import asdict
from pathlib import Path
from typing import Any

from bootanything import cloud, isos, settings
from bootanything.catalog import BY_ID, SYSTEMS, System
from bootanything.computers import Computer, Stage
from bootanything.images import Image, Kind as ImageKind, Version
from bootanything.secureboot import secure_boot_starts
from bootanything.settings import Settings

DAY_S = 86400
SERVER = "192.168.1.20"
PORT = 8080
CHOSEN = ("ubuntu", "browser", "ubuntu-install", "debian-install", "fedora-install", "windows", "netboot-xyz",
          "memtest", "gparted", "systemrescue", "racing", "tycoon")
# The version each downloaded system gets, which ones are here already, and how far one download is.
VERSIONS = {"ubuntu": "26.04", "debian-live": "13.3.0", "browser": "1.4.0", "alpine": "3.23.2",
            "windows": "Windows 11 25H2", "arch": "2026.12.01", "memtest": "8.00", "systemrescue": "12.02",
            "gparted": "1.7.0-1", "clonezilla": "3.3.0-33", "ubuntu-older": "24.04.3", "doom": "1.9",
            "gameboy": "1.0"}
READY = ("ubuntu", "browser", "windows", "memtest", "gparted", "debian-live")
DOWNLOADING = {"systemrescue": 0.35}

# The computers, newest first. The first one starts step by step while the page is open (see demo.js).
STARTING = {"mac": "02:00:5e:10:00:11", "address": "192.168.1.41", "maker": "LENOVO", "model": "ThinkCentre M70q",
            "cpu": "Intel Core i5-10400T", "memory": "16 GB", "firmware": "efi", "system": BY_ID["ubuntu"].label}
STUCK = {"mac": "02:00:5e:10:00:12", "address": "192.168.1.42", "maker": "", "model": "", "cpu": "", "memory": "",
         "firmware": "", "system": ""}
MEMORY_GONE = {"mac": "02:00:5e:10:00:13", "address": "192.168.1.43", "maker": "Dell Inc.", "model": "OptiPlex 7090",
               "cpu": "Intel Core i5-11500", "memory": "8 GB", "firmware": "efi", "system": "Memory test"}
WINDOWS_PCS = (
    {"mac": "02:00:5e:10:00:14", "address": "192.168.1.44", "maker": "HP", "model": "EliteDesk 800 G6",
     "cpu": "Intel Core i7-10700", "memory": "32 GB", "firmware": "efi", "system": "Windows 11 for the lab"},
    {"mac": "02:00:5e:10:00:15", "address": "192.168.1.45", "maker": "HP", "model": "EliteDesk 800 G6",
     "cpu": "Intel Core i7-10700", "memory": "32 GB", "firmware": "efi", "system": "Windows 11 for the lab"},
)
BROWSER_PC = {"mac": "02:00:5e:10:00:16", "address": "192.168.1.46", "maker": "ASUS", "model": "ExpertCenter D7",
              "cpu": "AMD Ryzen 5 5600G", "memory": "16 GB", "firmware": "efi", "system": BY_ID["browser"].label}


def example_settings() -> Settings:
    """Checked by the server's own rules, as if somebody had saved them on the website."""
    return settings.parse({
        "interface": "en0", "router": "192.168.1.1", "boot_method": "pxe", "systems": list(CHOSEN),
        "password": "k7mpw3xd", "show_password": True, "ssh_keys": [], "autostart": None, "autostart_s": 15,
        "custom": [], "secure_boot": False,
    })


def example_images() -> list[Image]:
    windows = Image("4f1c2a9e", "Windows 11 for the lab", ImageKind.WINDOWS, 128, edition=6,
                    versions=[Version(1, -21 * DAY_S), Version(2, -9 * DAY_S), Version(3, -DAY_S)])
    games = Image("7b30d5c1", "Games", ImageKind.GAMES, 1000, versions=[Version(1, -14 * DAY_S), Version(2, -3 * DAY_S)])
    return [windows, games]


def example_isos() -> list[isos.Iso]:
    """Files that somebody put on the server. Their starts are what isos.recognise() finds on such discs."""
    def iso(file: str, size_bytes: int, start: isos.Start | None, note: str = "") -> isos.Iso:
        iso_id = hashlib.sha256(file.encode()).hexdigest()[:10]  # As isos.recognise() names them.
        return isos.Iso(iso_id, file, Path(file), size_bytes, None, start, note)

    mint = isos.Start("Ubuntu", "ubuntu", "casper/vmlinuz", "casper/initrd.lz", "boot=casper ip=dhcp iso-url={disc}",
                      2 * 3_120_000_000)
    proxmox = isos.Start("Proxmox installer", "disk", "boot/linux26", "boot/initrd.img",
                         "ro ramdisk_size=16777216 rw splash=silent", 2 * 1_640_000_000, (isos.DISC, "/proxmox.iso"))
    return [
        iso("linuxmint-27-xfce-64bit.iso", 3_120_000_000, mint),
        iso("proxmox-ve_9.3-1.iso", 1_640_000_000, proxmox),
        iso("bios-update-tool.iso", 48_000_000, isos.Start("Unknown disc"), isos.AS_DRIVE),
    ]


def _download(system: System) -> dict[str, Any]:
    total = system.size_mb * 1_000_000
    if system.id in DOWNLOADING:
        return {"state": "downloading", "done_bytes": int(total * DOWNLOADING[system.id]), "total_bytes": total,
                "version": "", "error": ""}
    if system.id in READY:
        return {"state": "ready", "done_bytes": total, "total_bytes": total, "version": VERSIONS[system.id],
                "error": ""}
    return {"state": "missing", "done_bytes": 0, "total_bytes": total, "version": "", "error": ""}


def _systems() -> list[dict[str, Any]]:
    """The catalog as BootAnything.state() describes it."""
    starts = secure_boot_starts()
    entries = []
    for system in SYSTEMS:
        entry: dict[str, Any] = {
            "id": system.id, "section": system.section.value, "icon": system.icon, "label": system.label,
            "description": system.description, "size_mb": system.size_mb, "memory_gb": system.memory_gb,
            "needs_internet": system.needs_internet, "recommended": system.recommended,
            "is_bundled": system.is_bundled, "secure_boot": starts[system.id].support.value,
            "secure_boot_note": starts[system.id].note,
        }
        if system.is_downloaded:
            entry["download"] = _download(system)
        entries.append(entry)
    return entries


def _computer(values: dict[str, str], stage: str, seen_at: float, hint: str | None = None) -> dict[str, Any]:
    return {**values, "stage": stage, "seen_at": seen_at, "hint": hint}


def stuck_hint() -> str:
    """The hint the server gives a PC that fetched the boot file and then never opened the menu."""
    hint = Computer(STUCK["mac"], Stage.BOOT_FILE, changed_at=0, seen_at=0).hint(now=DAY_S)
    if hint is None:
        raise ValueError("computers.py no longer explains a PC that is stuck after the boot file")
    return hint


def _computers() -> list[dict[str, Any]]:
    return [
        # Before the menu opens, the server knows only the network adapter.
        _computer({**{name: "" for name in STARTING}, "mac": STARTING["mac"]}, "asked", 0),
        _computer(STUCK, "boot_file", -95, stuck_hint()),
        _computer(MEMORY_GONE, "started", -240),
        *(_computer(pc, "started", -1800 - 60 * index) for index, pc in enumerate(WINDOWS_PCS)),
        _computer(BROWSER_PC, "started", -5400),
    ]


def _module(slot: str, serial: str) -> dict[str, Any]:
    return {"slot": slot, "size": "8 GB", "kind": "DDR4", "speed_mts": 3200, "maker": "Kingston",
            "part": "KF432C16BB/8", "serial": serial}


def _disk(name: str, size: str, serial: str, health: str = "ok") -> dict[str, Any]:
    return {"name": name, "bus": "nvme", "serial": serial, "size": size, "health": health, "content": "partitioned",
            "temperature_c": 38, "used_pct": 4, "power_on_hours": 6120, "is_internal": True}


def _hardware(pc: dict[str, str], *, serial: str, board: str, bios: str, cores: int, modules: list[dict[str, Any]],
              empty_slots: int, disk: dict[str, Any], changes: list[dict[str, str]]) -> dict[str, Any]:
    """A hardware report as hardware.describe() sends it."""
    return {
        "received_at": -240, "maker": pc["maker"], "model": pc["model"], "serial": serial, "board": board,
        "bios": bios, "processors": [{"model": pc["cpu"], "cores": cores, "threads": cores * 2}],
        "memory": pc["memory"], "modules": modules, "empty_slots": empty_slots, "disks": [disk],
        "adapters": [{"mac": pc["mac"], "pci": "00:1f.6", "link": "1 Gbit/s", "is_boot": True}],
        "is_complete": True, "changes": changes,
    }


def _hardware_reports() -> dict[str, Any]:
    missing = _module("DIMM 2", "1A2B3C4E")
    return {
        MEMORY_GONE["mac"]: _hardware(
            MEMORY_GONE, serial="EXAMPLE-7090", board="Dell Inc. 0X8DXD", bios="Dell Inc. 1.22.0 (2025-08-14)",
            cores=6, modules=[_module("DIMM 1", "1A2B3C4D")], empty_slots=1,
            disk=_disk("KIOXIA BG4 NVMe", "256 GB", "EXAMPLE-DISK-1"),
            changes=[{"severity": "warning", "text": f"The memory module in {missing['slot']} ({missing['size']} "
                      f"{missing['kind']}, {missing['maker']} {missing['part']}) is missing."},
                     {"severity": "warning", "text": "Memory went down from 16 GB to 8 GB."}]),
        WINDOWS_PCS[0]["mac"]: _hardware(
            WINDOWS_PCS[0], serial="EXAMPLE-800G6", board="HP 8712", bios="HP S01 Ver. 02.17.00 (2025-05-02)",
            cores=8, modules=[_module("DIMM 1", "2B3C4D5E"), _module("DIMM 2", "2B3C4D5F")], empty_slots=2,
            disk=_disk("Samsung PM981a", "512 GB", "EXAMPLE-DISK-2"), changes=[]),
    }


def _image_entries() -> list[dict[str, Any]]:
    """Images as images.Images.list() describes them."""
    users = [pc["mac"] for pc in WINDOWS_PCS]
    used = {"4f1c2a9e": 31_400_000_000, "7b30d5c1": 412_000_000_000}
    return [{**asdict(image), "kind": image.kind.value, "task": None, "used_bytes": used[image.id],
             "computers": users, "editor_is_on": False, "report": None} for image in example_images()]


def iso_entry(iso: isos.Iso) -> dict[str, Any]:
    """An ISO file as BootAnything.state() describes it."""
    start = iso.start
    return {"id": iso.id, "label": iso.label, "file": iso.file, "size_bytes": iso.size, "note": iso.note,
            "family": start.family if start else "", "icon": start.icon if start else "disk",
            "memory_gb": start.memory_gb if start else 0, "is_known": bool(start and start.kernel),
            "is_in_menu": start is not None, "is_windows": iso.is_windows}


def _rule() -> dict[str, Any]:
    return {"id": "c0ffee01", "name": "Reception PCs",
            "match": {"maker": "Dell*", "model": "OptiPlex 70*", "serial": "*", "mac": "*"},
            "distribution": "ubuntu", "disk": "only", "is_enabled": False, "disk_serial": "",
            "may_erase_existing": False,
            "answers": {"user_name": "reception", "locale": "en_US.UTF-8", "keyboard": "us", "timezone": "UTC",
                        "ssh_keys": [], "packages": ["htop"]}}


def _log() -> list[str]:
    return [
        f"dnsmasq-dhcp: PXE(en0) {STUCK['mac']} proxy",
        f"dnsmasq-tftp: sent /boot-anything/tftp/snponly.efi to {STUCK['address']}",
        f"dnsmasq-dhcp: PXE(en0) {MEMORY_GONE['mac']} proxy",
        f"dnsmasq-tftp: sent /boot-anything/tftp/snponly.efi to {MEMORY_GONE['address']}",
    ]


def _cloud() -> dict[str, Any]:
    return {
        # As in the real thing, signing in is offered once the project is registered at the service.
        "services": [{"id": app.service.value, "label": app.label, "is_set_up": app.is_set_up}
                     for app in cloud.load_apps(cloud.APPS_FILE).values()],
        "service": None, "account": "", "sign_in": None, "systems": [],
        "choices": [{"id": system_id, "label": BY_ID[system_id].label, "is_ready": system_id in READY}
                    for system_id in ("ubuntu", "ubuntu-older")],
        "has_password": False, "same_password": False,
        "upload": {"state": "idle", "file": "", "done_bytes": 0, "total_bytes": 0, "error": "", "finished_at": 0},
        "is_uploaded": False,
    }


def example_state() -> dict[str, Any]:
    """Everything the website shows, in the shape of BootAnything.state()."""
    chosen = example_settings()
    return {
        "service": {"state": "running", "problem": "", "url": f"http://{SERVER}:{PORT}/boot"},
        "settings": asdict(chosen),
        "interfaces": [
            {"name": "en0", "label": "Ethernet", "address": SERVER, "netmask": "255.255.255.0",
             "router": "192.168.1.1", "container": False},
            {"name": "en1", "label": "Wi-Fi", "address": "192.168.1.21", "netmask": "255.255.255.0",
             "router": "192.168.1.1", "container": False},
        ],
        "systems": _systems(),
        "windows": {"iso_files": [], "samba": True, "firewall": None},
        "images": _image_entries(),
        "isos": [iso_entry(iso) for iso in example_isos()],
        "disk_problem": "",
        "editions": [{"number": 1, "name": "Windows 11 Home"}, {"number": 5, "name": "Windows 11 Education"},
                     {"number": 6, "name": "Windows 11 Pro"}],
        "computers": _computers(),
        "hardware": _hardware_reports(),
        "secure_boot": {"is_ready": False, "has_key": False, "problem": ""},
        "one_time_starts": [],
        "autoinstall": {"rules": [_rule()], "computers": {}, "refusals": {}},
        "remote": {"address": None, "links": []},
        "cloud": _cloud(),
        "ai": {"is_on": False, "may_act": False, "has_token": False, "token_created": None, "path": "/mcp",
               "bridge_file": None},
        "free_bytes": 812_000_000_000,
        "log": _log(),
    }


def example() -> dict[str, Any]:
    """What demo.js loads: the state, the PC that starts while the page is open, and texts of the server."""
    return {
        "state": example_state(),
        "starting": STARTING,
        "versions": VERSIONS,
        "stuck_hint": stuck_hint(),
        "iso_name_pattern": isos.NAME.pattern,
        "unknown_iso_note": isos.AS_DRIVE,
    }
