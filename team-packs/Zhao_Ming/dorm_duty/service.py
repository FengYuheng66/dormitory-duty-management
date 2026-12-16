"""High-level operations on a dorm roster ("the application service").

Every public method validates its inputs, updates the state and writes the
data file, so the CLI (and any other front end) stays a thin formatting layer.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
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

_EPOCH = date(1970, 1, 1)


def date_range(start: date, end: date) -> list[date]:
    """Inclusive list of dates from *start* to *end*."""
    return [start + timedelta(days=offset) for offset in range((end - start).days + 1)]


@dataclass
class AbsenceResult:
    absence: Absence
    conflicts: list[date] = field(default_factory=list)     # clashes found before any repair
    rescheduled: list[date] = field(default_factory=list)   # days rebuilt by --reassign


@dataclass
class GenerationReport:
    start: date
    end: date
    mode: str
    method: str
    entries: list[tuple[date, DutyEntry]]
    closed_days: list[date]
    fixed_days: list[date]          # already completed days that were kept untouched
    base_loads: dict[str, int]      # duties credited before the rebuilt range
    new_counts: dict[str, int]      # duties assigned inside the range
    loads: dict[str, int]           # base + new
    active: list[str]
    objective: Objective
    fairness: dict[str, float]

    @property
    def open_days(self) -> list[date]:
        return [day for day, entry in self.entries if entry.status != Status.CLOSED]


@dataclass
class MemberStats:
    member: str
    away_days: int
    available_days: int
    assigned: int
    done: int
    pending: int
    missed: int
    all_time: int
    next_duty: date | None
    share: float


@dataclass
class StatsReport:
    start: date
    end: date
    today: date
    rows: list[MemberStats]
    fairness_all: dict[str, float]
    fairness_range: dict[str, float]


class DutyService:
    """Stateful facade over one data file."""

    def __init__(self, path: str | os.PathLike[str], state: DormState) -> None:
        self.path = Path(path)
        self.state = state

    # ------------------------------------------------------------------ setup
    @classmethod
    def create(
        cls,
        path: str | os.PathLike[str],
        members: list[str],
        overwrite: bool = False,
    ) -> "DutyService":
        cleaned = [name.strip() for name in members if name and name.strip()]
        if len(cleaned) < 2:
            raise ValidationError("at least two roommates are required")
        if len(set(cleaned)) != len(cleaned):
            raise ValidationError("member names must be unique")
        target = Path(path)
        if target.exists() and not overwrite:
            raise ValidationError(
                f"data file {target} already exists; use --force to overwrite it"
            )
        state = DormState(members=cleaned)
        store.save_state(target, state)
        return cls(target, state)

    @classmethod
    def open(cls, path: str | os.PathLike[str]) -> "DutyService":
        state = store.load_state(path)
        return cls(path, state)

    def _save(self) -> None:
        store.save_state(self.path, self.state)

    # ------------------------------------------------------------- utilities
    def _check_member(self, member: str) -> None:
        if member not in self.state.members:
            raise ValidationError(
                f"unknown member {member!r}; known members: {', '.join(self.state.members)}"
            )

    def _require_entry(self, day: date) -> DutyEntry:
        entry = self.state.assignments.get(day)
        if entry is None:
            raise ValidationError(f"no duty is scheduled on {day.isoformat()}")
        return entry

    def _is_available(self, member: str, day: date) -> bool:
        return not any(a.covers(day) and a.member == member for a in self.state.absences)

    def _last_assigned(self, minimum: date | None = None) -> date:
        days = [d for d in self.state.assignments if minimum is None or d >= minimum]
        if not days:
            raise ValidationError(
                "there are no scheduled days"
                + (f" on or after {minimum.isoformat()}" if minimum else "")
            )
        return max(days)

    # -------------------------------------------------------------- absences
    def add_absence(
        self,
        member: str,
        start: date,
        end: date,
        reason: str = "home",
        note: str = "",
        reassign: bool = False,
    ) -> AbsenceResult:
        """Record an absence; optionally repair conflicting pending duties.

        A conflict is a *pending* (not yet completed) day inside the absence
        window that is currently assigned to *member*.  Without ``reassign``
        the clash is only reported; with ``reassign`` the remaining schedule
        is re-optimised from the first conflicting day onwards.
        """
        self._check_member(member)
        if reason not in REASONS:
            raise ValidationError(f"unknown reason {reason!r}; expected one of: {', '.join(REASONS)}")
        if end < start:
            raise ValidationError("end date must not be before start date")

        conflicts = sorted(
            day
            for day, entry in self.state.assignments.items()
            if entry.member == member
            and entry.status == Status.SCHEDULED
            and start <= day <= end
        )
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

        rescheduled: list[date] = []
        if reassign and conflicts:
            report = self._rebuild(conflicts[0], self._last_assigned(conflicts[0]), self.state.mode, "auto")
            rescheduled = [day for day, _entry in report.entries]
        self._save()
        return AbsenceResult(absence=absence, conflicts=conflicts, rescheduled=rescheduled)

    def remove_absence(self, absence_id: int) -> Absence:
        for index, absence in enumerate(self.state.absences):
            if absence.id == absence_id:
                removed = self.state.absences.pop(index)
                self._save()
                return removed
        raise ValidationError(f"no absence with id {absence_id}")

    def absences(self) -> list[Absence]:
        return sorted(self.state.absences, key=lambda a: (a.start, a.id))

    # ------------------------------------------------------------ scheduling
    def generate_schedule(
        self,
        start: date,
        end: date,
        mode: str | None = None,
        exact: str = "auto",
    ) -> GenerationReport:
        """(Re)build the roster for every day from *start* to *end* inclusive.

        Pending days in the window are replaced; completed days are kept and
        counted as load, and the remaining days are scheduled around them.
        """
        if end < start:
            raise ValidationError("end date must not be before start date")
        return self._rebuild(start, end, mode or self.state.mode, exact)

    def reschedule(
        self,
        start: date,
        end: date | None = None,
        mode: str | None = None,
        exact: str = "auto",
    ) -> GenerationReport:
        """Re-optimise pending days from *start* to *end* (default: last scheduled day)."""
        if end is None:
            end = self._last_assigned(start)
        if end < start:
            raise ValidationError("end date must not be before start date")
        return self._rebuild(start, end, mode or self.state.mode, exact)

    def _rebuild(self, start: date, end: date, mode: str, exact: str) -> GenerationReport:
        if mode not in MODES:
            raise ValidationError(f"unknown mode {mode!r}; expected one of: {', '.join(MODES)}")
        members = self.state.members
        assignments = self.state.assignments

        # 1. Duties already credited before the window count as base load.
        base = {name: 0 for name in members}
        for day, entry in assignments.items():
            if day < start and entry.status != Status.CLOSED and entry.member is not None:
                base[entry.member] += 1

        # 2. Completed days inside the window are fixed and kept.
        fixed_days: list[date] = []
        fixed_members: dict[date, str] = {}
        for day, entry in assignments.items():
            if start <= day <= end and entry.status == Status.DONE and entry.member is not None:
                fixed_days.append(day)
                fixed_members[day] = entry.member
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
    def mark_done(self, day: date) -> DutyEntry:
        entry = self._require_entry(day)
        if entry.status == Status.CLOSED:
            raise ValidationError(f"{day.isoformat()} is closed (nobody was available); nothing to complete")
        if entry.status == Status.DONE:
            raise ValidationError(f"the duty on {day.isoformat()} is already marked as done")
        entry.status = Status.DONE
        entry.completed_at = datetime.now().isoformat(timespec="seconds")
        self._save()
        return entry

    def swap(self, first: date, second: date) -> tuple[str, str]:
        """Swap the assignees of two pending days (both must be available)."""
        if first == second:
            raise ValidationError("choose two different dates to swap")
        entry_a = self._require_entry(first)
        entry_b = self._require_entry(second)
        for day, entry in ((first, entry_a), (second, entry_b)):
            if entry.status == Status.CLOSED:
                raise ValidationError(f"{day.isoformat()} is closed; it cannot be swapped")
            if entry.status == Status.DONE:
                raise ValidationError(f"the duty on {day.isoformat()} is already completed; it cannot be swapped")
        member_a = entry_a.member
        member_b = entry_b.member
        assert member_a is not None and member_b is not None
        if member_a == member_b:
            raise ValidationError(f"both days are already assigned to {member_a}")
        if not self._is_available(member_a, second):
            raise ValidationError(f"{member_a} is away on {second.isoformat()}; swap rejected")
        if not self._is_available(member_b, first):
            raise ValidationError(f"{member_b} is away on {first.isoformat()}; swap rejected")
        entry_a.member, entry_b.member = member_b, member_a
        self._save()
        return member_a, member_b

    def today_entry(self, today: date | None = None) -> tuple[date, DutyEntry] | None:
        """Today's duty, or the next upcoming one if today has none."""
        today = today or date.today()
        if today in self.state.assignments:
            return today, self.state.assignments[today]
        upcoming = sorted(d for d in self.state.assignments if d > today)
        if upcoming:
            return upcoming[0], self.state.assignments[upcoming[0]]
        return None

    def entries(self, start: date | None = None, end: date | None = None) -> list[tuple[date, DutyEntry]]:
        out = []
        for day in sorted(self.state.assignments):
            if start is not None and day < start:
                continue
            if end is not None and day > end:
                continue
            out.append((day, self.state.assignments[day]))
        return out

    # ------------------------------------------------------------- reporting
    def stats(
        self,
        start: date | None = None,
        end: date | None = None,
        today: date | None = None,
    ) -> StatsReport:
        today = today or date.today()
        assigned_days = sorted(self.state.assignments)
        if start is None:
            start = assigned_days[0] if assigned_days else today
        if end is None:
            end = assigned_days[-1] if assigned_days else today
        if end < start:
            raise ValidationError("end date must not be before start date")
        span = date_range(start, end)

        raw_rows: list[dict] = []
        for member in self.state.members:
            away = sum(1 for day in span if not self._is_available(member, day))
            assigned = done = pending = missed = all_time = 0
            next_duty: date | None = None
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
            raw_rows.append(
                {
                    "member": member,
                    "away": away,
                    "assigned": assigned,
                    "done": done,
                    "pending": pending,
                    "missed": missed,
                    "all_time": all_time,
                    "next_duty": next_duty,
                }
            )

        total_assigned = sum(row["assigned"] for row in raw_rows)
        rows = [
            MemberStats(
                member=row["member"],
                away_days=row["away"],
                available_days=len(span) - row["away"],
                assigned=row["assigned"],
                done=row["done"],
                pending=row["pending"],
                missed=row["missed"],
                all_time=row["all_time"],
                next_duty=row["next_duty"],
                share=(row["assigned"] / total_assigned) if total_assigned else 0.0,
            )
            for row in raw_rows
        ]
        return StatsReport(
            start=start,
            end=end,
            today=today,
            rows=rows,
            fairness_all=fairness_metrics([row["all_time"] for row in raw_rows]),
            fairness_range=fairness_metrics([row["assigned"] for row in raw_rows]),
        )
