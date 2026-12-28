# v2-M1 实验报告：正式课题 `ridgeford_abs_v2` 建档、跨族系配额双对照因子集（`V1-A` vs `V1-B`）与样本内冻结信号包体检

- **实验日期**：2026-12-26 ～ 2026-12-27
- **绑定课题**：Study `24`（`ridgeford_abs_v2`），`all-stock`、`H00300.CSI`（沪深 300 全收益）、`sector_size`、`exec_price = open`、`min_list_days = 60`、`fee_bps = 15.0`、`rolling_continuation`、`ignore_discovery_watermark = false`、`is_default = false`
- **样本内区间**：全流程严格限定于 Segment 1（`2018-01-02 ~ 2024-12-31`，`1,698` 个交易日）
- **样本外状态**：Segment 2（`2025-01-02 ~ null`）全程严格 **`LOCKED`（`unlocked_at = null`）**，零解锁、零查询、零引用任何 `>= 2025-01-01` 数据
- **核心纪律合规**：严格遵循 [docs/research-discipline.md](../research-discipline.md) 与 [docs/v2-absolute-return-blueprint.md](../v2-absolute-return-blueprint.md)——
  - **课题隔离**：未传 `--set-default`，`.qsuite.toml` 全程零修改；全部 `qsuite` 命令显式绑定 `--study 24`；对 `Study 22` 零写操作、零触碰；
  - **零手写与空表隔离**：`exclude_sources: ["manual"]`、`exclude_field_groups: ["ownership", "etf"]`、`max_discovery_end_date: "2024-12-31"`；`factor-set` spec 显式省略 `neutralize` 以继承 Study `24` 的 `sector_size`；未调用已废弃的 `qsuite factor-set accept`；
  - **严格因果**：滚动监督合成 `ic_ir_linear` 显式设置 `embargo_days = 6`（满足 `>= label_horizon + 1`）。

---

## 0. Step 1：`ridgeford_abs_v2`（Study `24`）建档与 10 项草稿门禁强验真

在确认远端不存在同名课题后，按 PM 批复规格创建 Study `24`（`ridgeford_abs_v2`），并在提交任何后续任务前运行脚本对 `qsuite study show 24 --json` 执行逐项强断言，**10/10 项全部通过**：

| 序号 | 门禁断言项 | 实测返回值 | 判定 |
|---:|---|---|---|
| 1 | `universe == "all-stock"` | `"all-stock"` | **PASS** |
| 2 | `benchmark == "H00300.CSI"` | `"H00300.CSI"` | **PASS** |
| 3 | `neutralize == "sector_size"` | `"sector_size"` | **PASS** |
| 4 | `fee_bps == 15.0` | `15.0` | **PASS** |
| 5 | `holdout_policy == "rolling_continuation"` | `"rolling_continuation"` | **PASS** |
| 6 | `ignore_discovery_watermark == false` | `false` | **PASS** |
| 7 | `current_segment_seq == 1` | `1` | **PASS** |
| 8 | `Seg1 == 2018-01-02..2024-12-31` | `"2018-01-02"` .. `"2024-12-31"` | **PASS** |
| 9 | `Seg2 == 2025-01-02..null` 且 `unlocked_at == null` | `"2025-01-02"` .. `null`, `unlocked_at: null` | **PASS** |
| 10 | `is_default == false` | `false`（`.qsuite.toml` 未修改） | **PASS** |

---

## 1. Step 0 实证：`auto_import_global` 激活 Era 1 历史池与 `GAP-V2-1` 非阻塞判定

### 1.1 问题背景（来自前序只读池体检 `GAP-V2-1`）

前序纯只读体检发现，合规存量主池 `Arena 2`（`20,545` 条非手写表达式因子）存在两代评测断层：**Era 1 历史池（`id <= 58,468`，`13,162` 条，集中了 `98.7%` 基本面与 `96.3%` 资金筹码因子）** 在 Arena 2 表中缺失 `corr_vol / corr_size / corr_liq / rank_ic_5d / top5_ir_5d / coverage`，而 **Era 2 新池（`id >= 58,477`，`7,383` 条）** `97.0%` 为日内微结构浪潮产物。亟需在正式 `v2-M1` 实跑中验证：`rolling.auto_import_global: true` 究竟是跳过 Era 1，还是按 Study `24` 口径重算并激活 Era 1？

### 1.2 Study `24` 实际导入与两套因子集入选实证

在完成 `FS#69`（`V1-A`）与 `FS#70`（`V1-B`）构建后，审计 `qsuite study show 24 --json`、`qsuite factor list --study 24 --limit 200 --json` 与 `scripts/audit_factor_set.py` 全量结果如下：

