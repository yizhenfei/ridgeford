# QSuite Wave 2B Stage 1 必验门禁验收报告（Alpha 侧：PR #256 运行前水印基线快照 + Arena 4 唯一极小试点提案）

- **验收日期**：2026-12-27
- **服务端基线**：`qsuite 0.1.0`，`build_id = 28244b345277-linux-x86_64`，`protocol_version = 50`（含 PR #256：P1+P2 仅 `Accepted` 收紧全局 `discovery_end_date` + `stored_equivalent_expr` 修复；PR #247 提案参数边界与 RBAC 门禁）
- **本机 CLI 基线**：`~/.local/bin/qsuite`（`qsuite 0.1.0 (28244b345277-macos-aarch64)`，无 PATH 遮蔽）
- **认证角色**：`{"authenticated": true, "enabled": true, "role": "research", "username": "agent-research-mac", "via_token": true}`
- **审批前成本与隔离护栏**：
  - 全程处于 Admin 审批前阶段，**$0 LLM 花销**、`Arena 4` `job_count = 0`、`active_task_count = 0`；
  - 仅向永久正式靶场 **`arena_id = 4`（`cn_a_sector_size_2018_2024`）** 提交 **唯一 1 张极小试点提案（`proposal_id = 1`）**；
  - 对 `Study 22 / 23 / 24 / 25` 零写入，未调用 `study seed` / `factor eval` / `combine run` / `factor-set create`，未干扰在途 Backlog #3 任务，`.qsuite.toml` 零修改；
  - 严格盲态隔离：对超水印靶场（`Arena 1` / `Arena 3`）**零读取任何 `eval` 绩效指标**，快照 JSON 仅采集 `total` 计数与纯元数据字段（已自动校验整份 JSON 零 `"eval"` 键）。
- **可复现校验脚本**：[`scripts/verify_wave2b_stage1.py`](../../scripts/verify_wave2b_stage1.py)（只读复核 `S1 / S2 / S3 / S4` 全部返回 `true`，通过 TI600 `ruff check --no-cache`）
- **运行前水印快照**：[`docs/experiments/data/wave2b_pr256_prerun_snapshot.json`](./data/wave2b_pr256_prerun_snapshot.json)

---

## 0. Wave 2B Stage 1 逐项计分总表

| 阶段步骤 | 验收项 | 最终结论 | 核心实证结果 | 备注 / 非阻断观察项 |
|---|---|---|---|---|
| **Step 1 (S1)** | Pre-Flight 版本、协议、`field_groups` 与 `Arena 4` 核验 | **PASS** | `which qsuite == ~/.local/bin/qsuite`；CLI `28244b345277-macos-aarch64`、服务端 `28244b345277-linux-x86_64`、`protocol_version = 50`、`role = "research"`；`cn_a` 规范字段组含 `flow_margin`（15 字段）与 `event`（13 字段）；`Arena 4` 全部 16 项配置字段精确匹配且 `job_count = 0`、`accepted/rejected = 0/0`、`is_locked = false` | 零缺陷 |
| **Step 2 (S2)** | PR #256 运行前水印基线快照落盘与盲态隔离校验 | **PASS** | 快照落盘至 `docs/experiments/data/wave2b_pr256_prerun_snapshot.json`：`<= 2024-12-31` 非 `manual` 共 **`20,547`**（`expr` 同为 **`20,547`**）；全库非 `manual` 共 **`66,180`**（`expr` 为 **`66,029`**）；4 个靶场计数与 `max_factor_id = 66,296`（`expr = 66,236`）全部精准入库；已保存 10 个纯 `Arena 1` 哨兵因子（5 `accepted` + 5 `rejected`，全部 `discovery_end_date = 2026-12-04`），整份快照零 `"eval"` 字段 | 零缺陷 |
| **Step 3 (S3)** | PR #247 负向参数校验（0 建单） | **PASS** | 初始 `llm-mine list` 为 `[]`；4 项非法提单（`--arena 999999` → HTTP `404 not_found`；`--max-candidates 0` → HTTP `400 invalid_request`；`--max-turnover 0` → HTTP `400 invalid_request`；`--max-total-cost=-1` → CLI `exit 2 invalid_argument`）全部严格拒绝；调用后 `llm-mine list` 仍严格为 `[]` | **非阻断观察项 #1**：`--arena 999999` 虽正确返回 HTTP `404 not_found`，但文案为 `"factor was not found"` 而非 `"mining arena was not found"` |
| **Step 4 (S4)** | `Arena 4` 唯一极小试点提案提交、`pending` 落库与 `research` 自批 `403` RBAC 复核 | **PASS** | 一次性精准提交唯一提案 **`proposal_id = 1`**（`v2_m2_pilot_pr256_accept_largecap_flow_event`），`llm-mine list` 仅有此 1 单，全部配置与预算上限（`max_candidates=24`, `max_rounds=2`, `max_two_sided_turnover=0.25`, `max_total_cost="5.00"`, `requested_model_id=null`）100% 落库；执行 `qsuite llm-mine approve 1 --json` 严格返回 **`HTTP 403 forbidden_role`**；复查 `show 1` 状态保持 `"pending"`、`job_id = null`、`task_id = null`，`Arena 4` 保持 `job_count = 0` | **非阻断观察项 #2**：服务端待审批状态字面枚举值为 `"pending"`（语义即 `pending_approval`，伴随 `reviewed_at = null`, `job_id = null`, `task_id = null`），后续 Stage 2 脚本按 `"pending"` 断言即可 |

