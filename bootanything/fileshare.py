"""Share the Windows setup files. Windows Setup can read them only from a Windows file share.

Samba runs with its own settings, account and port, so it needs no administrator rights and stays
out of the way of any other file sharing on this server. Windows 11 can use another port than 445.
"""

from __future__ import annotations

import getpass
import logging
import os
import platform
import re
import secrets
import shutil
import socket
import string
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path

from .network import Interface

log = logging.getLogger(__name__)

PORT = 4450
ACCOUNT = "boot-anything"
STOP_TIMEOUT_S = 5
ANSWER_TIMEOUT_S = 1
SIGNED_IN = re.compile(r"Auth: \[SMB2.* status \[NT_STATUS_OK\] .*remote host \[ipv4:([\d.]+):")


class Script(string.Template):
    """A batch file with @{name} where a value belongs, because $, % and { all mean something in one."""

    delimiter = "@"


CONNECT = r"""@@echo off
title Boot-Anything
echo.
echo   Connecting to Boot-Anything. This takes a minute.
echo.
wpeinit >nul
wpeutil InitializeNetwork >nul
wpeutil WaitForNetwork >nul
set account=/user:@{account} @{password} /persistent:no /TCPPORT:@{port}
set share=Z: \\@{address}\windows %account%
set tries=0

:connect
rem The network often needs a little longer than WaitForNetwork waits.
net use %share% >nul 2>&1 && goto connected
set /a tries+=1
echo   Waiting for the network (%tries% of 20^)
if %tries% geq 20 goto failed
ping -n 4 127.0.0.1 >nul
goto connect

:failed
echo.
net use %share%
echo   This computer cannot reach Boot-Anything at @{address}.
echo   Check the cable, and that the server's firewall allows TCP port @{port}.
echo   If no address is shown below, Windows has no driver for the network adapter.
echo.
ipconfig
cmd /k

:connected
set drivers=
net use Y: \\@{address}\drivers %account% >nul 2>&1
if exist Y:\ for /r Y:\ %%D in (*.inf) do (
  echo   Loading driver %%~nxD
  drvload "%%D"
  set drivers=/InstallDrivers Y:\
)
"""

START_SETUP = r"""
echo.
echo   Starting the Windows setup.
start /wait "" Z:\setup.exe %drivers%
echo.
echo   The Windows setup has closed. Type "exit" to restart this computer.
cmd /k
"""

# Newer Windows setup images start their own setup unless this file names something else.
SHELL_SETTINGS = "[LaunchApps]\n%SYSTEMROOT%\\System32\\cmd.exe, /c %SYSTEMROOT%\\System32\\boot-anything.cmd\n"


def find_samba() -> tuple[str, str] | None:
    """Paths of Samba's smbd and pdbedit. The smbd of macOS is Apple's own and does not fit."""
    folders = os.pathsep.join(
        [os.environ.get("PATH", ""), "/usr/sbin", "/opt/homebrew/sbin", "/opt/homebrew/bin", "/usr/local/sbin"])
    name = "samba-dot-org-smbd" if platform.system() == "Darwin" else "smbd"
    server, accounts = shutil.which(name, path=folders), shutil.which("pdbedit", path=folders)
    return (server, accounts) if server and accounts else None


def _unix_user() -> str:
    """The user that reads the shared files."""
    if os.geteuid() != 0:
        return getpass.getuser()
    if os.environ.get("BOOT_ANYTHING_CONTAINER") == "1":
        return "nobody"
    return os.environ.get("SUDO_USER", "root")


