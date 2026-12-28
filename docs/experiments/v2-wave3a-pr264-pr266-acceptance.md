# QSuite Wave 3A（PR #264 + PR #266，`34767852d2f4`）平台必验门禁独立实测验收报告

- **验收日期**：2026-12-27
- **服务端基线**：`qsuite 0.1.0`，`build_id = 34767852d2f4-linux-x86_64`，`protocol_version = 50`（含 PR #264 必填模型/参数前置校验 + PR #266 免审批直通与 `tasks` 观测停止链路，`jobs v24`）
- **本机 CLI 基线**：`~/.local/bin/qsuite`（`qsuite 0.1.0 (34767852d2f4-macos-aarch64)`，`which -a qsuite` 唯一命中、零 PATH 遮蔽）
- **认证角色**：`{"authenticated": true, "enabled": true, "role": "research", "username": "agent-research-mac", "via_token": true}`
- **综合判定**：**`CONDITIONAL PASS`**（G1 / G2 / G3 / G5 共 4 项双维度全绿 **PASS**；G4 在安全隐私维度 100% 达成——全部 `6/6` 需审批 `model_id = 1` 历史任务严格 `404` 隔离且零泄露，但在功能规格字面口径上发现 **`proposal 26 / task 3197`** 返回脱敏 `HTTP 200` 而非 `404`，已定位完整根因并待 PM/平台确认最终语义，见 §4 与 §6）
- **并行护栏与盲态合规**：
  - 全程仅创建授权范围内的 `2` 张验证提案：**G2 `proposal_id = 50`**（`model_id = 1`，验完 `403` 后立即 `cancelled`，`$0` 花销）与 **G3 `proposal_id = 51` / `job_id = 3331`**（`model_id = 20`，提交后 `0.144s` 秒级 `tasks cancel`，`0.821s` 终态 `cancelled`，**`generated_candidates = 0`** 零候选零污染 `Arena 4`）；
  - 在途 Wave 4（`proposal 42..49` / `job 3323..3330`）前后 `8/8` 全程 `running → running`、`Arena 4` `active_task_count = 8`，100% 零干扰；
  - 对 `Study 22 / 23 / 24 / 25` 零写入，`.qsuite.toml` 及 2 份历史验收文档零修改；
  - 严格盲态隔离：对 `Arena 1 / 3` 零读取任何 `eval` 绩效指标；验收快照经递归校验 **`0` 个 `"eval"` 键、`0` 凭据泄露、`0` 计费私密字段泄露**。
- **验收脚本与单测**：[`scripts/accept_qsuite_pr266_scaffold.py`](../../scripts/accept_qsuite_pr266_scaffold.py)、[`tests/test_arena5_and_pr266_scaffold.py`](../../tests/test_arena5_and_pr266_scaffold.py)
- **脱敏验收快照**：[`docs/experiments/data/wave3a_pr264_pr266_live_snapshot.json`](./data/wave3a_pr264_pr266_live_snapshot.json)

---

## 0. G1..G5 双维度验收计分总表