| 统计维度 | Study `24` 已入库表达式池 | `FS#69` (`V1-A` 无配额) | `FS#70` (`V1-B` 跨族系配额) |
|---|---:|---:|---:|
| 课题全局同步态势 | `evaluated_expr_count = 114` / `pending_sync_count = 18,072` / `firewall_blocked_count = 37,578` | `106` 去重 / `288` 席位 | `106` 去重 / `288` 席位 |
| **Era 1（`id <= 58,468`）去重因子数（占比）** | **`78`（`68.4%`）** | **`72`（`67.9%`）** | **`75`（`70.8%`）** |
| **Era 2（`id >= 58,477`）去重因子数（占比）** | `36`（`31.6%`） | `34`（`32.1%`） | `31`（`29.2%`） |
| **Era 1 切片席位占比（总席位 / 单切片区间）** | — | **`189/288`（`65.6%`，区间 `52.8%–77.8%`）** | **`197/288`（`68.4%`，区间 `63.9%–75.0%`）** |
| **Era 1 六项风格/5d IC 指标全非空核验** | — | **`72 / 72`（`100.0%`）** | **`75 / 75`（`100.0%`）** |
| 来源与水印合规 | `100% llm`，最大水印 `2024-12-14` | `0` manual / `0` 超水印 / `0` 空表 | `0` manual / `0` 超水印 / `0` 空表 |

> **底层引擎机制核实**（以入选的 Era 1 典型因子 `F#47644` `earnings_yield_trend_2` 为例）：通过 `qsuite factor show 47644 --study 24 --json` 检视其 `evals` 记录证实，`auto_import_global: true` 在每个 `484` 日滚动切片（`2015-12-31..2017-12-22` 至 `2022-12-19..2024-12-17`）执行筛选时，会直接在远端 `qworker` 按 Study `24` 的 **`universe = all-stock`、`benchmark = H00300.CSI`、`neutralize = sector_size`** 实时重算全部候选全局因子（含 Era 1 历史基本面与资金筹码池）的 `corr_vol / corr_size / corr_liq / rank_ic_5d / top5_ir_5d / coverage / two_sided_turnover`，并将最终入选的 `114` 个表达式因子（`FS#69 ∪ FS#70`）持久化入库至 Study `24`。

### 1.3 `GAP-V2-1` 明确结论与平台口径附注

1. **核心判定：`GAP-V2-1` 不阻塞 `v2-M1`！** `auto_import_global: true` 已完整打通 Era 1 历史基本面/资金筹码主力池（在 `FS#69`/`FS#70` 中分别贡献 **`65.6%` / `68.4%`** 的切片席位，且 `100%` 具备非空 `sector_size` 风格与 5d IC 指标）。原 `GAP-V2-1` 可由「P0 阻塞项」降级为「非阻塞便利项」（仅影响离线只读预筛与全局 `curate` 去重效率）。
2. **附带平台口径观察（已由配置显式兜底）**：实测发现滚动切片重算及 `combine` 自动评测落库的 `eval.fee_bps` 仍记录为 `0.0`（未将 Study `24` 的 `fee_bps = 15.0` 穿透至单因子/组合 `eval` 字段）。得益于 `v2-M1` 因子集 spec 显式配置了 `round_trip_cost_bps: 35.0`、`sort_by: "net_top5_excess5d"` 与 `min_net_top5_excess_5d: 0.001`，单因子筛选阶段已严格执行扣费排序；下文第 3 节的冻结信号体检单亦同步汇报毛 `Top5 Ann Excess 5d` 与显式扣除 `35 bps` 双边成本后的 `Net Top5 Excess 5d`。

---

## 2. `v2-M1` 双对照跨族系因子集（`V1-A` vs `V1-B`）验收与结构对比

### 2.1 配置文件与共同/差异规格

两套 spec 均已正式落盘至 `configs/factor_sets/`（显式省略 `neutralize` 以继承 Study `24` 的 `sector_size`）：

