"""Secure Boot: the iPXE that ipxe.org signs, the systems that start with Secure Boot on, and a
signing key of this server for Boot-Anything's own boot files.

A Secure Boot signature covers one exact file, so Boot-Anything's patched iPXE can never carry the
iPXE project's signature. With Secure Boot on, computers therefore start like this:

    firmware -> snponly-shim.efi   iPXE's shim, signed by Microsoft
             -> snponly.efi        iPXE as ipxe.org builds it, signed by the iPXE Secure Boot CA
             -> autoexec.ipxe      written by `render_signed_autoexec`

The script hands over to Boot-Anything's own iPXE where the computer allows it: always when Secure Boot
is off, and with Secure Boot on when the computer trusts this server's key (`boot-anything.efi`, signed
by `sign_image`). Everywhere else the signed iPXE shows the same menu as plain text.

Everything in the folder `SIGNED_FOLDER` is public, like every other boot file. The private key
stays in the key folder, which only this server reads.
"""

from __future__ import annotations

import enum
import hashlib
import io
import json
import logging
import os
import shutil
import socket
import struct
import subprocess
import tarfile
import tempfile
import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from .catalog import BY_ID, FEDORA, UBUNTU_LTS, Kind, System
from .downloads import TIMEOUT_S, UBUNTU_IMAGES, USER_AGENT, DownloadError, RemoteFile, fetch, find_checksum

log = logging.getLogger(__name__)

SIGNED_FOLDER = "signed"
"""Inside the TFTP folder, and also served over HTTP as /boot/signed/."""
SIGNED_SHIM = f"{SIGNED_FOLDER}/snponly-shim.efi"
"""The boot file for UEFI computers. iPXE's shim loads snponly.efi from the same folder."""
OWN_IPXE = "boot-anything.efi"
"""Boot-Anything's own iPXE, signed with this server's key."""
OWN_SHIM = "boot-anything-shim.efi"
"""A copy of iPXE's shim that loads boot-anything.efi, for computers that trust the key through MOK."""
CHAINED_SCRIPT = "chained.ipxe"
CERTIFICATE = "boot-anything.cer"
"""This server's certificate, to enroll on a computer once. It is public."""
PRIVATE_KEY = "boot-anything-key.pem"

IPXE_RELEASE = "https://github.com/ipxe/ipxe/releases/download/v2.0.0"
SHIM_RELEASE = "https://github.com/ipxe/shim/releases/download/ipxe-16.1"
DEBIAN_INSTALLER = "https://deb.debian.org/debian/dists/stable/main/installer-amd64/current/images"
UBUNTU_BOOTLOADERS = f"{UBUNTU_IMAGES}/streams/v1/com.ubuntu.maas:stable:1:bootloader-download.json"
UBUNTU_SHIM_PRODUCT = "com.ubuntu.maas.stable:1:grub-efi-signed:uefi:amd64"
KEY_DAYS = 7300
"""Firmware does not check expiry dates, so a long life only saves renewing the key."""
COMMAND_TIMEOUT_S = 60


class SecureBootError(Exception):
    """Something about Secure Boot that cannot be done, explained for the person at the website."""


# The files that ipxe.org publishes


@dataclass(frozen=True)
class SignedFile:
    """A signed file from another project, kept in the signed folder under `name`."""

    name: str
    remote: RemoteFile
    signer: str
    licence: str
    member: str = ""
    """A path inside `remote` when it is a tar archive."""
    checksum: str = ""
    """The SHA-256 of `member`, recorded when Boot-Anything took this version."""


IPXE_ARCHIVE = RemoteFile(
    f"{IPXE_RELEASE}/ipxeboot.tar.gz", "01a526d4cc791fc30362259c609d6c506cc64a7bdff51b9a5eb788354e17eee1")
