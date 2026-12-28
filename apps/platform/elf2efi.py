"""Convert an app, linked as a position-independent ELF file with app.ld, into a UEFI program.

UEFI loads PE32+ files, and any GNU toolchain for x86-64 writes ELF. The ELF file holds three
parts that matter: code (.text), data (.data, with .bss zeroed after it) and the list of places
that need the load address added (.rela.dyn, all of type R_X86_64_RELATIVE). The PE32+ file gets
the same parts at the same addresses, and the list becomes its base relocations.

    python3 elf2efi.py app.elf app.efi
"""

from __future__ import annotations

import struct
import sys
from dataclasses import dataclass
from pathlib import Path

PAGE = 0x1000
FILE_ALIGNMENT = 0x200
ELF_MAGIC = b"\x7fELF"
ELFCLASS64 = 2
EM_X86_64 = 62
SHT_NOBITS = 8
R_X86_64_NONE = 0
R_X86_64_RELATIVE = 8
RELA_SIZE = 24

PE_MACHINE_X86_64 = 0x8664
PE_EXECUTABLE = 0x0002 | 0x0020 | 0x0200  # executable, large addresses, no debug information
PE32_PLUS = 0x20B
SUBSYSTEM_EFI_APPLICATION = 10
DLL_DYNAMIC_BASE = 0x0040
DLL_NX_COMPAT = 0x0100
DIRECTORY_BASE_RELOCATION = 5
DIRECTORY_COUNT = 16
REL_BASED_ABSOLUTE = 0
REL_BASED_DIR64 = 10
CODE = 0x00000020 | 0x20000000 | 0x40000000  # code, execute, read
DATA = 0x00000040 | 0x40000000 | 0x80000000  # initialised data, read, write
RELOCATIONS = 0x00000040 | 0x02000000 | 0x40000000  # initialised data, discardable, read
DOS_HEADER_SIZE = 0x40
COFF_HEADER_SIZE = 20
OPTIONAL_HEADER_SIZE = 112 + 8 * DIRECTORY_COUNT
SECTION_HEADER_SIZE = 40


class ConversionError(Exception):
    """The ELF file cannot become a UEFI program; the message says why."""


@dataclass(frozen=True)
class ElfSection:
    name: str
    address: int
    data: bytes
    size: int


@dataclass(frozen=True)
class PeSection:
    name: bytes
    address: int
    data: bytes
    memory_size: int
    flags: int


def align(value: int, alignment: int) -> int:
    return (value + alignment - 1) // alignment * alignment


def read_elf(elf: bytes) -> tuple[int, dict[str, ElfSection]]:
    """The entry point and the sections by name."""
    if elf[:4] != ELF_MAGIC or elf[4] != ELFCLASS64:
        raise ConversionError("not a 64-bit ELF file")
    machine, = struct.unpack_from("<H", elf, 18)
    if machine != EM_X86_64:
        raise ConversionError("not built for x86-64")
    entry, = struct.unpack_from("<Q", elf, 24)
    section_offset, = struct.unpack_from("<Q", elf, 40)
    entry_size, count, names_index = struct.unpack_from("<HHH", elf, 58)
    headers = [struct.unpack_from("<IIQQQQIIQQ", elf, section_offset + i * entry_size) for i in range(count)]
    names_offset = headers[names_index][4]
    sections = {}
    for name_offset, kind, _flags, address, offset, size, *_rest in headers:
        end = elf.index(b"\0", names_offset + name_offset)
        name = elf[names_offset + name_offset:end].decode()
        data = b"" if kind == SHT_NOBITS else elf[offset:offset + size]
        sections[name] = ElfSection(name, address, data, size)
    return entry, sections


def relocation_addresses(rela: bytes) -> list[int]:
    """The addresses that need the load address added, from .rela.dyn."""
    addresses = []
    for offset in range(0, len(rela), RELA_SIZE):
        address, info, _addend = struct.unpack_from("<QQq", rela, offset)
        kind = info & 0xFFFFFFFF
        if kind == R_X86_64_RELATIVE:
            addresses.append(address)
        elif kind != R_X86_64_NONE:
            raise ConversionError(f"relocation type {kind} at {address:#x} is not supported; "
                                  "is everything compiled with -fpie?")
    return sorted(addresses)


def apply_addends(section: ElfSection, rela: bytes) -> bytes:
    """The section's contents with each relocated address written in, for a load address of 0.

    ELF keeps these values in the relocations, and PE expects them in place.
    """
    data = bytearray(section.data)
    for offset in range(0, len(rela), RELA_SIZE):
        address, info, addend = struct.unpack_from("<QQq", rela, offset)
        if info & 0xFFFFFFFF == R_X86_64_RELATIVE and section.address <= address < section.address + len(data):
            struct.pack_into("<q", data, address - section.address, addend)
    return bytes(data)


