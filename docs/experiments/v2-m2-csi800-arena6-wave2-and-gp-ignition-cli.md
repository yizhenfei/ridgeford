# Offline-15：`arena_id = 6`（CSI 800 `5d`）Wave 2 八路与三路 Hybrid GP 一键点火 CLI 卡

- **交付日期**：2026-12-28
- **工作分支**：`yizhenfei/alpha-wave2b-stage1`（100% 离线编写，**零执行任何线上 `qsuite` / `qworker` 命令**）
- **盲态与隔离声明**：目标挖掘区间严格锁定 `discovery_start_date = "2018-01-02"`、`discovery_end_date = "2024-12-31"`；`Study 24` `Seg2 LOCKED`（`2025-01-02..null`，`unlocked_at = null`）；零样本外数据、零 `Arena 1` `eval` 读取、零 `.qsuite.toml` 改动。
- **已核对事实依据**：
  - Offline-13 Wave 2 蓝图（只读 `git show 39ad001`）：`docs/experiments/v2-m2-csi800-arena5-wave1-forensics-and-5d-calibration.md`
  - GP Wave 1 旧枚举与 `GpConfig` schema（只读 `git show f49b1f5`）：`configs/gp/v2m2_gp_w1_smoke_30x3.json`、`docs/experiments/v2-m2-gp-wave1-report.md`、`docs/experiments/data/v2_m2_gp_wave1_snapshot.json`
  - Wave 3C 验收脚手架契约：[`scripts/accept_qsuite_wave3c_scaffold.py`](../../scripts/accept_qsuite_wave3c_scaffold.py)（`EXPECTED_ARENA6_CSI800`）
  - 第 8 阶段 `PR #256` 全局水印锚点（`26,234`）：[`docs/experiments/data/csi800_arena5_w1_pr256_snapshot.json`](data/csi800_arena5_w1_pr256_snapshot.json)
  - 100 个已核实 `cn_a` 内置字段白名单：[`scripts/dissect_96_gems_ast.py`](../../scripts/dissect_96_gems_ast.py)（`CN_A_FIELD_TO_GROUP` 与 `capabilities.json` 100/100 完全一致）

> [!CAUTION]
> **纯文档与配置模板，发车前严禁提前执行！** `Item 337`（`Parent A 440 + Parent B 469`，即 `FS#120 / FS#122`）滚动 `5d` 赢家种子已于 Offline-16 合入刷新；发车前仍须先完成 Wave 3C（`PR #279 / #281 / #271 / #275`）部署与 `--live` 验收 `PASS`、核验 `PR #271` 最终 `qsuite mining-arena create --help` 参数名、并确认 `PR #281` `ExactDedup` 修复已上线，方可按顺序点火。

---

## 1. `arena_id = 6`（`cn_a_csi800_sector_size_5d_2018_2024`）建场命令与冻结契约

### 1.1 PM 冻结参数表（与 `EXPECTED_ARENA6_CSI800` 逐项一致）

| 字段 / CLI 参数 | 冻结值 | 参数现状 | 说明 |
|---|---|---|---|
| `arena_id`（预期自增） | **`6`** | 服务端自增 | 紧随 `Arena 5`（`cn_a_csi800_sector_size_2018_2024`） |
| `--name` | `cn_a_csi800_sector_size_5d_2018_2024` | 现行 CLI 已支持 | 正式 CSI 800 `5d` 主准入靶场 |
| `--market` | `cn_a` | 现行 CLI 已支持 | A 股横截面市场 |
| `--universe` | `000906.SH` | 现行 CLI 已支持 | 中证 800 成分股宇宙 |
| `--benchmark` | `H00300.CSI` | 现行 CLI 已支持 | 沪深 300 全收益基准 |
| `--bar-interval` | `1d` | 现行 CLI 已支持 | 日频 bar |
| `--neutralize` | `sector_size` | 现行 CLI 已支持 | 行业 + 市值中性 |
| `--exec-price`（`price`） | `open` | 现行 CLI 已支持 | 次日开盘成交 |
| `--min-list-days` | `60` | 现行 CLI 已支持 | 剔除次新股 |
| `--fee-bps` | `15.0` | 现行 CLI 已支持 | 单边 15 bps 净费率口径 |
| `--start-date`（`discovery_start_date`） | `2018-01-02` | 现行 CLI 已支持 | 样本内起点 |
| `--end-date`（`discovery_end_date`） | `2024-12-31` | 现行 CLI 已支持 | 样本内硬截止线 |
| `--min-margin-bps` | **`15.0`** | 现行 CLI 已支持 | 100% 拦截 `neg-IR` 噪音 |
| `--max-turnover`（`max_two_sided_turnover`） | **`0.10`** | 现行 CLI 已支持 | 相对全市场 `0.25` 精确镜像 `2×` 收紧 |
| `--min-rank-autocorr`（`min_rank_autocorr_1d`） | **`0.80`** | 现行 CLI 已支持 | 拦截稀疏日掩码伪高 `margin_bps` |
| `--primary-ic-horizon` *(待核)* | `5d` | `PR #271` 新增，待 `--live` 核验 `--help` | 将主 IC 准入周期由 `1d` 切为 `5d` |
| `--min-rank-ic-5d` *(待核)* | **`0.009`** | `PR #271` 新增，待 `--live` 核验 `--help` | `5d` Rank IC 下限 |
| `--min-rank-ic-ir-5d` *(待核)* | **`0.22`** | `PR #271` 新增，待 `--live` 核验 `--help` | `5d` Rank ICIR 下限 |

