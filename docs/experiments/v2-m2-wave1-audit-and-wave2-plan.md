# `v2-M2` Wave 1（`proposal 10..17` / `job 3127..3134`）极速审计、PR #256 大规模水印二次审计与 Wave 2 八路满并发草案（交付 A）

- **交付日期**：2026-12-27
- **服务端基线**：`qsuite 0.1.0`，`build_id = 28244b345277-linux-x86_64`，`protocol_version = 50`（含 PR #256 P1+P2、PR #245、PR #247）
- **认证角色**：`{"authenticated": true, "role": "research", "username": "agent-research-mac"}`
- **审计靶场与对象**：永久正式靶场 **`arena_id = 4`（`cn_a_sector_size_2018_2024`）**，`v2-M2` Wave 1 全部 8 路加固版提案 **`proposal_id = 10..17`** → 挖掘任务 **`job_id = 3127..3134`**（均由 Admin 显式绑定生产 `codex_cli` `approved_model_id = 20`，实测 `source_model = "gpt-6.3-astra"`，每路 `15` 轮 × `8` 候选/轮 = `120` 候选，8 路合计 **`960` 候选**，耗时 **`14.7–20.0 min`** 全部正常完工；已与试点 `job 3078` 的 7 条老因子 `66298..66305` 与 9 条拒绝记录 `cand 4621..4629` 严格剥离）
- **安全护栏与盲态隔离合规确认（100% 严守）**：
  - **零调用 `qsuite llm-mine propose`**：第 4 节 Wave 2 八路方案与 `--model-id 20` CLI 模板**仅落盘为草案**，本轮绝未提前提单；
  - **100% 纯只读 QSuite**：对 `Study 22 / 23 / 24 / 25` 与 `.qsuite.toml` 零写入，零调用 `factor-set` / `combine` / `factor eval`，零干扰在途 Backlog #3；
  - **严格盲态隔离**：复查 `Arena 1` 10 个 `2026-12-04` 哨兵与运行后水印账目全程**零读取任何 `eval` 绩效指标**，运行后快照 JSON 经自动递归断言确认**整份文件零 `"eval"` 键**；仅对 `Arena 4` 严格样本内区间（`2018-01-02..2024-12-31`）新评测读取 `eval`；
  - **Git 与工具规范**：所有交付提交至本地隔离分支 `yizhenfei/alpha-wave2b-stage1`（严禁合入 `main`、严禁 `git push`、严禁提 GitHub Issue），未调用 Codex CLI。
- **可复现交付资产**：
  - 监控与审计脚本：[`scripts/audit_v2_m2_wave1.py`](../../scripts/audit_v2_m2_wave1.py)（TI600 `ruff check --no-cache` 全绿，`PR256_P1_PASS = true`、`PR256_P2_PASS = true`、`attribution_accepted_exact_8_of_8 = true`）
  - 运行后纯元数据水印快照：[`docs/experiments/data/v2_m2_wave1_pr256_audit_snapshot.json`](./data/v2_m2_wave1_pr256_audit_snapshot.json)（整份 JSON 零 `"eval"` 键）

---

## 0. 执行摘要（Executive Summary）

1. **Wave 1 产能与时效**：8 路满并发（`approved_model_id = 20` / `gpt-6.3-astra`）于 `06:57:32Z`–`06:58:06Z` 同步点火，**仅用 `14.7–20.0` 分钟**全部以 `stop_reason = "max_rounds"` 正常完工（`15/15` 轮 × `8` 候选/轮 = **`960` 候选**，实测每轮吞吐与稳定度极高，远低于 `$50` 安全上限），累计为 `Arena 4` 净增 **`60` 条严格合规 `Accepted` 因子**（总产出率 **`6.25%`**）、`503` 条入库 `Rejected` 因子、`378` 条 `arena_rejections` 与 `19` 条评测前去重/过滤候选（`1.98%`）。
   - **两大高产肥矿**：**`#15`（`pos_vol_momentum_asymmetry`，`26/120 = 21.67%`）** 与 **`#10`（`largecap_inst_flow_divergence`，`19/120 = 15.83%`）** 贡献了全波 **`75.0%`（`45/60`）** 的 `Accepted` 产能；中产路 **`#11`（`5/120 = 4.17%`）**、**`#16`（`5/120 = 4.17%`）**、**`#17`（`4/120 = 3.33%`）** 稳定出货；低产路 **`#14`（`1/120 = 0.83%`）**、**`#12`（`0/120`）**、**`#13`（`0/120`）** 暴露出极具价值的机制性根因。
   - **字段纯净度 100% 满分**：`gpt-6.3-astra` 在全量 `941` 条入库/拒绝候选中达成 **`ownership` 违规 `0` 例**、4 条非基本面路（`#10/#11/#14/#15`）`fundamental` 泄露 **`0` 例**、5 条非日内路（`#10/#11/#12/#16/#17`）`intraday` 泄露 **`0` 例**，首选字段组命中率 `92.7%–100.0%`（远优于试点 `deepseek-flash` 的 `31.3%` 日内漂移）。
2. **两大突破性根因发现（直接决定 Wave 2 跃迁质量）**：
   - **根因一｜`output = "-(...)"` 自动翻号 + 线性 `cs_rank(cap/vol)` 拼接陷阱（波及 `52/60 = 86.7%` `Accepted` 因子！）**：模型为迎合 `corr_size >= +0.30` 与正波提示，在 `69.9%` 的候选中机械拼接了 `+ w1*cs_rank(cap) + w2*cs_rank(vol)`。当核心量价/资金流/突破信号在 A 股呈反转方向（原始 IC 为负）时，QSuite 自动将其整体取反为 `output = "-(...)"`，把 `+0.55*cs_rank(cap) + 0.30*cs_rank(vol)` 反手翻成 **`-0.55*cs_rank(cap) - 0.30*cs_rank(vol)`**！实证铁证：**`52` 条被自动翻号的 `Accepted` 因子中位 `corr_size = -0.299`（`0/52` 达 `>= +0.15`）、中位 `corr_vol = -0.214`**；而 **`8` 条原生正向（未翻号）`Accepted` 因子中位 `corr_size = +0.467`（`7/8 >= +0.39`，最高 `+0.611`）**！结果全波 `60` 条因子中 `corr_vol >= -0.15` 有 `13` 条、`>= -0.05` 仅 `1` 条、`>= 0` 为 `0` 条，`corr_size >= +0.15` 有 `7` 条，**两者交集 `corr_vol >= -0.15 & corr_size >= +0.15` 为 `0/60`**。Wave 2 必须**严禁线性拼接 `cs_rank(cap/vol)`**，改用**符号不变的正交波动率残差回归 + `F#63398` 对称抵消范式 + 原生正向 A 股符号对齐**！
   - **根因二｜`Arena 4` `rank_ic_1d >= 0.015` 硬门禁卡死纯慢基本面（`#12` 实为高 IR 遗珠）**：实测 `Arena 4` 全部 `60` 条 `Accepted` 因子的最低门槛为 **`rank_ic_1d >= +0.01537`、`rank_ic_ann_ir >= 3.01`、`ir >= 0.80`、`monotonicity >= 0.70`、`margin_bps >= +7.05`**。`#12`（`0/120`）的 `53` 条入库 `Rejected` 因子其实质量极佳（`52/53` 正 IC、中位单调性 `1.00`、最高 `IR = 1.97` / `Fitness = 0.88` / `margin_bps = +88.4 bps` / `corr_size = +0.468` / `corr_vol = -0.098`），纯粹因 `40–120d` 过度平滑季频财务字段导致 `rank_ic_1d` 仅 `0.007–0.014 < 0.015` 而被拒！Wave 2 须将 PEAD（Study 24 实证 `18.8%` 最高三维命中率）与基本面加速度耦合 `15–40d` 价量/估值/换手重定价以稳过 `rank_ic_1d >= 0.015`。
