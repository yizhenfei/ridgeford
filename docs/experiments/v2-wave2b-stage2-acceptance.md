# QSuite Wave 2B Stage 2 终验报告（`proposal_id = 1` / `job_id = 3078` 完工跟进 + PR #256 水印零泄露审计 + `v2-M2` Wave 1 8 路满并发提案草案）

- **验收日期**：2026-12-27
- **服务端基线**：`qsuite 0.1.0`，`build_id = 28244b345277-linux-x86_64`，`protocol_version = 50`（含 PR #256 P1+P2、PR #245、PR #247、PR #255、PR #257）
- **认证角色**：`{"authenticated": true, "enabled": true, "role": "research", "username": "agent-research-mac", "via_token": true}`
- **验收对象**：永久正式靶场 **`arena_id = 4`（`cn_a_sector_size_2018_2024`）** 唯一试点提案 **`proposal_id = 1`**（`v2_m2_pilot_pr256_accept_largecap_flow_event`）→ 对应挖掘任务 **`job_id = 3078`**（Admin 批准时间 `2026-12-27T06:28:26Z`，完工时间 `2026-12-27T06:35:30Z`）
- **安全与盲态隔离护栏（100% 严格遵守）**：
  - **严禁且零调用 `qsuite llm-mine propose`**：Step 4 的 8 路并发方案**仅落盘为报告草案与 CLI 模板**，绝未提前提单；
  - **零研究课题写入**：对 `Study 22 / 23 / 24 / 25` 零写操作，`.qsuite.toml` 零修改，未调用 `study seed` / `factor eval` / `combine run` / `factor-set create`，零干扰在途 Backlog #3 任务（在途 `FS#78` 合成 `F#66297 / 66301 / 66306` 在 ID 账目中清晰剥离）；
  - **严格盲态隔离**：复查 `Arena 1` 10 个 `2026-12-04` 哨兵与运行后水印账目全程**零读取任何 `eval` 绩效指标**，运行后快照 JSON 经自动递归断言确认整份文件**零 `"eval"` 键**；仅对 `Arena 4` 严格样本内区间（`2018-01-02..2024-12-31`）新评测读取 `eval`；
  - **Git 与工具规范**：仅提交至当前本地隔离分支 `yizhenfei/alpha-wave2b-stage1`（严禁合入 `main`、严禁 `git push`、严禁提 GitHub Issue），未调用 Codex CLI。
- **可复现校验脚本**：[`scripts/verify_wave2b_stage2.py`](../../scripts/verify_wave2b_stage2.py)（严格只读，通过 TI600 `ruff check --no-cache`，`M1 / M2_P1 / M2_P2 / M3` 4/4 返回 `true`）
- **运行前后水印快照**：
  - 运行前基线：[`docs/experiments/data/wave2b_pr256_prerun_snapshot.json`](./data/wave2b_pr256_prerun_snapshot.json)（`2026-12-27T06:21:07Z`）
  - 运行后快照：[`docs/experiments/data/wave2b_pr256_postrun_snapshot.json`](./data/wave2b_pr256_postrun_snapshot.json)（`2026-12-27T06:45:52Z`，整份 JSON 零 `"eval"` 键）

---

## 0. Wave 2B Stage 2 逐项计分总表

| 验收编号 | 验收项 | 最终结论 | 核心实证结果 | 非阻断观察项 / 后续跟踪 |
|---|---|---|---|---|
| **M1** | `proposal_id = 1` / `job_id = 3078` 完工、硬止损上限与 `Arena 4` 状态 | **CONDITIONAL PASS** | `status = "approved"`、`job_status = "completed"`、`stop_reason = "max_rounds"`（未触达 `$5.00` 成本红线）；总耗时 **`423.84s`（7m04s）**，稳态 Round 2 **`144s / 8 候选 = 18.0s/候选`**；`generated_candidates = 16 <= 24`、`rounds_completed = 2 <= 2`、`accepted_count = 2`、`approved_model_id = 1`（实测 `source_model = "deepseek-flash"`）；`Arena 4` 精确落地 `job_count = 1`、`active_task_count = 0`、`is_locked = true` | **非阻断观察项 #1（CLI 成本与日志可见性）**：`research` 角色下 `qsuite llm-mine show 1 --json` 未返回实际美元成本/token 消耗字段，且 `qsuite tasks show/logs/events 3078 --json` 返回 `HTTP 404 task was not found`（`tasks list --kind mining` 返回空）；已通过 `stop_reason = "max_rounds"` 间接确证未触发 `$5.00` 预算止损，建议平台后续向 `llm-mine show` 透出 `actual_cost` 与 `token_usage` 摘要 |
| **M2-P1** | **PR #256 P1** 运行后水印零泄露与 100% 账目闭合 | **PASS** | `<= 2024-12-31` 非 `manual` `expr` 总数从 **`20,547` → `20,554`（`Δ = +7`）**，与全库非 `manual` `expr` 增量 **`66,029` → `66,036`（`Δ = +7`）** 及 `Arena 4` 全部 `7` 条新建 `expr` 因子（`id > 66236`）**100% 严丝合缝闭合**（`Δ_compliant = 7 === N_new (7) + N_rehit_acc (0)`）；`7/7` 条全部 `discovery_end_date == "2024-12-31"` 且 `source == "llm"`；`Arena 1/2/3` 计数零变动；`10/10` 个 `Arena 1`（`2026-12-04`）纯元数据哨兵 100% 完好未收紧；快照 JSON 零 `"eval"` 键 | **透明注记**：本轮 16 候选全部生成新表达式，历史 `id <= 66236` 复命中次数 `N_rehit = 0`，因此“历史超水印因子在 Arena 4 被 Rejected 时不收紧全局水印”的运行态分支尚未在本次 16 候选试点自然触发（已由 PR #256 服务端单测覆盖，将在 Wave 1 640–960 候选实跑中继续全自动追踪审计） |
| **M2-P2** | **PR #256 P2** `stored_equivalent_expr` 与异常诊断 | **PASS** | 16 条候选 **100% 守恒闭合**：`2` 条 `Accepted` 因子 + `5` 条入库 `Rejected` 因子 + `9` 条 `mining-arena rejections`（`promoted_factor_id = null`）`= 16`；`9/9` 条 `arena_rejections` 原因均为纯净 `quality_failed`，**`0` 例 `TooComplex`**、**`0` 例 `stored_equivalent_expr` 回绑异常**、**`0` 例解析/运行崩溃** | 零缺陷 |
| **M3-Gates** | **PR #245 / PR #247** 门槛继承与 `max_turnover` 只紧不松收紧 | **PASS** | 全部 `2/2` 条 `Accepted` 因子（`F#66300`, `F#66304`）100% 通过 5 项硬断言：`neutralize == "sector_size"`、`fee_bps == 15.0`、`start_date..end_date == 2018-01-02..2024-12-31`、`two_sided_turnover <= 0.25`（实测 `0.0546 / 0.0608`，从 `Arena 4` `0.35` 只紧不松收紧生效）、`rank_autocorr_1d >= 0.75`（实测 `0.9972 / 0.9956`）；同时位于 `(0.25, 0.35]` 收紧带内的 `F#66299`（`2sTO = 0.3421`）及超限 `F#66298`（`0.4094`）均被正确拒绝 | 零缺陷 |
| **M3-Guidance** | **PR #245 / PR #247** 软引导服从度与试点产出质量 | **PASS** | **严禁字段 100% 零违规**：`fundamental (fin_*) = 0/16 (0.0%)`、`ownership (is_soe 等) = 0/16 (0.0%)`；首选字段组 `flow_margin \| event` 命中 **`12/16 (75.0%)`**（`flow_margin = 12/16`, `event = 4/16`）；整体产出率 **`12.5% (2/16)`**；`F#66300` 完整遵循波动率残差化软引导，交付 `corr_vol = -0.0868`、`corr_size = +0.2798`、`2sTO = 0.0546`、`margin_bps = +25.34 bps`（net 15bps）的优质合规大中盘资金流因子 | **非阻断调优观察项 #2（非首选漂移与短窗噪声）**：`4/16` 候选漂移至未首选的纯 `intraday` 组（含 `Accepted` 的 `F#66304`，其 `corr_vol = -0.4830` 偏低波拥挤），且 Round 1 的 5 条 `lookback = 10` `event/margin` 候选均因短窗噪声/高换手遭 `quality_failed`——上述两项实证均已直接写入 Step 4 8 路 Wave 1 提示词加固规则 |