- **Wave 2B Stage 1 综合判定**：**`PASS`**（4/4 门禁全绿，零执行、$0 LLM 花销，已完备具备主人 Admin 审批进入 Stage 2 实跑的条件）。

---

## 1. Step 1 — Pre-Flight 版本、协议与 `Arena 4` 核验

### 1.1 客户端、服务端与鉴权基线

```text
which qsuite:              ~/.local/bin/qsuite
qsuite --version:          qsuite 0.1.0 (28244b345277-macos-aarch64)
~/.local/bin/qsuite:       qsuite 0.1.0 (28244b345277-macos-aarch64)
auth whoami:               {"authenticated":true,"enabled":true,"role":"research","username":"agent-research-mac","via_token":true}
server build_id:           28244b345277-linux-x86_64
protocol_version:          50
cn_a field_groups (9 组):  benchmark(3), cap_valuation(12), etf(1), event(13), flow_margin(15), fundamental(21), intraday(16), ohlcv(14), ownership(5)
```

- `flow_margin`（15 字段，含 `margin_balance`, `margin_buy`, `margin_repay`, `short_balance`, `mf_buy_elg_amount` 等）与 `event`（13 字段，含 `evt_forecast_*`, `evt_express_*`, `evt_float_ratio_*` 等）在 `capabilities --json` 中完全拼写一致。

### 1.2 永久正式靶场 `Arena 4`（`cn_a_sector_size_2018_2024`）精确核验

| 字段 | 预期值 | 实测值（`mining-arena show 4 --json`） | 判定 |
|---|---|---|---|
| `arena.id` / `arena.name` | `4` / `cn_a_sector_size_2018_2024` | `4` / `cn_a_sector_size_2018_2024` | PASS |
| `arena.market` / `arena.universe` / `arena.benchmark` | `cn_a` / `all-stock` / `H00300.CSI` | `cn_a` / `all-stock` / `H00300.CSI` | PASS |
| `arena.fee_bps` / `arena.neutralize` / `arena.exec_price` | `15.0` / `sector_size` / `open` | `15.0` / `sector_size` / `open` | PASS |
| `arena.start_date` ~ `arena.end_date` | `2018-01-02` ~ `2024-12-31` | `2018-01-02` ~ `2024-12-31` | PASS |
| `arena.min_list_days` | `60` | `60` | PASS |
| `arena.max_two_sided_turnover` / `arena.min_rank_autocorr_1d` / `arena.min_margin_bps` | `0.35` / `0.75` / `null` | `0.35` / `0.75` / `null` | PASS |
| `arena.status` / `is_locked` | `active` / `false` | `active` / `false` | PASS |
| `job_count` / `active_task_count` / `gp_run_count` / `gru_run_count` | `0` / `0` / `0` / `0` | `0` / `0` / `0` / `0` | PASS |
| `accepted_factor_count` / `rejected_factor_count` | `0` / `0` | `0` / `0` | PASS |

