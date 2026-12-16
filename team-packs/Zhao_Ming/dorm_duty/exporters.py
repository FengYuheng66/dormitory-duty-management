"""Exporters: turn a roster into CSV, iCalendar (.ics) and a standalone HTML page."""

from __future__ import annotations

import calendar
import csv
import html
import os
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Iterable, Sequence

from .models import Absence, DutyEntry, Status
from .service import StatsReport

PALETTE = (
    "#2563eb",  # blue
    "#0d9488",  # teal
    "#d97706",  # amber
    "#c026d3",  # fuchsia
    "#dc2626",  # red
    "#4f46e5",  # indigo
    "#65a30d",  # lime
    "#0891b2",  # cyan
)

WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
Entry = tuple[date, DutyEntry]


def _write_text(path: str | os.PathLike[str], text: str, encoding: str = "utf-8", newline: str | None = None) -> None:
    target = Path(path)
    if str(target.parent):
        target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding=encoding, newline=newline) as handle:
        handle.write(text)


def _status_label(day: date, entry: DutyEntry, today: date) -> str:
    if entry.status == Status.CLOSED:
        return "closed"
    if entry.status == Status.DONE:
        return "done"
    return "missed" if day < today else "scheduled"


# ---------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------

def write_csv(path: str | os.PathLike[str], entries: Sequence[Entry]) -> int:
    """Write ``date,weekday,assignee,status`` rows (UTF-8 with BOM for Excel)."""
    target = Path(path)
    if str(target.parent):
        target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["date", "weekday", "assignee", "status"])
        for day, entry in entries:
            writer.writerow(
                [
                    day.isoformat(),
                    WEEKDAYS[day.weekday()],
                    entry.member or "",
                    entry.status.value,
                ]
            )
    return len(entries)


# ---------------------------------------------------------------------------
# iCalendar
# ---------------------------------------------------------------------------

def _ics_escape(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
    )


def _ics_fold(line: str, limit: int = 75) -> str:
    """Fold a content line to at most *limit* octets (RFC 5545 section 3.1)."""
    data = line.encode("utf-8")
    if len(data) <= limit:
        return line
    chunks: list[str] = []
    start = 0
    while start < len(data):
        end = min(start + (limit if start == 0 else limit - 1), len(data))
        while end < len(data) and (data[end] & 0xC0) == 0x80:
            end -= 1  # never split a multi-byte UTF-8 character
        piece = data[start:end].decode("utf-8")
        chunks.append(piece if start == 0 else " " + piece)
        start = end
    return "\r\n".join(chunks)


def write_ics(
    path: str | os.PathLike[str],
    entries: Sequence[Entry],
    calendar_name: str = "Dorm Duty Roster",
    dtstamp: datetime | None = None,
) -> int:
    """Write all non-closed duties as all-day VEVENTs (CRLF line endings)."""
    stamp = (dtstamp or datetime.now(timezone.utc)).astimezone(timezone.utc)
    dtstamp_text = stamp.strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Dorm Duty Scheduler//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "X-WR-CALNAME:" + _ics_escape(calendar_name),
    ]
    events = 0
    for day, entry in entries:
        if entry.status == Status.CLOSED or entry.member is None:
            continue
        next_day = date.fromordinal(day.toordinal() + 1)
        summary = f"Dorm duty: {entry.member}"
        if entry.status == Status.DONE:
            summary += " (done)"
        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:dorm-duty-{day.strftime('%Y%m%d')}@dorm-duty.local",
                f"DTSTAMP:{dtstamp_text}",
                f"DTSTART;VALUE=DATE:{day.strftime('%Y%m%d')}",
                f"DTEND;VALUE=DATE:{next_day.strftime('%Y%m%d')}",
                "SUMMARY:" + _ics_escape(summary),
                "DESCRIPTION:" + _ics_escape(f"Status: {entry.status.value}"),
                "END:VEVENT",
            ]
        )
        events += 1
    lines.append("END:VCALENDAR")
    text = "\r\n".join(_ics_fold(line) for line in lines) + "\r\n"
    _write_text(path, text, encoding="utf-8", newline="")
    return events


# ---------------------------------------------------------------------------
# HTML
# ---------------------------------------------------------------------------

