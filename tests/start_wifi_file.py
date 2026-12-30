#!/usr/bin/env python3
"""Start the one-file Linux for Wi-Fi in a virtual PC, and wait until its menu is on the screen.

    tests/start_wifi_file.py linux/out/boot-anything-wifi.efi

The virtual PC has a network cable and no Boot-Anything server. Needs qemu-system-x86_64, OVMF and Pillow.
"""

from __future__ import annotations

import argparse
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ipxe"))
from assets import PALETTE  # noqa: E402

OVMF_CODE = Path("/usr/share/OVMF/OVMF_CODE_4M.fd")
OVMF_VARIABLES = Path("/usr/share/OVMF/OVMF_VARS_4M.fd")
ACCENT = tuple(PALETTE["accent"].to_bytes(3, "big"))
"""The menu's orange, which neither the firmware nor the kernel ever draws."""
MIN_ACCENT_PIXELS = 100
TIMEOUT_S = 420
INTERVAL_S = 5


def start_pc(folder: Path, program: Path, code: Path, variables: Path) -> subprocess.Popen[bytes]:
    boot_folder = folder / "disk" / "EFI" / "BOOT"
    boot_folder.mkdir(parents=True)
    shutil.copyfile(program, boot_folder / "BOOTX64.EFI")
    shutil.copyfile(variables, folder / "variables.fd")
    return subprocess.Popen([
        "qemu-system-x86_64", "-machine", "q35", "-accel", "kvm", "-accel", "tcg", "-cpu", "max", "-smp", "2",
        "-m", "4096", "-display", "none", "-vga", "std",
        "-drive", f"if=pflash,format=raw,readonly=on,file={code}",
        "-drive", "if=pflash,format=raw,file=variables.fd",
        "-drive", "file=fat:rw:disk,format=raw,if=virtio",
        "-netdev", "user,id=network", "-device", "e1000e,netdev=network,romfile=",
        "-monitor", "unix:monitor,server,nowait",
    ], cwd=folder)


def count_accent_pixels(folder: Path) -> int:
    """How much of the menu's orange is on the screen of the PC."""
    picture = folder / "screen.ppm"
    with socket.socket(socket.AF_UNIX) as monitor:
        monitor.connect(str(folder / "monitor"))
        monitor.sendall(f"screendump {picture}\n".encode())
        time.sleep(1)
    with Image.open(picture) as screen:
        return sum(count for count, colour in screen.convert("RGB").getcolors(1 << 24) if colour == ACCENT)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("program", type=Path)
    parser.add_argument("--code", type=Path, default=OVMF_CODE, help="OVMF's program (default: %(default)s)")
    parser.add_argument("--variables", type=Path, default=OVMF_VARIABLES, help="OVMF's empty settings")
    parser.add_argument("--picture", type=Path, help="keep the last picture of the screen here, as PNG")
    arguments = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="bd", dir="/tmp") as name:  # The path of a socket must be short.
        folder = Path(name)
        pc = start_pc(folder, arguments.program.resolve(), arguments.code.resolve(), arguments.variables.resolve())
        started = time.monotonic()
        try:
            while time.monotonic() - started < TIMEOUT_S:
                time.sleep(INTERVAL_S)
                if pc.poll() is not None:
                    print("The virtual PC stopped.", file=sys.stderr)
                    return 1
                is_shown = count_accent_pixels(folder) >= MIN_ACCENT_PIXELS
                if arguments.picture:
                    Image.open(folder / "screen.ppm").save(arguments.picture)
                if is_shown:
                    print(f"The menu appeared after {time.monotonic() - started:.0f} seconds.")
                    return 0
            print(f"No menu on the screen after {TIMEOUT_S} seconds.", file=sys.stderr)
            return 1
        finally:
            pc.kill()
            pc.wait()


if __name__ == "__main__":
    sys.exit(main())