3. **PR #256 P1 + P2 大规模复命中水印二次审计：`ALL PASS`**
   - `<= 2024-12-31` 非 `manual` `expr` 因子数从基线 **`20,547`** → Stage 2 **`20,554 (+7)`** → Wave 1 后 **`21,117 (+563, 累计 +570)`**，与全库非 `manual` `expr` 增量 **`66,029 → 66,599 (+570)`** 及 `Arena 4` 全部 `570` 条新建 `expr` 因子（`7` 试点 + `563` Wave 1，全部 `discovery_end_date == "2024-12-31"` 且 `source == "llm"`）**100% 严丝合缝闭合**；
   - 历史旧因子（`id <= 66236`）复命中 `0` 例，**`0` 例 `> 2024-12-31` 水印被 `Rejected` 收紧**；**`10/10` 个 `Arena 1`（`2026-12-04`）哨兵 100% 完好**；`Arena 1/2/3` 计数零变动；`378/378` 条 Wave 1 `arena_rejections` 全为纯净 `quality_failed`，**`0` 例 `TooComplex` / `stored_equivalent_expr` / 崩溃异常**。
4. **Wave 2 八路满并发激进草案（显式 `--model-id 20`）**：直接融合 Backlog #3（`dac93b3`）精确方差归一化合路靶心 **`corr_vol ∈ [-0.05, +0.10]`**、纯日内反低波孤本 **`F#63398` 均值-离散度抵消范式** 与 **PEAD 双路深化**，给出 8 路正交分工总表与 8 条可直接一键复制执行的完整 `qsuite llm-mine propose --model-id 20` CLI 模板（**本轮未提单**）。

---

## 1. Step 1 & Step 2 — Wave 1（`proposal 10..17` / `job 3127..3134`）逐路产出计分表与标杆画像

### 1.1 归因口径与数据完整性说明

- **试点严格剥离**：已完工试点 `proposal 1` / `job 3078`（`deepseek-flash`）的 `7` 条入库因子（`F#66298..66305`，`2 Accepted + 5 Rejected`）与 `9` 条 `arena_rejections`（`cand #4621..4629`）已从下方 Wave 1 统计中完全剥离。
- **逐路精确归因方法（附平台可观测性观察项）**：`qsuite factor list --arena 4` 与 `qsuite mining-arena rejections 4` 当前返回体尚未携带 `job_id` 字段（建议平台后续补充）。`scripts/audit_v2_m2_wave1.py` 综合**轮次批量提交时间戳聚类 + 提案运行起止窗 `[started_at, finished_at]` + 字段组/估值/公式指纹 + 60 秒实时盯盘时间线 `wave1_watch_timeline.jsonl` 增量约束**完成全量归因，实证 **`8/8` 路 `accepted_count` 与服务端 `llm-mine show 10..17` 100.0% 精确闭合**（`19, 5, 0, 0, 1, 26, 5, 4`，合计 `60 === 60`）。
- **候选守恒与 19 条评测前过滤解释**：8 路合计生成 `8 × 120 = 960` 条候选，落盘为 **`60` `Accepted` + `503` 入库 `Rejected` + `378` `arena_rejections` = `941` 条**，差额 **`19` 条（`1.98%`）** 为评测前阶段触发的同库表达式去重或编译/AST 预过滤候选（未进入评估队列，无任何运行报错）。
- **轮次上限实证观察**：8 路全部配置 `--max-candidates 180 --max-rounds 15`，因每轮固定产出 `8` 条候选，**8/8 路均在 `15 × 8 = 120` 候选处因 `stop_reason = "max_rounds"` 正常停机**（单路耗时仅 `14.7–20.0 min`）。

### 1.2 Wave 1 逐路总览与质量计分表（`#10..#17` + 合计，严格剥离 `job 3078`）

#### (A) 产能、耗时、翻号率与字段纯净度总表

| 提案 / Job | 标题（`v2m2_w1r2_*`） | `preferred_field_groups` | `stop_reason` / 耗时 | 轮次 / 生成 | `Acc`（原生正 / 自动翻号） | `RejF` / `RejA` | **产出率** | 首选组命中率 | 禁用组违规 (`own` / `fin` / `id`) | 线性 `cap` 拼接占比 |
|---|---|---|---|---:|---:|---:|---:|---:|---|---:|
| **`#10`** / `3134` | `01_largecap_inst_flow_divergence` | `flow_margin, cap_valuation` | `max_rounds` / `19.1m` | `15` / `120` | **`19`** (`0` / `19`) | `76` / `29` | **`15.83%`** | `100.0%` | `0` / `0` / `0` ✅ | `100.0%` (`124/124`) |
| **`#11`** / `3133` | `02_margin_event_catalyst_momentum` | `flow_margin, event` | `max_rounds` / `17.4m` | `15` / `120` | **`5`** (`1` / `4`) | `58` / `46` | **`4.17%`** | `92.7%` | `0` / `0` / `0` ✅ | `97.2%` (`106/109`) |
| **`#12`** / `3132` | `03_core_asset_pead_growth_accel` | `fundamental, event, cap_valuation` | `max_rounds` / `14.7m` | `15` / `120` | **`0`** (`0` / `0`) | `53` / `69` | `0.00%` | `100.0%` | `0` / *允许* / `0` ✅ | `1.6%` (`2/122`) |
| **`#13`** / `3131` | `04_fund_x_intraday_absorption` | `fundamental, intraday` | `max_rounds` / `15.3m` | `15` / `120` | **`0`** (`0` / `0`) | `75` / `41` | `0.00%` | `100.0%` | `0` / *允许* / *允许* ✅ | `100.0%` (`116/116`) |
| **`#14`** / `3130` | `05_intraday_orderflow_resilient` | `intraday, flow_margin` | `max_rounds` / `15.3m` | `15` / `120` | **`1`** (`1` / `0`) | `57` / `62` | `0.83%` | `100.0%` | `0` / `0` / *允许* ✅ | `77.5%` (`93/120`) |
| **`#15`** / `3129` | `06_pos_vol_momentum_asymmetry` | `ohlcv, intraday, benchmark` | `max_rounds` / `20.0m` | `15` / `120` | **`26`** (`0` / `26`) | `81` / `11` | **`21.67%`** | `100.0%` | `0` / *0* / *允许* ✅ | `94.9%` (`112/118`) |
| **`#16`** / `3128` | `07_valuation_flow_liquidity_fusion` | `cap_valuation, flow_margin, ohlcv` | `max_rounds` / `16.4m` | `15` / `120` | **`5`** (`2` / `3`) | `50` / `64` | **`4.17%`** | `100.0%` | `0` / *允许* / `0` ✅ | `89.9%` (`107/119`) |
| **`#17`** / `3127` | `08_multihorizon_slow_alpha_composite` | `fundamental, cap_valuation, ohlcv, benchmark` | `max_rounds` / `16.0m` | `15` / `120` | **`4`** (`4` / `0`) | `53` / `56` | **`3.33%`** | `100.0%` | `0` / *允许* / `0` ✅ | `0.0%` (`0/113`) |
| **Wave 1 合计** | **8 路满并发（`model_id = 20`）** | — | **`14.7–20.0m`** | **`120` / `960`** | **`60`** (`8` / `52`) | **`503` / `378`** *(+19 预过滤)* | **`6.25%`** | **`99.2%`** | **全线 `0` 违规 ✅** | **`69.9%` (`660/941`)** |
| *对照：试点 `#1`* | *`job 3078` (`deepseek-flash`)* | *`flow_margin, event`* | *`max_rounds` / `7.1m`* | *`2` / `16`* | *`2` (`2` / `0`)* | *`5` / `9`* | *`12.50%`* | *`75.0%`* | *`0` / `0` / 漂移 `31.3%`* | *`0.0%`* |

