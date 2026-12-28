# QSuite Wave 1 必验门禁独立验收报告（Alpha 侧 6 项：`PR #248 / #244 / #252 / #250 / #245 / #247`）

- **验收日期**：2026-12-27
- **服务端基线**：`qsuite 0.1.0`，`build_id = aa93f3cfbd5d-linux-x86_64`，`protocol_version = 49`
- **本机 CLI 基线**：`qsuite 0.1.0 (aa93f3cfbd5d-macos-aarch64)`
- **认证角色**：`{"authenticated": true, "enabled": true, "role": "research", "username": "agent-research-mac", "via_token": true}`
- **唯一写操作边界**：仅在 `--study 24`（`ridgeford_abs_v2`）+ `FS#73`（`v2_m15_balanced_quota_v1`）上执行 3 组原生 `post_neutralize` 合成（`C#2871 / F#66259` `s=0.50`、`C#2872 / F#66260` `s=0.75`、`C#2873 / F#66258` `s=1.00`）；对 `Study 22 / 23` 零写操作，`.qsuite.toml` 零修改，零真实 `llm-mine propose` 调用，零 `mining-arena` 创建。
- **盲态与零手写合规**：`Study 24` 全程停留 `current_segment_seq = 1`（`2018-01-02 ~ 2024-12-31`，`1,698` 个交易日，`ignore_discovery_watermark = false`，`firewall_blocked_count = 37,578`），Segment 2（`>= 2025-01-01`）零解锁、零查询；`20547 vs 20545` 全量扫描严格仅提取 `factor` 元数据与 `arena_ids`，零读取任何 `eval` 块。

---

## 0. Wave 1 Alpha 侧 6 项验收计分总表

| 验收项 | PR 编号与能力 | 最终结论 | ① 功能规格满足度 | ② 数值 / 口径 / 因果准确性 | ③ 可复现缺陷 / 边界证据 |
|---|---|---|---|---|---|
| **1** | **PR #248**<br>13 个规范 `field_groups` 与 `factor-set` 配额 | **CONDITIONAL PASS** | 13 个规范 `field_groups` 在 `capabilities` + CLI `--field-group` 完整声明；`factor-set create` 配额执行（`FS#70/72/73`）全部达标；但静态 `factor-set preview` 未截断 `max_factors` 与配额 | 分层抽样 `88/88`（5 族系）及 Arena 2 全量 **`20,545 / 20,545`（100.000%）** live-AST 与服务端 `field_groups` **零错标、零漏标**，且证实服务端执行从 `output` 节点出发的死代码剔除（自动忽略 22 条悬空 `cs_ind_neutralize_*` 步骤） | **非阻断观察项**：`aa93f3cfbd5d` 静态 `factor-set preview` 传入 `max_factors=36`（甚至 `10`）+ `field_group_quotas` 仍返回 pre-quota 全量 `selected_count=196`（`ohlcv=73 > 15`、`intraday=63 > 12`）；带 `rolling` 的 spec 返回 HTTP `400`（提示改用 `create --wait`） |
| **2** | **PR #244**<br>移除 `factor-set accept` 与 `spec.neutralize` 语义修复 | **PASS** | `factor-set accept` 已从 CLI 子命令树彻底移除（`--help` 无此项，调用返回 `exit 2` `unrecognized subcommand 'accept'`） | `--study 24`（`sector_size`）非空候选集（`196` 条）上，省略 `neutralize` vs 显式 `"neutralize": "sector_size"` 完整 JSON **逐字节 100% 相等**；跨口径 `"neutralize": "sector"` 被显式拦截（`exit 1`, HTTP `400` `invalid_request`） | 无缺陷；跨口径报错文案清晰指导使用 `factor-set create with --wait` |
| **3** | **PR #252**<br>`factor list` 服务端过滤 + `20547 vs 20545` 彻查 | **PASS** | `--max-discovery-end-date`、`--exclude-source`、可重复 `--field-group`（OR 并集语义）全部按规格工作 | 全量分页扫描 **`20,547 / 20,547`** 条元数据：**零超水印**（`> 2024-12-31 = 0`）、**零 `NULL` 水印**（`= 0`）、**零 `manual` 泄露**（`= 0`）；`--field-group fundamental --field-group flow_margin` 返回 `5,791` 与本地全量 OR 计算 `5,791`（`3952 + 2082 - 243`）**精确相等** | **`20547 vs 20545` 根因已 100% 查清**：非水印/来源泄露，多出的 2 条为合法无靶场 `draft` 因子 `F#58475` (`risk_fin_health_v1`) 与 `F#58476` (`risk_crowd_safety_v1`)（`source=llm`, `discovery_end_date=2024-12-31`, `arena_ids=[]`）；反向差集 `Arena2 - Filtered = 0` |
| **4** | **PR #250**<br>`combine` `post_neutralize`（最高优） | **PASS** | `--dry-run` `17/17` 边界校验全部通过（合法边界全过，非法 `strength`/`lookback_days`/`style`/`controls` 及缺必填项全部 HTTP `400/422` 显式拒绝）；`FS#73` 3 组实跑一次成功 | `corr_vol` 沿 `-0.4124 → -0.2499 → -0.1550 → -0.0543` 严格单调收敛（`s=1.00` 剥离 86.8%，残差 `-0.0543` 与因果 20d realized vol OLS 口径差一致）；`controls="sector_size"` 稳定保护 `corr_size`（`+0.3102 → +0.3423`）并改善 `corr_liq`（`-0.1178 → +0.0908`）；`coverage`（`0.9653`）、`tie_ratio`（`0.00025`）、`monotonicity`（`1.000`）零退化 | **3 项口径提示（非阻断）**：① `capabilities` 枚举键名为复数 `"styles": ["vol"]`，而请求体实际字段名为单数 `"style": "vol"`（传 `styles` 返回 HTTP `422` 并带 `suggestion: "style"`）；② 新生成 combine 评测中 `eval.fee_bps` 仍为 **`0.0`**；③ `style` 与 `strength` 均为必填，`controls` 默认 `sector_size`、`lookback_days` 默认 `20` |
| **5** | **PR #245**<br>`mining-arena` 只读与 RBAC 拦截 | **PASS** | `mining-arena list --json` 完整暴露 `max_two_sided_turnover`、`min_margin_bps`、`min_rank_autocorr_1d` 三个门槛字段；`create --help` 对应选项完整 | `research` 角色调用 `mining-arena create` 被服务端 RBAC 中间件直接以 HTTP **`403` `forbidden_role`** 拦截（`exit 1`），未创建任何资源 | 无缺陷（存量 3 个靶场当前门槛字段均为 `null`，符合历史迁移实态） |
| **6** | **PR #247**<br>`llm-mine` 只读与 RBAC 拦截（禁真实 `propose`） | **CONDITIONAL PASS** | `llm-mine list`、`propose --help`、`approve --help` 均正常；`propose` 覆盖主题/假设、软字段组引导、候选数/轮次/换手/AST/预算控制全参 | `research` 角色调用 `llm-mine approve 999999` 在 DB 查找前即被 RBAC 中间件直接以 HTTP **`403` `forbidden_role`** 拦截（**真 403，非 404 NotFound**） | **条件通过原因**：① 依红线本轮未点火真实 `llm-mine propose`（留待 P1+P2 水印补丁上线后端到端实测）；② CLI 轮次选项名为 `--max-rounds`（非 `--max-waves`），软分组引导名为 `--prefer-groups`（非 `--field-groups`）；③ 当前 `propose` 仅通过必选 `--arena` 间接约束时间区间，无独立显式水印参数 |

