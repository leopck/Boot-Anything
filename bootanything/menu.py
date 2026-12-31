"""Write the files that a computer reads while it boots: iPXE scripts and Ubuntu's settings."""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
from types import MappingProxyType

from . import autoinstall
from .autoinstall import Plan
from .catalog import BY_ID, SYSTEMS, Kind, Section, System
from .games import GameFile
from .images import Image
from .isos import Iso, Start, disc_url, kernel_options
from .prepare import FILES
from .rules import OneTimeStart
from .secureboot import secure_boot_start
from .settings import IMAGE_PREFIX, START_FROM_DISK, CustomSystem, Settings

TEMPLATE = Path(__file__).with_name("menu.ipxe.in")
PICTURES = Path(__file__).with_name("boot") / "pictures"
CUSTOM_PAGE = "Custom"
ISO_PAGE = "ISO"
DESKTOPS_PAGE = "Desktops"
CHANGE_COUNTDOWN_S = 10
"""How long a computer that changes an image waits before it continues with that by itself."""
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
iseq ${{platform}} efi && hardware --timeout 3000 ${{base}}/from/${{netX/mac:hexhyp}}/hardware ||
chain --autofree ${{base}}/from/${{netX/mac:hexhyp}}/menu.ipxe && exit 1 || goto failed
:failed
echo Could not load the menu from {base}
shell
"""


def _facts(system: System, settings: Settings) -> list[tuple[str, str]]:
    source = f"This network, {format_size(system.size_mb)}" if system.is_downloaded else "Internet"
    if system.is_bundled:
        source = "This network"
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
    # iPXE reads two digits as the code of a control key: 10 would be Enter.
    shortcut = f"--key {key} " if key <= 9 else ""
    return f"item {shortcut}{name} {label}${{t}}{description}{text}"


def _pictures(systems: Sequence[System]) -> list[str]:
    """Where the graphical menu finds a picture for its panel. Any other iPXE ignores these settings."""
    return [f"set picture.{system.item} ${{base}}/pictures/{system.id}.png" for system in systems
            if (PICTURES / f"{system.id}.png").is_file()]


def _page(name: str, items: list[str]) -> list[str]:
    page = name.lower()
    return [f":tab_{page}", f"set page {page}", f":{page}", f"menu {name}", *items, "goto show", ""]


def _start_linux(label: str, name: str, kernel: str, initrd: str, args: str, shim: str = "") -> list[str]:
    return [
        f":{label}",
        f"set name {name}",
        f"set kernel {kernel}",
        f"set initrd {initrd}" if initrd else "clear initrd",
        "clear elsewhere" if kernel.startswith(("${files}", "${iso}")) else "set elsewhere yes",
        f"set args {args}" if args else "clear args",
        f"set shim {shim}" if shim else "clear shim",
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
initrd --name boot-anything.cmd ${{windows}}/windows/boot-anything.cmd boot-anything.cmd || goto failed
initrd --name winpeshl.ini ${{windows}}/windows/winpeshl.ini winpeshl.ini || goto failed
initrd --name BCD ${{files}}/windows/media/boot/bcd BCD || goto failed
initrd --name boot.sdi ${{files}}/windows/media/boot/boot.sdi boot.sdi || goto failed
initrd --name boot.wim ${{files}}/windows/media/sources/boot.wim boot.wim || goto failed
goto hand_over
"""


# The network adapter stays open, unlike in :hand_over, because the menu comes back after the app.
APP = """:{label}
iseq ${{platform}} efi || goto needs_uefi
imgfree
console ||
echo Loading {name}
set own ${{base}}/from/${{netX/mac:hexhyp}}
{fetch}chain ${{own}}/apps/{id}.efi || goto failed
imgfree
goto theme
"""


def _start_app(system: System, files: Sequence[GameFile]) -> list[str]:
    fetch = "".join(f"imgfetch --name {file.name} ${{own}}/{file.url} || goto failed\n" for file in files)
    return APP.format(label=system.item, name=system.label, id=system.id, fetch=fetch).splitlines() + [""]


def _start(system: System, uses_shims: bool) -> list[str]:
    if system.kind is Kind.NETBOOT_XYZ:
        return NETBOOT_XYZ.format(label=system.item).splitlines() + [""]
    if system.kind is Kind.WINDOWS:
        return WINDOWS.format(label=system.item, name=system.label).splitlines() + [""]
    if system.kind is Kind.MEMTEST:
        return _start_memtest(system.item, "Memtest86+", MEMTEST_ARGS)
    shim = secure_boot_start(system).shim if uses_shims else ""
    return _start_linux(system.item, system.label, system.kernel, system.initrd, system.args, shim)