| 维度 | `FS#69` `v2_m1_noquota_v1`（`V1-A` 无配额对照锚点） | `FS#70` `v2_m1_quota_v1`（`V1-B` 跨族系配额主实验） |
|---|---|---|
| Spec 配置文件 | [configs/factor_sets/v2_m1_noquota_v1.json](../../configs/factor_sets/v2_m1_noquota_v1.json) | [configs/factor_sets/v2_m1_quota_v1.json](../../configs/factor_sets/v2_m1_quota_v1.json) |
| 共同纪律与护栏 | `accepted_only=false`、`exclude_sources=["manual"]`、`exclude_field_groups=["ownership","etf"]`、`max_discovery_end_date="2024-12-31"`、`exact_orthogonal=true`、`round_trip_cost_bps=35.0`、`min_coverage=0.75`、`max_tie_ratio=0.20`、`min_corr_size=0.00`、`min_corr_liq=-0.25`、`min_corr_vol=-0.28`、`max_corr_vol=0.28`、`max_abs_corr_vol=0.28`、`max_abs_rank_corr=0.50`、`sort_by="net_top5_excess5d"`、`max_two_sided_turnover=0.20`、`min_net_top5_excess_5d=0.001`、`min_top5_ir_5d=0.55`、`max_factors=36`、`rolling(484/242, h=5, q=0.05, max_rep=10, segment_end, auto_import_global=true)` | 同左 |
| PR #248 `field_group_quotas` | **无** | `fundamental: {min:11, min_ratio:0.30}`<br>`flow_margin: {min:4, min_ratio:0.12}`<br>`event: {min:3, min_ratio:0.08}`<br>`intraday: {min:6, max:12, min_ratio:0.17, max_ratio:0.35}`<br>`ohlcv: {max:15, max_ratio:0.42}` |
| 构建状态 / Task ID | `ready`（`task_id = 2773`） | `ready`（`task_id = 2787`，耗时 `10m25s`） |
| 8 切片填满率 / 配额缺口 | **`288/288 (100.0%)`**（8/8 均 `36/36`） | **`288/288 (100.0%)`**（8/8 均 `36/36`），**全 8 切片 `quota_shortfalls = 0`** |
| 去重因子数 / 重合度 | `106`（与 `FS#70` 交集 `98`，全集 `Jaccard = 0.860`） | `106`（替换出 `8` 个、引入 `8` 个） |
| 互斥纯量价门禁（`<= 25%`） | mean `10.1%`（区间 `[2.8%, 13.9%]`）→ **PASS** | mean **`8.7%`**（区间 **`[2.8%, 13.9%]`**）→ **一次高余量 PASS**（无需收紧补充 `quota_v2`） |

### 2.2 逐切片明细审计（`scripts/audit_factor_set.py --study 24 --set-ids 69 70`）

#### (A) `FS#69` `v2_m1_noquota_v1`（`V1-A` 无配额对照）

| Slice | Effective Date | 滚动评测窗 | 填满 | 替换 | Jaccard | Era 1 | Fund (互斥) | Flow (互斥) | ID (互斥) | Hybrid (互斥) | PV-only (互斥) | PR#248 `fg_counts` (`fun/flw/evt/id/ohlcv`) |
|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 0 | `2018-01-02` | `2015-12-31..2017-12-22` | `36/36` | `0` | — | `28 (78%)` | `20 (56%)` | `3 (8%)` | `2 (6%)` | `10 (28%)` | `1 (2.8%)` | `24 / 9 / 4 / 6 / 12` |
| 1 | `2018-12-28` | `2016-12-28..2018-12-20` | `36/36` | `10` | `0.565` | `26 (72%)` | `21 (58%)` | `1 (3%)` | `4 (11%)` | `8 (22%)` | `2 (5.6%)` | `25 / 5 / 3 / 8 / 7` |
| 2 | `2019-12-27` | `2017-12-25..2019-12-19` | `36/36` | `10` | `0.565` | `27 (75%)` | `21 (58%)` | `1 (3%)` | `4 (11%)` | `6 (17%)` | `4 (11.1%)` | `19 / 4 / 2 / 8 / 13` |
| 3 | `2020-12-28` | `2018-12-21..2020-12-18` | `36/36` | `13` | `0.469` | `25 (69%)` | `18 (50%)` | **`0 (0%)`** | `5 (14%)` | `8 (22%)` | `5 (13.9%)` | `20 / 5 / 2 / 10 / 14` |
| 4 | `2021-12-27` | `2019-12-20..2021-12-17` | `36/36` | `11` | `0.532` | `23 (64%)` | `17 (47%)` | **`0 (0%)`** | `3 (8%)` | `12 (33%)` | `4 (11.1%)` | `23 / 3 / 4 / 12 / 11` |
| 5 | `2022-12-26` | `2020-12-21..2022-12-16` | `36/36` | `10` | `0.565` | `20 (56%)` | `15 (42%)` | **`0 (0%)`** | `4 (11%)` | `13 (36%)` | `4 (11.1%)` | `21 / 2 / 6 / 15 / 10` |
| 6 | `2023-12-25` | `2021-12-20..2023-12-15` | `36/36` | `10` | `0.565` | `19 (53%)` | `14 (39%)` | **`0 (0%)`** | `7 (19%)` | `11 (31%)` | `4 (11.1%)` | `18 / 2 / 5 / 16 / 11` |
| 7 | `2024-12-25` | `2022-12-19..2024-12-17` | `36/36` | `10` | `0.565` | `21 (58%)` | `13 (36%)` | `2 (6%)` | `9 (25%)` | `7 (19%)` | `5 (13.9%)` | `16 / 3 / 3 / 15 / 12` |

