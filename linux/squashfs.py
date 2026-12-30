"""Write a squashfs 4.0 file system with zstd blocks, in Python, so that no mksquashfs is needed.

Linux mounts the result read-only and reads only the blocks that programs ask for. Owners are root,
every date is SOURCE_DATE_EPOCH, and the same entries give the same bytes.

    write_squashfs({"bin": (S_IFDIR | 0o755, b""), "bin/sh": (S_IFLNK | 0o777, b"busybox"), ...}, path)

The layout follows the kernel's fs/squashfs and squashfs-tools' documentation: the superblock,
file data, inode table, directory table, and the table of owners. There are no fragments (every
file ends in a short block of its own), no extended attributes and no NFS export table.

zstd unpacks several times faster than gzip, which is time a starting program waits for. It needs
Python 3.14 for compression.zstd.
"""

from __future__ import annotations

import hashlib
import stat
import struct
from collections.abc import Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from compression import zstd

MAGIC = 0x73717368
BLOCK_SIZE = 128 * 1024
"""The default; must be a power of two from 4 KiB to 1 MiB."""
METADATA_SIZE = 8192
ZSTD = 6
LEVEL = 19
NO_FRAGMENTS = 0x0010
DUPLICATES = 0x0040
NO_XATTRS = 0x0200
METADATA_UNCOMPRESSED = 0x8000
DATA_UNCOMPRESSED = 1 << 24
NO_FRAGMENT = 0xFFFFFFFF
INVALID_TABLE = 0xFFFFFFFFFFFFFFFF
SUPERBLOCK_SIZE = 96
PAD_TO = 4096
"""Loop devices read whole 4 KiB sectors."""
MAX_ENTRIES_PER_HEADER = 256
MAX_NAME = 256
MAX_BASIC_DIRECTORY_SIZE = 0xFFFF

DIRECTORY, FILE, SYMLINK = 1, 2, 3
EXTENDED_DIRECTORY = 8


class SquashfsError(Exception):
    pass


@dataclass
class _Metadata:
    """A table of 8 KiB metadata blocks, compressed as they fill, so that positions are known at once."""

    output: bytearray = field(default_factory=bytearray)
    pending: bytearray = field(default_factory=bytearray)

    def position(self) -> tuple[int, int]:
        """The table offset of the current block, and the offset in it: what an inode reference holds."""
        return len(self.output), len(self.pending)

    def write(self, data: bytes) -> None:
        self.pending += data
        while len(self.pending) >= METADATA_SIZE:
            self._flush(bytes(self.pending[:METADATA_SIZE]))
            del self.pending[:METADATA_SIZE]

    def finish(self) -> bytes:
        if self.pending:
            self._flush(bytes(self.pending))
            self.pending.clear()
        return bytes(self.output)

    def _flush(self, block: bytes) -> None:
        packed = zstd.compress(block, LEVEL)
        if len(packed) < len(block):
            self.output += struct.pack("<H", len(packed)) + packed
        else:
            self.output += struct.pack("<H", len(block) | METADATA_UNCOMPRESSED) + block


@dataclass(frozen=True)
class _Data:
    start: int
    sizes: tuple[int, ...]

    @property
    def stored_bytes(self) -> int:
        return sum(size & ~DATA_UNCOMPRESSED for size in self.sizes)


@dataclass(frozen=True)
class Layout:
    used_bytes: int
    """The file system without its padding."""
    stored_bytes: Mapping[str, int]
    """What each file's data take in the image; 0 for a file that shares the data of an earlier one."""


def _compress_block(block: bytes) -> bytes:
    """The stored form of one data block: empty for zeros, compressed, or as it is."""
    if not block.strip(b"\0"):
        return b""
    packed = zstd.compress(block, LEVEL)
    return packed if len(packed) < len(block) else block


def _size_word(block: bytes, stored: bytes) -> int:
    if not stored:
        return 0
    return len(stored) if len(stored) < len(block) else len(stored) | DATA_UNCOMPRESSED


def _blocks(data: bytes, block_size: int) -> list[bytes]:
    return [data[offset:offset + block_size] for offset in range(0, len(data), block_size)]


