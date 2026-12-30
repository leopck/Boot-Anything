"""Images that many computers start from: Windows, and one disk with games next to it.

An image is a stack of versions, each of them a layer. A computer that starts gets a session: the
newest version of every disk, with an empty layer on top for what it writes. That layer is thrown
away at the next start. One computer at a time can change an image. Its layer is kept until
somebody saves it as the next version or throws it away.
"""

from __future__ import annotations

import enum
import json
import logging
import os
import re
import secrets
import shutil
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .iscsi import Connection
from .layers import Layer, LayeredDisk
from .scsi import Unit

log = logging.getLogger(__name__)

GIB = 1 << 30
MIN_SIZE_GB = {"windows": 40, "games": 20}
MAX_SIZE_GB = 16_000
KEPT_VERSIONS = 5
"""Older versions are merged, because every version makes reading a little slower."""
GONE_AFTER_S = 600
"""A computer without its disk for this long has been turned off."""
TARGET_PREFIX = "iqn.2026-12.io.github.leopck.boot-anything"
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._()+-]{0,29}")


class ImageError(ValueError):
    """Something that cannot be done with an image, explained for the person at the website."""


class Kind(enum.Enum):
    WINDOWS = "windows"
    GAMES = "games"

    @property
    def disk_name(self) -> str:
        """The model of the disk as Windows shows it. The preparation script looks for these."""
        return self.name.capitalize()


class Task(enum.Enum):
    """What Microsoft's setup system has to do before the image can be used on a computer."""

    INSTALL = "install"
    """Put Windows on the empty disk."""
    ADAPT = "adapt"
    """Teach an installed Windows the network adapter of another kind of computer."""
    FORMAT = "format"
    """Make an empty disk ready for games."""


@dataclass(frozen=True)
class Version:
    number: int
    saved_at: float

    @property
    def folder(self) -> str:
        return f"{self.number:04d}"


@dataclass
class Image:
    id: str
    name: str
    kind: Kind
    size_gb: int
    edition: int = 0
    """Which Windows to install: its number inside Microsoft's setup files."""
    versions: list[Version] = field(default_factory=list)
    editor: str | None = None
    """The network address of the computer that changes the image now."""
    task: Task | None = None

    @property
    def size_bytes(self) -> int:
        return self.size_gb * GIB


@dataclass(frozen=True)
class Part:
    """One disk of a session: an image up to a version, and the layer on top."""

    image_id: str
    versions: tuple[str, ...]
    is_change: bool


class ImageSession:
    """The disks of one computer, from one start to the next."""

    def __init__(self, folder: Path, mac: str, parts: tuple[Part, ...], units: tuple[Unit, ...],
                 on_windows: Callable[[str], None]) -> None:
        self.folder = folder
        self.mac = mac
        self.parts = parts
        self.units = units
        self.last_seen = time.monotonic()
        self._connection: Connection | None = None
        self._is_closed = False
        self._connections = 0
        self._on_windows = on_windows
        self._lock = threading.Lock()

    @property
    def token(self) -> str:
        return self.folder.name

    @property
    def is_connected(self) -> bool:
        return self._connection is not None

    @property
    def is_gone(self) -> bool:
        return not self.is_connected and time.monotonic() - self.last_seen > GONE_AFTER_S

    def uses(self, image_id: str) -> bool:
        return any(part.image_id == image_id for part in self.parts)

    def connected(self, connection: Connection) -> bool:
        """iPXE connects first, and Windows takes over from it with a connection of its own."""
        with self._lock:
            if self._is_closed:
                return False
            previous, self._connection = self._connection, connection
            self._connections += 1
        log.debug("Disks: %s connected from %s", self.mac, connection.address)
        if previous:
            previous.close()
            previous.finished.wait()
        if self._connections == 2:
            self._on_windows(self.mac)
        return True

    def disconnected(self, connection: Connection) -> None:
        log.debug("Disks: %s disconnected", self.mac)
        with self._lock:
            if self._connection is connection:
                self._connection = None
                self.last_seen = time.monotonic()

    def close(self) -> None:
        with self._lock:
            self._is_closed = True
            connection, self._connection = self._connection, None
        if connection:
            connection.close()
            connection.finished.wait()
        for unit in self.units:
            unit.disk.close()