_CSS = """
:root {
  --bg: #eef2f7; --card: #ffffff; --ink: #0f172a; --muted: #5b6b82;
  --line: #dfe6ef; --soft: #f6f8fb; --brand: #1e3a8a;
}
* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body {
  margin: 0; background: var(--bg); color: var(--ink);
  font-family: "Segoe UI", system-ui, -apple-system, "Helvetica Neue", Arial, sans-serif;
  line-height: 1.45;
}
.page { max-width: 1120px; margin: 0 auto; padding: 28px 20px 44px; }
.hero {
  display: flex; justify-content: space-between; align-items: flex-end; gap: 18px; flex-wrap: wrap;
  background: linear-gradient(135deg, #0f172a 0%, #1e3a8a 58%, #2563eb 100%);
  color: #fff; border-radius: 18px; padding: 28px 30px;
}
.hero h1 { margin: 0 0 6px; font-size: 1.75rem; letter-spacing: -0.01em; }
.hero p { margin: 0; color: #dbe6ff; font-size: 0.95rem; }
.hero .stamp { font-size: 0.8rem; color: #c7d7ff; text-align: right; }
.kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; margin-top: 16px; }
.kpi {
  background: var(--card); border: 1px solid var(--line); border-radius: 14px; padding: 14px 16px;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
}
.kpi .value { font-size: 1.55rem; font-weight: 700; letter-spacing: -0.02em; }
.kpi .label { font-size: 0.76rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.06em; margin-top: 2px; }
.panel {
  background: var(--card); border: 1px solid var(--line); border-radius: 16px; padding: 18px 20px;
  margin-top: 16px; box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
}
.panel h2 { margin: 0 0 12px; font-size: 1.02rem; }
table { width: 100%; border-collapse: collapse; font-size: 0.9rem; }
th { text-align: left; font-size: 0.72rem; text-transform: uppercase; letter-spacing: 0.06em; color: var(--muted); font-weight: 600; padding: 6px 8px; border-bottom: 1px solid var(--line); }
td { padding: 8px; border-bottom: 1px solid var(--soft); vertical-align: middle; }
tr:last-child td { border-bottom: none; }
td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; }
.dot { display: inline-block; width: 10px; height: 10px; border-radius: 50%; margin-right: 8px; vertical-align: baseline; }
.bar { height: 8px; background: var(--soft); border-radius: 99px; overflow: hidden; min-width: 90px; }
.bar span { display: block; height: 100%; border-radius: 99px; }
.month { background: var(--card); border: 1px solid var(--line); border-radius: 16px; padding: 18px 18px 20px; margin-top: 16px; box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04); }
.month h2 { margin: 0 0 12px; font-size: 1.05rem; }
.month h2 small { color: var(--muted); font-weight: 400; font-size: 0.8rem; margin-left: 8px; }
.grid { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 6px; }
.wd { font-size: 0.68rem; text-transform: uppercase; letter-spacing: 0.07em; color: var(--muted); padding: 0 4px 2px; font-weight: 600; }
.cell {
  min-height: 88px; border: 1px solid var(--line); border-radius: 10px; padding: 6px 7px;
  display: flex; flex-direction: column; gap: 5px; background: #fff; min-width: 0;
}
.cell.blank { border-color: transparent; background: transparent; }
.cell.off { background: var(--soft); border-style: dashed; }
.cell.closed { background: #f8fafc; }
.cell.done { background: #f4fbf7; }
.cell.missed { background: #fef6f6; }
.cell.today { border-color: #2563eb; box-shadow: 0 0 0 2px rgba(37, 99, 235, 0.18); }
.daynum { display: flex; justify-content: space-between; align-items: baseline; font-weight: 600; font-size: 0.88rem; }
.daynum .wday { font-weight: 400; color: var(--muted); font-size: 0.7rem; }
.cell.off .daynum, .cell.off .state { color: #94a3b8; }
.chip {
  display: inline-block; align-self: flex-start; max-width: 100%; padding: 3px 9px; border-radius: 99px;
  color: #fff; font-size: 0.77rem; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.chip.closed { background: #94a3b8; font-weight: 500; }
.state { font-size: 0.68rem; color: var(--muted); margin-top: auto; letter-spacing: 0.03em; }
.state.done { color: #047857; font-weight: 700; }
.state.missed { color: #b91c1c; font-weight: 700; }
.legend { display: flex; flex-wrap: wrap; gap: 14px; margin-top: 12px; font-size: 0.78rem; color: var(--muted); }
.legend span b { color: var(--ink); font-weight: 600; }
.absences { margin: 0; padding-left: 18px; font-size: 0.9rem; }
.absences li { margin: 3px 0; }
footer { text-align: center; color: var(--muted); font-size: 0.78rem; margin-top: 22px; }
@media (max-width: 720px) {
  .cell { min-height: 70px; padding: 4px 5px; }
  .chip { font-size: 0.68rem; padding: 2px 6px; }
  .hero { padding: 22px 20px; }
}
@media print {
  body { background: #fff; }
  .hero { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
  .month, .panel, .kpi { box-shadow: none; break-inside: avoid; }
}
"""


