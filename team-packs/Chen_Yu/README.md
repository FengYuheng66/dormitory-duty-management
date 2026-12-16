# 你的部分：Chen Yu · 算法与优化

## 0. 一句话任务

`scheduler.py` 回答"这 N 天里每天谁值日"。输入成员、日期、谁哪天不在、每个人之前已经做过几次，输出一份排班：不排缺席的人、工作量差最小、尽量不连续值日、轮转平滑。开放日不超过 31 天用动态规划求**最优解**；更长周期改用**贪心 + 局部搜索**。

## 1. 你负责的代码

| 文件 | 行数 | 内容 |
| --- | ---: | --- |
| `dorm_duty/scheduler.py` | 617 | 算法模块全部代码。纯函数：不读文件、不看时钟、不打印 |
| `tests/test_scheduler.py` | 347 | 20 个测试：DP 对照暴力枚举、硬约束、两种公平模式、求解器阈值、公平指标 |

包里另外两个文件**不是你的**：`dorm_duty/errors.py`（被 `scheduler.py` 引用，用来抛 `ValidationError`）；`dorm_duty/__init__.py` 是裁剪过的占位文件（原版由 Wang Hao 维护）。

## 2. 对外接口（Li Ran 的 `service.py` 依赖它）

```python
from dorm_duty.scheduler import build_schedule, fairness_metrics, ScheduleResult

result = build_schedule(
    members=["Chen Yu", "Li Ran", "Wang Hao", "Zhao Ming"],  # 顺序固定，平局按此顺序打破
    days=[date(2026, 12, 15), ...],        # 严格递增；可含全员缺席日，返回为 closed_days
    is_available=lambda m, d: ...,         # False 表示该成员当天不在
    base_loads={"Chen Yu": 0, ...},        # 或按 members 顺序的 list；窗口前已做次数
    mode="equal",                          # "equal" | "proportional"
    exact="auto",                          # "auto" | "exact" | "heuristic"
)
```

- 返回 `ScheduleResult`：`assignments`（`dict[date, str]`，只含开放日）、`method`（`"exact"` / `"heuristic"` / `"trivial"`）、`objective`、`new_counts`、`loads`（含 base）、`active`、`closed_days`。
- 非法输入（成员为空、日期不递增、未知 mode、负的 base、成员重复等）一律抛 `ValidationError`。
- 硬约束：缺席者永不被排、全员缺席日不排、不修改传入的列表或字典。
- `fairness_metrics(values) -> {"spread", "std_dev", "gini"}`，供 `stats` 复用。

## 3. 代码导览（行号即 `scheduler.py` 行号）

| 位置 | 名称 | 作用 / 要能讲清楚的点 |
| --- | --- | --- |
| L61–L80 | `Objective`、`key`、`fast_key` | 四个目标量：`spread`（最大与最小负载之差）、`consecutive`（相邻两天同一人的对数）、`smoothness`（每天排完后累计的极差之和）、`variance`（负载方差）。`key` 是完整字典序：equal 为 spread → consecutive → smoothness → variance，proportional 为缩放后的 variance → spread → consecutive → smoothness。`fast_key` 是局部搜索用的三项（smoothness 不能 O(1) 增量更新，所以不进 fast_key）。 |
| L83 | `ScheduleResult` | 返回结构（dataclass）。 |
| L97–L124 | `_Problem`、`adjacent` | 把名字映射成下标并预计算可用集合；`adjacent(k)` 判断开放日 k 与 k−1 在日历上是否真的相邻（中间隔着 closed 日不算连续）。 |
| L127 | `_normalise_base` | `base_loads` 支持 dict 或序列，统一成 tuple 并逐项校验。 |
| L151 | `_objective` | 由 counts + consecutive + smoothness 算出四项；proportional 模式围绕"按在校天数折算的期望次数"算方差。 |
| L179 | `_running_spread` | 当天排完后的"最大负载 − 最小负载"，DP 每天加一次即得 smoothness。 |
| L188 | `build_schedule` | 入口：校验 → 建 `_Problem` → 选求解器（`auto`：开放日 ≤ 31 且成员 ≤ 5）→ 调 `_solve_exact` 或 `_solve_heuristic` → 组装 `ScheduleResult`。 |
| L314 | `_solve_exact` | 精确 DP。状态 `(各人新增次数元组, 当天值日的人)`；值 `consecutive * 1e9 + smoothness`；逐日转移取最小，`layers[k]` 存父状态用于回溯；终态按 mode 的 key 选最优并还原排班。 |
| L383 | `_greedy` | 按日期顺序，每天排给"当前负载最小且可用"的人，按成员顺序确定性打破平局。 |
| L416 / L424 | `_count_consecutive` / `_smoothness` | 从完整排班直接数出这两项，用于启发式解的最终报告。 |
| L433 | `_local_search` | 最佳改进局部搜索：relocate（某天换人）与 swap（两天互换，要求双方在对方日期都可用）。每个候选的连续项增量只看相邻两天，O(1) 评估；只接受严格改进的 `fast_key`，直到不动点。 |
| L523 | `_solve_heuristic` | 贪心 → 局部搜索 → 迭代局部搜索（ILS）：固定 `random.Random(20261215)`；`kick_budget = max(10, min(40, 2200 // days))`；每轮做 2–5 次随机可行移动（优先 swap）再局部搜索；连续 14 轮无改进提前停止。 |
| L597 | `fairness_metrics` | 返回极差、总体标准差、Gini 系数；全 0 或空列表返回 0。 |