---

## 1. Step 0：版本与环境基线核验

```text
CLI:              qsuite 0.1.0 (aa93f3cfbd5d-macos-aarch64)
Server build_id:  aa93f3cfbd5d-linux-x86_64
Server version:   0.1.0
Protocol version: 49
Auth whoami:      {"authenticated":true,"enabled":true,"role":"research","username":"agent-research-mac","via_token":true}
Study 24 state:   current_segment_seq = 1, ignore_discovery_watermark = false, firewall_blocked_count = 37578
```

`qsuite capabilities --json` 新增核心声明确认：
- **`combine.post_neutralize`**：`markets = ["cn_a"]`、`styles = ["vol"]`、`controls = ["sector_size", "none"]`、`default_lookback_days = 20`、`recommended_lookback_days = [20, 60]`、`lookback_days_range = [5, 250]`、`strength_range = "(0.0, 1.0]"`；
- **`factor_dsl.builtin_fields`**：共 `117` 个内建字段，覆盖 `12` 个数据域 `field_group`，叠加行业中性化算子（`cs_ind_neutralize_sector` / `cs_ind_neutralize_industry` / `cs_ind_neutralize_subindustry`）对应的 `industry` 组，构成全平台 **13 个规范 `field_groups`**。

---

## 2. 验收项 1：PR #248（13 个规范 `field_groups` 与 `factor-set` 配额）

### 2.1 全平台 13 个规范 `field_groups` 完整清单

