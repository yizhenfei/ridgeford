# QSuite Wave 3B 平台双维度独立验收报告（Study 24）

- **验证范围**：`QSuite Wave 3B`（生产 `2d710ad8fa41`, `protocol_version = 50`, `0` 迁移）
- **绑定课题**：Study `24`（`ridgeford_abs_v2`），`all-stock`、`H00300.CSI`、`sector_size`、`fee_bps = 15.0`、`rolling_continuation`、`ignore_discovery_watermark = false`
- **样本与隔离**：全程严格限定 Segment 1（`2018-01-02 ~ 2024-12-31`），`Segment 2`（`2025-01-02 ~ 最新`）验收前后均严格 **`LOCKED`（`unlocked_at = null`）**；零 `--segment 2`、零 `holdout-eval`、零 `eval-backfill --apply`、零 `Arena 1 / 3` `eval` 读取、零 `qsuite factor corr`（PR #279）、零 `qsuite gp start`（PR #281）、零 Study `22/23/25` 写入。
- **验收脚本与脱敏快照**：[scripts/accept_qsuite_wave3b.py](../../scripts/accept_qsuite_wave3b.py)｜[docs/experiments/data/v2_wave3b_acceptance_snapshot.json](data/v2_wave3b_acceptance_snapshot.json)（经递归断言 **`0` 个 `"eval"`/`"evals"` 键**、`0` 个人路径、`0` 凭证）

---

## 1. 预检（Pre-Flight）与安全不变量

| 检查项 | 观测值 | 状态 |
|---|---|---|
| `which -a qsuite` | 单二进制 `~/.local/bin/qsuite`（无遮蔽） | `PASS` |
| 客户端版本（`qsuite version --json`） | `2d710ad8fa41-macos-aarch64`（`short_sha = 2d710ad8fa41`） | `PASS` |
| 服务端版本（`qsuite capabilities --json`） | `2d710ad8fa41-linux-x86_64`（`protocol_version = 50`） | `PASS` |
| Study `24` 配置 | `fee_bps = 15.0`, `neutralize = sector_size`, `benchmark = H00300.CSI`, `ignore_discovery_watermark = false` | `PASS` |
| `Segment 2` 锁定（验收前 / 验收后） | `current_segment_seq = 1`, `seg2_unlocked_at = null` / `null` | `PASS` |
| Study `24` 本地因子状态分布 | `total = 976`, `evaluated_expr_count = 864`, `accepted_expr_count = 0`（快照采集时） | 记录 |

---

## 2. 总裁决表（Gate A / Gate B）

| 门禁 | 对应 PR | 验证子项 | 裁决 | 核心证据 |
|---|---|---|---|---|
| **Gate A** | **`PR #272`** | **门禁 A 总体** | **`PASS`** | 主路径根治修复生效，零非 `accepted` 泄露 |
| A1 | `PR #272` | `FS#91` 等价复刻（`FS#98`）+ `equal_rank` 合成（`combine 3400` / `F#70805`） | **`PASS`** | `34/34` (`100%`) `accepted`，`A4_Noise`: `0/17 (0.0%)` vs `FS#91` `46/50 (92.0%)`，`mean_ir`: `0.491725` vs `0.004554`；`F#70805` `fee_bps = 15.0`、`end_date = 2024-12-31` |
| A2 | `PR #272` | `include_ids` 双态一致性（`FS#104` vs `FS#103`） | **`PASS`** | `accepted_only=true`（`FS#104`）严格输出 `[66300]` 剔除 `66315`；`accepted_only=false`（`FS#103`）完整纳入 `[66300, 66315]` |
| A2 | `PR #272` | `parent_set_id` 继承（`FS#101`, `FS#102`） | **`CONDITIONAL PASS`** | 零泄露 / fail-closed；但 `parent_set_id` 强制 `auto_import_global=false`，而该路径检查 Study 本地 `accepted` 状态（Study `24` 为 `0`），故无法继承 Arena 已采纳成员并报 `0` 切片失败 |
| A2 | `PR #272` | `accepted_only=false` 非回归（`FS#95/96/97`, `combine 3382..3390`） | **`PASS`** | 全部 `ready` / `completed` 且 `accepted_only = false`，原样未受干扰 |
| **Gate B** | **`PR #261` / `#270`** | **门禁 B 总体** | **`PASS`** | 排序、过滤、只读回填预览、费率与幂等去重全部通过 |
| B1a | `PR #261` | `net_top5_excess_5d` 降序单调性（Top 50 + 尾页 50） | **`PASS`** | `0` 逆序，`null` 严格置尾（混合 `fee_bps = 15.0` 与 `0.0`） |
| B1b | `PR #270` | `status=draft` 过滤（全局 / Study `24` / Arena `4`） | **`PASS`** | 全局（脱离 `.qsuite.toml`）`total == draft == 70811`，返回页 `100%` 为 `draft`；三域四态互斥加总 `100%` 吻合 |
| B2a | `PR #261` | 只读 `eval-backfill` 预览（严禁 `--apply`） | **`PASS`** | `applied = false`，精准列出 `30` 个旧 `fee_bps = 0.0` 线性组合（`66247..66276`），跳过全部 `fee_bps = 15.0` 新组合（`70802..70805`） |
| B2b | `PR #261` | `combine run` 费率与幂等去重 | **`PASS`** | `F#70805` `fee_bps = 15.0`；同名重跑与同规格重跑均返回 `HTTP 409` 防重复保护 |

