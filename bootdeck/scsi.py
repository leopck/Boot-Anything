"""Answer the SCSI commands that a computer sends to its network disk (SPC-4 and SBC-3)."""

from __future__ import annotations

import enum
import hashlib
import struct
from collections.abc import Callable
from dataclasses import dataclass

from .layers import BLOCK_BYTES, LayeredDisk

SECTOR_BYTES = 512
VENDOR = "BootDeck"
"""Exactly 8 characters. The script that prepares images recognises its disks by this name."""
MAX_TRANSFER_SECTORS = 8 << 20 >> 9
MODE_PAGES = {
    0x08: bytes([0x08, 18, 0x04]) + bytes(17),  # Written data may wait in a cache until it is flushed.
    0x0A: bytes([0x0A, 10]) + bytes(10),
}


class Status(enum.IntEnum):
    GOOD = 0x00
    CHECK_CONDITION = 0x02


class Sense(enum.Enum):
    """Why a command failed: sense key, additional code and its qualifier."""

    UNRECOVERED_READ_ERROR = (0x03, 0x11, 0x00)
    WRITE_ERROR = (0x03, 0x0C, 0x00)
    INVALID_COMMAND = (0x05, 0x20, 0x00)
    OUT_OF_RANGE = (0x05, 0x21, 0x00)
    INVALID_FIELD = (0x05, 0x24, 0x00)
    NO_SUCH_DISK = (0x05, 0x25, 0x00)

    def encode(self) -> bytes:
        key, code, qualifier = self.value
        return bytes([0x70, 0, key, 0, 0, 0, 0, 10, 0, 0, 0, 0, code, qualifier, 0, 0, 0, 0])


class ScsiError(Exception):
    def __init__(self, sense: Sense) -> None:
        super().__init__(sense.name)
        self.sense = sense


@dataclass(frozen=True)
class Unit:
    """A disk as the computer knows it."""

    disk: LayeredDisk
    name: str
    """At most 16 characters, shown by Windows as the model of the disk."""
    serial: str

    @property
    def sectors(self) -> int:
        return self.disk.size_bytes // SECTOR_BYTES


@dataclass(frozen=True)
class Transfer:
    """The part of a disk that a command reads or writes."""

    offset: int
    length: int


# Where the address and the length are in each command that moves data.
READS = {0x08: 6, 0x28: 10, 0xA8: 12, 0x88: 16}
WRITES = {0x0A: 6, 0x2A: 10, 0xAA: 12, 0x8A: 16}
VERIFIES = {0x2F: 10, 0xAF: 12, 0x8F: 16}
FLUSHES = {0x35: 10, 0x91: 16}


def _address(command: bytes, size: int) -> tuple[int, int]:
    """The first sector and the number of sectors."""
    if size == 6:
        return int.from_bytes(command[1:4], "big") & 0x1FFFFF, command[4] or 256
    if size == 10:
        return struct.unpack(">I", command[2:6])[0], struct.unpack(">H", command[7:9])[0]
    if size == 12:
        return struct.unpack(">II", command[2:10])
    return struct.unpack(">QI", command[2:14])


def _check_range(command: bytes, size: int, unit: Unit) -> Transfer:
    if size != 6 and command[1] >> 5:
        raise ScsiError(Sense.INVALID_FIELD)  # Protection information, which these disks do not have.
    first, count = _address(command, size)
    if first + count > unit.sectors:
        raise ScsiError(Sense.OUT_OF_RANGE)
    if count > MAX_TRANSFER_SECTORS:
        raise ScsiError(Sense.INVALID_FIELD)
    return Transfer(first * SECTOR_BYTES, count * SECTOR_BYTES)


def find_write(command: bytes, unit: Unit | None) -> Transfer | None:
    """Where a write command wants its data, or None for any other command."""
    size = WRITES.get(command[0])
    if size is None:
        return None
    if unit is None:
        raise ScsiError(Sense.NO_SUCH_DISK)
    return _check_range(command, size, unit)


def write(command: bytes, unit: Unit, transfer: Transfer, data: memoryview) -> None:
    try:
        unit.disk.write(transfer.offset, data)
        if command[0] != 0x0A and command[1] & 0x08:  # Force unit access: it must survive a power cut.
            unit.disk.flush()
    except OSError as error:
        raise ScsiError(Sense.WRITE_ERROR) from error


# Descriptions of the disk


def _identity(unit: Unit) -> bytes:
    """An 8-byte identifier of the kind that is assigned locally."""
    digest = bytearray(hashlib.sha256(unit.serial.encode()).digest()[:8])
    digest[0] = 0x30 | digest[0] & 0x0F
    return bytes(digest)


def _vital_page(page: int, unit: Unit) -> bytes:
    if page == 0x00:
        return bytes([0x00, 0x80, 0x83, 0xB0, 0xB1])
    if page == 0x80:
        return unit.serial.encode("ascii")
    if page == 0x83:
        text = VENDOR.encode("ascii") + unit.serial.encode("ascii")
        return bytes([0x02, 0x01, 0, len(text)]) + text + bytes([0x01, 0x03, 0, 8]) + _identity(unit)
    if page == 0xB0:  # Block limits: whole blocks work best, and transfers have a maximum.
        block = BLOCK_BYTES // SECTOR_BYTES
        return struct.pack(">BBHII", 0, 0, block, MAX_TRANSFER_SECTORS, 1 << 11).ljust(60, b"\0")
    if page == 0xB1:  # Not a spinning disk, so that Windows does not try to defragment it.
        return struct.pack(">H", 1).ljust(60, b"\0")
    raise ScsiError(Sense.INVALID_FIELD)


