"""Disks made of layers, so that many computers can share an image and still write to it.

A layer holds the blocks that were written to it, at the same offsets as on the disk, in a sparse
file. A map with one bit per block says which blocks those are. A disk reads each block from the
highest layer that has it, reads zeros where no layer does, and writes only to its top layer.
"""

from __future__ import annotations

import fcntl
import mmap
import os
import shutil
from collections.abc import Iterator, Sequence
from pathlib import Path

BLOCK_BYTES = 4096
"""Also the cluster size of NTFS, so nearly every write replaces whole blocks."""
COPY_BYTES = 8 << 20


class Layer:
    """One layer, in a folder with its data and its map."""

    def __init__(self, folder: Path, size_bytes: int, writable: bool = False) -> None:
        self.folder = folder
        access = os.O_RDWR if writable else os.O_RDONLY
        self._data = os.open(folder / "data", access)
        descriptor = os.open(folder / "map", access)
        # Only read through the mapping. A store into it on a full disk kills the process with SIGBUS on
        # Linux, while os.pwrite() raises an error that the computer gets as a failed write.
        self._map = mmap.mmap(descriptor, _map_bytes(size_bytes), access=mmap.ACCESS_READ)
        self._map_file: int | None = descriptor if writable else None
        if not writable:
            os.close(descriptor)

    @classmethod
    def create(cls, folder: Path, size_bytes: int) -> Layer:
        """Make an empty layer, replacing whatever is in the folder."""
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        for name, length in (("data", size_bytes), ("map", _map_bytes(size_bytes))):
            descriptor = os.open(folder / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.ftruncate(descriptor, length)
            os.close(descriptor)
        return cls(folder, size_bytes, writable=True)

    def close(self) -> None:
        self._map.close()
        if self._map_file is not None:
            os.close(self._map_file)
        os.close(self._data)

    def runs(self, start: int, end: int) -> Iterator[tuple[int, int, bool]]:
        """Split a range of bytes into parts that this layer has, or does not have."""
        first, last = start // BLOCK_BYTES, (end - 1) // BLOCK_BYTES + 1
        bits = int.from_bytes(self._map[first // 8:(last + 7) // 8], "little") >> first % 8
        bits &= (1 << (last - first)) - 1
        block = first
        while block < last:
            present = bool(bits & 1)
            # The lowest bit that differs from the first one ends the run.
            other = ~bits if present else bits
            count = (other & -other).bit_length() - 1 if other else last - block
            next_block = min(block + count, last)
            yield max(start, block * BLOCK_BYTES), min(end, next_block * BLOCK_BYTES), present
            bits >>= count
            block = next_block

    def read(self, offset: int, length: int) -> bytes:
        data = os.pread(self._data, length, offset)
        if len(data) != length:
            raise OSError(f"{self.folder} is shorter than its disk")
        return data

    def write_blocks(self, offset: int, data: memoryview) -> None:
        """Write whole blocks, then record that they are here."""
        end = offset + len(data)
        while data:
            written = os.pwrite(self._data, data, end - len(data))
            data = data[written:]
        first, last = offset // BLOCK_BYTES, end // BLOCK_BYTES
        place = slice(first // 8, (last + 7) // 8)
        bits = ((1 << (last - first)) - 1) << first % 8
        old = self._map[place]
        new = (int.from_bytes(old, "little") | bits).to_bytes(len(old), "little")
        if os.pwrite(self._map_file, new, place.start) != len(new):
            raise OSError(f"{self.folder} is full")

    def flush(self) -> None:
        _sync(self._data)
        if self._map_file is not None:
            _sync(self._map_file)

    def absorb(self, upper: Layer, size_bytes: int) -> None:
        """Copy every block of the layer above into this one."""
        for start in range(0, size_bytes, COPY_BYTES):
            for first, end, present in upper.runs(start, min(start + COPY_BYTES, size_bytes)):
                if present:
                    self.write_blocks(first, memoryview(upper.read(first, end - first)))
        self.flush()


def _sync(descriptor: int) -> None:
    """Make sure that a file is really on the drive. On macOS, fsync stops at the drive's own cache."""
    if hasattr(fcntl, "F_FULLFSYNC"):
        fcntl.fcntl(descriptor, fcntl.F_FULLFSYNC)
    else:
        os.fsync(descriptor)


def _map_bytes(size_bytes: int) -> int:
    return (size_bytes // BLOCK_BYTES + 7) // 8


class LayeredDisk:
    """What one computer sees as a disk. Only its top layer is written to."""

    def __init__(self, layers: Sequence[Layer], size_bytes: int, is_kept: bool = True) -> None:
        """`is_kept` says that the top layer has to survive a power cut of this server."""
        if size_bytes % BLOCK_BYTES:
            raise ValueError(f"The size of a disk must be a multiple of {BLOCK_BYTES} bytes")
        self._layers = tuple(layers)
        self.size_bytes = size_bytes
        self._is_kept = is_kept

    def close(self) -> None:
        for layer in self._layers:
            layer.close()

    def read(self, offset: int, length: int) -> bytes | bytearray:
        top = len(self._layers) - 1
        # Most reads lie in one layer, and then nothing needs to be put together.
        for depth in range(top, -1, -1):
            runs = self._layers[depth].runs(offset, offset + length)
            _, end, present = next(runs)
            if end != offset + length:
                break
            if present:
                return self._layers[depth].read(offset, length)
        buffer = bytearray(length)
        self._fill(memoryview(buffer), offset, top)
        return buffer

    def _fill(self, view: memoryview, offset: int, depth: int) -> None:
        """Fill `view`, which holds zeros, from the layer at `depth` and those below it."""
        if depth < 0:
            return
        for start, end, present in self._layers[depth].runs(offset, offset + len(view)):
            part = view[start - offset:end - offset]
            if present:
                part[:] = self._layers[depth].read(start, end - start)
            else:
                self._fill(part, start, depth - 1)

    def write(self, offset: int, data: memoryview) -> None:
        end = offset + len(data)
        first_whole = -(-offset // BLOCK_BYTES) * BLOCK_BYTES
        last_whole = end // BLOCK_BYTES * BLOCK_BYTES
        if first_whole > last_whole:  # Everything lies inside one block.
            return self._write_part(offset, data)
        if offset < first_whole:
            self._write_part(offset, data[:first_whole - offset])
        if first_whole < last_whole:
            self._layers[-1].write_blocks(first_whole, data[first_whole - offset:last_whole - offset])
        if last_whole < end:
            self._write_part(last_whole, data[last_whole - offset:])

    def _write_part(self, offset: int, data: memoryview) -> None:
        """Write less than a block, together with the rest of that block from the layers below."""
        start = offset // BLOCK_BYTES * BLOCK_BYTES
        block = bytearray(self.read(start, BLOCK_BYTES))
        block[offset - start:offset - start + len(data)] = data
        self._layers[-1].write_blocks(start, memoryview(block))

    def flush(self) -> None:
        if self._is_kept:
            self._layers[-1].flush()