### 1.2 一键建场 CLI 命令（执行前须核验 `PR #271` 3 个待核 flag）

> **待核 flag 提示**：以下 `--primary-ic-horizon`、`--min-rank-ic-5d`、`--min-rank-ic-ir-5d` 属 `PR #271` 拟新增参数，在 `--live` 建场前必须先运行 `qsuite mining-arena create --help` 逐字核验真实 flag 名与量纲（确认 `min_rank_ic_ir_5d` 为日频口径 `0.22` 而非年化口径），并确认新建返回 `id == 6`。

```bash
# ==============================================================================
# Step A: Create Arena 6 (CSI 800 5d primary admission gate) — DO NOT RUN OFFLINE
# Verify --primary-ic-horizon / --min-rank-ic-5d / --min-rank-ic-ir-5d via:
#   qsuite mining-arena create --help
# ==============================================================================
qsuite mining-arena create \
  --name cn_a_csi800_sector_size_5d_2018_2024 \
  --description "PM-frozen CSI 800 (000906.SH) 5d-primary admission arena (sector_size, H00300.CSI, fee_bps=15.0, strict in-sample 2018-01-02..2024-12-31)" \
  --market cn_a \
  --universe 000906.SH \
  --benchmark H00300.CSI \
  --bar-interval 1d \
  --neutralize sector_size \
  --exec-price open \
  --min-list-days 60 \
  --fee-bps 15.0 \
  --start-date 2018-01-02 \
  --end-date 2024-12-31 \
  --min-margin-bps 15.0 \
  --max-turnover 0.10 \
  --min-rank-autocorr 0.80 \
  --primary-ic-horizon 5d \
  --min-rank-ic-5d 0.009 \
  --min-rank-ic-ir-5d 0.22 \
  --json
```

---

## 2. Wave 2 CSI 800 八路正交 `qsuite llm-mine propose` 一键命令（忠实转译 `39ad001`）

### 2.1 八路配额与参数矩阵（`3 Parent A + 3 Parent B + 2 Parent C`）

所有 8 路统一绑定 `--arena 6 --model-id 20`（`codex_cli` 免审批）、`--max-candidates 200 --max-rounds 25 --max-total-cost 80.00 --json`，`--max-turnover <= 0.10`（实际 `0.07–0.08`），目标换手严格锁在 **`2sTO ∈ [0.018, 0.042]`**（远离中证 800 **`0.050`** 费用悬崖）。

| 路号 | 父腿 | 对标 Wave 1 赛道 | 标题（`--title`） | `--prefer-groups` | 路线子带 / 全局目标 `2sTO` | `--max-turnover` | 核心正向字段机制（均已核对 100 字段白名单） |
|---:|---|---|---|---|---|---:|---|
| `W2-01` | A | `C8-02`（主裁决赛道） | `csi800_w2_01_wc_release_ocf_sq` | `fundamental,cap_valuation,ohlcv` | `[0.018, 0.038]`（属 `[0.018, 0.042]`） | `0.07` | 非现金营运资本释放 × `fin_ocf_sq` / `fin_revenue_sq` × `fin_money_cap` / `fin_cur_liab` 现金盾 |
| `W2-02` | A | `C8-03` | `csi800_w2_02_dedt_pead_lowto_floor` | `fundamental,event,cap_valuation,ohlcv` | `[0.020, 0.040]`（属 `[0.018, 0.042]`） | `0.07` | `fin_profit_dedt_ttm` / `cap` × `fin_roe_dt` × `evt_forecast_pchg` 预期差 × 低换手确认 |
| `W2-03` | A | `C8-01` | `csi800_w2_03_rd_fcf_cash_conversion` | `fundamental,cap_valuation,ohlcv` | `[0.018, 0.038]`（属 `[0.018, 0.042]`） | `0.07` | `fin_rd_exp_ttm` 研发纪律 × 自由现金流收益 × 低杠杆与 `fin_roa` |
| `W2-04` | B | `C8-04` | `csi800_w2_04_slow_elg_val_accum` | `flow_margin,cap_valuation,ohlcv` | `[0.018, 0.038]`（属 `[0.018, 0.042]`） | `0.07` | 慢窗定向净大单/特大单吸筹（严格 `buy - sell`）× 1/`pb` 或 1/`ps_ttm` |
| `W2-05` | B | `C8-06` | `csi800_w2_05_unlock_pledge_holder_gov` | `event,cap_valuation,ohlcv` | `[0.022, 0.042]`（属 `[0.018, 0.042]`） | `0.08` | `evt_float_ratio_30d`/`90d` 软分母 × `evt_holder_net_ratio_60d` × `evt_pledge_ratio` × `evt_repurchase_amount_90d` |
| `W2-06` | B | `C8-05` | `csi800_w2_06_pe_dispersion_bench_invto` | `benchmark,cap_valuation,ohlcv` | `[0.020, 0.040]`（属 `[0.018, 0.042]`） | `0.07` | `pe` 与 `pe_ttm` 离散修复 × `close`/`bench_close` 抗跌效率 × 低换手锁定 |
| `W2-07` | C | `C8-08` | `csi800_w2_07_id_last30m_corr_ret_vol` | `intraday,ohlcv,cap_valuation` | `[0.018, 0.036]`（属 `[0.018, 0.042]`） | `0.07` | `id_ret_last30m` vs `id_ret_first30m` × `id_corr_ret_vol` / `id_corr_ret_vol_lag1` + VoV + `0.35×` 轻去波 |
| `W2-08` | C | `C8-07` | `csi800_w2_08_id_smartq_amihud_rank` | `intraday,ohlcv,cap_valuation` | `[0.018, 0.036]`（属 `[0.018, 0.042]`） | `0.07` | `id_smart_q_vwap_ratio` × `log1p(id_amihud)` × `id_vol_share_last30m` 排名交互 + `0.35×` 轻去波 |