def base_relocations(addresses: list[int]) -> bytes:
    """PE base relocations: a block for each page, with an entry for each address in it."""
    blocks = []
    pages = sorted({address & ~(PAGE - 1) for address in addresses})
    for page in pages:
        entries = [REL_BASED_DIR64 << 12 | address - page for address in addresses if address & ~(PAGE - 1) == page]
        if len(entries) % 2:
            entries.append(REL_BASED_ABSOLUTE << 12)
        blocks.append(struct.pack("<II", page, 8 + 2 * len(entries)) + struct.pack(f"<{len(entries)}H", *entries))
    return b"".join(blocks)


def pe_sections(sections: dict[str, ElfSection]) -> list[PeSection]:
    for required in (".text", ".data"):
        if required not in sections:
            raise ConversionError(f"the ELF file has no {required} section; was it linked with app.ld?")
    text, data = sections[".text"], sections[".data"]
    bss = sections.get(".bss")
    rela = sections[".rela.dyn"].data if ".rela.dyn" in sections else b""
    addresses = relocation_addresses(rela)
    data_end = data.address + data.size
    if bss and bss.size:
        if bss.address < data_end:
            raise ConversionError(".bss must come after .data")
        data_end = bss.address + bss.size
    for address in addresses:
        if not text.address <= address < data_end:
            raise ConversionError(f"relocation at {address:#x} is outside the program")
    result = [
        PeSection(b".text", text.address, apply_addends(text, rela), text.size, CODE),
        PeSection(b".data", data.address, apply_addends(data, rela), data_end - data.address, DATA),
    ]
    if text.address + text.size > data.address or text.address < PAGE:
        raise ConversionError("the sections overlap; was it linked with app.ld?")
    if addresses:
        relocations = base_relocations(addresses)
        result.append(PeSection(b".reloc", align(data_end, PAGE), relocations, len(relocations), RELOCATIONS))
    return result


def write_pe(entry: int, sections: list[PeSection]) -> bytes:
    headers_size = align(DOS_HEADER_SIZE + 4 + COFF_HEADER_SIZE + OPTIONAL_HEADER_SIZE
                         + SECTION_HEADER_SIZE * len(sections), FILE_ALIGNMENT)
    image_size = align(max(section.address + section.memory_size for section in sections), PAGE)
    offsets = []
    offset = headers_size
    for section in sections:
        offsets.append(offset)
        offset += align(len(section.data), FILE_ALIGNMENT)

    def total(flags: int) -> int:
        return sum(align(len(section.data), FILE_ALIGNMENT) for section in sections if section.flags == flags)

    relocation = next((section for section in sections if section.flags == RELOCATIONS), None)
    directories = [(0, 0)] * DIRECTORY_COUNT
    if relocation:
        directories[DIRECTORY_BASE_RELOCATION] = (relocation.address, len(relocation.data))

    dos = bytearray(DOS_HEADER_SIZE)
    dos[0:2] = b"MZ"
    struct.pack_into("<I", dos, 0x3C, DOS_HEADER_SIZE)
    coff = struct.pack("<HHIIIHH", PE_MACHINE_X86_64, len(sections), 0, 0, 0, OPTIONAL_HEADER_SIZE, PE_EXECUTABLE)
    optional = struct.pack(
        "<HBBIIIII" "QIIHHHHHHIIIIHH" "QQQQII",
        PE32_PLUS, 0, 0, total(CODE), total(DATA) + total(RELOCATIONS), 0, entry, sections[0].address,
        0, PAGE, FILE_ALIGNMENT, 0, 0, 0, 0, 0, 0, 0, image_size, headers_size, 0,
        SUBSYSTEM_EFI_APPLICATION, DLL_DYNAMIC_BASE | DLL_NX_COMPAT,
        0x10000, 0x10000, 0x10000, 0x10000, 0, DIRECTORY_COUNT,
    ) + b"".join(struct.pack("<II", *directory) for directory in directories)
    table = b"".join(
        struct.pack("<8sIIIIIIHHI", section.name, section.memory_size, section.address,
                    align(len(section.data), FILE_ALIGNMENT), offsets[i], 0, 0, 0, 0, section.flags)
        for i, section in enumerate(sections)
    )
    headers = bytes(dos) + b"PE\0\0" + coff + optional + table
    body = b"".join(section.data.ljust(align(len(section.data), FILE_ALIGNMENT), b"\0") for section in sections)
    return headers.ljust(headers_size, b"\0") + body


def convert(elf: bytes) -> bytes:
    entry, sections = read_elf(elf)
    return write_pe(entry, pe_sections(sections))


def main() -> None:
    if len(sys.argv) != 3:
        sys.exit(__doc__.strip().splitlines()[-1].strip())
    source, target = Path(sys.argv[1]), Path(sys.argv[2])
    try:
        target.write_bytes(convert(source.read_bytes()))
    except ConversionError as error:
        sys.exit(f"{source}: {error}")


if __name__ == "__main__":
    main()