class Images:
    """Every image on this server, and the computers that use them."""

    def __init__(self, folder: Path, on_windows: Callable[[str], None]) -> None:
        """`on_windows` learns the network address of a computer whose Windows found its disks."""
        self._on_windows = on_windows
        self._folder = folder / "images"
        self._sessions_folder = folder / "sessions"
        self.reports_folder = folder / "reports"
        for path in (self._folder, self._sessions_folder, self.reports_folder):
            path.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._images = {image.id: image for image in map(_load_image, sorted(self._folder.glob("*/image.json")))}
        for image in self._images.values():
            self._finish_interrupted_save(image)
        self._sessions: dict[str, ImageSession] = {}
        self._merging: set[str] = set()
        """Images whose oldest versions are being combined, without the lock."""
        for path in self._sessions_folder.iterdir():
            self._resume(path)

    # Looking at images

    def __bool__(self) -> bool:
        return bool(self._images)

    def startable(self) -> list[Image]:
        """Windows images for the boot menu: those with a version, or with a computer that makes one."""
        with self._lock:
            return [i for i in self._images.values() if i.kind is Kind.WINDOWS and (i.versions or i.editor)]

    @property
    def games(self) -> Image | None:
        with self._lock:
            return next((image for image in self._images.values() if image.kind is Kind.GAMES), None)

    @property
    def needs_setup_files(self) -> bool:
        """Some computer is about to start Microsoft's setup system to prepare a disk."""
        with self._lock:
            return any(image.task for image in self._images.values())

    def get(self, image_id: str) -> Image:
        if image_id not in self._images:
            raise ImageError("That image is not here any more.")
        return self._images[image_id]

    def _change_layer(self, image: Image) -> Path:
        return self._folder / image.id / "change"

    def _version_layer(self, image: Image, version: Version) -> Path:
        return self._folder / image.id / version.folder

    def list(self) -> list[dict]:
        """Images for the dashboard."""
        with self._lock:
            return [self._describe(image) for image in self._images.values()]

    def _describe(self, image: Image) -> dict:
        folder = self._folder / image.id
        sessions = [s for s in self._sessions.values() if s.uses(image.id) and s.is_connected]
        return {
            **asdict(image), "kind": image.kind.value, "task": image.task.value if image.task else None,
            "used_bytes": sum(path.stat().st_blocks * 512 for path in folder.glob("*/data")),
            "computers": [session.mac for session in sessions],
            "editor_is_on": any(session.mac == image.editor for session in sessions),
            "report": self._read_report(image) if image.task else None,
        }

    # Changing images

    def create(self, name: str, kind: str, size_gb: int, edition: int, editor: str) -> None:
        """Add an empty image, for one computer to fill."""
        if kind not in {k.value for k in Kind}:
            raise ImageError("Choose what the image is for.")
        if not NAME.fullmatch(name):
            raise ImageError("Use up to 30 letters, digits and spaces for the name.")
        if not MIN_SIZE_GB[kind] <= size_gb <= MAX_SIZE_GB:
            raise ImageError(f"Choose a size between {MIN_SIZE_GB[kind]} and {MAX_SIZE_GB} GB.")
        with self._lock:
            if kind == Kind.GAMES.value and self.games:
                raise ImageError("There is a game disk already.")
            if any(image.name.lower() == name.lower() for image in self._images.values()):
                raise ImageError("Another image has that name.")
            image = Image(secrets.token_hex(4), name, Kind(kind), size_gb, edition)
            (self._folder / image.id).mkdir()
            self._images[image.id] = image
            self._begin_change(image, editor, Task.INSTALL if image.kind is Kind.WINDOWS else Task.FORMAT)

    def change(self, image_id: str, editor: str, adapt: bool = False) -> None:
        """Let one computer change an image from its next start on."""
        with self._lock:
            image = self.get(image_id)
            if image.editor:
                raise ImageError("Another computer is changing this image already.")
            task = None
            if not image.versions:
                task = Task.INSTALL if image.kind is Kind.WINDOWS else Task.FORMAT
            elif adapt and image.kind is Kind.WINDOWS:
                task = Task.ADAPT
            self._begin_change(image, editor, task)

    def _begin_change(self, image: Image, editor: str, task: Task | None) -> None:
        Layer.create(self._change_layer(image), image.size_bytes).close()
        image.editor, image.task = editor, task
        self._save(image)
        log.info("Image %s: %s may change it", image.name, editor)

    def _require_quiet_editor(self, image: Image) -> None:
        for session in list(self._sessions.values()):
            if session.mac == image.editor and session.uses(image.id):
                if session.is_connected:
                    raise ImageError("Shut down the computer that changes this image first.")
                self._end(session)

    def save(self, image_id: str) -> None:
        """Keep the changes as the next version. Computers get it at their next start."""
        with self._lock:
            image = self.get(image_id)
            if not image.editor or image.task:
                raise ImageError("There are no changes to save yet.")
            self._require_quiet_editor(image)
            version = Version(image.versions[-1].number + 1 if image.versions else 1, time.time())
            # Left behind by go_back() when Boot-Anything stopped before it removed the folder.
            shutil.rmtree(self._version_layer(image, version), ignore_errors=True)
            self._change_layer(image).rename(self._version_layer(image, version))
            image.versions.append(version)
            image.editor = None
            self._save(image)
            log.info("Image %s: version %d saved", image.name, version.number)
        self._merge_old_versions(image)

    def _finish_interrupted_save(self, image: Image) -> None:
        """Keep the version that save() made if Boot-Anything stopped before it wrote image.json."""
        number = image.versions[-1].number + 1 if image.versions else 1
        folder = self._version_layer(image, Version(number, 0))
        if image.editor and not self._change_layer(image).exists() and folder.exists():
            image.versions.append(Version(number, folder.stat().st_mtime))
            image.editor = image.task = None
            self._save(image)
            log.info("Image %s: version %d saved", image.name, number)

    def discard(self, image_id: str) -> None:
        """Throw the changes away."""
        with self._lock:
            image = self.get(image_id)
            self._require_quiet_editor(image)
            shutil.rmtree(self._change_layer(image), ignore_errors=True)
            image.editor = image.task = None
            self._save(image)

    def go_back(self, image_id: str) -> None:
        """Remove the newest version."""
        with self._lock:
            image = self.get(image_id)
            if image.editor:
                raise ImageError("Save the changes or throw them away first.")
            if len(image.versions) < 2:
                raise ImageError("There is no earlier version to go back to.")
            self._require_unused(image)
            version = image.versions.pop()
            self._save(image)
            shutil.rmtree(self._version_layer(image, version))

    def remove(self, image_id: str) -> None:
        with self._lock:
            image = self.get(image_id)
            self._require_unused(image)
            del self._images[image.id]
            shutil.rmtree(self._folder / image.id)

    def _require_unused(self, image: Image) -> None:
        if image.id in self._merging:
            raise ImageError("Boot-Anything is still combining old versions of this image. Try again in a few minutes.")
        for session in list(self._sessions.values()):
            if session.uses(image.id):
                if session.is_connected:
                    raise ImageError("Computers are using this image. Shut them down first.")
                self._end(session)

    def _merge_old_versions(self, image: Image) -> None:
        """Copy the second version into the first while there are too many.

        Computers that have both see no difference, because the second one covers the same blocks.
        The copy runs without the lock, so that computers can start meanwhile; they get both.
        """
        while True:
            with self._lock:
                if len(image.versions) <= KEPT_VERSIONS or image.id in self._merging or image.id not in self._images:
                    return
                oldest, second = image.versions[:2]
                if any(part.image_id == image.id and second.folder not in part.versions
                       for session in self._sessions.values() for part in session.parts):
                    return  # A computer runs without the second version, so the first must stay as it is.
                self._merging.add(image.id)
            try:
                lower = Layer(self._version_layer(image, oldest), image.size_bytes, writable=True)
                upper = Layer(self._version_layer(image, second), image.size_bytes)
                try:
                    lower.absorb(upper, image.size_bytes)
                finally:
                    lower.close()
                    upper.close()
                with self._lock:
                    image.versions[:2] = [Version(oldest.number, second.saved_at)]
                    self._save(image)
            finally:
                with self._lock:
                    self._merging.discard(image.id)
            shutil.rmtree(self._version_layer(image, second))

    def _save(self, image: Image) -> None:
        path = self._folder / image.id / "image.json"
        new = path.with_suffix(".new")
        with new.open("w") as file:
            file.write(json.dumps({
                **asdict(image), "kind": image.kind.value, "task": image.task.value if image.task else None}, indent=2))
            file.flush()
            os.fsync(file.fileno())  # Otherwise a power cut can leave an empty file behind the rename.
        new.replace(path)

    # Sessions

    def start(self, image_id: str, mac: str) -> ImageSession:
        """Give a computer its disks for a fresh start.

        This ends the disks it had before, so the caller must know that the request really comes from it.
        """
        with self._lock:
            image = self.get(image_id)
            if not image.versions and image.editor != mac:
                raise ImageError("This image is not finished yet.")
            for session in list(self._sessions.values()):
                if session.mac == mac:
                    self._end(session)
            chosen = [image]
            games = self.games
            if games and (games.versions or games.editor == mac):
                chosen.append(games)
            parts = tuple(
                Part(i.id, tuple(version.folder for version in i.versions), i.editor == mac) for i in chosen)
            folder = self._sessions_folder / secrets.token_hex(16)
            folder.mkdir()
            for part in parts:
                if not part.is_change:
                    Layer.create(folder / part.image_id, self.get(part.image_id).size_bytes).close()
            (folder / "session.json").write_text(json.dumps({"mac": mac, "parts": [asdict(part) for part in parts]}))
            return self._open(folder, mac, parts)

    def find_preparation(self, mac: str) -> tuple[ImageSession, tuple[Task, ...], int] | None:
        """What this computer has to prepare now: its session, the tasks and the edition of Windows."""
        with self._lock:
            for session in self._sessions.values():
                if session.mac == mac:
                    images = [self.get(part.image_id) for part in session.parts if part.is_change]
                    tasks = tuple(image.task for image in images if image.task)
                    return (session, tasks, max(image.edition for image in images)) if tasks else None
        return None

    def _open(self, folder: Path, mac: str, parts: tuple[Part, ...]) -> ImageSession:
        units = []
        for part in parts:
            image = self.get(part.image_id)
            # A version that was merged since then is part of the one before it.
            versions = [path for name in part.versions if (path := self._folder / image.id / name).exists()]
            top = self._change_layer(image) if part.is_change else folder / image.id
            layers = [Layer(path, image.size_bytes) for path in versions]
            layers.append(Layer(top, image.size_bytes, writable=True))
            units.append(Unit(LayeredDisk(layers, image.size_bytes, is_kept=part.is_change), image.kind.disk_name, f"BD{image.id}"))
        session = ImageSession(folder, mac, parts, tuple(units), self._on_windows)
        self._sessions[session.token] = session
        return session

    def _resume(self, folder: Path) -> None:
        """Take up a session from before Boot-Anything restarted, so that its computer can carry on."""
        try:
            saved = json.loads((folder / "session.json").read_text())
            parts = tuple(Part(p["image_id"], tuple(p["versions"]), p["is_change"]) for p in saved["parts"])
            self._open(folder, saved["mac"], parts)
        except (OSError, ValueError, KeyError) as error:
            log.info("Disks: an old session was dropped: %s", error)
            shutil.rmtree(folder, ignore_errors=True)

    def _end(self, session: ImageSession) -> None:
        self._sessions.pop(session.token, None)
        session.close()
        shutil.rmtree(session.folder, ignore_errors=True)
        for path in self.reports_folder.glob(f"{session.token}.*"):
            path.unlink()

    def end_forgotten_sessions(self) -> None:
        with self._lock:
            for session in list(self._sessions.values()):
                if session.is_gone:
                    log.info("Disks: %s is gone", session.mac)
                    self._end(session)

    def target_name(self, session: ImageSession) -> str:
        return f"{TARGET_PREFIX}:{session.token}"

    def find_session(self, name: str, address: str) -> ImageSession | None:
        prefix, _, token = name.partition(":")
        return self._sessions.get(token) if prefix == TARGET_PREFIX else None

    # Reports from the preparation

    def _read_report(self, image: Image) -> str | None:
        """The last line that the preparation of this image wrote."""
        for session in self._sessions.values():
            if session.mac == image.editor and session.uses(image.id):
                path = self.reports_folder / f"{session.token}.txt"
                try:
                    return path.read_text(errors="replace").strip()[:300]
                except OSError:
                    return None
        return None

    def collect_reports(self) -> None:
        """Notice preparations that finished."""
        with self._lock:
            for image in self._images.values():
                if image.task and self._read_report(image) == "done":
                    log.info("Image %s: prepared", image.name)
                    image.task = None
                    self._save(image)

    def stop(self) -> None:
        """Close every disk, but keep the sessions for the next start of Boot-Anything."""
        with self._lock:
            for session in self._sessions.values():
                session.close()
            self._sessions.clear()


def _load_image(path: Path) -> Image:
    values = json.loads(path.read_text())
    values["kind"] = Kind(values["kind"])
    values["task"] = Task(values["task"]) if values["task"] else None
    values["versions"] = [Version(**version) for version in values["versions"]]
    return Image(**values)
