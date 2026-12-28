"""Write the files that a computer reads while it boots: iPXE scripts and Ubuntu's settings."""

from __future__ import annotations

import json
from collections.abc import Collection
from pathlib import Path

from .catalog import BY_ID, SYSTEMS, Kind, Section, System
from .settings import START_FROM_DISK, CustomSystem, Settings

TEMPLATE = Path(__file__).with_name("menu.ipxe.in")
CUSTOM_PAGE = "Custom"
SAFE_GRAPHICS = "nomodeset earlycon=efifb ignore_loglevel efi=debug"
COMPATIBILITY = f"{SAFE_GRAPHICS} intel_iommu=off amd_iommu=off pcie_aspm=off processor.max_cstate=1"
# Memtest86+ otherwise picks the smallest screen mode, which some laptop screens cannot show.
MEMTEST_ARGS = "screen.mode=bios"
HARDWARE_TOOLS = ["smartmontools", "nvme-cli", "memtester", "ethtool"]


def format_size(size_mb: int) -> str:
    return f"{size_mb / 1000:.1f} GB" if size_mb >= 1000 else f"{size_mb} MB"


def render_autoexec(base: str) -> str:
    """The first script. iPXE loads it by itself on UEFI; dnsmasq names it for BIOS."""
    return f"""#!ipxe
isset ${{netX/ip}} || dhcp || goto failed
set base {base}
chain --autofree ${{base}}/menu.ipxe && exit 1 || goto failed
:failed
echo Could not load the menu from {base}
shell
"""


def _facts(system: System, settings: Settings) -> list[tuple[str, str]]:
    source = f"This network, {format_size(system.size_mb)}" if system.is_downloaded else "Internet"
    facts = [("Loads from", f"{source}, internet" if system.is_downloaded and system.needs_internet else source)]
    if system.memory_gb:
        facts.append(("Memory", f"{system.memory_gb} GB or more"))
    login = system.login
    if system.id.startswith("ubuntu") and system.is_downloaded and settings.show_password:
        login = f"ubuntu / {settings.password}"
    if login:
        facts.append(("Log in", login))
    if system.kind is Kind.MEMTEST:
        facts.append(("To stop", "Press Esc"))
    return facts


def _item(key: int, name: str, label: str, description: str, facts: list[tuple[str, str]]) -> str:
    text = "".join(f"${{f}}{fact}${{v}}{value}" for fact, value in facts)
    return f"item --key {key} {name} {label}${{t}}{description}{text}"


def _page(name: str, items: list[str]) -> list[str]:
    page = name.lower()
    return [f":tab_{page}", f"set page {page}", f":{page}", f"menu {name}", *items, "goto show", ""]


def _start_linux(label: str, name: str, kernel: str, initrd: str, args: str) -> list[str]:
    return [
        f":{label}",
        f"set name {name}",
        f"set kernel {kernel}",
        f"set initrd {initrd}" if initrd else "clear initrd",
        "clear elsewhere" if kernel.startswith("${files}") else "set elsewhere yes",
        f"set args {args}" if args else "clear args",
        "goto start_linux",
        "",
    ]


def _start_memtest(label: str, name: str, args: str) -> list[str]:
    return [f":{label}", f"set name {name}", f"set args {args}", "goto start_memtest", ""]


NETBOOT_XYZ = """:{label}
imgfree
echo Loading netboot.xyz
imgfetch --timeout 3000 --name note ${{base}}/from/${{netX/mac:hexhyp}}/started?name=netboot.xyz && imgfree note ||
iseq ${{platform}} efi && set loader netboot.xyz-snponly.efi || set loader netboot.xyz-undionly.kpxe
imgfetch --name netbootxyz http://boot.netboot.xyz/ipxe/${{loader}} || goto failed
console ||
boot netbootxyz || goto failed
"""


# wimboot starts the setup image from Microsoft's ISO, and adds the script that connects it to the
# file share. It takes the Windows boot loader out of boot.wim by itself.
WINDOWS = """:{label}
imgfree
echo Loading {name}
echo This can take a few minutes over Wi-Fi or a slow connection.
echo
set windows ${{base}}/from/${{netX/mac:hexhyp}}
kernel ${{files}}/windows/wimboot || goto failed
initrd --name bootdeck.cmd ${{windows}}/windows/bootdeck.cmd bootdeck.cmd || goto failed
initrd --name winpeshl.ini ${{windows}}/windows/winpeshl.ini winpeshl.ini || goto failed
initrd --name BCD ${{files}}/windows/media/boot/bcd BCD || goto failed
initrd --name boot.sdi ${{files}}/windows/media/boot/boot.sdi boot.sdi || goto failed
initrd --name boot.wim ${{files}}/windows/media/sources/boot.wim boot.wim || goto failed
goto hand_over
"""


def _start(system: System) -> list[str]:
    if system.kind is Kind.NETBOOT_XYZ:
        return NETBOOT_XYZ.format(label=system.item).splitlines() + [""]
    if system.kind is Kind.WINDOWS:
        return WINDOWS.format(label=system.item, name=system.label).splitlines() + [""]
    if system.kind is Kind.MEMTEST:
        return _start_memtest(system.item, "Memtest86+", MEMTEST_ARGS)
    return _start_linux(system.item, system.label, system.kernel, system.initrd, system.args)