#### (B) `FS#70` `v2_m1_quota_v1`（`V1-B` 跨族系配额，全 8 切片 `quota_shortfalls = 0`）

| Slice | Effective Date | 滚动评测窗 | 填满 | 替换 | Jaccard | Era 1 | Fund (互斥) | Flow (互斥) | ID (互斥) | Hybrid (互斥) | PV-only (互斥) | PR#248 `fg_counts` (`fun/flw/evt/id/ohlcv`) |
|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 0 | `2018-01-02` | `2015-12-31..2017-12-22` | `36/36` | `0` | — | `27 (75%)` | `19 (53%)` | `3 (8%)` | `2 (6%)` | `11 (31%)` | `1 (2.8%)` | `24 / 9 / 4 / 7 / 11` |
| 1 | `2018-12-28` | `2016-12-28..2018-12-20` | `36/36` | `10` | `0.565` | `26 (72%)` | `20 (56%)` | `2 (6%)` | `4 (11%)` | `8 (22%)` | `2 (5.6%)` | `24 / 6 / 3 / 8 / 7` |
| 2 | `2019-12-27` | `2017-12-25..2019-12-19` | `36/36` | `10` | `0.565` | `26 (72%)` | `19 (53%)` | `2 (6%)` | `4 (11%)` | `8 (22%)` | `3 (8.3%)` | `20 / 5 / 3 / 9 / 11` |
| 3 | `2020-12-28` | `2018-12-21..2020-12-18` | `36/36` | `13` | `0.469` | `25 (69%)` | `17 (47%)` | **`1 (3%)`** | `5 (14%)` | `8 (22%)` | `5 (13.9%)` | `20 / 5 / 3 / 10 / 13` |
| 4 | `2021-12-27` | `2019-12-20..2021-12-17` | `36/36` | `11` | `0.532` | `23 (64%)` | `16 (44%)` | **`1 (3%)`** | `3 (8%)` | `12 (33%)` | `4 (11.1%)` | `22 / 5 / 4 / 12 / 11` |
| 5 | `2022-12-26` | `2020-12-21..2022-12-16` | `36/36` | `10` | `0.565` | `23 (64%)` | `15 (42%)` | **`2 (6%)`** | `2 (6%)` | `14 (39%)` | `3 (8.3%)` | `23 / 5 / 7 / 12 / 8` |
| 6 | `2023-12-25` | `2021-12-20..2023-12-15` | `36/36` | `10` | `0.565` | `23 (64%)` | `15 (42%)` | **`3 (8%)`** | `4 (11%)` | `11 (31%)` | `3 (8.3%)` | `20 / 5 / 7 / 12 / 10` |
| 7 | `2024-12-25` | `2022-12-19..2024-12-17` | `36/36` | `10` | `0.565` | `24 (67%)` | `14 (39%)` | **`3 (8%)`** | `7 (19%)` | `8 (22%)` | `4 (11.1%)` | `17 / 5 / 5 / 12 / 11` |

### 2.3 互斥主族系、PR #248 原生标签与 8 进 8 出差异解剖

