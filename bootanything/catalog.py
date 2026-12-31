"""The systems Boot-Anything can offer, and how each one is started.

`${files}` is replaced by iPXE with this server's URL for system files. It contains the address
of the computer that is booting, which is how the dashboard knows who downloads what.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass

FEDORA = "45"
UBUNTU_LTS = "26.04"
UBUNTU_INSTALLER = "26.04.1"
UBUNTU_OLDER = "24.04"


class Section(enum.Enum):
    RUN = "Run"
    INSTALL = "Install"
    REPAIR = "Repair"
    GAMES = "Games"


class Kind(enum.Enum):
    LINUX = "linux"
    MEMTEST = "memtest"
    NETBOOT_XYZ = "netboot.xyz"
    WINDOWS = "windows"
    APP = "app"
    """A program of Boot-Anything's own that needs no operating system: boot/apps/ID.efi."""


@dataclass(frozen=True)
class System:
    id: str
    section: Section
    icon: str
    """An icon in ipxe/assets.py."""
    label: str
    description: str
    kind: Kind = Kind.LINUX
    kernel: str = ""
    initrd: str = ""
    args: str = ""
    size_mb: int = 0
    """Approximate download kept on this server; 0 when nothing is kept."""
    memory_gb: int = 0
    needs_internet: bool = False
    login: str = ""
    first_file: str = ""
    """The first file that the started system itself asks this server for."""
    recommended: bool = False

    @property
    def is_downloaded(self) -> bool:
        return self.size_mb > 0

    @property
    def is_bundled(self) -> bool:
        """It comes with Boot-Anything and needs nothing else."""
        return self.kind is Kind.APP and not self.is_downloaded

    @property
    def item(self) -> str:
        """Its name in the menu; the part before the underscore selects the icon."""
        return f"{self.icon}_{self.id}"


NET_NAME = "ip=dhcp net.ifnames=0 BOOTIF=01-${netX/mac:hexhyp}"
LIVE = "boot=live components"
UBUNTU_ARGS = (
    "ro root=squash:${files}/%s/squashfs ip=::::boot-anything:BOOTIF ip6=off "
    "BOOTIF=01-${netX/mac:hexhyp} overlayroot=tmpfs overlayroot_cfgdisk=disabled ds=nocloud;s=${seed}/"
)
DEBIAN_MIRROR = (
    "https://deb.debian.org/debian/dists/stable/main/installer-amd64/current/images/netboot/"
    "debian-installer/amd64"
)
FEDORA_MIRROR = f"https://dl.fedoraproject.org/pub/fedora/linux/releases/{FEDORA}/Everything/x86_64/os"
OPENSUSE_MIRROR = "https://download.opensuse.org/tumbleweed/repo/oss"
# Boot-Anything Linux's own command line, COMMAND_LINE in linux/build.py. With Secure Boot off,
# systemd's stub takes the one that iPXE passes instead of its own, so it has to say everything.
LINUX_COMMAND_LINE = (
    "console=tty0 quiet loglevel=3 fbcon=nodefer rdinit=/init kexec_load_disabled=0 usb-storage.delay_use=0"
)


def _local(system_id: str) -> dict[str, str]:
    return {"kernel": f"${{files}}/{system_id}/vmlinuz", "initrd": f"${{files}}/{system_id}/initrd"}


