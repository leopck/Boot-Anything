#!/usr/bin/env python3
"""Time Boot-Anything in an x86-64 virtual PC, from the firmware's call into the EFI file.

Pass an unsigned build. Only the temporary copy gets serial markers, not the file under test.
"""

from __future__ import annotations

import argparse
import os
import selectors
import shutil
import statistics
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "linux"))
from build import Tree, add_sections, cpio  # noqa: E402

TIMEOUT_S = 180
OVMF = Path("/usr/share/OVMF/OVMF_CODE_4M.fd")
VARIABLES = Path("/usr/share/OVMF/OVMF_VARS_4M.fd")
PHASES = ("handover", "kernel", "init", "picture", "menu", "network")

# Keep the original initramfs compressed exactly as built. A second, small cpio runs first.
MEASURE = b'''#!/bin/busybox sh
/bin/busybox mount -t devtmpfs devtmpfs /dev
echo BA:init >/dev/ttyS0
/bin/busybox umount /dev
/bin/busybox mv /bin/bdmenu /bin/draw
/bin/busybox mv /observe-menu /bin/bdmenu
/bin/busybox mv /usr/share/udhcpc/default.script /dhcp
/bin/busybox mv /observe-address /usr/share/udhcpc/default.script
exec /init
'''
ADDRESS = b'''#!/bin/sh
/dhcp "$@" || exit $?
case $1 in bound|renew) echo BA:network >/dev/ttyS0 ;; esac
'''
# A completed noninteractive page, or bdmenu waiting in read(tty, ..., 1) after drawing.
# This also works on the older Wi-Fi build, whose first interactive page asks for the server.
MENU = b'''#!/bin/sh
exec 3<&0
/bin/draw "$@" <&3 &
pid=$!
while [ -r /proc/$pid/syscall ]; do
    read -r call fd buf size rest </proc/$pid/syscall || break
    if [ "$call" = 0 ] && [ "$size" = 0x1 ] && [ "$(readlink /proc/$pid/fd/$((fd)))" = /dev/tty ]; then
        echo BA:picture >/dev/ttyS0
        echo BA:menu >/dev/ttyS0
        break
    fi
    sleep 0.005
done
wait "$pid" || exit $?
echo BA:picture >/dev/ttyS0
'''


def instrument_init() -> bytes:
    tree = Tree()
    tree.add("measure", MEASURE, 0o755)
    tree.add("observe-menu", MENU, 0o755)
    tree.add("observe-address", ADDRESS, 0o755)
    return cpio(tree)


def mark_entry(image: bytearray, marker: bytes) -> dict[str, tuple[int, int, int]]:
    """Redirect the PE entry to a COM1 write in .text padding, then jump to the original entry."""
    pe, = struct.unpack_from("<I", image, 0x3C)
    count, = struct.unpack_from("<H", image, pe + 6)
    header_size, = struct.unpack_from("<H", image, pe + 20)
    entry = pe + 24 + 16
    original, = struct.unpack_from("<I", image, entry)
    sections = {}
    for index in range(count):
        header = pe + 24 + header_size + 40 * index
        name, size, address, raw_size, offset = struct.unpack_from("<8sIIII", image, header)
        sections[name.rstrip(b"\0").decode()] = (offset, size, index)
        if name.rstrip(b"\0") != b".text":
            continue
        # push rax,rdx; mov dx,0x3f8; mov al,byte; out dx,al; ...; pop rdx,rax; jmp rel32
        code = b"\x50\x52\x66\xba\xf8\x03" + b"".join(bytes((0xb0, b, 0xee)) for b in marker)
        end = address + raw_size
        code += b"\x5a\x58\xe9" + struct.pack("<i", original - end)
        start = offset + raw_size - len(code)
        if any(image[start:offset + raw_size]):
            raise ValueError("No space for a serial marker at the end of .text")
        image[start:offset + raw_size] = code
        struct.pack_into("<I", image, entry, end - len(code))
        struct.pack_into("<I", image, header + 8, max(size, raw_size))
    if ".text" not in sections:
        raise ValueError("Missing EFI .text section")
    return sections