| 口径与族系 | `FS#69` (`V1-A`) 去重 (占比) | `FS#69` 席位均值 `[min, max]` | `FS#70` (`V1-B`) 去重 (占比) | `FS#70` 席位均值 `[min, max]` | 配额净效应诊断 |
|---|---:|---|---:|---|---|
| **互斥 `fundamental_fin_val`** | `46 (43.4%)` | `48.3% [36.1%, 58.3%]` | `45 (42.5%)` | `46.9% [38.9%, 55.6%]` | 稳健居中轴，保持 `>= 38.9%` 基本面底盘 |
| **互斥 `flow_margin_chip`** | `5 (4.7%)` | **`2.4% [0.0%, 8.3%]`** | `7 (6.6%)` | **`5.9% [2.8%, 8.3%]`** | **根治切片 3–6 归零饥饿**（席位占比提升 `2.4x`） |
| **互斥 `intraday_id`** | `17 (16.0%)` | `13.2% [5.6%, 25.0%]` | `13 (12.3%)` | **`10.8% [5.6%, 19.4%]`** | 有效封顶后期日内微结构漂移 |
| **互斥 `hybrid_multi_family`** | `26 (24.5%)` | `26.0% [16.7%, 36.1%]` | `29 (27.4%)` | `27.8% [22.2%, 38.9%]` | 跨族系低换手复合占比稳中有升 |
| **互斥 `price_volume_only`** | `12 (11.3%)` | `10.1% [2.8%, 13.9%]` | `12 (11.3%)` | **`8.7% [2.8%, 13.9%]`** | 远低于 `<= 25%` 门禁上限 |
| PR #248 `fundamental` | `54 (50.9%)` | `57.6%` (`16–25` 席) | `56 (52.8%)` | **`59.0%`** (`17–24` 席) | 全切片远超 `>= 11` 下限 |
| PR #248 `flow_margin` | `17 (16.0%)` | `11.5%`（切片 4–7 跌至 `2–3`） | `22 (20.8%)` | **`15.6%`**（全切片 `>= 5`） | 精准托底 `flow_margin >= 4` 配额 |
| PR #248 `event` | `10 (9.4%)` | `10.1%`（切片 2–3 跌至 `2`） | `12 (11.3%)` | **`12.5%`**（全切片 `>= 3`） | 精准托底 `event >= 3` 配额 |
| PR #248 `intraday` | `32 (30.2%)` | `31.2%`（切片 5–7 飙至 `15–16`） | `29 (27.4%)` | **`28.5%`**（全切片 `<= 12`） | 精准卡住 `intraday <= 12` 封顶 |
| PR #248 `ohlcv` | `40 (37.7%)` | `31.2%`（`7–14` 席） | `40 (37.7%)` | **`28.5%`**（`7–13` 席） | 未误杀复合因子，且全切片 `<= 15` |

**8 进 8 出精确置换验证**：`FS#70` 相比 `FS#69` 净置换的 8 组因子呈现出极高的金融逻辑一致性——
- **被配额挤出（`FS#69` 独有 `8` 个，其中 `5/8` 为 Era 2 日内/量价）**：`58726` (`relative_amihud_instability`, intraday)、`59161` (`first30m_vol_share_level_vs_turnover`, intraday)、`61022` (`young_listing_path_efficiency`, intraday)、`63279` (`illiquidity_capitulation`, intraday)、`65431` (`research_yield_without_volume_chasing`, intraday/fund) 及 `19315`、`22186`、`47516`；
- **被配额引入（`FS#70` 独有 `8` 个，其中 `6/8` 为 Era 1 资金流/事件/基本面）**：`20059` (`size_equity_gap_rank_leads_elg`, flow_margin/fund)、`48504` (`loss_forecast_institutional_accumulation`, event/flow_margin)、`50927` (`float_ratio_cash_buffer`, flow_margin/fund)、`53413` (`holder_event_ranked_flow`, flow_margin/event)、`53455` (`holder_count_turnover_gap_neutral`, event)、`53521` (`dividend_reinvestment_quality`, fund)、`62914` 与 `63904` (`high_price_volume_profit_main_flow`, flow_margin)。

### 2.4 单因子换手、卫生度与风格暴露分布对比（跨去重因子）

| 指标 | `FS#69` (`V1-A`, `N=106`) | `FS#70` (`V1-B`, `N=106`) | 对比说明 |
|---|---|---|---|
| `two_sided_turnover` | `mean=0.066` (`med=0.056`, `max=0.179`) | **`mean=0.064`** (`med=0.054`, `max=0.179`) | `V1-B` 单因子换手更低，显著低于一代 `FS#67` (`0.075`) |
| `top5_one_sided_turnover_5d` | `mean=0.179` (`med=0.167`) | **`mean=0.174`** (`med=0.157`) | `V1-B` 5 日头部换手更低 |
| `coverage` / `tie_ratio` | `mean=0.944` / `mean=0.006` | `mean=0.944` / `mean=0.006` | 两套截面覆盖度与卫生度均极佳 |
| `corr_size` | `mean=+0.145` (`med=+0.128`) | **`mean=+0.147`** (`med=+0.135`) | 大中盘倾向优于一代 `FS#67` (`+0.126`) |
| `corr_liq` | `mean=-0.038` (`med=-0.043`) | `mean=-0.040` (`med=-0.043`) | 近流动性中性，明显优于一代 `FS#67` (`-0.070`) |
| `corr_vol` | `mean=-0.165` (`med=-0.182`, `max=+0.145`) | `mean=-0.167` (`med=-0.182`, `max=+0.145`) | 较一代 `FS#67` (`-0.191`) 显著缓和 |
| `rank_ic_5d` / `top5_ir_5d` | `mean=0.027` / `mean=1.080` | `mean=0.027` / **`mean=1.129`** | `V1-B` 头部 5d IR 反而更高 |
| `ir` / `fitness` / `margin_bps` | `1.660` / `1.052` / `36.26` | `1.639` / `1.035` / **`38.01`** | `V1-B` 单位换手利润空间（`margin_bps`）更高 |