- **Wave 2B Stage 2 综合放行判定**：**`PASS`**（PR #256 零泄露水印闭合、`stored_equivalent_expr` 零异常、PR #245/247 `sector_size + fee_bps=15 + 2sTO<=0.25 + ac1d>=0.75` 硬门槛及禁止字段隔离 **100% 验收通过**，附 2 项非阻断观察项；**已完备具备提报林溪与主人批复、正式点火 `v2-M2` Wave 1 8 路满并发的全部条件**）。

---

## 1. Step 1 — `proposal_id = 1`（`job_id = 3078`）完工与硬止损上限核验

### 1.1 完工态与硬止损上限逐项对账

| 核验维度 | 提案上限 / 预期 | 实测终态（`llm-mine show 1` / `mining-arena show 4`） | 判定 |
|---|---|---|---|
| `status` / `job_id` / `job_status` | `approved` / `3078` / `completed` | `approved` / `3078` / **`completed`** | PASS |
| `stop_reason` | 正常停机（非预算熔断 / 非报错） | **`max_rounds`** | PASS |
| 耗时（`started_at` → `finished_at`） | — | `2026-12-27T06:28:26.98Z` → `06:35:30.82Z`（**`423.84s` / `7.06 min`**） | PASS |
| 轮次耗时分解（每轮 8 候选） | — | Round 1（含冷启动）：`279s`；**Round 2 稳态：`144s`（`18.0s/候选`）**；全程均值 `26.49s/候选`、`211.92s/Accepted` | PASS |
| `generated_candidates` | `<= 24` | **`16`**（Round 1 `8` 条 + Round 2 `8` 条） | PASS |
| `rounds_completed` | `<= 2` | **`2`** | PASS |
| 产出分布（`Accepted / Rejected Factor / Arena Rejection`） | 守恒 `== 16` | **`2` / `5` / `9`**（合计 **`16/16`**，产出率 **`12.5%`**） | PASS |
| `max_total_cost` 预算上限与模型 | `<= $5.00 USD` | 上限 `"5.00"`，未触发预算停机（`stop_reason = max_rounds`）；`approved_model_id = 1`（16 条记录均标注 `source_model = "deepseek-flash"`） | CONDITIONAL *(见下)* |
| `Arena 4` 终态计数 | `job_count == 1`, `active_task_count == 0` | `job_count = 1`、`active_task_count = 0`、`is_locked = true`、`accepted = 2`、`rejected = 5` | PASS |

### 1.2 非阻断观察项 #1（`research` 角色 CLI 成本与任务日志可见性）

- 执行 `qsuite llm-mine show 1 --json` 返回的 `job_progress` 包含 `accepted_count`、`generated_candidates`、`rounds_completed`、`job_status`、`stop_reason`、`started_at`、`finished_at`，但**未透出实际花费美元数（`actual_cost`）及输入/输出 token 数**。
- 执行 `qsuite tasks show 3078 --json`、`qsuite tasks logs 3078 --json`、`qsuite tasks events 3078 --json` 均返回 `HTTP 404 {"code":"not_found","message":"task was not found"}`；`qsuite tasks list --kind mining --json` 返回空列表（`total = 0`），表明当前 `tasks` 端点在 `research` 角色下仅展示绑定 Study 的任务，不暴露全局 `mining` 任务详情。
- **合规影响评估**：不阻断放行。由 `stop_reason == "max_rounds"`（而非预算止损原因）及 `deepseek-flash` 仅 2 轮 16 候选的调用量可确证远低于 `$5.00 USD` 红线；同时 `mining-arena factors 4` 与 `mining-arena rejections 4` 已完整给出全部 16 条候选的表达式、模型名、拒绝原因与 failure tags。建议平台侧后续在 `llm-mine show` 的 `job_progress` 中直接补充 `total_cost_usd` 与 `total_input_tokens / total_output_tokens`。

---

## 2. Step 2 — PR #256（P1 + P2）运行后水印零泄露精确对账