def _esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def _month_calendar_html(
    year: int,
    month: int,
    roster: dict[date, DutyEntry],
    color_of: dict[str, str],
    today: date,
    legend: list[tuple[str, str]],
) -> str:
    first_weekday, days_in_month = calendar.monthrange(year, month)
    month_name = calendar.month_name[month]
    open_count = sum(
        1
        for day_in_month in range(1, days_in_month + 1)
        if (d := date(year, month, day_in_month)) in roster and roster[d].status != Status.CLOSED
    )
    closed_count = sum(
        1
        for day_in_month in range(1, days_in_month + 1)
        if (d := date(year, month, day_in_month)) in roster and roster[d].status == Status.CLOSED
    )
    summary = f"{open_count} duties"
    if closed_count:
        summary += f", {closed_count} closed"
    parts = [
        '<section class="month">',
        f'<h2>{_esc(month_name)} {year}<small>{_esc(summary)}</small></h2>',
        '<div class="grid">',
    ]
    parts.extend(f'<div class="wd">{name}</div>' for name in WEEKDAYS)
    parts.extend('<div class="cell blank"></div>' for _ in range(first_weekday))
    for day_number in range(1, days_in_month + 1):
        day = date(year, month, day_number)
        entry = roster.get(day)
        if entry is None:
            parts.append(f'<div class="cell off"><div class="daynum">{day_number}</div></div>')
            continue
        classes = ["cell"]
        week_day = f'<span class="wday">{WEEKDAYS[day.weekday()]}</span>'
        if entry.status == Status.CLOSED or entry.member is None:
            classes.append("closed")
            chip = '<span class="chip closed">Closed</span>'
            state = '<div class="state">no one available</div>'
        else:
            label = _status_label(day, entry, today)
            colour = color_of.get(entry.member, "#475569")
            chip = f'<span class="chip" style="background:{colour}">{_esc(entry.member)}</span>'
            state = f'<div class="state {label}">{_esc(label)}</div>'
            if label in ("done", "missed"):
                classes.append(label)
        if day == today:
            classes.append("today")
        parts.append(
            f'<div class="{" ".join(classes)}">'
            f'<div class="daynum">{day_number}{week_day}</div>{chip}{state}</div>'
        )
    parts.append("</div>")
    if legend:
        items = "".join(
            f'<span><i class="dot" style="background:{colour}"></i><b>{_esc(name)}</b></span>'
            for name, colour in legend
        )
        parts.append(f'<div class="legend">{items}</div>')
    parts.append("</section>")
    return "".join(parts)