---

## 3. 滚动合成模型与样本内（`2018–2024`）冻结信号包体检对比单

### 3.1 合成实验矩阵（2×2 完整对照，严格 Segment 1）

全部 4 组组合均显式绑定 `--study 24`、`label_horizon = 5`、`preprocess = cs_zscore`，配置文件落盘于 [configs/combines/v2_m1_icir_5d.json](../../configs/combines/v2_m1_icir_5d.json)（`embargo_days = 6`，`84/84` 滚动折）与 [configs/combines/v2_m1_eqrank_5d.json](../../configs/combines/v2_m1_eqrank_5d.json)（零参数，`8/8` 切片折），由可复现脚本 `scripts/audit_combine_signals.py` 一键导出体检单：

| FactorSet (`填满 / PV-only`) | Combine ID | 合成因子 (`Factor ID`) | 模型 (`折 / embargo`) | RankIC (1d / 5d / 10d / 20d) | RankICIR 5d | Top5 IR 5d | Gross Top5 5d | **Net Top5 5d (`35bps RT`)** | IR | Fitness | `margin_bps` | 日双边换手 `2sTO` | `corr_vol` | `corr_size` | `corr_liq` | `coverage` | `tie_ratio` |
|---|---:|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `FS#69` `V1-A` (`100% / 10.1%`) | `2788` | `v2_m1_noquota_v1_icir_5d` (`66247`) | `ic_ir_linear` (`84/6`) | `0.0418 / 0.0709 / 0.0869 / 0.1025` | **`0.944`** | `2.243` | `+13.27%` | `+9.93%` | `3.424` | `3.381` | `60.90` | `0.0828` | `-0.4086` | `+0.3353` | `-0.1048` | `0.9570` | `0.00025` |
| **`FS#70` `V1-B` (`100% / 8.7%`)** | **`2789`** | **`v2_m1_quota_v1_icir_5d` (`66248`)** | **`ic_ir_linear` (`84/6`)** | `0.0406 / 0.0692 / 0.0849 / 0.1007` | `0.908` | `2.248` | `+13.24%` | `+10.07%` | `3.327` | `3.242` | `63.46` | `0.0773` | `-0.3997` | `+0.3357` | `-0.0957` | `0.9570` | `0.00025` |
| **`FS#70` `V1-B` (`100% / 8.7%`)** | **`2790`** | **`v2_m1_quota_v1_eqrank_5d` (`66249`)** | **`equal_rank` (`8/0`)** | `0.0387 / 0.0669 / 0.0828 / 0.0995` | `0.855` | **`2.278`** | **`+13.53%`** | **`+10.53%`** | `3.356` | `3.279` | **`68.24`** | **`0.0723`** | **`-0.3796`** | `+0.3770` | **`-0.0558`** | **`0.9653`** | `0.00025` |
| `FS#69` `V1-A` (`100% / 10.1%`) | `2791` | `v2_m1_noquota_v1_eqrank_5d` (`66250`) | `equal_rank` (`8/0`) | `0.0400 / 0.0685 / 0.0848 / 0.1013` | `0.892` | `2.258` | `+13.21%` | `+10.00%` | **`3.457`** | **`3.413`** | `64.10` | `0.0786` | `-0.3866` | `+0.3806` | `-0.0569` | **`0.9653`** | `0.00025` |

> **指标口径注**：4 组合成信号的五分组单调性 `monotonicity` 均为 **`1.000`**，`rank_autocorr_1d` 均为 `0.9943–0.9952`，评测区间均为 `2018-01-02 ~ 2024-12-31`（`1,698` 日，`sector_size`，基准 `H00300.CSI`）。`Net Top5 5d (35bps RT)` 按平台 5 日换仓年化净超额公式 $\text{Top5AnnExcess}_{5d} - \frac{242}{5}\times \text{Top5OneSidedTO}_{5d}\times 0.0035$ 计算（若按 Study `24` 双向 `30 bps` 计算，4 组依次为 `+10.41%` / `+10.52%` / **`+10.96%`** / `+10.46%`，排序完全不变）。

### 3.2 核心对比结论与胜出冻结信号推荐

