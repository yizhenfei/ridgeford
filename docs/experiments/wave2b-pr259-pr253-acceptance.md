# QSuite Wave 2B（PR #259 & PR #253）独立验收报告

- **验收日期**：2026-12-27
- **验收分支**：`portfolio/wave2b-pr259-pr253-accept`（基于 `portfolio/v2-prestudy-hedging-roll` `4c1fb1c`；未合入 `main`、零 `git push`）
- **生产与客户端版本快照**：
  - 本机 CLI：`~/.local/bin/qsuite`（与 `which qsuite` 一致）→ `qsuite 0.1.0 (28244b345277-macos-aarch64)`
  - 生产服务端：`server_version = 0.1.0` ｜ `build_id = 28244b345277-linux-x86_64` ｜ **`protocol_version = 50`**
  - 鉴权身份：`role = research` ｜ `subject = agent-research-mac`
- **验收目标课题**：`Study 25`（`ridgeford_tmp_pr242_accept`，Wave 1 PR #242 遗留空草稿课题，现已完成单向作废闭环）
- **安全护栏与零越界核验**：
  1. **写探针严格限定 `Study 25`**：全部状态切换与 `409` 写锁探针均仅作用于 `Study 25`，并在 Step 3 全部写探针前执行了 `status == "voided"` 强断言；
  2. **存量课题 `Study 22 / 23 / 24` 零触碰**：仅在验收前后执行只读 `qsuite study show --study {22,23,24} --json`，三课题全字段与 Step 1 基线逐字节一致；`Study 24` 维持 `status = "active"`、`fee_bps = 15.0`、`Seg2 = LOCKED`；
  3. **仓库与数据隔离红线**：`git diff -- .qsuite.toml strategies/` 严格为空；回测写锁探针日期严格限定 `2019-01-02 ~ 2019-01-31`（`< 2025-01-01`），零读取或引用任何 `>= 2025-01-01` 数据；未调用 Codex CLI。

---

## 一、总验收结论与逐项 PASS / FAIL 计分总表

**总体结论：ALL PASS（100% 通过，0 项阻断缺陷）**。Wave 2B 上线的 **PR #259**（`research` 角色单向关闭/作废课题 + `--status active` 优先返回 `HTTP 403`）与 **PR #253**（终态课题全写路径 `HTTP 409` 只读硬锁 + 全部只读接口保持 `200 OK`）在生产环境实测完全符合设计契约；同时顺带完成了 Wave 1 遗留空草稿课题 `Study 25` 的作废清理。