### 2.2 一键点火 CLI 命令（全部绑定 `--arena 6 --model-id 20`）

```bash
# ==============================================================================
# Step B: CSI 800 Arena 6 Wave 2 — 8-Route Directed LLM Mining
# DO NOT RUN until Wave 3C --live PASS and Arena 6 is created and verified.
# Arena 6 frozen gates: min_rank_ic_5d=0.009, min_rank_ic_ir_5d=0.22,
#   min_margin_bps=15.0, max_two_sided_turnover=0.10, min_rank_autocorr_1d=0.80
# Target turnover band: 2sTO in [0.018, 0.042] (strictly below 0.050 cliff).
# ==============================================================================

# [1/8] W2-01 (Parent A / C8-02 equiv: Non-cash working capital release + quarterly OCF conversion)
qsuite llm-mine propose --arena 6 --model-id 20 \
  --title "csi800_w2_01_wc_release_ocf_sq" \
  --topic "CSI 800 non-cash working-capital release, quarterly OCF conversion, and cash-to-short-debt safety shield" \
  --prefer-groups "fundamental,cap_valuation,ohlcv" \
  --guidance "HARD GUARDRAILS (CSI 800 5d gate, fee_bps=15.0): (1) TURNOVER GUARDRAIL: Global target 2sTO in [0.018, 0.042] (route sweet spot [0.018, 0.038]); DO NOT cross the 0.050 CSI 800 fee cliff. Use one 80d-120d baseline anchor plus 20d-30d terminal ts_decay_linear and cs_ind_neutralize_industry. (2) HARD BANS & ANTI-CLONE: Strictly ban linear additive cap/vol tails, raw positive amount or turnover_rate_f multipliers, bench_amount, sparse regime masks, #71189 and #70931 clone walls, intraday (id_*) fields, unavailable ownership and etf field groups. Use sqrt(mul(...)), min(...), safe_div(x, add(1, abs(x))), fill_nan(..., 0.5). (3) VOL CONTROL: Pure native (zero chained ts_regbeta_if, zero 100% OLS strip). (4) MECHANISM: Build non-cash working capital release ((fin_cur_assets - fin_money_cap - fin_cur_liab) / fin_revenue_ttm delta over 80d-120d) fused with (fin_ocf_ttm - abs(fin_capex_ttm))/cap, fin_ocf_sq/fin_revenue_sq, and fin_money_cap/fin_cur_liab shield. Target corr_vol in [-0.15, +0.05] and corr_liq >= 0.00." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.07 --max-total-cost 80.00 --json

# [2/8] W2-02 (Parent A / C8-03 equiv: Deducted earnings yield + PEAD revision + low-turnover floor)
qsuite llm-mine propose --arena 6 --model-id 20 \
  --title "csi800_w2_02_dedt_pead_lowto_floor" \
  --topic "CSI 800 deducted earnings yield and forecast surprise gap fortified by ROE quality and low turnover" \
  --prefer-groups "fundamental,event,cap_valuation,ohlcv" \
  --guidance "HARD GUARDRAILS (CSI 800 5d gate, fee_bps=15.0): (1) TURNOVER GUARDRAIL: Global target 2sTO in [0.018, 0.042] (route sweet spot [0.020, 0.040]); DO NOT cross the 0.050 CSI 800 fee cliff. Use one 80d-120d baseline anchor plus 20d-30d terminal ts_decay_linear. (2) HARD BANS & ANTI-CLONE: Strictly ban linear additive tails, positive amount/turnover_rate_f multipliers, sparse benchmark-down masks, #71189 and #70931 clone walls, intraday (id_*) fields, unavailable ownership and etf field groups. (3) VOL CONTROL: Pure native with clip and multiplicative calm-participation gating. (4) MECHANISM: Pair cs_ind_neutralize_industry(safe_div(fin_profit_dedt_ttm, cap)) and fin_roe_dt with earnings surprise gap (evt_forecast_pchg - fin_net_profit_yoy) or evt_express_net_profit, gated multiplicatively by neg(ts_mean(turnover_rate_f, 20)) calm participation and soft VWAP discount clip(safe_div(sub(vwap, close), vwap), -0.04, 0.04)." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.07 --max-total-cost 80.00 --json

# [3/8] W2-03 (Parent A / C8-01 equiv: R&D efficiency + FCF yield + low-leverage balance sheet)
qsuite llm-mine propose --arena 6 --model-id 20 \
  --title "csi800_w2_03_rd_fcf_cash_conversion" \
  --topic "CSI 800 R&D intensity quality and free-cash-flow coverage under conservative balance-sheet leverage" \
  --prefer-groups "fundamental,cap_valuation,ohlcv" \
  --guidance "HARD GUARDRAILS (CSI 800 5d gate, fee_bps=15.0): (1) TURNOVER GUARDRAIL: Global target 2sTO in [0.018, 0.042] (route sweet spot [0.018, 0.038]); DO NOT cross the 0.050 CSI 800 fee cliff. Use one 80d-120d anchor and 22d-32d terminal ts_decay_linear. (2) HARD BANS & ANTI-CLONE: Strictly ban linear additive tails, positive amount/turnover_rate_f multipliers, sparse regime masks, #71189 and #70931 clone walls, intraday (id_*) fields, unavailable ownership and etf field groups. (3) VOL CONTROL: Either pure native or exact dimensionally matched sub(core, mul(0.30, mul(beta, vol))) with a single ts_regbeta_if against 20d return std. (4) MECHANISM: Combine R&D discipline (fin_rd_exp_ttm scaled by fin_revenue_ttm and gated by fin_gross_margin stability) with free-cash-flow yield (fin_ocf_ttm - abs(fin_capex_ttm))/cap and low leverage (neg(fin_total_liab/fin_total_assets)) plus fin_roa." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.07 --max-total-cost 80.00 --json

# [4/8] W2-04 (Parent B / C8-04 equiv: Slow-window directional ELG/LG flow + valuation anchor)
qsuite llm-mine propose --arena 6 --model-id 20 \
  --title "csi800_w2_04_slow_elg_val_accum" \
  --topic "CSI 800 slow-window (2sTO < 0.04) directional extra-large/large net flow accumulation anchored by PB/PS valuation" \
  --prefer-groups "flow_margin,cap_valuation,ohlcv" \
  --guidance "HARD GUARDRAILS (CSI 800 5d gate, fee_bps=15.0): (1) TURNOVER GUARDRAIL: Wave 1 flow hit 18.75% IR>=0.80 below 2sTO=0.04 vs 0.56% above 0.06. Global target 2sTO in [0.018, 0.042] (route sweet spot [0.018, 0.038]); DO NOT cross the 0.050 CSI 800 fee cliff. Use a 60d-120d directional flow ratio baseline and 22d-35d terminal ts_decay_linear. (2) HARD BANS & ANTI-CLONE: Strictly ban buy+sell gross flow, standalone margin/short fields, linear additive tails, raw positive amount/turnover_rate_f multipliers, dv_ttm+overnight-gap clones of #71189, bare smart-VWAP clones of #70931, sparse regime masks, fundamental (fin_*), intraday (id_*), unavailable ownership and etf field groups. (3) VOL CONTROL: Pure native with safe_div(x, add(1, abs(x))) tail compression. (4) MECHANISM: Compute directional institutional net absorption ((mf_buy_elg_amount - mf_sell_elg_amount) + (mf_buy_lg_amount - mf_sell_lg_amount)) normalized by amount or circ_cap, compressed via safe_div(x, add(1, abs(x))), and crossed via sqrt(mul(...)) with industry-neutralized 1/pb or 1/ps_ttm value floor." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.07 --max-total-cost 80.00 --json

# [5/8] W2-05 (Parent B / C8-06 equiv: Unlock overhang, holder accumulation, pledge & repurchase)
qsuite llm-mine propose --arena 6 --model-id 20 \
  --title "csi800_w2_05_unlock_pledge_holder_gov" \
  --topic "CSI 800 supply-overhang defense using float-unlock ratios, insider net buys, low pledge, and repurchase support" \
  --prefer-groups "event,cap_valuation,ohlcv" \
  --guidance "HARD GUARDRAILS (CSI 800 5d gate, fee_bps=15.0): (1) TURNOVER GUARDRAIL: Global target 2sTO in [0.018, 0.042] (route sweet spot [0.022, 0.042]); DO NOT cross the 0.050 CSI 800 fee cliff. Use 20d-30d terminal ts_decay_linear. (2) HARD BANS & ANTI-CLONE: Strictly ban adverse overnight gap vs bench_open/bench_close clones of #71189, bare smart-VWAP clones of #70931, fundamental (fin_*), intraday (id_*), standalone margin/short fields, unavailable ownership and etf field groups, linear additive tails, and sparse regime masks. (3) VOL CONTROL: Pure native plus soft denominator risk penalty safe_div(core, add(1, risk)). (4) MECHANISM: Fuse high-yield governance events: soft denominator risk penalty safe_div(owners, add(1, risk)) from evt_float_ratio_30d/evt_float_ratio_90d front-loading, evt_holder_net_ratio_60d accumulation, neg(evt_holder_num_chg), neg(evt_pledge_ratio), and evt_repurchase_amount_90d/cap, backed by min(cs_rank(dv_ttm), cs_rank(dv_ratio)) or 1/pb and quiet volume continuity." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.08 --max-total-cost 80.00 --json

# [6/8] W2-06 (Parent B / C8-05 equiv: PE vs PE-TTM dispersion repair + benchmark resilience + low turnover)
qsuite llm-mine propose --arena 6 --model-id 20 \
  --title "csi800_w2_06_pe_dispersion_bench_invto" \
  --topic "CSI 800 PE-vs-PE-TTM valuation dispersion repair paired with benchmark-relative resilience and low-turnover chip lock" \
  --prefer-groups "benchmark,cap_valuation,ohlcv" \
  --guidance "HARD GUARDRAILS (CSI 800 5d gate, fee_bps=15.0): (1) TURNOVER GUARDRAIL: Global target 2sTO in [0.018, 0.042] (route sweet spot [0.020, 0.040]); DO NOT cross the 0.050 CSI 800 fee cliff. Use one 80d-120d anchor and 22d-32d terminal ts_decay_linear. (2) HARD BANS & ANTI-CLONE: Strictly ban low-trough rebound chasing (vwap/bench_close vs ts_min), sparse benchmark-down zero masks, #71189 and #70931 clone walls, raw positive turnover_rate_f multipliers, linear additive tails, fundamental (fin_*), intraday (id_*), standalone margin/short fields, unavailable ownership and etf field groups. (3) VOL CONTROL: Pure native with log1p and inverse turnover crowding damping. (4) MECHANISM: Measure compression of valuation disagreement abs(log1p(max(pe,0)) - log1p(max(pe_ttm,0))) (where pe>0 and pe_ttm>0) paired with slow benchmark-relative stability (close/bench_close 80d-120d drawdown resilience, not short rebound) and inverse turnover crowding neg(ts_mean(turnover_rate_f, 20)) via conjunctive min/sqrt(mul(...))." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.07 --max-total-cost 80.00 --json

# [7/8] W2-07 (Parent C / C8-08 equiv: Last-30m / first-30m & ret-vol correlation, VoV + 0.35x partial vol control)
qsuite llm-mine propose --arena 6 --model-id 20 \
  --title "csi800_w2_07_id_last30m_corr_ret_vol" \
  --topic "CSI 800 orthogonal intraday close-vs-open session drift and return-volume correlation stabilized by VoV" \
  --prefer-groups "intraday,ohlcv,cap_valuation" \
  --guidance "HARD GUARDRAILS (CSI 800 5d gate, fee_bps=15.0): (1) TURNOVER GUARDRAIL: Global target 2sTO in [0.018, 0.042] (route sweet spot [0.018, 0.036]); DO NOT cross the 0.050 CSI 800 fee cliff. Use 90d-120d VoV denominator ts_std(log1p(id_vol), anchor) and 22d-32d terminal ts_decay_linear. (2) HARD BANS & ANTI-CLONE: Strictly ban downside-vol-share and path-efficiency trap fields, bare execution-minus-smart-VWAP clones of #70931, #71189 clones, sparse benchmark-down zero masks, fundamental (fin_*), unavailable ownership and etf field groups. (3) VOL CONTROL: Target corr_vol >= -0.24 using exact dimensionally matched sub(core, mul(0.35, mul(beta, vol))) with single ts_regbeta_if against 20d return std, or soft_rational_squash. (4) MECHANISM: Focus on id_ret_last30m minus/vs id_ret_first30m institutional session drift, id_corr_ret_vol, and id_corr_ret_vol_lag1 persistence." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.07 --max-total-cost 80.00 --json

# [8/8] W2-08 (Parent C / C8-07 equiv: Rank-interacted smart-Q VWAP + Amihud / last-30m volume share)
qsuite llm-mine propose --arena 6 --model-id 20 \
  --title "csi800_w2_08_id_smartq_amihud_rank" \
  --topic "CSI 800 quantity-weighted smart VWAP execution coupled with Amihud illiquidity and closing-session volume share" \
  --prefer-groups "intraday,ohlcv,cap_valuation" \
  --guidance "HARD GUARDRAILS (CSI 800 5d gate, fee_bps=15.0): (1) TURNOVER GUARDRAIL: Global target 2sTO in [0.018, 0.042] (route sweet spot [0.018, 0.036]); DO NOT cross the 0.050 CSI 800 fee cliff. Use 90d-120d baseline anchor and 22d-32d terminal ts_decay_linear. (2) HARD BANS & ANTI-CLONE: Strictly ban bare execution-minus-smart-VWAP clones of #70931, #71189 clones, downside-vol-share and path-efficiency trap fields, sparse benchmark-down zero masks, fundamental (fin_*), unavailable ownership and etf field groups. (3) VOL CONTROL: Target corr_vol >= -0.24 via safe_div(x, add(1, abs(x))) plus optional exact dimensionally matched sub(core, mul(0.35, mul(beta, vol))). (4) MECHANISM: Combine cs_rank of id_smart_q_vwap_ratio (quantity-weighted smart execution) with cs_rank of log1p(id_amihud) stability, id_vol_share_last30m vs id_vol_share_first30m balance, and id_skew/id_kurt bounded tail discipline via conjunctive min/sqrt(mul(...))." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.07 --max-total-cost 80.00 --json
```

