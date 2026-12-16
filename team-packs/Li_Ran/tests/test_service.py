"""Unit tests for dorm_duty.service and dorm_duty.store."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from dorm_duty import store
from dorm_duty.errors import DataError, ValidationError
from dorm_duty.models import Status
from dorm_duty.service import DutyService

NAMES = ["Chen Yu", "Li Ran", "Wang Hao", "Zhao Ming"]
DAY0 = date(2026, 12, 15)


def add_days(count: int, start: date = DAY0) -> list[date]:
    return [start + timedelta(days=i) for i in range(count)]


class ServiceTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp_path = Path(self._tmp.name)
        self.path = self.tmp_path / "dorm.json"
        self.service = DutyService.create(self.path, NAMES)

    def reopen(self) -> DutyService:
        return DutyService.open(self.path)


class SetupAndPersistenceTests(ServiceTestCase):
    def test_create_validates_members_and_existing_file(self):
        with self.assertRaises(ValidationError):
            DutyService.create(self.tmp_path / "x.json", ["Only One"])
        with self.assertRaises(ValidationError):
            DutyService.create(self.tmp_path / "x.json", ["A", "A"])
        with self.assertRaises(ValidationError):
            DutyService.create(self.path, ["A", "B"])  # already exists
        replaced = DutyService.create(self.path, ["A", "B"], overwrite=True)
        self.assertEqual(replaced.state.members, ["A", "B"])

    def test_open_missing_file_raises_data_error(self):
        with self.assertRaises(DataError):
            DutyService.open(self.tmp_path / "missing.json")

    def test_state_roundtrip_and_absence_ids(self):
        self.service.add_absence("Li Ran", date(2026, 12, 20), date(2026, 12, 22), note="train home")
        self.service.add_absence("Wang Hao", date(2026, 12, 24), date(2026, 12, 24), reason="sick")
        self.service.generate_schedule(DAY0, date(2027, 1, 14))
        self.service.mark_done(DAY0)

        reopened = self.reopen()
        self.assertEqual(reopened.state.members, NAMES)
        self.assertEqual(len(reopened.state.absences), 2)
        self.assertEqual([a.id for a in reopened.absences()], [1, 2])
        self.assertEqual(reopened.state.mode, "equal")
        self.assertEqual(store.state_to_dict(reopened.state), store.state_to_dict(self.service.state))

        removed = reopened.remove_absence(1)
        self.assertEqual(removed.member, "Li Ran")
        self.assertEqual(self.reopen().state.next_absence_id, 3)
        new_absence = self.reopen().add_absence("Zhao Ming", date(2027, 1, 5), date(2027, 1, 6)).absence
        self.assertEqual(new_absence.id, 3)  # ids are never reused
        with self.assertRaises(ValidationError):
            self.service.remove_absence(99)

    def test_save_is_atomic_and_leaves_no_temporary_files(self):
        self.service.add_absence("Li Ran", date(2026, 12, 20), date(2026, 12, 21))
        self.service.generate_schedule(DAY0, DAY0 + timedelta(days=5))
        leftovers = sorted(p.name for p in self.tmp_path.iterdir())
        self.assertEqual(leftovers, ["dorm.json"])

    def test_non_ascii_member_names_roundtrip(self):
        path = self.tmp_path / "cn.json"
        service = DutyService.create(path, ["张三", "李四", "王五", "赵六"])
        service.add_absence("李四", date(2026, 12, 20), date(2026, 12, 22), note="回家")
        service.generate_schedule(DAY0, date(2026, 12, 25))
        reopened = DutyService.open(path)
        self.assertEqual(reopened.state.members, ["张三", "李四", "王五", "赵六"])
        for day, entry in reopened.entries(start=date(2026, 12, 20), end=date(2026, 12, 22)):
            self.assertNotEqual(entry.member, "李四")
        raw = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(raw["assignments"]["2026-12-15"]["status"], "scheduled")


class AbsenceAndScheduleTests(ServiceTestCase):
    def test_add_absence_validation(self):
        with self.assertRaises(ValidationError):
            self.service.add_absence("Nobody", DAY0, DAY0)
        with self.assertRaises(ValidationError):
            self.service.add_absence("Li Ran", DAY0, DAY0 - timedelta(days=1))
        with self.assertRaises(ValidationError):
            self.service.add_absence("Li Ran", DAY0, DAY0, reason="holiday")

    def test_rules_for_absence_days(self):
        days = add_days(31)
        end = days[-1]
        self.service.add_absence("Li Ran", date(2026, 12, 20), date(2026, 12, 22))
        self.service.add_absence("Wang Hao", date(2026, 12, 31), date(2027, 1, 2))
        report = self.service.generate_schedule(DAY0, end)

        self.assertEqual(report.method, "exact")
        self.assertEqual(len(report.entries), 31)
        self.assertEqual(report.closed_days, [])
        self.assertEqual(sum(report.new_counts.values()), 31)
        self.assertLessEqual(report.fairness["spread"], 1)
        for day, entry in report.entries:
            self.assertEqual(entry.status, Status.SCHEDULED)
            self.assertIn(entry.member, NAMES)
        for day in [date(2026, 12, 20), date(2026, 12, 21), date(2026, 12, 22)]:
            self.assertNotEqual(self.service.state.assignments[day].member, "Li Ran")
        for day in [date(2026, 12, 31), date(2027, 1, 1), date(2027, 1, 2)]:
            self.assertNotEqual(self.service.state.assignments[day].member, "Wang Hao")

        # Report totals are self-consistent and persisted.
        for member in NAMES:
            self.assertEqual(report.loads[member], report.base_loads[member] + report.new_counts[member])
        self.assertEqual(len(self.reopen().entries()), 31)

    def test_day_with_nobody_available_is_closed(self):
        for member in NAMES:
            self.service.add_absence(member, date(2026, 12, 25), date(2026, 12, 26), reason="home")
        report = self.service.generate_schedule(DAY0, date(2026, 12, 31))
        self.assertEqual(report.closed_days, [date(2026, 12, 25), date(2026, 12, 26)])
        self.assertEqual(len(report.open_days), 15)
        for day in report.closed_days:
            entry = self.service.state.assignments[day]
            self.assertEqual(entry.status, Status.CLOSED)
            self.assertIsNone(entry.member)
        # A closed day is not counted as anyone's duty.
        self.assertEqual(sum(report.new_counts.values()), 15)
        # Re-running after everyone is back reopens the days.
        for absence in list(self.service.absences()):
            self.service.remove_absence(absence.id)
        reopened_report = self.reopen().generate_schedule(DAY0, date(2026, 12, 31))
        self.assertEqual(reopened_report.closed_days, [])
        self.assertEqual(len(reopened_report.open_days), 17)

    def test_validation_of_ranges(self):
        with self.assertRaises(ValidationError):
            self.service.generate_schedule(date(2026, 12, 20), date(2026, 12, 19))
        with self.assertRaises(ValidationError):
            self.service.generate_schedule(DAY0, DAY0, mode="random")
        with self.assertRaises(ValidationError):
            self.service.reschedule(DAY0)  # nothing scheduled yet

    def test_second_period_uses_history_as_base_load(self):
        first = self.service.generate_schedule(DAY0, date(2027, 1, 14))
        self.assertEqual(sorted(first.new_counts.values()), [7, 8, 8, 8])
        second = self.service.generate_schedule(date(2027, 1, 15), date(2027, 2, 13))
        for member in NAMES:
            self.assertEqual(second.base_loads[member], first.new_counts[member])
            self.assertEqual(second.loads[member], first.new_counts[member] + second.new_counts[member])
        totals = list(second.loads.values())
        self.assertLessEqual(max(totals) - min(totals), 1)

    def test_proportional_mode_is_remembered_and_used_by_reschedule(self):
        report = self.service.generate_schedule(DAY0, date(2027, 1, 14), mode="proportional")
        self.assertEqual(report.mode, "proportional")
        self.assertEqual(self.reopen().state.mode, "proportional")
        later = self.reopen().reschedule(date(2027, 1, 10))
        self.assertEqual(later.mode, "proportional")
        self.assertEqual(later.start, date(2027, 1, 10))
        self.assertEqual(later.end, date(2027, 1, 14))


class CompletionAndRepairTests(ServiceTestCase):
    def test_regenerate_keeps_completed_days(self):
        self.service.generate_schedule(DAY0, DAY0 + timedelta(days=9))
        done_day = DAY0 + timedelta(days=1)
        done_member = self.service.state.assignments[done_day].member
        entry = self.service.mark_done(done_day)
        self.assertEqual(entry.status, Status.DONE)
        self.assertIsNotNone(entry.completed_at)

        report = self.service.generate_schedule(DAY0, DAY0 + timedelta(days=9))
        self.assertEqual(report.fixed_days, [done_day])
        kept = self.service.state.assignments[done_day]
        self.assertEqual(kept.status, Status.DONE)
        self.assertEqual(kept.member, done_member)
        self.assertEqual(kept.completed_at, entry.completed_at)
        # The completed duty is credited to the member and excluded from new counts.
        self.assertEqual(report.base_loads[done_member], 1)
        self.assertEqual(report.new_counts[done_member], report.loads[done_member] - 1)
        self.assertEqual(sum(report.new_counts.values()), 9)

    def test_absence_without_reassign_only_reports_conflicts(self):
        self.service.generate_schedule(DAY0, DAY0 + timedelta(days=13))
        target_day, target_entry = next(
            (d, e) for d, e in self.service.entries() if e.member == "Li Ran"
        )
        before = {d: (e.member, e.status) for d, e in self.service.entries()}
        result = self.service.add_absence("Li Ran", target_day, target_day)
        self.assertEqual(result.conflicts, [target_day])
        self.assertEqual(result.rescheduled, [])
        after = {d: (e.member, e.status) for d, e in self.service.entries()}
        self.assertEqual(before, after)  # nothing was changed automatically

        report = self.service.reschedule(target_day)
        self.assertEqual(report.start, target_day)
        self.assertEqual(report.end, DAY0 + timedelta(days=13))
        self.assertNotEqual(self.service.state.assignments[target_day].member, "Li Ran")
        for d, e in self.service.entries(start=target_day, end=target_day):
            self.assertNotEqual(e.member, "Li Ran")

    def test_absence_with_reassign_repairs_the_roster(self):
        self.service.generate_schedule(DAY0, DAY0 + timedelta(days=29))
        first_day = DAY0
        self.service.mark_done(first_day)
        done_member = self.service.state.assignments[first_day].member
        li_days = sorted(d for d, e in self.service.entries() if e.member == "Li Ran" and d != first_day)
        start = li_days[0]
        end = li_days[1]  # two of Li Ran's duties, about a week apart at most
        before_start = {
            d: (e.member, e.status) for d, e in self.service.entries() if d < start
        }

        result = self.service.add_absence("Li Ran", start, end, reassign=True)
        self.assertTrue(result.conflicts)
        self.assertEqual(result.conflicts[0], start)
        self.assertEqual(result.rescheduled[0], start)

        # No pending duty of Li Ran remains inside the absence window.
        for day in add_days((end - start).days + 1, start):
            entry = self.service.state.assignments[day]
            if entry.status == Status.SCHEDULED:
                self.assertNotEqual(entry.member, "Li Ran")
        # Completed day is untouched.
        self.assertEqual(self.service.state.assignments[first_day].status, Status.DONE)
        self.assertEqual(self.service.state.assignments[first_day].member, done_member)
        # Days before the first conflict are untouched.
        after_start = {d: (e.member, e.status) for d, e in self.service.entries() if d < start}
        self.assertEqual(before_start, after_start)
        # Every day in the window is still covered, and the overall workload
        # stays balanced once the repaired window is counted in.
        window = self.service.stats(start, end)
        self.assertEqual(sum(row.assigned for row in window.rows), (end - start).days + 1)
        overall = self.service.stats(DAY0, DAY0 + timedelta(days=29))
        self.assertLessEqual(overall.fairness_all["spread"], 1.0)
        self.assertEqual(overall.rows[1].away_days, (end - start).days + 1)

    def test_reassign_flag_without_conflicts_changes_nothing(self):
        self.service.generate_schedule(DAY0, DAY0 + timedelta(days=6))
        before = {d: e.member for d, e in self.service.entries()}
        result = self.service.add_absence("Li Ran", DAY0 + timedelta(days=40), DAY0 + timedelta(days=41), reassign=True)
        self.assertEqual(result.conflicts, [])
        self.assertEqual(result.rescheduled, [])
        self.assertEqual(before, {d: e.member for d, e in self.service.entries()})

    def test_mark_done_rules(self):
        self.service.generate_schedule(DAY0, DAY0 + timedelta(days=2))
        with self.assertRaises(ValidationError):
            self.service.mark_done(DAY0 + timedelta(days=30))
        self.service.mark_done(DAY0)
        with self.assertRaises(ValidationError):
            self.service.mark_done(DAY0)
        self.service.mark_done(DAY0 + timedelta(days=1))
        with self.assertRaises(ValidationError):
            self.service.mark_done(DAY0 + timedelta(days=1))


class SwapTests(ServiceTestCase):
    def test_swap_success_and_validation(self):
        self.service.generate_schedule(DAY0, DAY0 + timedelta(days=11))
        days = add_days(12)
        first, second = days[0], days[1]
        member_a = self.service.state.assignments[first].member
        member_b = self.service.state.assignments[second].member
        self.assertNotEqual(member_a, member_b)

        swapped = self.service.swap(first, second)
        self.assertEqual(swapped, (member_a, member_b))
        self.assertEqual(self.service.state.assignments[first].member, member_b)
        self.assertEqual(self.service.state.assignments[second].member, member_a)

        with self.assertRaises(ValidationError):
            self.service.swap(first, first)
        with self.assertRaises(ValidationError):
            self.service.swap(first, DAY0 + timedelta(days=40))  # not scheduled

        self.service.mark_done(first)
        with self.assertRaises(ValidationError):
            self.service.swap(first, second)  # completed days are frozen

        third, fourth = days[2], days[3]
        self.service.add_absence(self.service.state.assignments[third].member, fourth, fourth)
        with self.assertRaises(ValidationError):
            self.service.swap(third, fourth)  # would assign an absent member

        fifth, sixth = days[8], days[9]
        self.service.add_absence(self.service.state.assignments[sixth].member, fifth, fifth)
        with self.assertRaises(ValidationError):
            self.service.swap(fifth, sixth)


class StatsTests(ServiceTestCase):
    def test_stats_counts_and_metrics(self):
        self.service.add_absence("Zhao Ming", DAY0 + timedelta(days=1), DAY0 + timedelta(days=2))
        self.service.generate_schedule(DAY0, DAY0 + timedelta(days=9))
        self.service.mark_done(DAY0)
        today = DAY0 + timedelta(days=3)
        report = self.service.stats(today=today)

        self.assertEqual(report.start, DAY0)
        self.assertEqual(report.end, DAY0 + timedelta(days=9))
        self.assertEqual(report.today, today)
        rows = {row.member: row for row in report.rows}
        self.assertEqual(rows["Zhao Ming"].away_days, 2)
        self.assertEqual(rows["Zhao Ming"].available_days, 8)
        self.assertEqual(rows["Li Ran"].away_days, 0)
        self.assertEqual(sum(row.assigned for row in report.rows), 10)
        self.assertAlmostEqual(sum(row.share for row in report.rows), 1.0)

        for row in report.rows:
            self.assertEqual(row.assigned, row.done + row.pending + row.missed)
            self.assertEqual(row.all_time, row.assigned)
            member_entries = [(d, e) for d, e in self.service.entries() if e.member == row.member]
            self.assertEqual(row.done, sum(1 for _, e in member_entries if e.status == Status.DONE))
            self.assertEqual(row.pending, sum(1 for d, e in member_entries if e.status == Status.SCHEDULED and d >= today))
            self.assertEqual(row.missed, sum(1 for d, e in member_entries if e.status == Status.SCHEDULED and d < today))
            upcoming = [d for d, e in member_entries if e.status == Status.SCHEDULED and d >= today]
            self.assertEqual(row.next_duty, min(upcoming) if upcoming else None)

        done_row = next(row for row in report.rows if row.done == 1)
        self.assertEqual(done_row.member, self.service.state.assignments[DAY0].member)
        self.assertEqual(report.fairness_all["spread"], 1.0)
        self.assertGreaterEqual(report.fairness_all["gini"], 0.0)

    def test_stats_on_empty_state_and_bad_range(self):
        today = date(2026, 12, 15)
        report = self.service.stats(today=today)
        self.assertEqual(report.start, today)
        self.assertEqual(report.end, today)
        for row in report.rows:
            self.assertEqual((row.assigned, row.all_time, row.next_duty), (0, 0, None))
        with self.assertRaises(ValidationError):
            self.service.stats(date(2026, 12, 20), date(2026, 12, 19))

    def test_today_entry_returns_today_or_next(self):
        self.service.generate_schedule(DAY0, DAY0 + timedelta(days=4))
        day, entry = self.service.today_entry(DAY0 + timedelta(days=1))
        self.assertEqual(day, DAY0 + timedelta(days=1))
        self.assertEqual(entry.member, self.service.state.assignments[DAY0 + timedelta(days=1)].member)
        nxt = self.service.today_entry(DAY0 + timedelta(days=99))
        self.assertIsNone(nxt)
        self.service.generate_schedule(DAY0 + timedelta(days=20), DAY0 + timedelta(days=25))
        self.assertIsNone(self.service.today_entry(DAY0 + timedelta(days=99)))  # after the last day
        after_gap = self.service.today_entry(DAY0 + timedelta(days=10))  # today falls in a gap
        self.assertEqual(after_gap[0], DAY0 + timedelta(days=20))
        # A closed day today is returned as-is.
        for member in NAMES:
            self.service.add_absence(member, DAY0 + timedelta(days=21), DAY0 + timedelta(days=21))
        self.service.generate_schedule(DAY0 + timedelta(days=20), DAY0 + timedelta(days=25))
        day, entry = self.service.today_entry(DAY0 + timedelta(days=21))
        self.assertEqual((day, entry.status), (DAY0 + timedelta(days=21), Status.CLOSED))


class StoreValidationTests(ServiceTestCase):
    def _corrupt(self, mutate) -> None:
        raw = json.loads(json.dumps(store.state_to_dict(self.service.state)))
        mutate(raw)
        self.path.write_text(json.dumps(raw), encoding="utf-8")
        with self.assertRaises(DataError):
            DutyService.open(self.path)

    def test_corrupt_files_raise_data_error(self):
        self.path.write_text("{not json", encoding="utf-8")
        with self.assertRaises(DataError):
            DutyService.open(self.path)
        store.save_state(self.path, self.service.state)  # restore a valid file

        self._corrupt(lambda raw: raw.update(schema_version=999))
        self._corrupt(lambda raw: raw.update(members=["A", "A"]))
        self._corrupt(lambda raw: raw.update(members=[]))
        self._corrupt(lambda raw: raw.update(assignments={"2026-12-15": {"member": "Ghost", "status": "scheduled"}}))
        self._corrupt(lambda raw: raw.update(assignments={"2026-12-15": {"member": "A", "status": "closed"}}))
        self._corrupt(lambda raw: raw.update(assignments={"2026-12-15": {"member": "A", "status": "unknown"}}))
        self._corrupt(lambda raw: raw.update(assignments={"15/12/2026": {"member": "A", "status": "done"}}))
        self._corrupt(lambda raw: raw["absences"].append(
            {"id": 1, "member": "Ghost", "start": "2026-12-15", "end": "2026-12-16"}
        ))
        self._corrupt(lambda raw: raw["absences"].append(
            {"id": 1, "member": "Li Ran", "start": "2026-12-16", "end": "2026-12-15"}
        ))


if __name__ == "__main__":
    unittest.main()
