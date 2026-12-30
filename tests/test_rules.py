"""One-time starts: planned from the dashboard, used by exactly one menu, never a loop."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from bootanything import rules
from bootanything.rules import OneTimeStarts, StartError, Target, TargetKind

MAC = "52:54:00:12:34:56"


class Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


class TargetTest(unittest.TestCase):
    def test_reads_the_values_that_autostart_uses(self) -> None:
        for text, target in (
            ("disk", Target(TargetKind.DISK)),
            ("image:1a2b", Target(TargetKind.IMAGE, "1a2b")),
            ("systemrescue", Target(TargetKind.SYSTEM, "systemrescue")),
        ):
            with self.subTest(text):
                self.assertEqual(target, Target.parse(text))
                self.assertEqual(text, target.autostart)

    def test_refuses_what_the_menu_cannot_start(self) -> None:
        for text in ("", "image:", "image:../x", "nonsense", "disk "):
            with self.subTest(text), self.assertRaises(StartError):
                Target.parse(text)


class OneTimeStartsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = tempfile.TemporaryDirectory()
        self.path = Path(self.folder.name) / "one-time-starts.json"
        self.clock = Clock()
        self.starts = OneTimeStarts(self.path, self.clock)

    def tearDown(self) -> None:
        self.folder.cleanup()

    def test_the_first_menu_uses_it_and_the_next_menu_is_normal(self) -> None:
        self.starts.plan(MAC, Target.parse("systemrescue"), countdown_s=5)
        start = self.starts.take(MAC)
        assert start is not None
        self.assertEqual(("systemrescue", 5), (start.target.autostart, start.countdown_s))
        # The system restarts the computer, or a key stopped the countdown: no second time.
        self.assertIsNone(self.starts.take(MAC))
        self.assertEqual("used", self.starts.list()[0]["state"])

    def test_other_computers_are_not_affected(self) -> None:
        self.starts.plan(MAC, Target.parse("disk"))
        self.assertIsNone(self.starts.take("52:54:00:00:00:01"))
        self.assertIsNotNone(self.starts.take(MAC))

    def test_a_new_plan_replaces_the_old_one(self) -> None:
        self.starts.plan(MAC, Target.parse("disk"))
        self.starts.plan(MAC, Target.parse("memtest"))
        start = self.starts.take(MAC)
        assert start is not None
        self.assertEqual("memtest", start.target.autostart)

    def test_ends_by_itself_when_the_computer_does_not_start_in_time(self) -> None:
        self.starts.plan(MAC, Target.parse("disk"))
        self.clock.now += rules.VALID_S
        self.assertIsNone(self.starts.take(MAC))
        self.assertEqual("expired", self.starts.list()[0]["state"])

    def test_cancel(self) -> None:
        self.starts.plan(MAC, Target.parse("disk"))
        self.starts.cancel(MAC)
        self.assertIsNone(self.starts.take(MAC))

    def test_survives_a_restart_of_boot_anything_including_being_used(self) -> None:
        self.starts.plan(MAC, Target.parse("image:ab12"))
        self.assertEqual("image:ab12", OneTimeStarts(self.path, self.clock).list()[0]["target"])
        self.starts.take(MAC)
        self.assertIsNone(OneTimeStarts(self.path, self.clock).take(MAC))

    def test_a_damaged_file_means_nothing_is_planned(self) -> None:
        self.path.write_text('[{"mac": "../x"}]')
        with self.assertLogs("bootanything.rules", "WARNING"):
            self.assertEqual([], OneTimeStarts(self.path, self.clock).list())

    def test_refuses_a_countdown_nobody_could_stop(self) -> None:
        with self.assertRaisesRegex(StartError, "between 3 and 600"):
            self.starts.plan(MAC, Target.parse("disk"), countdown_s=0)

    def test_forgets_used_ones_after_a_day(self) -> None:
        self.starts.plan(MAC, Target.parse("disk"))
        self.starts.take(MAC)
        self.clock.now += rules.USED_SHOWN_S + 1
        self.starts.plan("52:54:00:00:00:01", Target.parse("disk"))
        self.assertEqual(["52:54:00:00:00:01"], [start["mac"] for start in self.starts.list()])


if __name__ == "__main__":
    unittest.main()