OFFICIAL_FILES = (
    # The shim of the archive carries only Microsoft's 2011 signature; this one has 2011 and 2023.
    SignedFile("snponly-shim.efi", RemoteFile(
        f"{SHIM_RELEASE}/ipxe-shimx64.efi", "5eecca2780bd49c900565e124516a1bd666ec5e012825f34991b6ba1ef2fa6cf"),
        "Microsoft UEFI CA 2011 and Microsoft UEFI CA 2023", "BSD-2-Clause (shim 16.1)"),
    SignedFile("snponly.efi", IPXE_ARCHIVE, "iPXE Secure Boot CA", "GPL-2.0-or-later (iPXE 2.0.0)",
               member="ipxeboot/x86_64-sb/snponly.efi",
               checksum="b1e67c3e4a1e8708ddfd0079ad4505e3a02245acb55ee9a95437ab3c507be82a"),
    # MokManager, which the shim starts to enroll a key. It must sit next to the shim.
    SignedFile("mmx64.efi", RemoteFile(
        f"{SHIM_RELEASE}/mmx64.efi", "ccb0c430608f453398c8f97004a97aadbafeade952740822bee616fff2aa9b7f"),
        "iPXE Secure Boot CA", "BSD-2-Clause (shim 16.1)"),
)


def _read_text(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
        return response.read().decode("utf-8", "replace")


def _ubuntu_shim() -> SignedFile:
    """Ubuntu's shim from the same image service as Boot-Anything's Ubuntu. It starts Canonical's kernels."""
    product = json.loads(_read_text(UBUNTU_BOOTLOADERS))["products"][UBUNTU_SHIM_PRODUCT]
    item = product["versions"][max(product["versions"])]["items"]["shim-signed"]
    return SignedFile("ubuntu-shimx64.efi", RemoteFile(f"{UBUNTU_IMAGES}/{item['path']}", item["sha256"]),
                      "Microsoft UEFI CA 2011", f"BSD-2-Clause (Ubuntu shim-signed {item['src_version']})",
                      member="bootx64.efi")


def _debian_shim() -> SignedFile:
    """Debian's shim. It starts Debian's kernels, which Debian, GParted and Clonezilla use."""
    name = "netboot/debian-installer/amd64/bootnetx64.efi"
    checksum = find_checksum(_read_text(f"{DEBIAN_INSTALLER}/SHA256SUMS"), "bootnetx64.efi")
    return SignedFile("debian-shimx64.efi", RemoteFile(f"{DEBIAN_INSTALLER}/{name}", checksum),
                      "Microsoft UEFI CA 2011", "BSD-2-Clause (Debian shim-signed)")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        while chunk := file.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def _install(signed: SignedFile, folder: Path, cache: Path) -> None:
    """Put one signed file in `folder`, downloading it into `cache` first if needed."""
    download = cache / signed.remote.name
    fetch(signed.remote, download, lambda _: None)
    target = folder / signed.name
    partial = folder / f".{signed.name}.new"
    if signed.member:
        with tarfile.open(download) as archive:
            source = archive.extractfile(signed.member)
            if source is None:
                raise DownloadError(f"{signed.member} is missing from {signed.remote.name}.")
            with source, partial.open("wb") as file:
                shutil.copyfileobj(source, file)
        if signed.checksum and _sha256(partial) != signed.checksum:
            partial.unlink()
            raise DownloadError(f"{signed.name} in {signed.remote.name} is not the file Boot-Anything expects.")
    else:
        shutil.copyfile(download, partial)
    # Replace in one step, so that a computer that is booting never reads half a file.
    partial.replace(target)


def fetch_signed_files(folder: Path, cache: Path) -> None:
    """Download iPXE's signed files and the distributions' shims into `folder`, checked.

    Files that are already there with the right content are kept. Raises DownloadError.
    """
    folder.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)
    for signed in (*OFFICIAL_FILES, _ubuntu_shim(), _debian_shim()):
        log.info("Secure Boot: checking %s", signed.name)
        _install(signed, folder, cache)


def has_signed_files(folder: Path) -> bool:
    """The signed chain can start computers: the shim and iPXE are both in `folder`."""
    return all((folder / signed.name).is_file() for signed in OFFICIAL_FILES)


# Which systems start with Secure Boot on


class Support(enum.Enum):
    SIGNED = "signed"
    """Signed through Microsoft's own keys; starts as it is."""
    SHIM = "shim"
    """Its kernel is signed by its distribution, whose shim the menu loads first."""
    ENROLL = "enroll"
    """Signed by its own project, which Microsoft has not signed yet. Its certificate must be enrolled."""
    OWN_KEY = "own_key"
    """Boot-Anything's own program: starts where the computer trusts this server's key, signed with it."""
    UNSIGNED = "unsigned"
    """Secure Boot has to be turned off."""