| 步骤 / 编号 | 验收项 | 精确 CLI 命令 | 退出码 | HTTP 状态 | `error.code` | 判定 | 核心观测 / 备注 |
|---|---|---|---:|---:|---|---|---|
| **1.1a** | 本机 CLI 版本核验 | `qsuite --version` | `0` | — | — | **PASS** | `qsuite 0.1.0 (28244b345277-macos-aarch64)` |
| **1.1b** | 服务端版本/协议/角色 | `qsuite capabilities --json` | `0` | `200` | — | **PASS** | `build_id = 28244b345277-linux-x86_64`, `protocol_version = 50`, `role = research` |
| **1.2** | `Study 25` 初始基线 | `qsuite study show --study 25 --json` | `0` | `200` | — | **PASS** | `status = active`, `is_draft = true`, `total_factor_count = 0`, `fee_bps = 15.0`, `Seg2 = LOCKED`, `updated_at = 2026-12-27T03:49:00Z` |
| **1.3** | `Study 22/23/24` 基线 | `qsuite study show --study {22,23,24} --json` | `0` | `200` | — | **PASS** | 只读快照留底（`Study 24`: `active`, `fee_bps = 15.0`, `Seg2 = LOCKED`） |
| **2.1** | PR #259：`active` 态尝试 `--status active` | `qsuite study update 25 --status active --json` | `1` | **`403`** | `forbidden_role` | **PASS** | 拦截生效，回读 `status = active`、`updated_at` 保持 `2026-12-27T03:49:00Z` |
| **2.2** | PR #259：单向作废 `active → voided` | `qsuite study update 25 --status voided --json` | `0` | **`200`** | — | **PASS** | 立即回读 `status = voided`、`is_draft = false`、`updated_at = 2026-12-27T06:19:10Z` |
| **2.3** | PR #259：反向重开 `voided → active` | `qsuite study update 25 --status active --json` | `1` | **`403`** | `forbidden_role` | **PASS** | **严格优先返回 `403` 而非 `409`** |
| **2.4** | PR #259：终态切换 `voided → completed` | `qsuite study update 25 --status completed --json` | `1` | **`409`** | `conflict` | **PASS** | 终态拒写；立即回读仍严格保持 `status = voided`、`updated_at = 2026-12-27T06:19:10Z` |
| **3.1(a)** | PR #253：更新描述写锁 | `qsuite study update 25 --description should_fail_409 --json` | `1` | **`409`** | `conflict` | **PASS** | `study ridgeford_tmp_pr242_accept is voided and read-only` |
| **3.1(b)** | PR #253：更新 `fee_bps` 写锁 | `qsuite study update 25 --fee-bps 20 --json` | `1` | **`409`** | `conflict` | **PASS** | `study ridgeford_tmp_pr242_accept is voided and read-only` |
| **3.1(c)** | PR #253：挂接因子写锁 | `qsuite factor attach 10152 --study 25 --json` | `1` | **`409`** | `conflict` | **PASS** | `study ridgeford_tmp_pr242_accept is voided and read-only` |
| **3.1(d)** | PR #253：因子评测写锁 | `qsuite factor eval 10152 --study 25 --json` | `1` | **`409`** | `conflict` | **PASS** | `study ridgeford_tmp_pr242_accept is voided and read-only` |
| **3.1(e)** | PR #253：创建因子集写锁 | `qsuite factor-set create --study 25 --name tmp_void_409 --factors 10152 --json` | `1` | **`409`** | `conflict` | **PASS** | `study ridgeford_tmp_pr242_accept is voided and read-only` |
| **3.1(f)** | PR #253：因子种子同步写锁 | `qsuite study seed --study 25 --json` | `1` | **`409`** | `conflict` | **PASS** | `factor sync phase is locked or inactive`（见第 5 节非阻断文案观察） |
| **3.1(g)** | PR #253：回测写锁（无因子策略 `23`） | `qsuite backtest run --study 25 --strategy 23 --start 2019-01-02 --end 2019-01-31 --cash 100000000 --no-wait --json` | `1` | **`409`** | `conflict` | **PASS** | `课题已结束或已作废，不可发起新回测`（未触发本地缺参，直击服务端终态写锁） |
| **3.1(g2)** | PR #253：回测写锁（含因子策略 `24` 补充探针） | `qsuite backtest run --study 25 --strategy 24 --start 2019-01-02 --end 2019-01-31 --cash 100000000 --factor alpha=10152 --no-wait --json` | `1` | **`409`** | `conflict` | **PASS** | `课题已结束或已作废，不可发起新回测`（在因子绑定检查前即命中终态写锁） |
| **3.2** | `Study 25` 零副作用回读 | `study show` + `factor/factor-set/combine/backtest list` | `0` | **`200`** | — | **PASS** | 与 Step 3 前快照逐字节一致；`status = voided`、`fee_bps = 15.0`、`description` 未改、0 因子/0 因子集/0 组合/0 回测/0 活跃任务 |
| **3.3(1)** | 只读查询：`study show` | `qsuite study show --study 25 --json` | `0` | **`200`** | — | **PASS** | `status = voided`, `updated_at = 2026-12-27T06:19:10Z` |
| **3.3(2)** | 只读查询：`study list --status voided` | `qsuite study list --status voided --json` | `0` | **`200`** | — | **PASS** | `total = 1`, `items` 精确包含 `Study 25`（`status_counts.voided = 1`） |
| **3.3(3)** | 只读查询：`factor list` | `qsuite factor list --study 25 --json` | `0` | **`200`** | — | **PASS** | `total = 0`, `items = []` |
| **3.3(4)** | 只读查询：`factor-set list` | `qsuite factor-set list --study 25 --json` | `0` | **`200`** | — | **PASS** | `[]` |
| **3.3(5)** | 只读查询：`combine list` | `qsuite combine list --study 25 --json` | `0` | **`200`** | — | **PASS** | `[]` |
| **3.3(6)** | 只读查询：`backtest list` | `qsuite backtest list --study 25 --json` | `0` | **`200`** | — | **PASS** | `total = 0`, `items = []` |
| **3.4** | 邻近课题 `Study 22/23/24` 零影响 | `qsuite study show --study {22,23,24} --json` | `0` | **`200`** | — | **PASS** | 三课题全响应与 Step 1 基线逐字节完全一致 |

