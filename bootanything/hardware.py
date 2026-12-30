"""What is inside each computer, as its boot menu reports it, and what changed since its last start.

Boot-Anything's iPXE has a `hardware` command (ipxe/hardware.c) that posts a short text report:

    boot-anything-hardware 1
    system<TAB>maker=Dell Inc.<TAB>model=OptiPlex 7010<TAB>serial=ABC123
    memory<TAB>slot=DIMM A1<TAB>size_mb=8192<TAB>type=DDR4<TAB>speed_mts=3200<TAB>maker=Kingston
    disk<TAB>bus=nvme<TAB>model=...<TAB>serial=...<TAB>bytes=512110190592<TAB>content=gpt<TAB>health=ok
    nic<TAB>mac=52:54:00:12:34:56<TAB>pci=8086:15b8<TAB>link=up<TAB>boot=1
    end

Anybody on the network can post one, so a report is limited in size, checked strictly, and rejected
as a whole when anything in it is out of place. Only the latest report of each computer is kept, with
the changes from the one before.
"""

from __future__ import annotations

import enum
import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from collections.abc import Callable
from typing import Any, TypeVar
from urllib.parse import parse_qs

log = logging.getLogger(__name__)

HEADER = "boot-anything-hardware 1"
MAX_REPORT_BYTES = 32_768
"""Twice what the iPXE command writes at most."""
MAX_RECORDS = 200
MAX_ITEMS = 32
"""Most processors, memory slots, disks or network adapters in one report."""
MAX_VALUE = 64
MAX_NUMBER = 2**64 - 1
MAX_COMPUTERS = 500
"""Reports kept; the oldest goes first, so that nobody can fill the disk with made-up computers."""
MAC = re.compile(r"[0-9a-f]{2}(?::[0-9a-f]{2}){5}")
KEY = re.compile(r"[a-z_]{1,20}")
PCI_ID = re.compile(r"[0-9a-f]{4}:[0-9a-f]{4}")
SYSTEM_RECORDS = {
    "system": {"maker": "maker", "model": "model", "serial": "serial", "uuid": "uuid", "sku": "sku", "family": "family"},
    "board": {"maker": "board_maker", "model": "board_model", "serial": "board_serial"},
    "bios": {"vendor": "bios_vendor", "version": "bios_version", "date": "bios_date"},
}
"""The fields of these records that go into System, and their names there."""


class ReportError(ValueError):
    """A report that cannot be used. The message says why, for the log."""


class Content(enum.Enum):
    """What the first 64 kB of a disk hold."""

    GPT = "gpt"
    MBR = "mbr"
    EMPTY = "empty"
    """Only zeros: no partitions and no file system."""
    DATA = "data"
    """Something that is neither empty nor a partition table, such as a file system without partitions."""
    UNKNOWN = "unknown"
    """Not read: a USB disk, a firmware error, or no time left."""


class Health(enum.Enum):
    OK = "ok"
    FAILING = "failing"
    UNKNOWN = "unknown"


class Severity(enum.Enum):
    WARNING = "warning"
    """Something is gone or failing."""
    NOTE = "note"
    """Something was added, replaced or updated."""


@dataclass(frozen=True)
class System:
    maker: str = ""
    model: str = ""
    serial: str = ""
    uuid: str = ""
    sku: str = ""
    family: str = ""
    board_maker: str = ""
    board_model: str = ""
    board_serial: str = ""
    bios_vendor: str = ""
    bios_version: str = ""
    bios_date: str = ""


@dataclass(frozen=True)
class Processor:
    model: str
    socket: str = ""
    cores: int = 0
    threads: int = 0
    max_mhz: int = 0


@dataclass(frozen=True)
class MemoryModule:
    slot: str
    bank: str = ""
    size_mb: int = 0
    kind: str = ""
    """DDR4, DDR5 and so on."""
    speed_mts: int = 0
    maker: str = ""
    part: str = ""
    serial: str = ""

    @property
    def place(self) -> str:
        return self.slot or self.bank or "an unnamed slot"