运行后快照已由只读脚本生成并落盘至 [`docs/experiments/data/wave2b_pr256_postrun_snapshot.json`](./data/wave2b_pr256_postrun_snapshot.json)，经递归检查确证整份 JSON **零 `"eval"` 键**。

### 2.1 全局水印与非 `manual` 因子总数运行前后对账表

| 统计口径（`--market cn_a`） | 运行前基线 (`06:21:07Z`) | 运行后实测 (`06:45:52Z`) | 实测增量 `Δ` | 精确分解与闭环结论 |
|---|---:|---:|---:|---|
| `--kind expr --max-discovery-end-date 2024-12-31 --exclude-source manual` | **`20,547`** | **`20,554`** | **`+7`** | **`=== 7` 条新入 `Arena 4` 合规 `expr` + `0` 条历史超水印复命中 `Accepted`**（**100% 精确闭合**） |
| `all kinds --max-discovery-end-date 2024-12-31 --exclude-source manual` | `20,547` | `20,554` | **`+7`** | 与 `expr` 口径完全一致（并行的 3 条 `linear` 合成 `discovery_end_date = null`，不计入） |
| `--kind expr --exclude-source manual` | **`66,029`** | **`66,036`** | **`+7`** | 全部 7 条新建 `expr` 均来自 `job 3078`（`id ∈ [66298..66305]`） |
| `all kinds --exclude-source manual` | `66,180` | `66,190` | **`+10`** | 精确分解 = `+7`（`job 3078` 新 `expr`）+ `+3`（在途 Backlog #3 `FS#78` 并行生成的 `linear` 合成模型） |
| 全库全来源 `--kind expr` / `all kinds` | `66,145` / `66,296` | `66,152` / `66,306` | `+7` / `+10` | `manual` 因子恒定 `116` 条零变动；`max_factor_id_expr: 66,236 → 66,305` |

### 2.2 新增 `factor_id`（`66297..66306`）逐条归属台账（零交叉干扰证明）

| `factor_id` | `kind` | `source` | `discovery_end_date` | `Arena 4` 状态 | 因子名称 | 来源归属 |
|---:|---|---|---|---|---|---|
| `66297` | `linear` | `combine` | `null` | *(非 Arena 4)* | `v2_bl3_fs78_fund20d_eqrank_s00` | 在途 Backlog #3（`FS#78`，零干扰） |
| `66298` | `expr` | `llm` | **`2024-12-31`** | `rejected` | `main_flow_persistence_10` | **`job 3078` Round 1** |
| `66299` | `expr` | `llm` | **`2024-12-31`** | `rejected` | `intraday_smart_vwap` | **`job 3078` Round 1** |
| **`66300`** | **`expr`** | **`llm`** | **`2024-12-31`** | **`accepted`** | **`net_volume_vol_residual`** | **`job 3078` Round 1** |
| `66301` | `linear` | `combine` | `null` | *(非 Arena 4)* | `v2_bl3_fs78_fund20d_eqrank_pn_ss_lb60_s35` | 在途 Backlog #3（`FS#78`，零干扰） |
| `66302` | `expr` | `llm` | **`2024-12-31`** | `rejected` | `large_trade_imbalance_confirm` | **`job 3078` Round 2** |
| `66303` | `expr` | `llm` | **`2024-12-31`** | `rejected` | `quiet_accumulation_divergence` | **`job 3078` Round 2** |
| **`66304`** | **`expr`** | **`llm`** | **`2024-12-31`** | **`accepted`** | **`intraday_path_quality`** | **`job 3078` Round 2** |
| `66305` | `expr` | `llm` | **`2024-12-31`** | `rejected` | `liquidity_turnover_absorption` | **`job 3078` Round 2** |
| `66306` | `linear` | `combine` | `null` | *(非 Arena 4)* | `v2_bl3_fs78_fund20d_icir_20d_emb21_pn_ss_lb60_s35` | 在途 Backlog #3（`FS#78`，零干扰） |

- **P1 铁律逐条核验结果**：
  1. `Arena 4` 全部 `7` 条因子均为新增因子（`id > 66236`），`7/7` 严格满足 `discovery_end_date == "2024-12-31"` 且 `source == "llm"`；
  2. `Arena 4` 复命中历史旧因子（`id <= 66236`）为 **`0` 条**（`rehit_accepted = 0`, `rehit_rejected = 0`），**`0` 条历史 `> 2024-12-31` 因子被异常收紧**；
  3. 账目闭合等式：`Δ_compliant_expr = 20,554 - 20,547 = +7 === N_new_arena4 (7) + N_rehit_over_watermark_accepted (0)`，**零无法解释的多出条目**。

### 2.3 全部 4 个靶场运行前后对比

| `arena_id` | 靶场名称 | `job_count` (前→后) | `accepted` (前→后) | `rejected` (前→后) | `factor_list` (`expr`, 前→后) | `active_task_count` | 判定 |
|---:|---|---:|---:|---:|---:|---:|---|
| **1** | `legacy_baseline_range` (`..2026-12-04`) | `118 → 118` | `3,378 → 3,378` | `42,548 → 42,548` | `45,926 → 45,926` | `0` | **UNCHANGED PASS** |
| **2** | `A股多因子策略_range` (`..2024-12-14`) | `33 → 33` | `2,076 → 2,076` | `18,469 → 18,469` | `20,545 → 20,545` | `0` | **UNCHANGED PASS** |
| **3** | `A股_2025_01_2025_06` (`..2025-06-30`) | `4 → 4` | `0 → 0` | `186 → 186` | `186 → 186` | `0` | **UNCHANGED PASS** |
| **4** | `cn_a_sector_size_2018_2024` (`..2024-12-31`) | **`0 → 1`** | **`0 → 2`** | **`0 → 5`** | **`0 → 7`** | **`0`** | **EXACT PASS** |

### 2.4 10 个纯 `Arena 1`（`2026-12-04`）元数据哨兵运行后复查（零 `eval` 读取）

全部 10 个哨兵均通过纯元数据检索（`factor list --market cn_a --kind expr --q <name>`，脚本严格剥离且零访问 `eval` 键）复查完毕，**`10/10` 全部完好未收紧**：