1. **跨族系配额（`V1-B` `FS#70`）在两种合成模型上均带来一致的扣费与风控净增益**：
   - 在 `ic_ir_linear` 下（`F#66248` vs `F#66247`）：`V1-B` 将日双边换手降低 **`-6.6%`**（`0.0828 → 0.0773`）、`margin_bps` 提升 `+2.56 bps`（`60.90 → 63.46`）、`Net Top5 5d` 提升 `+14 bps`（`+9.93% → +10.07%`）、`Top5 IR 5d` 提升（`2.243 → 2.248`），同时缓和低波暴露（`-0.4086 → -0.3997`）与流动性负暴露（`-0.1048 → -0.0957`）；
   - 在 `equal_rank` 下（`F#66249` vs `F#66250`）：`V1-B` 将日双边换手降低 **`-8.0%`**（`0.0786 → 0.0723`）、`margin_bps` 提升 `+4.14 bps`（`64.10 → 68.24`）、毛/净 `Top5 5d` 双双跃升（毛 `+13.21% → +13.53%`，净 **`+10.00% → +10.53%`**）、`Top5 IR 5d` 升至全场最高 **`2.278`**，`corr_vol` 收敛至全场最优 **`-0.3796`**；
   - 结构上，`V1-B` 彻底根治了 `V1-A` 在切片 3–6 中 `flow_margin_chip = 0%` 的族系空窗，且全 8 切片 `quota_shortfalls = 0`。
2. **推荐交付冻结信号包（供林溪复核后移交昭宁推进 Stage 1B–1C 组合热插拔实测）**：
   - **主推荐冻结信号**：**`F#66249`（`v2_m1_quota_v1_eqrank_5d`，来自 `FS#70` / `Combine #2790`）**。理由：在 4 组候选中包揽 **最高 `Net Top5 5d (+10.53%)`、最高 `Top5 IR 5d (2.278)`、最高 `margin_bps (68.24)`、最低日双边换手 (`0.0723`)、最轻低波拥挤 (`corr_vol = -0.3796`)、最优流动性暴露 (`corr_liq = -0.0558`) 与最高覆盖度 (`96.53%`)**，且零可训练参数（仅 8 折、防过拟合稳健性最高），其 `IR (3.356)` 与 `Fitness (3.279)` 亦高于同因子集的 `ic_ir_linear`（`3.327 / 3.242`）。
   - **副对照 / 有监督参考信号**：**`F#66248`（`v2_m1_quota_v1_icir_5d`，来自 `FS#70` / `Combine #2789`，`embargo_days=6`）**。理由：在 `V1-B` 配额池上保留更高的全截面 `RankIC 5d (0.0692)` 与 `RankICIR 5d (0.908)`，且 `corr_size (+0.3357)` 较 `F#66249 (+0.3770)` 略更温和，建议与 `F#66249` 同步交由昭宁做 Stage 1B–1C 同口径组合 A/B 复核。

### 3.3 合成 `corr_vol` 差距诊断与 PR #250 `post_neutralize` 消融基线评估

| 合成因子 (`ID`) | 当前 `corr_vol` | 较一代 `F#66242` (`-0.475`) 改善 | 距目标 `|corr_vol| <= 0.25` 差距 | PR #250 线性预估 ($\lambda_v = 0.50$) | PR #250 线性预估 ($\lambda_v = 0.75$) |
|---|---:|---:|---:|---:|---:|
| `v2_m1_noquota_v1_icir_5d` (`66247`) | `-0.4086` | `+0.0664` | `0.1586` | **`-0.2043`**（达标） | **`-0.1022`**（达标） |
| `v2_m1_quota_v1_icir_5d` (`66248`) | `-0.3997` | `+0.0753` | `0.1497` | **`-0.1999`**（达标） | **`-0.0999`**（达标） |
| **`v2_m1_quota_v1_eqrank_5d` (`66249`)** | **`-0.3796`** | **`+0.0954`** | **`0.1296`** | **`-0.1898`**（高余量达标） | **`-0.0949`**（达标） |
| `v2_m1_noquota_v1_eqrank_5d` (`66250`) | `-0.3866` | `+0.0884` | `0.1366` | **`-0.1933`**（达标） | **`-0.0966`**（达标） |