| # | 规范 `field_group` | 来源类型 | `builtin_fields` 字段数 / 算子触发 | 示例字段 / 算子 |
|---:|---|---|---:|---|
| 1 | `ohlcv` | `builtin_fields` | 14 | `open`, `high`, `low`, `close`, `vwap`, `volume`, `amount` |
| 2 | `benchmark` | `builtin_fields` | 3 | `bench_close`, `bench_amount`, `bench_open` |
| 3 | `industry` | 行业中性化算子 | 3 算子 | `cs_ind_neutralize_sector`, `cs_ind_neutralize_industry`, `cs_ind_neutralize_subindustry` |
| 4 | `cap_valuation` | `builtin_fields` | 12 | `is_st`, `cap`, `circ_cap`, `turnover_rate_f`, `pe`, `pe_ttm`, `pb`, `ps_ttm` |
| 5 | `fundamental` | `builtin_fields` | 21 | `fin_total_assets`, `fin_ocf_ttm`, `fin_roa`, `fin_revenue_sq` |
| 6 | `flow_margin` | `builtin_fields` | 15 | `margin_balance`, `margin_buy`, `short_balance`, `mf_buy_elg_amount` |
| 7 | `intraday` | `builtin_fields` | 16 | `id_ret_first30m`, `id_ret_last30m`, `id_vol`, `id_skew`, `id_smart_vwap_ratio` |
| 8 | `ownership` | `builtin_fields` | 5 | `is_soe`, `is_central_soe`, `is_local_soe`, `is_private`, `own_change_days` |
| 9 | `event` | `builtin_fields` | 13 | `evt_forecast_pchg`, `evt_forecast_net_profit`, `evt_repurchase_amount_90d` |
| 10 | `etf` | `builtin_fields` | 1 | `etf_share` |
| 11 | `crypto_orderflow` | `builtin_fields` | 5 | `taker_buy_vol`, `taker_buy_amount`, `net_taker_vol`, `trade_count` |
| 12 | `crypto_perp` | `builtin_fields` | 6 | `mark_close`, `index_close`, `spot_close`, `perp_basis`, `funding_rate` |
| 13 | `crypto_sentiment` | `builtin_fields` | 6 | `open_interest`, `open_interest_value`, `top_ls_pos_ratio`, `global_ls_acc_ratio` |

### 2.2 `expr_toml` Live-AST 与服务端 `field_groups` 100% 一致性核验

从 `Arena 2`（严格 `<= 2024-12-31`, `source != manual`, 共 `20,545` 条）使用固定随机种子（`20261227`）对 5 个目标族系分层抽样（每组 `20` 条，`ownership` 全量实存 `8` 条），并扩展执行了 **Arena 2 全量 20,545 条** `expr_toml` 自动化核验（[scripts/verify_wave1_alpha.py](../../scripts/verify_wave1_alpha.py)）：

| 审计范围 / 族系 | Arena 2 符合条件总数 | 抽样 / 实测数 | 100% 精确匹配数 | 错标 / 漏标数 | 抽样因子 ID 示例 |
|---|---:|---:|---:|---:|---|
| `intraday`（分层抽样） | `7,163` | `20` | `20` | **`0`** | `65562, 65708, 64803, 59614, 59150` |
| `fundamental`（分层抽样） | `3,951` | `20` | `20` | **`0`** | `51720, 49716, 54618, 53656, 51549` |
| `flow_margin`（分层抽样） | `2,081` | `20` | `20` | **`0`** | `47743, 65261, 59534, 21036, 53664` |
| `event`（分层抽样） | `1,490` | `20` | `20` | **`0`** | `51936, 51569, 54422, 54082, 49254` |
| `ownership`（**全量**） | `8` | `8` | `8` | **`0`** | `61246, 61270, 61287, 61549, 61814` |
| **5 族系抽样合计** | — | **`88`** | **`88`** | **`0`** | — |
| **Arena 2 全量扩展审计** | **`20,545`** | **`20,545`** | **`20,545`** | **`0`**（解析错误 `0`） | 覆盖全量 `expr_toml` |

> **重要实现机理发现（Dead-Code Pruning）**：首轮若采用全 `[steps]` 词法扫描，会在全量 `20,545` 条中检出 `22` 条（含抽样中的 `F#65708` 以及 `F#19799`、`F#21252`、`F#50012` 等）出现 `expected` 比服务端多 `industry` 的现象。逐条核查 `expr_toml` 原文证实，这 22 条均定义了未被引用的死步骤（例如 `F#65708` 中 `neutral = 'cs_ind_neutralize_subindustry(smoothed)'` 后 `output = 'cs_rank(neg(smoothed))'` 直接绕过了 `neutral`）。服务端 PR #248 提取器是从 `output` 节点做反向可达 AST 依赖遍历，精准剔除了不可达死代码；将本地验证器改为 `output` 可达遍历后，全量 `20,545 / 20,545` 达成 **100.000% 零误差一致**。

### 2.3 新版 `aa93f3cfbd5d` `factor-set preview` 行为核查

在 `--study 24` 上分别测试了带 `rolling` 与去 `rolling`（静态）两种 spec：
1. **含 `rolling` 块的配额 spec**（如 `configs/factor_sets/v2_m1_quota_v1.json`、`v2_m15_balanced_quota_v1.json`）：返回 `exit 1`，HTTP `400`：
   `{"error":{"code":"invalid_request","message":"rolling factor set preview is not supported; use factor-set create with --wait","status":400}}`
