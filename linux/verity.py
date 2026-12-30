"""Append a dm-verity hash tree to an image, so that Linux checks every block it reads from it.

The format is that of `veritysetup format --no-superblock --salt=- --hash=sha256` with 4 KiB
blocks: version 1, no salt, and the tree straight after the data on the same file. The levels are
stored from the top down, as the kernel's drivers/md/dm-verity-target.c expects. The small Linux
opens the image with the table that `Verity.table()` gives, and a single changed bit of the image
then makes reading that block fail.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from squashfs import padded_size

BLOCK_SIZE = 4096
HASH = "sha256"
DIGEST_SIZE = hashlib.sha256().digest_size
HASHES_PER_BLOCK = BLOCK_SIZE // DIGEST_SIZE
SECTOR_SIZE = 512


class VerityError(Exception):
    pass


@dataclass(frozen=True)
class Verity:
    root_hash: str
    data_blocks: int
    """4 KiB blocks of the image itself; the hash tree starts at this block."""

    def table(self, device: str) -> str:
        """The device-mapper table for `device`, which holds the image with its tree."""
        return (f"0 {self.data_blocks * BLOCK_SIZE // SECTOR_SIZE} verity 1 {device} {device} {BLOCK_SIZE} "
                f"{BLOCK_SIZE} {self.data_blocks} {self.data_blocks} {HASH} {self.root_hash} -")


def _hash_blocks(blocks: bytes) -> bytes:
    """The digests of each block in `blocks`, packed into hash blocks padded with zeros."""
    digests = b"".join(hashlib.sha256(blocks[offset:offset + BLOCK_SIZE]).digest()
                       for offset in range(0, len(blocks), BLOCK_SIZE))
    return digests + b"\0" * (-len(digests) % BLOCK_SIZE)


def hash_tree(data: bytes) -> tuple[bytes, list[bytes]]:
    """The root digest of `data`, a whole number of blocks, and the levels of its tree, lowest first."""
    if not data or len(data) % BLOCK_SIZE:
        raise VerityError(f"The image is {len(data)} bytes, not a whole number of {BLOCK_SIZE}-byte blocks.")
    levels: list[bytes] = []
    current = data
    while len(current) > BLOCK_SIZE:
        current = _hash_blocks(current)
        levels.append(current)
    return hashlib.sha256(current).digest(), levels


def describe(image: Path) -> Verity:
    """What opening an image that append_hash_tree() wrote needs; it fails unless the tree matches the data."""
    contents = image.read_bytes()
    size = padded_size(image)
    root, levels = hash_tree(contents[:size])
    if contents[size:] != b"".join(reversed(levels)):
        raise VerityError(f"{image} has no hash tree that matches its contents.")
    return Verity(root.hex(), size // BLOCK_SIZE)


def append_hash_tree(image: Path) -> Verity:
    """Add the tree to the end of `image`, and return what opening it needs."""
    data = image.read_bytes()
    root, levels = hash_tree(data)
    with image.open("ab") as file:
        for level in reversed(levels):
            file.write(level)
    return Verity(root.hex(), len(data) // BLOCK_SIZE)