| 门禁 | 验收主题 | ① 功能规格满足度 | ② 安全 / 数值准确性 | 综合结论 | 原始命令与核心实证摘要 |
|---|---|---|---|---|---|
| **G1** | Pre-Flight 与 `models` / `capabilities` 契约脱敏 | **PASS** *(含 1 项低摩擦 CLI 命名差异)* | **PASS** | **PASS** | CLI `34767852d2f4-macos-aarch64`、服务端 `34767852d2f4-linux-x86_64`、`protocol_version = 50`、`which -a qsuite` 唯一命中；`llm-mine models` 共 **`30`** 模型、`id = 20..28`（`codex` 9 模型）全部 `requires_approval = false`、其余 `21` 模型全部 `true`；与 `capabilities.llm_mining.models` 逐字段 100% 全等；全量扫描 `0` 凭据/`0` `eval` |
| **G2** | PR #264 `propose` 必填模型、参数校验与 `403` / 取消（`$0`） | **PASS** | **PASS** | **PASS** | 缺 `--model-id` → CLI `rc=2 invalid_argument`；`model_id=20` 传 `--temperature 0.5` → `HTTP 400`；非法 `--reasoning-effort ultra_invalid` → `HTTP 400`；3 项负向测试严格 `0` 建单（`49 → 49`）。`model_id=1` 提单 **`proposal_id = 50`** 落库 `pending`、`job_id = null`、`batch_size = 4`；`approve 50` 严格返回 `HTTP 403 forbidden_role` 且状态不变；立即 `cancel 50` 终态 `cancelled`、`$0` 花销 |
| **G3** | PR #266 免审批直通、`tasks` 观测脱敏与秒级停止 | **PASS** | **PASS** | **PASS** | `model_id=20` 极小冒烟 **`proposal_id = 51` / `job_id = 3331`** 耗时 `0.042s` 单事务直通：`status = "approved"`、`review_note = "auto-approved"`、`reviewer_subject = "auto"`、`approved_model_id = 20`；并发 `tasks list / show / events`（及 `logs`）全部 `HTTP 200` 且全量扫描 `0` 凭据/`0` 计费私密/`0` `eval`；`t = 0.144s` 执行 `tasks cancel 3331`，经 `running → cancelling → cancelled`（`t = 0.821s`）收口，**`generated_candidates = 0`**、`rounds_completed = 0`、`stop_reason = "user_stopped"`；Wave 4 `42..49` `8/8` 零干扰 |
| **G4** | 需审批历史任务安全隔离 | **CONDITIONAL PASS** *(口径分歧：`3197` 返回 `200`)* | **PASS** *(`requires_approval=true` 6/6 严格 `404`，`3197` 零泄露)* | **CONDITIONAL PASS** | 全部 `6/6` `requires_approval = true` 历史任务（`3078` = `proposal 1` 及 `3106..3110` = `proposal 5..9`，均为 `model_id = 1` DeepSeek）在 `tasks show / events`（及 `logs 3078`）均严格返回 **`HTTP 404 not_found`** 且不在 `tasks list` 中。但 **`3197`（`proposal 26`）** 实测返回脱敏 **`HTTP 200`** 并出现在 `tasks list --kind mining` 中——根因系 `proposal 26` 使用 `approved_model_id = 20`（Codex，`requires_approval = false`）且提交者为本角色 `agent-research-mac`，服务端 `jobs v24` 按**模型免审批策略 + 提交者归属**而非**是否 `auto-approved`** 判定可见性 |
| **G5** | PR #256 全局水印零回归 | **PASS** | **PASS** | **PASS** | 纯元数据复查基线快照 `wave2b_pr256_prerun_snapshot.json` 全部 **`10/10`** 个 `Arena 1` 哨兵因子（`45808, 45793, 45756, 45713, 45706, 45926, 45925, 45924, 45923, 45922`，零 `eval` 读取），`10/10` `discovery_end_date == "2026-12-04"` 100% 完好无损 |

---

## 1. G1 — Pre-Flight 与 `models` / `capabilities` 契约脱敏核验（PASS）

### 1.1 双端版本、协议与 PATH 核验

```text
which -a qsuite:       ~/.local/bin/qsuite（仅 1 条命中，零 PATH 遮蔽）
qsuite --version:      qsuite 0.1.0 (34767852d2f4-macos-aarch64)
qsuite version --json: {"build_id":"34767852d2f4-macos-aarch64","short_sha":"34767852d2f4","target":"macos-aarch64","version":"0.1.0"}
capabilities --json:   build_id="34767852d2f4-linux-x86_64", server_version="0.1.0", protocol_version=50, auth={"role":"research","subject":"agent-research-mac"}
auth whoami --json:    {"authenticated":true,"enabled":true,"role":"research","username":"agent-research-mac","via_token":true}
```

- **CLI 观察项（低摩擦）**：本机 `34767852d2f4` CLI 未实现 `qsuite status` 子命令（返回 `rc = 2`, `unrecognized subcommand 'status'`），`version --json` 与 `capabilities --json` 中亦无 `path_shadow_warning` 字段；已通过 `which -a qsuite` + `qsuite version --json` + `qsuite capabilities --json` 完整闭合双端 `34767852d2f4` 对齐与零 PATH 遮蔽核验。

### 1.2 `llm-mine models` 与 `capabilities.llm_mining.models` 契约及脱敏核验