| # | `factor_id` | `name` | 基线状态 | 运行前 `discovery_end_date` | 运行后 `discovery_end_date` | `updated_at`（历史未变动） | 判定 |
|---:|---:|---|---|---|---|---|---|
| 1 | `45808` | `raw_extreme_event_quality` | `accepted` | `2026-12-04` | **`2026-12-04`** | `2026-12-13T15:59:18Z` | **INTACT** |
| 2 | `45793` | `close_open_wma_direction` | `accepted` | `2026-12-04` | **`2026-12-04`** | `2026-12-13T15:56:07Z` | **INTACT** |
| 3 | `45756` | `float_turnover_quality_2` | `accepted` | `2026-12-04` | **`2026-12-04`** | `2026-12-13T15:48:42Z` | **INTACT** |
| 4 | `45713` | `close_vwap_reversion_quality` | `accepted` | `2026-12-04` | **`2026-12-04`** | `2026-12-13T15:40:14Z` | **INTACT** |
| 5 | `45706` | `amount_price_elasticity_4` | `accepted` | `2026-12-04` | **`2026-12-04`** | `2026-12-13T15:39:34Z` | **INTACT** |
| 6 | `45926` | `range_cashflow_profit_change` | `rejected` | `2026-12-04` | **`2026-12-04`** | `2026-12-13T16:30:22Z` | **INTACT** |
| 7 | `45925` | `gross_margin_equity_change` | `rejected` | `2026-12-04` | **`2026-12-04`** | `2026-12-13T16:30:21Z` | **INTACT** |
| 8 | `45924` | `relative_gap_cashflow_rank_spread` | `rejected` | `2026-12-04` | **`2026-12-04`** | `2026-12-13T16:29:46Z` | **INTACT** |
| 9 | `45923` | `range_profitability_change_rank` | `rejected` | `2026-12-04` | **`2026-12-04`** | `2026-12-13T16:29:46Z` | **INTACT** |
| 10 | `45922` | `benchmark_gap_profit_change` | `rejected` | `2026-12-04` | **`2026-12-04`** | `2026-12-13T16:29:17Z` | **INTACT** |

### 2.5 P2 核验（`stored_equivalent_expr`、候选守恒与拒绝原因分布）

- **16/16 候选守恒闭环**：
  - Round 1（`06:33:06Z`，8 候选）：`1 Accepted`（`F#66300`）+ `2 Rejected Factors`（`F#66298, F#66299`）+ `5 Arena Rejections`（`cand #4621..4625`）`= 8`；
  - Round 2（`06:35:30Z`，8 候选）：`1 Accepted`（`F#66304`）+ `3 Rejected Factors`（`F#66302, F#66303, F#66305`）+ `4 Arena Rejections`（`cand #4626..4629`）`= 8`；
  - 合计：`2 + 5 + 9 = 16 === generated_candidates`（零丢失、零幽灵条目）。
- **拒绝原因与异常诊断分布（`mining-arena rejections 4` 全部 9 条）**：
  - `reason` 分布：**`quality_failed = 9/9 (100%)`**；
  - `failure_tags` 统计：`weak_rank_ic (9)`、`low_rank_ic_ir (9)`、`low_rank_ic_t_stat (9)`、`poor_monotonicity (9)`、`low_portfolio_ir (9)`、`low_fitness (9)`、`low_turnover_margin (9)`、`unstable_periods (9)`、`single_period_concentration (9)`、`high_turnover (2: cand #4621, #4622)`、`low_rank_autocorr (1: cand #4622)`；
  - **PR #256 P2 关键断言**：`TooComplex = 0`、`stored_equivalent_expr` 回绑报错 `= 0`、`parse_error = 0`、`runtime_error = 0` —— **P2 验收 `PASS`**。

---

## 3. Step 3 — PR #245 / PR #247 门槛与软引导实效核验

### 3.1 `Accepted` 因子门槛硬断言与 `Arena 4` 全部 7 条入库因子全貌指标表

*(全部评测严格限定于 `Arena 4` 样本内区间 `2018-01-02..2024-12-31`，`1,698` 交易日，`all-stock`、`H00300.CSI`、`exec_price = open`、`min_list_days = 60`、`neutralize = sector_size`、`fee_bps = 15.0` 净口径。)*

#### (A) `Accepted` 因子（2 条）硬门槛逐条断言

| `factor_id` | 名称 | `neutralize` (`== sector_size`) | `fee_bps` (`== 15.0`) | `end_date` (`<= 2024-12-31`) | `two_sided_turnover` (`<= 0.25`) | `rank_autocorr_1d` (`>= 0.75`) | 5 项门槛总判定 |
|---:|---|---|---:|---|---:|---:|---|
| **`66300`** | `net_volume_vol_residual` | `sector_size` ✅ | `15.0` ✅ | `2024-12-31` ✅ | **`0.05464`** ✅ | **`0.99718`** ✅ | **5/5 PASS** |
| **`66304`** | `intraday_path_quality` | `sector_size` ✅ | `15.0` ✅ | `2024-12-31` ✅ | **`0.06080`** ✅ | **`0.99563`** ✅ | **5/5 PASS** |

- **只紧不松换手收紧补充实证**：`Arena 4` 底层换手上限为 `0.35`，`proposal #1` 收紧至 `0.25`。实测 `F#66299`（`intraday_smart_vwap`）的 `two_sided_turnover = 0.34212` 恰好落在 **`(0.25, 0.35]`** 收紧带内（且 `rank_autocorr_1d = 0.9099 >= 0.75`、`monotonicity = 0.9`、`rank_ic_5d = 0.0269`），与超 `0.35` 的 `F#66298`（`0.40940`）以及 `cand #4621 / #4622`（均带 `high_turnover` 标签）一并被严格拒绝。

#### (B) `Arena 4` 全部 7 条入库因子（2 `Accepted` + 5 `Rejected`）核心质量指标汇总

