"""High-level operations on a dorm roster ("the application service").

Every public method validates its inputs, updates the state and writes the
data file, so the CLI (and any other front end) stays a thin formatting layer.
"""

import os
from datetime import date, datetime, timedelta
from pathlib import Path

from . import store
from .errors import ValidationError
from .models import REASONS, Absence, DormState, DutyEntry, Status
from .scheduler import (
    MODES,
    Objective,
    build_schedule,
    fairness_metrics,
)

def date_range(start, end):
    """Inclusive list of dates from *start* to *end*."""
    return [start + timedelta(days=offset) for offset in range((end - start).days + 1)]


def _absence_order(absence):
    return (absence.start, absence.id)


class AbsenceResult:
    """An absence plus the conflicts it caused and the days repaired."""

    def __init__(self, absence, conflicts=None, rescheduled=None):
        self.absence = absence
        self.conflicts = [] if conflicts is None else conflicts
        self.rescheduled = [] if rescheduled is None else rescheduled


class GenerationReport:
    """What a generate/reschedule call did and how fair the result is."""

    def __init__(self, start, end, mode, method, entries, closed_days,
                 fixed_days, base_loads, new_counts, loads, active,
                 objective, fairness):
        self.start = start
        self.end = end
        self.mode = mode
        self.method = method
        self.entries = entries
        self.closed_days = closed_days
        self.fixed_days = fixed_days
        self.base_loads = base_loads
        self.new_counts = new_counts
        self.loads = loads
        self.active = active
        self.objective = objective
        self.fairness = fairness

    @property
    def open_days(self):
        """Days in the report that actually have someone assigned."""
        return [day for day, entry in self.entries if entry.status != Status.CLOSED]


class MemberStats:
    """Counters for one member inside a reporting window."""

    def __init__(self, member, away_days, available_days, assigned, done,
                 pending, missed, all_time, next_duty, share):
        self.member = member
        self.away_days = away_days
        self.available_days = available_days
        self.assigned = assigned
        self.done = done
        self.pending = pending
        self.missed = missed
        self.all_time = all_time
        self.next_duty = next_duty
        self.share = share


class StatsReport:
    """A table of MemberStats plus fairness figures for two windows."""

    def __init__(self, start, end, today, rows, fairness_all, fairness_range):
        self.start = start
        self.end = end
        self.today = today
        self.rows = rows
        self.fairness_all = fairness_all
        self.fairness_range = fairness_range