def _children(paths: Sequence[str]) -> dict[str, list[str]]:
    """Each directory's entries by name, sorted bytewise as the kernel expects."""
    children: dict[str, list[str]] = {"": []}
    for path in paths:
        parent, _, name = path.rpartition("/")
        if len(name.encode()) > MAX_NAME:
            raise SquashfsError(f"{path}: the name is longer than {MAX_NAME} bytes.")
        children.setdefault(parent, []).append(name)
    for names in children.values():
        names.sort(key=str.encode)
    return children


def _check_tree(entries: Mapping[str, tuple[int, bytes]]) -> None:
    for path, (mode, _) in entries.items():
        if not path or path.startswith("/") or path.endswith("/"):
            raise SquashfsError(f"{path!r} is not a relative path.")
        parent = path.rpartition("/")[0]
        if parent and not stat.S_ISDIR(entries.get(parent, (0, b""))[0]):
            raise SquashfsError(f"{path}: its folder {parent} is missing.")
        if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode) or stat.S_ISLNK(mode)):
            raise SquashfsError(f"{path}: only files, folders and links are supported.")


def _post_order(children: dict[str, list[str]], folder: str = "") -> Iterator[str]:
    """Every path below `folder`, each folder after its contents, and `folder` itself last."""
    for name in children.get(folder, ()):
        path = f"{folder}/{name}" if folder else name
        if path in children:
            yield from _post_order(children, path)
        else:
            yield path
    yield folder


class _Writer:
    def __init__(self, entries: Mapping[str, tuple[int, bytes]], mtime: int, block_size: int) -> None:
        self.entries = entries
        self.mtime = mtime
        self.block_size = block_size
        self.children = _children(sorted(entries))
        for path, (mode, _) in entries.items():
            if stat.S_ISDIR(mode):
                self.children.setdefault(path, [])
        self.order = list(_post_order(self.children))
        self.numbers = {path: number for number, path in enumerate(self.order, 1)}
        self.inodes = _Metadata()
        self.directories = _Metadata()
        self.references: dict[str, tuple[int, int]] = {}

    def mode(self, path: str) -> int:
        return stat.S_IFDIR | 0o755 if path == "" else self.entries[path][0]

    def write_data(self, image: bytearray, first: Sequence[str]) -> tuple[dict[str, _Data], dict[str, int]]:
        """File contents, `first` in that order and then by path; identical files share their blocks.
        Return where each file's data are, and how many bytes each file added."""
        files = list(dict.fromkeys(path for path in first if path in self.entries and stat.S_ISREG(self.entries[path][0])))
        chosen = set(files)
        files += [path for path in sorted(self.entries) if stat.S_ISREG(self.entries[path][0]) and path not in chosen]
        written: dict[bytes, _Data] = {}
        result: dict[str, _Data] = {}
        added: dict[str, int] = {}
        with ThreadPoolExecutor() as pool:
            for path in files:
                data = self.entries[path][1]
                digest = hashlib.sha256(data).digest()
                added[path] = 0
                if digest not in written:
                    blocks = _blocks(data, self.block_size)
                    stored = list(pool.map(_compress_block, blocks))
                    written[digest] = _Data(len(image), tuple(_size_word(b, s) for b, s in zip(blocks, stored)))
                    added[path] = written[digest].stored_bytes
                    for part in stored:
                        image += part
                result[path] = written[digest]
        return result, added

    def header(self, kind: int, path: str) -> bytes:
        return struct.pack("<HHHHII", kind, stat.S_IMODE(self.mode(path)), 0, 0, self.mtime, self.numbers[path])

    def write_inode(self, path: str, body: bytes, kind: int) -> None:
        self.references[path] = self.inodes.position()
        self.inodes.write(self.header(kind, path) + body)

    def listing(self, folder: str) -> bytes:
        """Directory entries in runs that share one inode block and nearby inode numbers."""
        output = bytearray()
        run: list[tuple[str, str]] = []

        def flush() -> None:
            if not run:
                return
            block = self.references[run[0][1]][0]
            base = self.numbers[run[0][1]]
            output.extend(struct.pack("<III", len(run) - 1, block, base))
            for name, path in run:
                encoded = name.encode()
                output.extend(struct.pack("<HhHH", self.references[path][1], self.numbers[path] - base,
                                          self.basic_kind(path), len(encoded) - 1) + encoded)
            run.clear()

        for name in self.children[folder]:
            path = f"{folder}/{name}" if folder else name
            if run:
                block = self.references[run[0][1]][0]
                delta = self.numbers[path] - self.numbers[run[0][1]]
                if (self.references[path][0] != block or not -32768 <= delta <= 32767
                        or len(run) == MAX_ENTRIES_PER_HEADER):
                    flush()
            run.append((name, path))
        flush()
        return bytes(output)

    def basic_kind(self, path: str) -> int:
        mode = self.mode(path)
        return DIRECTORY if stat.S_ISDIR(mode) else SYMLINK if stat.S_ISLNK(mode) else FILE

    def write_directory(self, folder: str, parent: int) -> None:
        listing = self.listing(folder)
        block, offset = self.directories.position()
        self.directories.write(listing)
        size = len(listing) + 3  # The kernel counts "." and ".." as three bytes.
        links = 2 + sum(1 for name in self.children[folder] if f"{folder}/{name}".lstrip("/") in self.children)
        if size <= MAX_BASIC_DIRECTORY_SIZE:
            self.write_inode(folder, struct.pack("<IIHHI", block, links, size, offset, parent), DIRECTORY)
        else:
            self.write_inode(folder, struct.pack("<IIIIHHI", links, size, block, parent, 0, offset, NO_FRAGMENT),
                             EXTENDED_DIRECTORY)

    def write_tables(self, data: dict[str, _Data]) -> None:
        for path in self.order:
            mode, content = self.mode(path), b"" if path == "" else self.entries[path][1]
            if stat.S_ISDIR(mode):
                parent = self.numbers.get(path.rpartition("/")[0], len(self.order) + 1) if path else len(self.order) + 1
                self.write_directory(path, parent)
            elif stat.S_ISLNK(mode):
                self.write_inode(path, struct.pack("<II", 1, len(content)) + content, SYMLINK)
            else:
                stored = data[path]
                start = stored.start if content else 0
                if start > 0xFFFFFFFF or len(content) > 0xFFFFFFFF:
                    raise SquashfsError(f"{path}: files beyond 4 GB are not supported.")
                self.write_inode(path, struct.pack("<IIII", start, NO_FRAGMENT, 0, len(content))
                                 + b"".join(struct.pack("<I", size) for size in stored.sizes), FILE)