---

## 2. Step 2 — PR #256 运行前水印基线快照（精确数字表）

快照采集时间：`2026-12-27T06:21:07Z`，完整持久化文件见 [`docs/experiments/data/wave2b_pr256_prerun_snapshot.json`](./data/wave2b_pr256_prerun_snapshot.json)。

### 2.1 全局水印与非 `manual` 因子总数基线

| 统计口径（`--market cn_a`） | 全部 `kind` (`total`) | 仅 `--kind expr` (`total`) | 差值说明 |
|---|---:|---:|---|
| `--max-discovery-end-date 2024-12-31 --exclude-source manual` | **`20,547`** | **`20,547`** | Stage 2 核心防收紧对比基线（`Arena 2` 20,545 个 + 2 个其他非 manual 低水印因子） |
| `--exclude-source manual`（全库非 `manual`） | **`66,180`** | **`66,029`** | 差值 `151` 为 `linear/lgbm/gru` 合成模型（不含 `expr`） |
| 全库全来源（含 `manual`） | **`66,296`** | **`66,145`** | 差值 `116` 为 `manual` 因子（全为 `expr`） |

- **ID 高水位**：
  - 全库最大 `factor_id`（`max_factor_id_all`）：**`66,296`**（`v2_bl3_fs73_icir_10d_emb11_pn_ss_lb60_s50`，`kind = linear`, `source = combine`，为在途 Backlog #3 任务产出）
  - 全库最大 `expr` `factor_id`（`max_factor_id_expr`）：**`66,236`**（`rf_flow_elg_rev_cap_20d`，`kind = expr`, `source = manual`, `discovery_end_date = 2024-12-31`）
  - **Stage 2 对照说明**：Stage 2 应重点比对 `--kind expr` 口径的增量（不受并行 `linear` 合成影响）：若 Arena 4 试点新产生 `N_new` 个新 `expr` 因子且复命中历史 `Arena 1` 因子中有 `N_rehit_acc` 个被 `Accepted`、`N_rehit_rej` 个被 `Rejected`，则 PR #256 生效要求：
    - `cn_a_le_2024_12_31_exclude_manual_expr` 增量严格等于 `N_new + N_rehit_acc`（被 `Rejected` 的历史 `Arena 1` 复命中因子**绝不得**拉低全局 `discovery_end_date`）；
    - 未被 `Accepted` 的全部 `Arena 1` 因子（含下方 10 个哨兵样本）`discovery_end_date` 严格保持 `"2026-12-04"` 不变。

### 2.2 全部 4 个靶场运行前基线

| `arena_id` | 靶场名称 | 日期区间 | `fee_bps` / 中性化 | `job_count` | `gp_run` | `accepted_count` | `rejected_count` | 因子 `total` (`all` / `expr`) |
|---:|---|---|---|---:|---:|---:|---:|---:|
| **1** | `legacy_baseline_range` | `2020-01-02..2026-12-04` | `0.0` / `sector` | `118` | `0` | **`3,378`** | **`42,548`** | **`45,926`** / `45,926` |
| **2** | `A股多因子策略_range` | `2020-12-15..2024-12-14` | `0.0` / `sector` | `33` | `10` | **`2,076`** | **`18,469`** | **`20,545`** / `20,545` |
| **3** | `A股_2025_01_2025_06` | `2025-01-01..2025-06-30` | `0.0` / `sector` | `4` | `0` | **`0`** | **`186`** | **`186`** / `186` |
| **4** | `cn_a_sector_size_2018_2024` | `2018-01-02..2024-12-31` | `15.0` / `sector_size` | **`0`** | **`0`** | **`0`** | **`0`** | **`0`** / `0` |

