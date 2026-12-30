"""Wake a computer with wake-on-LAN, through the network interface that Boot-Anything serves.

A wake-up packet ("magic packet") is six bytes 0xff and then the computer's network address sixteen
times. The sleeping network adapter looks for that pattern in any frame, so it goes out as a UDP
broadcast to port 9, which needs no administrator rights.

The broadcast must leave through the chosen interface, not the one with the default route, such as
Wi-Fi. Sending to the interface's own broadcast address (192.168.1.255 on 192.168.1.0/24) does that
through the routing table on Linux, on macOS and in Docker with host networking. The all-ones
address 255.255.255.255 would leave through the default route instead. The socket is also tied to the
interface where the system allows that without root (IP_BOUND_IF on macOS, SO_BINDTODEVICE on Linux 5.7
and later), which matters when two interfaces are on the same network.
"""

from __future__ import annotations

import logging
import platform
import re
import socket

from .network import Interface

log = logging.getLogger(__name__)

PORT = 9
"""The discard port, which every wake-on-LAN tool uses; 7 is the other common one."""
COPIES = 3
"""A packet can get lost, and nothing confirms it; three is what most tools send."""
MAC = re.compile(r"([0-9a-f]{2})[:-]([0-9a-f]{2})[:-]([0-9a-f]{2})[:-]([0-9a-f]{2})[:-]([0-9a-f]{2})[:-]([0-9a-f]{2})")
IP_BOUND_IF = getattr(socket, "IP_BOUND_IF", 25)
"""From netinet/in.h on macOS, which Python does not name."""


class WakeError(Exception):
    """A wake-up that cannot be sent. The message says what to do."""


def parse_mac(text: str) -> bytes:
    """The six bytes of a network address such as 52:54:00:12:34:56 or 52-54-00-12-34-56."""
    match = MAC.fullmatch(text.strip().lower())
    if not match:
        raise WakeError(f"{text!r} is not a network address. It looks like 52:54:00:12:34:56.")
    address = bytes(int(part, 16) for part in match.groups())
    # The lowest bit of the first byte marks group addresses, which no single adapter has.
    if address[0] & 1 or address == bytes(6):
        raise WakeError(f"{text} is a group address, not the address of one network adapter.")
    return address


def magic_packet(mac: str) -> bytes:
    return b"\xff" * 6 + parse_mac(mac) * 16


def _bind_to_interface(sock: socket.socket, interface: Interface) -> None:
    """Tie the socket to the interface, if the system lets a normal user do that."""
    try:
        if platform.system() == "Darwin":
            sock.setsockopt(socket.IPPROTO_IP, IP_BOUND_IF, socket.if_nametoindex(interface.name))
        else:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, interface.name.encode())
    except OSError as error:
        # Linux before 5.7 needs CAP_NET_RAW; the broadcast address alone still picks the interface.
        log.debug("Cannot tie the wake-up socket to %s: %s", interface.name, error)


def send_wake(mac: str, interface: Interface, port: int = PORT) -> None:
    """Send wake-up packets for `mac` out through `interface`."""
    packet = magic_packet(mac)
    broadcast = str(interface.network.broadcast_address)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            _bind_to_interface(sock, interface)
            sock.bind((interface.address, 0))
            for _ in range(COPIES):
                sock.sendto(packet, (broadcast, port))
    except OSError as error:
        raise WakeError(f"The wake-up could not be sent through {interface.label or interface.name}: "
                        f"{error.strerror or error}. Check that this server is still connected to that "
                        "network.") from error
    log.info("Sent a wake-up for %s to %s through %s", mac, broadcast, interface.name)
