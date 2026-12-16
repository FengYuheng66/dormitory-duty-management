# 你的部分：Li Ran · 数据与业务逻辑

## 0. 一句话任务

你定义"排班表是什么、存在哪里、计划变了怎么改"：四个数据结构、JSON 的原子读写与校验，以及 `DutyService` 的全部用例——登记缺席、冲突检测与修复、生成与重排、换班、打卡、统计。

## 1. 你负责的代码

| 文件 | 行数 | 内容 |
| --- | ---: | --- |
| `dorm_duty/models.py` | 57 | `Status`（scheduled / done / closed）、`Absence`（闭区间，`covers`、`days`）、`DutyEntry`、`DormState` |
| `dorm_duty/store.py` | 209 | `state_to_dict` / `state_from_dict`、`load_state`、`save_state`（原子写） |
| `dorm_duty/errors.py` | 15 | `DormDutyError` 及两个子类：`ValidationError`（输入错）、`DataError`（数据文件坏） |
| `dorm_duty/service.py` | 428 | `DutyService` 与 `AbsenceResult`、`GenerationReport`、`MemberStats`、`StatsReport` |
| `tests/test_service.py` | 393 | 21 个测试（见第 4 节） |

包里还有 `dorm_duty/scheduler.py`（Chen Yu 的，**不是你的**；带上它是为了让 `service.py` 能跑测试）和裁剪过的 `dorm_duty/__init__.py`。

## 2. 对外接口（Wang Hao 的 CLI 只通过它改状态）

```python
DutyService.create(path, members, overwrite=False) -> DutyService
DutyService.open(path) -> DutyService
svc.add_absence(member, start, end, reason="home", note="", reassign=False) -> AbsenceResult
svc.remove_absence(absence_id) -> Absence
svc.absences() -> list[Absence]
svc.generate_schedule(start, end, mode=None, exact="auto") -> GenerationReport
svc.reschedule(start, end=None, mode=None, exact="auto") -> GenerationReport
svc.mark_done(day) -> DutyEntry
svc.swap(first, second) -> tuple[str, str]
svc.today_entry(today=None) -> tuple[date, DutyEntry] | None
svc.entries(start=None, end=None) -> list[tuple[date, DutyEntry]]
svc.stats(start=None, end=None, today=None) -> StatsReport
```

约定：每个方法先校验入参（错则 `ValidationError`），再改 `self.state`，最后 `_save()` 原子落盘；数据文件不存在或损坏抛 `DataError`。CLI 不直接碰 JSON 文件，也不直接调 `scheduler`。

## 3. 代码导览

### models.py

| 位置 | 名称 | 作用 / 要点 |
| --- | --- | --- |
| L10 | `Status` | 一天的三种状态：`SCHEDULED` 已排未做、`DONE` 已完成、`CLOSED` 全员不在没人值日。 |
| L18 | `REASONS` | 缺席原因只允许 `home` / `sick` / `other`。 |
| L22 | `Absence` | `id`、`member`、闭区间 `start..end`、`reason`、`note`；`covers(day)` 为 `start <= day <= end`，`days` 为天数（含首尾）。 |
| L41 | `DutyEntry` | `member`（closed 时为 `None`）、`status`、`completed_at`（打卡时写入的 ISO 时间）。 |
| L50 | `DormState` | 一个数据文件的全部内容：`members`、`absences`、`assignments`（`dict[date, DutyEntry]`）、`next_absence_id`、`mode`（上次用的公平模式，重排时默认沿用）。 |

### store.py

