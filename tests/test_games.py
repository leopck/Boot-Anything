"""Tests for the two games that start from the boot menu: Sundown Rally and LAN Lounge.

They build the games for this computer with apps/host/host.c, which plays a script of key
presses against a pretend clock, and check what the games report through TRACE(). LAN Lounge's
economy is also played by fixed strategies in apps/host/cafe_strategies.c.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APPS = ROOT / "apps"
COMPILER = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
FLAGS = ["-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-DHOST_TRACE",
         "-I", str(APPS / "platform"), "-I", str(APPS / "common")]
STARTING_DOLLARS = 1500
LAST_DAY = 60


def compile_program(output: Path, game: str, sources: list[Path]) -> Path:
    # Not captured, so that a failed test shows the compiler's message.
    subprocess.run([COMPILER, *FLAGS, "-I", str(APPS / game), *map(str, sources), "-o", str(output)], check=True)
    return output


def build_game(output: Path, game: str) -> Path:
    """The whole game, with apps/host/host.c in place of the UEFI platform."""
    sources = [APPS / "host" / "host.c", *sorted((APPS / "common").glob("*.c")),
               *sorted((APPS / game).glob("*.c"))]
    return compile_program(output, game, sources)


class Run:
    """What one scripted run of a game reported."""

    def __init__(self, output: str):
        self.facts: list[tuple[str, int, int]] = []
        self.returned_at: int | None = None
        for line in output.splitlines():
            words = line.split()
            if words[0] == "trace":
                self.facts.append((words[1], int(words[2]), int(words[3])))
            elif words[0] == "returned":
                self.returned_at = int(words[1])

    def values(self, fact: str) -> list[int]:
        return [value for name, value, _ in self.facts if name == fact]


def play(program: Path, script: list[str], frame_ms: int = 16, max_ms: int = 600_000) -> Run:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "script.txt"
        path.write_text("\n".join(script) + "\n")
        result = subprocess.run(
            [str(program), "--script", str(path), "--out", folder, "--frame-ms", str(frame_ms),
             "--max-ms", str(max_ms)],
            capture_output=True, text=True, timeout=120,
        )
    if result.returncode != 0:
        raise AssertionError(f"{program.name} failed ({result.returncode}): {result.stderr}")
    return Run(result.stdout)


class Programs:
    """The test programs, built once for every test in this file."""

    folder: tempfile.TemporaryDirectory
    racing: Path
    tycoon: Path
    strategies: Path


def setUpModule() -> None:
    if not COMPILER:
        raise unittest.SkipTest("needs a C compiler")
    Programs.folder = tempfile.TemporaryDirectory()
    here = Path(Programs.folder.name)
    Programs.racing = build_game(here / "racing", "racing")
    Programs.tycoon = build_game(here / "tycoon", "tycoon")
    Programs.strategies = compile_program(
        here / "strategies", "tycoon",
        [APPS / "host" / "cafe_strategies.c", APPS / "tycoon" / "cafe.c", APPS / "common" / "text.c"])


def tearDownModule() -> None:
    Programs.folder.cleanup()


def race_script(laps_key: str | None, driving: list[str]) -> list[str]:
    """Title, track choice (laps changed with `laps_key`), the race, then back to the boot menu."""
    script = ["wait 500", "tap enter", "wait 400"]
    if laps_key:
        script += [f"tap {laps_key}", "wait 300"]
    script += ["tap enter", *driving, "wait 1000"]
    # Results: Esc goes to the track choice, then the title, then the boot menu.
    return script + ["tap escape", "wait 500", "tap escape", "wait 500", "tap escape"]


class RacingTest(unittest.TestCase):
    def test_a_three_lap_race_counts_three_laps_that_add_up_to_the_race_time(self):
        run = play(Programs.racing, race_script(None, ["wait 200000"]), frame_ms=50)
        self.assertEqual(run.values("lap"), [1, 2, 3])
        laps = run.values("lap_ms")
        (finish,) = run.values("finish_ms")
        self.assertLessEqual(abs(sum(laps) - finish), len(laps))
        # The first lap is a whole loop from the grid, not the few metres to the start line.
        self.assertGreater(laps[0], 25_000)
        (position,) = run.values("finish_position")
        self.assertIn(position, range(1, 5))
        self.assertIsNotNone(run.returned_at)

    def test_race_times_are_the_same_at_any_frame_rate(self):
        script = race_script("down", ["wait 120000"])
        times = {frame_ms: play(Programs.racing, script, frame_ms=frame_ms).values("finish_ms")
                 for frame_ms in (20, 50)}
        self.assertEqual(len(times[20]), 1)
        self.assertEqual(times[20], times[50])

    def test_steered_race_times_barely_change_with_the_frame_rate(self):
        driving = ["wait 4000"]
        for side in ("right", "left", "right", "left") * 4:
            driving += [f"hold {side} 300", "wait 1500", "tap up", "wait 1500"]
        script = race_script("down", [*driving, "wait 90000"])
        (fast,) = play(Programs.racing, script, frame_ms=20).values("finish_ms")
        (slow,) = play(Programs.racing, script, frame_ms=50).values("finish_ms")
        # Keys only reach the race once per frame, so a slower frame rate may react a frame late.
        self.assertLess(abs(fast - slow) / fast, 0.02)

    def test_escape_on_the_title_returns_to_the_boot_menu(self):
        run = play(Programs.racing, ["wait 500", "tap escape"])
        self.assertIsNotNone(run.returned_at)
        self.assertEqual(run.values("race_track"), [])


class CafeEconomyTest(unittest.TestCase):
    def strategy(self, name: str, seed: int) -> dict[str, str]:
        result = subprocess.run([str(Programs.strategies), name, str(seed)], capture_output=True, text=True,
                                check=True, timeout=60)
        words = result.stdout.split()
        return dict(zip(words[::2], words[1::2]))

    def test_a_sensible_owner_reaches_the_goal_in_time(self):
        for seed in (1, 2, 3):
            with self.subTest(seed=seed):
                result = self.strategy("sensible", seed)
                self.assertEqual(result["outcome"], "won")
                self.assertLess(int(result["day"]), LAST_DAY)

    def test_an_owner_who_does_nothing_loses(self):
        result = self.strategy("idle", 1)
        self.assertIn(result["outcome"], ("out_of_time", "bankrupt"))
        self.assertLess(int(result["cash"]), STARTING_DOLLARS)

    def test_spending_everything_at_once_goes_bankrupt(self):
        self.assertEqual(self.strategy("reckless", 1)["outcome"], "bankrupt")

    def test_buying_and_selling_never_makes_money(self):
        flipper = self.strategy("flipper", 1)
        self.assertEqual(flipper["outcome"], "bankrupt")
        self.assertLessEqual(int(flipper["most_cash"]), STARTING_DOLLARS)

    def test_the_highest_prices_empty_the_cafe(self):
        result = self.strategy("greedy", 1)
        self.assertNotEqual(result["outcome"], "won")
        self.assertLess(int(result["cash"]), int(result["most_cash"]))

    def test_the_same_seed_plays_the_same_game(self):
        self.assertEqual(self.strategy("sensible", 5), self.strategy("sensible", 5))
        self.assertNotEqual(self.strategy("sensible", 5), self.strategy("sensible", 6))


class CafeGameTest(unittest.TestCase):
    def test_a_cafe_left_alone_plays_to_the_end_and_back_to_the_boot_menu(self):
        # New game, skip the introduction, fastest speed, then close each day's report.
        script = ["wait 500", "tap enter", "wait 300", "tap escape", "wait 300", "tap tab", "wait 100", "tap tab"]
        for _ in range(LAST_DAY):
            script += ["wait 23000", "tap enter"]
        script += ["wait 1000", "tap enter", "wait 500", "tap escape"]
        run = play(Programs.tycoon, script, frame_ms=100, max_ms=2_000_000)
        self.assertEqual(run.values("day"), list(range(1, LAST_DAY + 1)))
        self.assertEqual(run.values("outcome"), [3])  # OUTCOME_OUT_OF_TIME
        self.assertIsNotNone(run.returned_at)

    def test_buying_a_machine_takes_its_price(self):
        # New game, skip the introduction, build the first item (an Office PC) on the cursor's tile.
        script = ["wait 500", "tap enter", "wait 300", "tap escape", "wait 300", "tap enter", "wait 200",
                  "tap enter", "wait 200", "tap space", "wait 200", "tap escape", "wait 200", "tap down",
                  "wait 100", "tap down", "wait 100", "tap enter", "wait 300", "tap escape"]
        run = play(Programs.tycoon, script)
        self.assertEqual(run.values("buy"), [1])  # ITEM_OFFICE_PC
        self.assertIsNotNone(run.returned_at)


if __name__ == "__main__":
    unittest.main()