---

## 3. 去陷阱与禁用红线清单（隔离说明区）

<!-- PROHIBITED_ZONE_START -->
> **说明**：本节仅列明 **严禁进入 Wave 2 正向表达式、提示词推荐字段或 GP 配置** 的已证伪陷阱、虚假别名与不可用字段组，与 §2 CLI 推荐区及 §4 GP 模板区物理隔离。

| 禁用项 | 类别 | 实证依据（`39ad001` / `f49b1f5`） | 正向替代方案 |
|---|---|---|---|
| `id_down_vol_share` | 高杀翻号陷阱 | Wave 1 `0/173`（`0.00%`）`IR >= 0.80`，贡献 `4/5` 自动翻号 | `id_ret_last30m`、`id_ret_first30m`、`id_corr_ret_vol` |
| `id_path_efficiency` | 零产出死胡同 | Wave 1 `0/86`（`0.00%`）`IR >= 0.80` | `id_corr_ret_vol_lag1`、`id_vol_share_last30m` |
| `where(lt(bench_close,bench_open),x,0)` | 稀疏日掩码伪指标 | 将 `~76.6%` 交易日归零，伪造 `margin_bps ≈ +86..+92` 但 `rank_autocorr_1d = 0.2343` | 连续软分母 / 慢锚平滑（受 `min_rank_autocorr_1d = 0.80` 硬拦截） |
| `#71189` / `#70931` 克隆墙 | 高相关去重墙 | `10` 条 dup + `7` 条 `too_correlated` 100% 撞在 `#71189`（`dv_ratio/dv_ttm + adverse overnight gap`）与 `#70931`（裸 `close/vwap - id_smart_vwap_ratio`） | `W2-05` 改走解禁/增持/质押/回购治理；`W2-07/08` 改走 `id_ret_last30m` 与排名交互 `id_smart_q_vwap_ratio` |
| `fin_op_profit_ttm`、`fin_net_profit_dedt_ttm` | 虚假/不存在字段名 | Wave 1 `P61`/`P62` 别名漂移；`capabilities.json` 100 字段白名单中不存在 | 真实字段 **`fin_profit_dedt_ttm`**（`fundamental` 组） |
| `security_ownership` / `ownership` / `etf` | 禁用/不可用字段组 | `cn_a` 靶场数据不可用，全线零豁免禁采 | 无（严禁出现在 `--prefer-groups` 或 GP `space.field_groups`） |
| `fundamental` / `cap_valuation` / `flow_margin`（写入 GP JSON 时） | 旧 GP 后端 `HTTP 422` 不兼容规范名 | `f49b1f5` 实测 `task 3363` 尝试 1 返回 `HTTP 422 unknown variant` | 仅在 `configs/gp/*.json` 使用旧枚举 `financial_report`、`daily_basic`、`price_volume`、`events`、`money_flow`、`margin_trading`、`intraday` |
<!-- PROHIBITED_ZONE_END -->