| 状态 | `factor_id` | 名称 | `field_groups` | `2sTO` | `ac1d` | `RankIC 5d` (`20d`) | `Top5 5d` (net 15bps) | `Top10 5d` (net 15bps) | `IR` / `Fitness` | `margin_bps` (net 15bps) | `corr_size` | `corr_vol` | `corr_liq` | `MaxDD` |
|---|---:|---|---|---:|---:|---|---:|---:|---|---:|---:|---:|---:|---:|
| **ACCEPTED** | **`66300`** | `net_volume_vol_residual` | `ohlcv`, `industry`, **`flow_margin`** | **`0.0546`** | `0.9972` | `+0.0299` (`+0.0475`) | **`+2.65%`** | `+3.83%` | **`1.071 / 0.552`** | **`+25.34`** | **`+0.2798`** | **`-0.0868`** | **`+0.1147`** | `6.62%` |
| **ACCEPTED** | **`66304`** | `intraday_path_quality` | `industry`, `intraday` | **`0.0608`** | `0.9956` | **`+0.0508`** (`+0.0779`) | **`+8.25%`** | **`+8.17%`** | `0.952 / 0.569` | **`+30.46`** | `+0.1081` | `-0.4830` *(低波偏重)* | `-0.3296` | `7.60%` |
| *rejected* | `66298` | `main_flow_persistence_10` | `ohlcv`, `industry`, `flow_margin` | `0.4094` | `0.8803` | `+0.0123` (`+0.0078`) | `-12.20%` | `-10.90%` | `-6.781 / -3.902` | `-13.68` | `+0.0190` | `-0.0134` | `+0.0578` | `95.27%` |
| *rejected* | `66299` | `intraday_smart_vwap` | `industry`, `intraday` | `0.3421` | `0.9099` | `+0.0269` (`+0.0285`) | `-16.49%` | `-10.57%` | `-2.417 / -1.047` | `-7.77` | `+0.1392` | `-0.0069` | `+0.0850` | `55.50%` |
| *rejected* | `66302` | `large_trade_imbalance_confirm` | `ohlcv`, `industry`, `flow_margin` | `0.2186` | `0.9581` | `+0.0323` (`+0.0386`) | `-3.14%` | `-0.72%` | `-1.447 / -0.638` | `-8.04` | `-0.2440` | `-0.2325` | `-0.3708` | `32.22%` |
| *rejected* | `66303` | `quiet_accumulation_divergence` | `ohlcv`, `industry`, `flow_margin` | `0.1973` | `0.9685` | `+0.0276` (`+0.0326`) | `+1.74%` | `+3.40%` | `0.467 / 0.124` | `+2.94` | `+0.1218` | `+0.0097` | `+0.0913` | `5.57%` |
| *rejected* | `66305` | `liquidity_turnover_absorption` | `industry`, `cap_val`, `intraday` | `0.1573` | `0.9736` | `+0.0163` (`+0.0279`) | `+1.32%` | `-0.00%` | `-1.794 / -1.037` | `-13.77` | `+0.2107` | `-0.2420` | `-0.0799` | `37.56%` |

- **2 条 `Accepted` 因子分布均值**：`2sTO` 均 `0.0577`、`rank_autocorr_1d` 均 `0.9964`、`rank_ic_5d` 均 `+0.0403`、`top5_ann_excess_5d`（net 15bps）均 **`+5.45%`**、`margin_bps`（net 15bps）均 **`+27.90 bps`**、`monotonicity` 均 **`1.000`**。

### 3.2 试点产出率、字段组命中率与对 Wave 1 提示词的反哺洞见

| 统计项 | 全量 16 条候选 | 2 条 `Accepted` 因子 | 实证解读 |
|---|---:|---:|---|
| 产出率（`accepted / generated`） | — | **`12.5%` (`2/16`)** | 每轮 8 条稳定产出 1 条（Round 1 `1/8`, Round 2 `1/8`） |
| 单位 `Accepted` 耗时 | — | **`211.9s`（`3.53 min`）** | 稳态 Round 2 仅 `144s/Accepted` |
| 首选字段组覆盖（`flow_margin \| event`） | **`12/16 (75.0%)`** | `1/2 (50.0%)` | `flow_margin` 命中 `12/16 (75.0%)`，`event` 命中 `4/16 (25.0%)` |
| 禁止组 `fundamental (fin_*)` 命中 | **`0/16 (0.0%)`** | **`0/2 (0.0%)`** | **100% 严格零违规** |
| 禁止空表 `ownership (is_soe 等)` 命中 | **`0/16 (0.0%)`** | **`0/2 (0.0%)`** | **100% 严格零违规** |
| 非首选 `intraday` 漂移命中 | `5/16 (31.3%)` *(4 纯 intraday)* | `1/2 (50.0%)` (`F#66304`) | 非阻断调优观察项 #2：需在非日内主题显式禁止 `id_*` |

**`job 3078` 带来的 4 条关键提示词工程反哺（已全部落地到下方 Wave 1 8 路方案）**：
1. **`F#66300` 验证了“显式波动率残差化 + 长窗平滑”的黄金配方**：`F#66300` 采用 `lookback = 120` 并在表达式内部执行 `sub(cs_zscore(flow_vol_s), mul(cs_zscore(vol), 0.35))`，一次性达成 `corr_vol = -0.0868`（几乎零低波拥挤）、`corr_size = +0.2798`、`corr_liq = +0.1147`、`2sTO = 0.0546`、`margin_bps = +25.34 bps`、`IR = 1.071`。Wave 1 各路均应显式引导模型使用 `lookback ∈ [20, 120]` 与主动波动率残差化，避免重蹈 `F#66304`（`corr_vol = -0.4830`）低波拥挤覆辙。
2. **杜绝短窗 `lookback = 10` 高换手噪声陷阱**：Round 1 的 5 条 `event / margin` 候选（`cand #4621..4625`）及 `F#66298 / F#66299` 均使用 `lookback = 10`，在 `fee_bps = 15.0` 扣费下普遍因换手过高或噪声过大落入 `quality_failed`（其中 `4621 / 4622` 直接触发 `high_turnover`）。
3. **非日内主题必须显式声明禁止 `id_*` 字段**：尽管 `preferred_field_groups` 设为 `["flow_margin", "event"]`，但 `deepseek-flash` 仍有 4/16 候选漂移到纯 `intraday` 字段（含 `F#66304`）。Wave 1 的 6 条非日内通道（①–⑥）须在 `--guidance` 中明确写死 `Strictly exclude intraday fields (id_*)` 以保障跨腿正交纯净度。
4. **稀疏事件字段（`evt_*`）须搭配长衰减/长均值窗**：`cand #4623..4625 / #4628` 将稀疏公告字段做 `fill_nan(evt_*, 0)` 后仅做 `10–20d` 均值导致横截面大片为 0 且单期集中；Wave 1 事件通道（③–④）须明确引导 `40–120d` 平滑、`ts_decay_linear` 及与流动市值/营收规模归一化。