def _inquiry(command: bytes, unit: Unit | None) -> bytes:
    length = struct.unpack(">H", command[3:5])[0]
    if command[1] & 0x01:
        if unit is None:
            raise ScsiError(Sense.NO_SUCH_DISK)
        content = _vital_page(command[2], unit)
        return (struct.pack(">BBH", 0, command[2], len(content)) + content)[:length]
    if command[2] or command[1] & 0x02:
        raise ScsiError(Sense.INVALID_FIELD)
    kind = 0x7F if unit is None else 0x00
    answer = struct.pack(
        ">BBBBBBBB8s16s4s", kind, 0, 0x06, 0x12, 91, 0, 0, 0x02, VENDOR.encode("ascii"),
        (unit.name if unit else "").encode("ascii").ljust(16), b"1   ")
    # The standards that these disks follow: SAM-5, SPC-4, SBC-3 and iSCSI.
    versions = struct.pack(">HHHH", 0x00A0, 0x0460, 0x04C0, 0x0960)
    return (answer.ljust(58, b"\0") + versions).ljust(96, b"\0")[:length]


def _mode_sense(command: bytes, _: Unit) -> bytes:
    page, long = command[2] & 0x3F, command[0] == 0x5A
    if command[2] >> 6 == 3:
        raise ScsiError(Sense.INVALID_FIELD)  # Saved values, which these disks do not keep.
    if page != 0x3F and page not in MODE_PAGES:
        raise ScsiError(Sense.INVALID_FIELD)
    chosen = MODE_PAGES.values() if page == 0x3F else [MODE_PAGES[page]]
    if command[2] >> 6 == 1:  # A mask of the values that can be changed, which is none of them.
        chosen = [content[:2] + bytes(len(content) - 2) for content in chosen]
    pages = b"".join(chosen)
    supports_forced_writes = 0x10
    if long:
        header = struct.pack(">HBBHH", 6 + len(pages), 0, supports_forced_writes, 0, 0)
        return (header + pages)[:struct.unpack(">H", command[7:9])[0]]
    return (bytes([3 + len(pages), 0, supports_forced_writes, 0]) + pages)[:command[4]]


def _read_capacity(_: bytes, unit: Unit) -> bytes:
    return struct.pack(">II", min(unit.sectors - 1, 0xFFFFFFFF), SECTOR_BYTES)


def _service_action_in(command: bytes, unit: Unit) -> bytes:
    if command[1] & 0x1F != 0x10:
        raise ScsiError(Sense.INVALID_FIELD)
    sectors_per_block_exponent = (BLOCK_BYTES // SECTOR_BYTES).bit_length() - 1
    answer = struct.pack(">QIBB", unit.sectors - 1, SECTOR_BYTES, 0, sectors_per_block_exponent)
    return answer.ljust(32, b"\0")[:struct.unpack(">I", command[10:14])[0]]


def _nothing(_: bytes, __: Unit) -> bytes:
    return b""


def _request_sense(command: bytes, _: Unit) -> bytes:
    return (bytes([0x70, 0, 0, 0, 0, 0, 0, 10]) + bytes(10))[:command[4]]


COMMANDS: dict[int, Callable[[bytes, Unit], bytes]] = {
    0x00: _nothing,  # Test unit ready
    0x03: _request_sense,
    0x1A: _mode_sense,
    0x1B: _nothing,  # Start or stop the motor
    0x1E: _nothing,  # Prevent removal
    0x25: _read_capacity,
    0x5A: _mode_sense,
    0x9E: _service_action_in,
}


def _report_luns(command: bytes, units: tuple[Unit, ...]) -> bytes:
    length = struct.unpack(">I", command[6:10])[0]
    if length < 16 or command[2] > 2:
        raise ScsiError(Sense.INVALID_FIELD)
    numbers = [] if command[2] == 1 else [struct.pack(">BB6x", 0, number) for number in range(len(units))]
    return (struct.pack(">I4x", 8 * len(numbers)) + b"".join(numbers))[:length]


def _read(unit: Unit, transfer: Transfer) -> bytes | bytearray:
    try:
        return unit.disk.read(transfer.offset, transfer.length) if transfer.length else b""
    except OSError as error:
        raise ScsiError(Sense.UNRECOVERED_READ_ERROR) from error


def execute(command: bytes, units: tuple[Unit, ...], number: int) -> bytes | bytearray:
    """Run any command other than a write, and return the data it asks for."""
    unit = units[number] if number < len(units) else None
    code = command[0]
    if code == 0x12:
        return _inquiry(command, unit)
    if code == 0xA0:
        return _report_luns(command, units)
    if unit is None:
        raise ScsiError(Sense.NO_SUCH_DISK)
    if code in READS:
        return _read(unit, _check_range(command, READS[code], unit))
    if code in VERIFIES:
        if command[1] & 0x06:  # Comparing with data from the computer, which nothing here needs.
            raise ScsiError(Sense.INVALID_FIELD)
        _check_range(command, VERIFIES[code], unit)
        return b""
    if code in FLUSHES:
        first, count = _address(command, FLUSHES[code])
        if first + count > unit.sectors:
            raise ScsiError(Sense.OUT_OF_RANGE)
        try:
            unit.disk.flush()
        except OSError as error:
            raise ScsiError(Sense.WRITE_ERROR) from error
        return b""
    if code not in COMMANDS:
        raise ScsiError(Sense.INVALID_COMMAND)
    return COMMANDS[code](command, unit)
