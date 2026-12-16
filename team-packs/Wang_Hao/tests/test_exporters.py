"""Tests for CSV, iCalendar and HTML exports."""

from __future__ import annotations

import csv
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

from dorm_duty.exporters import write_csv, write_html, write_ics
from dorm_duty.models import Status
from dorm_duty.service import DutyService

NAMES = ["Chen Yu", "Li Ran", "Wang Hao", "Zhao Ming"]
START = date(2026, 12, 15)
END = date(2027, 1, 5)
TODAY = date(2026, 12, 16)
STAMP = datetime(2026, 12, 15, 15, 30, tzinfo=timezone.utc)


class ExporterTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp_path = Path(self._tmp.name)
        self.service = DutyService.create(self.tmp_path / "dorm.json", NAMES)
        # 2026-12-20: everyone is away -> closed day.
        for member in NAMES:
            self.service.add_absence(member, date(2026, 12, 20), date(2026, 12, 20), reason="home")
        self.service.add_absence("Li Ran", date(2026, 12, 22), date(2026, 12, 23))
        self.report = self.service.generate_schedule(START, END)
        self.service.mark_done(date(2026, 12, 15))
        self.entries = self.service.entries()
        self.stats = self.service.stats(START, END, today=TODAY)


class CsvTests(ExporterTestCase):
    def test_csv_rows_and_encoding(self):
        path = self.tmp_path / "out" / "roster.csv"
        count = write_csv(path, self.entries)
        self.assertEqual(count, 22)
        raw = path.read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))  # BOM so Excel reads UTF-8
        rows = list(csv.reader(raw.decode("utf-8-sig").splitlines()))
        self.assertEqual(rows[0], ["date", "weekday", "assignee", "status"])
        self.assertEqual(len(rows), 1 + 22)
        by_date = {row[0]: row for row in rows[1:]}
        self.assertEqual(by_date["2026-12-15"][1:], ["Tue", self.service.state.assignments[START].member, "done"])
        self.assertEqual(by_date["2026-12-20"][1:], ["Sun", "", "closed"])
        self.assertNotEqual(by_date["2026-12-22"][2], "Li Ran")
        self.assertNotEqual(by_date["2026-12-23"][2], "Li Ran")


class IcsTests(ExporterTestCase):
    def test_ics_structure_and_folding(self):
        path = self.tmp_path / "roster.ics"
        count = write_ics(path, self.entries, calendar_name="Dorm Duty Roster", dtstamp=STAMP)
        open_days = sum(1 for _, entry in self.entries if entry.status != Status.CLOSED)
        self.assertEqual(count, open_days)
        raw = path.read_bytes()
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))  # strictly CRLF
        text = raw.decode("utf-8")
        self.assertTrue(text.startswith("BEGIN:VCALENDAR\r\n"))
        self.assertTrue(text.endswith("END:VCALENDAR\r\n"))
        self.assertEqual(text.count("BEGIN:VEVENT"), open_days)
        self.assertEqual(text.count("END:VEVENT"), open_days)
        self.assertNotIn("DTSTART;VALUE=DATE:20261220", text)  # closed day produces no event
        self.assertNotIn("UID:dorm-duty-20261220", text)
        self.assertIn("DTSTART;VALUE=DATE:20261215\r\n", text)
        self.assertIn("DTEND;VALUE=DATE:20261216\r\n", text)
        self.assertIn("DTSTAMP:20261215T153000Z\r\n", text)
        self.assertIn("SUMMARY:Dorm duty: ", text)
        self.assertIn("(done)", text)
        uids = [line for line in text.split("\r\n") if line.startswith("UID:")]
        self.assertEqual(len(uids), len(set(uids)))
        for line in raw.split(b"\r\n"):
            self.assertLessEqual(len(line), 76)

    def test_ics_escapes_and_folds_long_lines(self):
        path = self.tmp_path / "weird.ics"
        long_name = "A very long roommate name, with; special\\characters " * 3
        service = DutyService.create(self.tmp_path / "weird.json", [long_name, "Second Person"])
        service.generate_schedule(date(2026, 12, 15), date(2026, 12, 15))
        entries = service.entries()
        count = write_ics(path, entries, dtstamp=STAMP)
        self.assertEqual(count, 1)
        raw = path.read_bytes()
        for line in raw.split(b"\r\n"):
            self.assertLessEqual(len(line), 76)
        joined = raw.decode("utf-8").replace("\r\n ", "")
        self.assertIn("\\, with\\; special\\\\characters", joined)


class HtmlTests(ExporterTestCase):
    def _write(self, **overrides) -> str:
        kwargs = dict(
            title="Dorm Duty Roster",
            entries=self.entries,
            stats=self.stats,
            absences=self.service.absences(),
            today=TODAY,
            generated_at=datetime(2026, 12, 15, 23, 30),
        )
        kwargs.update(overrides)
        path = self.tmp_path / "roster.html"
        count = write_html(path, **kwargs)
        self.assertEqual(count, len(kwargs["entries"]))
        return path.read_text(encoding="utf-8")

    def test_html_is_self_contained_and_complete(self):
        html = self._write()
        self.assertTrue(html.startswith("<!DOCTYPE html>"))
        self.assertIn('<meta charset="utf-8">', html)
        self.assertIn("<title>Dorm Duty Roster</title>", html)
        self.assertIn("Generated 15 Dec 2026, 23:30", html)
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)
        self.assertNotIn("<script", html)
        for member in NAMES:
            self.assertIn(member, html)
        for month in ("December 2026", "January 2027"):
            self.assertIn(month, html)
        self.assertIn("Closed", html)
        self.assertIn("no one available", html)
        self.assertIn("done", html)
        self.assertIn("Absences affecting this period", html)
        self.assertIn("22 calendar days", html)
        # KPI numbers: 21 open days, 1 completed, 1 closed day.
        self.assertIn('<div class="value">21</div><div class="label">Duties in roster</div>', html)
        self.assertIn('<div class="value">1</div><div class="label">Completed</div>', html)
        self.assertIn('<div class="value">1</div><div class="label">Closed days</div>', html)

    def test_html_escapes_dynamic_text(self):
        html = self._write(title="<script>alert(1)</script> & friends")
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt; &amp; friends", html)

    def test_html_marks_today(self):
        html_16 = self._write(today=date(2026, 12, 16))
        # 16 Dec 2026 is a scheduled day and is highlighted as "today".
        self.assertIn('<div class="cell today"><div class="daynum">16', html_16)
        html_17 = self._write(today=date(2026, 12, 17))
        self.assertIn('<div class="cell today"><div class="daynum">17', html_17)
        self.assertNotIn('<div class="cell today"><div class="daynum">16', html_17)


if __name__ == "__main__":
    unittest.main()
