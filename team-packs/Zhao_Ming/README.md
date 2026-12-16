# 你的部分：Zhao Ming · 验证与文档

## 0. 一句话任务

你是独立验收人和文档负责人：用真实子进程把命令行当黑盒测（4 个端到端测试），做演示数据与三份导出样例，写 README，统稿并生成 PDF 报告与分工声明。

## 1. 你负责的代码与产出

| 文件 | 规模 | 内容 |
| --- | --- | --- |
| `tests/test_cli.py` | 186 行，4 个测试 | 黑盒端到端测试：真实 `subprocess` 启动 `python -m dorm_duty` |
| `examples/dorm_data.json` | — | 演示数据：4 人、4 条缺席（Li Ran 12/20–22 回家、Wang Hao 12/31–1/2 回家、Zhao Ming 1/6–7 生病、Chen Yu 1/8–10 临时回家并修复）、31 天排班、1 条已完成记录 |
| `examples/roster.html` `.ics` `.csv` | — | 由演示数据导出的三份样例 |
| `README.md`（主项目） | 442 行 | 用法、算法、复杂度、数据格式、测试说明、分工 |
| `docs/Dorm_Duty_Scheduler_Report.pdf` | 10 页 | 项目报告，Appendix A 为分工摘要 |
| `docs/Team_Roles_and_Contribution.pdf` | 3 页 | 分工声明（所有权图、接口、四周里程碑、签字表） |

包里 `dorm_duty/` 下的所有模块是另外三人的，**不是你的**，带上是为了让 `test_cli.py` 能跑；`examples/` 是你的产出，也已复制进来。报告与声明的源文件在工作区 `.workbuddy/report_build/`（`report_template.html`、`team_template.html`、`build_report.py`、`build_team.py`），不在提交压缩包里。

## 2. 你的测试是怎么写的（`CliTestCase`，L16）

- `setUp`：`tempfile.TemporaryDirectory()` 建临时目录，数据文件 `dorm.json`，环境加 `PYTHONUTF8=1`、`PYTHONIOENCODING=utf-8`，`addCleanup` 自动清理。
- `run_cli(*args, expect=0)`：命令 `[sys.executable, "-m", "dorm_duty", "--data", data, *args]`，`cwd=PROJECT_ROOT`，`capture_output=True`，`text=True, encoding="utf-8", errors="replace"`，`timeout=120`；断言返回码等于 `expect`，失败时把 stdout/stderr 一并附在消息里。
- `entry_for(day)`：调用 `show --from day --to day`，从输出行里拆出 "成员 状态"。

四个测试：

| 位置 | 测试 | 覆盖 |
| --- | --- | --- |
| L52 | `test_full_workflow` | init → members → away add → schedule（两种模式、模式记忆）→ show → done → today → stats → 缺席冲突警告 → reschedule 修复 → swap → 三种 export |
| L131 | `test_away_remove_and_reassign_flag` | `away remove` 后日期重新开放；`--reassign` 一步完成修复 |
| L147 | `test_validation_errors_return_exit_code_2` | 10 种错误场景，逐一断言退出码 2 与精确的 `Error:` 文案 |
| L174 | `test_help_and_version` | `--help`、`--version` 返回 0 且输出含预期文字 |

10 种错误场景：数据文件不存在（`members`）、未知成员、非法日期（`20-12-2026`）、缺席区间倒序、排班区间倒序、对未排班的日子打卡、`reschedule` 没有可重排日、不加 `--force` 重复 `init`、导出空排班、`swap` 同一天；每个都断言退出码 2、stdout 为空、stderr 含 `Error:` 与关键文案。

## 3. 跑你的测试

```bash
cd team-packs/Zhao_Ming
python -m unittest tests.test_cli -v        # 4 tests，约 28 秒
```

完整套件（51 tests，约 55 秒）在主项目里跑：

```bash
cd dorm-duty
python -m unittest discover -s tests
```

本包 `tests/` 下只有 `test_cli.py`（另外 47 个单元测试分别属于 Chen Yu、Li Ran、Wang Hao 的包）。

## 4. 其他产出怎么复现

- **演示数据与样例**：按主项目 `README.md` 第 4 节 Example session 的命令重放即可（init → away add ×4 → schedule → done → away add --reassign → export html/ics/csv）。
- **报告**：`python .workbuddy/report_build/build_report.py`（用本机 Edge 无头打印 PDF；加 `--pages` 会用 pypdfium2 渲染每页 PNG 以便检查版面）。
- **分工声明**：`python .workbuddy/report_build/build_team.py`（同样支持 `--pages`）。
- 报告中每个数字都可复现：`stats` 输出、240 组随机实验、31 天 DP 的 209,436 个状态与耗时。

## 5. 评审必问（能不看代码答上来才算过关）

1. **为什么用子进程测，而不是直接调用函数？** 端到端验证 argparse 解析、`python -m` 入口、真实退出码、stderr 文案和磁盘上的数据文件，这些是单元测试覆盖不到的装配层。
2. **测试之间会互相污染吗？** 每个测试独立临时目录和数据文件，`--data` 显式指定，不依赖当前目录的 `dorm_data.json`；`addCleanup` 负责删除。
3. **为什么断言精确的错误文案？** 错误信息也是用户界面的一部分；统一成一行 `Error: ...` 后，改文案时测试会提醒。
4. **为什么测试环境要设 `PYTHONUTF8` / `PYTHONIOENCODING` 并用 UTF-8 解码？** Windows 控制台默认可能是 GBK，中文姓名和备注会乱码；统一 UTF-8 才能稳定比较输出。
5. **`entry_for` 为什么要解析 `show` 的输出？** 黑盒测试只能通过用户可见的接口观察内部状态：`show --from D --to D` 这一行就是"某天排给谁、什么状态"的公开事实。
6. **三种导出各怎么验收？** HTML 用浏览器和手机打开看渲染；ICS 导入 Google / Apple 日历确认事件与日期；CSV 用 Excel 打开确认中文不乱码；再辅以 `test_exporters.py` 的结构断言。
7. **为什么演示数据里安排一次"生成后才回家"（Chen Yu 1/8–10）？** 展示变更管理能力：`--reassign` 从首个冲突日修复，窗口前日期和已完成日不动，修复后总次数仍是 8/8/8/7、极差 1。
8. **怎么保证报告里的数字不是编的？** 都来自重跑：`stats` 输出、240 组实验脚本、31 天 DP 计时；报告本身由 `build_report.py` 从模板重新生成 PDF。
9. **为什么报告和分工声明里封面写的是四个人、每人 25%？** 这是小组项目，封面按四人署名；分工声明里有所有权图、接口、四周里程碑和签字表，与代码目录一一对应。

## 6. 提交前自检

- [ ] `python -m unittest tests.test_cli -v` 全绿（4/4）；主项目全套 51/51。
- [ ] 报告、分工声明、README 三处数字一致：51 tests、239/240、209,436、8/8/8/7。
- [ ] `examples/` 四个文件与演示数据一致（重新生成过就同步更新）。
- [ ] 能对着第 5 节的 9 个问题口头讲一遍。