*(注：`#10` 与 `#16` 在少数不含估值比字段的纯 `flow_margin + ohlcv` 非 `Accepted` 拒绝轮次上存在少量跨路特征重叠，因此 `RejF + RejA` 的局部归因在 `#10/#16` 间允许 `±4` 条统计边界误差；`8/8` 路的 `Accepted` 数量及所有指标 100% 精确闭合。)*

#### (B) 各路 `Accepted` 因子核心质量分布表（`Arena 4` 严格样本内 `2018-01-02..2024-12-31`，`sector_size`，`fee_bps = 15.0` 净口径）

| 提案 | `Acc` 数 | `corr_vol` 中位 / 均 / 极值 | `corr_vol` 肥矿 (`>=-0.15` / `>=-0.05` / `>=0`) | `corr_size` 中位 / 均 / 极值 | `corr_size` 达标 (`>=+0.15` / `>=+0.25`) | `2sTO` 中位 | `RankIC 5d` 中位 / 最高 | `RankIC 20d` 中位 | `Top5 5d (net)` 中位 / 最高 | `margin_bps` 中位 / 最高 | `IR` / `Fitness` 中位 (最高) |
|---|---:|---|---:|---|---:|---:|---|---:|---|---|---|
| **`#10`** | **`19`** | `-0.223` / `-0.228` / `[-0.359, -0.144]` | `2` / `0` / `0` | `-0.338` / `-0.286` / `[-0.674, +0.142]` | `0` / `0` | `0.0291` | `+0.0361` / `+0.0460` | `+0.0549` | **`+6.46%`** / **`+11.28%`** | **`+37.8`** / **`+112.4`** | `1.08` / `0.55` (`1.80` / `1.20`) |
| **`#11`** | **`5`** | **`-0.096`** / `-0.186` / `[-0.360, -0.033]` | **`3`** / **`1`** / `0` | `-0.662` / `-0.395` / `[-0.754, +0.393]` | `1` / `1` | `0.0431` | `+0.0380` / `+0.0479` | `+0.0569` | `+3.82%` / `+7.20%` | `+28.8` / `+49.4` | `0.99` / `0.58` (`1.49` / `0.75`) |
| **`#12`** | `0` | — *(见 §1.4 遗珠诊断)* | `0` / `0` / `0` | — *(RejF 中位 `+0.468`)* | `0` / `0` | — | — | — | — | — | — |
| **`#13`** | `0` | — *(见 §1.4 根因诊断)* | `0` / `0` / `0` | — *(RejF 中位 `+0.272`)* | `0` / `0` | — | — | — | — | — | — |
| **`#14`** | **`1`** | `-0.194` / `-0.194` / `[-0.194, -0.194]` | `0` / `0` / `0` | `+0.027` / `+0.027` / `[+0.027, +0.027]` | `0` / `0` | `0.0410` | `+0.0280` / `+0.0280` | `+0.0475` | `+3.13%` / `+3.13%` | `+16.6` / `+16.6` | `0.81` / `0.29` |
| **`#15`** | **`26`** | `-0.214` / `-0.221` / `[-0.420, -0.054]` | **`7`** / `0` / `0` | `-0.280` / `-0.303` / `[-0.583, -0.086]` | `0` / `0` | `0.0318` | `+0.0333` / **`+0.0639`** | `+0.0501` | **`+7.49%`** / **`+10.80%`** | **`+41.1`** / **`+98.0`** | **`1.18`** / **`0.61`** (**`2.14`** / **`1.33`**) |
| **`#16`** | **`5`** | `-0.220` / `-0.203` / `[-0.261, -0.111]` | `1` / `0` / `0` | `-0.081` / `+0.012` / `[-0.564, +0.593]` | `2` / `2` | `0.0303` | `+0.0312` / `+0.0365` | `+0.0483` | `+5.13%` / `+8.52%` | `+39.5` / `+70.2` | `1.00` / `0.51` (`1.30` / `0.67`) |
| **`#17`** | **`4`** | `-0.243` / `-0.235` / `[-0.287, -0.166]` | `0` / `0` / `0` | **`+0.517`** / **`+0.517`** / `[+0.424, +0.611]` | **`4`** / **`4`** | **`0.0221`** | `+0.0334` / `+0.0381` | `+0.0524` | `+4.72%` / `+5.53%` | **`+61.9`** / `+70.3` | `1.08` / `0.57` (`1.29` / `0.65`) |
| **全波合计** | **`60`** | **`-0.217`** / `-0.219` / `[-0.420, -0.033]` | **`13`** / **`1`** / **`0`** | **`-0.278`** / `-0.219` / `[-0.754, +0.611]` | **`7`** / **`7`** *(交集 `0`)* | **`0.0318`** | **`+0.0343`** / `+0.0639` | **`+0.0511`** | **`+6.47%`** / `+11.28%` | **`+40.2`** / `+112.4` | **`1.08`** / **`0.58`** (`2.14` / `1.33`) |

### 1.3 各路 Top 标杆 `Accepted` 因子清单（交付 B 第 3 正交腿储备盘点）

#### (A) 可直接进入交付 B 大中盘正交储备的 **8 条原生正向（`corr_size > 0`）标杆因子**

| 路号 | `factor_id` | 因子名称 | 字段族系 | `corr_size` | `corr_vol` | `2sTO` | `RankIC 5d` (`20d`) | `Top5 5d (net)` | `margin_bps` | `IR` / `Fitness` | 交付 B 角色定位 |
|---|---:|---|---|---:|---:|---:|---|---:|---:|---|---|
| **`#17`** | **`66541`** | `relative_turnover_entropy_proxy` | `benchmark, cap_val, ohlcv` | **`+0.611`** | `-0.262` | `0.025` | `+0.0340` (`+0.0517`) | **`+5.53%`** | **`+56.5`** | `1.06` / `0.55` | 超低换手大盘基准成交熵慢锚 |
| **`#16`** | **`66600`** | `book_profitability_rerating_reserve` | `cap_val, flow_margin, fund, ohlcv` | **`+0.593`** | `-0.261` | `0.021` | `+0.0365` (`+0.0589`) | **`+5.13%`** | **`+70.2`** | `1.07` / `0.57` | 估值-盈利-资金流重定价大盘锚 |
| **`#17`** | **`66352`** | `quiet_turnover_cash_quality` | `cap_val, fundamental, ohlcv` | **`+0.567`** | `-0.287` | `0.027` | `+0.0381` (`+0.0582`) | **`+4.98%`** | **`+57.2`** | `1.10` / `0.59` | 低换手现金质量核心资产慢锚 |
| **`#17`** | **`66695`** | `overnight_information_asymmetry` | `benchmark, cap_val, ohlcv` | **`+0.467`** | `-0.224` | `0.019` | `+0.0328` (`+0.0532`) | `+2.38%` | **`+70.3`** | **`1.29`** / `0.65` | 基准相对隔夜信息不对称慢锚 |
| **`#17`** | **`66659`** | `industry_adjusted_win_persistence` | `benchmark, cap_val, ohlcv` | **`+0.424`** | **`-0.166`** | `0.018` | `+0.0305` (`+0.0455`) | `+4.46%` | **`+66.6`** | `1.05` / `0.51` | **Wave 1 最均衡大盘近中性慢腿标杆** |
| **`#11`** | **`66417`** | `buyback_relative_attention_decay` | `benchmark, cap_val, event, ohlcv` | **`+0.393`** | `-0.360` | `0.043` | `+0.0341` (`+0.0472`) | **`+7.20%`** | `+24.8` | `0.99` / `0.45` | 非基本面回购事件大盘高弹性腿 |
| **`#16`** | **`66522`** | `ordinary_turnover_execution_fusion` | `cap_val, flow_margin, ohlcv` | **`+0.390`** | `-0.258` | `0.029` | `+0.0345` (`+0.0539`) | `+2.80%` | `+39.5` | `0.88` / `0.41` | 纯非基本面换手-机构流融合大盘腿 |
| **`#14`** | **`66769`** | `dislocation_toxicity_covariance` | `intraday, ohlcv` | `+0.027` | `-0.194` | `0.041` | `+0.0280` (`+0.0475`) | `+3.13%` | `+16.6` | `0.81` / `0.29` | 市值中性日内订单流毒性协方差腿 |

