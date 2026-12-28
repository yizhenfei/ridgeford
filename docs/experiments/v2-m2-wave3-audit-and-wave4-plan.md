# `v2-M2` Wave 3（全 8 路 `proposal 26..33`）完工审计、PR #256 第四次水印复核与 Wave 4 全新 8 槽草案

- **交付日期**：2026-12-27
- **审计口径与最新范式校准说明**：
  - 实时核查确认 `proposal 31`（`v2m2_w3_06_pead_fund_rerating_unlock`）已于 `2026-12-27T08:17:39Z` 获批起跑（`job_id = 3205`，仅比 `proposal 26..30, 32..33` 晚约 `4.5 min`）。经协调者确认（`msg_fef0835f4e8f`），本报告按 **Wave 3 全部 8 路满并发（`proposal 26..33` / `job 3191..3197 & 3205`，合计 `1,600` 候选）** 完整收口审计，并为 **Wave 4 设计完整 8 个全新正交槽位**。
  - 同步融入协调者最新实盘范式更新（`msg_20547b5c190e` — 昭宁 `BT#2274..2305`，`cc001ef`）：**零去波原生慢腿 `F#67524`（`FS#82, s=0.00`）打爆全场晋升新慢腿总冠**（`F#67524 + F#66308` 在 `h=50%` 创 `CAGR 13.36% / Sharpe 1.123 / Calmar 1.324 / 2020 +1.97% / RT 8/8`，`h=40%` 达 `14.42%`，仅 `2022` 熊市偏薄），而重去波单池 `F#67672`（`FS#83, s=0.50`）实盘 `6/6` `2022` 转负被证伪。因此本报告在 Wave 3 优胜因子分级与 Wave 4 全部 8 新槽中将 **`corr_liq >= +0.05` + 原生免去波（`corr_vol ∈ [-0.15, +0.10]`，`s=0.00` 免线性去波）+ 大盘（`corr_size >= +0.25`）+ 三支纯净零重叠分族系腿 + 2022 熊市防御** 设为一级核心准星。
- **服务端基线**：`qsuite 0.1.0`，`build_id = 28244b345277-linux-x86_64`，`protocol_version = 50`（含 PR #256 P1+P2、PR #245、PR #247）
- **认证角色**：`{"authenticated": true, "role": "research", "username": "agent-research-mac"}`
- **审计对象与五层严格边界**：永久正式靶场 **`arena_id = 4`（`cn_a_sector_size_2018_2024`）**，Wave 3 全部 8 路 **`proposal 26..33`** → **`job 3191..3197 & 3205`**（全绑 `approved_model_id = 20` / `gpt-6.3-astra`，`25` 轮 × `8` 候选/轮 = `200` 候选/路，合计 **`1,600` 候选**，耗时 **`25.3–42.0 min`** 全部按 `stop_reason = "max_candidates_reached"` 正常完工）。
  - **五层 ID 边界 100% 隔离**：① 试点 `job 3078`（`id 66298..66305`, `7` 条；`cand 4621..4629`, `9` 条）→ ② Wave 1 `proposal 10..17`（`id 66309..66873`, `563` 条；`cand 4630..5007`, `378` 条）→ ③ Wave 2 `proposal 18..25`（`id 66874..67745`, `864` 条；`cand 5008..5621`, `614` 条）→ **④ Wave 3 `proposal 26..33`（`id 67746..68484`, `734` 条；`cand 5622..6335`, `714` 条）** → ⑤ 后续 Wave 4+ 在途截断（当前 `0` 条，脚本自动剥离 `id > 68484`）。
- **安全护栏与盲态隔离合规确认（100% 严守）**：
  - **绝对零写操作**：未调用任何 `qsuite llm-mine propose`（Wave 4 八新槽仅输出草案表与可一键复制 CLI 模板），对 `Study 22 / 23 / 24 / 25` 与 `.qsuite.toml` 零写入；
  - 复核 `Arena 1` 10 个 `2026-12-04` 哨兵与全库水印全程零读取 `eval` 指标，快照 JSON 递归校验**整份文件 `0` 个 `"eval"` 键**；
  - 仅读取 `Arena 4` 严格样本内区间（`2018-01-02..2024-12-31`）新评测 `eval`；未调用 Codex CLI；不改 `main`、零 `git push`。
- **可复现交付资产**：
  - 监控与审计脚本：[`scripts/audit_v2_m2_wave3.py`](../../scripts/audit_v2_m2_wave3.py)（TI600 `ruff check --no-cache` 全绿，`PR256_P1_PASS = true`、`PR256_P2_PASS = true`、`attribution_accepted_exact_8_of_8 = true`）
  - 运行后纯元数据水印快照：[`docs/experiments/data/v2_m2_wave3_pr256_audit_snapshot.json`](./data/v2_m2_wave3_pr256_audit_snapshot.json)（采样 `2026-12-27T09:09:09Z`，递归校验**零 `"eval"` 键**）

---

## 0. 执行摘要（Executive Summary）

1. **Wave 3（8 路 `1,600` 候选 → `9` 条 `Accepted`）产能与质量突破 — `100%` 原生正向 + `100%` 大盘正交 + `0` 禁用组违规**：
   - 8 路合计生成 `1,600` 候选，落盘 **`9` `Accepted` + `725` 入库 `Rejected` + `714` `arena_rejections` = `1,448` 条**（另 `152` 条 = `9.50%` 评测前去重/预过滤；Wave 3 产出率 `0.56%`，Wave 1+2+3 三波累计 **`4,160` 候选 → `90` 条 `Accepted`**，累计产出率 `2.16%`）。
   - **翻号陷阱彻底根治（三波阶梯归零：`86.7% → 33.3% → 0.0%`）**：严禁线性加法 `cap/vol` 尾接后，Wave 3 全部 **`9/9`（`100.0%`）`Accepted` 均为原生正向 `[POS]`**（自动翻号 **`0/9 = 0.0%`**，连 `725` 条 `RejF` 自动翻号率也暴降至 `4.1%`），真线性加法拼接残留降至 `0/9`（全量 `113/1,448 = 7.8%`，LLM 自动演化为更健康的乘法容量加权 `mul(quality, add(0.5, mul(0.5, cs_rank(circ_cap))))`）。
   - **大盘与正流动性全面跃升，直接产出 `5` 条满足 `F#67524 (s=0.00)` 实盘范式的 Tier 1 明星因子**：
     - **`9/9`（`100.0%`）达成 `corr_size >= +0.15`**（`6/9 >= +0.25`，中位 **`+0.365`**，最高 **`+0.590`**）；
     - **`5/9`（`55.6%`）达成 `corr_liq >= +0.05`**（中位 **`+0.0513`**、均值 **`+0.0573`**，彻底扭转 Wave 1 `-0.411` 与 Wave 2 `+0.016` 的低流动性短板！最高 **`+0.2623`**）；
     - **全 8 路字段纯净度达成 `0` 违规**（`ownership = 0`、`etf = 0`、6 路非基本面 `fin_* = 0`、7 路非日内 `id_* = 0`）。
   - **核心新星即刻补齐 `Study 24` 三支纯净腿**：
     - **`F#67863`（`#26`, `ohlcv+benchmark` 纯量价）**：**`IR = 1.368`、`Fitness = 0.651`、`Top5 = +4.99%`、`margin_bps = +58.0`、`corr_vol = -0.2004`（满足 `|cvol|<=0.22` 免去波！）、`corr_size = +0.2616`、`corr_liq = +0.0704`**；
     - **`#27`（`F#63398` VoV 抵消模板，Wave 3 头号冠军路 `3/9` 产出）**：批量产出 **`F#68388`**（`IR = 1.048`, `Top5 = +5.06%`, `cvol = -0.2270`, `csz = +0.4141`, `cliq = +0.0659`）、**`F#68301`**（`cvol = -0.2102`, **`csz = +0.5901`**, **`cliq = +0.2623`**）与 **`F#68484`**（`cvol = -0.2296`, `csz = +0.3927`, **`cliq = +0.1261`**），为解放 `F#66308` 摆脱 `s=0.50` 依赖打通高流动大盘纯净快日内范式！
     - **`F#68373`（`#32`, 零重叠第 3 腿 `flow_margin+cap_val+ohlcv+bench`）**：**`margin_bps = +82.1`、`Top5 = +4.68%`、`2sTO = 0.0146`、`csz = +0.3868`、`cliq = +0.0513`、`IR = 0.927`**；
     - **`F#68337`（`#30` 纯非基本面事件）与 `F#68026`/`F#68137`（`#31` 基本面重定价）**：验证 15–40d 价量/估值确认成功打穿 `rank_ic_1d >= 0.015`（`+0.0175..+0.0209`）！