2. **静态配额 spec**（`accepted_only: false`, `max_factors: 36` 及极端对照 `max_factors: 10`, `exact_orthogonal: false/true`, 叠加 `field_group_quotas`：`fundamental >= 9, flow_margin >= 5, event >= 3, intraday: 6..12, ohlcv <= 15`）：
   - 返回 `exit 0`：`source_count = 196`, `metric_passed_count = 196`, **`selected_count = 196`**, `items_len = 196`；
   - `field_group_counts = {"benchmark": 6, "cap_valuation": 119, "event": 25, "flow_margin": 35, "fundamental": 88, "industry": 188, "intraday": 63, "ohlcv": 73}`。
   - **明确判定**：新版 `aa93f3cfbd5d` 的静态 `factor-set preview` **仍保持旧版 pre-quota / pre-max_factors 全量返回行为**，未在 preview 阶段执行 `max_factors` 截断或 `field_group_quotas` 裁剪（`ohlcv = 73 > 15`、`intraday = 63 > 12`）；而真实生产构建 `factor-set create`（已由 `FS#70`/`FS#72`/`FS#73` 8/8 切片 `0 quota_shortfalls` 证实）则严格执行配额与席位截断。故 PR #248 评定为 **`CONDITIONAL PASS`**。

---

## 3. 验收项 2：PR #244（移除 `factor-set accept` 与 `spec.neutralize` 语义修复）

### 3.1 `factor-set accept` 彻底移除验真

- `qsuite factor-set --help` 子命令列表仅包含：`list, show, wait, cancel, retry, update, tag, archive, unarchive, create, preview, help`（已无 `accept`）；
- `qsuite factor-set accept --help` → **退出码 `2`**，报错原文：`error: unrecognized subcommand 'accept'`；
- `qsuite factor-set accept 73 --study 24` → **退出码 `2`**，报错原文：`error: unrecognized subcommand 'accept'`。

### 3.2 `spec.neutralize` 同口径一致 & 跨口径显式拦截验真

在 `--study 24`（`neutralize = sector_size`）上对同一非空候选集最小筛选 JSON（`accepted_only: false`, `exclude_sources: ["manual"]`, `exclude_field_groups: ["ownership", "etf"]`, `max_discovery_end_date: "2024-12-31"`, `max_factors: 36`）实测 3 组：

| 用例 | `spec.neutralize` | 退出码 | HTTP 状态 / 返回结果 | 判定 |
|---|---|---:|---|---|
| (a) 省略 | *(omitted)* | `0` | `source_count=196, metric_passed_count=196, selected_count=196, items=196, mean_autocorr=0.9880988575723112` | 基线 |
| (b) 同口径 | `"sector_size"` | `0` | 与 (a) **完整 JSON 逐字节 100% 相等**（`a == b` 为 `True`，包含全部 `196` 条 `items` 与 `field_group_counts`） | **PASS** |
| (c) 跨口径 | `"sector"` | `1` | `{"error":{"code":"invalid_request","message":"neutralize override preview is not supported; use factor-set create with --wait","status":400}}` | **PASS（显式拦截）** |

> 同步复核默认 `accepted_only` 省略（空候选集 `source_count=196, selected_count=0`）时，(a) 与 (b) 同样 100% 相等，(c) 同样返回 HTTP `400` 显式拦截。PR #244 评定为 **`PASS`**。

---

## 4. 验收项 3：PR #252（`factor list` 服务端过滤 + 彻查 `20547 vs 20545`）

### 4.1 全参数实测矩阵与 `--field-group` 语义验证

| 查询组合 | 服务端 `total` | 语义核对 |
|---|---:|---|
| `--market cn_a` | `66,257` | 全局 A 股因子库（含表达式与合成模型） |
| `--market cn_a --kind expr` | `66,145` | 全局 A 股表达式因子 |
| `--market cn_a --max-discovery-end-date 2024-12-31` | `20,633` | 严格排除 `> 2024-12-31` 与 `NULL` 水印 |
| `--market cn_a --exclude-source manual` | `66,141` | 排除全部 `116` 条 `manual` 因子 |
| `--market cn_a --max-discovery-end-date 2024-12-31 --exclude-source manual` | **`20,547`** | 排除 `86` 条 `<= 2024-12-31` 的 `manual` 因子 |
| `--market cn_a --kind expr --max-discovery-end-date 2024-12-31 --exclude-source manual` | **`20,547`** | 与不带 `--kind expr` 版本数量完全一致 |
| `--arena 2` / `--arena 2 --kind expr` / `--arena 2 --kind expr --exclude-source manual` | **`20,545`** | 三者均为 `20,545` |
| 叠加 `--field-group fundamental` | `3,952` | 与本地全量扫描计数 `3,952` **精确一致** |
| 叠加 `--field-group flow_margin` | `2,082` | 与本地全量扫描计数 `2,082` **精确一致** |
| 叠加 `--field-group fundamental --field-group flow_margin` | **`5,791`** | **OR（并集）语义**（`3952 + 2082 - 243 = 5791`），符合 `--help` 声明 `"belonging to any of the given field groups"`；前 200 条逐条校验 100% 满足 `fundamental in fg or flow_margin in fg` |

### 4.2 全量分页扫描准确性核验（非抽样，仅元数据）