# The kernel unpacks the added file next to its own files. initrd.magic stands for all of them.
ISO_WITH_ADDED_FILE = """:{label}
imgfree
echo Loading {name}
echo This can take a few minutes, because the whole disc is copied into memory.
echo
kernel {kernel} initrd=initrd.magic {args} || goto failed
initrd --name initrd {initrd} || goto failed
initrd --name added {added} {place} || goto failed
goto hand_over
"""

ISO_AS_DRIVE = """:{label}
imgfree
console ||
echo Starting {name}
sanboot --no-describe --drive 0x80 {disc} || goto failed
goto theme
"""


def _iso_name(iso: Iso, start: Start) -> str:
    return f"{start.icon}_iso-{iso.id}"


def _iso_item(key: int, iso: Iso, start: Start) -> str:
    facts = [("Loads from", f"This network, {format_size(iso.size // 1_000_000)}")]
    if start.memory_gb:
        facts.append(("Memory", f"{start.memory_gb} GB or more"))
    description = (f"{start.family}, from an ISO file on this network." if start.kernel else
                   "An ISO file that Boot-Anything does not know. Small tools often start this way, Linux rarely does.")
    return _item(key, _iso_name(iso, start), iso.label, description, facts)


def _start_iso(iso: Iso, start: Start) -> list[str]:
    label = _iso_name(iso, start)
    if not start.kernel:
        return ISO_AS_DRIVE.format(label=label, name=iso.label, disc=disc_url(iso)).splitlines() + [""]
    kernel, initrd = disc_url(iso, f"files/{start.kernel}"), disc_url(iso, f"files/{start.initrd}")
    args = kernel_options(iso, start)
    if start.added is None:
        return _start_linux(label, iso.label, kernel, initrd, args)
    name, place = start.added
    return ISO_WITH_ADDED_FILE.format(label=label, name=iso.label, kernel=kernel, initrd=initrd, args=args,
                                      added=disc_url(iso, name), place=place).splitlines() + [""]


def _custom_name(index: int) -> str:
    return f"monitor_custom{index}"


def _custom_item(index: int, system: CustomSystem) -> str:
    return _item(index, _custom_name(index), system.label, "Added on this Boot-Anything server.", [])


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


def _image_name(image: Image) -> str:
    return f"desktop_image-{image.id}"


def _image_item(key: int, image: Image, mac: str) -> str:
    if image.editor == mac:
        return _item(key, _image_name(image), image.name,
                     "This computer changes the image. Everything is kept until somebody saves it on the dashboard "
                     "or throws it away.", [("Loads from", "This network")])
    return _item(key, _image_name(image), image.name,
                 "Windows from this network. It starts fresh every time, and this computer's own disk is left alone.",
                 [("Loads from", "This network"), ("Files", "Gone at the next start")])


# The server answers with a script of its own, because each start gets new disks.
IMAGE = """:{label}
iseq ${{platform}} efi || goto needs_uefi
console ||
imgfree
echo Loading {name}
chain --autofree ${{base}}/from/${{netX/mac:hexhyp}}/images/{id}/start.ipxe || goto failed
goto failed
"""


def _start_image(image: Image) -> list[str]:
    return IMAGE.format(label=_image_name(image), name=image.name, id=image.id).splitlines() + [""]


def render_image_start(computer: str, server: str, port: int, target: str, is_preparation: bool, image_id: str) -> str:
    """Start Windows from its network disk, or Microsoft's setup system with that disk attached."""
    disk = f"iscsi:{server}::{port}:0:{target}"
    # Windows takes the names and the address of the disk over from iPXE.
    start = f"""#!ipxe
set initiator-iqn {target.partition(":")[0]}:{computer}
"""
    if not is_preparation:
        return f"{start}sanboot --drive 0x80 {disk} || exit 1\n"
    copies = "\n".join(f"initrd --name {name} ${{own}}/{name} {name} || exit 1" for name in FILES)
    # The adapter has to stay open here, unlike in :hand_over, because the disk stays attached.
    return f"""{start}sanhook --drive 0x80 {disk} || exit 1
set own ${{base}}/from/${{netX/mac:hexhyp}}/images/{image_id}
kernel ${{files}}/windows/wimboot || exit 1
initrd --name boot-anything.cmd ${{own}}/boot-anything.cmd boot-anything.cmd || exit 1
initrd --name winpeshl.ini ${{own}}/winpeshl.ini winpeshl.ini || exit 1
{copies}
initrd --name BCD ${{files}}/windows/media/boot/bcd BCD || exit 1
initrd --name boot.sdi ${{files}}/windows/media/boot/boot.sdi boot.sdi || exit 1
initrd --name boot.wim ${{files}}/windows/media/sources/boot.wim boot.wim || exit 1
boot || exit 1
"""