def padded_size(image: Path) -> int:
    """The size of the file system at the start of `image`, padded as write_squashfs() pads it;
    anything after that, such as a hash tree, is not part of it."""
    with image.open("rb") as file:
        superblock = file.read(SUPERBLOCK_SIZE)
    if len(superblock) < SUPERBLOCK_SIZE or struct.unpack_from("<I", superblock)[0] != MAGIC:
        raise SquashfsError(f"{image} is not a squashfs file system.")
    used = struct.unpack_from("<Q", superblock, 40)[0]
    return used + -used % PAD_TO


def write_squashfs(entries: Mapping[str, tuple[int, bytes]], output: Path, mtime: int,
                   first: Sequence[str] = (), block_size: int = BLOCK_SIZE) -> Layout:
    """Write `entries` (path without leading slash: full st_mode, and the contents or the link target)
    to `output`. The data of the files in `first` come first, in that order, so that reading the
    start of the image reads them."""
    if block_size & (block_size - 1) or not 4096 <= block_size <= 1 << 20:
        raise SquashfsError(f"The block size {block_size} is not a power of two from 4 KiB to 1 MiB.")
    _check_tree(entries)
    writer = _Writer(entries, mtime, block_size)
    image = bytearray(SUPERBLOCK_SIZE)
    data, added = writer.write_data(image, first)
    writer.write_tables(data)
    root_block, root_offset = writer.references[""]
    inode_table = len(image)
    image += writer.inodes.finish()
    directory_table = len(image)
    image += writer.directories.finish()
    ids = _Metadata()
    ids.write(struct.pack("<I", 0))
    id_blocks = len(image)
    image += ids.finish()
    id_table = len(image)
    image += struct.pack("<Q", id_blocks)
    used = len(image)
    image[:SUPERBLOCK_SIZE] = struct.pack(
        "<IIIIIHHHHHHQQQQQQQQ", MAGIC, len(writer.order), mtime, block_size, 0, ZSTD, block_size.bit_length() - 1,
        NO_FRAGMENTS | DUPLICATES | NO_XATTRS, 1, 4, 0, (root_block << 16) | root_offset, used, id_table,
        INVALID_TABLE, inode_table, directory_table, INVALID_TABLE, INVALID_TABLE)
    image += b"\0" * (-len(image) % PAD_TO)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(image)
    return Layout(used, added)