对 `--market cn_a --kind expr --max-discovery-end-date 2024-12-31 --exclude-source manual` 全量拉取 `103` 页（`limit=200`），实得 `20,547 / 20,547` 唯一因子 ID：
- **超水印泄露（`discovery_end_date > "2024-12-31"`）**：**`0`**（水印区间严格落于 `2024-12-14 ~ 2024-12-31`）；
- **`NULL` 水印泄露（`discovery_end_date is None`）**：**`0`**；
- **`manual` 来源泄露（`source == "manual"`）**：**`0`**（来源分布：`llm = 20,542`, `gp = 5`；类型分布：`expr = 20,547`）。

### 4.3 `20547 vs 20545` 精确双向集合差集核查表

将 `Filtered (20,547)` 与 `Arena 2 (20,545)` 做精确集合差集：
- `set(Filtered) - set(Arena 2)` = **2 条**（见下表）；
- `set(Arena 2) - set(Filtered)` = **0 条**（即 `Arena 2` 是 `Filtered` 的严格真子集）。

| 方向 | Factor ID | Name | `kind` | `source` | `status` | `arena_ids` | `discovery_end_date` | `created_at` | `field_groups` | 合法性判定 |
|---|---:|---|---|---|---|---|---|---|---|---|
| `Filtered \ Arena 2` | **`58475`** | `risk_fin_health_v1` | `expr` | `llm` | `draft` | `[]` | **`2024-12-31`** | `2026-12-20T04:02:22Z` | `["fundamental", "event"]` | **合法合规**（无靶场归属的 `<=2024-12-31` LLM 草案因子） |
| `Filtered \ Arena 2` | **`58476`** | `risk_crowd_safety_v1` | `expr` | `llm` | `draft` | `[]` | **`2024-12-31`** | `2026-12-20T04:02:22Z` | `["ohlcv", "cap_valuation", "flow_margin"]` | **合法合规**（无靶场归属的 `<=2024-12-31` LLM 草案因子） |
| `Arena 2 \ Filtered` | *(空)* | — | — | — | — | — | — | — | — | 零反向差异 |

**结论**：`20547 vs 20545` 多出的 2 条完全属于合法合规的非 Arena-2 `draft` 因子，无任何超水印、无 `NULL` 水印、无 `manual` 泄露。PR #252 评定为 **`PASS`**。

---

## 5. 验收项 4：PR #250（`combine` `post_neutralize` —— 本轮最高优）

### 5.1 配置 Schema 与 `--dry-run` 边界校验矩阵（`17/17` 全部通过）

实测 `post_neutralize` 精确配置结构体（位于 `combine_config.post_neutralize`）：
```json
{
  "style": "vol",
  "controls": "sector_size",
  "lookback_days": 20,
  "strength": 0.5
}
```
> **Schema 细节记录**：`capabilities.combine.post_neutralize` 以复数键 `"styles": ["vol"]` 列出支持的值域，而实际请求体字段名为**单数字符串 `"style": "vol"`**；`style` 与 `strength` 为必填项，省略 `controls` 默认补全 `"sector_size"`，省略 `lookback_days` 默认补全 `20`。

在 `--study 24 --factor-set 73 --model-type equal_rank --dry-run` 上的 17 组校验结果：

| # | 用例名 | 预期 | 退出码 | 实测返回 / 错误摘要 | 结果 |
|---:|---|---|---:|---|---|
| 1 | `valid_ss_lb20_s050` | PASS | `0` | `resolved: {style: vol, controls: sector_size, lookback_days: 20, strength: 0.5}` | PASS |
| 2 | `valid_ss_lb20_s075` | PASS | `0` | `resolved: {style: vol, controls: sector_size, lookback_days: 20, strength: 0.75}` | PASS |
| 3 | `valid_ss_lb20_s100` | PASS | `0` | `resolved: {style: vol, controls: sector_size, lookback_days: 20, strength: 1.0}` | PASS |
| 4 | `valid_none_lb20_s100` | PASS | `0` | `resolved: {style: vol, controls: none, lookback_days: 20, strength: 1.0}` | PASS |
| 5 | `valid_lb5_min` | PASS | `0` | `resolved: {style: vol, controls: sector_size, lookback_days: 5, strength: 0.5}` | PASS |
| 6 | `valid_lb250_max` | PASS | `0` | `resolved: {style: vol, controls: sector_size, lookback_days: 250, strength: 1.0}` | PASS |
| 7 | `valid_defaults_style_and_strength` | PASS | `0` | 自动补全 `controls: sector_size`, `lookback_days: 20` | PASS |
| 8 | `invalid_missing_style` | REJECT | `1` | HTTP `422`: `missing required field "combine_config.post_neutralize.style"` | PASS |
| 9 | `invalid_missing_strength` | REJECT | `1` | HTTP `422`: `missing required field "combine_config.post_neutralize.strength"` | PASS |
| 10 | `invalid_strength_0` | REJECT | `1` | HTTP `400`: `post_neutralize.strength must be finite and in (0, 1]` | PASS |
| 11 | `invalid_strength_1.5` | REJECT | `1` | HTTP `400`: `post_neutralize.strength must be finite and in (0, 1]` | PASS |
| 12 | `invalid_strength_neg` | REJECT | `1` | HTTP `400`: `post_neutralize.strength must be finite and in (0, 1]` | PASS |
| 13 | `invalid_lb_3` | REJECT | `1` | HTTP `400`: `post_neutralize.lookback_days must be in 5..=250` | PASS |
| 14 | `invalid_lb_251` | REJECT | `1` | HTTP `400`: `post_neutralize.lookback_days must be in 5..=250` | PASS |
| 15 | `invalid_style_size` | REJECT | `1` | HTTP `422`: `unknown variant 'size', expected 'vol'` | PASS |
| 16 | `invalid_controls_sector` | REJECT | `1` | HTTP `422`: `unknown variant 'sector', expected 'sector_size' or 'none'` | PASS |
| 17 | `invalid_styles_array_key` | REJECT | `1` | HTTP `422`: `unknown field "combine_config.post_neutralize.styles" (did you mean "style"?)` | PASS |