---

## 4. 三路合法旧枚举 Hybrid GP `80×10`（`$0` token）模板与点火命令

### 4.1 模板参数与 `Arena 5` `000906.SH` `5d` 初始赢家种子对照表

全部 3 份配置严格对齐 `f49b1f5` 服务端 `GpConfig` 真实 9 键 schema（**禁止**在 JSON 内添加 `arena_id` / `discovery_end_date` 等未知键以免触发 `HTTP 422`；目标靶场通过 CLI `--arena 6` 绑定，数据盲态截止 `discovery_end_date <= "2024-12-31"` 由靶场 6 强制约束）：

- `evolution.population_size = 80`、`evolution.generations = 10`
- `quality_gate.auto_flip_sign = false`、`quality_gate.min_rank_ic_mean = 0.009`、`quality_gate.min_ir = 0.8`、`quality_gate.min_fitness = 0.3`、`quality_gate.min_margin_bps = 15.0`、`quality_gate.max_two_sided_turnover = 0.1`、`quality_gate.min_rank_autocorr_1d = 0.8`
- `dedup_gate.allow_replace = false`、`fitness.turnover_target = 0.04`、`fitness.turnover_penalty = 0.8`、`fitness.min_rank_autocorr = 0.9`
- 零 `"eval"` / `"evals"` 键、零 `ownership` / `etf`、零 `fundamental` / `cap_valuation` / `flow_margin` 新枚举名

