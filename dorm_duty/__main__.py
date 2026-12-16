"""程序入口：成员管理 + 三种导出 + 表格对齐 + ANSI 颜色。"""
import json
import html
import csv
import datetime
import unicodedata
from pathlib import Path

BASE = Path(__file__).parent
DATA_FILE = BASE / "members.json"
VERSION = 1
DEFAULT = ["张子玚", "冯宇恒", "李泽岭", "杨凯乐"]
WEEK = ["一", "二", "三", "四", "五", "六", "日"]

# ---------- ANSI 颜色 ----------
RESET = "\033[0m"
BOLD = "\033[1m"
RED = "\033[31m"
GREEN = "\033[32m"
YELLOW = "\033[33m"
BLUE = "\033[34m"
CYAN = "\033[36m"


def color(text, code):
    return f"{code}{text}{RESET}"


def display_width(s):
    """显示宽度：中文/全角算 2 格，英文算 1 格。"""
    return sum(2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in s)


def pad(s, width):
    """按显示宽度补空格，让中文表格也能对齐。"""
    return s + " " * max(0, width - display_width(s))


# ---------- 持久化 ----------
def load_members():
    if not DATA_FILE.exists():
        return list(DEFAULT)
    try:
        data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        if data.get("version") != VERSION:
            raise ValueError("版本不匹配")
        return data["members"]
    except (ValueError, KeyError, OSError):
        print(color("警告：数据文件损坏，使用默认名单", YELLOW))
        return list(DEFAULT)


def save_members():
    data = {"version": VERSION, "members": members}
    tmp = DATA_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(DATA_FILE)


members = load_members()


# ---------- 值日表 ----------
def build_roster(days=14):
    start = datetime.date.today()
    entries = []
    for d in range(days):
        day = start + datetime.timedelta(days=d)
        assignee = members[d % len(members)] if members else "（无成员）"
        status = "closed" if day.weekday() == 6 else "open"
        entries.append({
            "date": day.isoformat(),
            "weekday": "周" + WEEK[day.weekday()],
            "assignee": assignee,
            "status": status,
        })
    return entries


# ---------- 导出 CSV ----------
def export_csv(entries, path):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "weekday", "assignee", "status"])
        for e in entries:
            w.writerow([e["date"], e["weekday"], e["assignee"], e["status"]])


# ---------- 导出 ICS ----------
def ics_escape(s):
    return (s.replace("\\", "\\\\").replace(";", "\\;")
             .replace(",", "\\,").replace("\n", "\\n"))


def fold(line):
    out, cur, n, first = [], "", 0, True
    for ch in line:
        b = len(ch.encode("utf-8"))
        width = 75 if first else 74
        if n and n + b > width:
            out.append(cur)
            cur = " " + ch
            n = 1 + b
            first = False
        else:
            cur += ch
            n += b
    out.append(cur)
    return "\r\n".join(out)


