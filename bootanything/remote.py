"""Links that let a computer anywhere open Boot-Anything's menu over HTTPS.

The files under /boot/ are open to the whole local network and contain the Ubuntu password and the
Windows share password, so they must never reach the internet. Instead, each place or stick gets
its own link with a long random token, and Boot-Anything answers under it with only what a computer
elsewhere needs:

    https://ADDRESS/remote/TOKEN/boot/ipxe.efi, .../autoexec.ipxe   for firmware with HTTPS Boot
    https://ADDRESS/remote/TOKEN/boot/menu.png
    https://ADDRESS/remote/TOKEN/boot/from/MAC/menu.ipxe           without Windows and network disks
    https://ADDRESS/remote/TOKEN/boot/from/MAC/report, .../started  for the dashboard
    https://ADDRESS/remote/TOKEN/boot/from/MAC/seed/NAME            Ubuntu's settings
    https://ADDRESS/remote/TOKEN/boot/from/MAC/systems/ID/FILE      only systems in REMOTE_SYSTEMS

Removing a link refuses its token at once. Boot-Anything itself speaks plain HTTP; a proxy with a public
certificate, such as Tailscale Funnel or Caddy, adds TLS and forwards /remote/ and nothing else.
Requests that came through such a proxy for anything else are refused as well, see is_forwarded().
"""

from __future__ import annotations

import hmac
import json
import os
import re
import secrets
import ssl
import threading
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from . import media
from .catalog import BY_ID
from .settings import START_FROM_DISK, Settings

PREFIX = "/remote/"
TOKEN_BYTES = 32
MAX_LINKS = 50
MAX_NAME_LENGTH = 40
REMOTE_SYSTEMS = frozenset({"memtest", "ubuntu"})
"""Stored systems that have been started over HTTPS from a link, kernel to login. Systems that come
from the internet anyway, such as the installers, are offered as well. The other stored systems load
the rest of themselves with their own tools in their initrd; each one joins this set once somebody has
seen it start over HTTPS."""
CA_BUNDLE_SYSTEMS = frozenset({"ubuntu"})
"""Systems whose initrd has no certificate authorities of its own; they get this server's list."""
CA_BUNDLE_PATH = "etc/ssl/certs/ca-certificates.crt"
"""Where Ubuntu's curl, which loads the system in its initrd, looks for certificate authorities."""
CA_BUNDLE_FALLBACKS = ("/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt", "/etc/ssl/cert.pem")
FORWARDING_HEADERS = ("Forwarded", "X-Forwarded-For", "X-Real-IP", "CF-Connecting-IP", "Tailscale-Funnel-Request")
"""Headers that proxies add. Tailscale, Caddy, Cloudflare and nginx each add at least one."""
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
MAC = r"[0-9a-f]{2}(?:-[0-9a-f]{2}){5}"
_ALLOWED = (
    re.compile(r"/boot/(?:menu\.png|pictures/[a-z0-9-]+\.png|ipxe\.efi|autoexec\.ipxe)"),
    re.compile(rf"/boot/from/{MAC}/(?:menu\.ipxe|report|started)"),
    re.compile(rf"/boot/from/{MAC}/seed/[a-z-]+"),
    re.compile(rf"/boot/from/{MAC}/systems/(?P<system>[a-z0-9-]+)/[^/][^?#]*"),
)


class RemoteError(ValueError):
    """A change to the links that cannot be made, explained for the person at the website."""


@dataclass(frozen=True)
class RemoteLink:
    id: str
    """Names the link on the website and in its API; never the token."""
    name: str
    token: str
    created: str
    """ISO date."""

    def base(self, address: str) -> str:
        """The base URL of the boot files behind this link, for media.Servers."""
        return f"{address}{PREFIX}{self.token}/boot"


@dataclass(frozen=True)
class RemoteRequest:
    """A request that came in under a valid link."""

    link: RemoteLink
    boot_path: str
    """The path that a computer on the local network would ask for, such as /boot/from/MAC/menu.ipxe."""

    @property
    def system_id(self) -> str | None:
        match = _ALLOWED[-1].fullmatch(self.boot_path)
        return match["system"] if match else None


def check_address(value: object) -> str:
    """The public address of this server, such as https://boot-anything.example.ts.net, checked."""
    text = value.strip().rstrip("/") if isinstance(value, str) else ""
    parts = urlsplit(text)
    if parts.scheme != "https" or not parts.hostname or parts.path or parts.query or parts.username:
        raise RemoteError("Enter the address that starts with https:// and that your TLS proxy gives you, "
                          "such as https://boot-anything.example.ts.net.")
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+(:[0-9]{1,5})?", text):
        raise RemoteError("Use only letters, digits, dots and dashes in the address.")
    return text


