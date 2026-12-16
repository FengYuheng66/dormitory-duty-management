"""Command-line interface for the Dorm Duty Scheduler.

Run ``python -m dorm_duty --help`` for the list of commands.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date
from typing import Sequence

from . import __version__
from .errors import DormDutyError, ValidationError
from .exporters import WEEKDAYS, write_csv, write_html, write_ics
from .models import Status
from .service import DutyService, GenerationReport, StatsReport, date_range

DEFAULT_DATA = os.environ.get("DORM_DUTY_DATA", "dorm_data.json")
SOLVER_LABELS = {
    "exact": "exact dynamic programming",
    "heuristic": "greedy + local search",
    "trivial": "no open days",
}
REASON_CHOICES = ("home", "sick", "other")


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------

def _table(headers: Sequence[str], rows: Sequence[Sequence[str]], right: Sequence[int] = ()) -> str:
    widths = [len(h) for h in headers]
    for row in rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(str(cell)))
    right_set = set(right)

    def render(cells: Sequence[str]) -> str:
        parts = []
        for index, cell in enumerate(cells):
            text = str(cell)
            parts.append(text.rjust(widths[index]) if index in right_set else text.ljust(widths[index]))
        return "  ".join(parts).rstrip()

    lines = [render(headers), render(["-" * width for width in widths])]
    lines.extend(render(row) for row in rows)
    return "\n".join(lines)


def _parse_date(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise ValidationError(f"invalid date {text!r}; expected YYYY-MM-DD") from exc


def _solver_label(method: str) -> str:
    return SOLVER_LABELS.get(method, method)


def _print_entries(entries) -> None:
    rows = [
        [day.isoformat(), WEEKDAYS[day.weekday()], entry.member or "-", entry.status.value]
        for day, entry in entries
    ]
    print(_table(["Date", "Day", "On duty", "Status"], rows))


def _print_generation(report: GenerationReport, heading: str = "Schedule") -> None:
    days = len(date_range(report.start, report.end))
    print(f"{heading}: {report.start.isoformat()} -> {report.end.isoformat()}  ({days} days)")
    print(f"Mode: {report.mode}   |   Solver: {_solver_label(report.method)}")
    if report.fixed_days:
        print("Completed days kept fixed: " + ", ".join(day.isoformat() for day in report.fixed_days))
    print()
    _print_entries(report.entries)
    print()

    total_new = sum(report.new_counts.values())
    rows = []
    for member in report.loads:
        new = report.new_counts[member]
        share = (new / total_new * 100.0) if total_new else 0.0
        rows.append([member, str(report.base_loads[member]), str(new), str(report.loads[member]), f"{share:.1f}%"])
    print("Workload")
    print(_table(["Member", "Before", "New", "Total", "Share"], rows, right=(1, 2, 3, 4)))
    print()
    fairness = report.fairness
    print(
        f"Fairness ({len(report.active)} active member(s)): spread {fairness['spread']:.0f}, "
        f"std {fairness['stdev']:.2f}, Gini {fairness['gini']:.3f}; "
        f"consecutive duties: {report.objective.consecutive}"
    )
    if report.closed_days:
        print("Closed days (nobody available): " + ", ".join(day.isoformat() for day in report.closed_days))
    else:
        print("Closed days: none")


def _print_stats(report: StatsReport) -> None:
    print(f"Statistics for {report.start.isoformat()} -> {report.end.isoformat()} (today: {report.today.isoformat()})")
    print()
    rows = []
    for row in report.rows:
        rows.append(
            [
                row.member,
                f"{row.away_days}d",
                str(row.available_days),
                str(row.assigned),
                str(row.done),
                str(row.pending),
                str(row.missed),
                str(row.all_time),
                row.next_duty.isoformat() if row.next_duty else "-",
            ]
        )
    print(
        _table(
            ["Member", "Away", "Avail", "Assigned", "Done", "Pending", "Missed", "All-time", "Next duty"],
            rows,
            right=(1, 2, 3, 4, 5, 6, 7),
        )
    )
    print()
    for label, metrics in (("all-time", report.fairness_all), ("period", report.fairness_range)):
        print(
            f"Fairness ({label}): spread {metrics['spread']:.0f}, "
            f"std {metrics['stdev']:.2f}, Gini {metrics['gini']:.3f}"
        )


def _open(args: argparse.Namespace) -> DutyService:
    return DutyService.open(args.data)


# ---------------------------------------------------------------------------
# Command handlers
# ---------------------------------------------------------------------------

def _cmd_init(args: argparse.Namespace) -> int:
    members = [part.strip() for part in args.members.split(",")]
    service = DutyService.create(args.data, members, overwrite=args.force)
    print(f"Initialised {service.path} with {len(service.state.members)} roommates:")
    for index, member in enumerate(service.state.members, start=1):
        print(f"  {index}. {member}")
    print("Next: 'schedule --from YYYY-MM-DD --to YYYY-MM-DD' (record absences with 'away add' first).")
    return 0


def _cmd_members(args: argparse.Namespace) -> int:
    service = _open(args)
    print(f"Roommates in {service.path}:")
    for index, member in enumerate(service.state.members, start=1):
        print(f"  {index}. {member}")
    return 0


def _cmd_away_add(args: argparse.Namespace) -> int:
    service = _open(args)
    start = _parse_date(args.start)
    end = _parse_date(args.end)
    result = service.add_absence(
        args.member, start, end, reason=args.reason, note=args.note, reassign=args.reassign
    )
    absence = result.absence
    print(
        f"Absence #{absence.id} recorded: {absence.member}, "
        f"{absence.start.isoformat()} -> {absence.end.isoformat()} ({absence.reason}, {absence.days} day(s))."
    )
    if result.conflicts and not args.reassign:
        print(
            f"Warning: {len(result.conflicts)} pending duty day(s) conflict with this absence: "
            + ", ".join(day.isoformat() for day in result.conflicts)
        )
        print(
            "Repair them with 'reschedule --from "
            + result.conflicts[0].isoformat()
            + "' or re-run this command with --reassign."
        )
    elif result.conflicts and args.reassign:
        print(
            f"Re-optimised {len(result.rescheduled)} scheduled day(s) from "
            f"{result.conflicts[0].isoformat()} (mode: {service.state.mode}); no conflicts remain."
        )
    elif args.reassign:
        print("No scheduled duties were affected; nothing to reassign.")
    return 0


def _cmd_away_list(args: argparse.Namespace) -> int:
    service = _open(args)
    absences = service.absences()
    if not absences:
        print("No absences recorded.")
        return 0
    rows = [
        [str(a.id), a.member, a.start.isoformat(), a.end.isoformat(), str(a.days), a.reason, a.note or "-"]
        for a in absences
    ]
    print(_table(["ID", "Member", "From", "To", "Days", "Reason", "Note"], rows, right=(0, 4)))
    return 0


def _cmd_away_remove(args: argparse.Namespace) -> int:
    service = _open(args)
    absence = service.remove_absence(args.id)
    print(
        f"Removed absence #{absence.id}: {absence.member}, "
        f"{absence.start.isoformat()} -> {absence.end.isoformat()}."
    )
    return 0


def _cmd_schedule(args: argparse.Namespace) -> int:
    service = _open(args)
    report = service.generate_schedule(
        _parse_date(args.start), _parse_date(args.end), mode=args.mode, exact=args.exact
    )
    _print_generation(report)
    return 0


def _cmd_reschedule(args: argparse.Namespace) -> int:
    service = _open(args)
    start = _parse_date(args.start)
    end = _parse_date(args.end) if args.end else None
    report = service.reschedule(start, end, mode=args.mode, exact=args.exact)
    _print_generation(report, heading="Rescheduled")
    return 0


def _cmd_show(args: argparse.Namespace) -> int:
    service = _open(args)
    start = _parse_date(args.start) if args.start else None
    end = _parse_date(args.end) if args.end else None
    entries = service.entries(start, end)
    if not entries:
        print("No duties are scheduled in this range.")
        return 0
    _print_entries(entries)
    return 0


def _cmd_today(args: argparse.Namespace) -> int:
    service = _open(args)
    today = date.today()
    label = f"{today.isoformat()} ({WEEKDAYS[today.weekday()]})"
    result = service.today_entry(today)
    if result is None:
        print(f"Today is {label}.")
        print("No duties are scheduled.")
        return 0
    day, entry = result
    if day == today:
        if entry.status == Status.CLOSED:
            print(f"Today is {label}: closed (nobody is available).")
        elif entry.status == Status.DONE:
            print(f"Today is {label}: {entry.member} is on duty - already marked as done.")
        else:
            print(f"Today is {label}: {entry.member} is on duty ({entry.status.value}).")
    else:
        print(f"Today is {label}: nothing scheduled for today.")
        if entry.status == Status.CLOSED:
            print(f"Next calendar entry: {day.isoformat()} ({WEEKDAYS[day.weekday()]}) - closed.")
        else:
            print(
                f"Next duty: {day.isoformat()} ({WEEKDAYS[day.weekday()]}) - "
                f"{entry.member} ({entry.status.value})."
            )
    return 0


def _cmd_done(args: argparse.Namespace) -> int:
    service = _open(args)
    day = _parse_date(args.date)
    entry = service.mark_done(day)
    print(f"Marked {day.isoformat()} as done ({entry.member}).")
    return 0


def _cmd_swap(args: argparse.Namespace) -> int:
    service = _open(args)
    first = _parse_date(args.dates[0])
    second = _parse_date(args.dates[1])
    member_a, member_b = service.swap(first, second)
    print(
        f"Swapped: {first.isoformat()} ({member_a}) <-> {second.isoformat()} ({member_b}). "
        f"{member_b} now works {first.isoformat()}; {member_a} now works {second.isoformat()}."
    )
    print("Note: manual swaps can change the workload balance; run 'stats' to review it.")
    return 0


def _cmd_stats(args: argparse.Namespace) -> int:
    service = _open(args)
    start = _parse_date(args.start) if args.start else None
    end = _parse_date(args.end) if args.end else None
    _print_stats(service.stats(start, end))
    return 0


def _cmd_export(args: argparse.Namespace) -> int:
    service = _open(args)
    start = _parse_date(args.start) if args.start else None
    end = _parse_date(args.end) if args.end else None
    entries = service.entries(start, end)
    if not entries:
        raise ValidationError("no duties are scheduled in the selected range")
    if args.format == "csv":
        count = write_csv(args.out, entries)
        print(f"Wrote {count} row(s) of CSV to {args.out}")
    elif args.format == "ics":
        count = write_ics(args.out, entries, calendar_name=args.title)
        print(f"Wrote {count} calendar event(s) to {args.out}")
    else:
        report = service.stats(entries[0][0], entries[-1][0])
        count = write_html(
            args.out,
            title=args.title,
            entries=entries,
            stats=report,
            absences=service.absences(),
        )
        print(f"Wrote HTML dashboard ({count} days) to {args.out}")
    return 0


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m dorm_duty",
        description="Dorm Duty Scheduler - fair duty rosters that respect absences.",
    )
    parser.add_argument("--data", default=DEFAULT_DATA, help="path to the JSON data file (default: %(default)s)")
    parser.add_argument("--version", action="version", version=f"dorm-duty {__version__}")
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    p = sub.add_parser("init", help="create a new data file with the roommates' names")
    p.add_argument("--members", required=True, help='comma-separated names, e.g. "Chen Yu,Li Ran,Wang Hao,Zhao Ming"')
    p.add_argument("--force", action="store_true", help="overwrite an existing data file")
    p.set_defaults(func=_cmd_init)

    p = sub.add_parser("members", help="list the roommates")
    p.set_defaults(func=_cmd_members)

    # away -----------------------------------------------------------------
    away = sub.add_parser("away", help="record, list or remove absences")
    away_sub = away.add_subparsers(dest="away_command", required=True, metavar="ACTION")

    p = away_sub.add_parser("add", help="record an absence (e.g. going home)")
    p.add_argument("--member", required=True, help="roommate who is away")
    p.add_argument("--from", dest="start", required=True, help="first day away (YYYY-MM-DD)")
    p.add_argument("--to", dest="end", required=True, help="last day away (YYYY-MM-DD, inclusive)")
    p.add_argument("--reason", default="home", help="home | sick | other (default: home)")
    p.add_argument("--note", default="", help="free-text note")
    p.add_argument("--reassign", action="store_true", help="immediately repair conflicting pending duties")
    p.set_defaults(func=_cmd_away_add)

    p = away_sub.add_parser("list", help="list all absences")
    p.set_defaults(func=_cmd_away_list)

    p = away_sub.add_parser("remove", help="remove an absence by id")
    p.add_argument("--id", type=int, required=True, help="absence id (see 'away list')")
    p.set_defaults(func=_cmd_away_remove)

    # schedule -------------------------------------------------------------
    p = sub.add_parser("schedule", help="generate or regenerate the roster for a date range")
    p.add_argument("--from", dest="start", required=True, help="first day of the roster (YYYY-MM-DD)")
    p.add_argument("--to", dest="end", required=True, help="last day of the roster (YYYY-MM-DD)")
    p.add_argument("--mode", choices=("equal", "proportional"), default=None, help="fairness mode (default: equal or last used)")
    p.add_argument("--exact", choices=("auto", "exact", "heuristic"), default="auto", help="solver selection (default: auto)")
    p.set_defaults(func=_cmd_schedule)

    p = sub.add_parser("reschedule", help="re-optimise pending duties in a range (completed days are kept)")
    p.add_argument("--from", dest="start", required=True, help="first day to rebuild (YYYY-MM-DD)")
    p.add_argument("--to", dest="end", default=None, help="last day to rebuild (default: last scheduled day)")
    p.add_argument("--mode", choices=("equal", "proportional"), default=None, help="fairness mode (default: last used)")
    p.add_argument("--exact", choices=("auto", "exact", "heuristic"), default="auto", help="solver selection (default: auto)")
    p.set_defaults(func=_cmd_reschedule)

    p = sub.add_parser("show", help="print scheduled duties")
    p.add_argument("--from", dest="start", default=None, help="first day to show (default: first scheduled day)")
    p.add_argument("--to", dest="end", default=None, help="last day to show (default: last scheduled day)")
    p.set_defaults(func=_cmd_show)

    p = sub.add_parser("today", help="show who is on duty today (or the next duty)")
    p.set_defaults(func=_cmd_today)

    p = sub.add_parser("done", help="mark the duty of a day as completed")
    p.add_argument("--date", required=True, help="date of the duty (YYYY-MM-DD)")
    p.set_defaults(func=_cmd_done)

    p = sub.add_parser("swap", help="swap the assignees of two pending days")
    p.add_argument("dates", nargs=2, metavar="DATE", help="two dates to swap (YYYY-MM-DD YYYY-MM-DD)")
    p.set_defaults(func=_cmd_swap)

    p = sub.add_parser("stats", help="workload and fairness statistics")
    p.add_argument("--from", dest="start", default=None, help="first day of the period (default: first scheduled day)")
    p.add_argument("--to", dest="end", default=None, help="last day of the period (default: last scheduled day)")
    p.set_defaults(func=_cmd_stats)

    p = sub.add_parser("export", help="export the roster as CSV, iCalendar or a standalone HTML page")
    p.add_argument("--format", choices=("csv", "ics", "html"), required=True, help="output format")
    p.add_argument("--out", required=True, help="output file path")
    p.add_argument("--from", dest="start", default=None, help="first day to export (default: all)")
    p.add_argument("--to", dest="end", default=None, help="last day to export (default: all)")
    p.add_argument("--title", default="Dorm Duty Roster", help="title used in the HTML page and calendar")
    p.set_defaults(func=_cmd_export)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except DormDutyError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
