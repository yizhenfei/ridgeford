# v2-M2 GP Wave 1 实验报告与 P1 故障复现单（Arena 4）

- **实验范围**：`Arena 4`（`cn_a_sector_size_2018_2024`，`2018-01-02..2024-12-31`，`neutralize = "sector_size"`，`fee_bps = 15.0`，`all-stock`，`H00300.CSI`）
- **平台快照**：`server_version = 0.1.0`，`build_id = 34767852d2f4-linux-x86_64`，`protocol_version = 50`，`auth.role = research`
- **隔离与盲态合规**：零 `Study 22/23/24/25` 写入；零 `Arena 1 / 3` `eval` 读取；零 `>= 2025-01-01` 样本外数据；零手写 Alpha 表达式；未打断 `Arena 4` 并跑的 Wave 5r2 LLM 任务（`task 3355..3362`）；严格按 `source == "gp"` / `origin == "gp"` 过滤，落盘快照 [`docs/experiments/data/v2_m2_gp_wave1_snapshot.json`](data/v2_m2_gp_wave1_snapshot.json) 已通过递归零 `"eval"` 键硬断言。

---

## 一、核心结论与假设 GP-1 裁决

| 审计维度 | 实证结果 | 裁决状态 |
| :--- | :--- | :--- |
| **假设 GP-1 总体裁决** | 阶段 1 `30×3` 冒烟（`task_id = 3363`）在完成全部 3 代进化、`gp_screening`、`42/42` 次 `EvalCandidates` 与 `CurateScreen` 后，于最后一步 `gp_finalizing → ExactDedup` 触发服务端致命报错 `factor warmup of 200 days exceeds context maximum of 110 days`，导致整次运行 `status = failed`（`866.38 core-secs`、`34m 32s` 耗时清零，`total_accepted = 0`）。按 Step B 硬熔断开关与协调者指令，**立即中止阶段 2 三路 `80×10`**。 | **BLOCKED（P1 平台缺陷阻断，待苏禾抢修后复测）** |
| **① 冒烟稳定性与新旧枚举名** | 历史上 `2026-12-23` `Arena 2` 9/10 次 `worker disconnected` **未复现**（`0` 次断连）；但 `34767852d2f4` 服务端**拒绝** `capabilities.factor_dsl` 新枚举名（`fundamental` 返 `HTTP 422`），仅接受旧 GP 枚举名（`financial_report / daily_basic / price_volume / events / money_flow / margin_trading / intraday / ownership`），且 `ExactDedup` 在 110d 上下文预热上限处 100% 崩溃。 | **无断连，但存在 P1 `ExactDedup` 崩溃 + P2 枚举脱节** |
| **② 物理 `field_groups` 零泄露与剪枝表现** | 已落库的 `36` 条阶段 1 精英 AST 中，物理字段族系泄露率为 **`0 / 36`（`0.0%`）**（`0` 个 `intraday / event / flow_margin / ownership / benchmark`）；`22 / 36`（`61.1%`）携带显式 LLM 父本谱系，平均复杂度由父本 `10–12` steps 压缩至 `mean_ast_nodes = 6.0`（`3..15`）。但其中 `4 / 40` 个通过 Gate 1 + Window Probe + CurateScreen 的精英（`elite_index = 17, 18, 24, 37`）在 `ExactDedup` 阶段被整批丢弃，最终 `Accepted = 0`、`RejF (quality_failed) = 35`、`val_failed = 1`。 | **物理零泄露 PASS；Accepted=0（被 P1 崩溃截断）** |
| **③ 风格合规度分布（`corr_vol / corr_size / corr_liq`）** | 由于 `ExactDedup` 崩溃导致 `4` 个达标精英未能入库，且 `mining-arena rejections --origin gp` 的 `summary_json` **缺失** `corr_vol / corr_size / corr_liq / ir / margin_bps / two_sided_turnover` 字段，本轮尚无法对 GP 子代风格退化给出终局定量裁决；但从已落库的 `22` 个正向 `gate1_failed` 精英可见高换手漂移征兆：`21/22` 触发 `low_portfolio_ir / low_fitness / unstable_periods`，`19/22` 触发 `low_turnover_margin`，`13/22` 触发 `high_turnover`（GP 剪枝拆除了 LLM 父本的慢平滑与 `circ_cap` 稳定项，`rank_autocorr_1d` 由父本 `0.998–1.000` 降至 `0.92–0.97`）。 | **待复测（数据被 P1 崩溃与日志缺口阻断）** |
| **④ 可对接 `Study 24` 的 Tier 1 GP 新星** | **`0` 个**（本轮 `Arena 4` GP 因子增量 `+0`，`origin == "gp"` 拒收增量 `+35`）。 | **暂无可交付因子** |