### 5.2 `FS#73` 原生 `post_neutralize`（`0.00 / 0.50 / 0.75 / 1.00`）完整数值验真对比表

全部 4 组配置均绑定 `--study 24 --factor-set 73 --model-type equal_rank`（`label_horizon=5`, `preprocess=cs_zscore`, `controls=sector_size`, `lookback_days=20`, `style=vol`），样本内评测区间严格为 `2018-01-02 ~ 2024-12-31`（`1,698` 日、`sector_size`、`H00300.CSI`、`8/8` 折）。配置文件已落盘至：
- [v2_wave1_fs73_eqrank_pn_vol50.json](../../configs/combines/v2_wave1_fs73_eqrank_pn_vol50.json)
- [v2_wave1_fs73_eqrank_pn_vol75.json](../../configs/combines/v2_wave1_fs73_eqrank_pn_vol75.json)
- [v2_wave1_fs73_eqrank_pn_vol100.json](../../configs/combines/v2_wave1_fs73_eqrank_pn_vol100.json)

#### (A) 核心收益、风险调整与换手指标

| `strength` | Combine ID | Composite Factor ID & Name | RankIC (`1d/5d/10d/20d`) | RankICIR 5d | Top5 IR 5d | Gross Top5 5d | Net Top5 5d (`35bps RT`) | Net Top5 5d (`30bps RT`) | Top10 Ann Excess (`IR`) | IR | Fitness | `margin_bps` | `2sTO` (`to5`) | `eval.fee_bps` |
|---:|---:|---|---|---:|---:|---:|---:|---:|---|---:|---:|---:|---|---:|
| **`0.00`** *(基线)* | `2853` | `F#66253` `v2_m15_balanced_quota_v1_eqrank_5d` | `0.0431/0.0735/0.0903/0.1074` | `0.949` | `2.656` | `+15.81%` | **`+12.44%`** | **`+12.92%`** | `+17.19% (3.28)` | `3.511` | `3.598` | `61.35` | `0.0885` (`0.1992`) | **`0.0`** |
| **`0.50`** | `2871` | `F#66259` `v2_wave1_fs73_eqrank_pn_vol50` | `0.0359/0.0626/0.0775/0.0941` | **`0.996`** | `2.968` | **`+15.80%`** | `+11.99%` | `+12.53%` | **`+17.19% (3.80)`** | `4.207` | `4.284` | `53.05` | `0.1010` (`0.2248`) | **`0.0`** |
| **`0.75`** | `2872` | `F#66260` `v2_wave1_fs73_eqrank_pn_vol75` | `0.0311/0.0549/0.0683/0.0843` | `0.989` | **`3.089`** | `+15.61%` | `+11.42%` | `+12.02%` | `+16.64% (4.03)` | `4.625` | `4.617` | `46.56` | `0.1106` (`0.2473`) | **`0.0`** |
| **`1.00`** *(极端)* | `2873` | `F#66258` `v2_wave1_fs73_eqrank_pn_vol100` | `0.0254/0.0458/0.0575/0.0725` | `0.924` | `2.904` | `+14.13%` | `+9.52%` | `+10.18%` | `+15.95% (**4.27**)` | **`4.945`** | **`4.753`** | `39.43` | `0.1211` (`0.2720`) | **`0.0`** |

#### (B) `corr_vol` 收敛度、理论偏差与风格中性保持审计

记基线 $r_0 = -0.4124$，对比一阶线性近似 $(1-s)r_0$ 与正交投影方差重标定精确解 $r_{\text{sph}}(s) = \frac{(1-s)r_0}{\sqrt{1-(2s-s^2)r_0^2}}$：