2. **重大科学发现 — 挖掘侧 Wave 3 产出收缩（`0.56%`）与实盘侧 `BT#2274..2305` 证伪 `s=0.50` 指向同一底层机理**：
   - Wave 3 全部 `9` 条 `Accepted` 均为 `corr_vol ∈ [-0.2858, -0.2004]`（联合双达标 `cvol >= -0.15 & csz >= +0.15` 与终极靶心 `0/9`），且 `#28/#29/#33` 三路 `0/200` 哑火。深挖 `725` 条 `RejF` 锁定双杀根因：
     1. **过度去波（把 `corr_vol` 硬剥至 `~0.00`）摧毁慢信号日度 IC 与凸性**：`#33` 在 DSL 内自发构造了行业内全量 OLS 波动率剥离（`output = sub(y, mul(slope, x))`），把 `RejF` 中位 `corr_vol` 精准压至 **`-0.0043`**（`17/20` 落入终极靶心！），但代价是 `rank_ic_1d` 暴跌至 `0.0057`、`IR` 中位 `-0.096`（`20/20` 全死）；`#28` `100%` 使用 `ts_regbeta_if` 把 `RejF` 中位 `corr_vol` 压至 **`-0.0288`**，虽诞生 `F#68342`（**`IR = 1.078`, `cvol = -0.0998`, `mbps = +53.6`**）等 `6` 条高 IR 遗珠，却全卡死在 `rank_ic_1d = 0.0105..0.0126 < 0.015`！这与昭宁实盘证伪 `s=0.50` 线性重去波破坏凸性的结论完全同构！
     2. **全波 `98.1%`（`711/725`）的 `RejF` 被过度平滑在 `2sTO < 0.06`（仅 `1/725` 落在 `[0.10, 0.25)`）**：白白浪费 `0.20–0.25` 换手预算，使去波后的候选毫无 `rank_ic_1d` 冗余对抗 `>= 0.015` 门禁。此外另有 `11` 条 `RejF`（如 `F#67803` `IR = 1.169 / Top5 = +6.72% / mbps = +111.3`）已通过全部 5 项数值门禁，因与 Wave 1+2 已有 `81` 条因子高相关去重被拒。
3. **PR #256（P1 + P2）第四次运行后水印零泄露审计：`ALL PASS`**：
   - 五阶段水印精确闭环：**`20,547`（基线）→ `20,554`（试点 `+7`）→ `21,117`（Wave 1 `+563`）→ `21,981`（Wave 2 `+864`）→ `22,715`（Wave 3 `+734`，总增量 `+2,168 === 7 + 563 + 864 + 734 + 0`）**；
   - 历史旧因子（`id <= 66236`）复命中 **`0` 例**（**`0` 例 `> 2024-12-31` 全局水印被 `Rejected` 收紧**）；**`10/10` `Arena 1`（`2026-12-04`）哨兵 100% 完好**；`Arena 1/2/3` 计数零变动；全库 `1,715` 条 `arena_rejections` 中 `1,714` 条为 `quality_failed`、`1` 条为合法相关去重 `too_correlated`（`cand#6316` 与 `F#68373` `corr = 0.9775`），**`0` 例异常报错**；快照 JSON 递归校验**零 `"eval"` 键**。
4. **Wave 4 完整 8 新槽蓝图（严格只出表严禁提单）**：按「**2 路慢基本面（2022 熊市盾 + F9 墓碑连续平滑低价×财务恶化弱惩罚）+ 4 路零重叠第 3 腿 `alpha_c`（股息大单、解锁 `#28` 中频大单、两融逆向校正、治理/PEAD 事件中频确认）+ 2 路原生免去波高流动快日内/基准腿（解放 `F#66308`）**」排布，全部释放 **中频窗口 `5–25d`（目标 `2sTO ≈ 0.08–0.20`）+ 适度半去波/VoV 抵消**，直击 `corr_vol ∈ [-0.15, +0.10] & corr_liq >= +0.05 & corr_size >= +0.25`。

---

## 1. Wave 3（全 8 路 `proposal 26..33`）逐路计分表与三项根因修复验证

### 1.1 归因口径与五层隔离闭环

- **五层精确边界**：试点 `<= 66305`（`7` 条）、Wave 1 `66309..66873`（`563` 条）、Wave 2 `66874..67745`（`864` 条）、**Wave 3 `67746..68484`（`734` 条：`9 Accepted + 725 Rejected`；`arena_rejections` `cand 5622..6335` 共 `714` 条）**、Wave 4+ 在途 `0` 条。
- **逐路 100% 精确归因**：[`scripts/audit_v2_m2_wave3.py`](../../scripts/audit_v2_m2_wave3.py) 融合轮次提交时间戳聚类、提案活跃窗口、字段兼容 `finished_at` 终轮锚定、8 路正交字段指纹与 60 秒实时时间线（`scratch/wave3_watch_timeline.jsonl`）完成归因，实证 **`8/8` 路 `accepted_count` 与服务端 `llm-mine show 26..33` 100.0% 精确闭合**（`2, 3, 0, 0, 1, 2, 1, 0`，合计 `9 === 9`），且全部 `8` 路首选组命中率达 `99.5%–100.0%`、禁用组违规 **`0/1,448`**。

### 1.2 Wave 3 八路逐路总览与跨三波横向对照表

#### (A) 产能、耗时、翻号、拼接残留、残差覆盖率与字段纯净度总表

| 提案 / Job | 标题（`v2m2_w3_*`） | `preferred_field_groups` | `stop_reason` / 耗时 | 轮次 / 生成 | `Acc`（原生正 / 自动翻号） | `RejF` / `RejA` | **产出率** | 真线性拼接 (`strict`) / 宽口径含乘权 (`broad`) | `ts_regbeta_if` 占比 | 禁用组违规 (`own/etf/fin/id`) |
|---|---|---|---|---:|---:|---:|---:|---:|---:|---|
| **`#26`** / `3197` | `01_posvol_asym_bench_clean` | `ohlcv, benchmark` | `max_cand` / `26.0m` | `25` / `200` | **`2`** (`2` / `0`) | `92` / `102` | `1.00%` | `1.0%` / `39.3%` | `27.0%` | **`0/0/0/0` ✅** |
| **`#27`** / `3196` | `02_id_vov_cancel_f63398` | `intraday, ohlcv` | `max_cand` / `42.0m` | `25` / `200` | **`3`** (`3` / `0`) | `119` / `75` | **`1.50%`** | `0.5%` / `92.4%` | `0.0%` | **`0/0/0/*允许*` ✅** |
| **`#28`** / `3195` | `03_elg_flow_native_positive` | `flow_margin, ohlcv` | `max_cand` / `30.5m` | `25` / `200` | `0` (`0` / `0`) | `89` / `92` | `0.00%` | **`0.0%`** / `13.3%` | **`100.0%`** | **`0/0/0/0` ✅** |
| **`#29`** / `3194` | `04_margin_short_float_struct` | `flow_margin, cap_val` | `max_cand` / `25.3m` | `25` / `200` | `0` (`0` / `0`) | `59` / `141` | `0.00%` | **`0.0%`** / **`0.0%`** | `30.5%` | **`0/0/0/0` ✅** |
| **`#30`** / `3193` | `05_pead_event_15_40d_confirm` | `event, ohlcv, cap_val` | `max_cand` / `32.8m` | `25` / `200` | **`1`** (`1` / `0`) | `108` / `54` | `0.50%` | `41.7%` / `52.8%` | `8.0%` | **`0/0/0/0` ✅** |
| **`#31`** / `3205` | `06_pead_fund_rerating_unlock` | `fund, event, cap_val, ohlcv` | `max_cand` / `30.4m` | `25` / `200` | **`2`** (`2` / `0`) | `119` / `67` | `1.00%` | `0.5%` / `16.5%` | `0.5%` | **`0/0/*允许*/0` ✅** |
| **`#32`** / `3192` | `07_val_flow_native_rerating` | `cap_val, flow_margin, ohlcv` | `max_cand` / `30.8m` | `25` / `200` | **`1`** (`1` / `0`) | `119` / `40` | `0.50%` | `25.0%` / `65.6%` | **`98.8%`** | **`0/0/0/0` ✅** |
| **`#33`** / `3191` | `08_slow_bench_quality_volclean` | `fund, cap_val, ohlcv, bench` | `max_cand` / `28.1m` | `25` / `200` | `0` (`0` / `0`) | `20` / `143` | `0.00%` | `0.6%` / `98.8%` | `1.2%`* *(OLS)* | **`0/0/*允许*/0` ✅** |
| **Wave 3 合计** | **8 路满并发（`#26..#33`）** | — | **`25.3–42.0m`** | **`200` / `1,600`** | **`9`** (**`9`** / **`0`**) | **`725` / `714`** *(+152 预过滤)* | **`0.56%`** | **`7.8%` (`113/1,448`)** / `46.0%` *(Acc: **`0/9`**)* | **`32.4%`** (`469/1,448`) | **全线 `0` 违规 ✅** |
| *Wave 2 对照* | *8 路满并发（`#18..#25`）* | — | *`29.3–39.4m`* | *`200` / `1,600`* | *`21` (`14` / `7`)* | *`843` / `614` (+122)* | *`1.31%`* | *Acc: `52.4%` (`11/21`) / 全量 `92.8%`* | *Acc `23.8%`* | *`own=0`；`#18/#23` 漏禁致 `fin` 漂移* |
| *Wave 1 对照* | *8 路满并发（`#10..#17`）* | — | *`14.7–20.0m`* | *`120` / `960`* | *`60` (`8` / `52`)* | *`503` / `378` (+19)* | *`6.25%`* | *Acc: `73.3%` (`44/60`) / 全量 `69.9%`* | *Acc `13.3%`* | *全线 `0` 违规 ✅* |
| **W1+2+3 累计** | **24 路累计（`#10..#33`）** | — | — | **`520` / `4,160`** | **`90`** (**`31`** / `59`) | **`2,071` / `1,706`** *(+293 预过滤)* | **`2.16%`** | *Acc: `61.1%` (`55/90`)* | *Acc `15.6%`* | **显式禁令路 `0` 违规 ✅** |