def render_refusal(reason: str) -> str:
    return f"#!ipxe\necho {reason}\nexit 1\n"


def _start_page(settings: Settings, offered: list[System], images: list[Image], pages: list[str], mac: str,
                once: OneTimeStart | None, plan: Plan | None) -> list[str]:
    """What the menu opens with: a one-time start, an automatic install, a changed image, or the usual choice."""
    if plan:
        return [f"set page {autoinstall.MENU_PAGE.lower()}", f"set default {plan.item_name}",
                f"set timeout {autoinstall.COUNTDOWN_S * 1000}"]
    for image in images:
        if image.editor == mac and not once:
            return [f"set page {DESKTOPS_PAGE.lower()}", f"set default {_image_name(image)}",
                    f"set timeout {CHANGE_COUNTDOWN_S * 1000}"]
    autostart, wait_s = (once.target.autostart, once.countdown_s) if once else (settings.autostart, settings.autostart_s)
    page, default = pages[0].lower(), "none"
    for image in images:
        if autostart == f"{IMAGE_PREFIX}{image.id}":
            page, default = DESKTOPS_PAGE.lower(), _image_name(image)
    if autostart == START_FROM_DISK:
        page, default = "power", "disk_start"
    for system in offered:
        if system.id == autostart:
            page, default = system.section.value.lower(), system.item
    timeout_ms = 0 if default == "none" else wait_s * 1000
    return [f"set page {page}", f"set default {default}", f"set timeout {timeout_ms}"]


def render_menu(settings: Settings, ready: Collection[str], images: Sequence[Image] = (), mac: str = "",
                game_files: Mapping[str, Sequence[GameFile]] = MappingProxyType({}),
                once: OneTimeStart | None = None, plan: Plan | None = None, uses_shims: bool = False,
                isos: Sequence[Iso] = ()) -> str:
    """The menu for one computer, with the images and the chosen systems whose files are on this server.

    `once` is a one-time start from the dashboard, and `plan` an automatic install, which gets a page of its own.
    `uses_shims` says that computers with Secure Boot on may get here.
    """
    images = [image for image in images if image.versions or image.editor == mac]
    offered = [s for s in SYSTEMS if s.id in settings.systems and (not s.is_downloaded or s.id in ready)]
    freeze_items, freeze_starts = _freeze_page(offered)
    sections: list[str] = []
    pages: list[str] = []
    if plan:
        sections += _page(autoinstall.MENU_PAGE, [_item(1, plan.item_name, plan.label, plan.description, plan.facts)])
        pages.append(autoinstall.MENU_PAGE)
    if images:
        sections += _page(DESKTOPS_PAGE, [_image_item(key, image, mac) for key, image in enumerate(images, 1)])
        pages.append(DESKTOPS_PAGE)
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
    discs = [(iso, iso.start) for iso in isos if iso.start]
    if discs:
        sections += _page(ISO_PAGE, [_iso_item(key, iso, start) for key, (iso, start) in enumerate(discs, 1)])
        pages.append(ISO_PAGE)
    if settings.custom:
        sections += _page(CUSTOM_PAGE, [_custom_item(i, s) for i, s in enumerate(settings.custom, 1)])
        pages.append(CUSTOM_PAGE)
    pages = pages or ["Power"]

    starts = _start_linux(plan.item_name, plan.label, plan.kernel, plan.initrd, plan.kernel_args()) if plan else []
    starts += [line for image in images for line in _start_image(image)]
    for system in offered:
        starts += _start_app(system, game_files.get(system.id, ())) if system.kind is Kind.APP \
            else _start(system, uses_shims)
    starts += freeze_starts
    for iso, start in discs:
        starts += _start_iso(iso, start)
    for index, custom in enumerate(settings.custom, 1):
        starts += _start_linux(_custom_name(index), custom.label, custom.kernel, custom.initrd, custom.args)

    parts = {
        "@start": _pictures(offered) + _start_page(settings, offered, images, pages, mac, once, plan),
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
            "hostname": "boot-anything",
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
                "path": "/etc/issue.d/boot-anything.issue",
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
        "meta-data": "instance-id: boot-anything\n",
        "user-data": render_user_data(settings),
        "vendor-data": "",
    }.get(name)
