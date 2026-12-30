#!/usr/bin/env python3
"""Time Boot-Anything in an x86-64 virtual PC, from the firmware's call into the EFI file.

Pass an unsigned build. Only the temporary copy gets serial markers, not the file under test.
With --browser, the virtual PC starts the browser from that browser.img, which must be the one the
build pins, and the last phase ends when Firefox has drawn its first window.
"""

from __future__ import annotations

import argparse
import os
import selectors
import shutil
import socket
import statistics
import struct
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "linux"))
from build import Tree, add_sections, cpio  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bootanything.media import write_image  # noqa: E402

TIMEOUT_S = 600
OVMF = Path("/usr/share/OVMF/OVMF_CODE_4M.fd")
VARIABLES = Path("/usr/share/OVMF/OVMF_VARS_4M.fd")
PHASES = ("handover", "kernel", "init", "picture", "menu", "network")
BROWSER_PHASE = "browser"
BROWSER_SETTINGS = b"start = browser\npage = about:blank\n"
PROFILE_OPTIONS = b" initcall_debug log_buf_len=4M printk.time=1"
PROFILE_END = b"BA:profile-end"
LOGS_S = 5
FAILURE_PICTURE = "measure_start-failure.png"


@dataclass(frozen=True)
class Guest:
    code: Path
    variables: Path
    accel: str
    nic: str
    options: bytes
    browser: Path | None
    """browser.img, to time the browser too."""

    @property
    def phases(self) -> tuple[str, ...]:
        return (*PHASES, BROWSER_PHASE) if self.browser else PHASES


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
# When a phase is missing, measure_start.py sends "logs" on the serial line, and this prints the
# logs of Boot-Anything Linux and of the browser.
LOGS = b'''( while read -r line < /dev/ttyS0; do
    [ "$line" = logs ] && tail -n 80 /run/*.log /run/browser/system/tmp/browser.log > /dev/ttyS0 2>&1
done ) </dev/null >/dev/null 2>&1 &
'''
# /sbin/start-browser in browser.img logs this line when Firefox has drawn its first window.
BROWSER = b'''( while ! grep -qs "browser window shown" /run/browser/system/tmp/browser.log; do
    sleep 0.05
done; echo BA:browser >/dev/ttyS0 ) </dev/null >/dev/null 2>&1 &
'''
# Both start with the first address, from the DHCP script: processes started before /init do not last.
HOOKS = b'''case $1 in bound) [ -e /run/measure-hooks ] || { touch /run/measure-hooks; %s} ;; esac
'''
ADDRESS = b'''#!/bin/sh
/dhcp "$@" || exit $?
case $1 in bound|renew) echo BA:network >/dev/ttyS0 ;; esac
'''
PROFILE = b'''case $1 in
deconfig) echo "DHCP start: $(cat /proc/uptime)" >/dev/ttyS0 ;;
bound)
    {
        echo "DHCP bound: $(cat /proc/uptime)"
        dmesg -s 4194304 | awk '
            /initcall .* returned .* after / { if ($(NF-1) >= 1000) print; next }
            /initrd|rootfs|Run .* as init|i8042|e1000|eth0|Link is Up|Freeing unused|smp:|tsc:|usbcore/ {print}'
        echo BA:profile-end
    } >/dev/ttyS0
    ;;
esac
'''
# A completed noninteractive page, or bdmenu waiting for a key after drawing (x86-64
# read(tty, ..., 1), or poll while the new home menu also watches for the stick).
# This also works on the older Wi-Fi build, whose first interactive page asks for the server.
MENU = b'''#!/bin/sh
exec 3<&0
/bin/draw "$@" <&3 &
pid=$!
while [ -r /proc/$pid/syscall ]; do
    read -r call fd buf size rest </proc/$pid/syscall || break
    if [ "$call" = 7 ] || { [ "$call" = 0 ] && [ "$size" = 0x1 ] &&
        [ "$(readlink /proc/$pid/fd/$((fd)))" = /dev/tty ]; }; then
        echo BA:picture >/dev/ttyS0
        echo BA:menu >/dev/ttyS0
        break
    fi
    sleep 0.005
done
wait "$pid" || exit $?
echo BA:picture >/dev/ttyS0
'''