**机理定量复核与下一步建议**：
1. **单因子门槛收紧的真实成效与理论极限**：将单因子波动率上限从一代 `|corr_vol| <= 0.40` 收紧至 `<= 0.28` 并叠加跨族系配额后，合成信号 `corr_vol` 已由一代 `-0.475` 实打实缓和了 **`+0.075 ~ +0.095`**（降至 `-0.380 ~ -0.400`），同时换手不升反降（`8.78% → 7.23%`）。但按合成放大公式 $\rho(S_{\text{comp}}, V) \approx \frac{\sqrt{K}\,\bar{\rho}_v}{\sqrt{1 + (K-1)\bar{\rho}_{ij}}}$（$K=36$、单因子均 $\bar{\rho}_v = -0.167$、平均截面两两相关 $\bar{\rho}_{ij} \approx 0.16$），理论合成暴露约为 `-0.39`，与实测 `-0.380 ~ -0.400` 高度吻合——再次印证了前序体检结论：**在存量池无 `corr_vol >= 0` 高分因子储备之前，纯靠单因子硬门槛在数学上无法触及 `|corr_vol| <= 0.25`**。
2. **PR #250 `post_neutralize` 接力空间极佳**：得益于 `v2-M1` 已将合成起点压低至 `-0.380`（`F#66249`）与 `-0.400`（`F#66248`），待 PR #250 上线后，仅需施加温和的 **$\lambda_v = 0.50$** 部分波动率正交化即可将合成 `corr_vol` 精准送入 **`-0.19 ~ -0.20`**（留出 `0.05` 安全余量满足 `<= 0.25` 目标），大幅减少相对一代（需强正交）的 Alpha IC 折损；同时同步开展 $\lambda_v = 0.75$ 档（预估 `-0.095 ~ -0.100`）消融，为机制 A `SHRUNK_MINVAR` 组合层绘制完整 `Alpha vs 低波去拥挤` 有效前沿；并在 PR #245 靶场上线后按前序 5 大主题启动 `v2-M2` 补库，从源头补齐波动率中性/正波新 Alpha。

---

## 4. 完整可复现 CLI 命令

```bash
# 1. 创建正式 v2 课题 ridgeford_abs_v2（严禁 --set-default）并做 10 项草稿门禁断言
qsuite study create \
  --name 'ridgeford_abs_v2' \
  --template 'standard_2seg' \
  --market 'cn_a' \
  --universe 'all-stock' \
  --benchmark 'H00300.CSI' \
  --neutralize 'sector_size' \
  --exec-price 'open' \
  --min-list-days 60 \
  --fee-bps 15 \
  --ignore-discovery-watermark false \
  --holdout-policy 'rolling_continuation' \
  --segment '2018-01-02:2024-12-31' \
  --segment '2025-01-02:' \
  --description 'Ridgeford Absolute Return v2 (all-stock, sector_size, H00300.CSI, fee_bps=15, rolling_continuation, strict watermark, Seg2 LOCKED)' \
  --json
qsuite study show 24 --json

# 2. 创建 V1-A (FS#69) 与 V1-B (FS#70) 因果滚动正交因子集（严禁调用 factor-set accept）
qsuite factor-set create --study 24 --name v2_m1_noquota_v1 \
  --spec @configs/factor_sets/v2_m1_noquota_v1.json --wait --wait-timeout-secs 3600 --json
qsuite factor-set create --study 24 --name v2_m1_quota_v1 \
  --spec @configs/factor_sets/v2_m1_quota_v1.json --wait --wait-timeout-secs 3600 --json

# 3. 执行 2×2 滚动合成模型（均严格限定 Study 24 Segment 1，ic_ir_linear 显式 embargo_days=6）
qsuite combine run --study 24 --factor-set 69 --name v2_m1_noquota_v1_icir_5d \
  --model-type ic_ir_linear --overrides-file configs/combines/v2_m1_icir_5d.json --wait --json
qsuite combine run --study 24 --factor-set 70 --name v2_m1_quota_v1_icir_5d \
  --model-type ic_ir_linear --overrides-file configs/combines/v2_m1_icir_5d.json --wait --json
qsuite combine run --study 24 --factor-set 70 --name v2_m1_quota_v1_eqrank_5d \
  --model-type equal_rank --overrides-file configs/combines/v2_m1_eqrank_5d.json --wait --json
qsuite combine run --study 24 --factor-set 69 --name v2_m1_noquota_v1_eqrank_5d \
  --model-type equal_rank --overrides-file configs/combines/v2_m1_eqrank_5d.json --wait --json

# 4. 静态检查与只读审计脚本全量复现
uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
  ruff check --no-cache scripts/audit_factor_set.py scripts/audit_combine_signals.py
uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
  python scripts/audit_factor_set.py --study 24 --set-ids 69 70
uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
  python scripts/audit_combine_signals.py --study 24 --combine-ids 2788 2789 2790 2791
```