> *注*：Wave 3 宽口径 `broad`（`46.0%`）主要统计 `mul(quality, add(0.5, mul(0.5, cs_rank(circ_cap))))` 等正向乘法容量加权（不会引发翻号反噬），严格剔除乘法权重与行业 OLS 后，真线性加法尾接仅 `7.8%`（主要集中在 `#30/#32` 少量 `RejF`），**`Accepted` 中真线性加法拼接为 `0/9`（`0.0%`）**。`#33` 虽仅 `1.2%` 用 `ts_regbeta_if`，但在 DSL 内自建了行业横截面 OLS 去波（`output = sub(y, mul(slope, x))`）。

#### (B) 各路 `Accepted` 质量分布（含 `corr_liq` 与 `|corr_vol| <= 0.22` 原生免去波指标）及 `RejF` 遗珠统计表

| 路号 | `Acc` | 原生正 | `corr_vol` 中位 / 范围 (`\|cvol\|<=0.22`) | `corr_size` 中位 / 范围 (`>=+0.15`/`>=+0.25`) | `corr_liq` 中位 / 范围 (`>=+0.05`) | 联合双达标 / 终极靶心 (`Acc` / `RejF`) | `2sTO` 中位 | `RankIC 1d / 5d / 20d` 中位 | `Top5 5d` 中位 / 最高 | `margin_bps` 中位 / 最高 | `IR` / `Fitness` 中位 (最高) | `RejF` 中位 `cvol / 2sTO / ic1 / IR` (最高 `IR`) |
|---|---:|---:|---|---|---|---:|---:|---|---|---|---|---|
| **`#26`** | `2` | `100%` | **`-0.207`** / `[-0.213, -0.200]` (`2`) | `+0.221` / `[+0.180, +0.262]` (`2`/`1`) | `+0.028` / `[-0.014, +0.070]` (`1`) | `0/0` / (`27`/`4`) | `0.0233` | `+0.0157 / +0.0258 / +0.0406` | `+4.63%` / `+4.99%` | `+45.5` / `+58.0` | **`1.09`** / **`0.49`** (**`1.37`** / **`0.65`**) | `-0.142 / 0.022 / +0.0104 / +0.12` (`1.18`) |
| **`#27`** | **`3`** | `100%` | `-0.227` / `[-0.230, -0.210]` (`1`) | **`+0.414`** / `[+0.393, +0.590]` (`3`/`3`) | **`+0.126`** / `[+0.066, +0.262]` (**`3`**) | `0/0` / (`29`/`8`) | `0.0226` | `+0.0172 / +0.0296 / +0.0458` | `+3.86%` / **`+5.06%`** | `+46.8` / `+48.8` | `0.85` / `0.36` (`1.05` / `0.47`) | `-0.201 / 0.021 / +0.0131 / +0.12` (`1.16`) |
| **`#28`** | `0` | — | — | — | — | `0/0` / (**`31`/`20`**) | — | — | — | — | — | **`-0.029` / `0.020` / `+0.0056` / `-0.06` (`1.08`)** |
| **`#29`** | `0` | — | — | — | — | `0/0` / (**`37`/`9`**) | — | — | — | — | — | **`-0.057` / `0.021` / `+0.0061` / `-0.31` (`1.17`)** |
| **`#30`** | `1` | `100%` | `-0.286` / `[-0.286, -0.286]` (`0`) | `+0.365` / `[+0.365, +0.365]` (`1`/`1`) | `+0.003` / `[+0.003, +0.003]` (`0`) | `0/0` / (`7`/`2`) | `0.0359` | **`+0.0196 / +0.0356 / +0.0554`** | `+1.03%` / `+1.03%` | `+35.2` / `+35.2` | `0.92` / `0.45` | `-0.249 / 0.036 / +0.0149 / +0.18` (`0.74`) |
| **`#31`** | `2` | `100%` | `-0.244` / `[-0.282, -0.207]` (`1`) | `+0.189` / `[+0.176, +0.202]` (`2`/`0`) | `-0.025` / `[-0.067, +0.018]` (`0`) | `0/0` / (**`49`/`7`**) | `0.0444` | `+0.0192 / +0.0329 / +0.0496` | `+1.42%` / `+2.65%` | `+29.8` / `+43.1` | `0.92` / `0.41` (`0.98` / `0.43`) | `-0.160 / 0.031 / +0.0101 / -0.11` (`0.81`) |
| **`#32`** | `1` | `100%` | `-0.230` / `[-0.230, -0.230]` (`0`) | `+0.387` / `[+0.387, +0.387]` (`1`/`1`) | **`+0.051`** / `[+0.051, +0.051]` (`1`) | `0/0` / (**`48`/`4`**) | **`0.0146`** | `+0.0165 / +0.0275 / +0.0460` | **`+4.68%`** / `+4.68%` | **`+82.1`** / **`+82.1`** | `0.93` / `0.45` | `-0.166 / 0.018 / +0.0122 / +0.26` (`0.93`) |
| **`#33`** | `0` | — | — | — | — | `0/0` / (`19`/`17`) | — | — | — | — | — | **`-0.004` / `0.032` / `+0.0057` / `-0.10` (`0.32`)** |
| **Wave 3 合计** | **`9`** | **`100%`** | `-0.227` / `[-0.286, -0.200]` (`4`) | **`+0.365`** / `[+0.176, +0.590]` (**`9`/`6`**) | **`+0.051`** / `[-0.067, +0.262]` (**`5`**) | `0/0` / (**`247`/`71`**) | **`0.0227`** | `+0.0172 / +0.0296 / +0.0459` | `+3.86%` / `+5.06%` | `+43.1` / `+82.1` | `0.92` / `0.43` (`1.37` / `0.65`) | `-0.145 / 0.023 / +0.0104 / +0.06` (`1.18`) |
| *Wave 2 对照* | *`21`* | *`66.7%`* | *`-0.219` / `[-0.390, -0.145]` (`12`)* | *`+0.324` / `[-0.469, +0.545]` (`14`/`13`)* | *`+0.016` / `[-0.498, +0.295]` (`10`)* | *`1`/`0` (`RejF 125`)* | *`0.0212`* | *`+0.0172 / +0.0307 / +0.0493`* | *`+4.20%` / `+8.26%`* | *`+63.2` / `+137.6`* | *`1.01` / `0.47` (`1.81` / `1.07`)* | — |
| *Wave 1 对照* | *`60`* | *`13.3%`* | *`-0.217` / `[-0.420, -0.033]` (`32`)* | *`-0.278` / `[-0.754, +0.611]` (`7`/`7`)* | *`-0.411` / `[-0.755, +0.168]` (`5`)* | *`0`/`0`* | *`0.0318`* | *`+0.0196 / +0.0343 / +0.0511`* | *`+6.47%` / `+11.28%`* | *`+40.2` / `+112.4`* | *`1.08` / `0.58` (`2.14` / `1.33`)* | — |
| **W1+2+3 累计** | **`90`** | **`34.4%`** | `-0.218` / `[-0.420, -0.033]` (`48`) | `-0.211` / `[-0.754, +0.611]` (`30`/`26`) | `-0.335` / `[-0.755, +0.295]` (`20`) | **`1` / `0`** | **`0.0282`** | `+0.0187 / +0.0318 / +0.0496` | `+5.12%` / `+11.28%` | `+45.5` / `+137.6` | `1.06` / `0.54` (`2.14` / `1.33`) | — |

### 1.3 Wave 3 内置三项根因修复的真实效果复盘

1. **修复 ①｜严禁线性 `cap/vol` 拼接 → 自动翻号彻底归零（`86.7% → 33.3% → 0.0%`），✅ 大获全胜**：
   - 真线性加法尾接在 `Accepted` 中降至 **`0/9`**（全量 `7.8%`），`Accepted` 自动翻号占比实现 **`0.0%`（`0/9`）**，全员 `corr_size >= +0.1755`（中位 `+0.365`）且中位 `corr_liq` 首次翻正并突破 `+0.05`（**`+0.0513`**）。实证用正向乘法容量加权 `mul(quality, add(0.5, mul(0.5, cs_rank(circ_cap))))` 或 `sqrt(cs_rank(circ_cap))` 完全替代线性尾接，可在根治翻号的同时天然拉高 `corr_size` 与 `corr_liq`。