def instrument(program: Path) -> bytes:
    image = bytearray(program.read_bytes())
    sections = mark_entry(image, b"BA:handover\n")
    # Preserve the order of the sections that linux/build.py appends to systemd's stub.
    cmd, length, index = sections[".cmdline"]
    options = image[cmd:cmd + length].replace(b"rdinit=/init", b"rdinit=/measure")
    uname, length, _ = sections[".uname"]
    version = image[uname:uname + length]
    start, length, _ = sections[".initrd"]
    archive = image[start:start + length]
    archive += bytes(-length % 4) + instrument_init()
    start, length, _ = sections[".linux"]
    kernel = image[start:start + length]
    mark_entry(kernel, b"BA:kernel\n")
    pe, = struct.unpack_from("<I", image, 0x3C)
    struct.pack_into("<H", image, pe + 6, index)
    return add_sections(image[:cmd], [
        (".cmdline", options), (".uname", version), (".initrd", archive), (".linux", kernel),
    ])


def timestamps(pc: subprocess.Popen[bytes], start: float) -> dict[str, float]:
    assert pc.stdout
    found: dict[str, float] = {}
    serial = bytearray()
    with selectors.DefaultSelector() as poll:
        poll.register(pc.stdout, selectors.EVENT_READ)
        while len(found) < len(PHASES) and poll.select(start + TIMEOUT_S - time.monotonic()):
            chunk = os.read(pc.stdout.fileno(), 4096)
            if not chunk:
                break
            serial.extend(chunk)
            now = time.monotonic()
            for phase in PHASES:
                if phase not in found and f"BA:{phase}".encode() in serial:
                    found[phase] = now
    if len(found) < len(PHASES):
        missing = ", ".join(phase for phase in PHASES if phase not in found)
        raise SystemExit(f"Missing markers: {missing}. Serial output:\n{serial.decode(errors='replace')}")
    return found


def measure(folder: Path, accel: str, code: Path, variables: Path) -> list[float]:
    shutil.copyfile(variables, folder / "vars.fd")
    command = [
        "qemu-system-x86_64", "-machine", "q35", "-accel", accel, "-cpu", "host" if accel == "kvm" else "max",
        "-smp", "2", "-m", "4096", "-display", "none", "-vga", "std", "-serial", "stdio", "-monitor", "none",
        "-drive", f"if=pflash,format=raw,readonly=on,file={code}", "-drive", "if=pflash,format=raw,file=vars.fd",
        "-drive", "file=fat:rw:disk,format=raw,if=virtio", "-netdev", "user,id=net",
        "-device", "e1000e,netdev=net,romfile=", "-no-reboot",
    ]
    start = time.monotonic()
    with subprocess.Popen(command, cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE) as pc:
        try:
            found = timestamps(pc, start)
        finally:
            pc.kill()
    return [found["handover"] - start, *(found[phase] - found["handover"] for phase in PHASES)]


def report(label: str, times: list[float]) -> None:
    print(f"{label:>8}" + "".join(f"{t:10.3f}" for t in times), flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("program", type=Path)
    parser.add_argument("--accel", choices=("kvm", "tcg"), default="kvm" if os.access("/dev/kvm", os.W_OK) else "tcg")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--code", type=Path, default=OVMF, help="OVMF executable (default: %(default)s)")
    parser.add_argument("--variables", type=Path, default=VARIABLES, help="matching OVMF variables template")
    args = parser.parse_args()
    for path in (args.program, args.code, args.variables):
        if not path.is_file():
            parser.error(f"File not found: {path}")
    if args.runs < 1:
        parser.error("--runs must be positive")
    print(f"QEMU {args.accel.upper()}, seconds after handover; 'before' includes QEMU startup, firmware and file read.")
    print(f"{'run':>8}{'before':>10}" + "".join(f"{name:>10}" for name in PHASES))
    runs = []
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        boot = folder / "disk/EFI/BOOT"
        boot.mkdir(parents=True)
        (boot / "BOOTX64.EFI").write_bytes(instrument(args.program))
        for run in range(1, args.runs + 1):
            times = measure(folder, args.accel, args.code.resolve(), args.variables)
            report(str(run), times)
            runs.append(times)
    report("median", [statistics.median(column) for column in zip(*runs)])


if __name__ == "__main__":
    main()