@dataclass(frozen=True)
class SecureBootStart:
    support: Support
    shim: str = ""
    """iPXE's address of the shim to start the kernel through, for `Support.SHIM`."""
    note: str = ""
    """What the website says about it."""


UBUNTU_SHIM = f"${{base}}/{SIGNED_FOLDER}/ubuntu-shimx64.efi"
DEBIAN_SHIM = f"${{base}}/{SIGNED_FOLDER}/debian-shimx64.efi"
INSTALLER_SHIMS = {
    "ubuntu-install": "https://releases.ubuntu.com/{ubuntu}/netboot/amd64/bootx64.efi",
    "debian-install": f"{DEBIAN_INSTALLER}/netboot/debian-installer/amd64/bootnetx64.efi",
    "fedora-install": "https://dl.fedoraproject.org/pub/fedora/linux/releases/{fedora}/Everything/x86_64/os/EFI/BOOT/BOOTX64.EFI",
    "opensuse-install": "https://download.opensuse.org/tumbleweed/repo/oss/EFI/BOOT/bootx64.efi",
}
TURN_OFF = "Not signed. Turn Secure Boot off to start it."
LINUX_STARTS = {
    "ubuntu": SecureBootStart(Support.SHIM, UBUNTU_SHIM),
    "ubuntu-older": SecureBootStart(Support.SHIM, UBUNTU_SHIM),
    "debian-live": SecureBootStart(Support.SHIM, DEBIAN_SHIM),
    "gparted": SecureBootStart(Support.SHIM, DEBIAN_SHIM),
    "clonezilla": SecureBootStart(Support.SHIM, DEBIAN_SHIM),
}
KIND_STARTS = {
    Kind.WINDOWS: SecureBootStart(Support.SIGNED),
    Kind.MEMTEST: SecureBootStart(
        Support.ENROLL, note="Signed by the Memtest86+ project, which Microsoft has not signed yet. Enroll its "
        "certificate from memtest.org on the computer, or turn Secure Boot off."),
    Kind.NETBOOT_XYZ: SecureBootStart(Support.UNSIGNED, note="netboot.xyz is not signed. Turn Secure Boot off to "
                                      "start it."),
    Kind.APP: SecureBootStart(
        Support.OWN_KEY, note="With Secure Boot on, it starts only on computers that trust this server's key. "
        "Otherwise, turn Secure Boot off."),
}


def secure_boot_start(system: System) -> SecureBootStart:
    """How `system` starts on a computer with Secure Boot on, from its kind and, for Linux, its id."""
    if system.kind is not Kind.LINUX:
        return KIND_STARTS[system.kind]
    if system.id in LINUX_STARTS:
        return LINUX_STARTS[system.id]
    if system.id in INSTALLER_SHIMS:
        return SecureBootStart(Support.SHIM, INSTALLER_SHIMS[system.id].format(ubuntu=UBUNTU_LTS, fedora=FEDORA))
    return SecureBootStart(Support.UNSIGNED, note=TURN_OFF)


def secure_boot_starts() -> dict[str, SecureBootStart]:
    """`secure_boot_start` for every system in the catalog."""
    return {system_id: secure_boot_start(system) for system_id, system in BY_ID.items()}


# The scripts of the signed chain


def render_signed_autoexec(base: str, has_own_ipxe: bool) -> str:
    """The script that the signed iPXE runs first. It lives in the signed folder.

    With Secure Boot off, it starts Boot-Anything's own iPXE from the TFTP folder. With Secure Boot on,
    it tries boot-anything.efi, which starts where the computer trusts this server's key. The firmware
    refuses it everywhere else, and the signed iPXE shows the menu itself.
    """
    own = "chain boot-anything.efi && exit 1 || goto plain" if has_own_ipxe else "goto plain"
    return f"""#!ipxe
isset ${{netX/ip}} || dhcp || goto failed
set base {base}
# menu.ipxe draws the plain menu when this is set: this iPXE can show pictures, but not Boot-Anything's menu.
set signed 1
imgfetch --name autoexec.ipxe {CHAINED_SCRIPT} || goto plain
iseq ${{efi/SecureBoot}} 01 || goto graphical
{own}
:graphical
chain /snponly.efi && exit 1 || goto plain
:plain
imgfree
chain --autofree ${{base}}/from/${{netX/mac:hexhyp}}/menu.ipxe && exit 1 || goto failed
:failed
echo Could not load the menu from {base}
shell
"""


