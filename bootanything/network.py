"""Find the network interfaces that Boot-Anything can serve, on Linux and macOS."""

from __future__ import annotations

import http.client
import ipaddress
import json
import platform
import re
import subprocess
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

WEB_TIMEOUT_S = 1
# Interfaces that lead to containers, virtual machines or VPNs, never to a computer on a cable.
VIRTUAL_PREFIXES = (
    "lo", "docker", "veth", "br-", "virbr", "vmnet", "vnic", "tun", "tap", "utun", "wg",
    "tailscale", "zt", "awdl", "llw", "gif", "stf", "anpi", "cni", "flannel",
)
# What a container sees when it is not on the host's network (Docker bridge, Docker Desktop).
CONTAINER_NETWORKS = tuple(map(ipaddress.ip_network, ("172.16.0.0/12", "192.168.65.0/24")))


@dataclass(frozen=True)
class Interface:
    """An interface with an IPv4 address."""

    name: str
    label: str
    address: str
    netmask: str
    router: str | None

    @property
    def network(self) -> ipaddress.IPv4Network:
        return ipaddress.ip_network(f"{self.address}/{self.netmask}", strict=False)

    def looks_like_container_network(self) -> bool:
        return any(self.network.subnet_of(other) for other in CONTAINER_NETWORKS)


def _output(*command: str) -> str:
    """Output of a command, or nothing if it is missing or fails."""
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=10, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def is_virtual(name: str) -> bool:
    return name.startswith(VIRTUAL_PREFIXES)


# Linux


def parse_linux(addresses: str, routes: str) -> list[Interface]:
    """Combine the JSON of `ip -j -4 address` and `ip -j -4 route show default`."""
    routers = {}
    for route in sorted(json.loads(routes or "[]"), key=lambda r: r.get("metric", 0), reverse=True):
        if "gateway" in route:
            routers[route["dev"]] = route["gateway"]
    found = []
    for link in json.loads(addresses or "[]"):
        name = link.get("ifname", "")
        ipv4 = [a for a in link.get("addr_info", []) if a.get("family") == "inet"]
        if not ipv4 or is_virtual(name) or "POINTOPOINT" in link.get("flags", []):
            continue
        network = ipaddress.ip_network(f"0.0.0.0/{ipv4[0]['prefixlen']}")
        found.append(Interface(name, name, ipv4[0]["local"], str(network.netmask), routers.get(name)))
    return found


def _linux_interfaces() -> list[Interface]:
    found = parse_linux(
        _output("ip", "-j", "-4", "address", "show", "up"),
        _output("ip", "-j", "-4", "route", "show", "default"),
    )
    return [
        Interface(i.name, "Wi-Fi" if Path("/sys/class/net", i.name, "wireless").exists() else "Ethernet",
                  i.address, i.netmask, i.router)
        for i in found
    ]


# macOS


def parse_ifconfig(text: str) -> list[tuple[str, str, str]]:
    """Name, address and netmask of each usable interface in the output of `ifconfig`."""
    found = []
    for block in re.split(r"\n(?=\S)", text):
        name = block.split(":", 1)[0]
        ipv4 = re.search(r"\n\s+inet (\S+) netmask 0x([0-9a-f]{8})", block)
        if ipv4 and not is_virtual(name) and "POINTOPOINT" not in block and "status: inactive" not in block:
            found.append((name, ipv4[1], str(ipaddress.ip_address(int(ipv4[2], 16)))))
    return found


def _macos_interfaces() -> list[Interface]:
    ports = dict(
        (device, port) for port, device in
        re.findall(r"Hardware Port: (.+)\nDevice: (\S+)", _output("networksetup", "-listallhardwareports"))
    )
    found = []
    for name, address, netmask in parse_ifconfig(_output("ifconfig", "-a")):
        gateway = re.search(r"gateway: (\S+)", _output("route", "-n", "get", "-ifscope", name, "default"))
        found.append(Interface(name, ports.get(name, name), address, netmask, gateway[1] if gateway else None))
    return found


# Both


def list_interfaces() -> list[Interface]:
    """Usable interfaces, those with a router first."""
    found = _macos_interfaces() if platform.system() == "Darwin" else _linux_interfaces()
    return sorted(found, key=lambda i: i.router is None)


def find_interface(name: str) -> Interface | None:
    return next((i for i in list_interfaces() if i.name == name), None)


def find_reply_interface(interface: Interface) -> str | None:
    """The interface that replies to this network really leave by; a VPN can redirect them."""
    neighbour = interface.router or str(next(interface.network.hosts()))
    if neighbour == interface.address:
        return interface.name
    if platform.system() == "Darwin":
        match = re.search(r"interface: (\S+)", _output("route", "-n", "get", neighbour))
        return match[1] if match else None
    routes = json.loads(_output("ip", "-j", "route", "get", neighbour) or "[]")
    return routes[0].get("dev") if routes else None


def web_server_answers(interface: Interface, port: int) -> bool:
    """Ask Boot-Anything through its LAN address, without using a proxy."""
    try:
        with closing(http.client.HTTPConnection(interface.address, port, timeout=WEB_TIMEOUT_S)) as connection:
            connection.request("GET", "/health")
            with connection.getresponse() as response:
                return response.status == 200 and response.read(4) == b"ok\n"
    except (OSError, http.client.HTTPException):
        return False


def parse_mac(text: str) -> str | None:
    """The first hardware address in the output of `ip neigh` or `arp`, written the usual way."""
    match = re.search(r"\b[0-9a-f]{1,2}(?::[0-9a-f]{1,2}){5}\b", text.lower())
    return ":".join(part.zfill(2) for part in match[0].split(":")) if match else None


def is_computer_at(mac: str, address: str) -> bool:
    """Whether the computer with this hardware address uses this IP address, as far as this server saw.

    The server's own addresses pass, because a virtual machine on the server borrows one of them.
    """
    if platform.system() == "Darwin":
        neighbour = _output("arp", "-n", address)
        own = {address for _, address, _ in parse_ifconfig(_output("ifconfig", "-a"))}
    else:
        neighbour = _output("ip", "neigh", "show", address)
        own = {interface.address for interface in list_interfaces()}
    # QEMU's user networking makes a virtual machine on the server talk from the loopback address.
    return address in own or ipaddress.ip_address(address).is_loopback or parse_mac(neighbour) == mac
