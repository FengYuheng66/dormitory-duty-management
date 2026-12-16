"""Domain model for the Dorm Duty Scheduler.

These are ordinary classes built from strings, dates, lists and dictionaries.
There is no generated code and no magic: every field is assigned in ``__init__``
so it is easy to see what a saved data file contains.
"""

class Status(str):
    """The three states a calendar day can have.

    A status *is* its lowercase value, so it can be compared with a string
    read from a data file.  Loading JSON calls ``Status(text)``; the rest of
    the code uses ``Status.SCHEDULED``, ``Status.DONE`` and ``Status.CLOSED``.
    """

    _NAMES = {
        "scheduled": "SCHEDULED",
        "done": "DONE",
        "closed": "CLOSED",
    }
    _shared = {}

    def __new__(cls, value):
        if value not in cls._NAMES:
            raise ValueError("unknown status: {0!r}".format(value))
        if value not in cls._shared:
            cls._shared[value] = str.__new__(cls, value)
        return cls._shared[value]

    @property
    def value(self):
        """The lowercase string written to the JSON file."""
        return str.__str__(self)

    def __eq__(self, other):
        return str.__eq__(self, other)

    def __ne__(self, other):
        return not self.__eq__(other)

    def __hash__(self):
        return str.__hash__(self)

    def __str__(self):
        return "Status." + self._NAMES[str.__str__(self)]

    def __format__(self, spec):
        if spec == "":
            return str(self)
        return str.__format__(self, spec)

    def __repr__(self):
        value = str.__str__(self)
        return "<Status.{0}: {1!r}>".format(self._NAMES[value], value)


Status.SCHEDULED = Status("scheduled")
Status.DONE = Status("done")
Status.CLOSED = Status("closed")

REASONS = ("home", "sick", "other")


class Absence:
    """A closed interval during which one roommate is not in the dorm."""

    def __init__(self, id, member, start, end, reason="home", note=""):
        self.id = id
        self.member = member
        self.start = start
        self.end = end
        self.reason = reason
        self.note = note

    def covers(self, day):
        """True when *day* is one of the absent days (both ends included)."""
        return self.start <= day <= self.end

    @property
    def days(self):
        """Number of absent days, including both the first and the last."""
        return (self.end - self.start).days + 1

    def __eq__(self, other):
        if not isinstance(other, Absence):
            return False
        return (
            self.id == other.id
            and self.member == other.member
            and self.start == other.start
            and self.end == other.end
            and self.reason == other.reason
            and self.note == other.note
        )

    def __repr__(self):
        return (
            "Absence(id={0!r}, member={1!r}, start={2!r}, end={3!r}, "
            "reason={4!r}, note={5!r})"
        ).format(self.id, self.member, self.start, self.end, self.reason, self.note)


class DutyEntry:
    """The roster entry of one calendar day."""

    def __init__(self, member, status=Status.SCHEDULED, completed_at=None):
        self.member = member
        self.status = status
        self.completed_at = completed_at

    def __eq__(self, other):
        if not isinstance(other, DutyEntry):
            return False
        return (
            self.member == other.member
            and self.status == other.status
            and self.completed_at == other.completed_at
        )

    def __repr__(self):
        return "DutyEntry(member={0!r}, status={1!r}, completed_at={2!r})".format(
            self.member, self.status, self.completed_at
        )


class DormState:
    """Everything that is persisted in the JSON data file."""

    def __init__(self, members, absences=None, assignments=None,
                 next_absence_id=1, mode="equal"):
        self.members = members
        self.absences = [] if absences is None else absences
        self.assignments = {} if assignments is None else assignments
        self.next_absence_id = next_absence_id
        self.mode = mode

    def __eq__(self, other):
        if not isinstance(other, DormState):
            return False
        return (
            self.members == other.members
            and self.absences == other.absences
            and self.assignments == other.assignments
            and self.next_absence_id == other.next_absence_id
            and self.mode == other.mode
        )

    def __repr__(self):
        return (
            "DormState(members={0!r}, absences={1!r}, assignments={2!r}, "
            "next_absence_id={3!r}, mode={4!r})"
        ).format(
            self.members, self.absences, self.assignments,
            self.next_absence_id, self.mode,
        )