---

## 二、Step 1：Pre-Flight 基线核验详情

### 2.1 客户端与服务端版本核验

- `which qsuite`：`~/.local/bin/qsuite`
- `~/.local/bin/qsuite --version`：`qsuite 0.1.0 (28244b345277-macos-aarch64)`
- `qsuite capabilities --json` 核心字段：
  - `server_version = "0.1.0"`
  - `build_id = "28244b345277-linux-x86_64"`
  - `protocol_version = 50`
  - `auth = {"role": "research", "subject": "agent-research-mac"}`
- `qsuite study update --help` 同步确认 CLI 帮助文案已更新为 PR #259 新语义：
  > `Update study metadata, draft contract fields, or close an active study (research role may close active studies via --status completed|voided; setting --status active returns 403, and advancing studies via POST /api/studies/{target}/advance is admin-only)`

### 2.2 `Study 25` 初始基线快照（验收前）

| 字段 | 初始值 |
|---|---|
| `id` / `name` | `25` / `ridgeford_tmp_pr242_accept` |
| `status` / `is_draft` / `is_default` | `"active"` / `true` / `false` |
| `description` | `"Temporary draft study for Wave 1 PR #242 acceptance test (will be voided immediately)"` |
| `fee_bps` / `exec_price` / `neutralize` / `benchmark` | `15.0` / `"open"` / `"sector_size"` / `"H00300.CSI"` |
| `total_factor_count` / `evaluated_expr_count` / `accepted_expr_count` | `0` / `0` / `0` |
| `active_task_counts` | `{}` |
| `segments[1]`（`Seg2` 样本外留出段） | `start_date = "2025-01-02"`, `end_date = null`, **`unlocked_at = null`（LOCKED）** |
| `created_at` / `updated_at` | `2026-12-27T03:48:31Z` / **`2026-12-27T03:49:00Z`** |

### 2.3 邻近课题 `Study 22 / 23 / 24` 只读基线快照

| Study ID | `name` | `status` | `fee_bps` | `current_segment_seq` | `Seg2 unlocked_at` | `total_factor_count` | `updated_at` |
|---:|---|---|---:|---:|---|---:|---|
| **22** | `ridgeford_csi300_air_v1` | `active` | `0.0` | `2` | `2026-12-26T10:30:38Z` | `215` | `2026-12-26T10:30:38Z` |
| **23** | `ridgeford_portfolio_prestudy_v2` | `active` | `15.0` | `1` | `null` (`LOCKED`) | `0` | `2026-12-26T13:36:31Z` |
| **24** | `ridgeford_abs_v2` | `active` | `15.0` | `1` | `null` (`LOCKED`) | `427` | `2026-12-26T13:40:44Z` |

---

## 三、Step 2：PR #259 单向关闭与 `403` 优先拦截实测证据

严格按顺序执行 4 个状态变更探针，全部记录精确命令、退出码与原始 JSON 响应：

### 3.1 `active` 态尝试 `--status active` — **PASS（`HTTP 403`）**
- 命令：`qsuite study update 25 --status active --json`
- 退出码：`1`
- 响应：
  ```json
  {"error":{"code":"forbidden_role","message":"setting study status to 'active' requires admin role (perform in Web console)","status":403}}
  ```
- 立即回读 `study show --study 25 --json`：`status = "active"`、`updated_at = "2026-12-27T03:49:00Z"` 零变更。

### 3.2 单向作废 `active → voided` — **PASS（`200 OK`）**
- 命令：`qsuite study update 25 --status voided --json`
- 退出码：`0`
- 状态变化与立即回读 `study show --study 25 --json` 核验：
  - `study.status`：`"active"` → **`"voided"`**
  - `study.updated_at`：`"2026-12-27T03:49:00Z"` → **`"2026-12-27T06:19:10Z"`**
  - 伴随派生字段同步收敛：`is_draft`: `true → false`、`advance_warnings`: `1 条 → []`、`pending_sync_count`: `18072 → 0`、`firewall_blocked_count`: `37578 → 0`
  - 其余契约与元数据完全保留：`description`、`fee_bps = 15.0`、`total_factor_count = 0`、`Seg2.unlocked_at = null`（`LOCKED`）。