2. **修复 ②｜PEAD `15–40d` 估值/换手重定价（`#30` & `#31`）是否突破 `rank_ic_1d >= 0.015`？✅ 部分突破，但 `IR` 受制于低波剥离与慢换手**：
   - `#30`（纯非基本面事件）产出 `F#68337`（`rank_ic_1d = +0.0196`, `rank_ic_5d = +0.0356`, `rank_ic_20d = +0.0554`, `IR = 0.922`, `csz = +0.365`），且其 `108` 条 `RejF` 中位 `rank_ic_1d` 飙升至 **`+0.01492`**（**`53/108 = 49.1%` 已越过 `rank_ic_1d >= 0.015`**，远胜 Wave 1/2 事件路！），主要卡在 `IR < 0.80`（`108/108`）。
   - `#31`（基本面 + PEAD 重定价）成功产出 `2` 条 `Accepted`（`F#68026` `rank_ic_1d = +0.0209 / IR = 0.978`、`F#68137` `rank_ic_1d = +0.0175 / 2sTO = 0.0650`），打破 Wave 1 `#12` 的 `0` 产出困局。
3. **修复 ③｜`F#63398` VoV 抵消模板（`#27`）与原生正交 `vol` 残差（`#26/#28/#29/#32/#33`）的双面实测**：
   - **`#27` VoV 抵消模板大放异彩（`3/9` 冠军路，全员高流动大盘免去波近线）**：`F#68388` / `F#68301` / `F#68484` 全部落在 `corr_vol ∈ [-0.230, -0.210]`、`corr_size ∈ [+0.393, +0.590]`、`corr_liq ∈ [+0.066, +0.262]`，完美契合 昭宁 `F#67524 (s=0.00)` 实盘新范式！
   - **反面铁证 — 过度去波至 `~0.00` + 过度平滑 `2sTO ~ 0.02` 联手团灭 `#28/#29/#33`**：
     - 全波 `725` 条 `RejF` 中 **`711/725`（`98.1%`）的 `2sTO < 0.06`**（`518/725 = 71.4%` 小于 `0.03`，仅 `1/725` 落在 `[0.10, 0.25)`）！
     - `#28`（`100%` `ts_regbeta_if`）将 `RejF` 中位 `corr_vol` 拉至 **`-0.0288`**，催生出 **`6` 条 `IR = 0.94..1.08`、`corr_vol = -0.10..-0.12`、`margin_bps = +49..+62` 的极品遗珠**（如 `F#68342` `large_market_capacity_absorption`: `IR = 1.078`, `cvol = -0.0998`, `mbps = +53.6`, `2sTO = 0.0195`），却全因 `2sTO ~ 0.02` 过度平滑卡死在 **`rank_ic_1d = +0.0105..+0.0126 < 0.015`**！
     - `#33` 走得更极端，自发构造行业内全量 OLS 去波将 `corr_vol` 压至 **`-0.0043`**（`17/20` 命中终极靶心），却将 `rank_ic_1d` 彻底打穿至 `0.0057`（最高 `IR` 仅 `0.322`），在挖掘侧提前复现了实盘侧 `s=0.50` 线性重去波摧毁凸性的同一规律！
     - `#29`（两融）出现 `141` 条 `RejA` + `59` 条 `RejF`（中位 `IR = -0.313`），核心症结仍是两融原方向未做逆向/去杠杆校准（Wave 2 `#20` 已证明两融需逆向高换手拥挤度才能出正 IC）且同样过度平滑在 `2sTO = 0.021`。
     - 另有 `11` 条 `RejF` 通过全部 `5` 项数值门禁后因跨因子去重被拒（如 `#29`/`#28` 侧 `F#67803` `institutional_float_accumulation_floor` `IR = 1.169 / Fit = 0.681 / Top5 = +6.72% / mbps = +111.3 / csz = +0.388`、`#32` `F#68421` `book_float_efficiency_bounded` `IR = 0.929 / cvol = -0.192 / csz = +0.348 / mbps = +69.1`），表明慢换手区（`2sTO ~ 0.02`）已有 `90` 条因子趋近饱和，**Wave 4 必须切入中频 `5–25d`（`2sTO ≈ 0.08–0.20`）正交新蓝海**！

---

## 2. Wave 3 全部 `9` 条 `Accepted` 优胜因子完整清单与 `Study 24` 分级接入推荐

> 紧密结合昭宁 `BT#2274..2305` 最新实盘范式（**原生免去波 `|corr_vol| <= 0.22..0.23` + 正高流动性 `corr_liq >= +0.05` + 大盘 `corr_size >= +0.25` + 纯净零重叠分族系腿**），对 Wave 3 **全部 `9/9` 条 `Accepted`（100% 原生正向 `[POS]`）**做三级分层：

### Tier 1：即刻优先接入 `Study 24`（`5` 条 — 全员 `corr_liq >= +0.05` + `corr_size >= +0.26` + 近免去波 `cvol ∈ [-0.230, -0.200]`，零 `fin_*` 重叠）

| 推荐序 | 路号 | `factor_id` | 因子名称 | 纯净字段族系（无 `fin_*`） | `corr_vol` | `corr_size` | `corr_liq` | `2sTO` | `RankIC 1d / 5d / 20d` | `Top5 5d` | `margin_bps` | `IR` / `Fitness` | `Study 24` 接入腿与核心机理 |
|---:|---|---:|---|---|---:|---:|---:|---:|---|---:|---:|---|---|
| **1** | `#26` | **`67863`** | `liquidity_innovation_asymmetric_fidelity` | `ohlcv, benchmark` | **`-0.2004`** | **`+0.2616`** | **`+0.0704`** | `0.0203` | `+0.0156 / +0.0260 / +0.0396` | **`+4.99%`** | **`+58.0`** | **`1.368`** / **`0.651`** | **Wave 3 全场总冠（`alpha_c` 第 3 腿 / 基准流动创新）**：全三维达标（`\|cvol\|<=0.22`、`csz>=+0.25`、`cliq>=+0.05`），市场放量同步参与 × 缩量抗撤退非对称保真度 |
| **2** | `#27` | **`68388`** | `skew_absorption_peer_blend` | `intraday, ohlcv, cap_val` | `-0.2270` | **`+0.4141`** | **`+0.0659`** | `0.0227` | `+0.0169 / +0.0296 / +0.0504` | **`+5.06%`** | `+46.8` | **`1.048`** / `0.474` | **快日内腿解放 `F#66308` 头号主力**：日内负偏度条件结算支撑（`close/vwap` 绝对+行业相对）VoV 均值-标准差抵消，比 `FS#80` 的 `-0.39` 干净 `+0.16` |
| **3** | `#32` | **`68373`** | `book_migration_rank_compression` | `flow_margin, cap_val, ohlcv, bench` | `-0.2304` | **`+0.3868`** | **`+0.0513`** | **`0.0146`** | `+0.0165 / +0.0275 / +0.0460` | **`+4.68%`** | **`+82.1`** | `0.927` / `0.447` | **第 3 腿 `alpha_c` 2022 熊市防御补充**：行业相对 `1/pb` 估值底 × 成交额份额迁移 × 大单净买持续性 + `ts_regbeta_if` 波动率残差（`2sTO = 0.0146` 超低换手高容量） |
| **4** | `#27` | **`68301`** | `midday_buffer_tail_compression` | `intraday, cap_val` | **`-0.2102`** | **`+0.5901`** | **`+0.2623`** | `0.0226` | `+0.0181 / +0.0306 / +0.0458` | `+3.03%` | `+39.2` | `0.837` / `0.345` | **快日内腿超大盘+超高流动性底座**：盘中非首尾 30m 成交占比下沿修复 − 扰动损耗（`\|cvol\|<=0.22` 原生免去波、`csz=+0.590`、`cliq=+0.262` 全场最高！） |
| **5** | `#27` | **`68484`** | `directional_volume_absorption` | `intraday, ohlcv, cap_val` | `-0.2296` | **`+0.3927`** | **`+0.1261`** | `0.0193` | `+0.0172 / +0.0279 / +0.0438` | `+3.86%` | `+48.8` | `0.848` / `0.361` | **快日内腿高流动性补强**：高下行成交占比（`id_down_vol_share`）下收盘位置支撑的 VoV 均值-标准差抵消（`cliq = +0.126`，与 `68388` 正交互补） |

### Tier 2：按需择优补充池（`2` 条 — 高 IC 零重叠事件腿 & 原生免去波纯量价）

