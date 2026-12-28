"""Download systems from their own projects, and check them against the published checksums."""

from __future__ import annotations

import enum
import hashlib
import json
import logging
import re
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .catalog import BY_ID, UBUNTU_LTS, UBUNTU_OLDER

log = logging.getLogger(__name__)

CHUNK_BYTES = 1 << 20
TIMEOUT_S = 60
ATTEMPTS = 4
PARALLEL_DOWNLOADS = 3
"""More than one, because a single slow site would otherwise hold up every other system."""
USER_AGENT = "BootDeck (+https://github.com/leopck/bootdeck)"
VERSION_FILE = "version.txt"
UBUNTU_IMAGES = "https://images.maas.io/ephemeral-v3/stable"
ALPINE_RELEASES = "https://dl-cdn.alpinelinux.org/alpine/latest-stable/releases/x86_64"


class DownloadError(Exception):
    """A download that cannot be used, explained for the person at the website."""


class Cancelled(Exception):
    pass


@dataclass(frozen=True)
class RemoteFile:
    url: str
    checksum: str
    """Hexadecimal SHA-256 or SHA-512."""

    @property
    def name(self) -> str:
        return self.url.rsplit("/", 1)[1]


@dataclass(frozen=True)
class Release:
    """The current version of a system, and where its files are.

    `files` maps a file kept on this server to a path inside `archive`, or, without an archive,
    to a file to download as it is.
    """

    version: str
    files: dict[str, str | RemoteFile]
    archive: RemoteFile | None = None


def _open(url: str, headers: dict[str, str] | None = None):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    return urllib.request.urlopen(request, timeout=TIMEOUT_S)


def _read(url: str) -> str:
    with _open(url) as response:
        return response.read().decode("utf-8", "replace")


# Checksum lists


def find_checksum(checksums: str, name: str) -> str:
    """The checksum of a file in a list of `CHECKSUM  [*]PATH` lines."""
    for match in re.finditer(r"\b([0-9a-f]{64,128}) +\*?([^\s<]+)", checksums):
        if match[2].rsplit("/", 1)[-1] == name:
            return match[1]
    raise DownloadError(f"The project publishes no checksum for {name}.")


def find_name(pattern: str, text: str) -> str:
    match = re.search(pattern, text)
    if not match:
        raise DownloadError("The project's download page has changed. Update BootDeck and try again.")
    return match[0]


def _version_in(name: str) -> str:
    match = re.search(r"\d[\d.-]*\d", name)
    return match[0] if match else name


# Where each system comes from


def _ubuntu(release: str) -> Release:
    products = json.loads(_read(f"{UBUNTU_IMAGES}/streams/v1/com.ubuntu.maas:stable:v3:download.json"))["products"]
    versions = products[f"com.ubuntu.maas.stable:v3:boot:{release}:amd64:ga-{release}"]["versions"]
    version = max(versions)
    items = versions[version]["items"]
    return Release(version, {
        name: RemoteFile(f"{UBUNTU_IMAGES}/{items[item]['path']}", items[item]["sha256"])
        for name, item in (("vmlinuz", "boot-kernel"), ("initrd", "boot-initrd"), ("squashfs", "squashfs"))
    })


LIVE_FILES = {
    "vmlinuz": "live/vmlinuz", "initrd": "live/initrd.img", "filesystem.squashfs": "live/filesystem.squashfs",
}


def _debian_live() -> Release:
    site = "https://cdimage.debian.org/debian-cd/current-live/amd64/iso-hybrid"
    checksums = _read(f"{site}/SHA512SUMS")
    iso = find_name(r"debian-live-[\d.]+-amd64-xfce\.iso", checksums)
    return Release(_version_in(iso), dict(LIVE_FILES), RemoteFile(f"{site}/{iso}", find_checksum(checksums, iso)))