---

## 3. Gate A 详细验证结果（`PR #272`）

### 3.1 A1：`FS#98` vs `FS#91` 数值与纯净度对比

配置文件：[configs/factor_sets/w3b_pr272_accept_only_parity_v1.json](../../configs/factor_sets/w3b_pr272_accept_only_parity_v1.json)（与 `FS#91` 等价对齐腿 B 纯净零重叠池：排除 `manual` 与 `ownership / etf / fundamental / intraday`，显式设 `rolling.auto_import_global = true`、`accepted_only = true`，严格省略 `round_trip_cost_bps` 与 `neutralize`）。

| 指标 | `FS#91`（修复前基线） | `FS#98`（`build_task_id = 3397`，Wave 3B） | 变化 / 裁决 |
|---|---:|---:|---|
| `status` / 切片数 | `ready` / `8` | `ready` / `8` | 正常 |
| `round_trip_cost_bps` / `neutralize` | `null` / `null` | `null` / `null` | 无双扣（PR #255） |
| 去重因子数 | `79` | `34` | 严格剔除噪音后收敛 |
| 全池 `mean_ir` | `0.004554` | **`0.491725`** | **提升 `+0.487171`（`108.0x`）** |
| 全池 `mean_fitness` / `mean_turnover` | — | `0.232081` / `0.059381` | 正常 |
| `Arena 4` 成员：`accepted / total`（`A4_Noise`） | `4 / 50`（`46/50 = 92.0%` Rej） | **`17 / 17`（`0/17 = 0.0%` Rej）** | **噪音归零，根治修复** |
| `Arena 2` 独有：`accepted / total` | `1 / 23`（`22` Rej） | **`5 / 5`（`0` Rej）** | **`100%` 采纳** |
| `Arena (1, 2)` 交叉：`Arena 2 accepted / total` | `6 / 6` | **`12 / 12`（`0` 未核验）** | **`100%` 采纳** |
| 总计 `accepted` 占比 | `11 / 79`（`13.9%`） | **`34 / 34`（`100.0%`）** | **零 `rejected/draft/evaluated`** |
| 来源分布（`manual` 违规） | `llm: 79`（`0`） | `llm: 34`（`0`） | 合规 |
| 排除族系 / 空表 `ownership` / 水印违规 | — | `0` / `0` / `0`（最大水印 `2024-12-31`） | 合规 |
| 因果违规（`window_end >= effective_date`） | — | `0 / 8` | 合规 |

> **说明**：对 `FS#98` 中 `arena_ids ⊆ {2, 4}` 的全部 `22` 个因子逐一调用 `factor show --study 24` 核验 `arena_memberships`，确认 `0` 个非 `accepted` 成员；对 `arena_ids == (1, 2)` 的 `12` 个因子严格禁调 `factor show`（避免触碰 `Arena 1` 的 `evals[]`），仅通过 `--arena 2 --status accepted` 集合与 Study `24` 元数据完成核验。

### 3.2 `FS#98` 逐折（`slice 0..7`）因果滚动窗口明细