| 推荐序 | 路号 | `factor_id` | 因子名称 | 字段族系 | `corr_vol` | `corr_size` | `corr_liq` | `2sTO` | `RankIC 1d / 5d / 20d` | `Top5 5d` | `margin_bps` | `IR` / `Fitness` | 角色定位与接入说明 |
|---:|---|---:|---|---|---:|---:|---:|---:|---|---:|---:|---|---|
| **6** | `#26` | **`67804`** | `promptness_peer_dispersion_control` | `ohlcv, benchmark` | **`-0.2128`** | `+0.1802` | `-0.0137` | `0.0262` | `+0.0158 / +0.0256 / +0.0416` | `+4.26%` | `+32.9` | `0.806` / `0.328` | 原生免去波纯量价基准同步效率（同/滞后相关性差），`cliq` 略负，作 `67863` 低权副手 |
| **7** | `#30` | **`68337`** | `holder_pledge_supply_absorption` | `event, cap_val, ohlcv` | `-0.2858` | **`+0.3650`** | `+0.0026` | `0.0359` | **`+0.0196 / +0.0356 / +0.0554`** | `+1.03%` | `+35.2` | `0.922` / `0.454` | **零基本面纯治理事件第 3 腿**：股东户数缩减 + 低质押率 × 放量抗低开承接（IC 与大盘极强，但 `Top5` 仅 `+1.03%` 且 `cvol=-0.286`，适合低权分散） |

### Tier 3：基本面慢腿观察备选（`2` 条 — 验证 `#31` 重定价机制有效，但 `Top5` / `corr_liq` 暂逊于 `F#67524` 冠军慢腿）

| 推荐序 | 路号 | `factor_id` | 因子名称 | 字段族系 | `corr_vol` | `corr_size` | `corr_liq` | `2sTO` | `RankIC 1d / 5d / 20d` | `Top5 5d` | `margin_bps` | `IR` / `Fitness` | 暂缓主池原因 |
|---:|---|---:|---|---|---:|---:|---:|---:|---|---:|---:|---|---|
| **8** | `#31` | **`68026`** | `cash_pressure_bounded_conviction` | `fundamental, cap_val, ohlcv` | `-0.2818` | `+0.2021` | `-0.0673` | `0.0238` | **`+0.0209 / +0.0353 / +0.0533`** | `+2.65%` | `+43.1` | `0.978` / `0.434` | `ps_ttm` 换手受压反转 × 现金盈余（`ocf - dedt`），IC 强但 `cvol=-0.282`、`cliq=-0.067` 偏弱 |
| **9** | `#31` | **`68137`** | `earnings_reset_effective_participation` | `fundamental, cap_val` | **`-0.2070`** | `+0.1755` | `+0.0177` | `0.0650` | `+0.0175 / +0.0304 / +0.0459` | `+0.19%` | `+16.5` | `0.860` / `0.393` | 唯一中低换手基本面重定价样本（`2sTO=0.065`、`cvol=-0.207`），但多头 `Top5` 仅 `+0.19%`（收益偏空头），暂作观察 |

---

## 3. PR #256（P1 + P2）第四次运行后水印零泄露审计（五阶段精确闭环，`ALL PASS`）

纯元数据审计快照已落盘至 [`docs/experiments/data/v2_m2_wave3_pr256_audit_snapshot.json`](./data/v2_m2_wave3_pr256_audit_snapshot.json)（采样时刻 `2026-12-27T09:09:09Z`，独立递归校验**整份 JSON `0` 个 `"eval"` 键**）。

### 3.1 五阶段水印精确对账总表（基线 → 试点 → Wave 1 → Wave 2 → Wave 3）

| 统计口径（`--market cn_a`） | 基线 (`06:21Z`) | Stage 2 试点 (`06:45Z`) | Wave 1 (`07:25Z`) | Wave 2 独立截点 (`08:09Z`) | **Wave 3 完工截点 (`09:09Z`, `id<=68484`)** | 相对基线 `Δ` | 相对 Wave 2 `Δ` | 精确闭环验证 |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `--kind expr --max-discovery-end-date 2024-12-31 --exclude-source manual` | **`20,547`** | **`20,554`** (`+7`) | **`21,117`** (`+563`) | **`21,981`** (`+864`) | **`22,715`** (**`+734`**) | **`+2,168`** | **`+734`** | **`7` 试点 + `563` W1 + `864` W2 + `734` W3 + `0` 历史复命中 = `2,168`**（**100% 闭合**） |
| `all kinds --max-discovery-end-date 2024-12-31 --exclude-source manual` | `20,547` | `20,554` | `21,117` | `21,981` | **`22,715`** | **`+2,168`** | **`+734`** | 与 `expr` 完全一致 |
| `--kind expr --exclude-source manual` | **`66,029`** | **`66,036`** | **`66,599`** | **`67,463`** | **`68,197`** | **`+2,168`** | **`+734`** | 与 `Arena 4` 新建 `expr` 逐 ID 100% 吻合 |
| 全库全来源 `--kind expr` | `66,145` | `66,152` | `66,715` | `67,579` | **`68,313`** | `+2,168` | `+734` | `manual` 恒定 `116` 条零变动；`max_id_expr: 66236 → 66305 → 66873 → 67745 → 68484` |

### 3.2 PR #256 P1 + P2 铁律逐项断言结果

| 审计编号 | PR #256 核心铁律断言 | 实测结果 | 结论 |
|---|---|---|---|
| **P1-1** | 截点内全部 `Arena 4` 新建因子（`66236 < id <= 68484`）100% 为 `discovery_end_date == "2024-12-31"` 且 `source == "llm"` | **`2,168 / 2,168`**（`7` 试点 + `563` W1 + `864` W2 + `734` W3 `67746..68484`）100% 满足 | **PASS** |
| **P1-2** | 全库新增 `expr` 集合（`66236 < id <= 68484`）与 `Arena 4` 新建集合逐 ID 100% 一致 | **`2,168 === 2,168` 精确集合相等** | **PASS** |
| **P1-3** | 历史旧因子（`id <= 66236`）复命中水印审计（全程零 `eval` 读取） | 复命中 **`0` 条**（`rehit_acc = 0`, `rehit_rej = 0`），**`0` 例 `> 2024-12-31` 全局水印被 `Rejected` 收紧** | **PASS** |
| **P1-4** | 五阶段水印增量精确闭环 | **`22,715 - 21,981 = +734 === N_wave3`**；**`22,715 - 20,547 = +2,168 === 2,168 + 0`** | **PASS** |
| **P1-5** | `10/10` 个 `Arena 1`（`2026-12-04`）纯元数据哨兵完好（零 `eval` 读取） | **`10 / 10`** 全部 `discovery_end_date == "2026-12-04"` 零变动 | **PASS** |
| **P1-6** | `Arena 1 / 2 / 3` 计数零异常变动 | `Arena 1: 45,926`、`Arena 2: 20,545`、`Arena 3: 186`（`job_count / accepted / rejected` 全零变动） | **PASS** |
| **P1-7** | 运行后快照 JSON 盲态自检 | 递归扫描整份 `v2_m2_wave3_pr256_audit_snapshot.json` **`0` 个 `"eval"` 键** | **PASS** |
| **P2-1** | `arena_rejections` 原因分布与异常排查（覆盖累计 `1,715` 条，含 Wave 3 `714` 条） | `1,714` 条 `quality_failed` + **`1` 条合法去重 `too_correlated`**（`cand#6316` 与 `F#68373` `corr = 0.9775`）；**`0` 例 `TooComplex` / `stored_equivalent_expr` / 解析或运行崩溃** | **PASS** |

---

## 4. Wave 4 完整 8 个全新正交槽位草案与一键复制 CLI 模板（严禁提前提单！）

> **⚠️ 严守零写操作红线**：以下 **8 个全新正交槽位** 与 CLI 模板仅供林溪审核与主人拍板后统一提单，**本任务绝对未调用任何 `qsuite llm-mine propose`！**（因 `proposal 31` 已在 Wave 3 完工，Wave 4 按协调者口径直接满配 **8 个全新正交槽位**，全绑 `--arena 4 --model-id 20 --max-rounds 25 --max-candidates 200 --max-total-cost 80.00`。）

### 4.1 贯穿 Wave 4 全部 8 路的四大实盘+挖掘双校准升级

1. **范式校准 ①｜对齐 昭宁 `BT#2274..2305` `F#67524 (s=0.00)` 实盘总冠**：
   - 目标带从易杀光 IC 的“强剥至 `corr_vol = 0`”校准为 **原生免去波黄金带 `corr_vol ∈ [-0.15, +0.10]`（配合 `s=0.00` 免线性去波、保留头部凸性）+ 高流动性 `corr_liq >= +0.05` + 大盘 `corr_size >= +0.25`**；明确禁用 `#33` 式 100% 行业 OLS 硬剥波，改用 **部分系数 `0.35–0.55×` `ts_regbeta_if` 或 `F#63398` VoV 均值-标准差抵消**。
2. **范式校准 ②｜全面释放中频响应窗口（`5–25d`，目标 `2sTO ≈ 0.08–0.20`）**：
   - 根治 Wave 2/3 `98.1%` 候选缩在 `2sTO < 0.06` 导致高 IR 遗珠（如 `F#68342` `IR=1.08, cvol=-0.10`）死于 `rank_ic_1d < 0.015` 的系统性瓶颈，主动用足 `0.20–0.25` 换手预算，同时彻底避开 `2sTO ~ 0.02` 慢换手去重拥挤区。