---

## 二、Pre-Flight 基线与三路已核验父本种子盘点

### 2.1 运行前 `Arena 4` GP 基线（严格过滤）

| 指标 | 运行前基线 | 运行后终态 | 精确差分 |
| :--- | :---: | :---: | :---: |
| `Arena 4` Accepted LLM 因子数（`discovery_end_date <= 2024-12-31`） | `128` | `128`（并行 Wave 5r2 不混入） | — |
| 其中单窗口参数 `> 110` 天的 Accepted LLM 因子数 | **`66 / 128`（`51.6%`）** | `66 / 128` | — |
| `Arena 4` `source == "gp"` 因子数 | `0` | `0` | **`+0`** |
| `Arena 4` `origin == "gp"` 拒收记录数 | `0` | `35`（`quality_failed: 35`） | **`+35`** |
| `Arena 4` `max_factor_id` | `69661` | — | — |

### 2.2 三路已核验 LLM 父本种子（全部满足 `source == "llm"`、`discovery_end_date == "2024-12-31"`、`corr_size >= +0.15`）

> **显式剔除项**：候选名单中的 `F#68781` 因 `corr_size = +0.117 < +0.15` 剔除；`F#67447` 因表达式引用 `bench_close`（`benchmark` 族系，超出腿 B 字段空间）剔除。经 AST 全字段核查，腿 B 所有已核验种子均**零引用** `margin_trading` 与 `ownership` 字段，故阶段 2 腿 B 物理配置仅需 `["events", "daily_basic", "money_flow", "price_volume"]`。

| 路线 | 对应旧 GP 枚举映射 | 已核验种子 `factor_id`（`Track 1` / `Full 3D` 覆盖） | 核心区间（`corr_vol` / `corr_size` / `IR` / `margin_bps` / `2sTO`） |
| :--- | :--- | :--- | :--- |
| **腿 A**（阶段 1 冒烟与拟议 GP-W1-A） | `["financial_report", "daily_basic", "price_volume"]` | `69070`（Full 3D）, `68742`, `68511`, `67210`, `67655`, `67016`（`6/6` Track 1） | `vol -0.250..-0.135`，`size +0.263..+0.454`，`IR 0.895..1.811`，`mbps 16.3..84.3`，`2sTO 0.0135..0.0637` |
| **腿 B**（拟议 GP-W1-B，零 `fundamental/intraday`） | `["events", "daily_basic", "money_flow", "price_volume"]` | `67341`, `67518`, `68846`, `66300`（Full 3D）, `68748`, `68801`, `68884`（`4/7` Track 1） | `vol -0.334..-0.087`，`size +0.280..+0.617`，`IR 0.928..1.740`，`mbps 25.3..137.6`，`2sTO 0.0136..0.0546` |
| **腿 C**（拟议 GP-W1-C，零 `fundamental`） | `["intraday", "price_volume", "daily_basic"]` | `68388`, `68301`, `68484`, `68679`, `68719`（`3/5` Track 1） | `vol -0.388..-0.210`，`size +0.393..+0.590`，`IR 0.837..1.048`，`mbps 14.6..48.8`，`2sTO 0.0193..0.0679` |

---

## 三、阶段 1 冒烟实测、负号拦截专项核查与 P1 故障复现证据

### 3.1 尝试 1：新枚举名 `HTTP 422` 契约脱节复现（FRIC-GP-2）

- **命令**：`qsuite gp start --arena 4 --config configs/gp/v2m2_gp_w1_smoke_30x3.json --name v2m2_gp_w1_smoke_30x3 --json`（`space.field_groups = ["fundamental", "cap_valuation", "ohlcv"]`）
- **实际响应（`HTTP 422`）**：