| Slice | `effective_date` | `window_start` | `window_end` | `window_end < effective_date` | 因子数 | 替换数 | `Jaccard(prev)` |
|---:|---|---|---|:---:|---:|---:|---:|
| 0 | `2018-01-02` | `2015-12-31` | `2017-12-22` | `true` | 9 | 0 | — |
| 1 | `2018-12-28` | `2016-12-28` | `2018-12-20` | `true` | 7 | 3 | `0.333` |
| 2 | `2019-12-27` | `2017-12-25` | `2019-12-19` | `true` | 12 | 6 | `0.462` |
| 3 | `2020-12-28` | `2018-12-21` | `2020-12-18` | `true` | 12 | 7 | `0.263` |
| 4 | `2021-12-27` | `2019-12-20` | `2021-12-17` | `true` | 15 | 5 | `0.588` |
| 5 | `2022-12-26` | `2020-12-21` | `2022-12-16` | `true` | 17 | 5 | `0.600` |
| 6 | `2023-12-25` | `2021-12-20` | `2023-12-15` | `true` | 16 | 4 | `0.571` |
| 7 | `2024-12-25` | `2022-12-19` | `2024-12-17` | `true` | 10 | 1 | `0.529` |

### 3.3 A1 合成结果：`combine 3400` / `F#70805`（`w3b_pr272_a1_eqrank_s00`）

配置：`equal_rank`、`label_horizon = 5`、`preprocess = cs_zscore`、`lb = 60, controls = "sector_size", s = 0.00`（按平台契约 `post_neutralize.strength ∈ (0, 1]`，通过省略 `post_neutralize` 表达 `s = 0.00`，与 `combine 3390` 口径一致）。

| 指标 | 数值 | 指标 | 数值 |
|---|---:|---|---:|
| `eval.fee_bps` | **`15.0`**（硬断言通过） | `eval.end_date` | **`2024-12-31`**（硬断言通过） |
| `neutralize` / `benchmark` | `sector_size` / `H00300.CSI` | `done_folds / total_folds` | `8 / 8` |
| `Top5_5d`（`top5_ann_excess_5d`） | **`+8.45%`**（`IR = 1.4618`） | `Top5_5d` 单边换手 | `0.1751` |
| `Top10_5d`（`top10_ann_excess_5d`） | **`+7.80%`**（`IR = 1.4656`） | `Top10_5d` 单边换手 | `0.1476` |
| `IR` / `Fitness` | **`1.4243`** / **`0.9387`** | `margin_bps` | **`36.48 bps`** |
| `2sTO`（`two_sided_turnover`） | `0.0615` | `ann_excess_return` / `max_drawdown` | `+5.43%` / `4.39%` |
| `RankIC`（`1d / 5d / 10d`） | `0.0313 / 0.0521 / 0.0635` | `RankICIR 5d`（年化） | `0.5783`（`4.0231`） |
| `corr_vol` / `corr_size` / `corr_liq` | **`-0.3766` / `+0.4765` / `-0.0009`** | `coverage` / `tie_ratio` / `monotonicity` | `0.9653` / `0.00025` / `1.0` |

### 3.4 A2：`parent_set_id`、`include_ids` 双态矩阵与非回归

探针因子：`66300`（`Arena 4 accepted`，已在 Study `24`）、`66315`（`Arena 4 rejected`，已在 Study `24`）；`min_ir = 999.0` 使仅 `include_ids` 可入选。

| 实验 | `FS#` | `parent_set_id` | `auto_import_global` | `accepted_only` | `include_ids` | 状态 | 实际成员（全 8 折一致） | 裁决 / 语义解读 |
|---|---:|---:|:---:|:---:|---|---|---|---|
| A2-1 继承过滤 | `101` | `91` | `false` | `true` | `[]` | `failed` | `[]`（`0` 切片） | **`CONDITIONAL PASS`**：fail-closed 零泄露，但检查 Study 本地 `accepted`（`0`） |
| A2-2a 父集+探针（`true`） | `102` | `91` | `false` | `true` | `[66300, 66315]` | `failed` | `[]`（`0` 切片） | 同上：即便 `66300` 为 `Arena 4 accepted`，因 Study 本地为 `evaluated` 仍被排除 |
| A2-2b 父集+探针（`false`） | `103` | `91` | `false` | `false` | `[66300, 66315]` | `ready` | **`[66300, 66315]`** | **`PASS`**：`accepted_only=false` 正常双纳入 |
| A2-2c 全局+探针（`true`） | `104` | `null` | `true` | `true` | `[66300, 66315]` | `ready` | **`[66300]`** | **`PASS`**：`accepted_only=true` 严格排除 `66315` 保留 `66300` |