def _gparted() -> Release:
    checksums = _read("https://gparted.org/gparted-live/stable/CHECKSUMS.TXT")
    iso = find_name(r"gparted-live-[\d.-]+-amd64\.iso", checksums)
    return Release(_version_in(iso), dict(LIVE_FILES),
                   RemoteFile(f"https://downloads.sourceforge.net/gparted/{iso}", find_checksum(checksums, iso)))


def _clonezilla() -> Release:
    checksums = _read("https://clonezilla.org/downloads/stable/checksums-contents.php")
    iso = find_name(r"clonezilla-live-[\d.-]+-amd64\.iso", checksums)
    # The Clonezilla project's own server; SourceForge can be extremely slow.
    return Release(_version_in(iso), dict(LIVE_FILES),
                   RemoteFile(f"https://free.nchc.org.tw/clonezilla-live/stable/{iso}", find_checksum(checksums, iso)))


def _systemrescue() -> Release:
    url = find_name(r"https://[^\"]*/systemrescue-[\d.]+-amd64\.iso", _read("https://www.system-rescue.org/Download/"))
    iso = url.rsplit("/", 1)[1]
    version = _version_in(iso.replace("-amd64", ""))
    checksums = _read(f"https://www.system-rescue.org/releases/{version}/{iso}.sha512")
    root = "sysresccd"
    # Its initrd looks for the system under this fixed path.
    return Release(version, {
        "vmlinuz": f"{root}/boot/x86_64/vmlinuz",
        "initrd": f"{root}/boot/x86_64/sysresccd.img",
        f"{root}/x86_64/airootfs.sfs": f"{root}/x86_64/airootfs.sfs",
        f"{root}/x86_64/airootfs.sha512": f"{root}/x86_64/airootfs.sha512",
    }, RemoteFile(url, find_checksum(checksums, iso)))


def _arch() -> Release:
    checksums = _read("https://archlinux.org/iso/latest/sha256sums.txt")
    iso = find_name(r"archlinux-[\d.]+-x86_64\.iso", checksums)
    # Its initrd looks for the system under this fixed path.
    return Release(_version_in(iso.replace("-x86_64", "")), {
        "vmlinuz": "arch/boot/x86_64/vmlinuz-linux",
        "initrd": "arch/boot/x86_64/initramfs-linux.img",
        "arch/x86_64/airootfs.sfs": "arch/x86_64/airootfs.sfs",
        "arch/x86_64/airootfs.sfs.cms.sig": "arch/x86_64/airootfs.sfs.cms.sig",
    }, RemoteFile(f"https://geo.mirror.pkgbuild.com/iso/latest/{iso}", find_checksum(checksums, iso)))


def _alpine() -> Release:
    archive = find_name(r"alpine-netboot-[\d.]+-x86_64\.tar\.gz", _read(f"{ALPINE_RELEASES}/latest-releases.yaml"))
    checksums = _read(f"{ALPINE_RELEASES}/{archive}.sha256")
    return Release(_version_in(archive.replace("-x86_64", "")), {
        "vmlinuz": "boot/vmlinuz-lts", "initrd": "boot/initramfs-lts", "modloop": "boot/modloop-lts",
    }, RemoteFile(f"{ALPINE_RELEASES}/{archive}", find_checksum(checksums, archive)))


def _memtest() -> Release:
    site = "https://www.memtest.org"
    path = find_name(r"/download/v[\d.]+/mt86plus_[\d.]+\.binaries\.zip", _read(f"{site}/"))
    folder, archive = path.rsplit("/", 1)
    return Release(_version_in(archive.replace("mt86plus", "")), {"memtest86plus": "x86_64"},
                   RemoteFile(f"{site}{path}", find_checksum(_read(f"{site}{folder}/sha256sum.txt"), archive)))