def _custom_name(index: int) -> str:
    return f"monitor_custom{index}"


def _custom_item(index: int, system: CustomSystem) -> str:
    return _item(index, _custom_name(index), system.label, "Added on this BootDeck server.", [])


def _freeze_page(offered: list[System]) -> tuple[list[str], list[str]]:
    """Items of the page for systems that freeze, and the script lines that start them."""
    items, starts = [], []

    def add(name: str, label: str, description: str, start: list[str]) -> None:
        items.append(_item(len(items) + 1, name, label, description, []))
        starts.extend(start)

    ubuntu = BY_ID["ubuntu"]
    if ubuntu in offered:
        for name, label, description, options in (
            ("monitor_safe", "Safe graphics",
             "Ubuntu with the basic display driver and all startup messages. Try this first.", SAFE_GRAPHICS),
            ("bolt_compat", "Compatibility",
             "Safe graphics, with power saving and the IOMMU turned off as well.", COMPATIBILITY),
        ):
            add(name, label, description, _start_linux(
                name, f"{ubuntu.label}, {label.lower()}", ubuntu.kernel, ubuntu.initrd, f"{ubuntu.args} {options}"))
    if BY_ID["memtest"] in offered:
        # efidebug prints the screen details, waits for a key, draws red lines and waits again just
        # before leaving the firmware. No lines means a screen problem; lines and then nothing after
        # the second key means the firmware does not let go.
        add("question_handover", "Startup check",
            "Finds out why nothing starts. Press Enter once for red lines at the top and bottom, "
            "and again for the memory test.",
            _start_memtest("question_handover", "the startup check", f"{MEMTEST_ARGS} efidebug"))
    return items, starts


def _start_page(settings: Settings, offered: list[System], pages: list[str]) -> list[str]:
    page, default = pages[0].lower(), "none"
    if settings.autostart == START_FROM_DISK:
        page, default = "power", "disk_start"
    for system in offered:
        if system.id == settings.autostart:
            page, default = system.section.value.lower(), system.item
    timeout_ms = 0 if default == "none" else settings.autostart_s * 1000
    return [f"set page {page}", f"set default {default}", f"set timeout {timeout_ms}"]


def render_menu(settings: Settings, ready: Collection[str]) -> str:
    """The menu, with the chosen systems whose files are on this server."""
    offered = [s for s in SYSTEMS if s.id in settings.systems and (not s.is_downloaded or s.id in ready)]
    freeze_items, freeze_starts = _freeze_page(offered)
    sections: list[str] = []
    pages: list[str] = []
    for section in Section:
        items = [
            _item(key, system.item, system.label, system.description, _facts(system, settings))
            for key, system in enumerate((s for s in offered if s.section is section), 1)
        ]
        if section is Section.REPAIR and freeze_items:
            items.append(_item(len(items) + 1, "question_freeze", "If a system freezes",
                               "Safer ways to start, and a check that shows where it stops.", []))
        if items:
            sections += _page(section.value, items)
            pages.append(section.value)
    if settings.custom:
        sections += _page(CUSTOM_PAGE, [_custom_item(i, s) for i, s in enumerate(settings.custom, 1)])
        pages.append(CUSTOM_PAGE)
    pages = pages or ["Power"]

    starts = [line for system in offered for line in _start(system)] + freeze_starts
    for index, custom in enumerate(settings.custom, 1):
        starts += _start_linux(_custom_name(index), custom.label, custom.kernel, custom.initrd, custom.args)

    parts = {
        "@start": _start_page(settings, offered, pages),
        "@sections": sections,
        "@tabs": [f"item tab_{page.lower()} {page}" for page in pages if page != "Power"],
        "@freeze": freeze_items,
        "@systems": starts,
    }
    lines: list[str] = []
    for line in TEMPLATE.read_text().splitlines():
        lines += parts.get(line, [line])
    return "\n".join(lines) + "\n"


def render_user_data(settings: Settings) -> str:
    """cloud-init settings for the Ubuntu that runs in memory. JSON is valid YAML."""
    return "#cloud-config\n" + json.dumps(
        {
            "hostname": "bootdeck",
            "users": [{
                "name": "ubuntu",
                "shell": "/bin/bash",
                "sudo": "ALL=(ALL) NOPASSWD:ALL",
                "lock_passwd": False,
                "plain_text_passwd": settings.password,
                "ssh_authorized_keys": list(settings.ssh_keys),
            }],
            "ssh_pwauth": False,
            # Leave the computer's disks alone.
            "growpart": {"mode": "off"},
            "resize_rootfs": False,
            "grub_dpkg": {"enabled": False},
            "write_files": [{
                "path": "/etc/issue.d/bootdeck.issue",
                "content": "Address: \\4   Log in as: ubuntu\n\n",
            }],
            "package_update": True,
            "packages": HARDWARE_TOOLS,
        },
        indent=2,
    ) + "\n"


def render_seed(name: str, settings: Settings) -> str | None:
    """A file that cloud-init asks for, or None if there is no such file."""
    return {
        "meta-data": "instance-id: bootdeck\n",
        "user-data": render_user_data(settings),
        "vendor-data": "",
    }.get(name)