**前置服务端约束观测**：
- `exact_orthogonal = false` → 返回客户端校验错误 `spec.exact_orthogonal must be true`；
- `parent_set_id = 91` 与 `rolling.auto_import_global = true` 同传 → 返回 `HTTP 400: rolling factor set with parent_set_id requires auto_import_global=false`。

**非回归基线（`FS#95/96/97` 与 `combine 3382..3390`，全部只读核验未修改）**：

| `FS#` | 名称 | 状态 | `accepted_only` | `factor_count` / `slices` | `mean_ir` | 对应 `combine`（均为 `completed`） |
|---:|---|---|---:|---:|---:|---|
| `95` | `v2_m2_w4_sleeve_fund_lgcap_irsort_v23` | `ready` | `false` | `75 / 8` | `1.196211` | `3382 (70797)`, `3383 (70796)`, `3384 (70798)` |
| `96` | `v2_m2_w4_sleeve_intraday_longhead_v30` | `ready` | `false` | `74 / 8` | `0.243993` | `3385 (70799)`, `3386 (70801)`, `3387 (70800)` |
| `97` | `v2_m2_w4_sleeve_flow_event_irsort_v5` | `ready` | `false` | `70 / 8` | `0.285903` | `3388 (70803)`, `3389 (70802)`, `3390 (70804)` |

*(注：验收期间观察到其他并发任务在 Study `24` 创建了 `FS#99 / FS#100`，本报告未触碰。)*

**`factor-set preview` 实际返回记录（已知低优非阻断行为）**：

| 预览请求 | 实际返回 |
|---|---|
| 滚动 A1 spec（含 `rolling`） | `HTTP 400`：`rolling factor set preview is not supported; use factor-set create with --wait` |
| 非滚动 `parent_set_id=91, accepted_only=true` | `source_count = 0, selected_count = 0` |
| 非滚动 `parent_set_id=91, accepted_only=false` | `source_count = 79, selected_count = 79` |
| 非滚动 `parent_set_id=91, min_ir=999.0, include_ids=[66300,66315], accepted_only=true` | `source_count = 0, selected_count = 0` |
| 非滚动 `parent_set_id=91, min_ir=999.0, include_ids=[66300,66315], accepted_only=false` | `source_count = 79, selected_count = 2 ([66300, 66315])` |

---

## 4. Gate B 详细验证结果（`PR #261` & `PR #270`）

### 4.1 B1a：`net_top5_excess_5d` 排序单调性（`PR #261`）

`eval` JSON 不含字面 `net_top5_excess_5d` 键；经 Top 50 与尾页 50（`total = 977, offset = 927`）交叉核验，服务端排序键精确等价于：
- 若 `fee_bps > 0`：`top5_ann_excess_5d`；
- 若 `fee_bps == 0`：`top5_ann_excess_5d - 0.0035 * (242 / 5) * top5_one_sided_turnover_5d`；
- 缺省值严格置尾。

| 分页 | 范围 | `non_null / null` | `fee_bps` 构成 | 首值 / 末非空值 | 单调非递增 / `null` 置尾 |
|---|---|---:|---|---|---|
| Top 50 | `offset = 0, limit = 50` | `50 / 0` | `15.0: 24, 0.0: 26` | `0.128888 / 0.100313` | `true / true` |
| Tail 50 | `offset = 927, limit = 50` | `0 / 50` | `{}` | `null / null` | `true / true` |

### 4.2 B1b：`status=draft` 过滤与四态互斥性（`PR #270`）

| 查询域 | `total` | `draft` | `evaluated` | `accepted` | `rejected` | `draft` 精确占比 | 四态互斥加总 |
|---|---:|---:|---:|---:|---:|---:|:---:|
| 全局目录（临时目录，无 `.qsuite.toml`，不读取 `eval`） | `70,811` | **`70,811`** | `0` | `0` | `0` | **`100%`（20/20）** | `true` |
| `Study 24` | `977` | `0` | `977` | `0` | `0` | `100%`（0/0） | `true` |
| `Study 24 + Arena 4` | `4,452` | `0` | `0` | `164` | `4,288` | `100%`（0/0） | `true` |