class FileShare:
    """At most one running smbd, with Microsoft's setup files, drivers, and a place for short reports."""

    def __init__(self, folder: Path, windows: Path, drivers: Path, reports: Path,
                 on_connect: Callable[[str], None]) -> None:
        self._folder = folder
        self._shares = {"windows": windows, "drivers": drivers, "reports": reports}
        self._on_connect = on_connect
        self._process: subprocess.Popen[str] | None = None
        self._address = ""
        self._is_open = False

    @property
    def is_running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def check_firewall(self) -> str | None:
        """What to do if the Mac's firewall blocks Samba, or None if it does not.

        That firewall lets a connection in and then closes it at once, also one from the Mac itself.
        Samba would wait for the first message.
        """
        if platform.system() != "Darwin" or not self.is_running or self._is_open:
            return None
        try:
            with socket.create_connection((self._address, PORT), timeout=ANSWER_TIMEOUT_S) as client:
                client.recv(1)
        except socket.timeout:
            self._is_open = True
            return None
        except ConnectionRefusedError:
            return None  # It is still starting.
        except OSError:
            pass
        return ("This Mac's firewall blocks Samba, so computers cannot read the Windows files. Under System Settings, "
                "Network, Firewall, Options, set samba-dot-org-smbd to \"Allow incoming connections\". If your company "
                "manages this Mac, ask them, or run Boot-Anything on a Linux computer.")

    def _password(self) -> str:
        path = self._folder / "password"
        if not path.exists():
            self._folder.mkdir(parents=True, exist_ok=True)
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT, 0o600)
            with os.fdopen(descriptor, "w") as file:
                file.write(secrets.token_hex(12))
        return path.read_text()

    def _write_config(self, interface: Interface) -> Path:
        for name in ("private", "state", "cache", "lock", "pid", "ncalrpc"):
            (self._folder / name).mkdir(parents=True, exist_ok=True)
        users = self._folder / "users"
        users.write_text(f"{_unix_user()} = {ACCOUNT}\n")
        shares = "".join(
            f"[{name}]\npath = {path}\nread only = {'no' if name == 'reports' else 'yes'}\nfollow symlinks = no\n"
            "acl allow execute always = yes\n"
            for name, path in self._shares.items())
        self._shares["reports"].chmod(0o777)  # Samba writes there as an ordinary user.
        config = self._folder / "smb.conf"
        config.write_text(f"""[global]
server role = standalone server
interfaces = {interface.address}
bind interfaces only = yes
smb ports = {PORT}
disable netbios = yes
server min protocol = SMB3
server signing = mandatory
map to guest = never
load printers = no
disable spoolss = yes
log level = 1 auth_audit:3
username map = {users}
passdb backend = tdbsam:{self._folder}/private/passdb.tdb
private dir = {self._folder}/private
state directory = {self._folder}/state
cache directory = {self._folder}/cache
lock directory = {self._folder}/lock
pid directory = {self._folder}/pid
ncalrpc dir = {self._folder}/ncalrpc
{shares}""")
        return config

    def serve(self, interface: Interface) -> None:
        """Start sharing on this interface, unless it is shared there already."""
        if self.is_running and self._address == interface.address:
            return
        self.stop()
        programs = find_samba()
        if programs is None:
            raise FileNotFoundError("Samba is not installed on this server.")
        server, accounts = programs
        config = self._write_config(interface)
        password = self._password()
        subprocess.run(
            [accounts, "-s", str(config), "-a", "-u", _unix_user(), "-t"],
            input=f"{password}\n{password}\n", text=True, capture_output=True, check=True, timeout=30)
        # In a session of its own, because smbd stops every process in its group when it stops. It
        # also stops when its input closes, so it never outlives Boot-Anything.
        self._process = subprocess.Popen(
            [server, "-s", str(config), "--foreground", "--no-process-group", "--debug-stdout"], start_new_session=True,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
        self._address = interface.address
        self._is_open = False
        threading.Thread(target=self._read, args=(self._process,), name="smbd-log", daemon=True).start()
        log.info("Windows files: shared on port %d", PORT)

    def _read(self, process: subprocess.Popen[str]) -> None:
        assert process.stdout is not None
        for line in process.stdout:
            if match := SIGNED_IN.search(line):
                self._on_connect(match[1])

    def stop(self) -> None:
        if self._process is not None:
            self._process.terminate()
            self._process.wait(timeout=STOP_TIMEOUT_S)
            self._process = None

    def render(self, name: str, work: str = START_SETUP, **values: str) -> str | None:
        """A file that wimboot adds to the Windows setup, or None if there is no such file.

        `work` is what the script does once it is connected.
        """
        if name == "winpeshl.ini":
            return SHELL_SETTINGS.replace("\n", "\r\n")
        if name == "boot-anything.cmd":
            return Script(CONNECT + work).substitute(
                address=self._address, account=ACCOUNT, password=self._password(), port=PORT,
                **values).replace("\n", "\r\n")
        return None