RELEASES: dict[str, Callable[[], Release]] = {
    "ubuntu": lambda: _ubuntu(UBUNTU_LTS),
    "ubuntu-older": lambda: _ubuntu(UBUNTU_OLDER),
    "debian-live": _debian_live,
    "alpine": _alpine,
    "arch": _arch,
    "memtest": _memtest,
    "systemrescue": _systemrescue,
    "gparted": _gparted,
    "clonezilla": _clonezilla,
}


# Fetching and unpacking


def _hash_file(path: Path, checksum: str) -> str:
    digest = hashlib.sha512() if len(checksum) == 128 else hashlib.sha256()
    with path.open("rb") as file:
        while chunk := file.read(CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(remote: RemoteFile, target: Path, on_bytes: Callable[[int], None]) -> None:
    """Download a file, continuing after interruptions, and check it.

    `on_bytes` learns how many bytes of this file are here; it may raise to stop the download.
    """
    for attempt in range(1, ATTEMPTS + 1):
        have = target.stat().st_size if target.exists() else 0
        try:
            with _open(remote.url, {"Range": f"bytes={have}-"} if have else None) as response:
                if have and response.status != 206:
                    have = 0
                length = response.headers.get("Content-Length")
                expected = have + int(length) if length else None
                with target.open("ab" if have else "wb") as file:
                    while chunk := response.read(CHUNK_BYTES):
                        file.write(chunk)
                        have += len(chunk)
                        on_bytes(have)
                if expected and have < expected:
                    raise OSError("the connection closed early")
            break
        except urllib.error.HTTPError as error:
            if error.code == 416:  # Nothing is left to download.
                break
            if error.code < 500 or attempt == ATTEMPTS:
                raise DownloadError(f"The server answered {error.code} for {remote.name}.") from error
        except OSError as error:
            if attempt == ATTEMPTS:
                raise DownloadError(f"The connection for {remote.name} failed: {error}") from error
        log.info("%s: connection lost, trying again", remote.name)
    if _hash_file(target, remote.checksum) != remote.checksum:
        target.unlink()
        raise DownloadError(f"{remote.name} does not match its published checksum, so it was deleted. Try again.")


def _unpack_with_tar(archive: Path, files: dict[str, str], folder: Path) -> None:
    """Copy files out of an ISO or tar archive. Only libarchive's tar reads ISO images."""
    tar = shutil.which("bsdtar") or "/usr/bin/tar"
    for name, source in files.items():
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("wb") as file:
            result = subprocess.run([tar, "-xOf", str(archive), source], stdout=file, stderr=subprocess.PIPE)
        if result.returncode != 0 or target.stat().st_size == 0:
            raise DownloadError(f"{source} is missing from {archive.name}.")


def _unpack_zip(archive: Path, files: dict[str, str], folder: Path) -> None:
    with zipfile.ZipFile(archive) as contents:
        for name, source in files.items():
            member = next((m for m in contents.namelist() if source in m and not m.endswith("/")), None)
            if member is None:
                raise DownloadError(f"{source} is missing from {archive.name}.")
            (folder / name).write_bytes(contents.read(member))


class State(enum.Enum):
    MISSING = "missing"
    QUEUED = "queued"
    DOWNLOADING = "downloading"
    CHECKING = "checking"
    READY = "ready"
    FAILED = "failed"


@dataclass
class Progress:
    state: State
    done_bytes: int = 0
    total_bytes: int = 0
    version: str = ""
    error: str = ""
    cancelled: threading.Event = field(default_factory=threading.Event, repr=False)


class Library:
    """The systems kept on this server, one folder each, and a queue that fetches more."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self._incoming = folder / ".incoming"
        self._changed = threading.Condition()
        self._queue: list[str] = []
        self._progress = {system_id: self._look_up(system_id) for system_id in RELEASES}
        for _ in range(PARALLEL_DOWNLOADS):
            threading.Thread(target=self._work, name="downloads", daemon=True).start()

    def _look_up(self, system_id: str) -> Progress:
        version = self.folder / system_id / VERSION_FILE
        if version.exists():
            return Progress(State.READY, version=version.read_text().strip())
        return Progress(State.MISSING, total_bytes=BY_ID[system_id].size_mb * 1_000_000)

    def progress(self, system_id: str) -> Progress:
        return self._progress[system_id]

    def ready(self) -> set[str]:
        """Systems whose files are here, including those being updated."""
        return {s for s in RELEASES if (self.folder / s / VERSION_FILE).exists()}

    def request(self, system_id: str) -> None:
        """Fetch a system, or its current version if it is here already."""
        with self._changed:
            if self._progress[system_id].state in (State.QUEUED, State.DOWNLOADING, State.CHECKING):
                return
            self._progress[system_id] = Progress(
                State.QUEUED, total_bytes=BY_ID[system_id].size_mb * 1_000_000,
                version=self._progress[system_id].version)
            self._queue.append(system_id)
            self._changed.notify()

    def cancel(self, system_id: str) -> None:
        with self._changed:
            self._progress[system_id].cancelled.set()
            if system_id in self._queue:
                self._queue.remove(system_id)
                self._progress[system_id] = self._look_up(system_id)

    def remove(self, system_id: str) -> None:
        self.cancel(system_id)
        shutil.rmtree(self.folder / system_id, ignore_errors=True)
        with self._changed:
            if self._progress[system_id].state in (State.READY, State.FAILED):
                self._progress[system_id] = self._look_up(system_id)

    def _work(self) -> None:
        while True:
            with self._changed:
                while not self._queue:
                    self._changed.wait()
                system_id = self._queue.pop(0)
                progress = self._progress[system_id]
                progress.state = State.DOWNLOADING
            try:
                self._install(system_id, progress)
                result = self._look_up(system_id)
            except Cancelled:
                shutil.rmtree(self._incoming / system_id, ignore_errors=True)
                result = self._look_up(system_id)
            except (DownloadError, OSError, KeyError, ValueError, zipfile.BadZipFile) as error:
                log.warning("%s: %s", system_id, error)
                message = str(error) if isinstance(error, DownloadError) else f"The download failed: {error}"
                result = Progress(State.FAILED, version=progress.version, error=message)
            with self._changed:
                self._progress[system_id] = result

    def _install(self, system_id: str, progress: Progress) -> None:
        release = RELEASES[system_id]()
        if release.version == progress.version and system_id in self.ready():
            return
        # Named after the version, so that parts of an older version are never continued.
        incoming = self._incoming / system_id / release.version
        contents = incoming / "contents"
        contents.mkdir(parents=True, exist_ok=True)

        def fetch_counted(remote: RemoteFile, target: Path) -> None:
            before = progress.done_bytes

            def on_bytes(count: int) -> None:
                if progress.cancelled.is_set():
                    raise Cancelled
                progress.done_bytes = before + count
                progress.total_bytes = max(progress.total_bytes, progress.done_bytes)

            fetch(remote, target, on_bytes)

        log.info("%s: downloading version %s", system_id, release.version)
        if release.archive:
            archive = incoming / release.archive.name
            fetch_counted(release.archive, archive)
            progress.state = State.CHECKING
            unpack = _unpack_zip if archive.suffix == ".zip" else _unpack_with_tar
            unpack(archive, release.files, contents)
        else:
            for name, remote in release.files.items():
                fetch_counted(remote, contents / name)
        (contents / VERSION_FILE).write_text(release.version + "\n")
        self._replace(system_id, contents)
        shutil.rmtree(self._incoming / system_id)
        log.info("%s: ready", system_id)

    def _replace(self, system_id: str, contents: Path) -> None:
        current = self.folder / system_id
        old = self._incoming / f"{system_id}.old"
        shutil.rmtree(old, ignore_errors=True)
        if current.exists():
            current.rename(old)
        contents.rename(current)
        shutil.rmtree(old, ignore_errors=True)