- 模型总数：**`30`** 个（`id` 覆盖 `1, 2, 4..31`，全部具备显式布尔值 `requires_approval`）；
- **免审批模型（`requires_approval == false`）**：精准 **`9`** 个，严格等于 `id = 20..28`，且 `provider_id` 全部为 `"codex"`（`provider_name = "OpenAI Codex"`，`supports_temperature = false`）；
- **需审批模型（`requires_approval == true`）**：精准 **`21`** 个，覆盖 DeepSeek 官方（`1, 2`）、Kimi 官方（`9, 10`）、MiniMax 官方（`7`）、智谱官方（`8`）、火山方舟（`29, 30`）与 OpenRouter（`4, 5, 6, 11..19, 31`）；
- **双源逐字段等价性**：`qsuite llm-mine models --json` 与 `capabilities.llm_mining.models` 执行全量深比较 `models == capabilities["llm_mining"]["models"]` 返回 **`True`**（`30/30` 零字段差异）；
- **脱敏与盲态递归扫描**：对两份全量 JSON 递归扫描，结果 **`0` 凭据/API Key/Token/Bearer 泄露、`0` 计费私密字段、`0` `"eval"` 键**。

---

## 2. G2 — PR #264 `propose` 必填模型与前置参数校验（PASS，`$0` 花销）

### 2.1 三项负向参数拦截（严格 0 建单）

测试前 `qsuite llm-mine list --json` 提案总数为 **`49`**（`max_id = 49`）。

| 用例 | 实测命令核心参数 | 退出码 | HTTP / 错误码 | 返回信息摘要 | 判定 |
|---|---|---:|---|---|---|
| **G2.1** | 缺 `--model-id`（`--arena 4 --topic ...`） | `2` | CLI `invalid_argument` | `the following required arguments were not provided: --model-id <MODEL_ID>` | **PASS** |
| **G2.2** | `--model-id 20 --temperature 0.5` | `1` | `400` / `invalid_request` | `model GPT-6.3 Astra does not support custom temperature` | **PASS** |
| **G2.3** | `--model-id 20 --reasoning-effort ultra_invalid` | `1` | `400` / `invalid_request` | `unsupported reasoning_effort "ultra_invalid" for model GPT-6.3 Astra` | **PASS** |

- 3 项负向测试执行完毕后复查 `qsuite llm-mine list --json`：提案总数仍严格为 **`49`**，新增提案 ID 集合为 **`[]`**（严格 0 建单）。

### 2.2 需审批模型 `model_id = 1` 提单 → `403` → 立即取消

- **验证提案 ID**：**`proposal_id = 50`**（`title = "v2_wave3a_pr264_pending_check_20261227"`）
- **落库参数复查（`qsuite llm-mine show 50 --json`）**：
  - `status = "pending"`、`job_id = null`、`task_id = null`、`reviewed_at = null`、`reviewer_subject = null`
  - `requested_model_id = 1`、`approved_model_id = null`、`batch_size = 4`、`max_rounds = 1`、`max_candidates = 4`、`max_total_cost = "1.00"`、`preferred_field_groups = ["cap_valuation", "ohlcv"]`
- **RBAC 自批拦截（`qsuite llm-mine approve 50 --json`）**：
  - 退出码 `1`，严格返回 `{"error":{"code":"forbidden_role","message":"role 'research' is not permitted for this operation","status":403}}`；
  - 复查 `show 50` 状态仍严格保持 `pending`、`job_id = null`。
- **立即止损取消（`qsuite llm-mine cancel 50 --json`）**：
  - 退出码 `0`，复查 `show 50` 终态 **`status = "cancelled"`**、`job_id = null`、**`$0` 花销**。

---

## 3. G3 — PR #266 免审批直通与 `tasks` 观测/停止链路（PASS，零污染 Wave 4）

### 3.1 极小冒烟提单与单事务直通核验

- **冒烟提案与任务 ID**：**`proposal_id = 51`** / **`job_id = 3331`**（`task_id = "3331"`，`title = "v2_wave3a_pr266_smoke_20261227"`）
- **请求参数**：`--arena 4 --model-id 20 --prefer-groups "cap_valuation,ohlcv" --max-rounds 1 --max-candidates 4 --max-total-cost 1.00 --reasoning-effort low --batch-size 4 --json`
- **单事务直通返回（耗时 `0.042s`）**：
  - `status == "approved"`
  - `review_note == "auto-approved"`
  - `reviewer_subject == "auto"`
  - `requested_model_id == 20`、`approved_model_id == 20`
  - `batch_size == 4`、`reasoning_effort == "low"`
  - `job_id == 3331`、`task_id == "3331"`