### 3.3 反向重开 `voided → active` — **PASS（优先返回 `HTTP 403`）**
- 命令：`qsuite study update 25 --status active --json`
- 退出码：`1`
- 响应：
  ```json
  {"error":{"code":"forbidden_role","message":"setting study status to 'active' requires admin role (perform in Web console)","status":403}}
  ```
- **核验要点**：课题已处于 `voided` 终态，但服务端权限检查明确优先于终态只读锁检查，准确返回 **`HTTP 403 forbidden_role`** 而非 `409`。

### 3.4 终态切换 `voided → completed` — **PASS（`HTTP 409`）**
- 命令：`qsuite study update 25 --status completed --json`
- 退出码：`1`
- 响应：
  ```json
  {"error":{"code":"conflict","message":"study ridgeford_tmp_pr242_accept is voided and read-only","status":409}}
  ```
- 立即回读 `study show --study 25 --json`：`status` 严格保持 **`"voided"`**，`updated_at` 严格保持 **`"2026-12-27T06:19:10Z"`**。

---

## 四、Step 3：PR #253 终态 `409` 全写路径只读硬锁与零副作用核验

### 4.1 前置硬断言与 7+1 条写路径探针全记录 — **ALL PASS（8/8 `HTTP 409`）**

执行前再次调用 `qsuite study show --study 25 --json` 硬断言确认 `status == "voided"` 后，逐项执行 7 条必测写路径及 1 条含因子策略补充探针：

| 用例 | 精确命令 | 退出码 | HTTP | `error.code` | 原始 `error.message` |
|---|---|---:|---:|---|---|
| **3.1(a)** | `qsuite study update 25 --description should_fail_409 --json` | `1` | `409` | `conflict` | `study ridgeford_tmp_pr242_accept is voided and read-only` |
| **3.1(b)** | `qsuite study update 25 --fee-bps 20 --json` | `1` | `409` | `conflict` | `study ridgeford_tmp_pr242_accept is voided and read-only` |
| **3.1(c)** | `qsuite factor attach 10152 --study 25 --json` | `1` | `409` | `conflict` | `study ridgeford_tmp_pr242_accept is voided and read-only` |
| **3.1(d)** | `qsuite factor eval 10152 --study 25 --json` | `1` | `409` | `conflict` | `study ridgeford_tmp_pr242_accept is voided and read-only` |
| **3.1(e)** | `qsuite factor-set create --study 25 --name tmp_void_409 --factors 10152 --json` | `1` | `409` | `conflict` | `study ridgeford_tmp_pr242_accept is voided and read-only` |
| **3.1(f)** | `qsuite study seed --study 25 --json` | `1` | `409` | `conflict` | `factor sync phase is locked or inactive` |
| **3.1(g)** | `qsuite backtest run --study 25 --strategy 23 --start 2019-01-02 --end 2019-01-31 --cash 100000000 --no-wait --json` | `1` | `409` | `conflict` | `课题已结束或已作废，不可发起新回测` |
| **3.1(g2)** | `qsuite backtest run --study 25 --strategy 24 --start 2019-01-02 --end 2019-01-31 --cash 100000000 --factor alpha=10152 --no-wait --json` | `1` | `409` | `conflict` | `课题已结束或已作废，不可发起新回测` |

> 注：经前置 `qsuite factor show 10152 --json` 与 `qsuite strategy show {23,24} --json` 核验，因子 `10152`、零因子探针策略 `23`（`ridgeford_roll_probe_pre`，`factor_slots = []`）及策略 `24`（`ridgeford_abs_v2_pre`）均真实有效，所有 8 条探针均无本地 CLI 参数错误，100% 精准命中服务端 `HTTP 409 conflict`。

### 4.2 `Study 25` 零副作用与 6 条只读查询 `200 OK` 核验 — **ALL PASS**