#### (B) 各高产路 Top 明星因子（超强净超额 / 高 IR / 近中性 `corr_vol` 标杆，含翻号标注）

| 路号 | `factor_id` | 方向 | 因子名称 | 字段族系 | `corr_vol` | `corr_size` | `2sTO` | `RankIC 5d` (`20d`) | `Top5 5d (net)` | `margin_bps` | `IR` / `Fitness` |
|---|---:|---|---|---|---:|---:|---:|---|---:|---:|---|
| **`#10`** | **`66547`** | `[NEG]` | `block_inventory_price_elasticity` | `bench, cap_val, flow_margin, ohlcv` | `-0.359` | **`+0.142`** | `0.028` | **`+0.0460`** (`+0.0751`) | **`+11.28%`** | **`+94.3`** | **`1.69`** / **`1.20`** |
| **`#10`** | **`66746`** | `[NEG]` | `institutional_inventory_sign_memory` | `cap_val, flow_margin, ohlcv` | **`-0.149`** | `-0.368` | `0.026` | `+0.0284` (`+0.0448`) | **`+8.54%`** | **`+69.2`** | **`1.80`** / **`1.06`** |
| **`#10`** | **`66831`** | `[NEG]` | `block_retail_transfer_persistence` | `cap_val, flow_margin, ohlcv` | `-0.204` | `+0.096` | `0.027` | `+0.0270` (`+0.0405`) | `+6.22%` | `+31.1` | `0.82` / `0.33` |
| **`#11`** | **`66458`** | `[NEG]` | `buyback_execution_block_confirmation` | `cap_val, event, flow_margin, ohlcv` | **`-0.033`** | `-0.662` | `0.077` | `+0.0262` (`+0.0337`) | `+3.19%` | `+17.0` | **`1.49`** / `0.75` |
| **`#11`** | **`66537`** | `[NEG]` | `forecast_loss_entry_asymmetry` | `cap_val, event, ohlcv` | **`-0.096`** | `-0.754` | `0.040` | **`+0.0480`** (`+0.0749`) | `+3.82%` | `+49.4` | `0.94` / `0.58` |
| **`#15`** | **`66565`** | `[NEG]` | `benchmark_stress_bid` | `bench, cap_val, ohlcv` | **`-0.111`** | `-0.257` | `0.024` | `+0.0312` (`+0.0516`) | **`+9.63%`** | **`+83.7`** | **`2.14`** / **`1.33`** |
| **`#15`** | **`66740`** | `[NEG]` | `advancing_volume_concentration` | `cap_val, ohlcv` | **`-0.122`** | `-0.313` | `0.029` | `+0.0303` (`+0.0445`) | **`+8.73%`** | **`+55.4`** | **`1.53`** / `0.85` |
| **`#15`** | **`66836`** | `[NEG]` | `positive_skew_regime_persistence` | `cap_val, intraday` | **`-0.147`** | `-0.182` | `0.042` | `+0.0312` (`+0.0478`) | **`+9.12%`** | `+26.3` | `1.20` / `0.55` |
| **`#15`** | **`66334`** | `[NEG]` | `closing_auction_upside_capture` | `cap_val, intraday` | **`-0.056`** | `-0.225` | `0.144` | `+0.0310` (`+0.0434`) | `+2.33%` | `+7.0` | `1.20` / `0.49` |
| **`#16`** | **`66354`** | `[NEG]` | `block_execution_price_advantage` | `cap_val, flow_margin, ohlcv` | `-0.220` | `-0.081` | `0.041` | `+0.0286` (`+0.0452`) | **`+8.52%`** | `+34.1` | `1.30` / `0.67` |
| **`#16`** | **`66599`** | `[NEG]` | `institutional_flow_concentration_discount` | `cap_val, flow_margin, ohlcv` | **`-0.111`** | `-0.564` | `0.030` | `+0.0279` (`+0.0466`) | `+6.48%` | `+45.3` | `1.00` / `0.52` |

- **对交付 B 第 3 正交腿的客观储备评估**：Wave 1 已产出 `8` 条原生正向大盘标杆（含 `#17` 4 条、`#16` 2 条、`#11` 1 条、`#14` 1 条，外加试点 `F#66300` `corr_size=+0.280, corr_vol=-0.087`）以及 `13` 条近中性 `corr_vol >= -0.15` 强超额因子（如 `F#66565 IR=2.14, Top5=+9.63%, corr_vol=-0.111`、`F#66746 IR=1.80, Top5=+8.54%, corr_vol=-0.149`）。但受上述自动翻号陷阱制约，**同时满足 `corr_vol ∈ [-0.05, +0.10]` 与 `corr_size >= +0.15` 的双达标原生因子目前为 `0` 条**——这正是 Wave 2 必须立刻补齐的核心靶心！

### 1.4 深度根因诊断：自动翻号陷阱与低产路（`#12 / #13 / #14`）解剖

1. **核心机制缺陷 A：线性拼接 `+ w*cs_rank(cap) + w2*cs_rank(vol)` 触发自动翻号反噬**
   - 在 `#10/#11/#13/#14/#15/#16` 中，`gpt-6.3-astra` 在 `660/941` 条候选末端拼接了形如 `add(alpha, add(mul(cs_rank(cap), 0.55), mul(risk, 0.30)))` 的线性倾斜项。
   - 当核心信号在 A 股表现为反转方向（负 `RankIC`）时，QSuite 自动将其封装为 `output = "-(...)"`，导致拼接项反号：`52` 条被翻号 `Accepted` 因子中位 `corr_size = -0.299`（范围 `[-0.754, +0.142]`），而未被翻号的 `8` 条中位 `corr_size = +0.467`（`7/8 >= +0.39`）。
   - **数学破局定理**：线性倾斜项 `alpha + c*vol` 对翻号**符号脆弱**（取反即变 `-c*vol`）；而正交残差项 `alpha - beta_v * vol` 对翻号**严格符号不变**（`corr(-(alpha - beta_v*vol), vol) = -corr(res, vol) ≈ 0`）！
2. **低产路 `#12`（`0/120`）诊断：不是无 Alpha，而是季频过度平滑撞上 `rank_ic_1d >= 0.015` 门槛**
   - `#12` 的 `53` 条入库 `Rejected` 因子呈现**罕见的高质量基本面遗珠群**：`52/53` 为正 IC，单调性中位 **`1.00`**，中位 `IR = +0.78`、最高 `IR = 1.97`（`F#66539 cash_backing_peer_persistence`：`Fitness = 0.88`, `margin_bps = +87.7`, `corr_size = +0.305`, `corr_vol = -0.059`；`F#66484 cash_conversion_floor`：`IR = 1.88`, `Fitness = 0.85`, `corr_size = +0.512`, `corr_vol = -0.098`）！
   - 失败根因：`Arena 4` 准入硬门槛要求 **`rank_ic_1d >= 0.015`**，而 `#12` 遵从 `40–120d` 重度平滑纯慢季报财务字段后，中位 `rank_ic_1d` 仅为 `+0.0084`（`69/69` `arena_rejections` 命中 `weak_rank_ic`）。反观 `#17` 的 `F#66352`（现金质量 × `turnover_rate_f`）与 `#11` 的 `F#66459/66537`（业绩预告 × 量价）均顺利突破 `rank_ic_1d >= 0.015`！