class RemoteLinks:
    """The public address and the links, kept in one JSON file that only its owner may read."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()
        self.address: str | None = None
        self._links: tuple[RemoteLink, ...] = ()
        if path.exists():
            saved = json.loads(path.read_text())
            self.address = saved.get("address")
            self._links = tuple(RemoteLink(**link) for link in saved.get("links", []))

    def list(self) -> tuple[RemoteLink, ...]:
        return self._links

    def get(self, link_id: str) -> RemoteLink:
        for link in self._links:
            if link.id == link_id:
                return link
        raise RemoteError("This link does not exist any more.")

    def set_address(self, value: object) -> None:
        with self._lock:
            self.address = check_address(value) if value else None
            self._save()

    def create(self, name: object) -> RemoteLink:
        text = " ".join(name.split()) if isinstance(name, str) else ""
        if not text or len(text) > MAX_NAME_LENGTH or not all(" " <= c <= "~" for c in text):
            raise RemoteError(f"Name the place or the stick in up to {MAX_NAME_LENGTH} plain letters and digits.")
        with self._lock:
            if len(self._links) >= MAX_LINKS:
                raise RemoteError(f"Remove a link first; Boot-Anything keeps at most {MAX_LINKS}.")
            link = RemoteLink(id=secrets.token_hex(4), name=text, token=secrets.token_urlsafe(TOKEN_BYTES),
                              created=date.today().isoformat())
            self._links += (link,)
            self._save()
        return link

    def remove(self, link_id: str) -> None:
        """Take a link back. Computers that use it are refused from the next request on."""
        with self._lock:
            link = self.get(link_id)
            self._links = tuple(other for other in self._links if other is not link)
            self._save()

    def find(self, token: str) -> RemoteLink | None:
        """The link with this token. Compares with every link in constant time, so that timing gives nothing away."""
        found = None
        for link in self._links:
            if hmac.compare_digest(link.token.encode(), token.encode()):
                found = link
        return found

    def open(self, path: str) -> RemoteRequest | None:
        """The request behind a /remote/TOKEN/boot/... path, or None for an unknown token or a file that
        computers elsewhere may not have."""
        if not path.startswith(PREFIX):
            return None
        token, _, rest = path[len(PREFIX):].partition("/")
        boot_path = f"/{rest}"
        if not TOKEN.fullmatch(token) or ".." in rest.split("/"):
            return None
        link = self.find(token)
        if link is None or not any(pattern.fullmatch(boot_path) for pattern in _ALLOWED):
            return None
        request = RemoteRequest(link, boot_path)
        system_id = request.system_id
        if system_id is not None and system_id not in REMOTE_SYSTEMS:
            return None
        return request

    def render_autoexec(self, link: RemoteLink) -> str | None:
        """The script that iPXE looks for next to itself after firmware started it over HTTPS from
        this link. None while there is no public address."""
        if self.address is None:
            return None
        return media.render_autoexec(media.Servers((link.base(self.address),)), link.name)

    def _save(self) -> None:
        """Replace the file in one step. The tokens are secrets, so only its owner may read it."""
        new = self._path.with_suffix(".new")
        descriptor = os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w") as file:
            json.dump({"address": self.address, "links": [asdict(link) for link in self._links]}, file, indent=2)
        new.replace(self._path)


def redact(text: str) -> str:
    """`text` without the tokens of links, for logs."""
    return re.sub(rf"{PREFIX}[A-Za-z0-9_-]+", f"{PREFIX}…", text)


def is_forwarded(headers: Mapping[str, str]) -> bool:
    """The request came through a proxy, and so maybe from the internet."""
    return any(headers.get(name) is not None for name in FORWARDING_HEADERS)


def client_address(headers: Mapping[str, str], peer: str) -> str:
    """The computer's own address as the proxy saw it, for the dashboard only: a client can fake it."""
    forwarded = headers.get("X-Forwarded-For") or headers.get("CF-Connecting-IP")
    return forwarded.split(",")[0].strip() if forwarded else peer


def limit_settings(settings: Settings) -> Settings:
    """The settings for the menu that computers elsewhere get: no systems that need this network, no
    games, and no systems of your own, whose files are often on this network too."""
    systems = tuple(
        system_id for system_id in settings.systems
        if system_id in REMOTE_SYSTEMS or not (BY_ID[system_id].is_downloaded or BY_ID[system_id].is_bundled))
    autostart = settings.autostart if settings.autostart in (*systems, START_FROM_DISK) else None
    return replace(settings, systems=systems, autostart=autostart, custom=())


# Certificate authorities for systems that load over HTTPS


def find_ca_bundle() -> Path:
    """The certificate authorities that this server trusts, as one PEM file.

    SSL_CERT_FILE chooses another file, for example one that adds a private certificate authority.
    """
    paths = ssl.get_default_verify_paths()
    for candidate in (paths.cafile, paths.openssl_cafile, *CA_BUNDLE_FALLBACKS):
        if candidate and Path(candidate).is_file():
            return Path(candidate)
    raise FileNotFoundError("This server has no list of certificate authorities. Install the ca-certificates "
                            "package, or set SSL_CERT_FILE to such a list.")


def cpio_file(path: str, content: bytes) -> bytes:
    """A cpio archive in the "newc" format that Linux unpacks into its initramfs, with one file and
    the folders above it."""
    parts, number = [], 0

    def add(name: str, mode: int, data: bytes) -> None:
        nonlocal number
        number += 1
        header = "070701" + "".join(f"{value:08x}" for value in (
            number, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(name) + 1, 0))
        parts.append(_pad4(header.encode() + name.encode() + b"\0") + _pad4(data))

    folders = path.split("/")[:-1]
    for depth in range(1, len(folders) + 1):
        add("/".join(folders[:depth]), 0o040755, b"")
    add(path, 0o100644, content)
    add("TRAILER!!!", 0, b"")
    return b"".join(parts)


def _pad4(data: bytes) -> bytes:
    return data + bytes(-len(data) % 4)


def initrd_suffix(system_id: str, file_name: str, file_size: int, ca_bundle: bytes) -> bytes:
    """What to send after a system's file. Linux unpacks archives that follow each other in one initrd,
    so the certificate authorities can follow the system's own initrd; they must start on a 4-byte
    boundary."""
    if system_id not in CA_BUNDLE_SYSTEMS or file_name != "initrd":
        return b""
    return bytes(-file_size % 4) + cpio_file(CA_BUNDLE_PATH, ca_bundle)
