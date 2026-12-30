"""The systems that Boot-Anything's Wi-Fi client can start, as the JSON document at /boot/wifi.json.

The client (linux/rootfs/bin/boot-anything-wifi) downloads a system's kernel and initrds, packs any
extra files into one more initramfs, and starts the kernel with kexec. The next system has no
network then: its own drivers start from scratch, and the initramfs of most systems cannot join
Wi-Fi. So only systems that can start from what the client brings are listed.

    {
      "version": 1,
      "sections": ["Run", ...],
      "systems": [{
        "id": "ubuntu", "section": "Run", "icon": "ubuntu", "label": "Ubuntu 26.04",
        "description": "...", "facts": [["Loads from", "This network, 900 MB"], ...],
        "kernel": {"url": "systems/ubuntu/vmlinuz", "bytes": 17344904},
        "initrds": [{"url": "systems/ubuntu/initrd", "bytes": 246032306}],
        "files": [{"path": "/bootanything/root.squashfs", "url": "systems/ubuntu/squashfs", "bytes": 314847232},
                  {"path": "/etc/systemd/system/boot-anything-root.service", "text": "..."}],
        "args": "ro root=/dev/loop0 ..."
      }]
    }

Addresses are relative to http://SERVER/boot/from/MAC/ of the computer that asks, so the dashboard
follows it as it follows wired computers, or absolute. "{base}" in args stands for that address.
Nothing in the document is secret beyond what menu.ipxe shows already: it is readable by everybody
on the local network, and it holds no Wi-Fi details.
"""

from __future__ import annotations

import json
from collections.abc import Collection
from dataclasses import asdict, dataclass
from pathlib import Path

from .catalog import BY_ID, UBUNTU_ARGS, System
from .menu import format_size, render_seed
from .settings import Settings

FORMAT_VERSION = 1
UBUNTU_SYSTEMS = ("ubuntu", "ubuntu-older")
ROOT_IMAGE = "/bootanything/root.squashfs"
SEED_FOLDER = "/bootanything/seed"
SEED_FILES = ("meta-data", "user-data")
CUSTOM_SECTION = "Your own"

# Ubuntu's initramfs would download its system and its cloud-init settings itself. Over Wi-Fi the
# client brings them, and these units of systemd in the initramfs put them in place.
ROOT_UNIT = f"""[Unit]
Description=Attach the system image that Boot-Anything Wi-Fi brought
DefaultDependencies=no
Before=initrd-root-device.target

[Service]
Type=oneshot
ExecStart=/usr/sbin/losetup --read-only /dev/loop0 {ROOT_IMAGE}
"""
SEED_UNIT = f"""[Unit]
Description=Give cloud-init the settings that Boot-Anything Wi-Fi brought
DefaultDependencies=no
After=initrd-fs.target dracut-pre-pivot.service
Before=initrd-cleanup.service

[Service]
Type=oneshot
ExecStart=/bin/sh -c 'mkdir -p /sysroot/var/lib/cloud/seed/nocloud && cp {SEED_FOLDER}/* /sysroot/var/lib/cloud/seed/nocloud/'
"""
UNITS = (
    ("/etc/systemd/system/boot-anything-root.service", ROOT_UNIT),
    ("/etc/systemd/system/initrd-root-device.target.d/boot-anything.conf", "[Unit]\nWants=boot-anything-root.service\n"),
    ("/etc/systemd/system/boot-anything-seed.service", SEED_UNIT),
    ("/etc/systemd/system/initrd.target.d/boot-anything.conf", "[Unit]\nWants=boot-anything-seed.service\n"),
)
# Without a network, waiting for one only delays the start.
UBUNTU_WIFI_ARGS = (
    f"ro root=/dev/loop0 rootfstype=squashfs overlayroot=tmpfs overlayroot_cfgdisk=disabled ds=nocloud "
    "systemd.mask=systemd-networkd-wait-online.service"
)


@dataclass(frozen=True)
class Download:
    url: str
    bytes: int


@dataclass(frozen=True)
class ExtraFile:
    """A file that the client puts into one more initramfs, from `url` or with `text`."""

    path: str
    url: str = ""
    bytes: int = 0
    text: str = ""


@dataclass(frozen=True)
class WifiSystem:
    id: str
    section: str
    icon: str
    label: str
    description: str
    facts: tuple[tuple[str, str], ...]
    kernel: Download
    initrds: tuple[Download, ...]
    files: tuple[ExtraFile, ...]
    args: str


def _stored(systems_folder: Path, system_id: str, name: str) -> Download:
    return Download(f"systems/{system_id}/{name}", (systems_folder / system_id / name).stat().st_size)


def _ubuntu(system: System, settings: Settings, systems_folder: Path) -> WifiSystem:
    kernel = _stored(systems_folder, system.id, "vmlinuz")
    initrd = _stored(systems_folder, system.id, "initrd")
    root = _stored(systems_folder, system.id, "squashfs")
    seeds = tuple(ExtraFile(f"{SEED_FOLDER}/{name}", f"seed/{name}", len((render_seed(name, settings) or "").encode()))
                  for name in SEED_FILES)
    total_mb = (kernel.bytes + initrd.bytes + root.bytes) // 1_000_000
    facts = [("Loads from", f"This network, {format_size(total_mb)}"), ("Memory", f"{system.memory_gb + 1} GB or more")]
    if settings.show_password:
        facts.append(("Log in", f"ubuntu / {settings.password}"))
    facts.append(("Network", "None, once it runs"))
    extra = system.args.removeprefix(UBUNTU_ARGS % system.id).strip()
    return WifiSystem(
        system.id, system.section.value, system.icon, system.label,
        f"{system.description} Over Wi-Fi it runs without a network connection.",
        tuple(facts), kernel, (initrd,),
        (ExtraFile(ROOT_IMAGE, root.url, root.bytes), *seeds, *(ExtraFile(path, text=text) for path, text in UNITS)),
        f"{UBUNTU_WIFI_ARGS} {extra}".strip(),
    )


def _custom(index: int, settings: Settings) -> WifiSystem:
    custom = settings.custom[index - 1]
    return WifiSystem(
        f"custom{index}", CUSTOM_SECTION, "monitor", custom.label,
        "Added on this Boot-Anything server. It starts as written there, and has no network once it runs.",
        (("Loads from", "As written in the settings"),), Download(custom.kernel, 0),
        (Download(custom.initrd, 0),) if custom.initrd else (), (), custom.args,
    )


def wifi_systems(settings: Settings, ready: Collection[str], systems_folder: Path) -> list[WifiSystem]:
    """The chosen systems that can start over Wi-Fi, in catalog order."""
    systems = [_ubuntu(BY_ID[system_id], settings, systems_folder) for system_id in UBUNTU_SYSTEMS
               if system_id in settings.systems and system_id in ready]
    return systems + [_custom(index, settings) for index in range(1, len(settings.custom) + 1)]


def render_wifi_json(settings: Settings, ready: Collection[str], systems_folder: Path) -> str:
    systems = wifi_systems(settings, ready, systems_folder)
    sections = list(dict.fromkeys(system.section for system in systems))
    return json.dumps({"version": FORMAT_VERSION, "sections": sections,
                       "systems": [asdict(system) for system in systems]}, indent=1) + "\n"
