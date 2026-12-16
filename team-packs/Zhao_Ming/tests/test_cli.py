"""End-to-end tests of the command line interface (run as a subprocess)."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MEMBERS = "Chen Yu,Li Ran,Wang Hao,Zhao Ming"


class CliTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp_path = Path(self._tmp.name)
        self.data = self.tmp_path / "dorm.json"
        self.env = dict(os.environ)
        self.env["PYTHONUTF8"] = "1"
        self.env["PYTHONIOENCODING"] = "utf-8"

    def run_cli(self, *args: object, expect: int = 0) -> subprocess.CompletedProcess:
        command = [sys.executable, "-m", "dorm_duty", "--data", str(self.data), *[str(a) for a in args]]
        proc = subprocess.run(
            command,
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=self.env,
            timeout=120,
        )
        self.assertEqual(
            proc.returncode,
            expect,
            msg=f"command: {command}\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}",
        )
        return proc

    def entry_for(self, day: str) -> tuple[str, str]:
        output = self.run_cli("show", "--from", day, "--to", day).stdout
        lines = [line for line in output.splitlines() if line.startswith(day)]
        self.assertEqual(len(lines), 1, msg=output)
        parts = lines[0].split()
        return " ".join(parts[2:-1]), parts[-1]

    def test_full_workflow(self) -> None:
        out = self.run_cli("init", "--members", MEMBERS).stdout
        self.assertIn("Initialised", out)
        self.assertIn("4. Zhao Ming", out)
        self.assertIn("1. Chen Yu", self.run_cli("members").stdout)

        self.assertIn("Absence #1 recorded: Li Ran", self.run_cli(
            "away", "add", "--member", "Li Ran", "--from", "2026-12-20", "--to", "2026-12-22"
        ).stdout)
        self.assertIn("Absence #2 recorded: Wang Hao", self.run_cli(
            "away", "add", "--member", "Wang Hao", "--from", "2026-12-31", "--to", "2027-01-02", "--note", "winter"
        ).stdout)
        listing = self.run_cli("away", "list").stdout
        self.assertIn("Li Ran", listing)
        self.assertIn("winter", listing)

        scheduled = self.run_cli("schedule", "--from", "2026-12-15", "--to", "2026-12-31").stdout
        self.assertIn("Schedule: 2026-12-15 -> 2026-12-31  (17 days)", scheduled)
        self.assertIn("Solver: exact dynamic programming", scheduled)
        self.assertIn("Workload", scheduled)
        self.assertIn("Fairness (4 active member(s))", scheduled)
        self.assertIn("Closed days: none", scheduled)

        proportional = self.run_cli(
            "schedule", "--from", "2026-12-15", "--to", "2026-12-31", "--mode", "proportional"
        ).stdout
        self.assertIn("Mode: proportional", proportional)
        back_to_equal = self.run_cli("schedule", "--from", "2026-12-15", "--to", "2026-12-31").stdout
        self.assertIn("Mode: proportional", back_to_equal)  # last mode is remembered

        window = self.run_cli("show", "--from", "2026-12-20", "--to", "2026-12-22").stdout
        self.assertEqual(sum(1 for line in window.splitlines() if line.startswith("2026-12-2")), 3)
        self.assertNotIn("Li Ran", window)

        self.assertIn("Marked 2026-12-15 as done", self.run_cli("done", "--date", "2026-12-15").stdout)
        self.assertEqual(self.entry_for("2026-12-15")[1], "done")

        today = self.run_cli("today").stdout
        self.assertTrue(today.startswith("Today is "), msg=today)
        stats = self.run_cli("stats").stdout
        self.assertIn("Fairness (all-time)", stats)
        self.assertIn("Assigned", stats)

        # Record an absence that clashes with an existing pending duty.
        member, status = self.entry_for("2026-12-19")
        self.assertEqual(status, "scheduled")
        warned = self.run_cli(
            "away", "add", "--member", member, "--from", "2026-12-19", "--to", "2026-12-19"
        )
        self.assertIn("Warning: 1 pending duty day(s) conflict", warned.stdout)
        self.assertIn("reschedule --from 2026-12-19", warned.stdout)

        repaired = self.run_cli("reschedule", "--from", "2026-12-19").stdout
        self.assertIn("Rescheduled: 2026-12-19 -> 2026-12-31", repaired)
        new_member, new_status = self.entry_for("2026-12-19")
        self.assertEqual(new_status, "scheduled")
        self.assertNotEqual(new_member, member)

        # Manual swap between two pending days.
        first_member, first_status = self.entry_for("2026-12-21")
        second_member, second_status = self.entry_for("2026-12-22")
        self.assertEqual((first_status, second_status), ("scheduled", "scheduled"))
        self.assertNotEqual(first_member, second_member)
        swapped = self.run_cli("swap", "2026-12-21", "2026-12-22").stdout
        self.assertIn("Swapped: 2026-12-21", swapped)
        self.assertEqual(self.entry_for("2026-12-21")[0], second_member)
        self.assertEqual(self.entry_for("2026-12-22")[0], first_member)

        # Exports.
        csv_path = self.tmp_path / "out" / "roster.csv"
        ics_path = self.tmp_path / "out" / "roster.ics"
        html_path = self.tmp_path / "out" / "roster.html"
        self.assertIn("CSV", self.run_cli("export", "--format", "csv", "--out", csv_path).stdout)
        self.assertIn("calendar event(s)", self.run_cli("export", "--format", "ics", "--out", ics_path).stdout)
        self.assertIn("HTML dashboard", self.run_cli("export", "--format", "html", "--out", html_path).stdout)
        self.assertIn("date,weekday,assignee,status", csv_path.read_text(encoding="utf-8-sig"))
        self.assertIn("BEGIN:VCALENDAR", ics_path.read_text(encoding="utf-8"))
        self.assertIn("<!DOCTYPE html>", html_path.read_text(encoding="utf-8"))

    def test_away_remove_and_reassign_flag(self) -> None:
        self.run_cli("init", "--members", MEMBERS)
        self.run_cli("away", "add", "--member", "Li Ran", "--from", "2026-12-20", "--to", "2026-12-22")
        removed = self.run_cli("away", "remove", "--id", "1").stdout
        self.assertIn("Removed absence #1", removed)
        self.assertIn("No absences recorded.", self.run_cli("away", "list").stdout)

        self.run_cli("schedule", "--from", "2026-12-15", "--to", "2026-12-31")
        member, _status = self.entry_for("2026-12-20")
        result = self.run_cli(
            "away", "add", "--member", member, "--from", "2026-12-20", "--to", "2026-12-20", "--reassign"
        ).stdout
        self.assertIn("Re-optimised", result)
        self.assertIn("no conflicts remain", result)
        self.assertNotEqual(self.entry_for("2026-12-20")[0], member)

    def test_validation_errors_return_exit_code_2(self) -> None:
        missing = self.run_cli("members", expect=2)
        self.assertIn("Error:", missing.stderr)
        self.assertIn("init", missing.stderr)

        self.run_cli("init", "--members", MEMBERS)
        cases = [
            (("away", "add", "--member", "Ghost", "--from", "2026-12-20", "--to", "2026-12-21"), "unknown member"),
            (("away", "add", "--member", "Li Ran", "--from", "20-12-2026", "--to", "2026-12-21"), "invalid date"),
            (("away", "add", "--member", "Li Ran", "--from", "2026-12-22", "--to", "2026-12-21"), "end date must not be before start date"),
            (("schedule", "--from", "2026-12-31", "--to", "2026-12-15"), "end date must not be before start date"),
            (("done", "--date", "2026-12-15"), "no duty is scheduled"),
            (("reschedule", "--from", "2026-12-15"), "no scheduled days"),
            (("init", "--members", MEMBERS), "already exists"),
            (("export", "--format", "html", "--out", self.tmp_path / "x.html"), "no duties are scheduled"),
        ]
        for arguments, expected in cases:
            with self.subTest(arguments=arguments):
                proc = self.run_cli(*arguments, expect=2)
                self.assertEqual(proc.stdout, "")
                self.assertIn("Error:", proc.stderr)
                self.assertIn(expected, proc.stderr)

        self.run_cli("init", "--members", MEMBERS, "--force")
        self.run_cli("schedule", "--from", "2026-12-15", "--to", "2026-12-18")
        self.assertIn("choose two different dates", self.run_cli("swap", "2026-12-15", "2026-12-15", expect=2).stderr)

    def test_help_and_version(self) -> None:
        command = [sys.executable, "-m", "dorm_duty"]
        help_proc = subprocess.run(command + ["--help"], cwd=str(PROJECT_ROOT), capture_output=True, text=True, env=self.env)
        self.assertEqual(help_proc.returncode, 0)
        for word in ("init", "away", "schedule", "reschedule", "swap", "stats", "export"):
            self.assertIn(word, help_proc.stdout)
        version_proc = subprocess.run(command + ["--version"], cwd=str(PROJECT_ROOT), capture_output=True, text=True, env=self.env)
        self.assertEqual(version_proc.returncode, 0)
        self.assertIn("dorm-duty 1.0.0", version_proc.stdout)


if __name__ == "__main__":
    unittest.main()