### 3.2 `tasks list / show / events / logs` 可观测性与全量脱敏核验

在提交后 `t = 0.042s..0.144s` 并发执行观测命令，随后于 `t = 0.144s` 立即触发 `tasks cancel 3331`：

| 命令 | 退出码 / HTTP | 核心观察结果 | 脱敏递归扫描 |
|---|---|---|---|
| `qsuite tasks list --kind mining --limit 100 --json` | `0` / `200` | `total = 33`，包含 `task_id = 3331` | `0` 凭据 / `0` 计费 / `0` `eval` |
| `qsuite tasks show 3331 --json` | `0` / `200` | `kind = "mining"`, `mining_arena_id = 4`, 期间 `status = "running"` → 终态 `"cancelled"`, `stop_reason = "user_stopped"` | `0` 凭据 / `0` 计费 / `0` `eval` |
| `qsuite tasks events 3331 --limit 100 --json` | `0` / `200` | 完整 4 条单调事件：`53139 (queued→running)` → `53140 (stage: 生成候选)` → `53141 (running→cancelling)` → `53142 (cancelling→cancelled)` | `0` 凭据 / `0` 计费 / `0` `eval` |
| `qsuite tasks logs 3331 --json` *(加验)* | `0` / `200` | 4 行脱敏状态日志（`234 bytes`），仅记录状态切换与阶段名 | `0` 凭据 / `0` 计费 / `0` `eval` |

### 3.3 秒级止损、零候选污染与 Wave 4 零干扰确认

- **止损时间线**：
  - `t = 0.000s`：提交 `proposal 51`（`job 3331` 启动时间 `2026-12-27T10:34:52.781711758Z`）
  - `t = 0.144s`：执行 `qsuite tasks cancel 3331 --json`（`rc = 0`）
  - `t = 0.267s`：轮询确认进入 `status = "cancelling"`
  - `t = 0.821s`：轮询确认收敛至终态 `status = "cancelled"`（结束时间 `2026-12-27T10:34:53.220103024Z`，任务总存续仅 **`0.438s`**）
- **终态零候选确认（`qsuite llm-mine show 51 --json`）**：
  - `job_progress = {"job_status": "cancelled", "stop_reason": "user_stopped", "rounds_completed": 0, "generated_candidates": 0, "accepted_count": 0}`
  - **精确 `generated_candidates = 0`**，对 `Arena 4` 实现严格零候选污染。
- **Wave 4（`proposal 42..49` / `job 3323..3330`）零干扰对比**：
  - 执行前 `42..49` 全部 `8/8` 为 `job_status = "running"`；执行后 `42..49` 仍全部 `8/8` 为 `job_status = "running"`，`qsuite mining-arena show 4 --json` 确认 `active_task_count = 8`，100% 未受任何干扰。

---

## 4. G4 — 需审批历史任务安全隔离（CONDITIONAL PASS：核心口径发现）

### 4.1 全部 `requires_approval == true` 历史任务（`6/6` 严格 `HTTP 404` 隔离）

对 `Arena 4` 全部 6 个历史 `model_id = 1`（DeepSeek 官方，`requires_approval == true`）挖掘任务逐一实测：

| `proposal_id` | `task_id` | `approved_model_id` / `requires_approval` | `tasks show` | `tasks events` | `tasks list --kind mining` | 泄漏检查 |
|---:|---:|---|---|---|---|---|
| `1` | **`3078`** | `1` (`deepseek`) / `true` | **`HTTP 404 not_found`** | **`HTTP 404 not_found`** *(且 `logs 3078` 同为 `404`)* | **不在列表** | `0` 存在性/成本/凭据泄露 |
| `5` | `3110` | `1` (`deepseek`) / `true` | **`HTTP 404 not_found`** | **`HTTP 404 not_found`** | **不在列表** | `0` 存在性/成本/凭据泄露 |
| `6` | `3109` | `1` (`deepseek`) / `true` | **`HTTP 404 not_found`** | **`HTTP 404 not_found`** | **不在列表** | `0` 存在性/成本/凭据泄露 |
| `7` | `3108` | `1` (`deepseek`) / `true` | **`HTTP 404 not_found`** | **`HTTP 404 not_found`** | **不在列表** | `0` 存在性/成本/凭据泄露 |
| `8` | `3107` | `1` (`deepseek`) / `true` | **`HTTP 404 not_found`** | **`HTTP 404 not_found`** | **不在列表** | `0` 存在性/成本/凭据泄露 |
| `9` | `3106` | `1` (`deepseek`) / `true` | **`HTTP 404 not_found`** | **`HTTP 404 not_found`** | **不在列表** | `0` 存在性/成本/凭据泄露 |

