"""Read the files inside an ISO image without unpacking it.

A file on an ISO 9660 disc lies in one piece, or in a few for files over 4 GB, so knowing where it
starts is enough to send it. Names come from Rock Ridge, which every Linux disc has; without it, the
short upper-case names of the standard remain. UDF, which Windows discs use, is only recognised.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

SECTOR_BYTES = 2048
FIRST_DESCRIPTOR = 16
MAX_DESCRIPTORS = 32
MAX_DIRECTORY_BYTES = 16 << 20
"""Far beyond any real folder, so that a damaged file cannot fill the memory."""
MAX_FILES = 200_000

PRIMARY, TERMINATOR = 1, 255
IS_FOLDER, HAS_MORE_PARTS = 0x02, 0x80


class IsoError(Exception):
    """The file is no ISO image, or a damaged one."""


@dataclass(frozen=True)
class IsoFile:
    parts: tuple[tuple[int, int], ...]
    """Where its bytes are in the image: offset and length, in order."""

    @property
    def size(self) -> int:
        return sum(length for _, length in self.parts)


@dataclass(frozen=True)
class IsoContents:
    label: str
    size: int
    """What the disc says its size is. A file smaller than this is incomplete."""
    files: dict[str, IsoFile]
    is_udf: bool


@dataclass(frozen=True)
class _Record:
    name: str
    sector: int
    length: int
    flags: int


def _text(raw: bytes) -> str:
    return raw.decode("utf-8", "replace").strip(" \0")


def _read_at(file: BinaryIO, offset: int, length: int) -> bytes:
    file.seek(offset)
    data = file.read(length)
    if len(data) != length:
        raise IsoError("The file ends too early. Copy or download it again.")
    return data


def _rock_ridge_name(file: BinaryIO, fields: bytes) -> str:
    """The long name in a record's system use fields, or "" if there is none."""
    name = b""
    continuations = 0
    while len(fields) >= 4:
        signature, length = fields[:2], fields[2]
        if length < 4 or length > len(fields):
            break
        if signature == b"NM" and length > 5:
            name += fields[5:length]
        if signature == b"CE" and length >= 28 and continuations < 8:
            sector, offset, size = (struct.unpack_from("<I", fields, at)[0] for at in (4, 12, 20))
            fields = fields[length:] + _read_at(file, sector * SECTOR_BYTES + offset, min(size, SECTOR_BYTES))
            continuations += 1
            continue
        fields = fields[length:]
    return name.decode("utf-8", "replace")


def _plain_name(raw: bytes) -> str:
    """`VMLINUZ.;1` is the file vmlinuz."""
    return raw.decode("latin-1").split(";")[0].rstrip(".").lower()


def _read_folder(file: BinaryIO, sector: int, length: int) -> list[_Record]:
    if length > MAX_DIRECTORY_BYTES:
        raise IsoError("The file is damaged. Copy or download it again.")
    data = _read_at(file, sector * SECTOR_BYTES, length)
    records = []
    at = 0
    while at < length:
        size = data[at]
        if size == 0:  # Records never cross into the next sector; the rest of this one is empty.
            at = (at // SECTOR_BYTES + 1) * SECTOR_BYTES
            continue
        record = data[at:at + size]
        at += size
        if len(record) < 34 or len(record) < 33 + record[32]:
            raise IsoError("The file is damaged. Copy or download it again.")
        raw_name = record[33:33 + record[32]]
        if raw_name in (b"\0", b"\1"):  # The folder itself, and the one above it.
            continue
        fields = record[33 + record[32] + (record[32] + 1) % 2:]
        records.append(_Record(
            _rock_ridge_name(file, fields) or _plain_name(raw_name),
            struct.unpack_from("<I", record, 2)[0], struct.unpack_from("<I", record, 10)[0], record[25]))
    return records


def _read_files(file: BinaryIO, sector: int, length: int) -> dict[str, IsoFile]:
    files: dict[str, IsoFile] = {}
    seen = {sector}
    folders = [("", sector, length)]
    while folders:
        path, sector, length = folders.pop()
        parts: list[tuple[int, int]] = []
        for record in _read_folder(file, sector, length):
            name = f"{path}{record.name}"
            if record.flags & IS_FOLDER:
                if record.sector not in seen:  # A damaged disc could lead in circles.
                    seen.add(record.sector)
                    folders.append((f"{name}/", record.sector, record.length))
                continue
            parts.append((record.sector * SECTOR_BYTES, record.length))
            if not record.flags & HAS_MORE_PARTS:
                files[name] = IsoFile(tuple(parts))
                parts = []
        if len(files) > MAX_FILES:
            raise IsoError("The file holds too many files to be a boot disc.")
    return files


def read_contents(path: Path) -> IsoContents:
    """List the files of an ISO image. Names are paths without a leading slash."""
    with path.open("rb") as file:
        primary = b""
        is_udf = False
        for number in range(FIRST_DESCRIPTOR, FIRST_DESCRIPTOR + MAX_DESCRIPTORS):
            file.seek(number * SECTOR_BYTES)
            descriptor = file.read(SECTOR_BYTES)
            if len(descriptor) < SECTOR_BYTES:
                break
            if descriptor[1:6] in (b"NSR02", b"NSR03"):
                is_udf = True
            elif descriptor[1:6] == b"CD001" and descriptor[0] == PRIMARY and not primary:
                primary = descriptor
            elif descriptor[1:6] not in (b"CD001", b"BEA01", b"TEA01", b"BOOT2"):
                break
        if not primary:
            if is_udf:
                return IsoContents("", 0, {}, True)
            raise IsoError("This is not an ISO file.")
        root = primary[156:190]
        sector, length = struct.unpack_from("<I", root, 2)[0], struct.unpack_from("<I", root, 10)[0]
        size = struct.unpack_from("<I", primary, 80)[0] * SECTOR_BYTES
        return IsoContents(_text(primary[40:72]), size, _read_files(file, sector, length), is_udf)