3. **范式校准 ③｜三支纯净零重叠分族系腿精确配额（`2 + 4 + 2 = 8`）+ 融入 Backlog #7 F9 墓碑退市尾险治理**：
   - **腿 A（2 路慢基本面纯净腿）**：专攻补厚 `F#67524` 在 `2022` 熊市的安全垫（`W4-01`），并在 **`W4-02`** 显式落地 **Backlog #7 F9 墓碑上游退市尾险治理**（`log1p(to_raw_number(raw_close))` 低价分位 × 财务恶化/预亏/高质押的**连续平滑软惩罚**，严禁硬截断！）；
   - **腿 B（4 路零重叠第 3 腿 `alpha_c`，严格禁 `fin_*` & `id_*`）**：加注高股息大单 2022 防御（`W4-03`）、中频复活 Wave 3 `#28` 高 IR `ts_regbeta_if` 矿脉（`W4-04`）、两融逆向拥挤度收复高 IC 矿脉（`W4-05`）、扩展 `#30` 纯事件治理中频确认（`W4-06`）；
   - **腿 C（2 路原生免去波高流动快日内/基准腿，解放 `F#66308` 摆脱 `s=0.50`）**：加倍押注 Wave 3 头号冠军 `#27` VoV 抵消的中频高流动版（`W4-07`）+ 融合 `#26`（`F#67863`）与日内微结构的基准流动非对称快腿（`W4-08`）。
4. **工程校准 ④｜全线使用经 `capabilities.json` 核验的真实字段与算子**：
   - 修正 Wave 3 提示词中的非标别名（统一使用 `circ_cap / free_cap` 而非 `circ_mv`，使用 `ts_regbeta_if / cs_zscore / cs_rank / cs_ind_neutralize_* / ts_decay_linear / log1p / to_raw_number` 而非不存在的 `ts_regresid / cs_resid`）；每路嵌入不可删减的刚性护栏前缀（严禁线性加法 `cap/vol` 尾接、严守分族系零重叠禁令、全线禁 `ownership/etf`）。

### 4.2 Wave 4 完整 8 路正交槽位总表（`v2m2_w4_01..08`，全绑 `--arena 4 --model-id 20`）

| 路号 | 所属纯净腿 | 提案 `title` | `prefer_groups` | 核心正交机制与 Wave 3/实盘校准动作 | 目标风格与硬禁令 | `max_cand` / `max_r` / `max_TO` / `cost` |
|---:|---|---|---|---|---|---:|
| **W4-01** | **腿 A：慢基本面（2022 熊市盾）** | `v2m2_w4_01_fund_2022_cash_defensive_mid` | `fundamental,cap_valuation,ohlcv` | 重构 `#33`（禁用全量 OLS 硬剥波）：自由现金流/扣非盈利/毛利率/股息底/现金短债比 × **10–25d** `pe_ttm/pb/turnover_rate_f` 重定价与 `amount/circ_cap` 流动性底座，专补 `F#67524` 2022 熊市厚垫 | `cvol ∈ [-0.15,+0.10]`、`csz >= +0.25`、`cliq >= +0.05`、`2sTO ≈ 0.06–0.16`；**禁线性尾接、`id_*`、`own/etf`** | `200` / `25` / `0.20` / `$80` |
| **W4-02** | **腿 A：慢基本面（F9 墓碑软惩罚）** | `v2m2_w4_02_fund_f9_lowprice_distress_soft` | `fundamental,event,cap_valuation,ohlcv` | **Backlog #7 F9 墓碑退市尾险上游治理**：单季盈利/OCF/PEAD 加速度 × **上游连续平滑「低 `raw_close` × 财务恶化/预亏/高质押」弱惩罚**（平滑 `clip/mul` 软折价，**绝对零硬截断**）× `10–25d` 重定价 | `cvol ∈ [-0.15,+0.10]`、`csz >= +0.25`、`cliq >= +0.05`、`2sTO ≈ 0.06–0.16`；**禁硬截断、线性尾接、`id_*`、`own/etf`** | `200` / `25` / `0.20` / `$80` |
| **W4-03** | **腿 B：零重叠第 3 腿 `alpha_c`（2022 防御）** | `v2m2_w4_03_val_div_elg_midfreq_2022` | `cap_valuation,flow_margin,ohlcv` | 放大 Wave 2 `F#67341`/`F#67518` & Wave 3 `F#68373` 最肥矿脉：高股息/BP/SP 估值底 × **10–25d** 特大单/大单低噪净吸筹（按 `amount/circ_cap` 归一化）+ 适度半去波（`0.35–0.55×` `ts_regbeta_if`） | `cvol ∈ [-0.15,+0.10]`、`csz >= +0.25`、`cliq >= +0.05`、`2sTO ≈ 0.06–0.18`；**禁线性尾接、`fin_*`、`id_*`、`own/etf`** | `200` / `25` / `0.22` / `$80` |
| **W4-04** | **腿 B：零重叠第 3 腿 `alpha_c`（解锁 `#28`）** | `v2m2_w4_04_elg_flow_midfreq_volclean` | `flow_margin,ohlcv,cap_valuation` | **直救 Wave 3 `#28` 遗珠**（`F#68342` `IR=1.08, cvol=-0.10` 仅因 `2sTO=0.02` 卡 `ic1=0.0108`）：保留大单吸筹与抗抛压弹性 + `0.4–0.6×` `ts_regbeta_if`，将平滑窗由 `60–120d` 切至 **`5–20d`**（不用估值倍数字段，与 W4-03 严格正交） | `cvol ∈ [-0.15,+0.10]`、`csz >= +0.25`、`cliq >= +0.05`、`2sTO ≈ 0.08–0.20`；**禁线性尾接、估值倍数、`fin_*`、`id_*`、`own/etf`** | `200` / `25` / `0.25` / `$80` |
| **W4-05** | **腿 B：零重叠第 3 腿 `alpha_c`（两融逆向）** | `v2m2_w4_05_margin_contrarian_midfreq` | `flow_margin,cap_valuation,ohlcv` | **收复 `#20` 高 IC 两融矿脉（修正 `#29` 方向与慢平滑）**：对齐 A 股两融原生逆向多头方向（高偿还比 `margin_repay/margin_buy`、克制融资增速、低拥挤杠杆筹码、低融券抛压）× **`5–25d` 中频窗** × `amount/circ_cap` 高流动底座 | `cvol ∈ [-0.15,+0.10]`、`csz >= +0.25`、`cliq >= +0.05`、`2sTO ≈ 0.08–0.20`；**禁线性尾接、`fin_*`、`id_*`、`own/etf`** | `200` / `25` / `0.25` / `$80` |
| **W4-06** | **腿 B：零重叠第 3 腿 `alpha_c`（治理事件）** | `v2m2_w4_06_event_gov_midfreq_confirm` | `event,cap_valuation,ohlcv` | **放大 `#30`（`F#68337` 突破 `ic1=0.0196`）**：回购/股东户数缩减/低质押/低解禁/业绩预告快报 × **`10–25d`** 成交额扩散与低回撤承接 + 股息/PB 估值底 + 乘法流通市值高流动权重 | `cvol ∈ [-0.15,+0.10]`、`csz >= +0.25`、`cliq >= +0.05`、`2sTO ≈ 0.08–0.18`；**禁线性尾接、`fin_*`、`id_*`、`own/etf`** | `200` / `25` / `0.22` / `$80` |
| **W4-07** | **腿 C：原生免去波快日内（解放 `F#66308`）** | `v2m2_w4_07_id_vov_midfreq_highliq` | `intraday,ohlcv,cap_valuation` | **加倍押注 Wave 3 头号冠军 `#27`（`3/9` 全高流动大盘）中频版**：将 VoV 均值-标准差抵消与日内偏度/盘中占比/下行量吸收的平滑窗从 `50–90d` 降至 **`10–25d`**，把 `cvol` 从 `-0.22` 抬入 `[-0.15, +0.10]` 且保 `cliq >= +0.08`、`csz >= +0.25` | `cvol ∈ [-0.15,+0.10]`、`csz >= +0.25`、`cliq >= +0.08`、`2sTO ≈ 0.08–0.20`；**禁 `-id_vol`、线性尾接、`fin_*`、`own/etf`** | `200` / `25` / `0.25` / `$80` |
| **W4-08** | **腿 C：原生免去波快日内×基准（解放 `F#66308`）** | `v2m2_w4_08_id_bench_asym_liq_midfreq` | `intraday,benchmark,ohlcv,cap_valuation` | **融合 Wave 3 双冠 `#26`（`F#67863`）× `#27`（日内微结构）**：`amount/bench_amount` 流动性扩张抗撤退 + 基准上下行非对称参与度 × 首尾 30m 收益/聪明 VWAP/`id_amihud` 在 **`5–25d` 中频窗** 交互，打造高流动原生干净快腿 | `cvol ∈ [-0.15,+0.10]`、`csz >= +0.25`、`cliq >= +0.08`、`2sTO ≈ 0.08–0.22`；**禁 `-id_vol`、线性尾接、`fin_*`、`flow_margin`、`own/etf`** | `200` / `25` / `0.25` / `$80` |