全部 8 条写探针结束后执行 6 条只读查询并做前后对照：
1. `qsuite study show --study 25 --json` → **`200 OK`**，响应 JSON 与 Step 3 执行前**逐字节完全一致**：
   - `status = "voided"`，`updated_at = "2026-12-27T06:19:10Z"`
   - `description = "Temporary draft study for Wave 1 PR #242 acceptance test (will be voided immediately)"`（未被改为 `should_fail_409`）
   - `fee_bps = 15.0`（未被改为 `20.0`）
   - `total_factor_count = 0`，`accepted_expr_count = 0`，`evaluated_expr_count = 0`，`active_task_counts = {}`
2. `qsuite study list --status voided --json` → **`200 OK`**，`total = 1`，`status_counts = {"active": 24, "completed": 0, "total": 25, "voided": 1}`，列表精确包含 `Study 25`；
3. `qsuite factor list --study 25 --json` → **`200 OK`**，`{"items":[],"status_counts":{"accepted":0,"draft":0,"evaluated":0,"rejected":0,"total":0},"total":0,"universes":[]}`；
4. `qsuite factor-set list --study 25 --json` → **`200 OK`**，`[]`；
5. `qsuite combine list --study 25 --json` → **`200 OK`**，`[]`；
6. `qsuite backtest list --study 25 --json` → **`200 OK`**，`{"items":[],"total":0}`。

### 4.3 邻近课题 `Study 22 / 23 / 24` 零影响复核 — **PASS**

测后回读 `qsuite study show --study {22,23,24} --json`，三课题全字段与 Step 1 基线快照**逐字节完全一致**（零变更）：
- `Study 22`：`status = "active"`，`fee_bps = 0.0`，`current_segment_seq = 2`，`updated_at = "2026-12-26T10:30:38Z"`，`total_factor_count = 215`；
- `Study 23`：`status = "active"`，`fee_bps = 15.0`，`current_segment_seq = 1`，`Seg2 = LOCKED`，`updated_at = "2026-12-26T13:36:31Z"`，`total_factor_count = 0`；
- `Study 24`：`status = "active"`，`fee_bps = 15.0`，`current_segment_seq = 1`，`Seg2 = LOCKED`，`updated_at = "2026-12-26T13:40:44Z"`，`total_factor_count = 427`。

---

## 五、非阻断细微差异观察（供平台后续打磨）

无任何功能缺陷或权限绕过。仅记录一处**非阻断的错误消息口径差异**：
- 在 7 条终态写锁路径均正确返回 `HTTP 409` + `error.code = "conflict"` 的前提下，错误文案存在三种风格：
  1. `study update` / `factor attach` / `factor eval` / `factor-set create`：统一英文终态文案 `"study <name> is voided and read-only"`；
  2. `study seed`：命中阶段门禁英文文案 `"factor sync phase is locked or inactive"`（未指明课题已 `voided`）；
  3. `backtest run`：中文终态文案 `"课题已结束或已作废，不可发起新回测"`。
- 该差异不影响任何客户端基于 `status == 409 && code == "conflict"` 的判定逻辑，建议后续如统一错误文案规范时一并收敛。

---

## 六、可复现验真脚本与一键命令

可复现脚本位于 [`scripts/verify_wave2b_pr259_pr253.py`](../../scripts/verify_wave2b_pr259_pr253.py)，已内置防越界护栏（禁止对 `Study 22/23/24` 发起写探针、禁止 `>= 2025-01-01` 日期、Step 3 前强断言 `status == "voided"`）并支持对已作废的 `Study 25` 进行幂等复跑（自动将 `2.1/2.2` 标为 `SKIPPED_ALREADY_VOIDED`，实时复核 `2.3/2.4` 与全部 Step 3 写锁/只读/零副作用/邻近课题核验）：

```bash
# 1. 静态检查（0 error）
uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
  ruff check --no-cache scripts/verify_wave2b_pr259_pr253.py

# 2. 幂等复跑完整验收（Study 25 已处于 voided 态，零副作用复核 2.3/2.4 + 全部 Step 3）
uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
  python scripts/verify_wave2b_pr259_pr253.py

# 3. 纯只读复核模式（跳过全部 403/409 负向写探针）
uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
  python scripts/verify_wave2b_pr259_pr253.py --read-only
```