```json
{
  "error": {
    "code": "invalid_json",
    "field": "config.space.field_groups[0]",
    "message": "invalid field \"config.space.field_groups[0]\": unknown variant `fundamental`, expected one of `price_volume`, `daily_basic`, `money_flow`, `margin_trading`, `financial_report`, `events`, `intraday`, `ownership`",
    "status": 422
  }
}
```

- **结论**：`capabilities.factor_dsl.builtin_fields` 已统一迁移至新规范名（`ohlcv / cap_valuation / fundamental / event / flow_margin / intraday / ownership`），但 GP 后端反序列化仍停留在 8 个旧变体；经协调者批准切换旧枚举 `["financial_report", "daily_basic", "price_volume"]` 后立即成功入队。

### 3.2 尝试 2：`task_id = 3363`（`v2m2_gp_w1_smoke_30x3`）全生命周期与 P1 崩溃证据（FRIC-GP-1）

- **任务元数据**：`run_id = 3363`，`task_id = 3363`，配置文件 [`configs/gp/v2m2_gp_w1_smoke_30x3.json`](../../configs/gp/v2m2_gp_w1_smoke_30x3.json)，`created_at = 2026-12-27T11:44:33Z`，`finished_at = 2026-12-27T12:19:05.58Z`（墙钟 `34m 32s`，`core_secs = 866.38`）。
- **逐代演化轨迹**（全部 3 代零断连完成）：

| Generation | `evaluated_count` | `viable_count` | `dedup_skipped` | `hall_of_fame_count` | `best_fitness` | `best_train_icir` | `median_train_icir` | `mean_ast_nodes` | `mean_ast_depth` | `elapsed_ms` |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `0` | `30` | `20` | `7` | `20` | `6.394` | `+6.394` | `3.128` | `7.43` | `3.47` | `114,375` |
| `1` | `30` | `27` | `9` | `40` | `7.234` | **`-7.234`** | `3.672` | `5.50` | `3.20` | `309,845` |
| `2` | `30` | `29` | `16` | `40` | `7.234` | **`-7.234`** | `4.915` | `5.87` | `3.50` | `166,646` |

- **计算子阶段计数器（`biz_counters.compute`）——锁定 P1 崩溃点在 `ExactDedup`**：

| 计算算子 | `attempts` | `failures` | `compute_core_secs` | `peak_reserved_bytes` | 实证解读 |
| :--- | :---: | :---: | :---: | :---: | :--- |
| `EvalGpBatch` | `19` | `1`（自动重试恢复） | `270.92` | `3.03 GB` | `gp_screening` `chunk_start=19` 满 300s 失败一次并触发 `work_units=10` 内存/worker 振荡 ~6.5 分钟，但最终自动恢复，**未断连** |
| `EvalCandidates` | `42` | **`0`** | `581.53` | `604.9 MB` | 所有候选与窗口探测均在完整 `Arena 4` 上下文成功评测，**零报错** |
| `CurateScreen` | `1` | **`0`** | `0.23` | `90.9 MB` | 通过 Gate 1 与 Window Probe 的 4 个精英（`idx = 17, 18, 24, 37`）顺利通过粗筛 |
| **`ExactDedup`** | **`1`** | **`1`（致命崩溃）** | **`13.70`** | **`432.8 MB`** | **直接抛出 `factor warmup of 200 days exceeds context maximum of 110 days`，导致整次 `task 3363` 状态转 `failed`（`event_id = 56729`），4 个达标精英全部丢失！** |