class DutyService:
    """Stateful facade over one data file."""

    def __init__(self, path, state):
        self.path = Path(path)
        self.state = state

    # ------------------------------------------------------------------ setup
    @classmethod
    def create(cls, path, members, overwrite=False):
        cleaned = [name.strip() for name in members if name and name.strip()]
        if len(cleaned) < 2:
            raise ValidationError("at least two roommates are required")
        if len(set(cleaned)) != len(cleaned):
            raise ValidationError("member names must be unique")
        target = Path(path)
        if target.exists() and not overwrite:
            raise ValidationError(
                "data file {0} already exists; use --force to overwrite it".format(target)
            )
        state = DormState(members=cleaned)
        store.save_state(target, state)
        return cls(target, state)

    @classmethod
    def open(cls, path):
        state = store.load_state(path)
        return cls(path, state)

    def _save(self):
        store.save_state(self.path, self.state)

    # ------------------------------------------------------------- utilities
    def _check_member(self, member):
        if member not in self.state.members:
            raise ValidationError(
                "unknown member {0!r}; known members: {1}".format(
                    member, ", ".join(self.state.members)
                )
            )

    def _require_entry(self, day):
        entry = self.state.assignments.get(day)
        if entry is None:
            raise ValidationError("no duty is scheduled on {0}".format(day.isoformat()))
        return entry

    def _is_available(self, member, day):
        return not any(a.covers(day) and a.member == member for a in self.state.absences)

    def _last_assigned(self, minimum=None):
        days = [d for d in self.state.assignments if minimum is None or d >= minimum]
        if not days:
            message = "there are no scheduled days"
            if minimum:
                message += " on or after {0}".format(minimum.isoformat())
            raise ValidationError(message)
        return max(days)

    # -------------------------------------------------------------- absences
    def add_absence(self, member, start, end, reason="home", note="", reassign=False):
        """Record an absence; optionally repair conflicting pending duties.

        A conflict is a *pending* (not yet completed) day inside the absence
        window that is currently assigned to *member*.  Without ``reassign``
        the clash is only reported; with ``reassign`` the remaining schedule
        is re-optimised from the first conflicting day onwards.
        """
        self._check_member(member)
        if reason not in REASONS:
            raise ValidationError(
                "unknown reason {0!r}; expected one of: {1}".format(
                    reason, ", ".join(REASONS)
                )
            )
        if end < start:
            raise ValidationError("end date must not be before start date")

        conflicts = []
        for day, entry in self.state.assignments.items():
            if (
                entry.member == member
                and entry.status == Status.SCHEDULED
                and start <= day <= end
            ):
                conflicts.append(day)
        conflicts.sort()

        absence = Absence(
            id=self.state.next_absence_id,
            member=member,
            start=start,
            end=end,
            reason=reason,
            note=note,
        )
        self.state.absences.append(absence)
        self.state.next_absence_id += 1

        rescheduled = []
        if reassign and conflicts:
            report = self._rebuild(
                conflicts[0], self._last_assigned(conflicts[0]), self.state.mode, "auto"
            )
            rescheduled = [day for day, _entry in report.entries]
        self._save()
        return AbsenceResult(absence=absence, conflicts=conflicts, rescheduled=rescheduled)

    def remove_absence(self, absence_id):
        for index, absence in enumerate(self.state.absences):
            if absence.id == absence_id:
                removed = self.state.absences.pop(index)
                self._save()
                return removed
        raise ValidationError("no absence with id {0}".format(absence_id))

    def absences(self):
        return sorted(self.state.absences, key=_absence_order)

    # ------------------------------------------------------------ scheduling
    def generate_schedule(self, start, end, mode=None, exact="auto"):
        """(Re)build the roster for every day from *start* to *end* inclusive.

        Pending days in the window are replaced; completed days are kept and
        counted as load, and the remaining days are scheduled around them.
        """
        if end < start:
            raise ValidationError("end date must not be before start date")
        return self._rebuild(start, end, mode or self.state.mode, exact)

    def reschedule(self, start, end=None, mode=None, exact="auto"):
        """Re-optimise pending days from *start* to *end* (default: last scheduled day)."""
        if end is None:
            end = self._last_assigned(start)
        if end < start:
            raise ValidationError("end date must not be before start date")
        return self._rebuild(start, end, mode or self.state.mode, exact)

    def _rebuild(self, start, end, mode, exact):
        if mode not in MODES:
            raise ValidationError(
                "unknown mode {0!r}; expected one of: {1}".format(mode, ", ".join(MODES))
            )
        members = self.state.members
        assignments = self.state.assignments

        # 1. Duties already credited before the window count as base load.
        base = {}
        for name in members:
            base[name] = 0
        for day, entry in assignments.items():
            if day < start and entry.status != Status.CLOSED and entry.member is not None:
                base[entry.member] += 1

        # 2. Completed days inside the window are fixed and kept.
        fixed_days = []
        for day, entry in assignments.items():
            if start <= day <= end and entry.status == Status.DONE and entry.member is not None:
                fixed_days.append(day)
                base[entry.member] += 1
        fixed_set = set(fixed_days)

        # 3. Drop every pending day inside the window; they will be rebuilt.
        for day in [d for d, e in assignments.items() if start <= d <= end and e.status != Status.DONE]:
            del assignments[day]

        # 4. Solve the remaining days.
        solver_days = [day for day in date_range(start, end) if day not in fixed_set]
        result = build_schedule(
            members=members,
            days=solver_days,
            is_available=self._is_available,
            base_loads=base,
            mode=mode,
            exact=exact,
        )
        for day, member in result.assignments.items():
            assignments[day] = DutyEntry(member=member, status=Status.SCHEDULED)
        for day in result.closed_days:
            assignments[day] = DutyEntry(member=None, status=Status.CLOSED)

        self.state.mode = mode
        self._save()

        entries = [(day, assignments[day]) for day in sorted(assignments) if start <= day <= end]
        active_loads = [result.loads[name] for name in result.active]
        return GenerationReport(
            start=start,
            end=end,
            mode=mode,
            method=result.method,
            entries=entries,
            closed_days=sorted(result.closed_days),
            fixed_days=sorted(fixed_days),
            base_loads=base,
            new_counts=dict(result.new_counts),
            loads=dict(result.loads),
            active=list(result.active),
            objective=result.objective,
            fairness=fairness_metrics(active_loads),
        )

    # ------------------------------------------------------------ day-to-day
    def mark_done(self, day):
        entry = self._require_entry(day)
        if entry.status == Status.CLOSED:
            raise ValidationError(
                "{0} is closed (nobody was available); nothing to complete".format(day.isoformat())
            )
        if entry.status == Status.DONE:
            raise ValidationError("the duty on {0} is already marked as done".format(day.isoformat()))
        entry.status = Status.DONE
        entry.completed_at = datetime.now().isoformat(timespec="seconds")
        self._save()
        return entry

    def swap(self, first, second):
        """Swap the assignees of two pending days (both must be available)."""
        if first == second:
            raise ValidationError("choose two different dates to swap")
        entry_a = self._require_entry(first)
        entry_b = self._require_entry(second)
        for day, entry in ((first, entry_a), (second, entry_b)):
            if entry.status == Status.CLOSED:
                raise ValidationError("{0} is closed; it cannot be swapped".format(day.isoformat()))
            if entry.status == Status.DONE:
                raise ValidationError(
                    "the duty on {0} is already completed; it cannot be swapped".format(
                        day.isoformat()
                    )
                )
        member_a = entry_a.member
        member_b = entry_b.member
        assert member_a is not None and member_b is not None
        if member_a == member_b:
            raise ValidationError("both days are already assigned to {0}".format(member_a))
        if not self._is_available(member_a, second):
            raise ValidationError(
                "{0} is away on {1}; swap rejected".format(member_a, second.isoformat())
            )
        if not self._is_available(member_b, first):
            raise ValidationError(
                "{0} is away on {1}; swap rejected".format(member_b, first.isoformat())
            )
        entry_a.member, entry_b.member = member_b, member_a
        self._save()
        return member_a, member_b

    def today_entry(self, today=None):
        """Today's duty, or the next upcoming one if today has none."""
        today = today or date.today()
        if today in self.state.assignments:
            return today, self.state.assignments[today]
        upcoming = sorted(d for d in self.state.assignments if d > today)
        if upcoming:
            return upcoming[0], self.state.assignments[upcoming[0]]
        return None

    def entries(self, start=None, end=None):
        out = []
        for day in sorted(self.state.assignments):
            if start is not None and day < start:
                continue
            if end is not None and day > end:
                continue
            out.append((day, self.state.assignments[day]))
        return out

    # ------------------------------------------------------------- reporting
    def stats(self, start=None, end=None, today=None):
        today = today or date.today()
        assigned_days = sorted(self.state.assignments)
        if start is None:
            start = assigned_days[0] if assigned_days else today
        if end is None:
            end = assigned_days[-1] if assigned_days else today
        if end < start:
            raise ValidationError("end date must not be before start date")
        span = date_range(start, end)

        raw_rows = []
        for member in self.state.members:
            away = 0
            for day in span:
                if not self._is_available(member, day):
                    away += 1
            assigned = done = pending = missed = all_time = 0
            next_duty = None
            for day, entry in self.state.assignments.items():
                if entry.member != member or entry.status == Status.CLOSED:
                    continue
                all_time += 1
                if entry.status == Status.SCHEDULED and day >= today:
                    if next_duty is None or day < next_duty:
                        next_duty = day
                if not (start <= day <= end):
                    continue
                assigned += 1
                if entry.status == Status.DONE:
                    done += 1
                elif day < today:
                    missed += 1
                else:
                    pending += 1
            raw_rows.append({
                "member": member,
                "away": away,
                "assigned": assigned,
                "done": done,
                "pending": pending,
                "missed": missed,
                "all_time": all_time,
                "next_duty": next_duty,
            })

        total_assigned = 0
        for row in raw_rows:
            total_assigned += row["assigned"]
        rows = []
        for row in raw_rows:
            if total_assigned:
                share = row["assigned"] / total_assigned
            else:
                share = 0.0
            rows.append(MemberStats(
                member=row["member"],
                away_days=row["away"],
                available_days=len(span) - row["away"],
                assigned=row["assigned"],
                done=row["done"],
                pending=row["pending"],
                missed=row["missed"],
                all_time=row["all_time"],
                next_duty=row["next_duty"],
                share=share,
            ))

        all_time_values = []
        assigned_values = []
        for row in raw_rows:
            all_time_values.append(row["all_time"])
            assigned_values.append(row["assigned"])
        return StatsReport(
            start=start,
            end=end,
            today=today,
            rows=rows,
            fairness_all=fairness_metrics(all_time_values),
            fairness_range=fairness_metrics(assigned_values),
        )