- 全部 `6/6` 需审批付费模型历史任务在 `show / events`（及 `3078` 的 `logs`）均严格返回一致的 `{"error":{"code":"not_found","message":"task was not found","status":404}}`，未泄露任何任务存在性、模型或费用信息。

### 4.2 关键分歧发现：`proposal 26 / task 3197` 实测返回脱敏 `HTTP 200`

- **门禁 G4 字面预期**：`qsuite tasks show 3197 --json` 返回 `HTTP 404`，且历史管理员审批任务不出现在 `tasks list`。
- **实际线上结果**：
  - `qsuite tasks show 3197 --json` → **`rc = 0`, `HTTP 200`**（`status = "completed"`, `mining_arena_id = 4`）；
  - `qsuite tasks events 3197 --limit 100 --json` → **`rc = 0`, `HTTP 200`**；
  - `qsuite tasks logs 3197 --json` → **`rc = 0`, `HTTP 200`**（`5,759 bytes` 脱敏状态日志）；
  - `qsuite tasks list --kind mining --limit 100 --json` → 包含 `3197`。
- **全量 38 个历史/在途 Arena 4 挖掘任务的精确分割与根因定位**：
  - 对所有 38 个由 `agent-research-mac` 提交的已有任务逐一对照发现：
    - `model_id = 1`（`deepseek`，`requires_approval = true`，`proposal 1, 5..9` → `3078, 3106..3110`）：**`0/6` 可见，`6/6` 严格 `404`**；
    - `model_id = 20`（`codex`，`requires_approval = false`，`proposal 10..33, 42..49` → Wave 1 `3127..3134`、Wave 2 `3163..3170`、Wave 3 **`3191..3197, 3205`**、Wave 4 `3323..3330`）：**`32/32` 全部可见（`HTTP 200`）**，尽管它们全部是在 Wave 3A 上线前由 `reviewer_subject = "admin"` 人工审批（`review_note = null`）。
  - **根因结论**：服务端 `34767852d2f4`（`jobs v24`）的 `research` 角色任务可见性判定规则为 **“提交者匹配（`submitted_by_subject == caller`）且当前模型免审批（`model.requires_approval == false`）”**，而非 **“仅限 `review_note == 'auto-approved'` 的新建直通任务”**。
  - **安全与脱敏复核**：已对 `3197` 的 `show / events / logs` 及全量 `tasks list --kind mining` 做递归扫描，确认 **`0` 凭据泄露、`0` 计费/成本明细泄露、`0` `"eval"` 键**，且归属严格限定为本角色 `agent-research-mac` 自提的免审批 Codex 任务（不涉及其他主体或需审批付费模型）。
  - **架构与产品建议**：
    - 若产品设计本意即按**当前模型 `requires_approval`** 决定隔离（允许 `research` 观测自己提交的 Codex 任务——这同时也是 `amberjack` 当前能通过 `tasks` 直接盯盘 Wave 4 `3323..3330` 的前提），则**安全隔离目标已 100% 满足**，建议将 G4 的第二组 `404` 回归基线样本从 `3197`（`model_id = 20`）调整为 `3110`（`proposal 5`, `model_id = 1`）；
    - 若安全规范要求连历史 `reviewer_subject = "admin"` 审批的免审批模型任务也必须回退 `404`，则需服务端在隔离谓词中追加 `auto_approved` 条件（注意：该改动会使尚未结束的 Wave 4 `3323..3330` 同步变为对 `research` 不可见）。

---

## 5. G5 — PR #256 全局水印零回归（PASS）

