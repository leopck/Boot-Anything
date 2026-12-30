"""Start Boot-Anything: python3 -m bootanything"""

from __future__ import annotations

import argparse
import logging
import os
import resource
import signal
import socket
import sys
import threading
import webbrowser
from pathlib import Path

from . import __version__
from .app import IN_CONTAINER, BootAnything
from .network import list_interfaces
from .server import Server

DEFAULT_PORT = 8080
MANY_FILES = (1 << 16, 10240)


def _parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="boot-anything", description="Start computers from your network.")
    parser.add_argument("--data", type=Path, default=os.environ.get("BOOT_ANYTHING_DATA", "data"),
                        help="folder for settings and downloaded systems (default: %(default)s)")
    parser.add_argument("--port", type=int, default=int(os.environ.get("BOOT_ANYTHING_PORT", DEFAULT_PORT)),
                        help="port of the website and the boot files (default: %(default)s)")
    parser.add_argument("--no-browser", action="store_true", help="do not open the website")
    parser.add_argument("--verbose", action="store_true", help="log every request")
    parser.add_argument("--version", action="version", version=__version__)
    return parser.parse_args()


def is_port_taken(port: int, addresses: list[str]) -> bool:
    """Something already answers on this port.

    macOS lets a second server start on a port that another one uses for a single address, and then
    computers would silently reach the other one.
    """
    for address in addresses:
        try:
            socket.create_connection((address, port), timeout=1).close()
            return True
        except OSError:
            continue
    return False


def allow_many_files() -> None:
    """Every computer on a network disk needs about 25 open files, and macOS allows only 256 by default."""
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    for wanted in MANY_FILES:
        try:
            resource.setrlimit(resource.RLIMIT_NOFILE, (max(soft, min(hard, wanted)), hard))
            return
        except (ValueError, OSError):
            continue  # macOS has a lower limit of its own that it does not report.


def main() -> int:
    arguments = _parse_arguments()
    logging.basicConfig(
        level=logging.DEBUG if arguments.verbose else logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    allow_many_files()
    addresses = [interface.address for interface in list_interfaces()]
    if is_port_taken(arguments.port, ["127.0.0.1", *addresses]):
        print(f"Another program already uses port {arguments.port}. Stop it, or choose another port with --port.",
              file=sys.stderr)
        return 1
    bootanything = BootAnything(arguments.data.resolve(), arguments.port)
    try:
        server = Server(bootanything)
    except OSError as error:
        print(f"Port {arguments.port} cannot be used: {error.strerror}. Choose another one with --port.", file=sys.stderr)
        return 1

    stopped = threading.Event()
    for number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(number, lambda *_: stopped.set())
    threading.Thread(target=server.serve_forever, name="web", daemon=True).start()

    print("\nOpen this link to set up Boot-Anything. Keep it private, because it gives full control:\n", flush=True)
    for address in addresses or ["localhost"]:
        print(f"  http://{address}:{arguments.port}/?key={bootanything.key}", flush=True)
    print("\nPress Ctrl-C to stop.\n", flush=True)
    if not arguments.no_browser and not IN_CONTAINER and sys.stdout.isatty():
        webbrowser.open(f"http://localhost:{arguments.port}/?key={bootanything.key}")

    bootanything.watch(stopped)
    server.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