| 腿 | 模板路径 | 合法旧 GP 枚举（`space.field_groups`） | `seed_factor_ids`（`Arena 5` `5d` 初始种子） | `rng_seed` |
|---|---|---|---|---:|
| **腿 A（基本面）** | [`configs/gp/arena6_hybrid_gp_leg_fund_template.json`](../../configs/gp/arena6_hybrid_gp_leg_fund_template.json) | `["financial_report", "daily_basic", "price_volume"]` | `[71838, 71495, 71180, 71034, 71526, 71465, 71672, 71514, 71767, 71033]` (`10` 枚) | `60801001` |
| **腿 B（资金/事件）** | [`configs/gp/arena6_hybrid_gp_leg_flow_event_template.json`](../../configs/gp/arena6_hybrid_gp_leg_flow_event_template.json) | `["events", "money_flow", "margin_trading", "daily_basic", "price_volume"]` | `[71659, 71905, 71189, 71191, 70888, 70909, 71942, 71536]` (`8` 枚) | `60801002` |
| **腿 C（日内）** | [`configs/gp/arena6_hybrid_gp_leg_intraday_template.json`](../../configs/gp/arena6_hybrid_gp_leg_intraday_template.json) | `["intraday", "price_volume"]` | `[70931, 71643, 71737, 71456]` | `60801003` |

