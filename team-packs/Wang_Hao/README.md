# 你的部分：Wang Hao · 接口与输出

## 0. 一句话任务

你负责所有人真正看见和导入的部分：`python -m dorm_duty` 的命令行（11 个顶层命令，`away` 下还有 3 个子命令），以及 CSV、iCalendar、HTML 看板三种导出。

## 1. 你负责的代码

| 文件 | 行数 | 内容 |
| --- | ---: | --- |
| `dorm_duty/cli.py` | 426 | argparse 解析、四个打印辅助函数、13 个 `_cmd_*` 处理函数、`build_parser`、`main` |
| `dorm_duty/exporters.py` | 428 | `write_csv`、`write_ics`（含 `_ics_escape`、`_ics_fold`）、`write_html`（内联 `_CSS`、`_month_calendar_html`）、`PALETTE`、`WEEKDAYS` |
| `dorm_duty/__init__.py` | 48 | 包对外 API（`build_schedule`、`DutyService`、`__version__ = "1.0.0"` 等） |
| `dorm_duty/__main__.py` | 10 | `python -m dorm_duty` 入口，调用 `cli.main()` |
| `tests/test_exporters.py` | 149 | 6 个测试：CSV / ICS / HTML 的结构、编码、折行、转义、自包含 |

包里其余 `dorm_duty/*.py`（`scheduler.py`、`models.py`、`store.py`、`service.py`、`errors.py`）是 Chen Yu 和 Li Ran 的，**不是你的**，带上只是为了能跑。`tests/test_cli.py` 是 Zhao Ming 的黑盒验收测试，不在本包。

## 2. 对外接口

- 用法：`python -m dorm_duty [--data FILE] <command> ...`；`DEFAULT_DATA = os.environ.get("DORM_DUTY_DATA", "dorm_data.json")`。
- `main(argv=None) -> int`：成功返回 0；任何 `DormDutyError` 被捕获后向 stderr 打印**一行** `Error: ...` 并返回 2；其他异常不吞，保留堆栈。
- `build_parser() -> argparse.ArgumentParser`。
- `write_csv(path, entries) -> int`：`date,weekday,assignee,status` 表头，UTF-8 with BOM，`\n` 换行；closed 行的 `assignee` 为空、`status` 为 `closed`；返回写入的行数。
- `write_ics(path, entries, calendar_name="Dorm Duty Roster", dtstamp=None) -> int`：每个非 closed 日一个全天 `VEVENT`；返回事件数。
- `write_html(path, *, title, entries, stats, absences=(), today=None, generated_at=None) -> int`：单文件看板，返回条目数。
- `WEEKDAYS = ("Mon", ..., "Sun")`、`PALETTE` 被 `cli.py` 与 `service.py` 使用。

## 3. 代码导览

### cli.py

| 位置 | 名称 | 作用 / 要点 |
| --- | --- | --- |
| L20–L26 | `DEFAULT_DATA`、`SOLVER_LABELS`、`REASON_CHOICES` | 数据文件默认值（可用环境变量覆盖）、求解器显示名、缺席原因选项。 |
| L33 | `_table` | 把表头和行渲染成 ASCII 表格，`right` 指定右对齐列。 |
| L52 | `_parse_date` | 把 `YYYY-MM-DD` 转成 `date`，失败抛 `ValidationError`。 |
| L59 | `_solver_label` | 把 `exact` / `heuristic` / `trivial` 映射为展示文本。 |
| L63 | `_print_entries` | `show` 的逐行输出。 |
| L71 | `_print_generation` | 生成/重排后的汇总：天数、各人次数、公平指标、closed 日、固定日、提示。 |
| L102 | `_print_stats` | `stats` 的表格输出（缺席、可用、已排、完成、待做、缺席未做、累计、下次值日）。 |
| L135 | `_open` | 打开数据文件，失败转成 `ValidationError`。 |
| L143–L333 | `_cmd_init` … `_cmd_export` | 每个子命令一个函数，只做"解析参数 → 调 `DutyService` / 导出函数 → 打印"，业务规则不在这里。`_cmd_away_add` 负责打印冲突警告与 `--reassign` 的重排结果；`_cmd_today` 在今天没有排班时提示下一个日子。 |
| L335 | `build_parser` | 全部命令、选项、默认值、帮助文案。 |
| L419 | `main` | `args.func(args)`；统一 `except DormDutyError` → `Error: ...` + 返回 2。 |

### exporters.py