### 4.3 Wave 4 完整 8 路一键复制执行 CLI 命令模板（全绑 `--arena 4 --model-id 20`，待林溪审核批复后统一提单！）

```bash
# ==============================================================================
# v2-M2 Wave 4 — 完整 8 路全新正交提案 CLI 模板（--arena 4 --model-id 20）
# 严禁提前提单！仅供林溪审核 & 主人确认后一键复制提交（codex_cli 8 并发）
# 对齐实盘范式：F#67524(s=0.00) 原生免去波 + corr_liq >= +0.05 + 三纯净分族系腿 + 2022 防御
# ==============================================================================

# [1/8] W4-01（腿 A：慢基本面 2022 熊市防御盾 — 修正 #33 全量 OLS 过度去波，中频 10-25d 重定价）
qsuite llm-mine propose --arena 4 --model-id 20 \
  --title "v2m2_w4_01_fund_2022_cash_defensive_mid" \
  --topic "Pure fundamental 2022 bear-market defensive quality (cashflow, recurring profit, dividend, balance-sheet buffer) with 10d-25d valuation repricing and high liquidity" \
  --prefer-groups "fundamental,cap_valuation,ohlcv" \
  --guidance "HARD GUARDRAILS: (1) STRICTLY BAN linear additive tail-appending ('+ w1*cs_rank(cap) + w2*cs_rank(vol)'); use multiplicative positive capacity scaling like mul(quality, add(0.5, mul(0.5, cs_rank(circ_cap)))) to guarantee 100% native positive orientation (no auto-flip). (2) STRICTLY EXCLUDE intraday (id_*), unavailable ownership and etf fields. (3) DO NOT apply 100% full cross-sectional OLS vol-stripping (which crushed Wave 3 #33 rank_ic_1d to 0.0057) and DO NOT over-smooth at 60d-120d. TARGET: native zero-post-neutralize sweet spot corr_vol in [-0.15, +0.10], corr_size >= +0.25, corr_liq >= +0.05, two-sided turnover 0.06-0.18 (budget <= 0.20), rank_ic_1d >= 0.015, sector_size neutralized. MECHANISM: Strengthen 2022 bear-market defense by pairing cashflow/earnings/balance-sheet resilience (fin_ocf_ttm, fin_profit_dedt_ttm, fin_roe_dt, fin_gross_margin, fin_money_cap, fin_cur_liab, dv_ttm, dv_ratio) with responsive 10d-25d valuation/turnover repricing (pe_ttm, pb, ps_ttm, turnover_rate_f) and liquid amount/circ_cap backing. Apply only moderate partial vol control (e.g. 0.35-0.55x ts_regbeta_if against 20d-40d return std) so top-decile convexity and rank_ic_1d >= 0.015 remain intact." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.20 --max-total-cost 80.00 --json

# [2/8] W4-02（腿 A：慢基本面 + Backlog #7 F9 墓碑上游「连续平滑低价 × 财务恶化弱惩罚」退市尾险治理）
qsuite llm-mine propose --arena 4 --model-id 20 \
  --title "v2m2_w4_02_fund_f9_lowprice_distress_soft" \
  --topic "Core fundamental/PEAD acceleration with upstream continuous smooth soft penalty on low-price x financial-distress delisting tail risk (Backlog #7 F9, zero hard truncation)" \
  --prefer-groups "fundamental,event,cap_valuation,ohlcv" \
  --guidance "HARD GUARDRAILS: (1) STRICTLY BAN linear additive tail-appending ('+ w1*cs_rank(cap) + w2*cs_rank(vol)'); use multiplicative positive capacity scaling with circ_cap/free_cap to stay 100% native positive. (2) STRICTLY BAN hard binary price cutoffs or hard exclusion filters (proven harmful in F9 tombstone tests). (3) STRICTLY EXCLUDE intraday (id_*), unavailable ownership and etf fields. TARGET: corr_vol in [-0.15, +0.10], corr_size >= +0.25, corr_liq >= +0.05, two-sided turnover 0.06-0.18 (budget <= 0.20), rank_ic_1d >= 0.015, sector_size neutralized. MECHANISM: Pair core quarterly profitability/cashflow/PEAD acceleration (fin_profit_dedt_ttm, fin_ocf_sq, fin_net_profit_sq, fin_net_profit_yoy, evt_forecast_pchg, evt_express_net_profit) and 10d-25d repricing with an UPSTREAM CONTINUOUS SMOOTH SOFT PENALTY for delisting tail risk: interact continuous low-price rank (1 - cs_rank(log1p(to_raw_number(raw_close)))) ONLY multiplicatively with financial deterioration stress (fin_total_liab/fin_total_assets leverage, negative fin_profit_dedt_ttm or fin_ocf_ttm, evt_forecast_is_loss, evt_pledge_ratio, high-turnover drawdown) via bounded clip/mul soft discount so healthy low-price value stocks are untouched while distressed penny tails are smoothly down-weighted. Keep smoothing at 10d-25d and moderate partial vol control." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.20 --max-total-cost 80.00 --json

# [3/8] W4-03（腿 B：零重叠第 3 腿 alpha_c — 股息/估值底 × 中频大单吸筹，2022 熊市主力）
qsuite llm-mine propose --arena 4 --model-id 20 \
  --title "v2m2_w4_03_val_div_elg_midfreq_2022" \
  --topic "Zero-fundamental 3rd-leg 2022 defensive anchor: dividend/PB/PS valuation floor fused with 10d-25d extra-large institutional absorption and partial vol residualization" \
  --prefer-groups "cap_valuation,flow_margin,ohlcv" \
  --guidance "HARD GUARDRAILS: (1) STRICTLY BAN linear additive tail-appending ('+ w1*cs_rank(cap) + w2*cs_rank(vol)'); use structural amount/circ_cap scaling or multiplicative capacity weights for 100% native positive orientation. (2) STRICTLY EXCLUDE fundamental (fin_*), intraday (id_*), unavailable ownership and etf fields (pure zero-overlap 3rd leg). (3) Avoid 60d-120d over-smoothing that leaves 2sTO around 0.015. TARGET: corr_vol in [-0.15, +0.10], corr_size >= +0.25, corr_liq >= +0.05, two-sided turnover 0.06-0.18 (budget <= 0.22), rank_ic_1d >= 0.015, sector_size neutralized. MECHANISM: Scale proven Wave 2 F#67341/F#67518 and Wave 3 F#68373 bear-market winners into a more responsive regime: pair valuation yields (dv_ttm, dv_ratio, 1/pb, 1/ps_ttm, 1/pe_ttm) with 10d-25d institutional extra-large/large order-flow accumulation and low block-selling pressure (mf_buy_elg_amount, mf_sell_elg_amount, mf_buy_lg_amount, mf_sell_lg_amount, mf_main_net_amount normalized by amount or circ_cap). Use partial sign-invariant vol control (0.35-0.55x ts_regbeta_if against 20d-40d return std) to keep corr_vol inside [-0.15, +0.10] without killing rank_ic_1d." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.22 --max-total-cost 80.00 --json

# [4/8] W4-04（腿 B：零重叠第 3 腿 alpha_c — 中频 5-20d 解锁 Wave 3 #28 高 IR 大单资金流遗珠）
qsuite llm-mine propose --arena 4 --model-id 20 \
  --title "v2m2_w4_04_elg_flow_midfreq_volclean" \
  --topic "Medium-frequency (5d-20d) pure extra-large/large institutional order-flow absorption with partial ts_regbeta_if vol orthogonalization to unlock Wave 3 #28 high-IR near-misses" \
  --prefer-groups "flow_margin,ohlcv,cap_valuation" \
  --guidance "HARD GUARDRAILS: (1) STRICTLY BAN linear additive tail-appending ('+ w1*cs_rank(cap) + w2*cs_rank(vol)'); use amount/circ_cap structural scaling and multiplicative capacity weighting for 100% native positive orientation. (2) STRICTLY EXCLUDE fundamental (fin_*), intraday (id_*), unavailable ownership and etf fields. (3) DO NOT use valuation multiples (pe/pb/ps/dv) so this slot stays strictly orthogonal to W4-03. DIAGNOSIS FROM WAVE 3 #28: F#68342 achieved IR=1.08, corr_vol=-0.10, margin_bps=+53.6 via ts_regbeta_if, but failed ONLY rank_ic_1d=0.0108 < 0.015 due to 60d-120d over-smoothing (2sTO=0.020). FIX: Shift core signal and decay windows to responsive 5d-20d (target 2sTO 0.08-0.20, budget <= 0.25) on mf_buy_elg_amount, mf_sell_elg_amount, mf_buy_lg_amount, mf_sell_lg_amount, mf_main_net_amount, mf_main_net_vol vs contemporaneous return/amount/turnover_rate_f, applying partial 0.40-0.60x ts_regbeta_if vol residualization and liquid amount/circ_cap weighting to land cleanly in corr_vol in [-0.15, +0.10], corr_size >= +0.25, corr_liq >= +0.05, rank_ic_1d >= 0.018." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.25 --max-total-cost 80.00 --json

# [5/8] W4-05（腿 B：零重叠第 3 腿 alpha_c — 两融原生逆向拥挤度校准 + 中频 5-25d 收复高 IC 矿脉）
qsuite llm-mine propose --arena 4 --model-id 20 \
  --title "v2m2_w4_05_margin_contrarian_midfreq" \
  --topic "Native contrarian large-cap margin deleveraging, repayment resilience, and short-selling crowding relief over 5d-25d windows with high liquidity" \
  --prefer-groups "flow_margin,cap_valuation,ohlcv" \
  --guidance "HARD GUARDRAILS: (1) STRICTLY BAN linear additive tail-appending ('+ w1*cs_rank(cap) + w2*cs_rank(vol)'); normalize margin/short fields structurally by circ_cap, free_cap, or amount (NEVER non-existent circ_mv) and apply multiplicative capacity weighting for 100% native positive orientation. (2) STRICTLY EXCLUDE fundamental (fin_*), intraday (id_*), unavailable ownership and etf fields. (3) Focus strictly on margin/short fields (margin_balance, margin_buy, margin_repay, short_balance, short_volume, short_sell_volume, short_repay_volume) to stay orthogonal to W4-03/04. DIAGNOSIS FROM WAVE 2 #20 & WAVE 3 #29: A-share margin signals have strong RankIC (~0.035) when CONTRARIAN-oriented (high repayment ratio margin_repay/margin_buy, restrained financing churn, unwinding crowded leverage, low short-selling surge = positive forward returns), whereas naive pro-leverage momentum or 60d-120d over-smoothing fails IR/rank_ic_1d. FIX: Align native contrarian positive sign over responsive 5d-25d windows (target 2sTO 0.08-0.20, budget <= 0.25) with liquid amount/circ_cap backing and partial 0.35-0.55x vol residualization to achieve corr_vol in [-0.15, +0.10], corr_size >= +0.25, corr_liq >= +0.05, rank_ic_1d >= 0.015." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.25 --max-total-cost 80.00 --json

# [6/8] W4-06（腿 B：零重叠第 3 腿 alpha_c — 纯治理/PEAD 事件中频 10-25d 高流动确认）
qsuite llm-mine propose --arena 4 --model-id 20 \
  --title "v2m2_w4_06_event_gov_midfreq_confirm" \
  --topic "Zero-fundamental corporate governance and PEAD catalysts (buyback, holder consolidation, low pledge, earnings forecast/express) confirmed by 10d-25d liquid absorption" \
  --prefer-groups "event,cap_valuation,ohlcv" \
  --guidance "HARD GUARDRAILS: (1) STRICTLY BAN linear additive tail-appending ('+ w1*cs_rank(cap) + w2*cs_rank(vol)'); use multiplicative positive capacity scaling with circ_cap/free_cap for 100% native positive orientation. (2) STRICTLY EXCLUDE fundamental (fin_*), intraday (id_*), unavailable ownership and etf fields (pure zero-overlap 3rd leg). TARGET: corr_vol in [-0.15, +0.10], corr_size >= +0.25, corr_liq >= +0.05, two-sided turnover 0.08-0.18 (budget <= 0.22), rank_ic_1d >= 0.016, sector_size neutralized. MECHANISM: Build on Wave 3 #30 F#68337 (cleared rank_ic_1d=+0.0196) while boosting Top5 excess return and corr_liq >= +0.05: combine corporate governance supply-lock and PEAD catalysts (evt_repurchase_amount_90d, evt_holder_num_chg, evt_pledge_ratio, evt_holder_net_ratio_60d, evt_float_ratio_90d, evt_forecast_pchg, evt_express_net_profit, evt_express_roe) with 10d-25d liquid turnover expansion, downside-gap resilience, and valuation/dividend anchoring (dv_ttm, pb, amount, circ_cap). Avoid 60d-120d over-smoothing; use moderate partial vol residualization to land inside corr_vol in [-0.15, +0.10]." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.22 --max-total-cost 80.00 --json

# [7/8] W4-07（腿 C：原生免去波高流动快日内 — 加倍押注 Wave 3 冠军 #27 VoV 抵消中频版，解放 F#66308）
qsuite llm-mine propose --arena 4 --model-id 20 \
  --title "v2m2_w4_07_id_vov_midfreq_highliq" \
  --topic "Medium-frequency (10d-25d) native zero-post-neutralize intraday VoV-cancellation and downside-volume/skew absorption with high liquidity to replace F#66308 s=0.50 reliance" \
  --prefer-groups "intraday,ohlcv,cap_valuation" \
  --guidance "HARD GUARDRAILS: (1) STRICTLY BAN raw negative volatility (-id_vol low-vol proxies) AND STRICTLY BAN linear additive tail-appending ('+ w1*cs_rank(cap) + w2*cs_rank(vol)'); use multiplicative capacity scaling mul(quality, add(0.5, mul(0.5, cs_rank(circ_cap)))) for 100% native positive orientation. (2) STRICTLY EXCLUDE fundamental (fin_*), unavailable ownership and etf fields. TARGET: liberate the fast intraday sleeve from s=0.50 post-neutralize by hitting corr_vol in [-0.15, +0.10], corr_size >= +0.25, corr_liq >= +0.08, two-sided turnover 0.08-0.20 (budget <= 0.25), rank_ic_1d >= 0.018, sector_size neutralized. MECHANISM: Double down on Wave 3 #27 champion winners (F#68388 IR=1.05, F#68301 csz=+0.59/cliq=+0.26, F#68484 cliq=+0.13) using symmetric level-minus-dispersion VoV cancellation (cs_rank(ts_mean(log1p(x), w)) - cs_rank(ts_std(log1p(x), w))) across id_skew, id_down_vol_share, id_up_vol_share, id_vol_share_first30m, id_vol_share_last30m, id_smart_vwap_ratio, id_path_efficiency, and close/vwap settlement support, shifting smoothing from 50d-90d down to responsive 10d-25d so corr_vol lifts cleanly from -0.22 into [-0.15, +0.10] while keeping strong IR and positive corr_liq." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.25 --max-total-cost 80.00 --json

# [8/8] W4-08（腿 C：原生免去波高流动快日内×基准 — 融合 #26 F#67863 与 #27 日内微结构，中频 5-25d）
qsuite llm-mine propose --arena 4 --model-id 20 \
  --title "v2m2_w4_08_id_bench_asym_liq_midfreq" \
  --topic "Fast high-liquidity intraday x benchmark asymmetric liquidity-expansion participation (fusing Wave 3 #26 F#67863 and #27 microstructure over 5d-25d)" \
  --prefer-groups "intraday,benchmark,ohlcv,cap_valuation" \
  --guidance "HARD GUARDRAILS: (1) STRICTLY BAN raw negative volatility (-id_vol) AND STRICTLY BAN linear additive tail-appending ('+ w1*cs_rank(cap) + w2*cs_rank(vol)'); use multiplicative circ_cap/amount liquidity scaling for 100% native positive orientation. (2) STRICTLY EXCLUDE fundamental (fin_*), flow_margin, unavailable ownership and etf fields (pure fast intraday-benchmark sleeve orthogonal to W4-07). TARGET: corr_vol in [-0.15, +0.10], corr_size >= +0.25, corr_liq >= +0.08, two-sided turnover 0.08-0.22 (budget <= 0.25), rank_ic_1d >= 0.018, sector_size neutralized. MECHANISM: Fuse Wave 3's top IR champion F#67863 (#26, IR=1.368, cvol=-0.200, cliq=+0.070: asymmetric amount/bench_amount liquidity participation and contraction resilience) with responsive 5d-25d intraday microstructure (id_ret_first30m, id_ret_last30m, id_smart_q_vwap_ratio, id_corr_ret_vol, id_corr_ret_vol_lag1, id_amihud) and bench_close upside-vs-downside conditional beta / price-discovery promptness. Use VoV level-minus-dispersion cancellation or moderate 0.35-0.55x ts_regbeta_if vol control over 10d-25d windows to keep high liquidity, high IR, and native zero-post-neutralize corr_vol inside [-0.15, +0.10]." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.25 --max-total-cost 80.00 --json
```

---

## 5. 一键只读复验命令

```bash
# 1. TI600 静态检查（零告警）
uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
  ruff check --no-cache scripts/audit_v2_m2_wave3.py

# 2. 复现 Wave 3（全 8 路）逐路审计 + PR #256 第四次纯元数据水印快照（自动递归断言零 "eval" 键）
uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
  python scripts/audit_v2_m2_wave3.py \
  --prerun-snapshot docs/experiments/data/wave2b_pr256_prerun_snapshot.json \
  --stage2-snapshot docs/experiments/data/wave2b_pr256_postrun_snapshot.json \
  --wave1-snapshot docs/experiments/data/v2_m2_wave1_pr256_audit_snapshot.json \
  --wave2-snapshot docs/experiments/data/v2_m2_wave2_pr256_audit_snapshot.json \
  --write-snapshot docs/experiments/data/v2_m2_wave3_pr256_audit_snapshot.json \
  --out scratch/v2_m2_wave3_audit_result.json
```
