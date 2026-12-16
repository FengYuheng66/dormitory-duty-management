"""JSON persistence for the Dorm Duty Scheduler.

The data file is a plain, human-readable JSON document.  Writes are atomic
(write to a temporary file in the same directory, then ``os.replace``) so an
interrupted command cannot leave a half-written roster behind.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import date
from pathlib import Path
from typing import Any

from .errors import DataError
from .models import Absence, DormState, DutyEntry, Status

SCHEMA_VERSION = 1


def state_to_dict(state: DormState) -> dict[str, Any]:
    """Convert a :class:`DormState` into a JSON-serialisable dictionary."""
    return {
        "schema_version": SCHEMA_VERSION,
        "mode": state.mode,
        "next_absence_id": state.next_absence_id,
        "members": list(state.members),
        "absences": [
            {
                "id": a.id,
                "member": a.member,
                "start": a.start.isoformat(),
                "end": a.end.isoformat(),
                "reason": a.reason,
                "note": a.note,
            }
            for a in sorted(state.absences, key=lambda item: item.id)
        ],
        "assignments": {
            day.isoformat(): {
                "member": entry.member,
                "status": entry.status.value,
                "completed_at": entry.completed_at,
            }
            for day, entry in sorted(state.assignments.items())
        },
    }


def _parse_date(value: Any, where: str) -> date:
    if not isinstance(value, str):
        raise DataError(f"{where}: expected a YYYY-MM-DD date string")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise DataError(f"{where}: invalid date {value!r}") from exc


def _expect_str(value: Any, where: str) -> str:
    if not isinstance(value, str):
        raise DataError(f"{where}: expected a string")
    return value


def state_from_dict(raw: Any) -> DormState:
    """Validate and convert parsed JSON into a :class:`DormState`."""
    if not isinstance(raw, dict):
        raise DataError("data file must contain a JSON object")
    version = raw.get("schema_version")
    if version != SCHEMA_VERSION:
        raise DataError(
            f"unsupported schema_version {version!r} (this build expects {SCHEMA_VERSION})"
        )

    members_raw = raw.get("members")
    if not isinstance(members_raw, list) or not members_raw:
        raise DataError("'members' must be a non-empty list of names")
    members = [_expect_str(m, "members[]").strip() for m in members_raw]
    if any(not m for m in members):
        raise DataError("member names must not be empty")
    if len(set(members)) != len(members):
        raise DataError("member names must be unique")

    mode = raw.get("mode", "equal")
    if mode not in ("equal", "proportional"):
        raise DataError(f"unknown mode {mode!r} in data file")

    absences_raw = raw.get("absences", [])
    if not isinstance(absences_raw, list):
        raise DataError("'absences' must be a list")
    absences: list[Absence] = []
    seen_ids: set[int] = set()
    for i, item in enumerate(absences_raw):
        where = f"absences[{i}]"
        if not isinstance(item, dict):
            raise DataError(f"{where}: expected an object")
        absence_id = item.get("id")
        if isinstance(absence_id, bool) or not isinstance(absence_id, int) or absence_id < 1:
            raise DataError(f"{where}: 'id' must be a positive integer")
        if absence_id in seen_ids:
            raise DataError(f"{where}: duplicate absence id {absence_id}")
        seen_ids.add(absence_id)
        member = _expect_str(item.get("member"), f"{where}.member")
        if member not in members:
            raise DataError(f"{where}: unknown member {member!r}")
        start = _parse_date(item.get("start"), f"{where}.start")
        end = _parse_date(item.get("end"), f"{where}.end")
        if end < start:
            raise DataError(f"{where}: end date is before start date")
        reason = _expect_str(item.get("reason", "home"), f"{where}.reason")
        note = _expect_str(item.get("note", ""), f"{where}.note")
        absences.append(Absence(absence_id, member, start, end, reason, note))

    next_id = raw.get("next_absence_id", (max(seen_ids) + 1) if seen_ids else 1)
    if isinstance(next_id, bool) or not isinstance(next_id, int) or next_id < 1:
        raise DataError("'next_absence_id' must be a positive integer")
    if seen_ids and next_id <= max(seen_ids):
        next_id = max(seen_ids) + 1  # repair, never reuse an existing id

    assignments_raw = raw.get("assignments", {})
    if not isinstance(assignments_raw, dict):
        raise DataError("'assignments' must be an object keyed by date")
    assignments: dict[date, DutyEntry] = {}
    for key, item in assignments_raw.items():
        where = f"assignments[{key!r}]"
        day = _parse_date(key, where)
        if day in assignments:
            raise DataError(f"{where}: duplicate date")
        if not isinstance(item, dict):
            raise DataError(f"{where}: expected an object")
        try:
            status = Status(item.get("status"))
        except ValueError as exc:
            raise DataError(f"{where}: invalid status {item.get('status')!r}") from exc
        member = item.get("member")
        if status == Status.CLOSED:
            if member is not None:
                raise DataError(f"{where}: closed days must not have a member")
        else:
            if not isinstance(member, str) or member not in members:
                raise DataError(f"{where}: unknown member {member!r}")
        completed_at = item.get("completed_at")
        if completed_at is not None and not isinstance(completed_at, str):
            raise DataError(f"{where}: 'completed_at' must be a string or null")
        assignments[day] = DutyEntry(member=member, status=status, completed_at=completed_at)

    return DormState(
        members=members,
        absences=sorted(absences, key=lambda a: a.id),
        assignments=assignments,
        next_absence_id=next_id,
        mode=mode,
    )


def load_state(path: str | os.PathLike[str]) -> DormState:
    """Load and validate the data file at *path*."""
    path = Path(path)
    if not path.exists():
        raise DataError(
            f"data file not found: {path}. Create one with 'init --members \"A,B,C,D\"' first."
        )
    try:
        with path.open("r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except json.JSONDecodeError as exc:
        raise DataError(f"data file {path} is not valid JSON: {exc}") from exc
    except OSError as exc:
        raise DataError(f"cannot read data file {path}: {exc}") from exc
    try:
        return state_from_dict(raw)
    except DataError as exc:
        raise DataError(f"invalid data file {path}: {exc}") from exc


def save_state(path: str | os.PathLike[str], state: DormState) -> None:
    """Atomically write *state* to *path* as pretty-printed JSON."""
    path = Path(path)
    parent = path.parent if str(path.parent) else Path(".")
    payload = state_to_dict(state)
    tmp_name: str | None = None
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
        raise DataError(f"cannot write data file {path}: {exc}") from exc
    finally:
        if tmp_name is not None:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
