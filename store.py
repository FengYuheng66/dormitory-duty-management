"""JSON persistence for the Dorm Duty Scheduler.

The data file is a plain, human-readable JSON document.  Writes are atomic:
write a temporary file in the same directory, then replace the real file, so
an interrupted command cannot leave a half-written roster behind.
"""

import json
import os
import tempfile
from datetime import date
from pathlib import Path

from .errors import DataError
from .models import Absence, DormState, DutyEntry, Status

SCHEMA_VERSION = 1


def _by_absence_id(absence):
    return absence.id


def state_to_dict(state):
    """Convert a DormState into a JSON-serialisable dictionary."""
    absences = []
    for absence in sorted(state.absences, key=_by_absence_id):
        absences.append({
            "id": absence.id,
            "member": absence.member,
            "start": absence.start.isoformat(),
            "end": absence.end.isoformat(),
            "reason": absence.reason,
            "note": absence.note,
        })

    assignments = {}
    for day in sorted(state.assignments):
        entry = state.assignments[day]
        assignments[day.isoformat()] = {
            "member": entry.member,
            "status": entry.status.value,
            "completed_at": entry.completed_at,
        }

    return {
        "schema_version": SCHEMA_VERSION,
        "mode": state.mode,
        "next_absence_id": state.next_absence_id,
        "members": list(state.members),
        "absences": absences,
        "assignments": assignments,
    }


def _parse_date(value, where):
    if not isinstance(value, str):
        raise DataError("{0}: expected a YYYY-MM-DD date string".format(where))
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise DataError("{0}: invalid date {1!r}".format(where, value)) from exc


def _expect_str(value, where):
    if not isinstance(value, str):
        raise DataError("{0}: expected a string".format(where))
    return value


def state_from_dict(raw):
    """Validate and convert parsed JSON into a DormState."""
    if not isinstance(raw, dict):
        raise DataError("data file must contain a JSON object")
    version = raw.get("schema_version")
    if version != SCHEMA_VERSION:
        raise DataError(
            "unsupported schema_version {0!r} (this build expects {1})".format(
                version, SCHEMA_VERSION
            )
        )

    members_raw = raw.get("members")
    if not isinstance(members_raw, list) or not members_raw:
        raise DataError("'members' must be a non-empty list of names")
    members = []
    for name in members_raw:
        members.append(_expect_str(name, "members[]").strip())
    for name in members:
        if not name:
            raise DataError("member names must not be empty")
    if len(set(members)) != len(members):
        raise DataError("member names must be unique")

    mode = raw.get("mode", "equal")
    if mode not in ("equal", "proportional"):
        raise DataError("unknown mode {0!r} in data file".format(mode))

    absences_raw = raw.get("absences", [])
    if not isinstance(absences_raw, list):
        raise DataError("'absences' must be a list")
    absences = []
    seen_ids = set()
    for i, item in enumerate(absences_raw):
        where = "absences[{0}]".format(i)
        if not isinstance(item, dict):
            raise DataError("{0}: expected an object".format(where))
        absence_id = item.get("id")
        if isinstance(absence_id, bool) or not isinstance(absence_id, int) or absence_id < 1:
            raise DataError("{0}: 'id' must be a positive integer".format(where))
        if absence_id in seen_ids:
            raise DataError("{0}: duplicate absence id {1}".format(where, absence_id))
        seen_ids.add(absence_id)
        member = _expect_str(item.get("member"), where + ".member")
        if member not in members:
            raise DataError("{0}: unknown member {1!r}".format(where, member))
        start = _parse_date(item.get("start"), where + ".start")
        end = _parse_date(item.get("end"), where + ".end")
        if end < start:
            raise DataError("{0}: end date is before start date".format(where))
        reason = _expect_str(item.get("reason", "home"), where + ".reason")
        note = _expect_str(item.get("note", ""), where + ".note")
        absences.append(Absence(absence_id, member, start, end, reason, note))

    if seen_ids:
        next_id = raw.get("next_absence_id", max(seen_ids) + 1)
    else:
        next_id = raw.get("next_absence_id", 1)
    if isinstance(next_id, bool) or not isinstance(next_id, int) or next_id < 1:
        raise DataError("'next_absence_id' must be a positive integer")
    if seen_ids and next_id <= max(seen_ids):
        next_id = max(seen_ids) + 1  # repair, never reuse an existing id

    assignments_raw = raw.get("assignments", {})
    if not isinstance(assignments_raw, dict):
        raise DataError("'assignments' must be an object keyed by date")
    assignments = {}
    for key, item in assignments_raw.items():
        where = "assignments[{0!r}]".format(key)
        day = _parse_date(key, where)
        if day in assignments:
            raise DataError("{0}: duplicate date".format(where))
        if not isinstance(item, dict):
            raise DataError("{0}: expected an object".format(where))
        try:
            status = Status(item.get("status"))
        except ValueError as exc:
            raise DataError(
                "{0}: invalid status {1!r}".format(where, item.get("status"))
            ) from exc
        member = item.get("member")
        if status == Status.CLOSED:
            if member is not None:
                raise DataError("{0}: closed days must not have a member".format(where))
        else:
            if not isinstance(member, str) or member not in members:
                raise DataError("{0}: unknown member {1!r}".format(where, member))
        completed_at = item.get("completed_at")
        if completed_at is not None and not isinstance(completed_at, str):
            raise DataError("{0}: 'completed_at' must be a string or null".format(where))
        assignments[day] = DutyEntry(member=member, status=status, completed_at=completed_at)

    return DormState(
        members=members,
        absences=sorted(absences, key=_by_absence_id),
        assignments=assignments,
        next_absence_id=next_id,
        mode=mode,
    )


def load_state(path):
    """Load and validate the data file at *path*."""
    path = Path(path)
    if not path.exists():
        raise DataError(
            "data file not found: {0}. Create one with 'init --members \"A,B,C,D\"' first.".format(
                path
            )
        )
    try:
        with path.open("r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except json.JSONDecodeError as exc:
        raise DataError("data file {0} is not valid JSON: {1}".format(path, exc)) from exc
    except OSError as exc:
        raise DataError("cannot read data file {0}: {1}".format(path, exc)) from exc
    try:
        return state_from_dict(raw)
    except DataError as exc:
        raise DataError("invalid data file {0}: {1}".format(path, exc)) from exc


def save_state(path, state):
    """Atomically write *state* to *path* as pretty-printed JSON."""
    path = Path(path)
    parent = path.parent if str(path.parent) else Path(".")
    payload = state_to_dict(state)
    tmp_name = None
    try:
        parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=str(parent),
            prefix=path.name + ".",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_name = handle.name
            json.dump(payload, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
        tmp_name = None
    except OSError as exc:
        raise DataError("cannot write data file {0}: {1}".format(path, exc)) from exc
    finally:
        if tmp_name is not None:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
