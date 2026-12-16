# Dorm Duty Scheduler · 四人分工代码包

这套材料把整个项目按分工拆成四份，每人一份，内容是"他负责的代码 + 他的测试 + 一份说明"。代码取自最终版（与 `dorm-duty/`、`dorm-duty.zip` 完全一致），每个文件夹都是一个能独立跑测试的最小工程。

## 目录

| 成员 | 文件夹 / 压缩包 | 负责的代码 | 测试命令（在该文件夹下） | 实测 |
| --- | --- | --- | --- | ---: |
| Chen Yu | `Chen_Yu/` `dist/Chen_Yu.zip` | `scheduler.py` | `python -m unittest discover -s tests -v` | 20 tests，约 11 秒 |
| Li Ran | `Li_Ran/` `dist/Li_Ran.zip` | `models.py` `store.py` `errors.py` `service.py` | `python -m unittest discover -s tests -v` | 21 tests，约 6 秒 |
| Wang Hao | `Wang_Hao/` `dist/Wang_Hao.zip` | `cli.py` `exporters.py` `__init__.py` `__main__.py` | `python -m unittest discover -s tests -v` | 6 tests，约 2 秒 |
| Zhao Ming | `Zhao_Ming/` `dist/Zhao_Ming.zip` | `tests/test_cli.py`、`examples/`、README、报告 | `python -m unittest tests.test_cli -v` | 4 tests，约 28 秒 |

`dist/team-packs.zip` 是四个文件夹的合集。每个人的压缩包解压后就是同名文件夹。

## 怎么用

1. 把对应的 `dist/<名字>.zip` 发给本人，他解压后打开里面的 `README.md`。
2. README 的结构每份相同：一句话任务 → 负责的文件 → 代码导览（行号 + 每个函数/类要讲清楚什么）→ 对外接口 → 跑测试 → 评审必问（能不看代码答上来）→ 提交前自检。
3. 先跑一遍自己的测试，确认全绿；再按导览把代码过一遍；最后用"评审必问"互相抽问。

## 注意

- 包里除了本人的代码，还带了它跑起来所依赖的别人的模块（例如 Li Ran 的包里有 `scheduler.py`）。每个 README 的"文件"一节都写明了哪些不是本人的，不要误认领。
- Chen Yu 和 Li Ran 的包里 `dorm_duty/__init__.py` 是裁剪过的占位文件（只保留 `__version__`），因为完整版会导入全部模块；完整项目以 `dorm-duty/` 为准。
- 完整端到端验证在 `dorm-duty/` 里跑：`python -m unittest discover -s tests`（51 tests，约 55 秒）。
- 报告与分工声明的源文件在工作区 `.workbuddy/report_build/`（`report_template.html`、`team_template.html`、`build_report.py`、`build_team.py`），不在提交压缩包里。