def export_ics(entries, path):
    stamp = datetime.datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0",
             "PRODID:-//Dorm Duty//EN", "CALSCALE:GREGORIAN"]
    for i, e in enumerate(entries):
        if e["status"] == "closed":
            continue
        d = datetime.date.fromisoformat(e["date"])
        start = d.strftime("%Y%m%d")
        end = (d + datetime.timedelta(days=1)).strftime("%Y%m%d")
        lines += [
            "BEGIN:VEVENT",
            f"UID:{e['date']}-{i}@dorm-duty",
            f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{start}",
            f"DTEND;VALUE=DATE:{end}",
            f"SUMMARY:{ics_escape('宿舍值日 - ' + e['assignee'])}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    text = "\r\n".join(fold(line) for line in lines) + "\r\n"
    path.write_bytes(text.encode("utf-8"))


# ---------- 导出 HTML ----------
def export_html(entries, path):
    today = datetime.date.today().isoformat()
    rows = []
    for e in entries:
        cls = ' class="today"' if e["date"] == today else ""
        tag = ' <span class="badge">休息</span>' if e["status"] == "closed" else ""
        rows.append(
            f"<tr{cls}><td>{html.escape(e['date'])}</td>"
            f"<td>{html.escape(e['weekday'])}</td>"
            f"<td>{html.escape(e['assignee'])}{tag}</td>"
            f"<td>{html.escape(e['status'])}</td></tr>"
        )
    body = "\n".join(rows)
    doc = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>宿舍值日表</title>
<style>
body{{font-family:Microsoft YaHei,sans-serif;margin:24px;color:#222}}
h1{{color:#2a6}}
table{{border-collapse:collapse;width:100%}}
th,td{{border:1px solid #ccc;padding:8px;text-align:left}}
th{{background:#2a6;color:#fff}}
tr.today{{background:#ffe}}
.badge{{background:#888;color:#fff;padding:2px 6px;border-radius:4px;font-size:12px}}
</style></head><body>
<h1>宿舍值日表</h1>
<table><thead><tr><th>日期</th><th>星期</th><th>值日人</th><th>状态</th></tr></thead>
<tbody>
{body}
</tbody></table></body></html>"""
    path.write_text(doc, encoding="utf-8")


# ---------- 菜单 ----------
def show_menu():
    print()
    print(color("=" * 26, CYAN))
    print(color("      宿舍值日系统", BOLD + BLUE))
    print(color("=" * 26, CYAN))
    print("  1. 查看所有成员")
    print("  2. 添加成员")
    print("  3. 修改成员")
    print("  4. 删除成员")
    print("  5. 查找成员")
    print("  6. 导出数据（CSV/ICS/HTML）")
    print(color("  quit. 退出并保存", YELLOW))
    print(color("-" * 26, CYAN))


def read_index():
    try:
        return int(input("填序号: ").strip()) - 1
    except ValueError:
        print(color("序号必须是数字", RED))
        return None


def main():
    print(color("【第7步版本：表格对齐 + 颜色】", BOLD + GREEN))
    while True:
        show_menu()
        choice = input(color("请输入选项: ", BOLD)).strip()
        if choice == "quit":
            save_members()
            print(color("已保存，再见！", GREEN))
            break
        elif choice == "1":
            print(color("\n当前成员：", BOLD))
            print(pad("序号", 6) + pad("姓名", 14))
            print("-" * 22)
            for i, name in enumerate(members):
                print(pad(str(i + 1), 6) + pad(name, 14))
        elif choice == "2":
            name = input("输入新成员名字: ").strip()
            if not name:
                print(color("名字不能为空", RED))
            else:
                members.append(name)
                save_members()
                print(color(f"已添加：{name}", GREEN))
        elif choice == "3":
            index = read_index()
            if index is not None and 0 <= index < len(members):
                new = input("改成什么名字: ").strip()
                if new:
                    old = members[index]
                    members[index] = new
                    save_members()
                    print(color(f"已把 {old} 改为 {new}", GREEN))
                else:
                    print(color("名字不能为空", RED))
            else:
                print(color("序号无效", RED))
        elif choice == "4":
            index = read_index()
            if index is not None and 0 <= index < len(members):
                removed = members.pop(index)
                save_members()
                print(color(f"已删除：{removed}", GREEN))
            else:
                print(color("序号无效", RED))
        elif choice == "5":
            keyword = input("输入要查找的名字: ").strip()
            found = [name for name in members if keyword in name]
            if found:
                print(color("找到：" + "、".join(found), GREEN))
            else:
                print(color("没有找到匹配的成员", YELLOW))
        elif choice == "6":
            entries = build_roster()
            export_csv(entries, BASE / "roster.csv")
            export_ics(entries, BASE / "roster.ics")
            export_html(entries, BASE / "roster.html")
            print(color("已导出：roster.csv / roster.ics / roster.html", GREEN))
        else:
            print(color("无效选项，请重试", RED))


if __name__ == "__main__":
    main()