@dataclass(frozen=True)
class Disk:
    bus: str
    size_bytes: int
    block_bytes: int = 512
    is_removable: bool = False
    model: str = ""
    serial: str = ""
    firmware: str = ""
    namespace: int = 0
    media: str = ""
    """ssd or hdd, when the disk says."""
    rpm: int = 0
    content: Content = Content.UNKNOWN
    health: Health = Health.UNKNOWN
    warning_bits: int = 0
    """NVMe critical warning bits; any of them means trouble."""
    temperature_c: int | None = None
    used_pct: int | None = None
    """NVMe estimate of the wear, which can pass 100."""
    spare_pct: int | None = None
    power_on_hours: int | None = None
    media_errors: int | None = None
    is_probed: bool = True
    """False when the menu had no time left to ask the disk for its name and health."""

    @property
    def is_internal(self) -> bool:
        """Built in, so a possible place for an installed system; USB disks and card readers are not."""
        return not self.is_removable and self.bus != "usb"

    @property
    def name(self) -> str:
        return self.model or f"{self.bus.upper()} disk"

    def describe(self) -> str:
        """A short name that tells disks apart, such as "Samsung 980 (500 GB, serial S64D)"."""
        serial = f", serial {self.serial}" if self.serial else ""
        return f"{self.name} ({format_bytes(self.size_bytes)}{serial})"


@dataclass(frozen=True)
class NetworkAdapter:
    mac: str
    pci: str = ""
    """Vendor and device, such as 8086:15b8."""
    link: str = "unknown"
    is_boot: bool = False


@dataclass(frozen=True)
class Report:
    system: System = System()
    processors: tuple[Processor, ...] = ()
    memory: tuple[MemoryModule, ...] = ()
    """Slots with a module in them."""
    empty_slots: int = 0
    disks: tuple[Disk, ...] = ()
    adapters: tuple[NetworkAdapter, ...] = ()
    probe_ms: int = 0
    is_truncated: bool = False

    @property
    def memory_mb(self) -> int:
        return sum(module.size_mb for module in self.memory)

    @property
    def internal_disks(self) -> tuple[Disk, ...]:
        return tuple(disk for disk in self.disks if disk.is_internal)


@dataclass(frozen=True)
class Change:
    severity: Severity
    text: str


@dataclass(frozen=True)
class Entry:
    """The latest report of one computer."""

    report: Report
    received_at: float
    """Wall-clock time."""
    changes: tuple[Change, ...] = ()
    """Differences from the report before, empty for the first one."""
    text: str = field(default="", repr=False)


def format_bytes(size: int) -> str:
    """Disk sizes the way makers print them: 1000-based."""
    if size >= 10**12:
        return f"{size / 10**12:.1f} TB"
    return f"{round(size / 10**9)} GB"


def format_mb(size_mb: int) -> str:
    """Memory sizes: 1024-based."""
    return f"{size_mb / 1024:g} GB" if size_mb >= 1024 else f"{size_mb} MB"


# Reading a report


def form_text(body: bytes) -> str:
    """The report's text in the body of the menu's POST request, which is the form field "report"."""
    if len(body) > 3 * MAX_REPORT_BYTES:  # URL encoding can triple the size.
        raise ReportError("The report is too large.")
    try:
        fields = parse_qs(body.decode("ascii"), strict_parsing=True, max_num_fields=4)
    except (UnicodeDecodeError, ValueError) as error:
        raise ReportError(f"The report is not a form: {error}") from error
    values = fields.get("report", [])
    if len(values) != 1:
        raise ReportError("The form has no report.")
    return values[0]


def _text(value: str) -> str:
    if len(value) > MAX_VALUE or not all(" " <= character <= "~" for character in value):
        raise ReportError(f"A value is too long or holds unusual characters: {value[:20]!r}")
    return value


def _number(value: str) -> int:
    if not value.isdigit() or len(value) > 20 or int(value) > MAX_NUMBER:
        raise ReportError(f"Not a number: {value[:20]!r}")
    return int(value)


def _fields(parts: list[str]) -> dict[str, str]:
    fields: dict[str, str] = {}
    for part in parts:
        key, equals, value = part.partition("=")
        if not equals or not KEY.fullmatch(key) or key in fields:
            raise ReportError(f"A field is malformed: {part[:30]!r}")
        fields[key] = _text(value)
    return fields


def _optional_number(fields: dict[str, str], key: str) -> int | None:
    return _number(fields[key]) if key in fields else None


Choice = TypeVar("Choice", Content, Health)
Item = TypeVar("Item")


def _choice(kind: type[Choice], fields: dict[str, str], key: str) -> Choice:
    try:
        return kind(fields.get(key, "unknown"))
    except ValueError as error:
        raise ReportError(f"Unknown {key}: {fields[key]!r}") from error