#### 4.1.1 `FS#120 / FS#122` 滚动赢家种子来源、合规核验与换手压缩标注（Offline-16）

`GpConfig` 无种子数量硬上限（`population_size = 80, seed_ratio = 0.4` 分配 `32` 个种子初始席位，可均匀覆盖 `8..10` 枚种子），因此完整保留既有 verified `Arena 5 5d` 头部种子（腿 A `F#71838/71495/71180/71034/71526`；腿 B `F#71659/71905/71189`），并补充 `FS#120 / FS#122` 最高频合规滚动赢家各 `5` 枚。全部 `10` 枚新增种子均经只读 `qsuite factor-set show 120/122 --study 24 --json` 与分页 `qsuite factor list --arena 5 --limit 200 --json` 逐一核验：**`arena_ids == [5]`、`source == "llm"`、`discovery_end_date == "2024-12-31"`、`0` `ownership / etf`、`0` 跨腿族系泄露**，且完全兼容旧 GP 枚举（JSON 内零 `fundamental` / `cap_valuation` / `flow_margin`）。

| 腿 / 来源池 | 新增 `F#` | `slices_present` (切片序号) | `Arena 5` `5d` (`IR / IC5 / ICIR5 / mbps`) | `A5 2sTO` | `Study 24` (`IR / mbps`) | 兼容组 / 变异压缩备注 |
|---|---|---|---:|---:|---|---|
| 腿 A (`FS#120`) | `71465` | `8/8` (`0..7`) | `0.332 / 0.0195 / 0.404 / 8.0` | `0.0354` | `2.068 / 54.9` | `fundamental,ohlcv,industry`；`< 0.05` 低换手 |
| 腿 A (`FS#120`) | `71672` | `7/8` (`0,1,2,3,5,6,7`) | `0.509 / 0.0142 / 0.289 / 12.4` | `0.0443` | `1.079 / 29.9` | `fundamental,cap_valuation,industry`；`< 0.05` 低换手 |
| 腿 A (`FS#120`) | `71514` | `6/8` (`2..7`) | `1.109 / 0.0099 / 0.278 / 32.6` | `0.0263` | `2.169 / 66.3` | `Arena 6` `5d` 门禁 PASS；`< 0.05` 低换手 |
| 腿 A (`FS#120`) | `71767` | `6/8` (`2..7`) | `0.858 / 0.0168 / 0.422 / 16.4` | `0.0490` | `1.405 / 28.0` | `Arena 6` `5d` 门禁 PASS；`< 0.05` 低换手 |
| 腿 A (`FS#120`) | `71033` | `4/8` (`4..7`) | `0.878 / 0.0232 / 0.375 / 48.4` | `0.0227` | `0.642 / 61.3` | `Arena 6` `5d` 门禁 PASS；`< 0.05` 低换手 |
| 腿 B (`FS#122`) | `71191` | `8/8` (`0..7`) | `0.956 / 0.0263 / 0.437 / 26.7` | `0.0444` | `0.510 / 21.9` | `Arena 6` `5d` 门禁 PASS；`< 0.05` 低换手 |
| 腿 B (`FS#122`) | `70888` | `7/8` (`0,1,2,4,5,6,7`) | `0.299 / 0.0170 / 0.322 / 3.5` | **`0.0913`** | `0.269 / 4.0` | **`2sTO >= 0.05`**：供 `Arena 6` `max_2sTO=0.10` / `turnover_target=0.04` 变异压缩参考 |
| 腿 B (`FS#122`) | `70909` | `6/8` (`0..5`) | `0.513 / 0.0128 / 0.303 / 5.1` | **`0.0812`** | `-0.908 / -11.6` | **`2sTO >= 0.05`**：纯 `flow_margin`，供 `Arena 6` `max_2sTO=0.10` / `turnover_target=0.04` 变异压缩参考 |
| 腿 B (`FS#122`) | `71942` | `6/8` (`1,2,3,4,6,7`) | `0.251 / 0.0136 / 0.234 / 6.5` | **`0.0513`** | `1.123 / 30.9` | **`2sTO >= 0.05`**：供 `Arena 6` `max_2sTO=0.10` / `turnover_target=0.04` 变异压缩参考 |
| 腿 B (`FS#122`) | `71536` | `4/8` (`4..7`) | `0.910 / 0.0235 / 0.349 / 37.4` | `0.0333` | `1.372 / 70.3` | `Arena 6` `5d` 门禁 PASS；`< 0.05` 低换手 |

