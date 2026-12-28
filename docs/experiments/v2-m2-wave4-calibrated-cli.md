# `v2-M2` Wave 4 法医精修版八路一键复制 CLI 速查卡（Offline-3）

- **交付日期**：2026-12-27
- **校准基线**：基于 [`v2-m2-wave3-audit-and-wave4-plan.md`](./v2-m2-wave3-audit-and-wave4-plan.md) §4.3 原草案与 [`v2-m2-3wave-offline-forensics.md`](./v2-m2-3wave-offline-forensics.md)（Offline-2 三波 `4,160` 候选全量法医结论）精修。
- **⚠️ 零写操作硬红线**：本速查卡 **100% 离线生成，绝对未调用任何 `qsuite llm-mine propose`**；所有命令均绑定 `--arena 4 --model-id 20`，仅待林溪审核与主人拍板后统一复制提单。
- **静态合规门禁**：本文 §3 全部 8 条 CLI 命令已由 [`tests/test_wave4_cli_and_forensics.py`](../../tests/test_wave4_cli_and_forensics.py) 做自动化静态解析与全量合规断言（100% 离线确定性验证）。

---

## 1. 相对 Wave 3 原草案（§4.3）的三项法医精准微调

| 微调维度 | Wave 3 原草案（§4.3） | Offline-2 法医证据（`4,160` 候选 / `2,161` 评测） | **Wave 4 精修版固化规格** |
|---|---|---|---|
| **① 黄金换手窗精准收敛** | 宽泛写为 `0.06–0.22` / `0.08–0.20`，未统一指定衰减算子 | `< 0.04` 导致 **`75.6%`** 高 IR 因子死于 `rank_ic_1d < 0.015` 且慢窗去重撞车 **`50–67%`**；`[0.06, 0.10)` 通过率 **`11.0%`（4.5×）**、`P(ic1\|IR) = 100%`；`> 0.12` 扣费拖累使 `IR >= 0.80` 跌至 **`3.7%`** | 全 8 路统一锁定 **`2sTO in [0.05, 0.12]`**，强制采用 **`10d-25d` 中频窗口 + `ts_decay_linear`**（`--max-turnover` 同步收敛至 `0.18–0.20`，既防过慢又防过快） |
| **② 量纲正确部分去波 + 禁双阶 / OLS** | 仅笼统写 `0.35–0.55x ts_regbeta_if`，未写完整公式，也未明禁双阶连环 | `ts_regbeta_if_partial` 中位 `IR = -0.558` 源于 LLM 误写错量纲 `sub(core, w*beta)`；双阶连环 `ts_regbeta_if`（`n=172`）中位 `IR = -0.146 / Top5 = -3.37%`；行业 OLS 硬剥波 `0/20` 全灭 | 显式写出量纲正确公式 **`sub(core, mul(0.45, mul(beta, vol)))`**，明确禁用错量纲 `sub(core, w*beta)`、双阶连环 `ts_regbeta_if` 及 100% 行业 OLS 硬剥波 |
| **③ Top T1/T2 原生免去波原语注入** | 仅列举 `add(0.5, mul(0.5, cs_rank(circ_cap)))` | `1,937` 原生正向样本实测排序：`sqrt(cs_rank(circ_cap))` 高流动低波率 **`72.0%`**、`where` **`66.8%`**、`ts_decay_linear` **`61.3%`**、`cs_ind_neutralize_industry` 最高中位 `IR (+0.292)`、`log1p` 唯一正中位 `Top5 (+0.35%)`、`F#63398` VoV 抵消最高中位 `ic1 (+0.0144)` | 全 8 路显式优先推荐 **`sqrt(cs_rank(circ_cap))`、`where`、`log1p`、`cs_ind_neutralize_industry`**（腿 C 叠加 **`F#63398` VoV 抵消**）；彻底净化提示词，命令正文零出现非标字段与不存在算子 |

---

## 2. 八路精修槽位速览表（`2 腿 A + 4 腿 B + 2 腿 C = 8`）