### 4.3 B2a：只读 `eval-backfill` 预览（`PR #261`）

执行命令：`qsuite factor eval-backfill --study 24 --segment 1 --kind linear --limit 10 --json`（严禁 `--apply`、严禁 `--segment 2`）。

- **`applied`**: `false`（严格只读）
- **`missing_before`**: `30`（翻页全量枚举共 `30` 个线性组合 ID：`66247..66276`）
- **抽样核验旧 `fee_bps = 0.0` 线性组合（前 5 项）**：`66247 (1216213)`, `66248 (1216214)`, `66249 (1216215)`, `66250 (1216216)`, `66251 (1216807)` — **`5/5` 均为 `fee_bps = 0.0`**
- **核验跳过 `fee_bps = 15.0` 新线性组合**：`70802 (15.0)`, `70803 (15.0)`, `70804 (15.0)`, `70805 (15.0)` — **`4/4` 均未出现在回填清单中**
- **盲态确认**：`Study 24` `Seg2` `unlocked_at` 仍为 `null`

### 4.4 B2b：`combine run` 费率与幂等去重（`PR #261`）

| 复测动作 | HTTP 状态 | 服务端返回消息 | 结论 |
|---|---:|---|---|
| 对 `FS#98` 以同名 `w3b_pr272_a1_eqrank_s00` 重跑 | `409` | `factor #70805 already has name w3b_pr272_a1_eqrank_s00` | 名称唯一防重生效 |
| 对 `FS#98` 省略 `--name` 同规格重跑 | `409` | `same combination already exists as model #70805` | 规格级幂等去重生效 |

---

## 5. 摩擦与非阻断改进清单

1. **`accepted_only=true` 的状态域不对称（`PR #272`）**：`rolling.auto_import_global=true`（`FS#98`, `FS#104`）按 **Arena 采纳态** 过滤；但 `auto_import_global=false`（`parent_set_id` 强制要求，如 `FS#101/102`）及非滚动 `factor-set preview` 按 **Study 本地 `study_factors.status`** 过滤。在 Study `24`（本地 `accepted = 0`）下，这会导致 `parent_set_id + accepted_only=true` fail-closed 为 `0` 切片（无泄露但与预期直觉存在落差）。建议在后续版本中明确契约或增加 `accepted_scope` 说明。
2. **因子集构建约束提示（`PR #272`）**：`factor-set create` 强制 `exact_orthogonal = true`，且禁止 `parent_set_id` 与 `rolling.auto_import_global = true` 组合（`HTTP 400`），建议在 CLI `--help` 中显式注明。
3. **`factor-set preview` 覆盖边界（低优 Item `182`）**：带 `rolling` 规格时返回 `HTTP 400`（不支持滚动预览）；Study `24` 非滚动 `accepted_only=true` 返回 `source_count = 0`（同第 1 项本地状态域语义）。
4. **`.qsuite.toml` 静默限定作用域（`PR #270`）**：仓库根目录 `.qsuite.toml` 绑定 `study = "22"`，在仓库目录直接运行 `qsuite factor list --status draft` 会静默限定至 Study `22`（`draft = 0`），且 `--study ""` 返回 `HTTP 404`；查询全局目录须切换至无 `.qsuite.toml` 目录。建议 CLI 增加 `--global` 显式开关。
5. **`combine run` 的 `post_neutralize.strength = 0.0` 拒绝（`PR #261`）**：服务端要求 `strength ∈ (0.0, 1.0]`，`s = 0.00` 须通过省略 `post_neutralize` 表达。
6. **`combine run` 幂等返回 `HTTP 409`**：同名/同规格重跑均安全拦截并返回 `409`（防重复任务），自动化调用脚本需按 `409` 解析既有模型 ID，而非预期 `200` 静默复用。

---

## 6. 交付与离线单测核验

- `configs/factor_sets/w3b_pr272_accept_only_parity_v1.json`
- `scripts/accept_qsuite_wave3b.py`
- `docs/experiments/data/v2_wave3b_acceptance_snapshot.json`
- `docs/experiments/v2-wave3b-platform-acceptance.md`
- `tests/test_wave3b_acceptance.py`