def instrument_init(options: bytes, browser: bool) -> bytes:
    tree = Tree()
    tree.add("measure", MEASURE, 0o755)
    tree.add("observe-menu", MENU, 0o755)
    hooks = HOOKS % (LOGS + (BROWSER if browser else b""))
    tree.add("observe-address", ADDRESS + hooks + (PROFILE if options else b""), 0o755)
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


def instrument(program: Path, extra: bytes, browser: bool) -> bytes:
    image = bytearray(program.read_bytes())
    sections = mark_entry(image, b"BA:handover\n")
    # Preserve the order of the sections that linux/build.py appends to systemd's stub.
    cmd, length, index = sections[".cmdline"]
    options = image[cmd:cmd + length].replace(b"rdinit=/init", b"rdinit=/measure" + extra)
    uname, length, _ = sections[".uname"]
    version = image[uname:uname + length]
    start, length, _ = sections[".initrd"]
    archive = image[start:start + length]
    archive += bytes(-length % 4) + instrument_init(extra, browser)
    start, length, _ = sections[".linux"]
    kernel = image[start:start + length]
    mark_entry(kernel, b"BA:kernel\n")
    pe, = struct.unpack_from("<I", image, 0x3C)
    struct.pack_into("<H", image, pe + 6, index)
    return add_sections(image[:cmd], [
        (".cmdline", options), (".uname", version), (".initrd", archive), (".linux", kernel),
    ])


def guest_logs(pc: subprocess.Popen[bytes]) -> str:
    """The logs of Boot-Anything Linux and of the browser, asked for on the serial line."""
    assert pc.stdin and pc.stdout
    pc.stdin.write(b"logs\n")
    pc.stdin.flush()
    logs = bytearray()
    deadline = time.monotonic() + LOGS_S
    with selectors.DefaultSelector() as poll:
        poll.register(pc.stdout, selectors.EVENT_READ)
        while poll.select(deadline - time.monotonic()):
            chunk = os.read(pc.stdout.fileno(), 4096)
            if not chunk:
                break
            logs.extend(chunk)
    return logs.decode(errors="replace")


def describe_failure(pc: subprocess.Popen[bytes], folder: Path) -> str:
    """The guest's logs, and where the last picture of its screen is."""
    logs = guest_logs(pc)
    picture = Path.cwd() / FAILURE_PICTURE
    with socket.socket(socket.AF_UNIX) as monitor:
        monitor.connect(str(folder / "monitor"))
        monitor.sendall(f"screendump {picture} -f png\n".encode())
        time.sleep(2)
    return f"Logs:\n{logs}\nThe last screen is in {picture}."


def timestamps(pc: subprocess.Popen[bytes], start: float, options: bytes, phases: tuple[str, ...],
               folder: Path) -> dict[str, float]:
    assert pc.stdout
    found: dict[str, float] = {}
    serial = bytearray()
    with selectors.DefaultSelector() as poll:
        poll.register(pc.stdout, selectors.EVENT_READ)
        while poll.select(start + TIMEOUT_S - time.monotonic()):
            chunk = os.read(pc.stdout.fileno(), 4096)
            if not chunk:
                break
            serial.extend(chunk)
            now = time.monotonic()
            for phase in phases:
                if phase not in found and f"BA:{phase}".encode() in serial:
                    found[phase] = now
            if len(found) == len(phases) and (not options or PROFILE_END in serial):
                break
    if len(found) < len(phases):
        missing = ", ".join(phase for phase in phases if phase not in found)
        raise SystemExit(f"Missing markers: {missing}. Serial output:\n{serial.decode(errors='replace')}\n"
                         f"{describe_failure(pc, folder)}")
    if options:
        if PROFILE_END not in serial:
            raise SystemExit("The kernel profile did not finish.")
        print(serial[serial.index(b"DHCP start:"):serial.index(PROFILE_END)].decode(errors="replace"))
    return found