def render_chained_autoexec(base: str) -> str:
    """The first script of Boot-Anything's own iPXE when the signed iPXE started it.

    The signed iPXE offers it as autoexec.ipxe. It returns success when the menu ends, so that the
    signed iPXE ends too and the firmware moves on to its next boot device.
    """
    return f"""#!ipxe
set base {base}
chain --autofree ${{base}}/from/${{netX/mac:hexhyp}}/menu.ipxe && exit 0 || goto failed
:failed
echo Could not load the menu from {base}
shell
"""


# A signing key of this server


@dataclass(frozen=True)
class SigningKey:
    private_key: Path
    certificate: Path
    """DER, the form firmware setup screens and MokManager read."""


def _openssl(*arguments: str, data: bytes = b"") -> bytes:
    program = shutil.which("openssl")
    if program is None:
        raise SecureBootError("openssl is not installed on this server, and signing needs it.")
    result = subprocess.run([program, *arguments], input=data, capture_output=True, timeout=COMMAND_TIMEOUT_S)
    if result.returncode != 0:
        raise SecureBootError(f"openssl failed: {result.stderr.decode(errors='replace').strip()}")
    return result.stdout


KEY_CONFIG = """[req]
distinguished_name = name
x509_extensions = signing
prompt = no
[name]
CN = {name}
[signing]
basicConstraints = critical, CA:FALSE
keyUsage = critical, digitalSignature
extendedKeyUsage = codeSigning
subjectKeyIdentifier = hash
"""


def find_key(folder: Path) -> SigningKey | None:
    key = SigningKey(folder / PRIVATE_KEY, folder / CERTIFICATE)
    return key if key.private_key.is_file() and key.certificate.is_file() else None