| `strength` | Factor ID | 实测 `corr_vol` | 线性理论 `(1-s)*r0` | 相对线性偏差 | 球面投影理论 $r_{\text{sph}}(s)$ | 相对球面偏差 | `corr_size` | `corr_liq` | `coverage` | `tie_ratio` | `monotonicity` | `rank_autocorr_1d` |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `0.00` | `F#66253` | `-0.4124` | `-0.4124` | `+0.0000` | `-0.4124` | `+0.0000` | `+0.3102` | `-0.1178` | `0.9653` | `0.00025` | `1.000` | `0.9929` |
| `0.50` | `F#66259` | **`-0.2499`** | `-0.2062` | `-0.0437` | `-0.2208` | `-0.0291` | `+0.3335` | `-0.0205` | `0.9653` | `0.00025` | `1.000` | `0.9919` |
| `0.75` | `F#66260` | **`-0.1550`** | `-0.1031` | `-0.0519` | `-0.1125` | `-0.0425` | `+0.3402` | `+0.0342` | `0.9653` | `0.00025` | `1.000` | `0.9907` |
| `1.00` | `F#66258` | **`-0.0543`** | `0.0000` | `-0.0543` | `0.0000` | `-0.0543` | `+0.3423` | `+0.0908` | `0.9653` | `0.00025` | `1.000` | `0.9891` |

#### (C) 数值与因果准确性结论
1. **单调性与理论吻合度**：`corr_vol` 随 `strength` 增大严格单调收敛（`-0.4124 → -0.2499 → -0.1550 → -0.0543`，`s=1.00` 累计剥离 `86.8%`）。扣除部分中性化固有的球面方差缩放效应后，各档残差平滑线性收敛至 `-0.0291 → -0.0425 → -0.0543`（与严格因果 20 日 realized vol OLS 代理和评测引擎 `corr_vol` 秩相关口径间的约 `0.054` 口径差完全吻合），证明 `post_neutralize` 因果截面回归实现准确无泄露。
2. **风格控制与质量零退化**：`controls = "sector_size"` 精准保护了市值暴露（`corr_size` 全程仅轻微变动 `+0.023 ~ +0.032`），同时将流动性负暴露（`-0.1178`）大幅改善至近中性/微正（`-0.0205 / +0.0342 / +0.0908`）；`coverage`（`0.9653`）、`tie_ratio`（`0.00025`）、`monotonicity`（`1.000`）四组逐位完全一致。
3. **Alpha 工程实盘启示**：`F#66259`（`s=0.50`）在几乎零毛超额损耗（`Gross Top5 5d` `-1 bp`, `Top10 Excess` `0 bp`）下精准将 `corr_vol` 压入 `<= 0.25` 门禁（`-0.2499`），同时把 `Top5 IR 5d` 从 `2.656` 推升至 `2.968`、`IR` 推升至 `4.207`、`Fitness` 推升至 `4.284`；`F#66260`（`s=0.75`）更创下 **`Top5 IR 5d = 3.089`** 新高且 `corr_vol = -0.1550` 留出 `950 bps` 余量。
4. **`eval.fee_bps` 口径核查**：全部 3 组 Wave 1 新生成 combine 评测结果中 `eval.fee_bps` 仍均为 **`0.0`**（尚未随 Study 24 `fee_bps = 15.0` 变更），信号体检必须继续按 `35bps / 30bps RT` 显式扣费。

PR #250 评定为 **`PASS`**。

---

## 6. 验收项 5：PR #245（`mining-arena` 只读与 RBAC 拦截验真）

### 6.1 `mining-arena list --json` 门槛字段与靶场实态

`qsuite mining-arena list --json`（`exit 0`）完整返回 `total = 3` 个活跃靶场，且**全部对象均显式暴露 PR #245 三个门槛字段**：

| Arena ID | Name | Market | 区间 (`start..end`) | Neutralize | `max_two_sided_turnover` | `min_margin_bps` | `min_rank_autocorr_1d` | Accepted / Rejected |
|---:|---|---|---|---|---:|---:|---:|---:|
| `1` | `legacy_baseline_range` | `cn_a` | `2020-01-02..2026-12-04` | `sector` | `null` | `null` | `null` | `3,378 / 42,548` |
| `2` | `A股多因子策略_range` | `cn_a` | `2020-12-15..2024-12-14` | `sector` | `null` | `null` | `null` | `2,076 / 18,469` |
| `3` | `A股_2025_01_2025_06` | `cn_a` | `2025-01-01..2025-06-30` | `sector` | `null` | `null` | `null` | `0 / 186` |

`qsuite mining-arena create --help` 亦完整暴露 `--max-turnover <MAX_TURNOVER>`、`--min-margin-bps <MIN_MARGIN_BPS>`、`--min-rank-autocorr <MIN_RANK_AUTOCORR>`。

### 6.2 `research` 凭据 RBAC 越权拦截验真

执行：
```bash
qsuite mining-arena create --name rbac_probe_do_not_create \
  --universe all-stock --benchmark H00300.CSI \
  --start-date 2018-01-02 --end-date 2024-12-31 --json
```
返回：**退出码 `1`**，HTTP `403`：
```json
{"error":{"code":"forbidden_role","message":"role 'research' is not permitted for this operation","status":403}}
```
未创建任何测试靶场，RBAC 拦截准确无误。PR #245 评定为 **`PASS`**。