### 2.3 10 个纯 `Arena 1` 水印防收紧哨兵样本（纯元数据，零 `eval` 读取）

全部样本均满足 `arena_ids == [1]`、`discovery_end_date == "2026-12-04" > "2024-12-31"`、`kind == "expr"`、`source == "llm"`（5 `accepted` + 5 `rejected`）：

| # | `factor_id` | `name` | `status` | `discovery_end_date` | `arena_ids` | `field_groups` |
|---:|---:|---|---|---|---|---|
| 1 | `45808` | `raw_extreme_event_quality` | `accepted` | `2026-12-04` | `[1]` | `ohlcv`, `industry`, `fundamental` |
| 2 | `45793` | `close_open_wma_direction` | `accepted` | `2026-12-04` | `[1]` | `ohlcv`, `industry`, `fundamental` |
| 3 | `45756` | `float_turnover_quality_2` | `accepted` | `2026-12-04` | `[1]` | `industry`, `cap_valuation`, `fundamental` |
| 4 | `45713` | `close_vwap_reversion_quality` | `accepted` | `2026-12-04` | `[1]` | `ohlcv`, `industry`, `fundamental` |
| 5 | `45706` | `amount_price_elasticity_4` | `accepted` | `2026-12-04` | `[1]` | `ohlcv`, `industry` |
| 6 | `45926` | `range_cashflow_profit_change` | `rejected` | `2026-12-04` | `[1]` | `ohlcv`, `industry`, `fundamental` |
| 7 | `45925` | `gross_margin_equity_change` | `rejected` | `2026-12-04` | `[1]` | `industry`, `fundamental` |
| 8 | `45924` | `relative_gap_cashflow_rank_spread` | `rejected` | `2026-12-04` | `[1]` | `ohlcv`, `benchmark`, `industry`, `fundamental` |
| 9 | `45923` | `range_profitability_change_rank` | `rejected` | `2026-12-04` | `[1]` | `ohlcv`, `industry`, `fundamental` |
| 10 | `45922` | `benchmark_gap_profit_change` | `rejected` | `2026-12-04` | `[1]` | `ohlcv`, `benchmark`, `industry`, `fundamental` |

---

## 3. Step 3 — PR #247 负向参数校验（0 建单）

- **测试前 `qsuite llm-mine list --json`**：`[]`
- **负向用例实测结果**：