SYSTEMS: tuple[System, ...] = (
    System(
        "ubuntu", Section.RUN, "ubuntu", f"Ubuntu {UBUNTU_LTS}",
        "A text-only Ubuntu for testing and fixing a computer. You can also use it over SSH.",
        **_local("ubuntu"), args=UBUNTU_ARGS % "ubuntu",
        size_mb=580, memory_gb=4, first_file="squashfs", recommended=True,
    ),
    System(
        "debian-live", Section.RUN, "debian", "Debian desktop",
        "A full desktop with Firefox and Wi-Fi drivers. Good for checking the screen, sound, "
        "keyboard and touchpad.",
        **_local("debian-live"), args=f"{LIVE} fetch=${{files}}/debian-live/filesystem.squashfs",
        size_mb=3240, memory_gb=8, login="user / live", first_file="filesystem.squashfs",
    ),
    System(
        "browser", Section.RUN, "globe", "Web browser",
        "Firefox, straight away and without installing anything. Nothing is kept after it closes.",
        kernel="${files}/browser/boot-anything-linux.efi",
        args=f"{LINUX_COMMAND_LINE} boot-anything.start=browser boot-anything.server=${{base}}",
        size_mb=540, memory_gb=4, needs_internet=True, first_file="browser.img", recommended=True,
    ),
    System(
        "alpine", Section.RUN, "alpine", "Alpine Linux",
        "Tiny and quick to start. Useful when nothing bigger will run.",
        **_local("alpine"),
        args="ip=dhcp modules=loop,squashfs modloop=${files}/alpine/modloop "
        "alpine_repo=http://dl-cdn.alpinelinux.org/alpine/latest-stable/main",
        size_mb=370, memory_gb=1, needs_internet=True, login="root, no password", first_file="modloop",
    ),
    System(
        "ubuntu-install", Section.INSTALL, "ubuntu", f"Ubuntu Server {UBUNTU_LTS}",
        "The official installer. It asks before it changes any disk.",
        kernel=f"https://releases.ubuntu.com/{UBUNTU_LTS}/netboot/amd64/linux",
        initrd=f"https://releases.ubuntu.com/{UBUNTU_LTS}/netboot/amd64/initrd",
        args=f"ip=dhcp iso-url=https://releases.ubuntu.com/{UBUNTU_INSTALLER}/"
        f"ubuntu-{UBUNTU_INSTALLER}-live-server-amd64.iso",
        memory_gb=8, needs_internet=True, recommended=True,
    ),
    System(
        "debian-install", Section.INSTALL, "debian", "Debian",
        "The official network installer for the stable release. Choose a desktop or a plain "
        "system along the way.",
        kernel=f"{DEBIAN_MIRROR}/linux", initrd=f"{DEBIAN_MIRROR}/initrd.gz",
        memory_gb=1, needs_internet=True, recommended=True,
    ),
    System(
        "fedora-install", Section.INSTALL, "fedora", f"Fedora {FEDORA}",
        "The official graphical installer, for a desktop or a server.",
        kernel=f"{FEDORA_MIRROR}/images/pxeboot/vmlinuz", initrd=f"{FEDORA_MIRROR}/images/pxeboot/initrd.img",
        args=f"inst.repo={FEDORA_MIRROR} ip=dhcp", memory_gb=4, needs_internet=True, recommended=True,
    ),
    System(
        "windows", Section.INSTALL, "window", "Windows 11",
        "Microsoft's own setup. It asks before it changes any disk. The computer must meet "
        "Microsoft's requirements.",
        kind=Kind.WINDOWS, size_mb=9100, memory_gb=4,
    ),
    System(
        "arch", Section.INSTALL, "arch", "Arch Linux",
        "Starts the official install system. Type archinstall for a guided setup.",
        **_local("arch"),
        args=f"archisobasedir=arch archiso_http_srv=${{files}}/arch/ {NET_NAME} cms_verify=y",
        size_mb=1290, memory_gb=4, needs_internet=True, login="root, no password",
        first_file="arch/x86_64/airootfs.sfs",
    ),
    System(
        "opensuse-install", Section.INSTALL, "opensuse", "openSUSE Tumbleweed",
        "The official network installer for the rolling release.",
        kernel=f"{OPENSUSE_MIRROR}/boot/x86_64/loader/linux",
        initrd=f"{OPENSUSE_MIRROR}/boot/x86_64/loader/initrd",
        args=f"install={OPENSUSE_MIRROR} ifcfg=*=dhcp", memory_gb=4, needs_internet=True, recommended=True,
    ),
    System(
        "netboot-xyz", Section.INSTALL, "globe", "More systems",
        "Opens netboot.xyz, a menu of many more systems and tools. Some of its entries erase "
        "disks, so read before you choose.",
        kind=Kind.NETBOOT_XYZ, needs_internet=True, recommended=True,
    ),
    System(
        "memtest", Section.REPAIR, "chip", "Memory test",
        "Memtest86+ checks the memory for faults. Let it finish at least one pass. Any red line "
        "means faulty memory.",
        kind=Kind.MEMTEST, kernel="${files}/memtest/memtest86plus", size_mb=1, recommended=True,
    ),
    System(
        "systemrescue", Section.REPAIR, "lifebuoy", "SystemRescue",
        "A rescue toolbox: recover files, test disks, repair Linux and Windows boot problems. "
        "Type startx for a desktop.",
        **_local("systemrescue"),
        args=f"archisobasedir=sysresccd archiso_http_srv=${{files}}/systemrescue/ {NET_NAME} checksum",
        size_mb=1480, memory_gb=4, login="root, no password", first_file="sysresccd/x86_64/airootfs.sfs",
    ),
    System(
        "gparted", Section.REPAIR, "partitions", "GParted",
        "Resize, move, check and create disk partitions. Nothing changes until you press Apply.",
        **_local("gparted"),
        args=f"{LIVE} union=overlay username=user noswap noeject "
        "fetch=${files}/gparted/filesystem.squashfs",
        size_mb=700, memory_gb=2, first_file="filesystem.squashfs", recommended=True,
    ),
    System(
        "clonezilla", Section.REPAIR, "copy", "Clonezilla",
        "Copy a whole disk to another disk or to an image file. The target is overwritten, so "
        "check it twice.",
        **_local("clonezilla"),
        args=f"{LIVE} union=overlay username=user noswap noeject edd=on "
        "ocs_live_run=ocs-live-general ocs_live_batch=no net.ifnames=0 "
        "fetch=${files}/clonezilla/filesystem.squashfs",
        size_mb=510, memory_gb=2, first_file="filesystem.squashfs",
    ),
    System(
        "ubuntu-older", Section.REPAIR, "clock", f"Ubuntu {UBUNTU_OLDER}",
        "An older Ubuntu with kernel 6.8, in case the newer kernel is the problem. Uses the "
        "basic display driver.",
        **_local("ubuntu-older"),
        args=f"{UBUNTU_ARGS % 'ubuntu-older'} nomodeset earlycon=efifb ignore_loglevel",
        size_mb=380, memory_gb=4, first_file="squashfs",
    ),
    System(
        "doom", Section.GAMES, "gamepad", "Doom",
        "The classic shooter with the free levels of Freedoom. Arrows to walk, Ctrl to fire, Space to open "
        "doors, Esc for the menu.",
        kind=Kind.APP, size_mb=29,
    ),
    System(
        "gameboy", Section.GAMES, "handheld", "Game Boy",
        "Three free games, and any that you add. Arrows to move, X and Z for A and B, Enter for Start, Esc to "
        "leave.",
        kind=Kind.APP, size_mb=1,
    ),
    System(
        "racing", Section.GAMES, "car", "Sundown Rally",
        "Race three rivals by the sea, through a desert at sundown and in a city at night. Left and Right steer, "
        "Up boosts, Esc leaves.",
        kind=Kind.APP, recommended=True,
    ),
    System(
        "tycoon", Section.GAMES, "cafe", "LAN Lounge",
        "Run a cyber cafe, and grow from a back room to the Grand hall within 60 days. It explains itself.",
        kind=Kind.APP, recommended=True,
    ),
)

BY_ID = {system.id: system for system in SYSTEMS}