| 路号 | 纯净腿 | `title` | `prefer-groups` | 目标 `2sTO` (`--max-turnover`) | 首选 T1/T2 原语 | 关键硬禁令 |
|---:|---|---|---|---:|---|---|
| **W4-01** | 腿 A（2022 熊市盾） | `v2m2_w4_01_fund_2022_cash_defensive_mid` | `fundamental,cap_valuation,ohlcv` | `[0.05, 0.12]` (`0.18`) | `sqrt(cs_rank(circ_cap))`, `ts_decay_linear`, `cs_ind_neutralize_industry`, `log1p`, `where` | 禁 `id_*` / `ownership` / `etf` / 线性尾接 / 行业 OLS / 双阶 `ts_regbeta_if` |
| **W4-02** | 腿 A（F9 墓碑软惩罚） | `v2m2_w4_02_fund_f9_lowprice_distress_soft` | `fundamental,event,cap_valuation,ohlcv` | `[0.05, 0.12]` (`0.18`) | `log1p(to_raw_number(raw_close))`, `sqrt(cs_rank(circ_cap))`, `where`, `cs_ind_neutralize_industry`, `ts_decay_linear` | **显式禁硬截断**；禁 `id_*` / `ownership` / `etf` / 线性尾接 / 双阶 `ts_regbeta_if` |
| **W4-03** | 腿 B（股息大单 2022） | `v2m2_w4_03_val_div_elg_midfreq_2022` | `cap_valuation,flow_margin,ohlcv` | `[0.05, 0.12]` (`0.18`) | `sqrt(cs_rank(circ_cap))`, `where`, `log1p`, `cs_ind_neutralize_industry`, `ts_decay_linear` | 禁 `fin_*` / `id_*` / `ownership` / `etf` / 线性尾接 / 双阶 `ts_regbeta_if` |
| **W4-04** | 腿 B（解锁 `#28` 大单） | `v2m2_w4_04_elg_flow_midfreq_volclean` | `flow_margin,ohlcv,cap_valuation` | `[0.05, 0.12]` (`0.20`) | `sqrt(cs_rank(circ_cap))`, `where`, `log1p`, `cs_ind_neutralize_industry`, `ts_decay_linear` | 禁估值倍数（正交 W4-03）；禁 `fin_*` / `id_*` / `ownership` / `etf` / 线性尾接 |
| **W4-05** | 腿 B（两融逆向中频） | `v2m2_w4_05_margin_contrarian_midfreq` | `flow_margin,cap_valuation,ohlcv` | `[0.05, 0.12]` (`0.20`) | `sqrt(cs_rank(circ_cap))`, `where`, `log1p`, `cs_ind_neutralize_industry`, `ts_decay_linear` | 仅两融字段（正交 W4-03/04）；禁 `fin_*` / `id_*` / `ownership` / `etf` / 线性尾接 |
| **W4-06** | 腿 B（治理/PEAD 事件） | `v2m2_w4_06_event_gov_midfreq_confirm` | `event,cap_valuation,ohlcv` | `[0.05, 0.12]` (`0.18`) | `sqrt(cs_rank(circ_cap))`, `where`, `log1p`, `cs_ind_neutralize_industry`, `ts_decay_linear` | 禁 `fin_*` / `id_*` / `ownership` / `etf` / 线性尾接 / 双阶 `ts_regbeta_if` |
| **W4-07** | 腿 C（快日内 VoV 抵消） | `v2m2_w4_07_id_vov_midfreq_highliq` | `intraday,ohlcv,cap_valuation` | `[0.05, 0.12]` (`0.20`) | **`F#63398` VoV 抵消**, `sqrt(cs_rank(circ_cap))`, `log1p`, `where`, `cs_ind_neutralize_industry`, `ts_decay_linear` | 禁 `-id_vol` / `fin_*` / `ownership` / `etf` / 线性尾接 / 双阶 `ts_regbeta_if` |
| **W4-08** | 腿 C（快日内×基准流动） | `v2m2_w4_08_id_bench_asym_liq_midfreq` | `intraday,benchmark,ohlcv,cap_valuation` | `[0.05, 0.12]` (`0.20`) | **`F#63398` VoV 抵消**, `amount/bench_amount`, `sqrt(cs_rank(circ_cap))`, `where`, `log1p`, `cs_ind_neutralize_industry` | 禁 `-id_vol` / `fin_*` / `flow_margin` / `ownership` / `etf` / 线性尾接 |

---

## 3. 法医精修版 Wave 4 八路一键复制 CLI 命令（全绑 `--arena 4 --model-id 20`）

