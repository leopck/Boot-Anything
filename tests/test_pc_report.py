"""The hardware report to share: what it leaves out, how it tells disk trouble apart, and its addresses."""

from __future__ import annotations

import json
import re
import tempfile
import unittest
from datetime import datetime
from http import HTTPStatus
from pathlib import Path

from bootanything import pc_report
from bootanything.hardware import Entry, HardwareStore, parse_report
from bootanything.pc_report import Choices, ChoiceError, MemoryTest
from tests.test_hardware import MAC, make_report

KEY = "test-setup-key"
NOW = 1_800_000_000.0
DAY_S = 86400
IDENTIFIERS = ("PC-0001", "PC-0002", "6e0d9f3c", "MB-0001", "KS0001", "KS0002", "S64DNX0R", "WD-0002",
               "52:54:00:12:34:56", "52:54:00:aa:bb:02", "52-54-00-12-34-56")
SKIPPED_DISK = "disk\tbus=sata\tbytes=2000398934016\tremovable=0\tprobe=skipped"


def with_disk(text: str, line: str) -> str:
    return text.replace("nic\t", f"{line}\nnic\t", 1)


def copy_of(text: str, choices: Choices = Choices(), received_at: float = NOW) -> pc_report.PcReport:
    return pc_report.build(Entry(parse_report(text), received_at), choices, NOW)


def page_of(copy: pc_report.PcReport, choices: Choices = Choices()) -> str:
    return pc_report.render_page(copy, choices, "/report/0123456789abcdef")


class LeavesOutTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = HardwareStore(Path(folder.name), clock=lambda: NOW)
        self.store.record(MAC, make_report())
        # The SATA disk is gone, the PC's serial changed, and the NVMe disk is failing.
        self.entry = self.store.record(MAC, make_report(disks=("nvme",), nvme_health="failing", serial="PC-0002"))

    def test_no_identifier_in_the_default_copy_even_when_the_changes_name_it(self) -> None:
        changes = " ".join(change.text for change in self.entry.changes)
        self.assertIn("WD-0002", changes)
        self.assertIn("PC-0002", changes)
        copy = pc_report.build(self.entry, Choices(), NOW)
        for shared in (json.dumps(copy), page_of(copy)):
            for identifier in IDENTIFIERS:
                self.assertNotIn(identifier, shared)
        self.assertEqual(["failing"], [disk["health_now"] for disk in copy["disks"]])

    def test_serial_numbers_come_in_only_when_asked_and_network_addresses_never(self) -> None:
        copy = pc_report.build(self.entry, Choices(include_serials=True), NOW)
        self.assertEqual(("PC-0002", "S64DNX0R"), (copy["pc"]["serial_number"], copy["disks"][0]["serial_number"]))
        self.assertEqual(["KS0001", "KS0002"], [module["serial_number"] for module in copy["memory"]["modules"]])
        shared = json.dumps(copy) + page_of(copy)
        for identifier in ("52:54:00:12:34:56", "52:54:00:aa:bb:02", "6e0d9f3c", "WD-0002"):
            self.assertNotIn(identifier, shared)

    def test_the_address_of_the_page_does_not_hold_the_network_address(self) -> None:
        answer = pc_report.answer(self.store, KEY, "/report", {"pc": [MAC]})
        self.assertEqual(HTTPStatus.SEE_OTHER, answer.status)
        location = answer.headers["Location"]
        self.assertRegex(location, r"^/report/[0-9a-f]{16}$")
        page = pc_report.answer(self.store, KEY, location, {}, clock=lambda: NOW)
        self.assertEqual(HTTPStatus.OK, page.status)
        self.assertIn("default-src 'none'", page.headers["Content_Security_Policy"])
        for identifier in IDENTIFIERS:
            self.assertNotIn(identifier, page.body.decode())

    def test_json_has_a_format_version_and_a_file_name_without_identifiers(self) -> None:
        location = pc_report.answer(self.store, KEY, "/report", {"pc": [MAC]}).headers["Location"]
        answer = pc_report.answer(self.store, KEY, f"{location}.json", {}, clock=lambda: NOW)
        copy = json.loads(answer.body)
        self.assertEqual(("boot-anything-pc-report", 1), (copy["format"], copy["format_version"]))
        self.assertEqual(NOW, datetime.fromisoformat(copy["report_received_at"]).timestamp())
        disposition = answer.headers["Content_Disposition"]
        self.assertRegex(disposition, r'^attachment; filename="hardware-report-boot-anything-lab-test-pc-3000-'
                                      r'\d{4}-\d\d-\d\d\.json"$')