| 位置 | 名称 | 作用 / 要点 |
| --- | --- | --- |
| L20 | `SCHEMA_VERSION = 1` | 文件带版本号，加载时不匹配就拒绝。 |
| L23 | `state_to_dict` | 转成可 JSON 序列化的结构（日期转 ISO 字符串）。 |
| L52 / L61 | `_parse_date` / `_expect_str` | 字段级校验辅助，报错时带上出错位置。 |
| L67 | `state_from_dict` | 反向转换并做全量校验：版本、成员非空且不重复、日期合法且 `end >= start`、reason/status 合法、closed 与 `member is None` 一致、assignments 只引用已有成员、`next_absence_id` 大于所有已有 id 等。任何不符抛 `DataError`。 |
| L158 | `load_state` | 文件不存在、不是合法 JSON、校验失败 → `DataError`。 |
| L178 | `save_state` | 先写同目录临时文件 → `flush` + `os.fsync` → `os.replace` 覆盖目标；中断也不会留下半个文件，且不留临时文件。 |

### service.py

| 位置 | 名称 | 作用 / 要点 |
| --- | --- | --- |
| L27 | `date_range` | 闭区间日期列表。 |
| L33–L82 | 报告 dataclass | `AbsenceResult(absence, conflicts, rescheduled)`；`GenerationReport`（`entries`、`closed_days`、`fixed_days`、`base_loads`、`new_counts`、`loads`、`active`、`objective`、`fairness`、`open_days` 属性）；`MemberStats`；`StatsReport(start, end, today, rows, fairness_all, fairness_range)`。 |
| L93 | `create` | 校验成员（非空、不重复、至少 2 人）、文件已存在且未 `overwrite` 时抛 `ValidationError`，写入初始 `DormState`。 |
| L114 | `open` | `load_state` 后包成 `DutyService`。 |
| L147 | `add_absence` | 校验成员、reason、区间；**冲突** = 窗口内、状态仍为 `SCHEDULED`、且当前排给该成员的日子。先登记缺席（id 自增）；若 `reassign=True` 且有冲突，调用 `_rebuild(第一个冲突日, 最后一个已排日, 当前 mode, "auto")`；返回冲突日与重排日。 |
| L194 | `remove_absence` | 按 id 删除；不存在抛 `ValidationError`。（被删缺席原先压成 closed 的日子，由下一次生成/重排恢复。） |
| L206 | `generate_schedule` | 对 `start..end` 做整段重建，`mode` 缺省用 `state.mode`。 |
| L222 | `reschedule` | 从 `start` 到 `end`（缺省为最后一个已排日）重建未完成部分。 |
| L236 | `_rebuild` | 核心五步：① 窗口之前所有非 closed 记录计入 `base`；② 窗口内 `DONE` 固定并计入 `base`；③ 删除窗口内所有非 `DONE` 条目；④ 用 `build_schedule` 解剩余日期；⑤ 写回 `SCHEDULED` / `CLOSED`，更新 `state.mode`，保存，组装 `GenerationReport`（`fairness` 用 `active` 的负载算）。 |
| L299 | `mark_done` | 只能对 `SCHEDULED` 日：`CLOSED` 或已 `DONE` 抛 `ValidationError`；写入 `completed_at`。 |
| L310 | `swap` | 两天都必须 `SCHEDULED`、不同日、当前不是同一人，且互换后双方在对方日期都可用，否则 `ValidationError`。 |
| L334 | `today_entry` | 今天有记录就返回今天；否则返回之后最近一个有记录的日子；都没有返回 `None`。 |
| L344 | `entries` | 按日期升序返回 `(date, entry)`，可按区间过滤。 |
| L355 | `stats` | 窗口统计：每人 `away_days`、`available_days`、`assigned`、`done`、`pending`（今天及以后仍待做）、`missed`（今天之前仍未做）、`all_time`（整个文件内此人非 closed 的次数）、`next_duty`、`share`；`fairness_range` 用窗口内 `assigned` 算，`fairness_all` 用 `all_time` 算。 |

## 4. 跑你的测试

```bash
cd team-packs/Li_Ran
python -m unittest discover -s tests -v
```

预期：`Ran 21 tests ... OK`，约 6 秒。

