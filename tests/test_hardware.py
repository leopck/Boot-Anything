"""The hardware report that the boot menu posts: reading it, refusing bad ones, and spotting changes."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlencode

from bootanything import hardware
from bootanything.hardware import Content, HardwareStore, Health, ReportError, Severity

MAC = "52:54:00:12:34:56"


def make_report(memory: tuple[str, ...] = ("A1", "A2"), disks: tuple[str, ...] = ("nvme", "sata"),
                nvme_health: str = "ok", bios: str = "1.07", serial: str = "PC-0001") -> str:
    lines = [
        "boot-anything-hardware 1",
        f"system\tmaker=Boot-Anything Lab\tmodel=Test PC 3000\tserial={serial}\tuuid=6e0d9f3c-1d2b-4c51-9b7e-0123456789ab",
        "board\tmaker=Boot-Anything Lab\tmodel=Board Z1\tserial=MB-0001",
        f"bios\tvendor=Boot-Anything Lab BIOS\tversion={bios}\tdate=11/02/2026",
        "cpu\tsocket=CPU 0\tmodel=Intel Core i5-12400\tcores=6\tthreads=12\tmax_mhz=4400",
    ]
    slots = {"A1": ("8192", "Kingston", "KS0001"), "A2": ("8192", "Kingston", "KS0002"),
             "B1": ("16384", "Crucial", "CT0003")}
    for slot, (size, maker, module_serial) in slots.items():
        if slot in memory:
            lines.append(f"memory\tslot=DIMM {slot}\tbank=BANK 0\tsize_mb={size}\ttype=DDR4\tspeed_mts=3200"
                         f"\tmaker={maker}\tserial={module_serial}\tpart=KF432C16BB/8")
        else:
            lines.append(f"memory\tslot=DIMM {slot}\tbank=BANK 0\tsize_mb=0")
    if "nvme" in disks:
        lines.append(f"disk\tbus=nvme\tbytes=512110190592\tblock=512\tremovable=0\tnamespace=1\tmodel=Samsung SSD 980"
                     f"\tserial=S64DNX0R\tfirmware=3B4QFXO7\tmedia=ssd\thealth={nvme_health}\twarning=0\ttemp_c=38"
                     "\tspare_pct=100\tused_pct=2\thours=1234\tmedia_errors=0\tunsafe_shutdowns=7\tcontent=gpt")
    if "sata" in disks:
        lines.append("disk\tbus=sata\tbytes=1000204886016\tblock=512\tremovable=0\tmodel=WDC WD10EZEX"
                     "\tserial=WD-0002\tfirmware=01.01A01\tmedia=hdd\trpm=7200\thealth=ok\tcontent=empty")
    if "usb" in disks:
        lines.append("disk\tbus=usb\tbytes=32000000000\tblock=512\tremovable=1\tmodel=SanDisk Ultra")
    lines += [
        "nic\tmac=52:54:00:12:34:56\tpci=8086:15b8\tlink=up\tboot=1",
        "nic\tmac=52:54:00:aa:bb:02\tpci=8086:100e\tlink=down",
        "probe\tms=212",
        "end",
    ]
    return "\n".join(lines) + "\n"


class ReadReportTest(unittest.TestCase):
    def test_reads_every_part(self) -> None:
        report = hardware.parse_report(make_report(memory=("A1", "B1"), disks=("nvme", "sata", "usb")))
        self.assertEqual(("Boot-Anything Lab", "Test PC 3000", "PC-0001", "1.07"),
                         (report.system.maker, report.system.model, report.system.serial, report.system.bios_version))
        self.assertEqual(("Board Z1", "Intel Core i5-12400", 6),
                         (report.system.board_model, report.processors[0].model, report.processors[0].cores))
        self.assertEqual(["DIMM A1", "DIMM B1"], [module.slot for module in report.memory])
        self.assertEqual((1, 24576), (report.empty_slots, report.memory_mb))
        nvme, sata, usb = report.disks
        self.assertEqual((Content.GPT, Health.OK, 2, 38), (nvme.content, nvme.health, nvme.used_pct, nvme.temperature_c))
        self.assertEqual(("WD-0002", 7200, Content.EMPTY), (sata.serial, sata.rpm, sata.content))
        self.assertEqual((Content.UNKNOWN, False), (usb.content, usb.is_internal))
        self.assertEqual((nvme, sata), report.internal_disks)
        self.assertEqual([True, False], [adapter.is_boot for adapter in report.adapters])

    def test_reads_the_form_that_ipxe_posts(self) -> None:
        body = urlencode({"report": make_report()}).encode()
        self.assertEqual("Samsung SSD 980", hardware.parse_report(hardware.form_text(body)).disks[0].model)

    def test_skips_records_of_a_newer_ipxe(self) -> None:
        text = make_report().replace("end\n", "gpu\tmodel=Arc A380\nend\n")
        self.assertEqual(2, len(hardware.parse_report(text).disks))

    def test_refuses_reports_that_are_cut_off_or_forged(self) -> None:
        good = make_report()
        for bad, reason in (
            (good.replace("end\n", ""), "ends early"),
            (good.replace("boot-anything-hardware 1", "boot-anything-hardware 2"), "header"),
            (good.replace("bytes=512110190592", "bytes=-5"), "number"),
            (good.replace("model=Test PC 3000", "model=" + "x" * 65), "too long"),
            (good.replace("model=Test PC 3000", "model=Test\x07PC"), "unusual"),
            (good.replace("content=gpt", "content=windows"), "content"),
            (good.replace("mac=52:54:00:12:34:56", "mac=../../etc"), "adapter"),
            (good.replace("probe\tms=212", "probe\tms=1\tms=2"), "malformed"),
            (good.replace("probe\tms=212", "\n".join(["probe\tms=1"] * 201)), "too many lines"),
            (good + "x" * hardware.MAX_REPORT_BYTES, "too large"),
        ):
            with self.subTest(reason), self.assertRaisesRegex(ReportError, reason):
                hardware.parse_report(bad)

    def test_refuses_more_disks_than_a_computer_has(self) -> None:
        disk = "disk\tbus=sata\tbytes=1"
        text = make_report().replace("end\n", "\n".join([disk] * (hardware.MAX_ITEMS + 1)) + "\nend\n")
        with self.assertRaisesRegex(ReportError, "more than 32"):
            hardware.parse_report(text)

    def test_says_when_ipxe_had_to_leave_records_out(self) -> None:
        self.assertFalse(hardware.parse_report(make_report()).is_truncated)
        self.assertTrue(hardware.parse_report(make_report().replace("end\n", "end\ttruncated=1\n")).is_truncated)

    def test_refuses_a_form_without_a_report(self) -> None:
        for body in (b"", b"other=1", b"report=1&report=2", "report=\u00e9".encode()):
            with self.subTest(body), self.assertRaises(ReportError):
                hardware.form_text(body)


class CompareTest(unittest.TestCase):
    def compare(self, old: str, new: str) -> list[tuple[Severity, str]]:
        changes = hardware.compare(hardware.parse_report(old), hardware.parse_report(new))
        return [(change.severity, change.text) for change in changes]

    def test_the_same_computer_has_no_changes(self) -> None:
        self.assertEqual([], self.compare(make_report(), make_report()))

    def test_a_removed_memory_module_is_a_warning(self) -> None:
        changes = self.compare(make_report(memory=("A1", "A2")), make_report(memory=("A1",)))
        self.assertEqual([
            (Severity.WARNING, "The memory module in DIMM A2 (8 GB DDR4 Kingston KF432C16BB/8) is missing."),
            (Severity.WARNING, "Memory went down from 16 GB to 8 GB."),
        ], changes)

    def test_an_added_module_is_a_note(self) -> None:
        changes = self.compare(make_report(memory=("A1",)), make_report(memory=("A1", "B1")))
        self.assertEqual([(Severity.NOTE, "A memory module was added in DIMM B1 (16 GB DDR4 Crucial KF432C16BB/8).")],
                         changes)

    def test_a_missing_disk_is_a_warning_and_a_new_one_a_note(self) -> None:
        changes = self.compare(make_report(disks=("nvme", "sata")), make_report(disks=("nvme", "usb")))
        self.assertEqual([
            (Severity.WARNING, "The disk WDC WD10EZEX (1.0 TB, serial WD-0002) is gone."),
            (Severity.NOTE, "A disk was added: SanDisk Ultra (32 GB)."),
        ], changes)

    def test_a_disk_without_serial_this_time_is_still_the_same_disk(self) -> None:
        skipped = make_report().replace("\tmodel=WDC WD10EZEX\tserial=WD-0002", "\tprobe=skipped")
        self.assertEqual([], self.compare(make_report(), skipped))

    def test_no_disks_at_all_hints_at_fast_boot(self) -> None:
        changes = self.compare(make_report(), make_report(disks=()))
        self.assertEqual(1, len(changes))
        self.assertIn("Fast Boot", changes[0][1])

    def test_a_failing_disk_is_a_warning(self) -> None:
        changes = self.compare(make_report(), make_report(nvme_health="failing"))
        self.assertEqual(Severity.WARNING, changes[0][0])
        self.assertIn("Samsung SSD 980 (512 GB, serial S64DNX0R) reports that it is failing", changes[0][1])

    def test_bios_update_and_moved_adapter_are_notes(self) -> None:
        changes = self.compare(make_report(), make_report(bios="1.08", serial="PC-0002"))
        self.assertEqual({Severity.NOTE}, {severity for severity, _ in changes})
        self.assertEqual(2, len(changes))


class StoreTest(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp())
        self.store = HardwareStore(self.folder, clock=lambda: 1000.0)

    def tearDown(self) -> None:
        for path in self.folder.iterdir():
            path.unlink()
        self.folder.rmdir()

    def test_keeps_the_latest_report_with_changes_from_the_one_before(self) -> None:
        self.assertEqual((), self.store.record(MAC, make_report()).changes)
        self.store.record(MAC, make_report(memory=("A1",)))
        summary = self.store.summary(MAC)
        assert summary is not None
        self.assertEqual("8 GB", summary["memory"])
        self.assertEqual("warning", summary["changes"][0]["severity"])
        # The next start compares with the start before it, so the warning goes once nothing changes.
        self.store.record(MAC, make_report(memory=("A1",)))
        self.assertEqual([], self.store.summary(MAC)["changes"])

    def test_a_refused_report_keeps_the_one_before(self) -> None:
        self.store.record(MAC, make_report())
        with self.assertRaises(ReportError):
            self.store.record(MAC, "forged")
        entry = self.store.get(MAC)
        assert entry is not None
        self.assertEqual(2, len(entry.report.memory))

    def test_a_damaged_file_counts_as_no_report(self) -> None:
        self.store.record(MAC, make_report())
        next(self.folder.glob("*.json")).write_text("{")
        with self.assertLogs("bootanything.hardware", "WARNING"):
            self.assertIsNone(self.store.get(MAC))

    def test_refuses_addresses_that_are_not_network_addresses(self) -> None:
        with self.assertRaises(ValueError):
            self.store.record("../../x", make_report())

    def test_drops_the_oldest_computer_when_full(self) -> None:
        macs = [f"52:54:00:00:00:{index:02x}" for index in range(3)]
        times = iter([3000.0, 2000.0, 4000.0])
        self.store = HardwareStore(self.folder, clock=lambda: next(times))
        original, hardware.MAX_COMPUTERS = hardware.MAX_COMPUTERS, 2
        try:
            for mac in macs:
                self.store.record(mac, make_report())
        finally:
            hardware.MAX_COMPUTERS = original
        # The second one reported earliest.
        self.assertEqual([True, False, True], [self.store.get(mac) is not None for mac in macs])


if __name__ == "__main__":
    unittest.main()
