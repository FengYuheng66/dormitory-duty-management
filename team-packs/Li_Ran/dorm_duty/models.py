"""Domain model for the Dorm Duty Scheduler."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import Enum


class Status(str, Enum):
    """Lifecycle of a single calendar day in the roster."""

    SCHEDULED = "scheduled"  # a roommate is assigned and the duty is still pending
    DONE = "done"            # the assigned roommate completed the duty
    CLOSED = "closed"        # nobody was available that day (e.g. everyone went home)


REASONS = ("home", "sick", "other")


@dataclass
class Absence:
    """A period during which one roommate is not in the dorm."""

    id: int
    member: str
    start: date
    end: date
    reason: str = "home"
    note: str = ""

    def covers(self, day: date) -> bool:
        return self.start <= day <= self.end

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1


@dataclass
class DutyEntry:
    """The roster entry of one calendar day."""

    member: str | None
    status: Status = Status.SCHEDULED
    completed_at: str | None = None


@dataclass
class DormState:
    """Everything that is persisted in the JSON data file."""

    members: list[str]
    absences: list[Absence] = field(default_factory=list)
    assignments: dict[date, DutyEntry] = field(default_factory=dict)
    next_absence_id: int = 1
    mode: str = "equal"  # last scheduling mode, reused by default when rescheduling