def create_key(folder: Path, name: str = "") -> SigningKey:
    """Make this server's signing key, once. Only this server's user can read the private key.

    Raises SecureBootError if there is a key already: computers that trust it would stop trusting a
    new one.
    """
    if find_key(folder):
        raise SecureBootError("This server has a signing key already.")
    folder.mkdir(parents=True, exist_ok=True)
    os.chmod(folder, 0o700)
    key = SigningKey(folder / PRIVATE_KEY, folder / CERTIFICATE)
    subject = (name or f"Boot-Anything on {socket.gethostname()}")[:64].replace("/", "-")
    with tempfile.TemporaryDirectory() as temporary:
        config = Path(temporary) / "key.cnf"
        config.write_text(KEY_CONFIG.format(name=subject))
        pem = Path(temporary) / "certificate.pem"
        # The key is written to a file that only this user may open, before it holds anything.
        descriptor = os.open(key.private_key, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        os.close(descriptor)
        # RSA 2048, because some firmware cannot check longer keys.
        _openssl("req", "-new", "-x509", "-newkey", "rsa:2048", "-nodes", "-sha256", "-days", str(KEY_DAYS),
                 "-config", str(config), "-keyout", str(key.private_key), "-out", str(pem))
        _openssl("x509", "-in", str(pem), "-outform", "DER", "-out", str(key.certificate))
    return key


# Authenticode: the signature format of UEFI programs. Only `openssl dgst -sign` touches the key.

SHA256 = "2.16.840.1.101.3.4.2.1"
RSA = "1.2.840.113549.1.1.1"
SIGNED_DATA = "1.2.840.113549.1.7.2"
CONTENT_TYPE = "1.2.840.113549.1.9.3"
MESSAGE_DIGEST = "1.2.840.113549.1.9.4"
SPC_INDIRECT_DATA = "1.3.6.1.4.1.311.2.1.4"
SPC_PE_IMAGE_DATA = "1.3.6.1.4.1.311.2.1.15"
SPC_SP_OPUS_INFO = "1.3.6.1.4.1.311.2.1.12"
OBSOLETE = "<<<Obsolete>>>"
SECURITY_DIRECTORY = 4
CERTIFICATE_REVISION = 0x0200
PKCS_SIGNED_DATA = 0x0002


def _der(tag: int, content: bytes) -> bytes:
    size = len(content)
    if size < 0x80:
        return bytes([tag, size]) + content
    length = size.to_bytes((size.bit_length() + 7) // 8, "big")
    return bytes([tag, 0x80 | len(length)]) + length + content


def _sequence(*parts: bytes) -> bytes:
    return _der(0x30, b"".join(parts))


def _set(*parts: bytes) -> bytes:
    # DER sorts the members of a SET OF by their encoding; verifiers encode them again to check.
    return _der(0x31, b"".join(sorted(parts)))


def _oid(dotted: str) -> bytes:
    numbers = [int(number) for number in dotted.split(".")]
    body = bytes([40 * numbers[0] + numbers[1]])
    for number in numbers[2:]:
        chunk = [number & 0x7F]
        while number := number >> 7:
            chunk.append(0x80 | (number & 0x7F))
        body += bytes(reversed(chunk))
    return _der(0x06, body)


def _algorithm(dotted: str) -> bytes:
    return _sequence(_oid(dotted), b"\x05\x00")


def der_elements(data: bytes) -> Iterator[tuple[int, bytes, bytes]]:
    """Each DER element in `data`: its tag, its whole encoding and its content."""
    offset = 0
    while offset < len(data):
        tag, size, start = data[offset], data[offset + 1], offset + 2
        if size & 0x80:
            count = size & 0x7F
            size, start = int.from_bytes(data[start:start + count], "big"), start + count
        yield tag, data[offset:start + size], data[start:start + size]
        offset = start + size


def _issuer_and_serial(certificate: bytes) -> bytes:
    """IssuerAndSerialNumber of an X.509 certificate in DER."""
    (_, _, body), = der_elements(certificate)
    _, _, tbs = next(der_elements(body))
    fields = [element for _, element, _ in der_elements(tbs)]
    if fields[0][0] == 0xA0:  # The optional version comes first.
        fields = fields[1:]
    serial, issuer = fields[0], fields[2]
    return _sequence(issuer, serial)


@dataclass(frozen=True)
class _PeLayout:
    checksum_at: int
    security_entry_at: int
    headers_size: int
    sections: tuple[tuple[int, int], ...]
    """File offset and size of each section's data, in file order."""
    signature_at: int
    signature_size: int


def _pe_layout(image: bytes) -> _PeLayout:
    if image[:2] != b"MZ" or len(image) < 0x40:
        raise SecureBootError("This file is not a UEFI program.")
    pe = struct.unpack_from("<I", image, 0x3C)[0]
    if image[pe:pe + 4] != b"PE\0\0":
        raise SecureBootError("This file is not a UEFI program.")
    count, optional_size = struct.unpack_from("<H", image, pe + 6)[0], struct.unpack_from("<H", image, pe + 20)[0]
    optional = pe + 24
    magic = struct.unpack_from("<H", image, optional)[0]
    directories = optional + (96 if magic == 0x10B else 112)
    security_entry_at = directories + 8 * SECURITY_DIRECTORY
    signature_at, signature_size = struct.unpack_from("<II", image, security_entry_at)
    sections = []
    for index in range(count):
        size, offset = struct.unpack_from("<II", image, optional + optional_size + 40 * index + 16)
        if size:
            sections.append((offset, size))
    return _PeLayout(optional + 64, security_entry_at, struct.unpack_from("<I", image, optional + 60)[0],
                     tuple(sorted(sections)), signature_at, signature_size)


def authenticode_digest(image: bytes) -> bytes:
    """The SHA-256 that an Authenticode signature of `image` covers, as UEFI firmware computes it."""
    layout = _pe_layout(image)
    end = layout.signature_at if layout.signature_size else len(image)
    position = layout.headers_size
    for offset, size in layout.sections:
        if offset != position:
            raise SecureBootError("This UEFI program has gaps between its parts, and Boot-Anything cannot sign it.")
        position += size
    digest = hashlib.sha256()
    digest.update(image[:layout.checksum_at])
    digest.update(image[layout.checksum_at + 4:layout.security_entry_at])
    digest.update(image[layout.security_entry_at + 8:end])
    return digest.digest()


def _unsigned(image: bytes) -> bytes:
    """`image` without signatures, padded to the 8 bytes that a signature table starts on."""
    layout = _pe_layout(image)
    if layout.signature_size:
        if layout.signature_at + layout.signature_size != len(image):
            raise SecureBootError("This UEFI program has data after its signatures, and Boot-Anything cannot sign it.")
        image = image[:layout.signature_at]
    image = bytearray(image + b"\0" * (-len(image) % 8))
    struct.pack_into("<II", image, layout.security_entry_at, 0, 0)
    return bytes(image)


def _indirect_data(digest: bytes) -> bytes:
    """SpcIndirectDataContent: which hash of the program the signature covers."""
    obsolete = _der(0x80, OBSOLETE.encode("utf-16-be"))
    image_data = _sequence(b"\x03\x01\x00", _der(0xA0, _der(0xA2, obsolete)))
    return _sequence(
        _sequence(_oid(SPC_PE_IMAGE_DATA), image_data),
        _sequence(_algorithm(SHA256), _der(0x04, digest)),
    )


def _signed_data(content: bytes, certificate: bytes, private_key: Path) -> bytes:
    """A PKCS #7 SignedData of an Authenticode `content`, signed with `private_key`."""
    # The signed hash covers the content without its own tag and length.
    _, _, inner = next(der_elements(content))
    attributes = [
        _sequence(_oid(CONTENT_TYPE), _set(_oid(SPC_INDIRECT_DATA))),
        _sequence(_oid(SPC_SP_OPUS_INFO), _set(_sequence())),
        _sequence(_oid(MESSAGE_DIGEST), _set(_der(0x04, hashlib.sha256(inner).digest()))),
    ]
    signed_attributes = _set(*attributes)
    signature = _openssl("dgst", "-sha256", "-sign", str(private_key), data=signed_attributes)
    signer = _sequence(
        b"\x02\x01\x01",
        _issuer_and_serial(certificate),
        _algorithm(SHA256),
        b"\xa0" + signed_attributes[1:],  # The same SET, tagged [0] IMPLICIT.
        _algorithm(RSA),
        _der(0x04, signature),
    )
    signed_data = _sequence(
        b"\x02\x01\x01",
        _set(_algorithm(SHA256)),
        _sequence(_oid(SPC_INDIRECT_DATA), _der(0xA0, content)),
        _der(0xA0, certificate),
        _set(signer),
    )
    return _sequence(_oid(SIGNED_DATA), _der(0xA0, signed_data))


def sign_image(image: bytes, key: SigningKey) -> bytes:
    """`image`, a UEFI program, signed with `key` in place of any signature it had."""
    unsigned = _unsigned(image)
    pkcs7 = _signed_data(_indirect_data(authenticode_digest(unsigned)), key.certificate.read_bytes(),
                         key.private_key)
    entry = struct.pack("<IHH", 8 + len(pkcs7), CERTIFICATE_REVISION, PKCS_SIGNED_DATA) + pkcs7
    entry += b"\0" * (-len(entry) % 8)
    signed = bytearray(unsigned + entry)
    struct.pack_into("<II", signed, _pe_layout(unsigned).security_entry_at, len(unsigned), len(entry))
    return bytes(signed)


def sign_file(source: Path, target: Path, key: SigningKey) -> None:
    """Write `source` signed with `key` to `target`, replacing it in one step."""
    partial = target.with_name(f".{target.name}.new")
    partial.write_bytes(sign_image(source.read_bytes(), key))
    partial.replace(target)


def install_own_ipxe(snponly: Path, folder: Path, key: SigningKey) -> None:
    """Put Boot-Anything's own iPXE, signed with `key`, and a shim that loads it into the signed folder."""
    sign_file(snponly, folder / OWN_IPXE, key)
    shutil.copyfile(folder / OFFICIAL_FILES[0].name, folder / f".{OWN_SHIM}.new")
    (folder / f".{OWN_SHIM}.new").replace(folder / OWN_SHIM)
    shutil.copyfile(key.certificate, folder / CERTIFICATE)


def describe_signatures(image: bytes) -> list[bytes]:
    """The PKCS #7 signatures in `image`, in DER, for checking with `openssl pkcs7`."""
    layout = _pe_layout(image)
    table = io.BytesIO(image[layout.signature_at:layout.signature_at + layout.signature_size])
    signatures = []
    while header := table.read(8):
        length, _, kind = struct.unpack("<IHH", header)
        body = table.read(length - 8)
        table.read(-length % 8)
        if kind == PKCS_SIGNED_DATA:
            signatures.append(body)
    return signatures