class DisksTest(unittest.TestCase):
    def test_failing_unknown_and_unasked_disks_stay_apart(self) -> None:
        text = with_disk(make_report(disks=("nvme", "usb"), nvme_health="failing"), SKIPPED_DISK)
        copy = copy_of(text)
        self.assertEqual(["failing", "unknown", "not_asked"], [disk["health_now"] for disk in copy["disks"]])
        self.assertFalse(copy["is_complete"])
        self.assertIn("1 disk was not asked about health: the menu ran out of time.", copy["not_tested"])
        self.assertIn("1 disk did not report health. USB disks and RAID volumes often cannot.", copy["not_tested"])
        page = page_of(copy)
        self.assertIn('<strong class="failing">Failing</strong>', page)
        self.assertIn("Unknown: the disk did not say", page)
        self.assertIn("Not asked: no time left", page)
        self.assertNotIn("No problem reported", page)
        self.assertNotIn("healthy", page.lower())

    def test_old_errors_are_not_a_failure_now(self) -> None:
        copy = copy_of(make_report(disks=("nvme",)).replace("media_errors=0", "media_errors=12"))
        disk = copy["disks"][0]
        self.assertEqual(("ok", 12, 2, 1234), (disk["health_now"], disk["media_errors"], disk["wear_pct"],
                                               disk["power_on_hours"]))
        self.assertIn("<td>No problem reported</td><td>2 %</td><td>100 %</td><td>1234 h</td><td>12</td>", page_of(copy))

    def test_a_disk_without_measurements_shows_them_as_unknown(self) -> None:
        copy = copy_of(make_report(disks=("sata",)))
        disk = copy["disks"][0]
        self.assertEqual((None, None, None, None), (disk["wear_pct"], disk["power_on_hours"], disk["media_errors"],
                                                    disk["temperature_c"]))
        self.assertEqual(5, page_of(copy).count('<span class="unknown">unknown</span>'))


class ContentTest(unittest.TestCase):
    def test_escapes_hostile_strings_from_firmware(self) -> None:
        text = (make_report()
                .replace("model=Test PC 3000", "model=<script>alert(1)</script>")
                .replace("model=Samsung SSD 980", 'model="><img src=x onerror=alert(2)>')
                .replace("slot=DIMM A1", "slot=</td></table><b>A1"))
        choices = Choices(notes="</textarea><script>alert(3)</script>")
        copy = copy_of(text, choices)
        page = page_of(copy, choices)
        self.assertNotRegex(page, r"<script>|<img|<b>|</textarea><script")
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)
        self.assertIn("&quot;&gt;&lt;img src=x onerror=alert(2)&gt;", page)
        self.assertEqual("<script>alert(1)</script>", copy["pc"]["model"])
        self.assertEqual(1, len(re.findall(r"<script ", page)))

    def test_an_old_report_says_how_old_it_is(self) -> None:
        self.assertNotIn("days old", page_of(copy_of(make_report(), received_at=NOW - DAY_S)))
        copy = copy_of(make_report(), received_at=NOW - 45 * DAY_S)
        self.assertEqual(45, copy["report_age_days"])
        self.assertIn("This report is 45 days old. The PC may have changed since", page_of(copy))

    def test_a_report_without_disks_or_memory_modules_says_so(self) -> None:
        text = "boot-anything-hardware 1\nsystem\tmaker=Old Maker\ncpu\tmodel=Pentium 4\nend\n"
        copy = copy_of(text)
        self.assertEqual(([], [], None), (copy["disks"], copy["memory"]["modules"], copy["pc"]["model"]))
        self.assertTrue(any(line.startswith("No disks were reported.") for line in copy["not_tested"]))
        page = page_of(copy)
        self.assertIn("No disks were reported.", page)
        self.assertIn("The firmware did not list the memory modules.", page)
        self.assertIn("<dt>Model</dt><dd><span class=\"unknown\">unknown</span></dd>", page)

    def test_says_what_was_not_tested_and_marks_what_was_entered_by_hand(self) -> None:
        plain = copy_of(make_report())
        self.assertTrue(any(line.startswith("Battery:") for line in plain["not_tested"]))
        self.assertNotIn("Entered by hand</h2>", page_of(plain))
        choices = Choices(memory_test=MemoryTest.PASSED, notes="Replaced the fan.")
        copy = copy_of(make_report(), choices)
        self.assertEqual({"memory_test": "passed", "notes": "Replaced the fan."}, copy["entered_by_hand"])
        self.assertTrue(copy["not_tested"][0].startswith("Memory: not tested by Boot-Anything."))
        self.assertIn("Boot-Anything did not check these.", page_of(copy, choices))


class AddressTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.store = HardwareStore(self.folder)

    def test_a_pc_without_a_report_has_no_page(self) -> None:
        unknown = pc_report.report_id(KEY, MAC)
        for path, query, kind in (("/report", {"pc": [MAC]}, "text/html"), ("/report", {"pc": ["../x"]}, "text/html"),
                                  (f"/report/{unknown}", {}, "text/html"),
                                  (f"/report/{unknown}.json", {}, "application/json"), ("/report/other", {}, "text/html")):
            with self.subTest(path):
                answer = pc_report.answer(self.store, KEY, path, query)
                self.assertEqual(HTTPStatus.NOT_FOUND, answer.status)
                self.assertTrue(answer.content_type.startswith(kind))

    def test_a_damaged_report_counts_as_none(self) -> None:
        self.store.record(MAC, make_report())
        (self.folder / f"{MAC.replace(':', '-')}.json").write_text("{")
        with self.assertLogs("bootanything.hardware", "WARNING"):
            answer = pc_report.answer(self.store, KEY, "/report", {"pc": [MAC]})
        self.assertEqual(HTTPStatus.NOT_FOUND, answer.status)

    def test_another_key_makes_other_addresses(self) -> None:
        self.store.record(MAC, make_report())
        path = f"/report/{pc_report.report_id('another-key', MAC)}"
        self.assertEqual(HTTPStatus.NOT_FOUND, pc_report.answer(self.store, KEY, path, {}).status)

    def test_refuses_choices_the_page_does_not_offer(self) -> None:
        for query, reason in (({"serials": ["yes"]}, "serial"), ({"memory_test": ["maybe"]}, "memory test"),
                              ({"notes": ["x" * (pc_report.MAX_NOTES + 1)]}, "longer")):
            with self.subTest(reason), self.assertRaisesRegex(ChoiceError, reason):
                pc_report.read_choices(query)
        self.store.record(MAC, make_report())
        path = f"/report/{pc_report.report_id(KEY, MAC)}"
        self.assertEqual(HTTPStatus.BAD_REQUEST, pc_report.answer(self.store, KEY, path, {"serials": ["2"]}).status)

    def test_the_page_keeps_the_choices_for_the_json_link(self) -> None:
        self.store.record(MAC, make_report())
        path = f"/report/{pc_report.report_id(KEY, MAC)}"
        page = pc_report.answer(self.store, KEY, path, {"serials": ["1"], "notes": ["a & b"]}).body.decode()
        self.assertIn(f'href="{path}.json?serials=1&amp;notes=a+%26+b"', page)
        self.assertIn(">a &amp; b</textarea>", page)


if __name__ == "__main__":
    unittest.main()