- **P1 根因精准定位**：
  1. `EvalCandidates`（42/42 成功）与 `CurateScreen`（1/1 成功）均无任何预热期报错，说明 4 个幸存 GP 精英在完整 `Arena 4`（`2018-01-02..2024-12-31`）中合法有效。
  2. 进入 `ExactDedup` 时，平台为了计算幸存 GP 因子与 `Arena 4` 既有已入库因子之间的精确横截面秩相关性，构造了一个最大预热期硬上限仅 **`110` 天**的短窗口上下文（对应 `dedup_gate.sample_days = 60` + 预热缓冲）。
  3. 然而 `Arena 4` 当前 128 个已入库 LLM 因子中，**`66 / 128`（`51.6%`）单滚动窗口参数即 `> 110` 天**（最高 `245–250` 天，且 `F#69070` `history=190 + smooth=17`、`F#67863 / F#67039 / F#66769 / F#66567` 嵌套窗口和恰好 `= 200` 天）。`ExactDedup` 在 110d 上下文中计算既有因子（或长窗口嵌套因子）时直接触发 `factor warmup of 200 days exceeds context maximum of 110 days`，且**未对单因子容错降级而是直接将整次 GP 任务置为 `failed`**。
  4. **阻断性判断**：在 `ExactDedup` 上下文预热上限未放宽至覆盖 Arena 既有因子最大预热期（建议 `>= 300` 天或按池内因子 `max_warmup` 动态扩窗，同时对单候选异常做单条隔离而非崩掉整次 run）之前，**任何在 `Arena 4` 上产生 `>= 1` 个 Gate 1 幸存因子的 GP 任务都将 100% 确定性复现该崩溃**。

### 3.3 负号精英拦截、Hall of Fame 挤占与配置开关专项核查（回应林溪 3 项关注点）

1. **终态拦截核验（`auto_flip_sign: false` 是否零翻号、零泄露）**：
   - 全部 `40` 个 Hall of Fame 精英中，`36` 条已落库（`17 gate1_failed` + `18 window_probe_failed` + `1 val_failed`），剩余 `4` 条（`idx = 17, 18, 24, 37`）因进入 `ExactDedup` 崩溃未落库。
   - 已落库的 `14` 个负号精英（`train_icir < 0`，含榜首 `idx=0, train_icir=-7.234, val_icir=-10.278`）：
     - `7` 个终止于 `gate1_failed`（`idx = 0, 5, 15, 20, 21, 35, 38`）；
     - `6` 个终止于 `window_probe_failed`（`idx = 7, 8, 10, 14, 19, 23`），且其 `diagnostic_json.gate1.passed` 全部为 `false`（全部命中 `weak_rank_ic / low_rank_ic_ir / low_rank_ic_t_stat / poor_monotonicity`）；
     - `1` 个终止于 `val_failed`（`idx = 27`，`train_icir = -3.870, val_icir = -1.205`）。
   - **结论**：`quality_gate.auto_flip_sign: false` **100% 严格生效**，**`0` 个负号精英被翻号或泄露进入 `Accepted`**。
2. **Hall of Fame 挤占与算力浪费量化**：
   - 在已落库的 `36` 条精英中，正向 `22` 条（`61.1%`）、负向 **`14` 条（`38.9%`）**；按全量 `40` 个 HoF 席位计，负向精英至少挤占 **`>= 35.0%`** 席位，且占据 **`#0` 榜首**及前 11 席中的 **`5` 席**（`idx = 0, 5, 7, 8, 10`）。
   - 更严重的是，上述 `6` 个已经因负号在 `gate1` 明确失败的精英（`idx = 7, 8, 10, 14, 19, 23`），在 `gp_finalizing` 中**仍被继续执行了 3 个邻域窗口的 `window_probe`**，额外浪费 **`18` 次全量 `EvalCandidates`** 算力（占全任务 42 次 `EvalCandidates` 的 `42.9%`！）。
3. **配置开关核查（`34767852d2f4` `GpConfig` 完整结构）**：
   - 核查服务端在 `task 3363` 回显的规范序列化 `config_json` 全量字段（`seed / space / evolution / split / fitness / window_probe / quality_gate / dedup_gate`）以及 `qsuite gp start --help`、`qsuite capabilities --json`：
   - **确认不存在**任何 `fitness` 符号约束、`positive_only` 适应度开关或 Hall of Fame 正向过滤参数；`auto_flip_sign: false` 仅存在于 `quality_gate` 中且只在 `gp_finalizing` 生效。
   - **额外 schema 发现**：服务端 `quality_gate` 隐含字段 `min_rank_autocorr_1d`（未显式传参时默认继承 Arena 4 的 `0.75`，与 `fitness.min_rank_autocorr = 0.82` 为两个独立字段）；未来阶段 2 复测时应在 `quality_gate` 中同步显式设置 `min_rank_autocorr_1d`（且建议收紧 `fitness.min_rank_autocorr >= 0.96` 与更高 `turnover_penalty` 以抑制剪枝向高换手漂移）。