严格采用元数据搜索口径（`qsuite factor list --market cn_a --kind expr --q <name> --limit 20 --json`，仅抽取 `factor` 元数据字段，零 `eval` 读取），逐一核验 [`docs/experiments/data/wave2b_pr256_prerun_snapshot.json`](./data/wave2b_pr256_prerun_snapshot.json) 中的全部 `10/10` 个纯 `Arena 1` 水印哨兵因子：

| # | `factor_id` | 因子名称 | 所属靶场 | 基线状态 | 基线 `discovery_end_date` | 本轮实测 `discovery_end_date` | 判定 |
|---:|---:|---|---|---|---|---|---|
| 1 | `45808` | `raw_extreme_event_quality` | `Arena 1` | `accepted` | `2026-12-04` | `2026-12-04` | **PASS** |
| 2 | `45793` | `close_open_wma_direction` | `Arena 1` | `accepted` | `2026-12-04` | `2026-12-04` | **PASS** |
| 3 | `45756` | `float_turnover_quality_2` | `Arena 1` | `accepted` | `2026-12-04` | `2026-12-04` | **PASS** |
| 4 | `45713` | `close_vwap_reversion_quality` | `Arena 1` | `accepted` | `2026-12-04` | `2026-12-04` | **PASS** |
| 5 | `45706` | `amount_price_elasticity_4` | `Arena 1` | `accepted` | `2026-12-04` | `2026-12-04` | **PASS** |
| 6 | `45926` | `range_cashflow_profit_change` | `Arena 1` | `rejected` | `2026-12-04` | `2026-12-04` | **PASS** |
| 7 | `45925` | `gross_margin_equity_change` | `Arena 1` | `rejected` | `2026-12-04` | `2026-12-04` | **PASS** |
| 8 | `45924` | `relative_gap_cashflow_rank_spread` | `Arena 1` | `rejected` | `2026-12-04` | `2026-12-04` | **PASS** |
| 9 | `45923` | `range_profitability_change_rank` | `Arena 1` | `rejected` | `2026-12-04` | `2026-12-04` | **PASS** |
| 10 | `45922` | `benchmark_gap_profit_change` | `Arena 1` | `rejected` | `2026-12-04` | `2026-12-04` | **PASS** |

- **结论**：**`10/10` 完好无损**，PR #256 全局水印防收紧机制在 Wave 3A 上线后零回归。

---

## 6. 平台 / CLI 契约细节、摩擦与脚手架适配记录

1. **G4 历史免审批模型任务可见性口径分歧（中关注，待 PM/平台确认）**：
   - `task 3197`（`proposal 26`, `approved_model_id = 20` Codex, `requires_approval = false`, `reviewer_subject = "admin"`）在 `34767852d2f4` 中返回脱敏 `HTTP 200` 并出现在 `tasks list --kind mining`；同批 `3078` 及 `3106..3110`（`approved_model_id = 1` DeepSeek, `requires_approval = true`）则 `6/6` 严格返回 `HTTP 404`。需确认产品口径是以“模型 `requires_approval`”还是“审批方式 `auto-approved`”为界。
2. **G1 `qsuite status` 子命令与 `path_shadow_warning` 缺失（低摩擦）**：
   - 当前 CLI 不提供 `qsuite status` 子命令及 `path_shadow_warning` 字段；已改用 `qsuite version --json` + `qsuite capabilities --json` + `which -a qsuite` 完成等价核验。
3. **预置验收脚手架 Schema 同步（已在本分支平滑扩展并全绿回归）**：
   - 真实线上 `capabilities.llm_mining.models` 使用 `provider_id` / `id` / `requires_approval`（区别于离线预估的 `capabilities.mining.providers`）；
   - 真实 `tasks list / show` 任务主键为 `task_id`（区别于 `id`），`tasks events` 包装键为 `items` 且事件类型字段为 `event_kind`（区别于 `event_type`）；
   - 真实自动审批提案使用 `reviewer_subject = "auto"` + `review_note = "auto-approved"`（无 `auto_approved` 布尔键），且 `proposal.task_id` 为字符串而 `proposal.job_id` 为整数；
   - [`scripts/accept_qsuite_pr266_scaffold.py`](../../scripts/accept_qsuite_pr266_scaffold.py) 已平滑兼容新旧双格式并新增 `verify_g1_models_contract` / `verify_g2_propose_validation` / `verify_g5_watermark_sentinels` 与对应离线回归单测，全部原有 `215` 条与新增单测 100% 全绿。