def write_html(
    path: str | os.PathLike[str],
    *,
    title: str,
    entries: Sequence[Entry],
    stats: StatsReport,
    absences: Iterable[Absence] = (),
    today: date | None = None,
    generated_at: datetime | None = None,
) -> int:
    """Write a self-contained HTML dashboard (no external assets required)."""
    today = today or date.today()
    generated_at = generated_at or datetime.now()
    roster = {day: entry for day, entry in entries}
    color_of = {row.member: PALETTE[i % len(PALETTE)] for i, row in enumerate(stats.rows)}
    legend = [(row.member, color_of[row.member]) for row in stats.rows]

    open_days = sum(1 for _, e in entries if e.status != Status.CLOSED)
    done_days = sum(1 for _, e in entries if e.status == Status.DONE)
    upcoming = sum(
        1 for day, e in entries if e.status == Status.SCHEDULED and day >= today
    )
    closed_days = len(entries) - open_days
    first_day, last_day = (entries[0][0], entries[-1][0]) if entries else (stats.start, stats.end)
    range_text = f"{first_day.strftime('%d %b %Y')} - {last_day.strftime('%d %b %Y')}"

    out: list[str] = []
    out.append("<!DOCTYPE html>")
    out.append('<html lang="en">')
    out.append("<head>")
    out.append('<meta charset="utf-8">')
    out.append('<meta name="viewport" content="width=device-width, initial-scale=1">')
    out.append(f"<title>{_esc(title)}</title>")
    out.append(f"<style>{_CSS}</style>")
    out.append("</head>")
    out.append("<body>")
    out.append('<div class="page">')

    # Header
    out.append('<header class="hero">')
    out.append(f"<div><h1>{_esc(title)}</h1><p>{_esc(range_text)} &middot; {len(entries)} calendar days</p></div>")
    out.append(f'<div class="stamp">Generated {generated_at.strftime("%d %b %Y, %H:%M")}</div>')
    out.append("</header>")

    # KPI cards
    fair_all = stats.fairness_all
    out.append('<section class="kpis">')
    cards = [
        (str(open_days), "Duties in roster"),
        (str(done_days), "Completed"),
        (str(upcoming), "Upcoming"),
        (str(closed_days), "Closed days"),
        (f"{fair_all['spread']:.0f}", "All-time load spread"),
        (f"{fair_all['gini']:.3f}", "All-time Gini"),
    ]
    for value, label in cards:
        out.append(f'<div class="kpi"><div class="value">{_esc(value)}</div><div class="label">{_esc(label)}</div></div>')
    out.append("</section>")

    # Workload panel
    out.append('<section class="panel">')
    out.append("<h2>Workload per roommate</h2>")
    out.append("<table>")
    out.append(
        "<thead><tr><th>Roommate</th><th class=\"num\">This period</th>"
        "<th>Share of this period</th><th class=\"num\">Done</th><th class=\"num\">Upcoming</th>"
        "<th class=\"num\">Away days</th><th class=\"num\">All-time</th><th>Next duty</th></tr></thead><tbody>"
    )
    for row in stats.rows:
        colour = color_of[row.member]
        share_pct = row.share * 100
        next_text = row.next_duty.strftime("%d %b") if row.next_duty else "-"
        out.append(
            "<tr>"
            f'<td><i class="dot" style="background:{colour}"></i>{_esc(row.member)}</td>'
            f'<td class="num">{row.assigned}</td>'
            f'<td><div style="display:flex;align-items:center;gap:8px"><div class="bar" style="flex:1"><span style="width:{share_pct:.1f}%;background:{colour}"></span></div><span style="min-width:44px;text-align:right">{share_pct:.1f}%</span></div></td>'
            f'<td class="num">{row.done}</td>'
            f'<td class="num">{row.pending}</td>'
            f'<td class="num">{row.away_days}</td>'
            f'<td class="num">{row.all_time}</td>'
            f"<td>{_esc(next_text)}</td>"
            "</tr>"
        )
    out.append("</tbody></table>")
    out.append(
        '<div class="legend">'
        f"<span>Period load spread: <b>{stats.fairness_range['spread']:.0f}</b></span>"
        f"<span>Period Gini: <b>{stats.fairness_range['gini']:.3f}</b></span>"
        f"<span>All-time Gini: <b>{fair_all['gini']:.3f}</b></span>"
        "</div>"
    )
    out.append("</section>")

    # Calendar months
    months: list[tuple[int, int]] = []
    for day, _entry in entries:
        key = (day.year, day.month)
        if key not in months:
            months.append(key)
    for year, month in months:
        out.append(_month_calendar_html(year, month, roster, color_of, today, legend))

    # Absences
    relevant = [a for a in absences if a.end >= first_day and a.start <= last_day]
    if relevant:
        out.append('<section class="panel">')
        out.append("<h2>Absences affecting this period</h2>")
        out.append('<ul class="absences">')
        for absence in sorted(relevant, key=lambda a: (a.start, a.id)):
            note = f" &mdash; {_esc(absence.note)}" if absence.note else ""
            out.append(
                f"<li><b>{_esc(absence.member)}</b>: {absence.start.strftime('%d %b %Y')} to "
                f"{absence.end.strftime('%d %b %Y')} ({_esc(absence.reason)}, {absence.days} day(s)){note}</li>"
            )
        out.append("</ul>")
        out.append("</section>")

    out.append("<footer>Generated by Dorm Duty Scheduler &middot; static export, no network required</footer>")
    out.append("</div>")
    out.append("</body>")
    out.append("</html>")
    _write_text(path, "\n".join(out) + "\n", encoding="utf-8", newline="\n")
    return len(entries)