## 4. 跑你的测试

```bash
cd team-packs/Chen_Yu
python -m unittest discover -s tests -v
```

预期：`Ran 20 tests ... OK`，约 11 秒（随机实例与暴力枚举的几项占大部分时间）。

只跑某一类：

```bash
python -m unittest tests.test_scheduler.ExactSolverTests -v
python -m unittest tests.test_scheduler.FairnessMetricsTests -v
```

## 5. 评审必问（能不看代码答上来才算过关）

1. **为什么 DP 状态里要有"最后一天是谁"？** 连续值日的代价只取决于相邻两天；没有 last，下一天就不知道该不该 +1。
2. **为什么 `consecutive * 1e9 + smoothness` 能用一个整数同时比较两个目标？** 任何排班的 smoothness 总和都远小于 1e9，所以加法等价于先比 consecutive、再比 smoothness。
3. **spread 和 variance 为什么不逐日累加？** 它们只由最终的 counts 决定，而 counts 本身就在状态里，因此每个状态保留最优累计值就是精确的。
4. **为什么阈值是 31 天 / 5 人？** 状态数随 counts 的组合数增长；31 天 4 人是 209,436 个状态，约 0.5 秒；再长就换启发式。`exact="exact"` / `"heuristic"` 可强制指定。
5. **smoothness 是干什么的？** 只压极差会出现"总量均衡但扎堆"（如 AAAABBBB）；smoothness 累计每日极差，把排班推成轮转。
6. **局部搜索为什么快、为什么一定停？** 连续项增量只看相邻两天，O(1)；只接受严格改进的 `fast_key`，单调下降必然终止；扫描顺序固定所以结果确定。
7. **启发式为什么每次结果一样？** 贪心平局规则固定、局部搜索顺序固定、随机数用固定种子 20261215。
8. **240 组随机实验怎么做的、结论是什么？** 两种模式各 120 组（3–4 人、6–16 天、每人 0–2 段连续缺席且每段不超过 40% 时长、base 0–3）；启发式与精确解的三项主目标一致 239/240（equal 120/120，proportional 119/120）。
9. **被 closed 日隔开的两个开放日算连续吗？** 不算；`adjacent(k)` 用日历差 1 天判断，`test_closed_day_breaks_calendar_adjacency` 专门测这个。
10. **两种公平模式的目标顺序差在哪？** equal 先压极差；proportional 先压按在校天数缩放的方差——只在校 10 天的人不该和全勤 30 天的人背一样多次。

## 6. 提交前自检

- [ ] `python -m unittest discover -s tests` 全绿（20/20）。
- [ ] 函数签名与 `ScheduleResult` 字段名未改（`service.py` 按名取值）。
- [ ] 仍然不读写文件、不调用 `date.today()`。
- [ ] 能对着第 5 节的 10 个问题口头讲一遍。