- **既有种子覆盖与排除说明**：原腿 A 种子 `F#71526` 已在 `FS#120` 占 `3/8` 席（`[4,5,6]`）；`FS#120` 中 `F#70830`（`7/8`, `2sTO=0.0635`）及 `F#71209`（`6/8`, 跨腿含资金流）未入选，`FS#122` 中 `F#71989`（`7/8`, `A5 IR=-0.434` 负号）及 `F#71779`（`5/8`, 含 `benchmark`）未入选。
- **种子 AST 兼容提示**：保留的原腿 B 初始种子 `F#71905`（含 `fundamental` + `event`）与 `F#71189`（含 `benchmark` + `event`）在正式点火 `qsuite gp start` 前仍需关注其跨组字段与腿 B `space.field_groups` 的解析兼容性（新增 `5` 枚腿 B 种子均含 `0` `fundamental` / `0` `benchmark` / `0` `intraday`）。

### 4.2 三路 Hybrid GP 点火命令（`$0` token，须在 `PR #281` 修复 `ExactDedup` 后执行）

```bash
# ==============================================================================
# Step C: CSI 800 Arena 6 — 3-Leg Hybrid GP 80x10 ($0 token)
# DO NOT RUN until Wave 3C --live PASS and PR #281 ExactDedup fix is live.
# (Item 337 FS#120/FS#122 seeds already refreshed in Offline-16.)
# ==============================================================================
qsuite gp start --arena 6 \
  --config configs/gp/arena6_hybrid_gp_leg_fund_template.json \
  --name arena6_hybrid_gp_leg_fund_80x10 --json

qsuite gp start --arena 6 \
  --config configs/gp/arena6_hybrid_gp_leg_flow_event_template.json \
  --name arena6_hybrid_gp_leg_flow_event_80x10 --json

qsuite gp start --arena 6 \
  --config configs/gp/arena6_hybrid_gp_leg_intraday_template.json \
  --name arena6_hybrid_gp_leg_intraday_80x10 --json
```

---

## 5. 发车前核对清单（Pre-flight Checklist）

- [ ] **1. Wave 3C 上线 `--live` 验收 `PASS`**：执行 `scripts/accept_qsuite_wave3c_scaffold.py --live` 确认 Gate C1（`PR #279` `factor corr`）、Gate C2（`PR #281`）、Gate C3（`PR #271` `--profile csi800_5d` 或 `both`）、Gate C4（`PR #275` `proposal_id`/`job_id` 结构化外键）全部 `PASS`。
- [ ] **2. 核验 `PR #271` 建场 flag 并创建 `arena_id = 6`**：执行 `qsuite mining-arena create --help` 确认 `--primary-ic-horizon` / `--min-rank-ic-5d` / `--min-rank-ic-ir-5d` 最终命名后创建靶场，再以 `qsuite mining-arena show 6 --json` 复核 `000906.SH`、`H00300.CSI`、`sector_size`、`open`、`min_list_days=60`、`fee_bps=15.0`、`2018-01-02..2024-12-31`、`0.009/0.22/15.0/0.10/0.80`。
- [ ] **3. 确认 `PR #281` `ExactDedup` 已修复（GP 启动硬门禁）**：验证 `ExactDedup` 动态预热期 `> 110d` 零崩溃（不会复现 `task 3363` `factor warmup of 200 days exceeds context maximum of 110 days`），且 `auto_flip_sign = false` 下 Hall of Fame 负向挤占率为 `0.0%`、零无效 `window_probe` 浪费。
- [x] **4. 合入并核查 `Item 337`（`Parent A 440 + Parent B 469`）最终滚动 `5d` 赢家种子 ID**：`Item 337`（`FS#120 / FS#122`）滚动赢家已于 Offline-16 合入刷新至腿 A（`10` 枚）与腿 B（`8` 枚）模板（均满足 `arena_ids == [5]`、`source == "llm"`、`discovery_end_date <= "2024-12-31"`、零 `ownership/etf`、合法旧 GP 枚举；腿 B `F#70888/70909/71942` 的 `2sTO >= 0.05` 已明示供 `Arena 6` `max_2sTO=0.10` 变异压缩参考），仅剩 `Wave 3C --live` + `PR #281 ExactDedup` 修复确认与 `arena_id = 6` 建场即可点火。
- [ ] **5. 盲态与水印预检**：确认 `Study 24` 仍为 `Seg2 LOCKED`（`2025-01-02..null`），第 8 阶段 `PR #256` 水印锚点仍锁定 `26,234`（[`csi800_arena5_w1_pr256_snapshot.json`](data/csi800_arena5_w1_pr256_snapshot.json)）、`manual = 116`、`Arena 1` 哨兵 `10/10` 完好、`Arena 1..5` 计数零漂移。
- [ ] **6. 完工后 `PR #275` 原生零溢出审计**：待 8 路 LLM 与 3 路 GP 终态后执行：

```bash
uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
  python scripts/audit_csi800_arena6_wave2.py --live --strict-pr275 \
  --out scratch/csi800_arena6_w2_audit_result.json
```