---

## 四、平台 / CLI / GP 摩擦与缺陷清单（按优先级报苏禾）

| 编号 | 级别 | 摩擦 / 缺陷简述 | 精确复现证据与修复建议 |
| :--- | :---: | :--- | :--- |
| **FRIC-GP-1** | **P1-BLOCKER** | **`ExactDedup` 110d 预热上限崩溃整次 GP 任务** | `task 3363`（`Arena 4`）`ExactDedup` 报 `factor warmup of 200 days exceeds context maximum of 110 days`，4 个幸存精英与 `866.4 core-secs` 清零。**建议**：`ExactDedup` 按对比池最大预热期动态扩展上下文（至少 `>= 300d`），且单因子校验异常应仅跳过该因子而非中止整次 GP run。 |
| **FRIC-GP-2** | **P2-SCHEMA** | **GP `space.field_groups` 拒绝 `capabilities.factor_dsl` 新规范枚举名** | 传 `["fundamental", "cap_valuation", "ohlcv"]` 返 `HTTP 422`，要求旧名 `financial_report / daily_basic / price_volume / events / money_flow / margin_trading / intraday / ownership`。**建议**：服务端兼容新旧别名，并把 `gp` config schema 暴露进 `qsuite capabilities --json`。 |
| **FRIC-GP-3** | **P2-EFFICIENCY** | **`auto_flip_sign: false` 下进化与 HoF 仍按 `\|train_icir\|` 择优** | 负向精英挤占 `14/36`（`38.9%`）已落库 HoF 席位与榜首 `#0`（`-7.234`），且无 `positive_only` 开关。**建议**：当 `quality_gate.auto_flip_sign == false` 时，`gp_evolving` 与 HoF 默认仅对正向 `train_icir > 0` 赋分（或提供 `fitness.positive_only: bool`）。 |
| **FRIC-GP-4** | **P2-EFFICIENCY** | **`gp_finalizing` 对已因负号失败 Gate 1 的精英继续跑 `window_probe`** | `idx = 7, 8, 10, 14, 19, 23` 在 `gate1.passed = false`（负号）后仍触发 `18` 次无效 `EvalCandidates`。**建议**：`auto_flip_sign == false` 且主窗口 `rank_ic <= 0` 或 `gate1` 因符号失败时直接短路跳过 `window_probe`。 |
| **FRIC-GP-5** | **P3-OBSERVABILITY** | **`mining-arena rejections --origin gp` 缺失风格与收益核心指标** | `35` 条 GP 拒收的 `summary_json` 仅含 `gate1 / window_probe` 布尔与失败原因，缺失 `corr_vol / corr_size / corr_liq / ir / margin_bps / two_sided_turnover / top5_ann_excess_5d`，无法做被拒精英的风格退化归因。 |
| **FRIC-GP-6** | **P3-SCHEDULING** | **`EvalGpBatch` 300s 失败重试升级 `work_units: 1 → 10` 引发 6.5 分钟等待振荡** | `task 3363` `gp_screening` `chunk_start=19` 在 `11:55:06 → 12:00:06` 失败后重试参数变为 `work_units=10, estimated_memory_mb=0`，在 `wait=memory` 与 `wait=worker` 间连续抖动 6.5 分钟后才调度执行。 |

---

## 五、复现与离线验收命令

```bash
# 1. 从采集数据重建脱敏快照（内建递归零 "eval" 键硬断言）
uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
  python scripts/audit_v2_m2_gp_wave1.py --run-id 3363 \
  --out docs/experiments/data/v2_m2_gp_wave1_snapshot.json

# 2. 静态检查与离线确定性单测
uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
  ruff check --no-cache scripts/audit_v2_m2_gp_wave1.py tests/test_gp_wave1_audit.py
uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
  pytest -q tests/test_gp_wave1_audit.py
```
