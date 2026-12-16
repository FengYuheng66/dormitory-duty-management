"""单元测试：测试工具函数、值日表与三种导出。"""
import unittest
import tempfile
from pathlib import Path
from dorm_duty.__main__ import (
    display_width, pad, ics_escape, fold, build_roster,
    export_csv, export_ics, export_html,
)


class TestHelpers(unittest.TestCase):
    def test_display_width_chinese(self):
        self.assertEqual(display_width("张"), 2)
        self.assertEqual(display_width("A"), 1)
        self.assertEqual(display_width("张A"), 3)

    def test_pad_aligns_chinese(self):
        self.assertEqual(display_width(pad("张", 4)), 4)

    def test_ics_escape(self):
        self.assertEqual(ics_escape("a;b,c\\d"), "a\\;b\\,c\\\\d")

    def test_fold_short_line(self):
        self.assertEqual(fold("hello"), "hello")

    def test_fold_long_line(self):
        for part in fold("x" * 100).split("\r\n"):
            self.assertLessEqual(len(part.encode("utf-8")), 75)


class TestRoster(unittest.TestCase):
    def test_roster_length(self):
        self.assertEqual(len(build_roster(14)), 14)

    def test_roster_fields(self):
        e = build_roster(1)[0]
        self.assertIn("date", e)
        self.assertIn("assignee", e)
        self.assertIn("status", e)


class TestExport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.entries = build_roster(7)

    def tearDown(self):
        self.tmp.cleanup()

    def test_csv_has_bom_and_header(self):
        p = self.dir / "r.csv"
        export_csv(self.entries, p)
        raw = p.read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))  # BOM
        self.assertIn(b"date,weekday,assignee,status", raw)

    def test_ics_structure(self):
        p = self.dir / "r.ics"
        export_ics(self.entries, p)
        raw = p.read_bytes()
        self.assertIn(b"BEGIN:VCALENDAR", raw)
        self.assertIn(b"UID:", raw)
        self.assertIn(b"\r\n", raw)  # CRLF 行尾

    def test_html_self_contained(self):
        p = self.dir / "r.html"
        export_html(self.entries, p)
        text = p.read_text(encoding="utf-8")
        self.assertIn("<table", text)
        self.assertNotIn("http://", text)
        self.assertNotIn("https://", text)
        self.assertNotIn("<script", text)


if __name__ == "__main__":
    unittest.main()