测试分类（`tests/test_service.py`）：`SetupAndPersistenceTests`（建库、持久化、id 不复用、原子保存无残留、中文名）、`AbsenceAndScheduleTests`（缺席校验、closed 日、区间校验、历史作为 base load、模式记忆）、`CompletionAndRepairTests`（重复生成保留已完成、只报冲突、`--reassign` 修复且不动已完成与窗口前日期、spread ≤ 1、打卡规则）、`SwapTests`、`StatsTests`、`StoreValidationTests`（10 种坏文件）。

## 5. 评审必问（能不看代码答上来才算过关）

1. **缺席为什么用闭区间？** `away add --from 2026-12-20 --to 2026-12-22` 表示 20、21、22 三天都不在；`covers` 用 `start <= day <= end`，`days` 为 `(end - start).days + 1`。
2. **为什么缺席 id 永不复用？** `next_absence_id` 只增不减，`remove` 不回收，避免旧引用错位；`test_state_roundtrip_and_absence_ids` 覆盖。
3. **什么算"冲突"？** 缺席窗口内、状态还是 `SCHEDULED`、且当前排给该成员的日期。`DONE` 不算，`CLOSED` 不算。不带 `--reassign` 时只报告、不改排班。
4. **`--reassign` 修复的范围？** 从第一个冲突日到最后一个已排日，整体调用 `_rebuild`；窗口之前和窗口内的已完成记录都不动。
5. **`_rebuild` 的五步是什么？** 见第 3 节 L236：窗口前历史 → base；窗口内 DONE 固定并进 base；删掉窗口内待做日；`build_schedule` 求剩余日期；写回并保存。
6. **为什么修复不会打乱整体公平？** base 包含窗口前的全部历史和窗口内已完成的工作量，求解器按总负载均衡；测试断言修复后所有活跃成员的负载极差 ≤ 1，且窗口前日期与已完成日完全没变。
7. **原子保存怎么实现？** 同目录临时文件 → `flush` → `os.fsync` → `os.replace`；进程中途挂掉也不会出现半个 JSON，测试检查目录里没有残留临时文件。
8. **加载时校验哪些内容？** 见 store 的 `state_from_dict`：版本号、成员列表、日期格式与区间方向、reason/status 枚举、closed 与 member 的对应、assignments 只引用存在的成员、id 单调；任何不符抛 `DataError`。
9. **为什么要保存 `mode`？** 下次 `reschedule` 或 `away add --reassign` 不指定模式时沿用上次模式，避免"按比例排的班被按平均重排"。
10. **`assigned` / `done` / `pending` / `missed` / `all_time` 的区别？** 都在第 3 节 L355 一行里：前四个限定在统计窗口内，`all_time` 是整份数据的历史总量；`missed` 是过期未打卡，`pending` 是还没到期。
11. **什么时候一天是 `CLOSED`？** 四个人都不在的那天：`build_schedule` 把它放进 `closed_days`，写回 `DutyEntry(member=None, status=CLOSED)`；它不占任何人工作量，也不进 `all_time`。
12. **`swap` 的拒绝条件有哪些？** 同一天、任一天是 closed、任一天已完成、两天当前是同一人、互换后任一方在对方日期缺席——以上都抛 `ValidationError`。
13. **`mark_done` 的规则？** 只能对 `SCHEDULED` 日；重复打卡或对 closed 日打卡都被拒绝；写入本地时间 `completed_at`。
14. **`today_entry` 的逻辑？** 今天有排班返回今天（哪怕是 closed/done，由调用方展示）；今天没排到就返回下一个有记录的日子；都没有返回 `None`。

## 6. 提交前自检

- [ ] `python -m unittest discover -s tests` 全绿（21/21）。
- [ ] `DutyService` 公开方法名与返回字段未改（CLI 与导出都按名取值）。
- [ ] `save_state` 仍走临时文件 + `fsync` + `os.replace`。
- [ ] 能对着第 5 节的 14 个问题口头讲一遍。