def _disk(fields: dict[str, str]) -> Disk:
    return Disk(
        bus=fields.get("bus", "other"),
        size_bytes=_number(fields.get("bytes", "0")),
        block_bytes=_number(fields.get("block", "512")),
        is_removable=fields.get("removable") == "1",
        model=fields.get("model", ""),
        serial=fields.get("serial", ""),
        firmware=fields.get("firmware", ""),
        namespace=_number(fields.get("namespace", "0")),
        media=fields.get("media", ""),
        rpm=_number(fields.get("rpm", "0")),
        content=_choice(Content, fields, "content"),
        health=_choice(Health, fields, "health"),
        warning_bits=_number(fields.get("warning", "0")),
        temperature_c=_optional_number(fields, "temp_c"),
        used_pct=_optional_number(fields, "used_pct"),
        spare_pct=_optional_number(fields, "spare_pct"),
        power_on_hours=_optional_number(fields, "hours"),
        media_errors=_optional_number(fields, "media_errors"),
        is_probed=fields.get("probe") != "skipped",
    )


def _adapter(fields: dict[str, str]) -> NetworkAdapter:
    mac, pci = fields.get("mac", ""), fields.get("pci", "")
    if not MAC.fullmatch(mac) or (pci and not PCI_ID.fullmatch(pci)):
        raise ReportError(f"A network adapter is malformed: {mac!r}")
    return NetworkAdapter(mac=mac, pci=pci, link=fields.get("link", "unknown"), is_boot=fields.get("boot") == "1")


def _module(fields: dict[str, str]) -> MemoryModule:
    return MemoryModule(
        slot=fields.get("slot", ""), bank=fields.get("bank", ""), size_mb=_number(fields.get("size_mb", "0")),
        kind=fields.get("type", ""), speed_mts=_number(fields.get("speed_mts", "0")),
        maker=fields.get("maker", ""), part=fields.get("part", ""), serial=fields.get("serial", ""),
    )


def _processor(fields: dict[str, str]) -> Processor:
    return Processor(
        model=fields.get("model", ""), socket=fields.get("socket", ""), cores=_number(fields.get("cores", "0")),
        threads=_number(fields.get("threads", "0")), max_mhz=_number(fields.get("max_mhz", "0")),
    )


def _records(text: str) -> tuple[list[tuple[str, dict[str, str]]], dict[str, str]]:
    """The records between the header and the end line, and the end line's fields."""
    if len(text) > MAX_REPORT_BYTES:
        raise ReportError("The report is too large.")
    lines = text.replace("\r", "").split("\n")
    if lines[0] != HEADER:
        raise ReportError("The report does not start with its header. Is the boot menu's iPXE up to date?")
    records = []
    for line in lines[1:]:
        name, *parts = line.split("\t")
        if name == "end":
            return records, _fields(parts)
        if len(records) >= MAX_RECORDS:
            raise ReportError("The report has too many lines.")
        records.append((name, _fields(parts)))
    raise ReportError("The report ends early; the network may have cut it off.")


def _add(items: list[Item], item: Item) -> None:
    if len(items) >= MAX_ITEMS:
        raise ReportError(f"The report lists more than {MAX_ITEMS} of something; no computer has that many.")
    items.append(item)


def parse_report(text: str) -> Report:
    """Check a report and read it. Raises ReportError for anything out of place."""
    records, end = _records(text)
    system: dict[str, str] = {}
    processors: list[Processor] = []
    modules: list[MemoryModule] = []
    disks: list[Disk] = []
    adapters: list[NetworkAdapter] = []
    probe_ms = 0
    for name, fields in records:
        if name in SYSTEM_RECORDS:
            for key, value in fields.items():
                if key in SYSTEM_RECORDS[name]:
                    system.setdefault(SYSTEM_RECORDS[name][key], value)
        elif name == "cpu":
            _add(processors, _processor(fields))
        elif name == "memory":
            _add(modules, _module(fields))
        elif name == "disk":
            _add(disks, _disk(fields))
        elif name == "nic":
            _add(adapters, _adapter(fields))
        elif name == "probe":
            probe_ms = _number(fields.get("ms", "0"))
        # Other records come from a newer iPXE; skipping them keeps old servers working.
    return Report(
        system=System(**system),
        processors=tuple(processors),
        memory=tuple(module for module in modules if module.size_mb),
        empty_slots=sum(1 for module in modules if not module.size_mb),
        disks=tuple(disks),
        adapters=tuple(adapters),
        probe_ms=probe_ms,
        is_truncated=end.get("truncated") == "1",
    )


# Comparing two reports


def _slot_keys(modules: tuple[MemoryModule, ...]) -> dict[tuple[str, str, int], MemoryModule]:
    """Modules by slot. Some firmware names every slot the same, so the position among equals counts too."""
    keys: dict[tuple[str, str, int], MemoryModule] = {}
    for module in modules:
        number = sum(1 for slot, bank, _ in keys if (slot, bank) == (module.slot, module.bank))
        keys[(module.slot, module.bank, number)] = module
    return keys