3. **低产路 `#13`（`0/120`）诊断：`116/116` 机械拼接 `cap` + 基本面/日内异号对冲抵消**
   - `#13` 全量 `116/116` 候选强行拼接 `mul(cs_rank(cap), 0.35)`，且将原生正 IC 的基本面项与未校正方向的负 IC 日内项直接相加/相乘，导致合成后 `Top5` 中位 `-2.08%`、`IR` 中位 `+0.04`（仅遗珠 `F#66409 earnings_momentum_smart_skew` 冲至 `ic1=+0.0257, Top5=+7.42%, corr_size=+0.375`，惜败于相关性/分期稳定性）。
4. **低产路 `#14`（`1/120`）诊断：`93/120` 拼接 `cap` + 方向反置的日内流代理**
   - `#14` 入库 `Rejected` 因子中 `37/57` 为负 IC（`ic5_med = -0.0118`, `ir_med = -3.28`, `top5_med = -10.68%`），`62/62` `arena_rejections` 全部命中 `weak_rank_ic + low_portfolio_ir + low_turnover_margin`；唯一过关的 `F#66769` 恰是未拼接 `cap` 且方向正确的原生正向因子。
5. **高 Fitness 相关性去重观察**：在 `#15/#10/#11` 的入库 `Rejected` 因子中存在若干超高分候选（如 `F#66825 IR=1.79, Fitness=1.20, Top5=+8.74%`、`F#66748 IR=1.47, Fitness=1.03, Top5=+9.72%`、`F#66628 Top5=+9.12%`），它们已大幅通过所有数值门槛但触发了 `Arena 4` 跨因子相关性去重门槛——证明 Wave 2 必须主动切分算子机制与字段组合以防模板撞车。

---

## 2. Step 3 — PR #256（P1 + P2）大规模复命中水印零泄露二次审计（`PASS`）

纯元数据运行后快照已落盘至 [`docs/experiments/data/v2_m2_wave1_pr256_audit_snapshot.json`](./data/v2_m2_wave1_pr256_audit_snapshot.json)，经递归检查确认整份 JSON **零 `"eval"` 键**。

### 2.1 三阶段水印精确对账总表（基线 → Stage 2 试点 → Wave 1 960 候选后）

| 统计口径（`--market cn_a`） | 基线 (`06:21:07Z`) | Stage 2 后 (`06:45:52Z`) | Wave 1 后 (`07:25Z`) | 相对基线 `Δ` | 相对 Stage 2 `Δ` | 闭环验证 |
|---|---:|---:|---:|---:|---:|---|
| `--kind expr --max-discovery-end-date 2024-12-31 --exclude-source manual` | **`20,547`** | **`20,554`** | **`21,117`** | **`+570`** | **`+563`** | **`=== 570` 新 `Arena 4` `expr` + `0` 历史复命中 `Accepted`**（**100% 闭合**） |
| `all kinds --max-discovery-end-date 2024-12-31 --exclude-source manual` | `20,547` | `20,554` | **`21,117`** | **`+570`** | **`+563`** | 与 `expr` 完全一致 |
| `--kind expr --exclude-source manual` | **`66,029`** | **`66,036`** | **`66,599`** | **`+570`** | **`+563`** | 与新建 `Arena 4` `expr` 逐条吻合 |
| 全库全来源 `--kind expr` | `66,145` | `66,152` | `66,715` | `+570` | `+563` | `manual` 因子恒定 `116` 条零变动；`max_factor_id_expr: 66,236 → 66,305 → 66,874` |

### 2.2 P1 + P2 铁律逐项断言结果

| 审计编号 | PR #256 核心铁律断言 | 实测值 | 结论 |
|---|---|---|---|
| **P1-1** | 全部新建 `Arena 4` 因子（`id > 66236`）100% 满足 `discovery_end_date == "2024-12-31"` 且 `source == "llm"` | **`570 / 570`（`7` 试点 + `563` Wave 1，ID `66298..66874`）100% 满足** | **PASS** |
| **P1-2** | 全库新增 `id > 66236` 的 `expr` 因子集合与 `Arena 4` 新建集合 100% 逐 ID 一致 | **`570 === 570` 精确集合相等** | **PASS** |
| **P1-3** | 大规模复命中审计：历史旧因子（`id <= 66236`）复命中按 `Accepted` vs `Rejected` 核对全局水印 | 复命中 **`0` 条**（`rehit_acc = 0`, `rehit_rej = 0`），**`0` 例 `> 2024-12-31` 全局水印被 `Rejected` 收紧** | **PASS** |
| **P1-4** | 水印增量精确闭合：`Δ_compliant_expr = post_total - 20547 === N_new + N_rehit_acc` | **`21,117 - 20,547 = +570 === 570 + 0`**（且相对 Stage 2 `21,117 - 20,554 = +563 === 563 + 0`） | **PASS** |
| **P1-5** | `10/10` 个纯 `Arena 1`（`2026-12-04`）元数据哨兵稳守 `2026-12-04`（零 `eval` 读取） | **`10 / 10` 全部 `discovery_end_date == "2026-12-04"` 完好无损** | **PASS** |
| **P1-6** | `Arena 1 / 2 / 3` 计数零异常变动 | `Arena 1: 45,926`、`Arena 2: 20,545`、`Arena 3: 186`（`job_count / accepted / rejected` 全零变动） | **PASS** |
| **P1-7** | 运行后快照 JSON 盲态自检 | 递归扫描整份 `v2_m2_wave1_pr256_audit_snapshot.json` **`0` 个 `"eval"` 键** | **PASS** |
| **P2-1** | `arena_rejections` 原因分布与 `stored_equivalent_expr` / 崩溃异常检查 | 全部 `387` 条（试点 `9` + Wave 1 `378`）**`100%` 为纯净 `quality_failed`**；**`0` 例 `TooComplex`**、**`0` 例 `stored_equivalent_expr` 回绑报错**、**`0` 例解析/运行崩溃** | **PASS** |

- **Wave 1 `378` 条 `arena_rejections` `failure_tags` 分布**：`weak_rank_ic (378)`、`low_portfolio_ir (374)`、`low_fitness (374)`、`unstable_periods (356)`、`low_turnover_margin (324)`、`single_period_concentration (278)`、`poor_monotonicity (277)`、`low_rank_ic_ir (255)`、`low_rank_ic_t_stat (228)`、`low_coverage (2)` —— 全系常规因子质量不达标拒绝，零平台缺陷。

---

## 3. Step 4 — `v2-M2` Wave 2 八路满并发激进提案草案（显式 `--model-id 20`，仅草案严禁提单！）

> **⚠️ 严守红线声明**：以下 Wave 2 八路方案表与 CLI 命令模板**仅供审核批复后一键复制执行，本轮绝对未调用任何 `qsuite llm-mine propose`！** 全部 8 路统一绑定 **`--arena 4`** 与生产 `codex_cli` **`--model-id 20`**，并配置 `--max-candidates 180|200`、`--max-rounds 15`、`--max-total-cost 50.00` 安全上限（按实测 `8` 候选/轮、`~15–20 min` 完单节奏，8 路满并发可实现零停机极速续跑）。