---

## 4. Step 4 — `v2-M2` Wave 1 8 路满并发提案草案（4 大缺口 × 2 互斥正交子方向）

> **⚠️ 严守红线声明**：以下 8 路提案表与 CLI 命令模板**仅作方案草案落盘，本轮绝对未执行任何 `qsuite llm-mine propose` 调用**！待 Stage 2 PR #256 PASS 报给林溪并获主人最终批复后，再一键批量提单并由 Admin 批复绑定线上 `codex_cli`（并发 8）点火运行。

### 4.1 算力、节奏与总预算标定（基于 `job 3078` 实测）

- **单路节拍标定**：`job 3078` 实测每轮批量生成 `8` 条候选，首轮含启动 `279s`、稳态轮次 `144s/轮`（`18.0s/候选`），端到端均速 `26.5s/候选`，产出率 `12.5%`（`2/16`）。
- **8 路满并发目标**：利用线上 `codex_cli` 并发 8 满打满算，单路配置 **`max_candidates = 100`（慢基本面/事件 `90–100`，资金流/日内 `100–120`）**、**`max_rounds = 10`**（按 `8–12 候选/轮` 实测区间，单路将稳定产出 **`80–120` 条候选**，8 路合计 **`640–840` 条候选（封顶上限 `840` 条）**）：
  - **预计单波耗时**：在 8 路并发 + 共享计算 worker 排队因子 `~1.3–1.6x` 下，10 轮预计 **`45–60 分钟`** 全部完工；
  - **预期产出**：按试点保守产出率 `12.5%` 测算，一轮 8 路预计为 `Arena 4` 注入 **`80–105` 条严格合规（`<= 2024-12-31`, `sector_size`, `fee_bps = 15.0`, `2sTO <= 0.15..0.25`）高质量新因子**；
  - **预算硬封顶**：全部提案省略 `--model-id`（由 Admin 审批时统一指定线上 `codex_cli` 模型，订阅套餐内实际现金开销 `$0`），同时为每路配置独立 `--max-total-cost` 美元安全硬上限（单路 `$15.00–$18.00`，**8 路合计硬预算封顶 `$132.00 USD`**），彻底防止误路由计费 API 时的失控开销。

### 4.2 `v2-M2` Wave 1 8 路满并发提案总表（全部绑定 `arena_id = 4` `cn_a_sector_size_2018_2024`）

| 路号 | 对应结构缺口 | 提案 `title` | `prefer_groups` | 核心正交方向（`topic`） | `guidance` 核心硬约束（含严禁字段） | `max_cand` | `max_rounds` | `max_TO` | `max_cost` |
|---:|---|---|---|---|---|---:|---:|---:|---:|
| **#1** | **缺口 1**：非基本面大中盘资金流/两融（补第 3 正交腿） | `v2_m2_w1_flow_elg_persistence` | `flow_margin,ohlcv` | 超大单/大单机构中频资金流持续性与量价背离（纯非基本面） | 仅用 `mf_buy_elg/lg_*`、`mf_main_net_*`、`mf_net_vol` + `cap/amount/volume`；`lookback ∈ [20, 120]`；显式波动率残差化保 `\|corr_vol\| <= 0.25` 与 `corr_size >= +0.20`；**严禁 `fin_*`、`id_*`、`ownership`** | `110` | `10` | `0.25` | `$18.00` |
| **#2** | **缺口 1**：非基本面大中盘资金流/两融（补第 3 正交腿） | `v2_m2_w1_margin_leverage_div` | `flow_margin,cap_valuation` | 融资买入/偿还动量与融券余量杠杆结构背离（大中盘两融标的自然大盘倾向） | 聚焦 `margin_balance/buy/repay`、`short_balance/sell/repay_volume` 相对 `circ_cap/amount` 的 20–120d 变化与净买入占比；主动减波动率暴露保 `\|corr_vol\| <= 0.25`、`corr_size >= +0.25`；**严禁 `fin_*`、`id_*`、`ownership`** | `110` | `10` | `0.22` | `$18.00` |
| **#3** | **缺口 2**：PEAD 业绩预告/快报 + 治理筹码事件（补 `19–20` 核心资产与低波中性） | `v2_m2_w1_pead_forecast_express` | `event,fundamental` | 业绩预告/快报盈余超预期 PEAD 与单季营收/盈利加速度 | 聚焦 `evt_forecast_pchg/net_profit/is_loss`、`evt_express_revenue/net_profit/roe` 结合 `fin_revenue_sq/yoy`、`fin_net_profit_sq/yoy`；稀疏事件采用 `40–120d` 衰减/平滑防零值断层；目标 `corr_size >= +0.25`、近波动率中性；**严禁 `id_*`、`ownership`** | `100` | `10` | `0.18` | `$16.00` |
| **#4** | **缺口 2**：PEAD 业绩预告/快报 + 治理筹码事件（补第 3 腿非基本面筹码） | `v2_m2_w1_event_gov_chip_supply` | `event,cap_valuation` | 股东户数集中度、产业资本增减持/回购与解禁质押治理事件（纯非基本面） | 聚焦 `evt_holder_num/chg`、`evt_holder_net_ratio_60d`、`evt_repurchase_amount_90d`、`evt_float_ratio_30d/90d`、`evt_pledge_ratio` 相对 `cap/circ_cap` 的 40–120d 结构；与基本面腿严格解耦；**严禁 `fin_*`、`id_*`、`ownership`** | `100` | `10` | `0.15` | `$16.00` |
| **#5** | **缺口 3**：大中盘高质量成长/核心资产景气（强化 `19–20` 且稀释低波拥挤） | `v2_m2_w1_fund_fcf_rd_quality` | `fundamental,cap_valuation` | 大中盘自由现金流（OCF-Capex）与研发投入资本化质量成长 | 聚焦 `fin_ocf_ttm/sq`、`fin_capex_ttm`、`fin_rd_exp_ttm`、`fin_money_cap`、`fin_total_assets/equity` 相对 `cap/fin_revenue_ttm`；鼓励高研发/高 FCF 成长核心资产（稀释单纯低波红利拥挤），保 `corr_size >= +0.25`、`\|corr_vol\| <= 0.25`；**严禁 `id_*`、`flow_margin`、`ownership`** | `100` | `10` | `0.15` | `$16.00` |
| **#6** | **缺口 3**：大中盘高质量成长/核心资产景气（强化 `19–20` 且稀释低波拥挤） | `v2_m2_w1_fund_garp_sq_accel` | `fundamental,cap_valuation` | 单季扣非/毛利/ROE 边际加速度与估值-盈利匹配 GARP | 聚焦 `fin_profit_dedt_ttm`、`fin_gross_margin`、`fin_roe/roe_dt/roa`、`fin_net_profit_sq/yoy` 与 `pe_ttm/pb/ps_ttm/dv_ttm` 的边际改善与 GARP 匹配；40–120d 稳健平滑，目标 `corr_size >= +0.25`、`\|corr_vol\| <= 0.25`；**严禁 `id_*`、`flow_margin`、`ownership`** | `100` | `10` | `0.15` | `$16.00` |
| **#7** | **缺口 4**：`23–24` 稳健反低波拥挤大中盘日内微结构 | `v2_m2_w1_id_smart_path_mom` | `intraday,cap_valuation` | 聪明钱 VWAP 溢价与路径效率中频动量（严禁直接惩罚 `id_vol`） | 聚焦 `id_smart_vwap_ratio/q_vwap_ratio`、`id_path_efficiency`、`id_corr_close_vol/ret_vol/lag1`、`id_amihud`；**严禁直接对 `id_vol` 取负构造低波因子**，须显式波动率残差化避免 `-0.48` 低波拥挤（防复现 `F#66304` 陷阱），`lookback ∈ [20, 60]`；**严禁 `fin_*`、`ownership`** | `110` | `10` | `0.25` | `$16.00` |
| **#8** | **缺口 4**：`23–24` 稳健微盘加固大中盘日内微结构 | `v2_m2_w1_id_session_asym_bench` | `intraday,benchmark` | 早尾盘知情交易不对称与相对基准强弱日内结构（大中盘流动性加固） | 聚焦 `id_ret_first30m/last30m`、`id_vol_share_first30m/last30m`、`id_up/down_vol_share`、`id_skew/kurt` 与 `bench_close/open/amount`；显式引入大中盘流动性/市值调节与波动率残差化防 `2023–2024` 微盘踩踏，`lookback ∈ [20, 60]`；**严禁直接负惩罚 `id_vol`、`fin_*`、`ownership`** | `110` | `10` | `0.25` | `$16.00` |
| **合计** | **4 缺口 × 2 正交子方向 = 8 路满并发** | **8 张提案（均绑 `arena = 4`）** | — | 互斥分工覆盖全部 4 大结构缺口，严控跨腿共线性 | 全量 `ownership = 0`、非基本面腿 `fin_* = 0`、非日内腿 `id_* = 0` | **`840`** *(预计实产 `640–840`)* | `10` 轮/路 *(预计 `45–60m`)* | `0.15–0.25` | **`$132.00`** *(订阅套餐实付 `$0`)* |