def _module_text(module: MemoryModule) -> str:
    words = [format_mb(module.size_mb), module.kind, module.maker, module.part]
    return " ".join(word for word in words if word)


def _compare_memory(old: Report, new: Report) -> list[Change]:
    changes = []
    before, after = _slot_keys(old.memory), _slot_keys(new.memory)
    for key, module in before.items():
        if key not in after:
            changes.append(Change(Severity.WARNING, f"The memory module in {module.place} ({_module_text(module)}) "
                                  "is missing."))
        elif (after[key].size_mb, after[key].part, after[key].serial) != (module.size_mb, module.part, module.serial):
            changes.append(Change(Severity.NOTE, f"The memory module in {module.place} was replaced: "
                                  f"{_module_text(module)} is now {_module_text(after[key])}."))
    for key, module in after.items():
        if key not in before:
            changes.append(Change(Severity.NOTE, f"A memory module was added in {module.place} "
                                  f"({_module_text(module)})."))
    if new.memory_mb < old.memory_mb:
        changes.append(Change(Severity.WARNING, f"Memory went down from {format_mb(old.memory_mb)} to "
                              f"{format_mb(new.memory_mb)}."))
    return changes


def _pair_disks(old: tuple[Disk, ...], new: tuple[Disk, ...]) -> tuple[list[tuple[Disk, Disk]], list[Disk], list[Disk]]:
    """Match disks by serial number, or by bus and size when one of them has no serial number.

    Returns the pairs, the disks that are gone and the disks that are new.
    """
    gone, added, pairs = list(old), list(new), []
    for matches in (
        lambda a, b: bool(a.serial and b.serial) and (a.serial, a.namespace) == (b.serial, b.namespace),
        lambda a, b: not (a.serial and b.serial) and (a.bus, a.size_bytes) == (b.bus, b.size_bytes),
    ):
        for disk in list(gone):
            partner = next((other for other in added if matches(disk, other)), None)
            if partner is not None:
                pairs.append((disk, partner))
                gone.remove(disk)
                added.remove(partner)
    return pairs, gone, added


def _compare_disk(old: Disk, new: Disk) -> list[Change]:
    changes = []
    if new.health is Health.FAILING and old.health is not Health.FAILING:
        changes.append(Change(Severity.WARNING, f"{new.describe()} reports that it is failing. Copy what you need "
                              "from it and replace it."))
    if new.media_errors and old.media_errors is not None and new.media_errors > old.media_errors:
        changes.append(Change(Severity.WARNING, f"{new.describe()} found {new.media_errors - old.media_errors} "
                              "new damaged areas."))
    if old.size_bytes != new.size_bytes:
        changes.append(Change(Severity.NOTE, f"{new.describe()} was {format_bytes(old.size_bytes)} before."))
    return changes


def _compare_disks(old: Report, new: Report) -> list[Change]:
    if old.disks and not new.disks:
        return [Change(Severity.WARNING, "No disks were found this time. A disk may be gone, or the firmware did not "
                       "start it before the network start: turn off Fast Boot in the BIOS settings.")]
    pairs, gone, added = _pair_disks(old.disks, new.disks)
    changes = [Change(Severity.WARNING, f"The disk {disk.describe()} is gone.") for disk in gone]
    changes += [Change(Severity.NOTE, f"A disk was added: {disk.describe()}.") for disk in added]
    for before, after in pairs:
        changes += _compare_disk(before, after)
    return changes


def _compare_system(old: Report, new: Report) -> list[Change]:
    changes = []
    if old.system.serial and new.system.serial and old.system.serial != new.system.serial:
        # Reports are kept by network adapter, which can move, such as a USB adapter.
        changes.append(Change(Severity.NOTE, f"This network adapter is now in another computer: serial number "
                              f"{new.system.serial}, before {old.system.serial}."))
    if old.system.bios_version and old.system.bios_version != new.system.bios_version:
        changes.append(Change(Severity.NOTE, f"The BIOS changed from version {old.system.bios_version} to "
                              f"{new.system.bios_version or 'unknown'}."))
    before = sorted(processor.model for processor in old.processors)
    after = sorted(processor.model for processor in new.processors)
    if before and before != after:
        changes.append(Change(Severity.WARNING if len(after) < len(before) else Severity.NOTE,
                              f"The processor changed from {', '.join(before)} to {', '.join(after) or 'none'}."))
    return changes