### 3.1 贯穿 Wave 2 全部 8 路的三大硬核提示词升级（整合 Wave 1 归因 + Backlog #3 `dac93b3` 数学靶心）

1. **硬规则 ①｜精准瞄准 Backlog #3 数学靶心 `corr_vol ∈ [-0.05, +0.10]`**：
   - Backlog #3（`dac93b3`）精确方差归一化合路公式已证明：由于低相关（$\rho = 0.20\text{--}0.35$）会显著压缩合路分母标准差，仅靠 `corr_vol = -0.15` 的新因子无法将原始 `-0.4124` 抬进 `-0.30`！Wave 2 全部 8 路必须明确将目标定在**近零或微正波动率 `corr_vol ∈ [-0.05, +0.10]`**（配合 `35%–45%` 权重即可将未去波原始 `corr_vol` 精准抬入 `-0.25 ~ -0.30` 黄金带）。
2. **硬规则 ②｜彻底根治 Wave 1 翻号反噬（严禁线性拼接 `cs_rank(cap/vol)` + 符号不变正交残差 + 原生正向对齐）**：
   - **全部 8 路显式写入硬禁令**：`STRICTLY FORBID bolting linear +w*cs_rank(cap) or +w*cs_rank(vol) terms onto output!`
   - 改用**严格符号不变的波动率正交化**（如 `sub(cs_zscore(alpha), mul(cs_zscore(vol), beta))` 或 `ts_regbeta_if` 残差，无论引擎是否翻号均有 `corr(±res, vol) ≈ 0`），并显式对齐 A 股真实多头正向符号（避免触发 `output = "-(...)"` 翻号），通过资金/流通市值结构分母（`circ_cap`/`amount`）或两融/PEAD/基本面天然大中盘特征实现稳健 `corr_size >= +0.15..+0.30`。
3. **硬规则 ③｜嵌入两大高纯度模板：`F#63398` 日内对称抵消范式 + PEAD 双路突破 `rank_ic_1d >= 0.015`**：
   - **纯日内路（W2-02）**：直接以 Study 24 91 个纯日内因子中唯一通过三维门禁的孤本 **`F#63398`（`cs_rank(ts_mean(log1p(id_vol), 60)) - cs_rank(ts_std(log1p(id_vol), 60))`）** 为母本，显式抵消静态波动率水平、剥离波动率不稳定性（VoV），并正交拓展至 `id_path_efficiency / id_smart_vwap_ratio / id_skew / id_amihud / id_vol_share_last30m`；
   - **PEAD 双路深化（W2-05 & W2-06）**：承接 Study 24 实证 `18.8%` 全场最高三维命中率（原生 `corr_vol = -0.108`、`2019–2020 +2.53%`），将 `evt_forecast_*` / `evt_express_*` 与 `15–40d` 价量/换手/估值重定价交互，彻底打通 Wave 1 `#12` 因过度平滑卡死在 `rank_ic_1d < 0.015` 的瓶颈！

### 3.2 Wave 2 八路满并发提案总表（`v2m2_w2_01..08`，全绑 `--arena 4 --model-id 20`）

| 路号 | 提案 `title` | 定位（加倍押注 / 重构） | `prefer_groups` | 核心正交机制与防重复切分（严防撞车 Wave 1） | 靶心风格与硬禁令 | `max_cand` | `max_r` | `max_TO` | `max_cost` |
|---:|---|---|---|---|---|---:|---:|---:|---:|
| **W2-01** | `v2m2_w2_01_posvol_asym_bench_clean` | **加倍押注 `#15` (`21.7%`) A**：纯日频基准非对称去翻号版 | `ohlcv,benchmark` | 条件半方差比、上行/下行 Beta 偏度、基准相对效率与量价突破（显式对齐 A 股原生反转/延续符号，不用 Wave 1 机械 `cap` 拼接） | `corr_vol ∈ [-0.05, +0.10]`、`corr_size >= +0.15`；**严禁线性 `cap/vol` 拼接、`fin_*`、`id_*`、`ownership`** | `200` | `15` | `0.25` | `$50.00` |
| **W2-02** | `v2m2_w2_02_posvol_id_vov_f63398` | **加倍押注 `#15` + 重构 `#14`**：`F#63398` 反低波日内 VoV 范式 | `intraday,ohlcv` | 以 `F#63398` (`cs_rank(ts_mean(log1p(id_vol),60)) - cs_rank(ts_std(log1p(id_vol),60))`) 为母本，拓展至日内波动率不稳定性、聪明 VWAP 均值-离散度抵消、路径效率稳定性与尾盘参与度二阶矩 | `corr_vol ∈ [-0.05, +0.10]`、`corr_size >= +0.15`；**严禁 `-id_vol` 低波代理、线性 `cap/vol` 拼接、`fin_*`、`ownership`** | `200` | `15` | `0.25` | `$50.00` |
| **W2-03** | `v2m2_w2_03_elg_flow_native_pos` | **加倍押注 `#10` (`15.8%`) A**：大单资金流原生正向无翻号版 | `flow_margin,ohlcv` | 针对 `#10` `19/19` 翻号失真，聚焦特大单/大单净流占比反转、机构-散户分歧吸筹与换手/成交额归一化资金弹性，原生正向对齐 + 符号不变 `vol` 残差 | `corr_vol ∈ [-0.05, +0.10]`、`corr_size >= +0.20`；**严禁线性 `cap/vol` 拼接、`fin_*`、`id_*`、`ownership`** | `200` | `15` | `0.25` | `$50.00` |
| **W2-04** | `v2m2_w2_04_margin_short_liq_struct` | **加倍押注 `#10/#11` B**：纯两融天然大中盘杠杆结构通道 | `flow_margin,cap_valuation` | 专攻天然大中盘两融池（`margin_balance/buy/repay`, `short_balance/sell/repay_volume`）相对 `circ_cap/amount/turnover_rate_f` 的去杠杆弹性、融券异动与融资净买背离 | `corr_vol ∈ [-0.05, +0.10]`、`corr_size >= +0.25`；**严禁线性 `cap/vol` 拼接、`fin_*`、`id_*`、`ownership`** | `180` | `15` | `0.22` | `$50.00` |
| **W2-05** | `v2m2_w2_05_pead_event_price_confirm` | **PEAD 深化 A（重构 `#11` + Backlog #3 `18.8%` 肥矿）** | `event,ohlcv,cap_valuation` | 纯非基本面 PEAD 与治理事件：`evt_forecast_*` / `evt_express_*` / `evt_repurchase` / `evt_holder_num_chg` × **20–40d 价量/换手反应确认**（突破 `rank_ic_1d >= 0.015`） | `corr_vol ∈ [-0.05, +0.10]`、`corr_size >= +0.20`；**严禁线性 `cap/vol` 拼接、`fin_*`、`id_*`、`ownership`** | `180` | `15` | `0.20` | `$50.00` |
| **W2-06** | `v2m2_w2_06_pead_fund_rerating_fast` | **PEAD 深化 B（重构 `#12` 破局 `rank_ic_1d < 0.015`）** | `fundamental,event,cap_valuation,ohlcv` | 释放 `#12` 遗珠（`IR 1.7–2.0 / corr_vol -0.08`）：将单季盈利/现金流/ROE 加速度 + PEAD 预告快报与 **`15–40d` `pe_ttm/pb/ps_ttm/turnover_rate_f` 估值重定价交互**，抬升 `rank_ic_1d >= 0.015` | `corr_vol ∈ [-0.05, +0.10]`、`corr_size >= +0.25`；**严禁线性 `cap/vol` 拼接、`id_*`、`ownership`** | `180` | `15` | `0.18` | `$50.00` |
| **W2-07** | `v2m2_w2_07_val_flow_native_rerating` | **深化 `#16` 原生大盘路径（复刻 `F#66600` / `F#66522`）** | `cap_valuation,flow_margin,ohlcv` | 估值重定价（`pb/pe_ttm/ps_ttm/dv_ttm`）× 机构资金流与低换手流动性弹性；用**符号不变 `vol` 残差**将 `F#66600` 类因子的 `corr_vol` 从 `-0.26` 抬进 `[-0.05, +0.10]` | `corr_vol ∈ [-0.05, +0.10]`、`corr_size >= +0.25`；**严禁线性 `cap/vol` 拼接、`id_*`、`ownership`** | `180` | `15` | `0.20` | `$50.00` |
| **W2-08** | `v2m2_w2_08_slow_bench_quality_v2` | **深化 `#17` 100% 原生大盘慢锚（复刻 `F#66659` / `F#66352`）** | `fundamental,cap_valuation,ohlcv,benchmark` | 延续 `#17` 4/4 原生正向（`corr_size +0.42..+0.61`）优势，融合基准相对胜率/成交熵/现金流效率，**显式叠加正交 `vol` 残差回归**把 `corr_vol` 从 `-0.24` 精准抬入 `[-0.05, +0.10]` | `corr_vol ∈ [-0.05, +0.10]`、`corr_size >= +0.30`、`2sTO <= 0.16`；**严禁线性 `cap/vol` 拼接、`id_*`、`ownership`** | `180` | `15` | `0.16` | `$50.00` |

