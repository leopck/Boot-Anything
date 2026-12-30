"""A one-page hardware report of a PC, to share when selling, buying or repairing it.

The copy is built from fields that are explicitly allowed, never by removing fields from the full
report: the full report also holds free-form text, such as the changes since the start before, which
can name serial numbers. Serial numbers come in only when the person asks for them. Network
addresses and UUIDs never do, and neither do the changes.

Addresses, all behind the sign-in:

    /report?pc=MAC     sends the browser on to the PC's report page
    /report/ID         the page to print or save as PDF
    /report/ID.json    the same report as JSON; docs/fleet.md lists its fields

ID stands for the network address, so that browsers do not print the address in page footers.
What the person chooses on the page comes as query parameters: serials=1, memory_test=passed or
failed, and notes.
"""

from __future__ import annotations

import enum
import hashlib
import hmac
import html
import json
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from http import HTTPStatus
from typing import TypedDict
from urllib.parse import urlencode

from . import __version__
from .hardware import MAC, Disk, Entry, Health, HardwareStore, MemoryModule, Processor, Report, System, format_bytes, format_mb

FORMAT = "boot-anything-pc-report"
FORMAT_VERSION = 1
MAX_NOTES = 2000
STALE_AFTER_DAYS = 30
DAY_S = 86400
REPORT_ID = re.compile(r"/report/([0-9a-f]{16})(\.json)?")
PAGE_POLICY = ("default-src 'none'; style-src 'self'; script-src 'self'; font-src 'self'; img-src 'self' data:; "
               "form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
MEMORY_UNTESTED = "Memory: not tested by Boot-Anything. Sizes, types and speeds are what the firmware reports."
ALWAYS_UNTESTED = (
    "Disks: not read through or tested. Health, wear, hours and errors are what each disk says about itself.",
    "Processor and graphics: not tested under load.",
    "Battery: not part of this report.",
    "Screen, keyboard, touchpad, ports, sound, camera, Wi-Fi and Bluetooth: not tested.",
)


class ChoiceError(ValueError):
    """A choice on the report page that is out of place. The message says why."""


class MemoryTest(enum.Enum):
    """A memory test result that the person entered by hand."""

    PASSED = "passed"
    FAILED = "failed"


class HealthNow(enum.Enum):
    """What a disk says about itself at the time of the report."""

    FAILING = "failing"
    OK = "ok"
    """The disk reports no problem."""
    UNKNOWN = "unknown"
    """The disk did not say, as with most USB disks and RAID volumes."""
    NOT_ASKED = "not_asked"
    """The menu had no time left to ask it."""


@dataclass(frozen=True)
class Choices:
    """What the person chose on the report page."""

    include_serials: bool = False
    memory_test: MemoryTest | None = None
    notes: str = ""

    def query(self) -> str:
        """The choices as a query string, empty when nothing is chosen."""
        values = {"serials": "1" if self.include_serials else "",
                  "memory_test": self.memory_test.value if self.memory_test else "", "notes": self.notes}
        return urlencode({name: value for name, value in values.items() if value})


# The copy as JSON. Every field is listed here; a value that the PC did not report is null.


class _PcFields(TypedDict):
    maker: str | None
    model: str | None
    mainboard: str | None
    bios_version: str | None
    bios_date: str | None


class PcFields(_PcFields, total=False):
    # Only when serial numbers are included and the firmware reported one; the same for modules and disks.
    serial_number: str


class ProcessorFields(TypedDict):
    model: str | None
    cores: int | None
    threads: int | None
    max_mhz: int | None


class _ModuleFields(TypedDict):
    slot: str
    size_mb: int
    kind: str | None
    speed_mts: int | None
    maker: str | None
    part: str | None


class ModuleFields(_ModuleFields, total=False):
    serial_number: str


class MemoryFields(TypedDict):
    total_mb: int
    empty_slots: int
    modules: list[ModuleFields]


class _DiskFields(TypedDict):
    model: str | None
    bus: str
    size_bytes: int
    kind: str | None  # ssd or hdd
    rpm: int | None
    is_internal: bool
    health_now: str  # a HealthNow value
    wear_pct: int | None  # how much of its rated life the disk has used; can pass 100
    spare_pct: int | None
    power_on_hours: int | None
    media_errors: int | None  # damaged areas found over the disk's whole life, not a failure now by themselves
    temperature_c: int | None


class DiskFields(_DiskFields, total=False):
    serial_number: str


class ByHand(TypedDict):
    """What the person entered, which Boot-Anything did not check."""

    memory_test: str | None
    notes: str


class PcReport(TypedDict):
    format: str
    format_version: int
    boot_anything_version: str
    made_at: str
    report_received_at: str
    report_age_days: int
    includes_serial_numbers: bool
    is_complete: bool  # False when the menu left records out or did not ask every disk
    pc: PcFields
    processors: list[ProcessorFields]
    memory: MemoryFields
    disks: list[DiskFields]
    not_tested: list[str]
    entered_by_hand: ByHand


@dataclass(frozen=True)
class Answer:
    """What the server sends for a report address."""

    status: HTTPStatus
    content_type: str
    body: bytes
    headers: Mapping[str, str] = field(default_factory=dict)
    """Header names with _ for -, as Handler._send takes them."""


# Reading the choices


def read_choices(query: Mapping[str, list[str]]) -> Choices:
    """The choices in a report address. Raises ChoiceError for values the page does not offer."""
    serials = query.get("serials", [""])[0]
    memory_test = query.get("memory_test", [""])[0]
    notes = query.get("notes", [""])[0].replace("\r\n", "\n")
    if serials not in ("", "1"):
        raise ChoiceError("Include serial numbers is either 1 or left out.")
    if memory_test and memory_test not in {test.value for test in MemoryTest}:
        raise ChoiceError("The memory test either passed or failed.")
    if len(notes) > MAX_NOTES:
        raise ChoiceError(f"The notes are longer than {MAX_NOTES} characters.")
    return Choices(serials == "1", MemoryTest(memory_test) if memory_test else None, notes)


# Building the copy


def _known(value: str) -> str | None:
    return value or None


def _counted(value: int) -> int | None:
    """Firmware writes 0 for counts it does not know, and no PC has 0 cores or 0 MT/s."""
    return value or None


def _pc(system: System, include_serials: bool) -> PcFields:
    pc: PcFields = {
        "maker": _known(system.maker),
        "model": _known(system.model),
        "mainboard": _known(" ".join(part for part in (system.board_maker, system.board_model) if part)),
        "bios_version": _known(system.bios_version),
        "bios_date": _known(system.bios_date),
    }
    if include_serials and system.serial:
        pc["serial_number"] = system.serial
    return pc


def _processor(processor: Processor) -> ProcessorFields:
    return {"model": _known(processor.model), "cores": _counted(processor.cores),
            "threads": _counted(processor.threads), "max_mhz": _counted(processor.max_mhz)}


def _module(module: MemoryModule, include_serials: bool) -> ModuleFields:
    copy: ModuleFields = {"slot": module.place, "size_mb": module.size_mb, "kind": _known(module.kind),
                          "speed_mts": _counted(module.speed_mts), "maker": _known(module.maker),
                          "part": _known(module.part)}
    if include_serials and module.serial:
        copy["serial_number"] = module.serial
    return copy


def _health_now(disk: Disk) -> HealthNow:
    if not disk.is_probed:
        return HealthNow.NOT_ASKED
    return {Health.FAILING: HealthNow.FAILING, Health.OK: HealthNow.OK}.get(disk.health, HealthNow.UNKNOWN)


def _disk_kind(disk: Disk) -> str | None:
    if disk.media in ("ssd", "hdd"):
        return disk.media
    return "ssd" if disk.bus == "nvme" else None


def _disk(disk: Disk, include_serials: bool) -> DiskFields:
    copy: DiskFields = {
        "model": _known(disk.model), "bus": disk.bus, "size_bytes": disk.size_bytes, "kind": _disk_kind(disk),
        "rpm": _counted(disk.rpm), "is_internal": disk.is_internal, "health_now": _health_now(disk).value,
        "wear_pct": disk.used_pct, "spare_pct": disk.spare_pct, "power_on_hours": disk.power_on_hours,
        "media_errors": disk.media_errors, "temperature_c": disk.temperature_c,
    }
    if include_serials and disk.serial:
        copy["serial_number"] = disk.serial
    return copy


def _not_tested(report: Report, choices: Choices) -> list[str]:
    """What this report cannot tell, in plain words: always the same parts, and what this start missed."""
    by_hand = " A memory test result was entered by hand, below." if choices.memory_test else ""
    lines = [MEMORY_UNTESTED + by_hand, *ALWAYS_UNTESTED]
    if not report.disks:
        lines.append("No disks were reported. The PC may have none, or its firmware did not start them before "
                     "the network start, as with Fast Boot.")
    health = [_health_now(disk) for disk in report.disks]
    if health.count(HealthNow.NOT_ASKED):
        count = health.count(HealthNow.NOT_ASKED)
        lines.append(f"{_disks(count)} {'was' if count == 1 else 'were'} not asked about health: the menu ran "
                     "out of time.")
    if health.count(HealthNow.UNKNOWN):
        lines.append(f"{_disks(health.count(HealthNow.UNKNOWN))} did not report health. USB disks and RAID volumes "
                     "often cannot.")
    if report.is_truncated:
        lines.append("The menu left part of the report out to keep it small, so some parts may be missing.")
    return lines


def _disks(count: int) -> str:
    return "1 disk" if count == 1 else f"{count} disks"


def _local_time(timestamp: float) -> datetime:
    return datetime.fromtimestamp(timestamp).astimezone()


def build(entry: Entry, choices: Choices, now: float) -> PcReport:
    """The shareable copy of a hardware report, from allowed fields only."""
    report, serials = entry.report, choices.include_serials
    return {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "boot_anything_version": __version__,
        "made_at": _local_time(now).isoformat(timespec="seconds"),
        "report_received_at": _local_time(entry.received_at).isoformat(timespec="seconds"),
        "report_age_days": max(0, int((now - entry.received_at) // DAY_S)),
        "includes_serial_numbers": serials,
        "is_complete": not report.is_truncated and all(disk.is_probed for disk in report.disks),
        "pc": _pc(report.system, serials),
        "processors": [_processor(processor) for processor in report.processors],
        "memory": {"total_mb": report.memory_mb, "empty_slots": report.empty_slots,
                   "modules": [_module(module, serials) for module in report.memory]},
        "disks": [_disk(disk, serials) for disk in report.disks],
        "not_tested": _not_tested(report, choices),
        "entered_by_hand": {"memory_test": choices.memory_test.value if choices.memory_test else None,
                            "notes": choices.notes},
    }


def report_id(key: str, mac: str) -> str:
    """The part of the report address that stands for the network address. Only this server can make it."""
    return hmac.new(key.encode(), mac.encode(), hashlib.sha256).hexdigest()[:16]


# Writing the page. It shows only what is in the copy, so it cannot show more than the JSON.


def _e(value: object) -> str:
    return html.escape(str(value), quote=True)


def _unknown(text: str = "unknown") -> str:
    return f'<span class="unknown">{_e(text)}</span>'


def _or_unknown(value: object, unit: str = "") -> str:
    return _unknown() if value is None else _e(f"{value}{unit}")


def _pc_name(copy: PcReport) -> str:
    return " ".join(part for part in (copy["pc"]["maker"], copy["pc"]["model"]) if part) or "Unknown PC"


def _date(iso: str) -> str:
    moment = datetime.fromisoformat(iso)
    return f"{moment.day} {moment:%B %Y, %H:%M}"


def _rows(pairs: list[tuple[str, str]]) -> str:
    return "".join(f"<dt>{_e(name)}</dt><dd>{value}</dd>" for name, value in pairs)


def _processor_text(processor: ProcessorFields) -> str:
    details = [f"{processor['cores']} cores" if processor["cores"] else "",
               f"{processor['threads']} threads" if processor["threads"] else "",
               f"up to {processor['max_mhz'] / 1000:g} GHz" if processor["max_mhz"] else ""]
    model = _e(processor["model"]) if processor["model"] else _unknown("unknown model")
    return ", ".join([model] + [_e(detail) for detail in details if detail])


def _summary(copy: PcReport) -> str:
    pc, memory = copy["pc"], copy["memory"]
    total = format_mb(memory["total_mb"]) if memory["total_mb"] else ""
    slots = f", {memory['empty_slots']} empty slot{'s' if memory['empty_slots'] != 1 else ''}" if memory["empty_slots"] else ""
    bios = " ".join(part for part in (pc["bios_version"], pc["bios_date"] and f"({pc['bios_date']})") if part)
    pairs = [("Maker", _or_unknown(pc["maker"])), ("Model", _or_unknown(pc["model"]))]
    if "serial_number" in pc:
        pairs.append(("Serial number", _e(pc["serial_number"])))
    pairs += [("Mainboard", _or_unknown(pc["mainboard"])), ("BIOS", _or_unknown(bios or None)),
              ("Processor", "<br>".join(_processor_text(cpu) for cpu in copy["processors"]) or _unknown()),
              ("Memory", _e(f"{total}{slots}") if total else _unknown())]
    return f'<dl class="summary">{_rows(pairs)}</dl>'


def _table(headings: list[str], rows: list[list[str]]) -> str:
    head = "".join(f"<th>{_e(heading)}</th>" for heading in headings)
    body = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def _memory(copy: PcReport, serials: bool) -> str:
    modules = copy["memory"]["modules"]
    if not modules:
        return f"<p>{_unknown('The firmware did not list the memory modules.')}</p>"
    headings = ["Slot", "Size", "Type", "Speed", "Maker and part"] + (["Serial number"] if serials else [])
    rows = []
    for module in modules:
        part = " ".join(part for part in (module["maker"], module["part"]) if part)
        row = [_e(module["slot"]), _e(format_mb(module["size_mb"])), _or_unknown(module["kind"]),
               _or_unknown(module["speed_mts"], " MT/s"), _or_unknown(part or None)]
        rows.append(row + ([_or_unknown(module.get("serial_number"))] if serials else []))
    return _table(headings, rows)


HEALTH_TEXT = {
    HealthNow.FAILING.value: '<strong class="failing">Failing</strong>',
    HealthNow.OK.value: "No problem reported",
    HealthNow.UNKNOWN.value: _unknown("Unknown: the disk did not say"),
    HealthNow.NOT_ASKED.value: _unknown("Not asked: no time left"),
}
KIND_TEXT = {"ssd": "SSD", "hdd": "hard disk"}
BUS_TEXT = {"nvme": "NVMe"}


def _disk_name(disk: DiskFields, serials: bool) -> str:
    kind = f"{BUS_TEXT.get(disk['bus'], disk['bus'].upper())} {KIND_TEXT.get(disk['kind'] or '', 'disk')}"
    details = [kind, f"{disk['rpm']} rpm" if disk["rpm"] else "", "built in" if disk["is_internal"] else "removable"]
    lines = [f"<strong>{_e(disk['model'])}</strong>" if disk["model"] else _unknown("unknown model"),
             f'<span class="sub">{_e(", ".join(detail for detail in details if detail))}</span>']
    if serials:
        lines.append(f'<span class="sub">Serial {_or_unknown(disk.get("serial_number"))}</span>')
    return "<br>".join(lines)


def _disk_table(copy: PcReport, serials: bool) -> str:
    if not copy["disks"]:
        return f"<p>{_unknown('No disks were reported.')}</p>"
    rows = [[_disk_name(disk, serials), _e(format_bytes(disk["size_bytes"])), HEALTH_TEXT[disk["health_now"]],
             _or_unknown(disk["wear_pct"], " %"), _or_unknown(disk["spare_pct"], " %"),
             _or_unknown(disk["power_on_hours"], " h"), _or_unknown(disk["media_errors"]),
             _or_unknown(disk["temperature_c"], " °C")] for disk in copy["disks"]]
    table = _table(["Disk", "Size", "Health now", "Wear", "Spare left", "Hours on", "Errors so far", "Temp."], rows)
    return table + ('<p class="sub">Health now is what each disk says about itself today. Errors so far counts the '
                    "damaged areas a disk found over its whole life: a few old ones are not a failure now by "
                    "themselves. Wear is the part of its rated life a disk has used.</p>")


def _by_hand(copy: PcReport) -> str:
    by_hand = copy["entered_by_hand"]
    if not by_hand["memory_test"] and not by_hand["notes"]:
        return ""
    pairs = []
    if by_hand["memory_test"]:
        pairs.append(("Memory test", _e(by_hand["memory_test"].capitalize())))
    if by_hand["notes"]:
        pairs.append(("Notes", f'<span class="notes">{_e(by_hand["notes"])}</span>'))
    return ('<section class="by-hand"><h2>Entered by hand</h2><p class="sub">Boot-Anything did not check '
            f'these.</p><dl class="summary">{_rows(pairs)}</dl></section>')


def _notices(copy: PcReport) -> str:
    notices = []
    if copy["report_age_days"] >= STALE_AFTER_DAYS:
        notices.append(f"This report is {copy['report_age_days']} days old. The PC may have changed since: start it "
                       "from the network again for a new report.")
    if not copy["is_complete"]:
        notices.append("This report is not complete. See Not tested below.")
    return "".join(f'<p class="notice">{_e(notice)}</p>' for notice in notices)


def _sheet(copy: PcReport) -> str:
    serials = copy["includes_serial_numbers"]
    meta = (f"Reported by the PC on {_date(copy['report_received_at'])}. Made with Boot-Anything "
            f"{copy['boot_anything_version']} on {_date(copy['made_at'])}. "
            f"{'Serial numbers included.' if serials else 'Serial numbers left out.'}")
    not_tested = "".join(f"<li>{_e(line)}</li>" for line in copy["not_tested"])
    return (
        '<article class="sheet">'
        f'<header><p class="kicker">Hardware report</p><h1>{_e(_pc_name(copy))}</h1><p class="sub">{_e(meta)}</p></header>'
        f"{_notices(copy)}{_summary(copy)}"
        f"<section><h2>Memory</h2>{_memory(copy, serials)}</section>"
        f"<section><h2>Disks</h2>{_disk_table(copy, serials)}</section>"
        f"<section><h2>Not tested</h2><ul>{not_tested}</ul></section>"
        f"{_by_hand(copy)}"
        "<footer>This is what the PC's firmware and disks reported about themselves when it started from the "
        "network. It is a hardware report, not a certificate of condition or proof of ownership.</footer>"
        "</article>"
    )


def _option(value: str, text: str, chosen: str) -> str:
    return f'<option value="{_e(value)}"{" selected" if value == chosen else ""}>{_e(text)}</option>'


def _controls(choices: Choices, page: str) -> str:
    chosen = choices.memory_test.value if choices.memory_test else ""
    options = "".join(_option(value, text, chosen) for value, text in
                      (("", "Not entered"), (MemoryTest.PASSED.value, "Passed"), (MemoryTest.FAILED.value, "Failed")))
    query = choices.query()
    json_link = f"{page}.json" + (f"?{query}" if query else "")
    return (
        f'<form class="panel report-tools" id="choices" method="get" action="{_e(page)}">'
        "<p>Share this report when you sell, buy or repair the PC. It leaves serial numbers and network "
        "addresses out, unless you include serial numbers.</p>"
        '<label class="check"><input type="checkbox" id="serials" name="serials" value="1"'
        f'{" checked" if choices.include_serials else ""}>Include serial numbers</label>'
        '<div class="pairs">'
        f'<label class="field">Memory test, entered by hand<select id="memory-test" name="memory_test">{options}</select></label>'
        f'<label class="field">Your notes, entered by hand<textarea id="notes" name="notes" rows="3" maxlength="{MAX_NOTES}">'
        f"{_e(choices.notes)}</textarea></label></div>"
        '<div class="actions"><button type="submit" id="update">Update</button>'
        '<button type="button" class="primary" id="print" hidden>Print / Save as PDF</button>'
        f'<a class="button" id="json" href="{_e(json_link)}" download>Download JSON</a></div>'
        "</form>"
    )


def _document(title: str, body: str) -> str:
    return (
        '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{_e(title)}</title>\n"
        '<link rel="icon" href="/icons/monitor.svg">\n<link rel="stylesheet" href="/style.css">\n'
        '<link rel="stylesheet" href="/pc-report.css">\n<script type="module" src="/pc-report.js"></script>\n'
        "</head>\n<body>\n"
        '<header class="top"><a class="brand" href="/">Boot-Anything</a>'
        '<nav id="top-actions"><a class="button quiet" href="/">Back to the dashboard</a></nav></header>\n'
        f"<main>{body}</main>\n</body>\n</html>\n"
    )


def render_page(copy: PcReport, choices: Choices, page: str) -> str:
    """The report page at address `page`: the choices on screen, and the sheet to print."""
    return _document(f"Hardware report: {_pc_name(copy)}", _controls(choices, page) + _sheet(copy))


# Answering requests


def _html(status: HTTPStatus, text: str) -> Answer:
    return Answer(status, "text/html; charset=utf-8", text.encode(), {"Content_Security_Policy": PAGE_POLICY})


MISSING = ("Boot-Anything has no hardware report for this PC. A PC sends one each time it opens the network boot "
           "menu, if it starts with UEFI.")


def _missing_page() -> Answer:
    return _html(HTTPStatus.NOT_FOUND, _document("No hardware report", f"<h1>No hardware report</h1><p>{_e(MISSING)}</p>"))


def _missing_json() -> Answer:
    return Answer(HTTPStatus.NOT_FOUND, "application/json", json.dumps({"error": MISSING}).encode())


def _file_name(copy: PcReport) -> str:
    name = re.sub(r"[^a-z0-9]+", "-", _pc_name(copy).lower()).strip("-")[:60]
    return f"hardware-report-{name}-{copy['report_received_at'][:10]}.json"


def _find_mac(store: HardwareStore, key: str, wanted: str) -> str | None:
    return next((mac for mac in store.macs() if hmac.compare_digest(report_id(key, mac), wanted)), None)


def _send_on(store: HardwareStore, key: str, query: Mapping[str, list[str]]) -> Answer:
    """From the dashboard's link with the network address to the report page's address."""
    mac = query.get("pc", [""])[0]
    if not MAC.fullmatch(mac) or store.get(mac) is None:
        return _missing_page()
    return Answer(HTTPStatus.SEE_OTHER, "text/plain", b"", {"Location": f"/report/{report_id(key, mac)}"})


def answer(store: HardwareStore, key: str, path: str, query: Mapping[str, list[str]],
           clock: Callable[[], float] = time.time) -> Answer:
    """The answer to a signed-in request for /report or /report/..., where `key` is the setup key."""
    if path == "/report":
        return _send_on(store, key, query)
    route = REPORT_ID.fullmatch(path)
    if route is None:
        return _missing_page()
    page, is_json = f"/report/{route[1]}", bool(route[2])
    mac = _find_mac(store, key, route[1])
    entry = store.get(mac) if mac else None
    if entry is None:
        return _missing_json() if is_json else _missing_page()
    try:
        choices = read_choices(query)
    except ChoiceError as error:
        return _html(HTTPStatus.BAD_REQUEST, _document("Hardware report", f"<h1>Not possible</h1><p>{_e(error)}</p>"))
    copy = build(entry, choices, clock())
    if is_json:
        return Answer(HTTPStatus.OK, "application/json", json.dumps(copy, indent=2).encode(),
                      {"Content_Disposition": f'attachment; filename="{_file_name(copy)}"'})
    return _html(HTTPStatus.OK, render_page(copy, choices, page))