def compare(old: Report, new: Report) -> tuple[Change, ...]:
    """What changed from one start to the next, warnings first."""
    changes = _compare_system(old, new) + _compare_memory(old, new) + _compare_disks(old, new)
    return tuple(sorted(changes, key=lambda change: change.severity is not Severity.WARNING))


# Keeping reports


class HardwareStore:
    """The latest report of each computer, one file per network adapter in `folder`."""

    def __init__(self, folder: Path, clock: Callable[[], float] = time.time) -> None:
        self._folder = folder
        self._clock = clock
        self._lock = threading.Lock()

    def _path(self, mac: str) -> Path:
        if not MAC.fullmatch(mac):
            raise ValueError(f"Not a network address: {mac!r}")
        return self._folder / f"{mac.replace(':', '-')}.json"

    def record(self, mac: str, report_text: str) -> Entry:
        """Check and keep a report, compared with the one before. Raises ReportError if it is no good."""
        report = parse_report(report_text)
        with self._lock:
            previous = self.get(mac)
            changes = compare(previous.report, report) if previous else ()
            entry = Entry(report, self._clock(), changes, report_text)
            self._write(mac, entry)
        for change in changes:
            log.info("Hardware of %s: %s", mac, change.text)
        return entry

    def get(self, mac: str) -> Entry | None:
        """The latest report, or None if there is none or it cannot be read."""
        path = self._path(mac)
        try:
            saved = json.loads(path.read_text())
            return Entry(
                parse_report(saved["text"]), float(saved["received_at"]),
                tuple(Change(Severity(change["severity"]), str(change["text"])) for change in saved["changes"]),
                saved["text"])
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError) as error:
            log.warning("Ignoring the stored hardware report %s: %s", path, error)
            return None

    def _write(self, mac: str, entry: Entry) -> None:
        self._folder.mkdir(parents=True, exist_ok=True)
        path = self._path(mac)
        if not path.exists():
            self._make_room()
        saved = {"text": entry.text, "received_at": entry.received_at,
                 "changes": [{"severity": c.severity.value, "text": c.text} for c in entry.changes]}
        new = path.with_suffix(".new")
        new.write_text(json.dumps(saved))
        # The file's time is the report's, which decides which computer goes first when the folder is full.
        os.utime(new, (entry.received_at, entry.received_at))
        os.replace(new, path)

    def _make_room(self) -> None:
        stored = sorted(self._folder.glob("*.json"), key=lambda path: (path.stat().st_mtime, path.name))
        for path in stored[:max(0, len(stored) - MAX_COMPUTERS + 1)]:
            path.unlink()

    def summary(self, mac: str) -> dict[str, Any] | None:
        """What the dashboard shows of a computer's hardware, or None before its first report."""
        entry = self.get(mac)
        return describe(entry) if entry else None

    def macs(self) -> tuple[str, ...]:
        """The network addresses of the computers with a stored report."""
        names = (path.stem.replace("-", ":") for path in self._folder.glob("*.json"))
        return tuple(sorted(name for name in names if MAC.fullmatch(name)))


def describe(entry: Entry) -> dict[str, Any]:
    """A report as JSON for the website, with sizes already written out."""
    report, system = entry.report, entry.report.system
    bios = " ".join(part for part in (system.bios_vendor, system.bios_version) if part)
    return {
        "received_at": entry.received_at,
        "maker": system.maker,
        "model": system.model,
        "serial": system.serial,
        "board": " ".join(part for part in (system.board_maker, system.board_model) if part),
        "bios": f"{bios} ({system.bios_date})" if bios and system.bios_date else bios,
        "processors": [
            {"model": p.model, "cores": p.cores, "threads": p.threads} for p in report.processors],
        "memory": format_mb(report.memory_mb) if report.memory_mb else "",
        "modules": [
            {"slot": m.place, "size": format_mb(m.size_mb), "kind": m.kind, "speed_mts": m.speed_mts,
             "maker": m.maker, "part": m.part, "serial": m.serial} for m in report.memory],
        "empty_slots": report.empty_slots,
        "disks": [
            {"name": d.name, "bus": d.bus, "serial": d.serial, "size": format_bytes(d.size_bytes),
             "health": d.health.value, "content": d.content.value, "temperature_c": d.temperature_c,
             "used_pct": d.used_pct, "power_on_hours": d.power_on_hours, "is_internal": d.is_internal}
            for d in report.disks],
        "adapters": [{"mac": a.mac, "pci": a.pci, "link": a.link, "is_boot": a.is_boot} for a in report.adapters],
        "is_complete": not report.is_truncated and all(d.is_probed for d in report.disks),
        "changes": [{"severity": c.severity.value, "text": c.text} for c in entry.changes],
    }