> **操作提示**：以下 8 条命令已通过 `capabilities.json` 字段/算子白名单与离线静态合规门禁校验；审批通过后按序执行即可。

```bash
# ==============================================================================
# v2-M2 Wave 4 — 法医精修版 8 路一键复制 CLI 命令（--arena 4 --model-id 20）
# 严禁提前提单！待林溪审核 & 主人批准后统一执行（codex_cli 8 并发）
# Offline-2 三项精修全部固化：
#   1) 2sTO 黄金窗 [0.05, 0.12]（10d-25d + ts_decay_linear）
#   2) 量纲正确部分去波 sub(core, mul(0.45, mul(beta, vol)))，禁错量纲/双阶/OLS
#   3) 优先 T1/T2 原生免去波原语（sqrt(cs_rank(circ_cap)), where, log1p, cs_ind_neutralize_industry, VoV）
# ==============================================================================

# [1/8] W4-01（腿 A：慢基本面 2022 熊市防御盾 — 修正 #33，锁定 2sTO [0.05, 0.12]）
qsuite llm-mine propose --arena 4 --model-id 20 \
  --title "v2m2_w4_01_fund_2022_cash_defensive_mid" \
  --topic "Pure fundamental 2022 bear-market defensive quality (cashflow, recurring profit, dividend, balance-sheet buffer) with 10d-25d ts_decay_linear repricing and high liquidity" \
  --prefer-groups "fundamental,cap_valuation,ohlcv" \
  --guidance "HARD GUARDRAILS: (1) STRICTLY BAN linear additive tail-appending ('+ w1*cs_rank(cap) + w2*cs_rank(vol)'); use multiplicative capacity scaling mul(quality, sqrt(cs_rank(circ_cap))) or mul(quality, add(0.5, mul(0.5, cs_rank(circ_cap)))) for 100% native positive orientation. (2) STRICTLY EXCLUDE intraday (id_*), unavailable ownership and etf fields. (3) VOL CONTROL FORMULA & BANS: STRICTLY BAN 100% cross-sectional industry OLS vol-stripping, STRICTLY BAN double-stage chained ts_regbeta_if, and STRICTLY BAN dimension-mismatched sub(core, w*beta); whenever partial vol control is used, write the dimensionally exact formula sub(core, mul(0.45, mul(beta, vol))) with beta=ts_regbeta_if(core, vol, ok, 40). (4) GOLDEN TURNOVER WINDOW: Target 2sTO in [0.05, 0.12] using 10d-25d windows and ts_decay_linear (avoid <0.04 over-smoothing that kills 75.6% of high-IR factors on rank_ic_1d and causes 50-67% dedup collisions, and avoid >0.12 fee drag). TARGET: corr_vol in [-0.15, +0.10], corr_size >= +0.25, corr_liq >= +0.05, rank_ic_1d >= 0.016, sector_size neutralized. MECHANISM: Strengthen 2022 bear-market defense by pairing cashflow/earnings/balance-sheet resilience (fin_ocf_ttm, fin_profit_dedt_ttm, fin_roe_dt, fin_gross_margin, fin_money_cap, fin_cur_liab, dv_ttm, dv_ratio) with 10d-25d valuation/turnover repricing (pe_ttm, pb, ps_ttm, turnover_rate_f) and amount/circ_cap backing. Prioritize proven native zero-post-neutralize primitives: sqrt(cs_rank(circ_cap)), where, log1p, cs_ind_neutralize_industry, and ts_decay_linear." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.18 --max-total-cost 80.00 --json

# [2/8] W4-02（腿 A：慢基本面 + Backlog #7 F9 墓碑上游连续平滑软惩罚，严禁硬截断）
qsuite llm-mine propose --arena 4 --model-id 20 \
  --title "v2m2_w4_02_fund_f9_lowprice_distress_soft" \
  --topic "Core fundamental/PEAD acceleration with upstream continuous smooth soft penalty on low-price x financial-distress delisting tail risk (Backlog #7 F9, zero hard truncation)" \
  --prefer-groups "fundamental,event,cap_valuation,ohlcv" \
  --guidance "HARD GUARDRAILS: (1) STRICTLY BAN linear additive tail-appending ('+ w1*cs_rank(cap) + w2*cs_rank(vol)'); use multiplicative capacity scaling mul(quality, sqrt(cs_rank(circ_cap))) or free_cap weighting for 100% native positive orientation. (2) STRICTLY BAN hard truncation / hard binary price cutoffs or hard exclusion filters (proven harmful in F9 tombstone tests). (3) STRICTLY EXCLUDE intraday (id_*), unavailable ownership and etf fields. (4) VOL CONTROL FORMULA & BANS: STRICTLY BAN 100% industry OLS vol-stripping, STRICTLY BAN double-stage chained ts_regbeta_if, and STRICTLY BAN dimension-mismatched sub(core, w*beta); if applying partial vol control, use exact sub(core, mul(0.45, mul(beta, vol))). (5) GOLDEN TURNOVER WINDOW: Target 2sTO in [0.05, 0.12] via 10d-25d windows and ts_decay_linear. TARGET: corr_vol in [-0.15, +0.10], corr_size >= +0.25, corr_liq >= +0.05, rank_ic_1d >= 0.016, sector_size neutralized. MECHANISM: Pair quarterly profitability/cashflow/PEAD acceleration (fin_profit_dedt_ttm, fin_ocf_sq, fin_net_profit_sq, fin_net_profit_yoy, evt_forecast_pchg, evt_express_net_profit) and 10d-25d repricing with an UPSTREAM CONTINUOUS SMOOTH SOFT PENALTY for delisting tail risk: interact continuous low-price rank (1 - cs_rank(log1p(to_raw_number(raw_close)))) ONLY multiplicatively with financial distress indicators (fin_total_liab/fin_total_assets, negative fin_profit_dedt_ttm or fin_ocf_ttm, evt_forecast_is_loss, evt_pledge_ratio) via bounded clip/where soft discount so healthy low-price value stocks stay untouched. Prioritize T1/T2 native primitives: sqrt(cs_rank(circ_cap)), where, log1p, cs_ind_neutralize_industry, and ts_decay_linear." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.18 --max-total-cost 80.00 --json

# [3/8] W4-03（腿 B：零重叠第 3 腿 alpha_c — 股息/估值底 × 中频大单吸筹，2022 熊市主力）
qsuite llm-mine propose --arena 4 --model-id 20 \
  --title "v2m2_w4_03_val_div_elg_midfreq_2022" \
  --topic "Zero-fundamental 3rd-leg 2022 defensive anchor: dividend/PB/PS valuation floor fused with 10d-25d extra-large institutional absorption in 2sTO [0.05, 0.12]" \
  --prefer-groups "cap_valuation,flow_margin,ohlcv" \
  --guidance "HARD GUARDRAILS: (1) STRICTLY BAN linear additive tail-appending ('+ w1*cs_rank(cap) + w2*cs_rank(vol)'); use structural amount/circ_cap scaling and mul(quality, sqrt(cs_rank(circ_cap))) for 100% native positive orientation. (2) STRICTLY EXCLUDE fundamental (fin_*), intraday (id_*), unavailable ownership and etf fields (pure zero-overlap 3rd leg). (3) VOL CONTROL FORMULA & BANS: STRICTLY BAN 100% industry OLS vol-stripping, STRICTLY BAN double-stage chained ts_regbeta_if, and STRICTLY BAN dimension-mismatched sub(core, w*beta); when using partial vol control, write exact sub(core, mul(0.45, mul(beta, vol))). (4) GOLDEN TURNOVER WINDOW: Target 2sTO in [0.05, 0.12] via 10d-25d windows and ts_decay_linear (escape Wave 1-3 <0.04 dedup congestion). TARGET: corr_vol in [-0.15, +0.10], corr_size >= +0.25, corr_liq >= +0.05, rank_ic_1d >= 0.016, sector_size neutralized. MECHANISM: Scale proven Wave 2 F#67341/F#67518 and Wave 3 F#68373 bear-market winners into the [0.05, 0.12] turnover sweet spot: pair valuation yields (dv_ttm, dv_ratio, 1/pb, 1/ps_ttm, 1/pe_ttm) with 10d-25d institutional extra-large/large order-flow accumulation (mf_buy_elg_amount, mf_sell_elg_amount, mf_buy_lg_amount, mf_sell_lg_amount, mf_main_net_amount normalized by amount or circ_cap). Prioritize native zero-post-neutralize primitives: sqrt(cs_rank(circ_cap)), where, log1p, cs_ind_neutralize_industry, and ts_decay_linear." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.18 --max-total-cost 80.00 --json

# [4/8] W4-04（腿 B：零重叠第 3 腿 alpha_c — 解锁 Wave 3 #28 高 IR 大单资金流遗珠）
qsuite llm-mine propose --arena 4 --model-id 20 \
  --title "v2m2_w4_04_elg_flow_midfreq_volclean" \
  --topic "Medium-frequency (10d-25d) pure extra-large/large institutional order-flow absorption with dimensionally exact partial vol control to unlock Wave 3 #28 high-IR near-misses" \
  --prefer-groups "flow_margin,ohlcv,cap_valuation" \
  --guidance "HARD GUARDRAILS: (1) STRICTLY BAN linear additive tail-appending ('+ w1*cs_rank(cap) + w2*cs_rank(vol)'); use amount/circ_cap structural scaling and mul(quality, sqrt(cs_rank(circ_cap))) for 100% native positive orientation. (2) STRICTLY EXCLUDE fundamental (fin_*), intraday (id_*), unavailable ownership and etf fields. (3) DO NOT use valuation multiples (pe_ttm/pb/ps_ttm/dv_ttm/dv_ratio) so this slot stays strictly orthogonal to W4-03. (4) VOL CONTROL FORMULA & BANS: STRICTLY BAN 100% industry OLS vol-stripping, STRICTLY BAN double-stage chained ts_regbeta_if, and STRICTLY BAN dimension-mismatched sub(core, w*beta); use exact partial formula sub(core, mul(0.45, mul(beta, vol))) with single-stage ts_regbeta_if against 20d-40d return std. (5) GOLDEN TURNOVER WINDOW: Target 2sTO in [0.05, 0.12] via 10d-25d windows and ts_decay_linear (Wave 3 #28 F#68342 reached IR=1.08, cvol=-0.10 but died solely on rank_ic_1d=0.0108 at 2sTO=0.020). TARGET: corr_vol in [-0.15, +0.10], corr_size >= +0.25, corr_liq >= +0.05, rank_ic_1d >= 0.018, sector_size neutralized. MECHANISM: Build responsive 10d-25d institutional absorption on mf_buy_elg_amount, mf_sell_elg_amount, mf_buy_lg_amount, mf_sell_lg_amount, mf_main_net_amount, mf_main_net_vol vs contemporaneous return/amount/turnover_rate_f. Prioritize T1/T2 native primitives: sqrt(cs_rank(circ_cap)), where, log1p, cs_ind_neutralize_industry, and ts_decay_linear." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.20 --max-total-cost 80.00 --json

# [5/8] W4-05（腿 B：零重叠第 3 腿 alpha_c — 两融原生逆向拥挤度校准 + 黄金换手窗）
qsuite llm-mine propose --arena 4 --model-id 20 \
  --title "v2m2_w4_05_margin_contrarian_midfreq" \
  --topic "Native contrarian large-cap margin deleveraging, repayment resilience, and short-selling crowding relief in 10d-25d windows targeting 2sTO [0.05, 0.12]" \
  --prefer-groups "flow_margin,cap_valuation,ohlcv" \
  --guidance "HARD GUARDRAILS: (1) STRICTLY BAN linear additive tail-appending ('+ w1*cs_rank(cap) + w2*cs_rank(vol)'); normalize margin/short fields structurally by circ_cap, free_cap, or amount and apply mul(quality, sqrt(cs_rank(circ_cap))) for 100% native positive orientation. (2) STRICTLY EXCLUDE fundamental (fin_*), intraday (id_*), unavailable ownership and etf fields. (3) Focus strictly on margin/short fields (margin_balance, margin_buy, margin_repay, short_balance, short_volume, short_sell_volume, short_repay_volume) to stay orthogonal to W4-03/04. (4) VOL CONTROL FORMULA & BANS: STRICTLY BAN 100% industry OLS vol-stripping, STRICTLY BAN double-stage chained ts_regbeta_if, and STRICTLY BAN dimension-mismatched sub(core, w*beta); use exact partial formula sub(core, mul(0.45, mul(beta, vol))) if vol control is applied. (5) GOLDEN TURNOVER WINDOW: Target 2sTO in [0.05, 0.12] via 10d-25d windows and ts_decay_linear. TARGET: corr_vol in [-0.15, +0.10], corr_size >= +0.25, corr_liq >= +0.05, rank_ic_1d >= 0.016, sector_size neutralized. MECHANISM: Align native contrarian positive direction proven in Wave 2 #20 (high repayment ratio margin_repay/margin_buy, restrained financing churn, unwinding crowded leverage, low short-selling surge = positive forward returns) over 10d-25d windows. Prioritize T1/T2 native primitives: sqrt(cs_rank(circ_cap)), where, log1p, cs_ind_neutralize_industry, and ts_decay_linear." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.20 --max-total-cost 80.00 --json

# [6/8] W4-06（腿 B：零重叠第 3 腿 alpha_c — 纯治理/PEAD 事件中频 10-25d 高流动确认）
qsuite llm-mine propose --arena 4 --model-id 20 \
  --title "v2m2_w4_06_event_gov_midfreq_confirm" \
  --topic "Zero-fundamental corporate governance and PEAD catalysts (buyback, holder consolidation, low pledge, earnings forecast/express) confirmed by 10d-25d liquid absorption" \
  --prefer-groups "event,cap_valuation,ohlcv" \
  --guidance "HARD GUARDRAILS: (1) STRICTLY BAN linear additive tail-appending ('+ w1*cs_rank(cap) + w2*cs_rank(vol)'); use multiplicative capacity scaling mul(quality, sqrt(cs_rank(circ_cap))) or free_cap weighting for 100% native positive orientation. (2) STRICTLY EXCLUDE fundamental (fin_*), intraday (id_*), unavailable ownership and etf fields (pure zero-overlap 3rd leg). (3) VOL CONTROL FORMULA & BANS: STRICTLY BAN 100% industry OLS vol-stripping, STRICTLY BAN double-stage chained ts_regbeta_if, and STRICTLY BAN dimension-mismatched sub(core, w*beta); when using partial vol control, write exact sub(core, mul(0.45, mul(beta, vol))). (4) GOLDEN TURNOVER WINDOW: Target 2sTO in [0.05, 0.12] via 10d-25d windows and ts_decay_linear (events are an unsaturated 0% dedup-collision blue ocean). TARGET: corr_vol in [-0.15, +0.10], corr_size >= +0.25, corr_liq >= +0.05, rank_ic_1d >= 0.016, sector_size neutralized. MECHANISM: Build on Wave 3 #30 F#68337 (cleared rank_ic_1d=+0.0196) while boosting Top5 excess return and corr_liq >= +0.05: combine corporate governance supply-lock and PEAD catalysts (evt_repurchase_amount_90d, evt_holder_num_chg, evt_pledge_ratio, evt_holder_net_ratio_60d, evt_float_ratio_90d, evt_forecast_pchg, evt_express_net_profit, evt_express_roe) with 10d-25d liquid turnover expansion, downside-gap resilience, and valuation/dividend anchoring (dv_ttm, pb, amount, circ_cap). Prioritize T1/T2 native primitives: sqrt(cs_rank(circ_cap)), where, log1p, cs_ind_neutralize_industry, and ts_decay_linear." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.18 --max-total-cost 80.00 --json

# [7/8] W4-07（腿 C：原生免去波高流动快日内 — 加倍押注 #27 F#63398 VoV 抵消中频版）
qsuite llm-mine propose --arena 4 --model-id 20 \
  --title "v2m2_w4_07_id_vov_midfreq_highliq" \
  --topic "Medium-frequency (10d-25d) native zero-post-neutralize intraday F#63398 VoV-cancellation and downside-volume/skew absorption targeting 2sTO [0.05, 0.12]" \
  --prefer-groups "intraday,ohlcv,cap_valuation" \
  --guidance "HARD GUARDRAILS: (1) STRICTLY BAN raw negative volatility (-id_vol low-vol proxies) AND STRICTLY BAN linear additive tail-appending ('+ w1*cs_rank(cap) + w2*cs_rank(vol)'); use multiplicative capacity scaling mul(quality, sqrt(cs_rank(circ_cap))) or mul(quality, add(0.5, mul(0.5, cs_rank(circ_cap)))) for 100% native positive orientation. (2) STRICTLY EXCLUDE fundamental (fin_*), unavailable ownership and etf fields. (3) VOL CONTROL FORMULA & BANS: STRICTLY BAN 100% industry OLS vol-stripping, STRICTLY BAN double-stage chained ts_regbeta_if, and STRICTLY BAN dimension-mismatched sub(core, w*beta); prefer F#63398 VoV level-minus-dispersion cancellation first, or if partial vol control is needed write exact sub(core, mul(0.45, mul(beta, vol))). (4) GOLDEN TURNOVER WINDOW: Target 2sTO in [0.05, 0.12] via 10d-25d windows and ts_decay_linear (escape 66.7% slow-intraday dedup saturation). TARGET: liberate fast intraday sleeve from s=0.50 by hitting corr_vol in [-0.15, +0.10], corr_size >= +0.25, corr_liq >= +0.08, rank_ic_1d >= 0.018, sector_size neutralized. MECHANISM: Double down on Wave 3 #27 champion winners (F#68388, F#68301, F#68484) using F#63398 VoV cancellation (cs_rank(ts_mean(log1p(x), w)) - cs_rank(ts_std(log1p(x), w))) across id_skew, id_down_vol_share, id_up_vol_share, id_vol_share_first30m, id_vol_share_last30m, id_smart_vwap_ratio, id_path_efficiency, and close/vwap settlement support, combined with where, log1p, sqrt(cs_rank(circ_cap)), cs_ind_neutralize_industry, and ts_decay_linear." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.20 --max-total-cost 80.00 --json

# [8/8] W4-08（腿 C：原生免去波高流动快日内×基准 — 融合 #26 F#67863 与 #27 VoV 抵消）
qsuite llm-mine propose --arena 4 --model-id 20 \
  --title "v2m2_w4_08_id_bench_asym_liq_midfreq" \
  --topic "Fast high-liquidity intraday x benchmark asymmetric liquidity-expansion participation (fusing Wave 3 #26 F#67863 and #27 F#63398 VoV over 10d-25d)" \
  --prefer-groups "intraday,benchmark,ohlcv,cap_valuation" \
  --guidance "HARD GUARDRAILS: (1) STRICTLY BAN raw negative volatility (-id_vol) AND STRICTLY BAN linear additive tail-appending ('+ w1*cs_rank(cap) + w2*cs_rank(vol)'); use mul(quality, sqrt(cs_rank(circ_cap))) and amount/bench_amount scaling for 100% native positive orientation. (2) STRICTLY EXCLUDE fundamental (fin_*), flow_margin, unavailable ownership and etf fields (pure fast intraday-benchmark sleeve orthogonal to W4-07). (3) VOL CONTROL FORMULA & BANS: STRICTLY BAN 100% industry OLS vol-stripping, STRICTLY BAN double-stage chained ts_regbeta_if, and STRICTLY BAN dimension-mismatched sub(core, w*beta); prefer F#63398 VoV cancellation or exact partial formula sub(core, mul(0.45, mul(beta, vol))). (4) GOLDEN TURNOVER WINDOW: Target 2sTO in [0.05, 0.12] via 10d-25d windows and ts_decay_linear (avoid 66.7% slow benchmark+ohlcv dedup congestion). TARGET: corr_vol in [-0.15, +0.10], corr_size >= +0.25, corr_liq >= +0.08, rank_ic_1d >= 0.018, sector_size neutralized. MECHANISM: Fuse Wave 3 top IR champion F#67863 (#26, IR=1.368, cvol=-0.200, cliq=+0.070: asymmetric amount/bench_amount liquidity participation and contraction resilience) with 10d-25d intraday microstructure (id_ret_first30m, id_ret_last30m, id_smart_q_vwap_ratio, id_corr_ret_vol, id_corr_ret_vol_lag1, id_amihud) and bench_close upside-vs-downside conditional beta. Prioritize T1/T2 native primitives: F#63398 VoV cancellation, sqrt(cs_rank(circ_cap)), where, log1p, cs_ind_neutralize_industry, and ts_decay_linear." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.20 --max-total-cost 80.00 --json
```

---

## 4. 离线静态合规门禁验证命令

```bash
uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
  pytest -q tests/test_wave4_cli_and_forensics.py
```
