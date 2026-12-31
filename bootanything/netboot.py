"""Run dnsmasq, which tells computers on the network where to find the boot files.

dnsmasq answers as a DHCP *proxy*: the router keeps handing out addresses, and dnsmasq only adds
the name of the boot file. It also serves the first boot files over TFTP.
"""

from __future__ import annotations

import logging
import os
import shutil
import signal
import subprocess
import sys
import threading
from collections import deque
from collections.abc import Callable
from pathlib import Path

from .network import Interface

log = logging.getLogger(__name__)

UEFI_FILE = "snponly.efi"
STOP_TIMEOUT_S = 5
LOG_LINES = 300
KNOWN_ERRORS = {
    "Address already in use": "Another program on this server already uses the network boot ports (UDP 67, 69 or "
    "4011). Stop the other DHCP, TFTP or PXE server and try again.",
    "Permission denied": "Network boot needs administrator rights on this server.",
    "a password is required": "Network boot needs administrator rights. Start Boot-Anything from a terminal, so that "
    "it can ask for your password.",
}


def find_dnsmasq() -> str | None:
    """dnsmasq's path. Its folder is often missing from an ordinary user's PATH."""
    folders = os.pathsep.join([os.environ.get("PATH", ""), "/usr/sbin", "/opt/homebrew/sbin", "/usr/local/sbin"])
    return shutil.which("dnsmasq", path=folders)


def render_config(interface: Interface, tftp_folder: Path, pid_file: Path, uefi_file: str) -> str:
    """`uefi_file` is the first file for UEFI computers, below the TFTP folder."""
    # The first iPXE to run identifies itself with option 175, and then only needs the script.
    return f"""port=0
interface={interface.name}
bind-interfaces
dhcp-range={interface.address},proxy,{interface.netmask}
log-dhcp
enable-tftp
tftp-root={tftp_folder}
pid-file={pid_file}
dhcp-match=set:ipxe,175
pxe-service=tag:!ipxe,x86PC,"Boot-Anything",undionly.kpxe
pxe-service=tag:!ipxe,x86-64_EFI,"Boot-Anything",{uefi_file}
pxe-service=tag:!ipxe,BC_EFI,"Boot-Anything",{uefi_file}
pxe-service=tag:ipxe,x86PC,"Boot-Anything",autoexec.ipxe
pxe-service=tag:ipxe,x86-64_EFI,"Boot-Anything",autoexec.ipxe
pxe-service=tag:ipxe,BC_EFI,"Boot-Anything",autoexec.ipxe
"""


class Dnsmasq:
    """At most one running dnsmasq."""

    def __init__(self, folder: Path, tftp_folder: Path, on_line: Callable[[str], None]) -> None:
        self._config = folder / "dnsmasq.conf"
        self._pid_file = folder / "dnsmasq.pid"
        self._tftp_folder = tftp_folder
        self._on_line = on_line
        self._process: subprocess.Popen[str] | None = None
        self._stopping = False
        self.lines: deque[str] = deque(maxlen=LOG_LINES)

    @property
    def is_running(self) -> bool:
        """dnsmasq has started; with sudo, that is after the password."""
        return self._process is not None and self._process.poll() is None and self._pid_file.exists()

    @property
    def is_waiting(self) -> bool:
        """The process exists, but dnsmasq has not started yet."""
        return self._process is not None and self._process.poll() is None and not self._pid_file.exists()

    def check_failure(self) -> str | None:
        """Why dnsmasq stopped by itself, or None if it did not."""
        if self._process is None or self._stopping or self._process.poll() in (None, 0):
            return None
        output = "\n".join(self.lines)
        for text, explanation in KNOWN_ERRORS.items():
            if text in output:
                return explanation
        return f"dnsmasq stopped: {self.lines[-1] if self.lines else 'no details'}"

    def start(self, interface: Interface, uefi_file: str = UEFI_FILE) -> None:
        self.stop()
        self.lines.clear()
        program = find_dnsmasq()
        if program is None:
            raise FileNotFoundError(
                "Install dnsmasq to answer PCs automatically, or choose “PCs open a web address” in Settings.")
        self._pid_file.unlink(missing_ok=True)
        self._config.write_text(render_config(interface, self._tftp_folder, self._pid_file, uefi_file))
        command = [program, "--keep-in-foreground", "--log-facility=-", f"--conf-file={self._config}"]
        if os.geteuid() == 0:
            # Only the container's folders are sure to be readable by an unprivileged user.
            command.append("--user=nobody" if os.environ.get("BOOT_ANYTHING_CONTAINER") == "1" else "--user=root")
        else:
            # As this user after start-up, so that it can read these files and be stopped again.
            command.append(f"--user={os.environ.get('USER') or os.getuid()}")
            command = ["sudo", *([] if sys.stdin.isatty() else ["-n"]), *command]
        self._stopping = False
        self._process = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
        threading.Thread(target=self._read, args=(self._process,), name="dnsmasq-log", daemon=True).start()

    def _read(self, process: subprocess.Popen[str]) -> None:
        assert process.stdout is not None
        for line in process.stdout:
            self.lines.append(line.rstrip())
            self._on_line(line)
        if process.wait() and not self._stopping:
            log.error("dnsmasq stopped: %s", self.lines[-1] if self.lines else f"exit code {process.returncode}")

    def stop(self) -> None:
        process = self._process
        if process is None:
            return
        self._stopping = True
        if process.poll() is None:
            if self._pid_file.exists():
                # sudo started it, but it runs as this user; signal dnsmasq itself.
                os.kill(int(self._pid_file.read_text()), signal.SIGTERM)
            else:
                process.terminate()
            process.wait(timeout=STOP_TIMEOUT_S)
        self._process = None
        self._pid_file.unlink(missing_ok=True)