### 3.3 Wave 2 八路一键复制执行 CLI 命令模板（显式 `--model-id 20`，待审核批复后执行，本轮未提单！）

```bash
# ==============================================================================
# v2-M2 Wave 2 — 8 路满并发激进提案 CLI 模板（全绑 --arena 4 --model-id 20）
# 严禁提前提单！仅供林溪审核 & 主人确认后一键复制提交（codex_cli 8 并发）
# ==============================================================================

# [1/8] W2-01：加倍押注 #15 肥矿 A（纯日频量价×基准非对称，去 cap/vol 拼接防翻号）
qsuite llm-mine propose --arena 4 --model-id 20 \
  --title "v2m2_w2_01_posvol_asym_bench_clean" \
  --topic "Clean positive/neutral-corr_vol asymmetric benchmark-relative momentum and upside-vs-downside convexity without linear cap/vol bolt-ons" \
  --prefer-groups "ohlcv,benchmark" \
  --guidance "Target corr_vol in [-0.05, +0.10], corr_size >= +0.15, two-sided turnover <= 0.25, rank_ic_1d >= 0.015, sector_size neutralized. CRITICAL ANTI-TRAP RULE: STRICTLY FORBID bolting linear +w*cs_rank(cap) or +w*cs_rank(vol) onto output (auto-orientation flips bolted terms into massive negative corr_size and corr_vol). Instead, enforce sign-invariant volatility orthogonalization (sub(cs_zscore(alpha), mul(cs_zscore(vol), beta)) or ts_regbeta_if residuals against 60d return vol) and align algebraic sign to native positive A-share forward returns so output is NOT auto-negated. Use 20d-120d lookbacks on upside vs downside semi-variance ratio, conditional market beta asymmetry, return skew/kurtosis, and benchmark-relative trend efficiency. Strictly exclude fundamental (fin_*), intraday (id_*), flow_margin, and unavailable ownership fields." \
  --max-candidates 200 --max-rounds 15 --max-turnover 0.25 --max-total-cost 50.00 --json

# [2/8] W2-02：加倍押注 #15 + 重构 #14（融入 Backlog #3 F#63398 反低波日内 VoV 黄金范式）
qsuite llm-mine propose --arena 4 --model-id 20 \
  --title "v2m2_w2_02_posvol_id_vov_f63398" \
  --topic "Anti-low-vol intraday microstructure via F#63398 level-minus-dispersion volatility-of-volatility cancellation and smart-VWAP stability" \
  --prefer-groups "intraday,ohlcv" \
  --guidance "Target corr_vol in [-0.05, +0.10], corr_size >= +0.15, two-sided turnover <= 0.25, rank_ic_1d >= 0.015, sector_size neutralized. GOLDEN REFERENCE MECHANISM (F#63398): cs_rank(ts_mean(log1p(id_vol), 60)) - cs_rank(ts_std(log1p(id_vol), 60)) explicitly cancels static volatility level while isolating volatility instability (VoV). Generalize this symmetric level-minus-dispersion and VoV stability architecture across id_vol, id_path_efficiency, id_smart_vwap_ratio, id_smart_q_vwap_ratio, id_skew, id_kurt, id_amihud, and id_vol_share_first30m/last30m over 20d-90d windows. CRITICAL ANTI-TRAP RULE: STRICTLY FORBID negative -id_vol low-vol proxies AND STRICTLY FORBID bolting linear +w*cs_rank(cap) or +w*cs_rank(vol) onto output; apply sign-invariant volatility residualization and align native positive A-share return sign. Strictly exclude fundamental (fin_*) and unavailable ownership fields." \
  --max-candidates 200 --max-rounds 15 --max-turnover 0.25 --max-total-cost 50.00 --json

# [3/8] W2-03：加倍押注 #10 肥矿 A（大单机构资金流原生正向无翻号版）
qsuite llm-mine propose --arena 4 --model-id 20 \
  --title "v2m2_w2_03_elg_flow_native_pos" \
  --topic "Native-positive large-mid cap extra-large/large institutional order-flow absorption, retail-vs-block divergence, and vol-orthogonal flow persistence" \
  --prefer-groups "flow_margin,ohlcv" \
  --guidance "Target corr_vol in [-0.05, +0.10], corr_size >= +0.20, two-sided turnover <= 0.25, rank_ic_1d >= 0.015, sector_size neutralized. CRITICAL ANTI-TRAP RULE: STRICTLY FORBID bolting linear +w*cs_rank(cap) or +w*cs_rank(vol) onto output (Wave 1 #10 had 19/19 factors auto-negated because bolted cap terms flipped to -0.34 corr_size). Align the algebraic sign natively to positive A-share forward returns (e.g., quiet contrarian block accumulation vs overheated retail chase / high-turnover block selling exhaustion) normalized structurally by amount/volume/turnover_rate. Apply sign-invariant cross-sectional or ts_regbeta_if residualization against 60d realized volatility so corr_vol stays inside [-0.05, +0.10]. Use 20d-120d lookbacks on mf_buy_elg_amount, mf_sell_elg_amount, mf_buy_lg_amount, mf_sell_lg_amount, mf_main_net_amount, mf_net_vol. Strictly exclude fundamental (fin_*), intraday (id_*), and unavailable ownership fields." \
  --max-candidates 200 --max-rounds 15 --max-turnover 0.25 --max-total-cost 50.00 --json

# [4/8] W2-04：加倍押注 #10/#11 肥矿 B（纯两融天然大中盘杠杆与流动性结构）
qsuite llm-mine propose --arena 4 --model-id 20 \
  --title "v2m2_w2_04_margin_short_liq_struct" \
  --topic "Natural large-mid cap margin financing/repayment momentum, short-selling leverage elasticity, and float-cap scaled crowding divergence" \
  --prefer-groups "flow_margin,cap_valuation" \
  --guidance "Target corr_vol in [-0.05, +0.10], corr_size >= +0.25, two-sided turnover <= 0.22, rank_ic_1d >= 0.015, sector_size neutralized. Focus specifically on margin-eligible large/mid-cap fields (margin_balance, margin_buy, margin_repay, short_balance, short_volume, short_sell_volume, short_repay_volume) scaled structurally by circ_cap, free_cap, amount, and turnover_rate_f over 20d-120d windows (avoid <=10d noise). CRITICAL ANTI-TRAP RULE: STRICTLY FORBID bolting linear +w*cs_rank(cap) or +w*cs_rank(vol) onto output; use sign-invariant volatility residualization against 60d return vol and orient signs natively so output is not auto-negated. Strictly exclude fundamental (fin_*), intraday (id_*), and unavailable ownership fields." \
  --max-candidates 180 --max-rounds 15 --max-turnover 0.22 --max-total-cost 50.00 --json

# [5/8] W2-05：PEAD 深化 A（非基本面 PEAD 业绩预告/快报 + 治理事件 × 中频价量确认）
qsuite llm-mine propose --arena 4 --model-id 20 \
  --title "v2m2_w2_05_pead_event_price_confirm" \
  --topic "Non-fundamental PEAD earnings forecast/express surprise and buyback/holder-concentration catalysts confirmed by 20d-40d price-volume drift" \
  --prefer-groups "event,ohlcv,cap_valuation" \
  --guidance "Target corr_vol in [-0.05, +0.10], corr_size >= +0.20, two-sided turnover <= 0.20, rank_ic_1d >= 0.015, sector_size neutralized. Combine evt_forecast_pchg, evt_forecast_net_profit, evt_forecast_is_loss, evt_express_revenue, evt_express_net_profit, evt_express_roe, evt_repurchase_amount_90d, evt_holder_num_chg, evt_holder_net_ratio_60d, evt_float_ratio_90d with 20d-40d price/volume/turnover_rate_f/circ_cap reaction confirmation (do NOT over-smooth sparse events over 120d without price confirmation, which suppresses rank_ic_1d below 0.015). CRITICAL ANTI-TRAP RULE: STRICTLY FORBID bolting linear +w*cs_rank(cap) or +w*cs_rank(vol) onto output; apply sign-invariant volatility residualization and keep native positive return orientation. Strictly exclude fundamental (fin_*), intraday (id_*), and unavailable ownership fields." \
  --max-candidates 180 --max-rounds 15 --max-turnover 0.20 --max-total-cost 50.00 --json

# [6/8] W2-06：PEAD 深化 B（重构 #12：PEAD × 基本面现金/ROE 加速度 × 中频估值重定价突破 rank_ic_1d）
qsuite llm-mine propose --arena 4 --model-id 20 \
  --title "v2m2_w2_06_pead_fund_rerating_fast" \
  --topic "Core-asset PEAD and quarterly earnings/cashflow acceleration coupled with 15d-40d valuation and turnover re-rating to clear rank_ic_1d" \
  --prefer-groups "fundamental,event,cap_valuation,ohlcv" \
  --guidance "Target corr_vol in [-0.05, +0.10], corr_size >= +0.25, two-sided turnover <= 0.18, rank_ic_1d >= 0.015, sector_size neutralized. DIAGNOSIS FROM WAVE 1 #12: pure slow quarterly fundamental factors had IR up to 1.97 and corr_vol ~ -0.08 but failed rank_ic_1d < 0.015 due to heavy 40d-120d smoothing. FIX: pair quarterly profitability/cashflow acceleration (fin_ocf_ttm, fin_ocf_sq, fin_net_profit_sq, fin_net_profit_yoy, fin_roe_dt, fin_gross_margin, fin_profit_dedt_ttm) and PEAD (evt_forecast_*, evt_express_*) with responsive 15d-40d valuation/price/turnover re-rating (pe_ttm, pb, ps_ttm, turnover_rate_f, close/vwap drift) to lift rank_ic_1d >= 0.015 while preserving native positive large-cap orientation and near-zero/positive corr_vol via sign-invariant vol residualization. STRICTLY FORBID bolting linear +w*cs_rank(cap) onto output, intraday (id_*), and unavailable ownership fields." \
  --max-candidates 180 --max-rounds 15 --max-turnover 0.18 --max-total-cost 50.00 --json

# [7/8] W2-07：深化 #16 原生大盘路径（估值重定价 × 机构资金流 × 符号不变波动率残差）
qsuite llm-mine propose --arena 4 --model-id 20 \
  --title "v2m2_w2_07_val_flow_native_rerating" \
  --topic "Native-positive valuation re-rating (PB/PE/PS/dividend yield) fused with institutional flow velocity and vol-orthogonal liquidity elasticity" \
  --prefer-groups "cap_valuation,flow_margin,ohlcv" \
  --guidance "Target corr_vol in [-0.05, +0.10], corr_size >= +0.25, two-sided turnover <= 0.20, rank_ic_1d >= 0.015, sector_size neutralized. Build on Wave 1 #16 native-positive winners (like book_profitability_rerating_reserve and ordinary_turnover_execution_fusion), combining valuation multiples (pb, pe_ttm, ps_ttm, dv_ttm, dv_ratio) with institutional flow absorption (mf_buy_elg/lg, mf_main_net_amount) and turnover_rate_f regime shifts over 20d-80d windows. CRITICAL ANTI-TRAP RULE: STRICTLY FORBID bolting linear +w*cs_rank(cap) or +w*cs_rank(vol) onto output; explicitly residualize against 60d return volatility (sign-invariant) to lift corr_vol from -0.26 into [-0.05, +0.10] while keeping native positive orientation. Strictly exclude intraday (id_*) and unavailable ownership fields." \
  --max-candidates 180 --max-rounds 15 --max-turnover 0.20 --max-total-cost 50.00 --json

# [8/8] W2-08：深化 #17 100% 原生正向大盘慢锚（基准相对质量动量 + 波动率残差提纯）
qsuite llm-mine propose --arena 4 --model-id 20 \
  --title "v2m2_w2_08_slow_bench_quality_v2" \
  --topic "Ultra-low-turnover native-positive large-cap anchor: benchmark-relative win persistence, cashflow quality, and vol-orthogonal slow compounding" \
  --prefer-groups "fundamental,cap_valuation,ohlcv,benchmark" \
  --guidance "Target corr_vol in [-0.05, +0.10], corr_size >= +0.30, two-sided turnover <= 0.16, rank_autocorr_1d >= 0.90, rank_ic_1d >= 0.015, sector_size neutralized. Wave 1 #17 achieved 4/4 native-positive large-cap factors (corr_size +0.42 to +0.61) such as industry_adjusted_win_persistence and quiet_turnover_cash_quality, but corr_vol averaged -0.24. Upgrade this slow-compounding architecture by adding explicit sign-invariant cross-sectional volatility residualization (sub(cs_zscore(alpha), mul(cs_zscore(vol60), beta))) to lift corr_vol into [-0.05, +0.10] while combining benchmark-relative return/amount persistence (bench_close, bench_amount) with cashflow/operating efficiency (fin_ocf_ttm, fin_revenue_ttm, fin_total_assets, turnover_rate_f) over 30d-100d windows. STRICTLY FORBID bolting linear +w*cs_rank(cap) onto output, intraday (id_*), and unavailable ownership fields." \
  --max-candidates 180 --max-rounds 15 --max-turnover 0.16 --max-total-cost 50.00 --json
```

---

## 4. 一键只读复验命令

```bash
uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
  ruff check --no-cache scripts/audit_v2_m2_wave1.py

uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
  python scripts/audit_v2_m2_wave1.py \
  --prerun-snapshot docs/experiments/data/wave2b_pr256_prerun_snapshot.json \
  --stage2-snapshot docs/experiments/data/wave2b_pr256_postrun_snapshot.json \
  --write-snapshot docs/experiments/data/v2_m2_wave1_pr256_audit_snapshot.json \
  --out scratch/v2_m2_wave1_audit_result.json
```