| 用例 | 非法参数 | 退出码 | HTTP 状态 / 错误码 | 服务端 / CLI 返回消息 | 判定 |
|---|---|---:|---|---|---|
| N1 | `--arena 999999` | `1` | `404` / `not_found` | `factor was not found` *(观察项 #1：仍严格 404 拦截，文案待优化为 mining arena)* | PASS |
| N2 | `--arena 4 --max-candidates 0` | `1` | `400` / `invalid_request` | `max_candidates must be in 1..=1000` | PASS |
| N3 | `--arena 4 --max-turnover 0` | `1` | `400` / `invalid_request` | `max_two_sided_turnover must be finite in (0.0, 2.0]` | PASS |
| N4 *(补充)* | `--arena 4 --max-total-cost=-1` | `2` | CLI `invalid_argument` | `invalid positive decimal value '-1' (expected plain digits like 5 or 5.00)` | PASS |

- **测试后 `qsuite llm-mine list --json`**：`[]`（**严格 0 建单**）。
- **CLI 参数序列化核验**：本地离线 `--url` 抓包确认 `--prefer-groups flow_margin,event` 与重复参数 `--prefer-groups flow_margin --prefer-groups event` 均等价序列化为 `"preferred_field_groups": ["flow_margin", "event"]`，`--max-total-cost 5.00` 序列化为 `"max_total_cost": "5.00"`（USD 成本上限）。

---

## 4. Step 4 — `Arena 4` 唯一极小试点提案提交与 `403` RBAC 复核

### 4.1 唯一提交命令与精确配置

- **提案 ID**：**`proposal_id = 1`**（全库唯一）
- **提交时间**：`2026-12-27T06:22:36.263685641Z`
- **预算与约束配置**：
  - `mining_arena_id`: **`4`**（`cn_a_sector_size_2018_2024`，`fee_bps = 15.0`, `neutralize = sector_size`, `2018-01-02..2024-12-31`）
  - `preferred_field_groups`: **`["flow_margin", "event"]`**
  - `max_candidates`: **`24`**
  - `max_rounds`: **`2`**
  - `max_two_sided_turnover`: **`0.25`**
  - `max_total_cost`: **`"5.00"`**（USD 保守上限，按 CLI 规范小数格式设定）
  - `requested_model_id`: **`null`**（未指定 `--model-id`，使用平台默认模型）
  - `max_ast_nodes` / `max_ast_depth` / `max_total_output_tokens`: 均为 `null`（使用平台默认）

### 4.2 完整落库 JSON（`qsuite llm-mine show 1 --json`）

```json
{
  "approved_model_id": null,
  "created_at": "2026-12-27T06:22:36.263685641Z",
  "guidance_notes": "Target low-turnover (5d-20d holding, two-sided turnover <= 0.25), sector_size neutralized, large-mid cap friendly (high corr_size >= +0.32), near volatility-neutral alpha signals (avoid heavy negative corr_vol low-vol crowding). Strictly exclude fundamental fields (fin_*) and unavailable security_ownership fields (is_soe, is_central_soe, is_local_soe, is_private, own_change_days).",
  "id": 1,
  "job_id": null,
  "max_ast_depth": null,
  "max_ast_nodes": null,
  "max_candidates": 24,
  "max_rounds": 2,
  "max_total_cost": "5.00",
  "max_total_output_tokens": null,
  "max_two_sided_turnover": 0.25,
  "mining_arena_id": 4,
  "mining_arena_name": "cn_a_sector_size_2018_2024",
  "preferred_field_groups": [
    "flow_margin",
    "event"
  ],
  "requested_model_id": null,
  "review_note": null,
  "reviewed_at": null,
  "reviewer_subject": null,
  "status": "pending",
  "submitted_by_subject": "agent-research-mac",
  "task_id": null,
  "title": "v2_m2_pilot_pr256_accept_largecap_flow_event",
  "topic": "Large-mid cap institutional flow, margin balance momentum, and corporate event signals (non-fundamental, vol-neutral)",
  "updated_at": "2026-12-27T06:22:36.263685641Z"
}
```

### 4.3 `research` 自批 `403` RBAC 拦截实证

1. 提交后立即核查 `qsuite llm-mine list --json`：列表长度严格为 **`1`**，仅含 `id = 1`。
2. 执行 `qsuite llm-mine approve 1 --json`：
   - **退出码**：`1`
   - **响应体**：
     ```json
     {"error":{"code":"forbidden_role","message":"role 'research' is not permitted for this operation","status":403}}
     ```
   - 严格命中 **`HTTP 403` `forbidden_role`**。
3. 再次执行 `qsuite llm-mine show 1 --json` 与 `qsuite mining-arena show 4 --json`：
   - `proposal #1` 仍严格保持 `status = "pending"`、`job_id = null`、`task_id = null`、`reviewed_at = null`、`reviewer_subject = null`；
   - `Arena 4` 仍严格保持 `job_count = 0`、`active_task_count = 0`、`accepted_factor_count = 0`、`rejected_factor_count = 0`。

---

## 5. 进入 Stage 2 前置交接（等待主人 Admin 审批）

- 提案 **`proposal_id = 1`**（`v2_m2_pilot_pr256_accept_largecap_flow_event`）现已就绪并处于待审批态（`status = "pending"`），$0 花销、零自动执行。
- 待主人以 Admin 身份在控制台或 CLI 审批启动 `proposal_id = 1` 并完成挖掘运行后，Stage 2 可直接对照 [`docs/experiments/data/wave2b_pr256_prerun_snapshot.json`](./data/wave2b_pr256_prerun_snapshot.json) 执行 100% 精确的 PR #256 零泄露水印验收与 `stored_equivalent_expr` 校验。