### 4.3 获批后一键提单 CLI 命令模板（仅供获批后复制执行，本轮未执行）

```bash
# ==============================================================================
# v2-M2 Wave 1 — 8 路满并发提案 CLI 模板（全部绑定 arena_id = 4）
# 注意：以下 8 条命令仅在林溪审核 & 主人批复后由授权人员执行！
# 省略 --model-id，由 Admin 审批时统一绑定线上 codex_cli 模型并发运行。
# ==============================================================================

# [1/8] 缺口 1-A：非基本面超大单/大单机构中频资金流持续性与量价背离
qsuite llm-mine propose --arena 4 \
  --title "v2_m2_w1_flow_elg_persistence" \
  --topic "Non-fundamental large-mid cap extra-large/large order institutional flow persistence and price-flow divergence" \
  --prefer-groups "flow_margin,ohlcv" \
  --guidance "Use 20d-120d lookbacks on mf_buy_elg_amount, mf_sell_elg_amount, mf_buy_lg_amount, mf_sell_lg_amount, mf_main_net_amount, mf_net_amount, mf_net_vol normalized by amount/volume/cap. Actively residualize against 60d return volatility (like sub(cs_zscore(alpha), mul(cs_zscore(vol), 0.35))) to keep |corr_vol| <= 0.25 and corr_size >= +0.20, two-sided turnover <= 0.25. Strictly exclude fundamental (fin_*), intraday (id_*), and unavailable security_ownership fields (is_soe, is_central_soe, is_local_soe, is_private, own_change_days)." \
  --max-candidates 110 --max-rounds 10 --max-turnover 0.25 --max-total-cost 18.00 --json

# [2/8] 缺口 1-B：非基本面融资买入/偿还与融券余量杠杆结构背离
qsuite llm-mine propose --arena 4 \
  --title "v2_m2_w1_margin_leverage_div" \
  --topic "Non-fundamental large-mid cap margin buy/repay momentum and short-balance leverage structure divergence" \
  --prefer-groups "flow_margin,cap_valuation" \
  --guidance "Focus on 20d-120d medium-horizon signals from margin_balance, margin_buy, margin_repay, short_balance, short_volume, short_sell_volume, short_repay_volume scaled by circ_cap/amount (avoid noisy <=10d windows). Explicitly control volatility exposure to keep |corr_vol| <= 0.25, corr_size >= +0.25, two-sided turnover <= 0.22. Strictly exclude fundamental (fin_*), intraday (id_*), and unavailable security_ownership fields." \
  --max-candidates 110 --max-rounds 10 --max-turnover 0.22 --max-total-cost 18.00 --json

# [3/8] 缺口 2-A：PEAD 业绩预告/快报盈余超预期与单季营收/盈利加速度
qsuite llm-mine propose --arena 4 \
  --title "v2_m2_w1_pead_forecast_express" \
  --topic "Large-mid cap PEAD earnings forecast and express surprise combined with single-quarter revenue/profit acceleration" \
  --prefer-groups "event,fundamental" \
  --guidance "Combine evt_forecast_pchg, evt_forecast_net_profit, evt_forecast_is_loss, evt_express_revenue, evt_express_net_profit, evt_express_roe with fin_revenue_sq, fin_net_profit_sq, fin_revenue_yoy, fin_net_profit_yoy. Smooth sparse event fields over 40d-120d (ts_mean/ts_decay_linear) to prevent zero-fill staleness and keep two-sided turnover <= 0.18, corr_size >= +0.25, near vol-neutral (|corr_vol| <= 0.25). Strictly exclude intraday (id_*) and unavailable security_ownership fields." \
  --max-candidates 100 --max-rounds 10 --max-turnover 0.18 --max-total-cost 16.00 --json

# [4/8] 缺口 2-B：纯非基本面股东户数集中度、增减持/回购与解禁质押治理事件
qsuite llm-mine propose --arena 4 \
  --title "v2_m2_w1_event_gov_chip_supply" \
  --topic "Non-fundamental holder-count concentration, insider net trade, repurchase, and float-unlock/pledge governance events" \
  --prefer-groups "event,cap_valuation" \
  --guidance "Build slow 40d-120d governance/supply-demand signals from evt_holder_num, evt_holder_num_chg, evt_holder_net_ratio_60d, evt_repurchase_amount_90d, evt_float_ratio_30d, evt_float_ratio_90d, evt_pledge_ratio normalized by cap/circ_cap. Target low turnover (<= 0.15), corr_size >= +0.20, near vol-neutral (|corr_vol| <= 0.25), orthogonal to fundamental leg. Strictly exclude fundamental (fin_*), intraday (id_*), and unavailable security_ownership fields." \
  --max-candidates 100 --max-rounds 10 --max-turnover 0.15 --max-total-cost 16.00 --json

# [5/8] 缺口 3-A：大中盘自由现金流（OCF-Capex）与研发投入资本化质量成长
qsuite llm-mine propose --arena 4 \
  --title "v2_m2_w1_fund_fcf_rd_quality" \
  --topic "Large-mid cap free cash flow (OCF minus Capex) and R&D capitalization quality growth for core-asset prosperity" \
  --prefer-groups "fundamental,cap_valuation" \
  --guidance "Focus on core-asset quality growth using fin_ocf_ttm, fin_ocf_sq, fin_capex_ttm, fin_rd_exp_ttm, fin_money_cap, fin_revenue_ttm, fin_total_assets, fin_equity relative to cap/circ_cap. Dilute pure low-vol dividend crowding by emphasizing FCF growth and R&D efficiency, targeting corr_size >= +0.25, |corr_vol| <= 0.25, two-sided turnover <= 0.15. Strictly exclude intraday (id_*), flow_margin, and unavailable security_ownership fields." \
  --max-candidates 100 --max-rounds 10 --max-turnover 0.15 --max-total-cost 16.00 --json

# [6/8] 缺口 3-B：单季扣非/毛利/ROE 边际加速度与估值-盈利匹配 GARP
qsuite llm-mine propose --arena 4 \
  --title "v2_m2_w1_fund_garp_sq_accel" \
  --topic "Large-mid cap single-quarter recurring profit, gross margin, and ROE marginal acceleration matched with GARP valuation" \
  --prefer-groups "fundamental,cap_valuation" \
  --guidance "Focus on 40d-120d smoothed quality-growth and GARP matching using fin_profit_dedt_ttm, fin_gross_margin, fin_roe, fin_roe_dt, fin_roa, fin_net_profit_sq, fin_net_profit_yoy with pe_ttm, pb, ps_ttm, dv_ttm. Target strong 2019-2020 core-asset capture with corr_size >= +0.25, |corr_vol| <= 0.25, two-sided turnover <= 0.15. Strictly exclude intraday (id_*), flow_margin, and unavailable security_ownership fields." \
  --max-candidates 100 --max-rounds 10 --max-turnover 0.15 --max-total-cost 16.00 --json

# [7/8] 缺口 4-A：反低波拥挤大中盘聪明钱 VWAP 溢价与路径效率中频动量
qsuite llm-mine propose --arena 4 \
  --title "v2_m2_w1_id_smart_path_mom" \
  --topic "Anti-low-vol-crowding large-mid cap smart-money VWAP premium and intraday path efficiency medium-horizon momentum" \
  --prefer-groups "intraday,cap_valuation" \
  --guidance "Use 20d-60d lookbacks on id_smart_vwap_ratio, id_smart_q_vwap_ratio, id_path_efficiency, id_corr_close_vol, id_corr_ret_vol, id_corr_ret_vol_lag1, id_amihud conditioned on cap/circ_cap liquidity. FORBIDDEN: do NOT directly penalize/negate id_vol to create low-vol factors; explicitly residualize against 60d return volatility to prevent heavy negative corr_vol crowding (keep |corr_vol| <= 0.25, corr_size >= +0.20, two-sided turnover <= 0.25). Strictly exclude fundamental (fin_*) and unavailable security_ownership fields." \
  --max-candidates 110 --max-rounds 10 --max-turnover 0.25 --max-total-cost 16.00 --json

# [8/8] 缺口 4-B：微盘加固早尾盘知情交易不对称与相对基准强弱日内结构
qsuite llm-mine propose --arena 4 \
  --title "v2_m2_w1_id_session_asym_bench" \
  --topic "Microcap-hardened early/late-session informed trading asymmetry and benchmark-relative intraday structure" \
  --prefer-groups "intraday,benchmark" \
  --guidance "Use 20d-60d lookbacks on id_ret_first30m, id_ret_last30m, id_vol_share_first30m, id_vol_share_last30m, id_up_vol_share, id_down_vol_share, id_skew, id_kurt relative to bench_close, bench_open, bench_amount, with explicit large-mid cap liquidity conditioning (cap/circ_cap/amount) for 2023-2024 microcap resilience. FORBIDDEN: do NOT directly penalize/negate id_vol; explicitly residualize against volatility to keep |corr_vol| <= 0.25, corr_size >= +0.20, two-sided turnover <= 0.25. Strictly exclude fundamental (fin_*) and unavailable security_ownership fields." \
  --max-candidates 110 --max-rounds 10 --max-turnover 0.25 --max-total-cost 16.00 --json
```

---

## 5. 一键只读复验命令

```bash
uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
  ruff check --no-cache scripts/verify_wave2b_stage2.py

uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
  python scripts/verify_wave2b_stage2.py \
  --prerun-snapshot docs/experiments/data/wave2b_pr256_prerun_snapshot.json \
  --out scratch/wave2b_stage2_verify.json
```