| 位置 | 名称 | 作用 / 要点 |
| --- | --- | --- |
| L16 / L27 | `PALETTE` / `WEEKDAYS` | 看板配色（按成员下标循环）与星期缩写。 |
| L31 | `_write_text` | 统一写文件：自动建父目录，可指定编码与换行符。 |
| L39 | `_status_label` | 导出用的日状态：`closed` / `done` / `missed`（`day < today` 且仍 `SCHEDULED`）/ `scheduled`。 |
| L51 | `write_csv` | `utf-8-sig` 编码（BOM 让 Excel 正确识别中文）；`lineterminator="\n"`。 |
| L75 | `_ics_escape` | RFC 5545 文本转义：`\`→`\\`、`;`→`\;`、`,`→`\,`、换行→`\n`。 |
| L85 | `_ics_fold` | 按 UTF-8 **字节**折行到最多 75 个八位组，续行以空格开头；切点落在多字节字符中间时向前退（`(data[end] & 0xC0) == 0x80`），绝不切坏汉字。 |
| L102 | `write_ics` | 生成 `VCALENDAR`：`VERSION:2.0`、`PRODID`、`CALSCALE`、`METHOD:PUBLISH`、`X-WR-CALNAME`；每个非 closed 日：`UID`（`dorm-duty-YYYYMMDD@dorm-duty.local`，唯一）、`DTSTAMP`、`DTSTART;VALUE=DATE`、`DTEND;VALUE=DATE`=次日、`SUMMARY`（完成时加 ` (done)`）、`DESCRIPTION`；整体 CRLF 并以 CRLF 结尾。 |
| L150 | `_CSS` | 看板样式，内联进 HTML，无外部资源。 |
| L235 | `_esc` | `html.escape` 包装：所有动态文本（标题、姓名、备注、原因）都必须经过它。 |
| L239 | `_month_calendar_html` | 渲染一个月历：格子（日期 + 星期）、成员色块、状态标签、today 高亮、closed 格。 |
| L305 | `write_html` | 组装整页：头部与指标卡、成员图例、统计表、月历、缺席列表、页脚；`today` 与 `generated_at` 都是参数（可注入 → 可测试）；只输出一个 HTML 文件，不含 `<script>`、不含任何 `http://` / `https://`。 |

## 4. 跑你的测试

```bash
cd team-packs/Wang_Hao
python -m unittest discover -s tests -v
```

预期：`Ran 6 tests ... OK`，约 2 秒。

顺手试一下命令行（在同一个目录下）：

```bash
python -m dorm_duty --data demo.json init --members "Chen Yu,Li Ran,Wang Hao,Zhao Ming"
python -m dorm_duty --data demo.json schedule --from 2026-12-15 --to 2026-12-21
python -m dorm_duty --data demo.json export --format html --out demo.html
python -m dorm_duty --data missing.json show   # 应打印一行 Error: ... 且返回码为 2
```

## 5. 评审必问（能不看代码答上来才算过关）

1. **为什么错误统一成 `Error: ...` 加退出码 2？** `main` 只捕获 `DormDutyError`：输入类错误是预期内的，给脚本和用户一个稳定契约；真正的代码 bug 不吞，方便调试。
2. **CLI 为什么不直接读写 JSON 或调用 `scheduler`？** 所有业务规则集中在 `DutyService`；CLI 只做参数解析、调用、格式化。这样 service 可以单独测，换前端（网页、聊天机器人）也不用重写规则。
3. **CSV 为什么用 `utf-8-sig`？** Windows 上的 Excel 靠 BOM 判断 UTF-8，否则中文姓名会乱码。
4. **ICS 为什么必须 CRLF？** RFC 5545 规定行尾是 CRLF；`_write_text(..., newline="")` 防止 Python 再做一次换行转换。
5. **75 个八位组折行是怎么实现的？** `_ics_fold` 按 UTF-8 字节切，首段 75 字节、续行（含前导空格）每段 75 字节；切点落在多字节字符中间时向前退到字符边界，所以中文姓名不会被切坏。
6. **ICS 要转义哪些字符？** 反斜杠、分号、逗号、换行；由 `_ics_escape` 处理，`SUMMARY` 和 `DESCRIPTION` 都过一遍。
7. **为什么 closed 日不产生日历事件？** 没人值日，不该出现在日历里；`DTEND` 取次日，因为是全天事件。
8. **HTML 为什么完全自包含？** 单文件就能发微信或存到手机随时打开；样式内联、无脚本、无外链字体或图片；测试断言文件里不含 `http://`、`https://`、`<script`。
9. **怎么防注入？** 标题、成员名、备注、原因全部经 `_esc`（`html.escape`）；测试用含 `<script>` 的恶意标题验证输出里只有转义后的文本。
10. **`today` 为什么作为参数传进去？** 不读系统时钟才能写确定性测试：同一个 `today` 必然得到同一份高亮与 `missed` 标记。
11. **`missed` 和 `scheduled` 怎么区分？** `_status_label`：仍为 `SCHEDULED` 且日期早于 `today` 显示 `missed`，否则 `scheduled`；`DONE` 与 `CLOSED` 各自单独处理。
12. **看板里成员颜色怎么定的？** `color_of` 按 `stats.rows` 顺序从 `PALETTE` 循环取色，图例与月历色块用同一张映射，保证同一人全页同色。

## 6. 提交前自检

- [ ] `python -m unittest discover -s tests` 全绿（6/6）。
- [ ] 手测四条命令：`init`、`schedule`、`export --format html`、错误路径（退出码 2）。
- [ ] 导出的 HTML 用浏览器打开无报错、无外部请求；ICS 能导入日历；CSV 用 Excel 打开中文正常。
- [ ] 能对着第 5 节的 12 个问题口头讲一遍。