def measure(folder: Path, guest: Guest) -> list[float]:
    shutil.copyfile(guest.variables, folder / "vars.fd")
    command = [
        "qemu-system-x86_64", "-machine", "q35", "-accel", guest.accel, "-cpu", "host" if guest.accel == "kvm" else "max",
        "-smp", "2", "-m", "4096", "-display", "none", "-vga", "std", "-serial", "stdio", "-monitor", "unix:monitor,server,nowait",
        "-drive", f"if=pflash,format=raw,readonly=on,file={guest.code}", "-drive", "if=pflash,format=raw,file=vars.fd",
        "-drive", "file=stick.img,format=raw,if=virtio" if guest.browser else "file=fat:rw:disk,format=raw,if=virtio",
        "-netdev", "user,id=net",
        "-device", f"{guest.nic},netdev=net,romfile=", "-no-reboot",
    ]
    start = time.monotonic()
    with subprocess.Popen(command, cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as pc:
        try:
            found = timestamps(pc, start, guest.options, guest.phases, folder)
            if guest.browser:
                # The browser's own times, by uptime, are in its log.
                print(guest_logs(pc), file=sys.stderr)
        finally:
            pc.kill()
    return [found["handover"] - start, *(found[phase] - found["handover"] for phase in guest.phases)]


def report(label: str, times: list[float]) -> None:
    print(f"{label:>8}" + "".join(f"{t:10.3f}" for t in times), flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("program", type=Path)
    parser.add_argument("--accel", choices=("kvm", "tcg"), default="kvm" if os.access("/dev/kvm", os.W_OK) else "tcg")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--nic", choices=("e1000e", "virtio-net-pci"), default="e1000e")
    parser.add_argument("--profile", action="store_true", help="also report kernel init calls taking at least 1 ms")
    parser.add_argument("--code", type=Path, default=OVMF, help="OVMF executable (default: %(default)s)")
    parser.add_argument("--variables", type=Path, default=VARIABLES, help="matching OVMF variables template")
    parser.add_argument("--browser", type=Path, help="also time the browser, started from this browser.img")
    args = parser.parse_args()
    for path in (args.program, args.code, args.variables, *([args.browser] if args.browser else [])):
        if not path.is_file():
            parser.error(f"File not found: {path}")
    if args.runs < 1:
        parser.error("--runs must be positive")
    guest = Guest(args.code.resolve(), args.variables, args.accel, args.nic, PROFILE_OPTIONS if args.profile else b"",
                  args.browser)
    print(f"QEMU {args.accel.upper()}, {args.nic}, seconds after handover; 'before' includes QEMU, firmware and file read.")
    print(f"{'run':>8}{'before':>10}" + "".join(f"{name:>10}" for name in guest.phases))
    runs = []
    with tempfile.TemporaryDirectory(prefix="ba", dir="/tmp") as name:  # The path of a socket must be short.
        folder = Path(name)
        boot = folder / "disk/EFI/BOOT"
        boot.mkdir(parents=True)
        program = instrument(args.program, guest.options, guest.browser is not None)
        (boot / "BOOTX64.EFI").write_bytes(program)
        if guest.browser:
            # Too large for QEMU's folder disk: a real stick image, made once.
            with (folder / "stick.img").open("wb") as stick:
                write_image(stick, {"EFI/BOOT/BOOTX64.EFI": program, "EFI/BOOT/browser.img": guest.browser,
                                    "EFI/BOOT/boot-anything-linux.txt": BROWSER_SETTINGS})
        for run in range(1, args.runs + 1):
            times = measure(folder, guest)
            report(str(run), times)
            runs.append(times)
    report("median", [statistics.median(column) for column in zip(*runs)])


if __name__ == "__main__":
    main()