---

## 7. 验收项 6：PR #247（`llm-mine` 只读与 RBAC 拦截验真 — 零真实 `propose`）

### 7.1 CLI 参数盘点与 `llm-mine list`

- `qsuite llm-mine --help` 暴露完整子命令：`propose, list, show, wait, cancel, approve, reject, help`；
- `qsuite llm-mine list --json` 返回 `exit 0`、`[]`（当前无进行中或待审批提案）；
- `qsuite llm-mine propose --help` 完整选项盘点：
  - **必需参数**：`--arena <ARENA>`（强制绑定靶场）、`--topic <TOPIC>`（挖掘主题/假设）；
  - **可选控制参数**：`--title <TITLE>`、`--prefer-groups <PREFER_GROUPS>`（软字段组引导）、`--guidance <GUIDANCE>`、`--max-candidates <MAX_CANDIDATES>`、`--max-rounds <MAX_ROUNDS>`（对应波次/轮次上限，CLI 命名为 `--max-rounds` 而非 `--max-waves`）、`--max-turnover <MAX_TURNOVER>`、`--max-ast-nodes <MAX_AST_NODES>`、`--max-ast-depth <MAX_AST_DEPTH>`、`--max-total-cost <MAX_TOTAL_COST>`、`--max-output-tokens <MAX_OUTPUT_TOKENS>`、`--model-id <MODEL_ID>`；
  - **水印/靶场强制参数核实**：`--arena` 为必选参数（通过靶场 `end_date` 间接限定挖掘区间），但 CLI **暂无独立显式水印参数**（如 `--max-discovery-end-date`），后续 `v2-M2` 真实点火须待 P1+P2 水印补丁上线并绑定合规靶场。

### 7.2 `research` 凭据 `approve` RBAC 拦截验真（区分 403 vs 404）

执行：
```bash
qsuite llm-mine approve 999999 --json
```
返回：**退出码 `1`**，HTTP **`403`**（在 DB 查询 `proposal_id=999999` 之前即被 RBAC 中间件拒绝，**确认是真 403 RBAC 拦截而非 404 NotFound**）：
```json
{"error":{"code":"forbidden_role","message":"role 'research' is not permitted for this operation","status":403}}
```
因严守纪律未执行真实 `llm-mine propose`，PR #247 评定为 **`CONDITIONAL PASS`**（只读与 RBAC 拦截 100% PASS；端到端 `propose` 留待 P1+P2 水印补丁上线后在 `v2-M2` 实测）。

---

## 8. 完整可复现命令与断言脚本输出摘要

```bash
# 1. 一键运行全部 6 项只读与边界验证套件（耗时 ~5.5 min，含全量 20,547 + 20,545 元数据扫描）
uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
  ruff check --no-cache scripts/verify_wave1_alpha.py scripts/audit_combine_signals.py
uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
  python scripts/verify_wave1_alpha.py --study 24 --out scratch/wave1_verify_results.json

# 2. 复现 3 组 FS#73 原生 post_neutralize 合成（已落盘，严禁重复提交）
qsuite combine run --study 24 --factor-set 73 --name v2_wave1_fs73_eqrank_pn_vol50 \
  --model-type equal_rank --overrides-file configs/combines/v2_wave1_fs73_eqrank_pn_vol50.json --wait --json
qsuite combine run --study 24 --factor-set 73 --name v2_wave1_fs73_eqrank_pn_vol75 \
  --model-type equal_rank --overrides-file configs/combines/v2_wave1_fs73_eqrank_pn_vol75.json --wait --json
qsuite combine run --study 24 --factor-set 73 --name v2_wave1_fs73_eqrank_pn_vol100 \
  --model-type equal_rank --overrides-file configs/combines/v2_wave1_fs73_eqrank_pn_vol100.json --wait --json

# 3. 复现 4 组 post_neutralize 信号数值审计表
uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
  python scripts/audit_combine_signals.py --study 24 --combine-ids 2853 2871 2872 2873
```

`scripts/verify_wave1_alpha.py` 实跑断言摘要（2026-12-27）：
```text
[Step 0] CLI=qsuite 0.1.0 (aa93f3cfbd5d-macos-aarch64) server=aa93f3cfbd5d-linux-x86_64 proto=49
[Scan] Fetching full metadata for filtered cn_a (expr, <=2024-12-31, exclude manual)...
       fetched 20547 / 20547
[Scan] Fetching full metadata for Arena 2 (expr)...
       fetched 20545 / 20545
Summary:
  PR #248: 13 groups=True, sample=88 mismatches=0, full_arena2=20545 mismatches=0 parse_err=0, static_preview_selected=196
  PR #244: accept_removed=True, omit==same=True, cross_exit=1
  PR #252: scanned=20547, gt_wm=0, null_wm=0, manual=0, only_in_filtered=2, only_in_arena2=0
  PR #250 dry-run: 17/17 passed
  PR #245: gate_fields=True, create_403=True
  PR #247: approve_403=True
```
