# Offline-13：CSI 800（`Arena 5`）`1,235` 因子只读 AST / `5d-vs-1d` 门槛标定与 `Wave 2` 8 路定向蓝图

- **交付日期**：2026-12-27
- **分支与工作区**：`yizhenfei/alpha-v2-m1-m2-audit`（独立离线备轨，**零触碰** `alpha-wave2b-stage1` 及在途 `Item 320 / Arena 5 Parent C 326`）
- **零 `qworker` 算力与盲态隔离合规确认**：
  - **Pre-Fetch & Post-Fetch `Study 24` 水位校验**：开工前与完工后均为 `current_segment_seq = 1`、`seg2_unlocked_at = null`（**`Seg2 LOCKED`**，`total_factor_count = 1,400`, `evaluated_expr_count = 1,258`, `active_task_counts = {"factor_set": 1}`）。
  - **严格只读 CLI 边界**：仅调用 `version`、`capabilities`、`study show 24`、`mining-arena show 5`、分页 `factor list --arena 5`、分页 `mining-arena rejections 5`、`llm-mine show 60..67`；**零调用 `qsuite factor show`**，**零 `qworker` 计算调用**（无 `eval / factor-set / combine / export-scores / corr / llm-mine propose / gp / attach / seed / holdout-eval`），**零 `Arena 1` 污染**（`1,235/1,235` 全员 `arena_ids = [5]`、`discovery_end_date = "2024-12-31"`、`universe = "000906.SH"`、`fee_bps = 15.0`）。
  - **零 `"eval"` / `"evals"` 键污染**：原始 API 快照与汇总 JSON 仅落盘于未跟踪 `scratch/`（`scratch/arena5_wave1_raw_dump.json`、`scratch/arena5_wave1_forensics_summary.json`）；本文档不含任何原始评估 JSON dump。
- **全量样本闭环**：`proposals 60..67`（`job 3448..3455`）共生成 **`1,580`** 候选 = **`1,235`** 入库评测因子（**`4` `Accepted` + `1,231` `Rejected`**，`id 70824..72065`）+ **`277`** 条 `arena_rejections`（`270` `quality_failed` + `7` `too_correlated`）+ **`68`** 条预过滤。
- **可复现资产**：
  - 法医标定脚本：[`scripts/forensics_csi800_arena5_wave1.py`](../../scripts/forensics_csi800_arena5_wave1.py)
  - 离线确定性回归单测：[`tests/test_csi800_wave1_forensics.py`](../../tests/test_csi800_wave1_forensics.py)

---

## 0. 执行摘要（4 条核心实证结论）

1. **`1d` 门禁在 CSI 800 造成严重错杀（`99.68%` 淘汰率）**：全量 `1,235` 条因子中有 **`104` 条** 达成 `IR >= 0.80`（`98` 条同时达成 `IR >= 0.80 & Fitness >= 0.30 & monotonicity >= 0.60`），但 **`90/104`（`86.5%`）死于 `rank_ic_1d < 0.015`**，仅 `14` 条过线且其中 `10` 条为高相关克隆去重（`6` 条撞 `#71189`、`4` 条撞 `#70931`），最终仅 `4` 条 `Accepted`。相反，通过 `rank_ic_1d >= 0.015` 的 `537` 条因子中，有 **`523/537`（`97.4%`）死于 `IR < 0.80`**。
2. **CSI 800 换手费用悬崖比全市场 `Arena 4` 提前整整 `2×`（`0.10 -> 0.05`）**：在全市场 `Arena 4`（`4,452` 条）中，`[0.06, 0.08)` 与 `[0.08, 0.10)` 仍保持 `17.49%` 与 `10.79%` 的 `IR >= 0.80` 产出率，直到 `>= 0.10` 才跌至 `1.73%`；而在 **`000906.SH`（CSI 800）** 上，`[0.02, 0.03)` 达峰（`20.23%` `IR >= 0.80`、`+2.39%` 中位 `Top5_5d`、`+34.4` 中位 `margin_bps`），`[0.04, 0.05)` 降至 `6.16%`，**`[0.05, 0.06)` 瞬间崩塌至 `0.59%`（`1/170`、`neg-IR = 40.0%`、中位 `Top5_5d = -0.38%`）**，`[0.06, 0.25]` 合计 `406` 条仅 `1` 条 `IR >= 0.80`（`0.25%`）且 **`0` 条满足 `5d + 标准质量门`**。Wave 1 提示词沿用全市场经验（`target 2sTO [0.035, 0.085]`），将 **`46.6%`（`576/1,235`）** 的算力推过 `0.05` 悬崖。
3. **冻结 `arena_id = 6 (CSI 800 5d)` 唯一推荐参数包：`0.009 / 0.22 / 15.0 / 0.10 / 0.80`**：
   - 在 `000906.SH` 上直接基准测试全市场 `b9279fc`（`0.009 / 0.22 / 15.0 / 0.25 / 0.80`），已实现 **`100.0%`（`410/410`）`neg-IR` 拦截率**、`G2 (Top5_5d >= +5.0%) = 12/12 (100.0%)`、`G1 (Top5_5d >= +4.0%) = 19/20 (95.0%)`、`G7 (IR >= 0.80 & Fit >= 0.30 & mono >= 0.60) = 95/98 (96.9%)`（去重前产能从 `4` 跃升 **`23.8×`** 至 `95`：`Parent A = 67, Parent B = 23, Parent C = 5`）。
   - `margin_bps` 在 `neg-IR` 与真宝石之间存在巨大护城河：`neg-IR`（`n=410`）最大 `margin_bps` 仅 **`+0.205 bps`**（`IR < 0.20` 的 `608` 条最大亦仅 `+11.046 bps`，`0/608 >= 15.0`），而 `G7 / G1 / G2` 下限分别为 `+16.31 / +18.61 / +28.81 bps`。
   - **唯一推荐改动**是将 `max_two_sided_turnover` 由 `0.25` 精确 `2×` 收紧至 **`0.10`**（镜像 `0.10 -> 0.05` 悬崖并保留 `2×` 缓冲），保持 `min_rank_ic_5d = 0.009`、`min_rank_ic_ir_5d = 0.22`、`min_margin_bps = 15.0`、`min_rank_autocorr_1d = 0.80` 不变（防止单波过拟合，同时拦截全部 `5` 条 `ac1d = 0.2343` 稀疏日掩码伪高 `margin_bps` 陷阱）。
4. **三大正交腿（`0` 混合污染）分化显著，资金流在 `2sTO < 0.04` 存在 `33×` 反转蓝海**：
   - **Parent A（`fundamental`, `440`）** 产出最多高 IR 底座（`70/440 = 15.91%` `IR >= 0.80`，`0` 翻号、`0` 去重撞车，高 IR 中位 `corr_vol = -0.055`, `corr_liq = +0.041`, `Calmar = 0.564`），但多头锐度偏温和（`Top5_5d` 中位 `+1.20%`）。
   - **Parent B（`flow_margin/event/benchmark`, `469`）** 垄断了绝大部分头部超额宝石（**`G1 = 16/20 (80.0%)`、`G2 = 11/12 (91.7%)`**），高 IR 中位 `Top5_5d = +4.93%`、`Top10_20d = +4.75%`；其中资金流因子在 **`2sTO < 0.04`** 时 `IR >= 0.80` 率高达 **`18.75%`（`6/32`，中位 `IR = +0.623`、`Top5_5d = +3.05%`、`neg-IR = 3.12%`）**，而在 `2sTO >= 0.06` 崩至 **`0.56%`（`1/178`）**！
   - **Parent C（`intraday`, `326`）** 受 `id_down_vol_share`（`0/173` 高 IR、引发 `4/5 = 80%` 自动翻号）与 `#70931` 克隆墙（`80.0%` 去重撞车率）拖累，且高 IR 样本中位 `corr_vol = -0.353`，亟需切换至 `id_ret_last30m / id_ret_first30m / id_corr_ret_vol` 与 `id_smart_q_vwap_ratio` 正交结构。

---

## 1. Module A：CSI 800（`000906.SH`）`5d-vs-1d` 门禁实证标定与 `arena_id = 6` 冻结包

### 1.1 `1,235` 因子 `1d` 失败漏斗与 `277` 条 `arena_rejections` 拆解

| 门禁检查项（`Arena 5` 现行 `1d` 口径） | 全量命中 (`n=1,235`) | 占比 | `Rejected` 命中 (`n=1,231`) | 占比 | 关键诊断 |
|---|---:|---:|---:|---:|---|
| **`ir < 0.80`** | `1,131` | `91.58%` | `1,131` | `91.88%` | 第一大杀手（追 `1d` IC 拉高换手过 `0.05` 悬崖） |
| **`fitness < 0.30`** | `1,016` | `82.27%` | `1,016` | `82.53%` | 与 `IR < 0.80` 高度共线 |
| **`margin_bps < 15.0`** | `810` | `65.59%` | `810` | `65.80%` | 有效挡住全部 `neg-IR` 噪音 |
| **`rank_ic_1d < 0.015`**（`|ic1| < 0.015` 相同） | `698` | `56.52%` | `698` | `56.70%` | **直接斩杀 `90/104` 高 IR 因子**（`84` 条仅死于此项） |
| **`ir < 0`（`neg-IR`）** | `410` | `33.20%` | `410` | `33.31%` | 高度集中在 `2sTO >= 0.05` |
| `monotonicity < 0.70` / `< 0.60` | `351` / `221` | `28.42%` / `17.89%` | `351` / `221` | `28.51%` / `17.95%` | 适度约束 |
| `rank_ic_1d < 0` | `25` | `2.02%` | `25` | `2.03%` | 绝大多数为原生正向信号 |
| `status_note` 相关去重（`dup of #71189 / #70931`） | `10` | `0.81%` | `10` | `0.81%` | 全部发生在过线 `ic1 & IR` 的 `14` 条之中（**`71.4%` 撞车**） |
| `rank_autocorr_1d < 0.80` | `6` | `0.49%` | `6` | `0.49%` | 全部为 `bench_close < bench_open` 稀疏条件掩码（`ac1d ≈ 0.234`） |
| `auto_flip`（`output = -(...)`） | `5` | `0.40%` | `5` | `0.41%` | 较早期全市场波次大幅压低，`4/5` 集中于 `id_down_vol_share` |
| `coverage < 0.50` | `1` | `0.08%` | `1` | `0.08%` | 极少触发 |
| `two_sided_turnover > 0.25` | `0` | `0.00%` | `0` | `0.00%` | 提案 `max_turnover <= 0.16` 已前置截断 |

- **双向错位铁证**：
  - 在 `IR >= 0.80` 的 **`104` 条** 优质因子中：`104/104` 过 `2sTO <= 0.25`、`103/104` 过 `margin_bps >= 15.0`、`99/104` 过 `ac1d >= 0.80`、`98/104` 过 `fitness >= 0.30`、`103/104` 过 `rank_ic_5d >= 0.009`、`102/104` 过 `rank_ic_ir_5d >= 0.22`；但 **仅 `14/104 (13.5%)` 过 `rank_ic_1d >= 0.015`**，其中 `10` 条因克隆去重被拒（`84` 条仅因 `rank_ic_1d < 0.015` 单项落选）。
  - 在 `rank_ic_1d >= 0.015` 的 **`537` 条** 因子中：**`523/537`（`97.39%`）死于 `IR < 0.80`**，说明在 CSI 800 强迫模型追逐 `1d` IC 只会把策略推向高换手负收益区。
- **`277` 条 `arena_rejections` 分布**：`270` 条 `quality_failed`（主要失败标签：`weak_rank_ic = 270`、`low_portfolio_ir = 270`、`low_fitness = 270`、`low_turnover_margin = 267`、`unstable_periods = 262`、`poor_monotonicity = 250`、`single_period_concentration = 236`、`low_rank_ic_ir = 166`、`low_rank_ic_t_stat = 149`、`low_rank_autocorr = 9`、`high_turnover = 1`）+ **`7` 条 `too_correlated`**（`5` 条撞 `#70931`、`2` 条撞 `#71189`）。

### 1.2 `margin_bps` 隔离护城河与客观 CSI 800 `5d` 宝石定义

> **数据口径说明**：只读 `factor list --arena 5` 中 `1,235/1,235` 条 `ts_metrics_json` 均为 `null`（详见第 5 节摩擦日志），因此无法在零 `qworker` 约束下读取分年度 `2022` 超额；本节以全区间 `Calmar >= 0.50` / `max_drawdown` 作为回撤韧性客观代理（`G3`）。

#### (A) 按 `IR` 分层的 `margin_bps` 与 `5d` 分布

| `IR` 分层 | `N` | `margin_bps` min / p50 / p95 / max | `mbps > 0` 数 | `rank_ic_5d` p10 / p50 / max | `rank_ic_ir_5d` p10 / p50 / max | `2sTO` p50 / p90 | `Top5_5d` p50 |
|---|---:|---|---:|---|---|---|---:|
| **`neg-IR` (`IR < 0`)** | `410` | `-52.249` / `-6.497` / `-0.361` / **`+0.205`** | `4` | `0.0107` / `0.0176` / `0.0493` | `0.151` / `0.268` / `0.464` | `0.0723` / `0.1048` | `-2.15%` |
| `mid-IR` (`[0, 0.80)`) | `721` | `+0.101` / `+12.832` / `+47.933` / `+50.935` | `721` | `0.0133` / `0.0240` / `0.0462` | `0.231` / `0.348` / `0.486` | `0.0382` / `0.0686` | `+1.21%` |
| `hi-IR` (`IR >= 0.80`) | `104` | `+9.457` / `+36.418` / `+60.407` / `+91.646` | `104` | `0.0104` / `0.0166` / `0.0335` | `0.244` / `0.338` / `0.476` | `0.0264` / `0.0398` | `+1.74%` |

累积上界检验：**`IR < 0.00`（`n=410`）最大 `margin_bps = +0.205`；甚至 `IR < 0.20`（`n=608`）最大亦仅 `+11.046`（`0/608 >= 15.0`）**；`IR < 0.40`（`n=775`）仍有 `25` 条 `>= 15.0`、`13` 条 `>= 18.0`；`IR < 0.50`（`n=842`）有 `58` 条 `>= 15.0`、`38` 条 `>= 18.0`、`21` 条 `>= 20.0`。

#### (B) 客观 CSI 800 `5d` 宝石层级画像

| 宝石层级 | 定义口径 | `N` | `ic5` min / p10 / p50 | `icir5` min / p10 / p50 | `margin_bps` min / p10 / p50 | 最大 `2sTO` | 最小 `ac1d` |
|---|---|---:|---|---|---|---:|---:|
| **`G1`** | `IR >= 0.80 & Top5_5d >= +4.0% & \|cvol\| <= 0.28` | `20` | `0.0081` / `0.0184` / `0.0260` | `0.223` / `0.335` / `0.406` | `18.61` / `22.94` / `35.87` | `0.0517` | `0.9985` |
| **`G2`** | `IR >= 0.80 & Top5_5d >= +5.0% & \|cvol\| <= 0.28` | `12` | `0.0184` / `0.0233` / `0.0252` | `0.335` / `0.349` / `0.406` | `28.81` / `32.07` / `37.27` | `0.0430` | `0.9989` |
| **`G3`** | `G1 & Calmar >= 0.50`（回撤韧性代理） | `13` | `0.0081` / `0.0184` / `0.0247` | `0.223` / `0.335` / `0.407` | `28.81` / `32.07` / `35.19` | `0.0430` | `0.9989` |
| **`G7`** | `IR >= 0.80 & Fit >= 0.30 & mono >= 0.60` | `98` | `0.0081` / `0.0112` / `0.0167` | `0.208` / `0.247` / `0.341` | `16.31` / `24.53` / `36.19` | `0.0517` | `0.9985` |

### 1.3 `b9279fc` 基准与 5D 参数网格扫描 / 平台稳定性

在 `960` 格粗糙 5D 网格（`ic5 ∈ [0.008..0.015] × icir5 ∈ [0.20..0.30] × mbps ∈ [10..20] × max_2sTO ∈ [0.08..0.25] × ac1d ∈ [0.80..0.90]`）上，全部 **`960/960` 格实现 `0` 例 `neg-IR` 漏网（`100.0%` 拦截）**。下表对比核心候选包与 1-step 邻域平台稳定性：

| 候选参数包 | `ic5 / icir5 / mbps / maxTO / ac1d` | `5d`-only 通过 (`IR<0.5`) | `+标准质量门` (`A / B / C`) | `neg-IR` 拦截 | `G1` (`20`) | `G2` (`12`) | `G3` (`13`) | `G7` (`98`) | 1-step 邻域平台 (`max_neg`, `G1`, `G7`) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| **`b9279fc_allstock`** | `0.009 / 0.22 / 15.0 / 0.25 / 0.80` | `404` (`52`) | **`95`** (`67 / 23 / 5`) | **`100.0%`** | `19/20` | `12/12` | `12/13` | `95/98` | `0`, `[19,20]`, `[84,97]` |
| **`arena6_recommended` ★** | **`0.009 / 0.22 / 15.0 / 0.10 / 0.80`** | **`404` (`52`)** | **`95`** (`67 / 23 / 5`) | **`100.0%`** | **`19/20`** | **`12/12`** | **`12/13`** | **`95/98`** | **`0`, `[19,20]`, `[84,97]`** |
| `csi800_to08_ac80` | `0.009 / 0.22 / 15.0 / 0.08 / 0.80` | `404` (`52`) | `95` (`67 / 23 / 5`) | `100.0%` | `19/20` | `12/12` | `12/13` | `95/98` | `0`, `[19,20]`, `[84,97]` |
| `csi800_ic08_m15_to08_ac85` | `0.008 / 0.22 / 15.0 / 0.08 / 0.85` | `406` (`52`) | `96` (`68 / 23 / 5`) | `100.0%` | **`20/20`** | `12/12` | **`13/13`** | **`96/98`** | `0`, `[19,20]`, `[84,98]` |
| `csi800_ic09_m18_to10_ac85` | `0.009 / 0.22 / 18.0 / 0.10 / 0.85` | `354` (`34`) | `92` (`64 / 23 / 5`) | `100.0%` | `19/20` | `12/12` | `12/13` | `92/98` | `0`, `[18,20]`, `[81,95]` |
| `csi800_ic08_m18_to08_ac85` | `0.008 / 0.22 / 18.0 / 0.08 / 0.85` | `356` (`34`) | `93` (`65 / 23 / 5`) | `100.0%` | `20/20` | `12/12` | `13/13` | `93/98` | `0`, `[19,20]`, `[81,96]` |
| `csi800_ic10_m18_to08_ac85` | `0.010 / 0.22 / 18.0 / 0.08 / 0.85` | `350` (`34`) | `90` (`62 / 23 / 5`) | `100.0%` | `19/20` | `12/12` | `12/13` | `90/98` | `0`, `[18,19]`, `[75,93]` |
| `csi800_ic12_icir25_m18_to08_ac90` | `0.012 / 0.25 / 18.0 / 0.08 / 0.90` | `322` (`33`) | `71` (`43 / 23 / 5`) | `100.0%` | `19/20` | `12/12` | `12/13` | `71/98` | `0`, `[18,19]`, `[65,80]` |
| `csi800_ic15_icir30_m20_to10_ac90` | `0.015 / 0.30 / 20.0 / 0.10 / 0.90` | `242` (`12`) | `55` (`28 / 23 / 4`) | `100.0%` | `18/20` | `12/12` | `12/13` | `55/98` | `0`, `[18,19]`, `[50,60]` |
| `csi800_ic18_icir35_m20_to08_ac95` | `0.018 / 0.35 / 20.0 / 0.08 / 0.95` | `199` (`4`) | `33` (`10 / 19 / 4`) | `100.0%` | `15/20` | `10/12` | `11/13` | `33/98` | `0`, `[15,18]`, `[32,41]` |

注：`b9279fc` 通过的 `404` 条 `5d`-only 因子中，最大 `2sTO = 0.0528`（`>0.04`: `59` 条，`>0.05`: `4` 条，`>0.06`: **`0` 条**），最小 `ac1d = 0.9983`。`arena6_recommended` 唯一未命中的 `G1` 宝石为 `F#71493`（`release_supplier_independent_turnover`, `IR=1.312, Top5_5d=+4.28%, cvol=-0.009, cliq=+0.092, ic5=0.0081`）。

### 1.4 唯一冻结推荐：`arena_id = 6 (CSI 800 5d)` 参数包与设计依据

- **冻结参数包（叠加靶场标准质量门 `IR >= 0.80, Fitness >= 0.30, monotonicity >= 0.60, coverage >= 0.50`）**：
  - `min_rank_ic_5d = 0.009`
  - `min_rank_ic_ir_5d = 0.22`
  - `min_margin_bps = 15.0`
  - `max_two_sided_turnover = 0.10`
  - `min_rank_autocorr_1d = 0.80`
- **关键取舍设计依据（Design Rationale）**：
  1. **为何保留 `0.009 / 0.22 / 15.0 / 0.80` 与 `b9279fc` 对齐，而不单波微调到 `0.008` 或 `18.0 bps`？** `0.008` 虽可多挽回 1 枚 `F#71493`（`G1 19 -> 20`），但基于单波 1 条边界样本下调跨市场统一阈值存在过拟合风险；`18.0 bps` 虽把 `IR < 0.50` 从 `52` 压至 `34`（`-34.6%`），但在靶场配合 `IR >= 0.80` 后会误伤 `3` 条合法 `G7` 因子（含 `F#71720` `IR=0.920, Top5_5d=+3.93%`、`F#72065` `IR=0.894`、`F#71767` `IR=0.86`）。维持 `15.0 bps` 已比 `neg-IR` 最大值 `+0.205 bps` 高出 **`+14.8 bps`** 的安全护城河，且 `min_ac1d = 0.80` 已干净拦截全部 `5` 条 `ac1d = 0.2343` 稀疏日掩码陷阱（`F#71956, 71641, 71384, 71172, 70998`）。
  2. **为何唯独将 `max_two_sided_turnover` 从 `0.25` 收紧至 `0.10`？** 它精确镜像 CSI 800 费用悬崖从全市场 `0.10` 提前至 `0.05` 的 `2×` 物理偏移：既保留 `0.05..0.10` 的 `2×` 合法探索缓冲，又硬阻断 `>= 0.10` 的 `94.8%` `neg-IR` 荒漠。
  3. **平台稳健性**：`9` 个 1-step 邻域扰动点全部保持 `0` 例 `neg-IR` 漏网，`G2` 恒定 `12/12`，`G1 ∈ [19, 20]`，`G7 ∈ [84, 97]`。
- **未来 `PR #271` 上线后拟建命令（⚠️ 仅作文档备案，严禁在 `PR #271` 部署前执行）**：

```text
# DO NOT EXECUTE UNTIL PR #271 DEPLOYS (adds 5d-gate flags)
qsuite mining-arena create \
  --name cn_a_csi800_5d_sector_size_2018_2024 \
  --market cn_a --universe 000906.SH --benchmark H00300.CSI \
  --neutralize sector_size --exec-price open --bar-interval 1d \
  --fee-bps 15.0 --min-list-days 60 \
  --start-date 2018-01-02 --end-date 2024-12-31 \
  --min-margin-bps 15.0 --max-turnover 0.10 --min-rank-autocorr 0.80 \
  # + PR #271 5d gate flags: min_rank_ic_5d=0.009, min_rank_ic_ir_5d=0.22
```

---

## 2. Module B：CSI 800 换手悬崖、三腿分化、AST 法医与 `Arena 4` 对照

### 2.1 `2sTO` 粗/细双分辨率曲线：悬崖提前 `2×` 至 `0.05`

#### (A) CSI 800 粗分箱（`Arena 5`, `n=1,235`）

| `2sTO` 分箱 | `N`（占比） | `Acc` | `ic1 >= 0.015` | `IR >= 0.80`（占比） | `neg-IR` 占比 | `P(ic1\|IR)` | `Arena 6` `5d+std` 产出 | `G1` | 中位 `IR` | 中位 `mbps` | 中位 `Top5_5d` | 中位 `cvol` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `[0.00, 0.02)` | `43` (`3.48%`) | `0` | `0.00%` | `14` (**`32.56%`**) | `4.65%` | `0.00%` | `9` (`20.93%`) | `0` | `+0.560` | `+38.5` | `+0.18%` | `-0.097` |
| **`[0.02, 0.04)`** | **`470` (`38.06%`)** | **`4`** | `50.21%` | **`79` (`16.81%`)** | `6.60%` | `15.19%` | **`76` (`16.17%`)** | **`16`** | **`+0.602`** | **`+24.4`** | **`+1.72%`** | `-0.243` |
| `[0.04, 0.06)` | `316` (`25.59%`) | `0` | `44.62%` | `10` (`3.16%`) | `30.70%` | `20.00%` | `10` (`3.16%`) | `4` | `+0.164` | `+4.0` | `+0.07%` | `-0.217` |
| `[0.06, 0.08)` | `227` (`18.38%`) | `0` | `51.98%` | `1` (`0.44%`) | `57.71%` | `0.00%` | **`0` (`0.00%`)** | `0` | `-0.099` | `-1.5` | `-0.71%` | `-0.330` |
| `[0.08, 0.10)` | `121` (`9.80%`) | `0` | `28.10%` | `0` (`0.00%`) | `77.69%` | — | `0` (`0.00%`) | `0` | `-0.404` | `-5.5` | `-1.53%` | `-0.175` |
| `[0.10, 0.15)` | `54` (`4.37%`) | `0` | `12.96%` | `0` (`0.00%`) | `94.44%` | — | `0` (`0.00%`) | `0` | `-0.939` | `-10.1` | `-4.17%` | `-0.123` |
| `[0.15, 0.25]` | `4` (`0.32%`) | `0` | `25.00%` | `0` (`0.00%`) | `100.00%` | — | `0` (`0.00%`) | `0` | `-1.596` | `-14.6` | `-6.22%` | `-0.148` |

#### (B) `0.01` 细粒度定位 `0.05` 悬崖 & 资金流条件反转

| `0.01` 细箱 | `N` | `IR >= 0.80`（占比） | `neg-IR` 占比 | 中位 `IR` | 中位 `mbps` | 中位 `ic1` | 中位 `ic5` | 中位 `Top5_5d` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `[0.00, 0.01)` | `5` | `5` (`100.00%`) | `0.00%` | `+0.822` | `+88.0` | `0.0061` | `0.0100` | `+0.71%` |
| `[0.01, 0.02)` | `38` | `9` (`23.68%`) | `5.26%` | `+0.541` | `+35.8` | `0.0074` | `0.0134` | `+0.03%` |
| **`[0.02, 0.03)`** | **`257`** | **`52` (`20.23%`)** | **`3.50%`** | **`+0.754`** | **`+34.4`** | `0.0168` | `0.0254` | **`+2.39%`** |
| `[0.03, 0.04)` | `213` | `27` (`12.68%`) | `10.33%` | `+0.423` | `+15.6` | `0.0144` | `0.0225` | `+1.14%` |
| `[0.04, 0.05)` | `146` | `9` (`6.16%`) | `19.86%` | `+0.429` | `+11.7` | `0.0139` | `0.0230` | `+1.11%` |
| **`[0.05, 0.06)`** | **`170`** | **`1` (`0.59%`)** | **`40.00%`** | **`+0.079`** | **`+1.9`** | `0.0154` | `0.0234` | **`-0.38%`** |
| `[0.06, 0.07)` | `115` | `0` (`0.00%`) | `51.30%` | `-0.017` | `-0.2` | `0.0142` | `0.0220` | `-0.73%` |
| `[0.07, 0.08)` | `112` | `1` (`0.89%`) | `64.29%` | `-0.146` | `-2.6` | `0.0183` | `0.0289` | `-0.65%` |
| `[0.08, 0.09)` | `75` | `0` (`0.00%`) | `73.33%` | `-0.259` | `-3.6` | `0.0124` | `0.0202` | `-1.20%` |
| `[0.09, 0.10)` | `46` | `0` (`0.00%`) | `84.78%` | `-0.538` | `-7.2` | `0.0102` | `0.0170` | `-2.95%` |
| `[0.10, 0.11)` | `27` | `0` (`0.00%`) | `92.59%` | `-0.683` | `-8.9` | `0.0102` | `0.0161` | `-3.17%` |
| `[0.11, 0.12)` | `13` | `0` (`0.00%`) | `92.31%` | `-1.108` | `-11.1` | `0.0095` | `0.0141` | `-5.37%` |

- **资金流子集（`flow_margin`，不含 `fin_*` 与 `id_*`）按 `2sTO` 条件分化极为剧烈**：
  - `2sTO < 0.04`（`n=32`）：`IR >= 0.80 = 6` (**`18.75%`**)、`G1 = 4`、`neg-IR = 3.12%`、中位 `IR = +0.623`、中位 `Top5_5d = +3.05%`；
  - `[0.04, 0.06)`（`n=58`）：`IR >= 0.80 = 1` (`1.72%`)、`G1 = 0`、`neg-IR = 31.03%`、中位 `IR = +0.158`、`Top5_5d = +0.52%`；
  - `>= 0.06`（`n=178`）：`IR >= 0.80 = 1` (**`0.56%`**)、`G1 = 0`、`neg-IR = 54.49%`、中位 `IR = -0.039`、`Top5_5d = -0.19%`。

### 2.2 三大零重叠家族腿（`A / B / C`）与 `60..67` 逐路对比

三大父腿按 `field_groups` 精确互斥（**`mixed_parent_count = 0`**），路内按确定性 AST 指纹归因并通过 **`4/4` 精确 `accepted_count` 闭环**。因 API 未暴露逐年 `2022` 收益（`ts_metrics_json = null`），下表以 `Calmar / MDD` 作为回撤韧性代理。

#### (A) 三父腿对比（全量中位数 / `IR >= 0.80` 子集中位数）

| 父腿（路号） | 因子 / `RejA` | `Acc` (`%`) | `IR >= 0.80` (`%`) | `neg-IR %` | `b9279fc` (`5d` / `+std`) | `G1` / `G2` | `auto-flip` | `corr_dedup` 撞车率 | `IR` (All / Hi) | `Top5_5d` (All / Hi) | `Top10_5d` (All / Hi) | `Top10_20d` (All / Hi) | `Calmar` / `MDD` (Hi) | `cvol` / `csz` / `cliq` (Hi) | `mbps` / `2sTO` (Hi) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|---|---|---|---|---|
| **Parent A `fund`** (`60..62`) | `440` / `124` | `1` (`0.23%`) | **`70` (`15.91%`)** | `29.32%` | `167` / **`67`** | `2` / `1` | **`0` (`0.00%`)** | **`0.0%`** (`0/1`) | `+0.328` / **`+0.954`** | `-0.41%` / `+1.20%` | `+0.22%` / `+1.86%` | `+0.66%` / `+2.06%` | **`0.564`** / `4.11%` | **`-0.055`** / `+0.109` / **`+0.041`** | `+36.0` / `0.0247` |
| **Parent B `flow/evt/bench`** (`63..65`) | `469` / `95` | **`2` (`0.43%`)** | `24` (`5.12%`) | `42.43%` | `105` / `23` | **`16` / `11`** | `1` (`0.21%`) | `75.0%` (`6/8`) | `+0.084` / `+0.933` | `+0.24%` / **`+4.93%`** | `+0.56%` / **`+3.86%`** | `+1.68%` / **`+4.75%`** | `0.511` / `5.32%` | `-0.180` / `+0.123` / `-0.044` | `+36.3` / `0.0343` |
| **Parent C `intraday`** (`66..67`) | `326` / `58` | `1` (`0.31%`) | `10` (`3.07%`) | `25.15%` | `132` / `5` | `2` / `0` | `4` (`1.23%`) | **`80.0%`** (`4/5`) | `+0.225` / `+0.833` | `+1.32%` / `+2.44%` | `+1.18%` / `+1.57%` | `+2.12%` / `+1.69%` | `0.541` / **`3.38%`** | `-0.353` / `+0.090` / `-0.146` | **`+65.9`** / `0.0157` |

#### (B) 逐路归因汇总（`P60..P67`）

| 提案 / Job | 标题 | 生成 / 归因因子 | `Acc` (闭环) | `maxTO` | `IR >= 0.80` (`%`) | `neg-IR %` | `G1` | `dup` / `flip` | 中位 `IR` | 中位 `Top5_5d` | 中位 `Top10_20d` | 中位 `mbps` / `2sTO` | 中位 `cvol` / `csz` / `cliq` | 中位 `Calmar` / `MDD` |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|---|
| `P60` / `3448` | `fcf_yield_debt_shield` | `200` / `188` | `1/1` | `0.15` | `21` (`11.17%`) | `22.87%` | `0` | `0` / `0` | `+0.371` | `+0.10%` | `+0.99%` | `+10.8` / `0.0393` | `-0.143` / `+0.044` / `-0.062` | `0.159` / `6.28%` |
| `P61` / `3449` | `margin_power_wc_release` | `200` / `89` | `0/0` | `0.15` | `14` (`15.73%`) | `32.58%` | `1` | `0` / `0` | `+0.243` | `-0.59%` | `+0.33%` | `+7.5` / `0.0335` | `-0.092` / `+0.084` / `+0.027` | `0.091` / `6.86%` |
| `P62` / `3450` | `earn_accel_pead_reprice` | `200` / `163` | `0/0` | `0.15` | **`35` (`21.47%`)** | `34.97%` | `1` | `0` / `0` | `+0.303` | `-1.06%` | `+0.16%` | `+7.6` / `0.0311` | `-0.080` / `+0.105` / `+0.037` | `0.118` / `7.00%` |
| `P63` / `3451` | `elg_net_accum_pullback` | `195` / `155` | `0/0` | `0.15` | `1` (`0.65%`) | `47.74%` | `0` | `0` / `0` | `+0.015` | `+0.10%` | `+1.51%` | `+0.6` / **`0.0738`** | `-0.408` / `+0.071` / `-0.258` | `0.006` / `9.16%` |
| `P64` / `3452` | `relhigh_anchor_chip_lock` | `195` / `149` | `1/1` | `0.16` | `2` (`1.34%`) | **`61.07%`** | `1` | `0` / `1` | `-0.217` | `-1.40%` | `+0.81%` | `-4.2` / `0.0615` | `-0.211` / `+0.070` / `-0.100` | `-0.056` / `11.09%` |
| `P65` / `3453` | `div_holder_event_repair` | `200` / `165` | `1/1` | `0.15` | `21` (`12.73%`) | `20.61%` | **`15`** | **`6`** / `0` | `+0.520` | `+1.92%` | **`+2.86%`** | `+15.0` / `0.0458` | `-0.199` / `+0.114` / `-0.068` | `0.223` / `7.65%` |
| `P66` / `3454` | `id_smart_vwap_vov` | `196` / `183` | `1/1` | `0.16` | `10` (`5.46%`) | **`16.94%`** | `2` | `4` / `0` | **`+0.745`** | **`+2.87%`** | `+2.69%` | **`+37.8`** / **`0.0255`** | `-0.369` / `+0.162` / `-0.112` | **`0.437`** / **`5.66%`** |
| `P67` / `3455` | `id_asym_downside_path_vov` | `194` / `143` | `0/0` | `0.16` | **`0` (`0.00%`)** | `35.66%` | `0` | `0` / **`4`** | `+0.079` | `-0.07%` | `+1.30%` | `+2.3` / `0.0537` | `-0.261` / `-0.003` / `-0.195` | `0.030` / `7.90%` |

### 2.3 优胜 AST 算子模板 vs 高杀/翻号/稀疏掩码陷阱

#### (A) CSI 800 实测 AST 算子与字段原语效率榜（按 `IR >= 0.80` 率排序）

| 原语 / 字段（均已核验 `capabilities.json`） | `N` | `IR >= 0.80` (`%`) | `neg-IR %` | `G1` | `flip` | 中位 `IR` | 中位 `Top5_5d` | 中位 `mbps` | 中位 `2sTO` | 中位 `cvol` / `cliq` | 判定 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| **`evt_float_ratio_30d`** | `14` | `5` (**`35.71%`**) | `14.29%` | `4` | `0` | **`+0.733`** | `+2.56%` | `+20.7` | `0.0455` | `-0.216` / `-0.073` | **T1 供给冲击核心** |
| **`neg_or_inv_turnover_rate`** | `22` | `7` (**`31.82%`**) | `22.73%` | `1` | `0` | `+0.596` | `+1.43%` | **`+27.2`** | `0.0319` | `-0.161` / `-0.063` | **T1 拥挤度反向** |
| **`evt_holder_net_ratio_60d`** | `21` | `5` (**`23.81%`**) | **`4.76%`** | `4` | `0` | **`+0.715`** | **`+3.65%`** | `+21.5` | `0.0439` | `-0.180` / `-0.064` | **T1 产业资本增持** |
| **`cash_debt_shield` (`fin_money_cap / fin_cur_liab`)** | `246` | `57` (`23.17%`) | `18.29%` | `1` | `0` | `+0.459` | `+0.11%` | `+15.3` | `0.0352` | `-0.093` / `-0.008` | **T1 防御盾底座** |
| **`fin_ocf_cashflow` (`fin_ocf_ttm`)** | `298` | `65` (`21.81%`) | `17.11%` | `1` | `0` | `+0.490` | `+0.11%` | `+15.6` | `0.0346` | `-0.096` / `-0.003` | **T1 现金流底座** |
| **`dividend_yield` (`dv_ratio / dv_ttm`)** | `193` | `38` (`19.69%`) | `11.92%` | **`16`** | `0` | `+0.612` | `+1.66%` | `+19.2` | `0.0430` | `-0.183` / `-0.047` | **T1 股息防线** |
| **`soft_rational_squash` (`safe_div(x, add(1, abs(x)))`)** | `50` | `9` (`18.00%`) | `16.00%` | `8` | `0` | `+0.662` | `+2.67%` | `+20.4` | `0.0441` | `-0.237` / `-0.076` | **T1 厚尾压缩模板** |
| **`evt_pledge_ratio`** | `18` | `3` (`16.67%`) | `11.11%` | `3` | `0` | `+0.633` | `+2.95%` | `+22.1` | `0.0392` | `-0.223` / `-0.069` | **T1 低质押治理** |
| `conjunctive_min` / `geom_mean_sqrt_mul` | `541` / `599` | `12.38%` / `12.85%` | `23.48%` / `27.88%` | `17` / `15` | `1` / `0` | `+0.428` / `+0.295` | `+0.96%` / `+0.31%` | `+14.5` / `+7.7` | `0.0393` / `0.0472` | `-0.211` / `-0.194` | **T2 合取交互** |
| `id_ret_last30m` | `12` | `1` (`8.33%`) | `25.00%` | `1` | `0` | **`+0.682`** | **`+3.71%`** | `+25.6` | `0.0295` | `-0.329` / `-0.110` | **T2 尾盘新蓝海** |
| `id_smart_vwap_ratio` / `id_smart_q_vwap_ratio` | `105` / `77` | `6.67%` / `5.19%` | `11.43%` / `12.99%` | `1` / `2` | `0` / `0` | **`+0.754` / `+0.752`** | **`+2.91%` / `+3.01%`** | **`+41.6` / `+41.8`** | `0.0254` / `0.0249` | `-0.369` / `-0.114` | **T2 需破 `#70931` 克隆墙** |
| `id_corr_ret_vol` | `19` | `0` (`0.00%`) | `10.53%` | `0` | `1` | `+0.643` | `+2.71%` | `+16.8` | `0.0312` | `-0.374` / `-0.140` | **T2 待降噪/换窗** |
| **`id_down_vol_share`（高杀+翻号陷阱）** | `173` | **`0` (`0.00%`)** | `35.26%` | `0` | **`4`** | `+0.088` | `+0.12%` | `+2.4` | `0.0524` | `-0.268` / `-0.193` | **Wave 2 禁用** |
| **`id_path_efficiency`（死胡同）** | `86` | **`0` (`0.00%`)** | `40.70%` | `0` | `1` | `+0.058` | `-0.46%` | `+1.4` | `0.0559` | `-0.274` / `-0.190` | **Wave 2 禁用** |
| **`margin_short`（死胡同）** | `17` | **`0` (`0.00%`)** | `52.94%` | `0` | `0` | `-0.022` | `-0.44%` | `-0.4` | `0.0702` | `-0.177` / `-0.045` | **Wave 2 禁独立两融** |
| `close_vwap_premium`（裸价差） | `13` | `1` (`7.69%`) | **`69.23%`** | `0` | `0` | `-0.469` | `-1.20%` | `-6.2` | `0.0613` | `-0.313` / `-0.154` | **禁用裸价差** |
| `ts_regbeta_if`（小样本误用） | `5` | `0` (`0.00%`) | **`100.00%`** | `0` | `0` | `-0.543` | `-2.87%` | `-11.7` | `0.0678` | `-0.251` / `-0.146` | **仅限精确量纲公式** |

- **终极平滑窗 `smooth` 实证**：`[12, 16)`（`n=8`）`IR >= 0.80 = 0.0%`、`neg-IR = 75.0%`、中位 `2sTO = 0.1032`；`[16, 20)`（`n=299`）`IR >= 0.80 = 14.72%` 但 `neg-IR = 43.81%`（`2sTO = 0.0502` 紧贴悬崖）；`[20, 25)`（`n=928`）`neg-IR` 降至 `29.42%`（`2sTO = 0.0456`）。Wave 2 须将主平滑/衰减窗推进至 **`22–36d`** 或配单一 `80–120d` 基准锚将 `2sTO` 稳定锁定在 **`[0.018, 0.042]`**。

#### (B) `4` 条 `Accepted` + `6` 条最具代表性 CSI 800 遗珠

| 因子 | 状态 / 归因 | `IR` / `Fit` | `Top5_5d` / `Top10_20d` | `ic1` / `ic5` / `icir5` | `mbps` / `2sTO` | `cvol` / `csz` / `cliq` / `Calmar` | 核心结构模板 |
|---|---|---:|---|---|---|---|---|
| `F#71189` `dividend_overnight_dislocation` | **Acc** (`P65`) | `0.969` / `0.477` | `+4.43%` / `+5.13%` | `0.0170` / `0.0303` / `0.457` | `35.19` / `0.0357` | `-0.230` / `+0.130` / `-0.074` / `0.595` | `min(dv_ratio, dv_ttm) × (0.45 + sqrt(owners × settled_gap))` |
| `F#70931` `execution_capture_tail_control` | **Acc** (`P66`) | `0.911` / `0.428` | `+3.97%` / `+4.43%` | `0.0206` / `0.0324` / `0.435` | `45.36` / `0.0254` | `-0.350` / `+0.146` / `-0.117` / `0.639` | `safe_div(score, add(1, abs(score)))` on `(close/vwap - id_smart_vwap_ratio)/VoV` |
| `F#71627` `dividend_book_stress_margin` | **Acc** (`P64`) | `0.856` / `0.413` | `+4.61%` / `+4.29%` | `0.0192` / `0.0285` / `0.345` | `40.95` / `0.0293` | `-0.238` / `+0.121` / `-0.060` / `0.488` | `sqrt(BP × dv_ttm) × low/high_vs_bench × mf_main_net/amount` |
| `F#71716` `peer_adjusted_closing_exuberance` | **Acc** (`P60`) | `0.851` / `0.383` | `+4.68%` / `+3.49%` | `0.0193` / `0.0310` / `0.476` | `26.64` / `0.0397` | `-0.317` / `-0.003` / `-0.158` / `0.467` | `-std(clip(ind_neut(close/vwap-1),0,0.035),105) × FCF/shield × ps_ret` |
| **`F#71493`** `release_supplier_independent_turnover` | Rej (`P61`, `ic1=0.0043`) | **`1.312`** / `0.612` | `+4.28%` / `+4.38%` | `0.0043` / `0.0081` / `0.223` | `42.71` / `0.0264` | **`-0.009`** / `+0.117` / **`+0.092`** / `0.686` | 非现金资产释放 × 净营运资本效率 × FCF/OCF 转化（零波正流动极品） |
| **`F#71659`** `concentration_depth_continuity` | Rej (`P65`, `ic1=0.0122`) | **`1.198`** / **`0.632`** | **`+6.27%`** / `+5.15%` | `0.0122` / `0.0233` / `0.407` | `33.49` / `0.0430` | `-0.106` / `+0.146` / **`+0.025`** / **`0.793`** | `evt_holder_num_chg` × `evt_holder_net_ratio_60d` × 成交连续性 × 股息 |
| **`F#71905`** `concession_earnings_yield_floor` | Rej (`P62`, `ic1=0.0094`) | **`1.183`** / `0.587` | **`+5.76%`** / `+3.90%` | `0.0094` / `0.0184` / `0.335` | `35.56` / `0.0358` | `-0.123` / `-0.073` / `-0.095` / **`0.879`** | `vwap-close` 折价 × `fin_profit_dedt_ttm/cap` × `evt_forecast_pchg` 修正 × 低换手 |
| **`F#71853`** `dividend_distribution_consistency` | Rej (`P65`, `ic1=0.0128`) | `1.084` / `0.557` | `+4.86%` / `+3.48%` | `0.0128` / `0.0247` / `0.401` | `34.34` / `0.0397` | `-0.128` / `+0.137` / `-0.028` / `0.619` | 慢窗 `2sTO<0.04` 股息×资金流×事件复合（慢流冠军） |
| **`F#71657`** `unlock_pressure_price_resilience` | Rej (`P65`, `ic1=0.0133`) | `1.031` / `0.510` | **`+6.56%`** / **`+5.36%`** | `0.0133` / `0.0242` / `0.411` | `41.45` / `0.0306` | `-0.154` / `+0.111` / `-0.046` / `0.686` | `evt_float_ratio_30d/90d` 软分母惩罚 × 股东缩减 × 双股息 |
| **`F#71539`** `valuation_discount_dispersion_repair` | Rej (`P65`, `ic1=0.0148`) | `0.962` / `0.466` | **`+6.31%`** / `+5.02%` | `0.0148` / `0.0263` / `0.428` | `32.07` / `0.0379` | `-0.191` / `+0.135` / `-0.042` / `0.617` | `abs(log1p(pe) - log1p(pe_ttm))` 盈利预期离散修复 × 股东缩减 × 双股息 |

#### (C) 必须写入 Wave 2 禁令的三类失败模式

1. **稀疏基准日掩码伪高 `margin_bps` 陷阱（`ac1d = 0.2343`）**：`F#71956, F#71641, F#71384, F#71172, F#70998`（及低 IR 的 `F#70827`, `ac1d=0.2337`）全员使用 `where(lt(bench_close, bench_open), ..., 0)`，将 `~76.6%` 非下跌交易日信号归零，机械制造出 `2sTO = 0.0058–0.0060`、`margin_bps = +86.4..+91.7` 的虚假高性价比，但 `rank_autocorr_1d` 暴跌至 `0.2343` 且 `Fitness ≈ 0.26`、`corr_vol ≈ -0.36`。**Wave 2 必须禁止将 `where(lt(bench_close, bench_open), x, 0)` 作为核心输出掩码**。
2. **`id_down_vol_share` 翻号与零产出陷阱**：`5` 条自动翻号因子中 `4` 条（`F#70940, F#70891, F#70848, F#70845`）集中于 `Parent C`，且全部包含 `id_down_vol_share`（全量 `0/173 = 0.0%` `IR >= 0.80`），第 5 条为 `F#71019`（`P64`, `vwap/bench_close` 相对低点反弹追高，`IR = -1.280`）。
3. **克隆墙与换手错位**：`10` 条 `status_note` dup 拒单 + `7` 条 `too_correlated` 拒单 **100% 撞在 `F#71189`（`6` dup + `2` rej）与 `F#70931`（`4` dup + `5` rej）两个单点模板上**，表明 Wave 2 必须显式排除裸 `close/vwap - id_smart_vwap_ratio` 与重复的 `dv_ratio/dv_ttm + adverse gap` 模板。

### 2.4 CSI 800（`Arena 5`, `n=1,235`）vs 全市场（`Arena 4`, `n=4,452`）结构对比

| 维度 | `Arena 4` 全市场 (`n=4,452`) | `Arena 5` CSI 800 (`n=1,235`) | 核心结构差异与对策 |
|---|---:|---:|---|
| 现行 `1d` 通过数 (`%`) | `164` (`3.68%`) | `4` (`0.32%`) | CSI 800 流动性更强、定价更有效，**严禁复用 `1d` 门禁** |
| `IR >= 0.80` 率 / `neg-IR` 率 | `14.67%` / `38.36%` | `8.42%` / `33.20%` | 大中盘 Alpha 信噪比更低，必须降换手保边际 |
| 中位 `2sTO` / **费用悬崖点** | `0.0375` / **`0.10`** (`[0.06,0.08)` 仍 `17.49%`) | `0.0469` / **`0.05`** (`[0.05,0.06)` 崩至 `0.59%`) | **悬崖提前 `2×`**；Wave 2 必须把目标换手压回 `[0.018, 0.042]` |
| 中位 `Top5_5d` / `Top10_5d` | `-0.73%` / `+0.11%` | `+0.23%` / `+0.61%` | 去微盘噪音后头部截面对称性更好 |
| 中位 `cvol` / `csz` / `cliq` | `-0.176` / `+0.359` / `+0.115` | `-0.224` / `+0.086` / `-0.105` | `000906.SH` 池内不再靠大盘垫仓，`corr_size` 天然收敛 near-0，需防低流动负偏（`cliq = -0.105`） |
| `margin_bps` & `2sTO` 目标 | `b9279fc`: `0.009/0.22/15.0/0.25/0.80` | **建议 `arena_id = 6`**: `0.009/0.22/15.0/0.10/0.80` | 仅将 `max_2sTO` 镜像 `2×` 收紧，避免过度拟合 |

---

## 3. Module C：CSI 800 `Wave 2` 8 路正交定向挖掘蓝图（Docs Only）

> [!CAUTION]
> **DO NOT EXECUTE UNTIL `PR #271` DEPLOYS!** 以下全部 8 条 `qsuite llm-mine propose` CLI 模板仅作评审蓝图，本任务**零提交任何提案**。待 `PR #271` 部署、创建 **`arena_id = 6`（`0.009 / 0.22 / 15.0 / 0.10 / 0.80`）** 并通过校验后，方可将 `<ARENA_6_ID>` 替换为真实 ID 执行。

### 3.1 正交 8 路配额与参数矩阵（`3 Parent A + 3 Parent B + 2 Parent C`）

所有字段均已逐一对照 `qsuite capabilities --json` 核验（已彻底修正 Wave 1 P61 `fin_op_profit_ttm` 与 P62 `fin_net_profit_dedt_ttm` 别名错误，统一使用真实字段 `fin_profit_dedt_ttm`、`fin_roe_dt`、`fin_ocf_sq`、`fin_revenue_sq` 等）。

| 路号 | 父腿 | 标题（`csi800_w2_*`） | `prefer_groups` | 目标 `2sTO` / `max_turnover` | 波动率控制公式与防翻号原语 | 核心正交机理（避开 `#71189/#70931` 克隆墙） |
|---:|---|---|---|---|---|---|
| `W2-01` | A | `csi800_w2_01_wc_release_ocf_sq` | `fundamental,cap_valuation,ohlcv` | `[0.018, 0.038]` / `0.07` | 纯原生免去波（无 `ts_regbeta_if`）；`sqrt(mul(...))` + `cs_ind_neutralize_industry` | 放大 `F#71493`（`IR=1.312, cvol=-0.009, cliq=+0.092`）：非现金营运资本释放 × `fin_ocf_sq / fin_revenue_sq` × `fin_money_cap / fin_cur_liab` 现金盾 + `20–30d` 线性衰减 |
| `W2-02` | A | `csi800_w2_02_dedt_pead_lowto_floor` | `fundamental,event,cap_valuation,ohlcv` | `[0.020, 0.040]` / `0.07` | 纯原生免去波 + `clip` + 乘法 `neg/inv(turnover_rate_f)` 抑波 | 放大 `F#71905`（`IR=1.183, Top5=+5.76%, Calmar=0.879`）：`fin_profit_dedt_ttm / cap` × `fin_roe_dt` × `evt_forecast_pchg - fin_net_profit_yoy` 预期差 × 低换手确认 |
| `W2-03` | A | `csi800_w2_03_rd_fcf_cash_conversion` | `fundamental,cap_valuation,ohlcv` | `[0.018, 0.038]` / `0.07` | 适度量纲一致 `sub(core, mul(0.30, mul(beta, vol)))` 或纯原生 | 开拓 Parent A 未挖新维度：`fin_rd_exp_ttm` 研发产出转化（vs `fin_revenue_ttm / cap`）× `fin_ocf_ttm - abs(fin_capex_ttm)` 自由现金流 × `fin_total_liab / fin_total_assets` 低杠杆盾 |
| `W2-04` | B | `csi800_w2_04_slow_elg_val_accum` | `flow_margin,cap_valuation,ohlcv` | `[0.018, 0.038]` / `0.07` | 纯原生免去波 + `safe_div(x, add(1, abs(x)))` + 低换手锚 `60–120d` | **解锁 P63 资金流 `18.75%` 慢窗蓝海**（vs `>=0.06` 仅 `0.56%`）：定向特大/大单净吸筹（严格 `buy - sell`）/ `amount` 与 `circ_cap` × `pb / ps_ttm` 估值锚（**禁 `dv_ttm+adverse_gap` 克隆、`fin_*`、`id_*`**） |
| `W2-05` | B | `csi800_w2_05_unlock_pledge_holder_gov` | `event,cap_valuation,ohlcv` | `[0.022, 0.042]` / `0.08` | 纯原生 + `safe_div(core, add(1, risk))` 软分母抑制 | **放大头号 `G1` 矿脉 `P65` 并与 `#71189` 彻底去重**：`evt_float_ratio_30d/90d`（`35.7%` IR>=0.80）+ `evt_holder_net_ratio_60d`（`23.8%`）+ `evt_pledge_ratio`（`16.7%`）+ `evt_repurchase_amount_90d`（**禁用 `adverse overnight gap` 克隆模板**） |
| `W2-06` | B | `csi800_w2_06_pe_dispersion_bench_invto` | `benchmark,cap_valuation,ohlcv` | `[0.020, 0.040]` / `0.07` | 纯原生 + `log1p` + `neg/inv(turnover_rate_f)` | **重构 P64 并放大 `F#71539`（`Top5=+6.31%`）**：`abs(log1p(pe) - log1p(pe_ttm))` 预期离散度修复 × 相对 `bench_close` 抗跌效率 × 低换手筹码锁定（**禁 `low-trough rebound` 翻号模板、`margin_short`、`fin_*`、`id_*`**） |
| `W2-07` | C | `csi800_w2_07_id_last30m_corr_ret_vol` | `intraday,ohlcv,cap_valuation` | `[0.018, 0.036]` / `0.07` | 纯 VoV `ts_std(log1p(id_vol), 90..120)` 归一化 + **`0.35×` 量纲一致 `sub(core, mul(0.35, mul(beta, vol)))`** | **彻底破除 `#70931` 克隆墙**：严禁 `close/vwap - id_smart_vwap_ratio` 与 `id_down_vol_share`、`id_path_efficiency`；专攻 `id_ret_last30m`（`+0.682 IR, +3.71% Top5`）vs `id_ret_first30m` 与 `id_corr_ret_vol`（`+0.643 IR`）+ `22–32d` 衰减 |
| `W2-08` | C | `csi800_w2_08_id_smartq_amihud_rank` | `intraday,ohlcv,cap_valuation` | `[0.018, 0.036]` / `0.07` | `safe_div(x, add(1, abs(x)))` + **`0.35×` 量纲一致部分去波**，禁 `where(bench<open, x, 0)` | 深度正交化 `id_smart_q_vwap_ratio`（`+0.752 IR, +3.01% Top5`）× `log1p(id_amihud)` / `id_vol_share_last30m` 分层排名交互（严禁裸 `close/vwap` 差值与稀疏日掩码），目标将 Parent C `corr_vol` 从 `-0.353` 抬至 `>= -0.24` |

### 3.2 待审核 CLI 模板（统一占位符 `--arena <ARENA_6_ID>` — 部署 `PR #271` 前严禁执行）

```bash
# ==============================================================================
# CSI 800 Wave 2 — 8-Route Directed Mining Blueprint (DOCS ONLY!)
# WARNING: DO NOT EXECUTE UNTIL PR #271 DEPLOYS AND ARENA 6 (5d gate) EXISTS!
# Arena 6 frozen gates: min_rank_ic_5d=0.009, min_rank_ic_ir_5d=0.22,
#   min_margin_bps=15.0, max_two_sided_turnover=0.10, min_rank_autocorr_1d=0.80
#   (+ standard IR>=0.80, Fitness>=0.30, monotonicity>=0.60, coverage>=0.50)
# Replace <ARENA_6_ID> with the real Arena 6 ID after PR #271 verification.
# ==============================================================================

# [1/8] W2-01 (Parent A: Non-cash working capital release + quarterly OCF conversion)
qsuite llm-mine propose --arena <ARENA_6_ID> --model-id 20 \
  --title "csi800_w2_01_wc_release_ocf_sq" \
  --topic "CSI 800 non-cash working-capital release, quarterly OCF conversion, and cash-to-short-debt safety shield" \
  --prefer-groups "fundamental,cap_valuation,ohlcv" \
  --guidance "HARD GUARDRAILS (CSI 800 5d gate, fee_bps=15.0): (1) Target 2sTO strictly in [0.018, 0.038]; DO NOT cross the 0.050 CSI 800 fee cliff. Use one 80d-120d baseline anchor plus 20d-30d terminal ts_decay_linear and cs_ind_neutralize_industry. (2) ANTI-FLIP: Ban linear additive cap/vol tails, raw positive amount or turnover_rate_f multipliers, bench_amount, ownership, etf, and intraday (id_*) fields. Use sqrt(mul(...)), min(...), safe_div(x, add(1, abs(x))), fill_nan(..., 0.5). (3) VOL CONTROL: Pure native (zero chained ts_regbeta_if, zero 100% OLS strip). (4) REAL FIELDS ONLY: Build non-cash working capital release ((fin_cur_assets - fin_money_cap - fin_cur_liab) / fin_revenue_ttm delta over 80d-120d) fused with (fin_ocf_ttm - abs(fin_capex_ttm))/cap, fin_ocf_sq/fin_revenue_sq, and fin_money_cap/fin_cur_liab shield. Target corr_vol in [-0.20, +0.05] and corr_liq >= 0.00." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.07 --max-total-cost 80.00 --json

# [2/8] W2-02 (Parent A: Deducted earnings yield + PEAD revision + low-turnover floor)
qsuite llm-mine propose --arena <ARENA_6_ID> --model-id 20 \
  --title "csi800_w2_02_dedt_pead_lowto_floor" \
  --topic "CSI 800 deducted earnings yield and forecast surprise gap fortified by ROE quality and low turnover" \
  --prefer-groups "fundamental,event,cap_valuation,ohlcv" \
  --guidance "HARD GUARDRAILS (CSI 800 5d gate, fee_bps=15.0): (1) Target 2sTO strictly in [0.020, 0.040]; DO NOT cross the 0.050 CSI 800 fee cliff. Use one 80d-120d baseline anchor plus 20d-30d terminal ts_decay_linear. (2) ANTI-FLIP: Ban linear additive tails, positive amount/turnover_rate_f multipliers, ownership, etf, intraday (id_*), and sparse where(lt(bench_close, bench_open), x, 0) masks. (3) MECHANISM: Pair cs_ind_neutralize_industry(safe_div(fin_profit_dedt_ttm, cap)) and fin_roe_dt with earnings surprise gap (evt_forecast_pchg - fin_net_profit_yoy) or evt_express_net_profit, gated multiplicatively by neg(ts_mean(turnover_rate_f, 20)) calm participation and soft VWAP discount clip(safe_div(sub(vwap, close), vwap), -0.04, 0.04)." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.07 --max-total-cost 80.00 --json

# [3/8] W2-03 (Parent A: R&D efficiency + FCF yield + low-leverage balance sheet)
qsuite llm-mine propose --arena <ARENA_6_ID> --model-id 20 \
  --title "csi800_w2_03_rd_fcf_cash_conversion" \
  --topic "CSI 800 R&D intensity quality and free-cash-flow coverage under conservative balance-sheet leverage" \
  --prefer-groups "fundamental,cap_valuation,ohlcv" \
  --guidance "HARD GUARDRAILS (CSI 800 5d gate, fee_bps=15.0): (1) Target 2sTO strictly in [0.018, 0.038]; DO NOT cross the 0.050 CSI 800 fee cliff. Use one 80d-120d anchor and 22d-32d terminal ts_decay_linear. (2) ANTI-FLIP: Ban linear additive tails, positive amount/turnover_rate_f multipliers, ownership, etf, intraday (id_*), and sparse regime masks. (3) VOL CONTROL: Either pure native or exact dimensionally matched sub(core, mul(0.30, mul(beta, vol))) with a single ts_regbeta_if against 20d return std. (4) MECHANISM: Combine R&D discipline (fin_rd_exp_ttm scaled by fin_revenue_ttm and gated by fin_gross_margin stability) with free-cash-flow yield (fin_ocf_ttm - abs(fin_capex_ttm))/cap and low leverage (neg(fin_total_liab/fin_total_assets)) plus fin_roa." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.07 --max-total-cost 80.00 --json

# [4/8] W2-04 (Parent B: Slow-window directional ELG/LG flow + valuation anchor)
qsuite llm-mine propose --arena <ARENA_6_ID> --model-id 20 \
  --title "csi800_w2_04_slow_elg_val_accum" \
  --topic "CSI 800 slow-window (2sTO < 0.04) directional extra-large/large net flow accumulation anchored by PB/PS valuation" \
  --prefer-groups "flow_margin,cap_valuation,ohlcv" \
  --guidance "HARD GUARDRAILS (CSI 800 5d gate, fee_bps=15.0): (1) EMPIRICAL TURNOVER FIX: Wave 1 flow hit 18.75% IR>=0.80 below 2sTO=0.04 versus 0.56% above 0.06. Target 2sTO strictly in [0.018, 0.038] using a 60d-120d directional flow ratio baseline and 22d-35d terminal ts_decay_linear. (2) ANTI-FLIP & ORTHOGONALITY: Ban buy+sell gross flow, standalone margin_balance/short_balance, linear additive tails, raw positive amount/turnover_rate_f multipliers, dv_ttm+overnight-gap clones, fundamental (fin_*), intraday (id_*), ownership, and etf fields. (3) MECHANISM: Compute directional institutional net absorption ((mf_buy_elg_amount - mf_sell_elg_amount) + (mf_buy_lg_amount - mf_sell_lg_amount)) normalized by amount or circ_cap, compressed via safe_div(x, add(1, abs(x))), and crossed via sqrt(mul(...)) with industry-neutralized 1/pb or 1/ps_ttm value floor." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.07 --max-total-cost 80.00 --json

# [5/8] W2-05 (Parent B: Unlock overhang, holder accumulation, pledge & repurchase)
qsuite llm-mine propose --arena <ARENA_6_ID> --model-id 20 \
  --title "csi800_w2_05_unlock_pledge_holder_gov" \
  --topic "CSI 800 supply-overhang defense using float-unlock ratios, insider net buys, low pledge, and repurchase support" \
  --prefer-groups "event,cap_valuation,ohlcv" \
  --guidance "HARD GUARDRAILS (CSI 800 5d gate, fee_bps=15.0): (1) Target 2sTO strictly in [0.022, 0.042]; DO NOT cross the 0.050 CSI 800 fee cliff. Use 20d-30d terminal ts_decay_linear. (2) ANTI-CLONE: Strictly ban adverse overnight gap vs bench_open/bench_close clones of F#71189. (3) EXCLUDE fundamental (fin_*), intraday (id_*), margin_short, ownership, etf, linear additive tails, and sparse regime masks. (4) MECHANISM: Fuse high-yield governance events: soft denominator risk penalty safe_div(owners, add(1, risk)) from evt_float_ratio_30d/evt_float_ratio_90d front-loading, evt_holder_net_ratio_60d accumulation, neg(evt_holder_num_chg), neg(evt_pledge_ratio), and evt_repurchase_amount_90d/cap, backed by min(cs_rank(dv_ttm), cs_rank(dv_ratio)) or 1/pb and quiet volume continuity." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.08 --max-total-cost 80.00 --json

# [6/8] W2-06 (Parent B: PE vs PE-TTM dispersion repair + benchmark resilience + low turnover)
qsuite llm-mine propose --arena <ARENA_6_ID> --model-id 20 \
  --title "csi800_w2_06_pe_dispersion_bench_invto" \
  --topic "CSI 800 PE-vs-PE-TTM valuation dispersion repair paired with benchmark-relative resilience and low-turnover chip lock" \
  --prefer-groups "benchmark,cap_valuation,ohlcv" \
  --guidance "HARD GUARDRAILS (CSI 800 5d gate, fee_bps=15.0): (1) Target 2sTO strictly in [0.020, 0.040]; DO NOT cross the 0.050 CSI 800 fee cliff. Use one 80d-120d anchor and 22d-32d terminal ts_decay_linear. (2) ANTI-FLIP: Strictly ban low-trough rebound chasing (vwap/bench_close vs ts_min), sparse where(lt(bench_close, bench_open), x, 0) masks, raw positive turnover_rate_f multipliers, linear additive tails, fundamental (fin_*), intraday (id_*), margin_short, ownership, and etf fields. (3) MECHANISM: Measure compression of valuation disagreement abs(log1p(max(pe,0)) - log1p(max(pe_ttm,0))) (where pe>0 and pe_ttm>0) paired with slow benchmark-relative stability (close/bench_close 80d-120d drawdown resilience, not short rebound) and inverse turnover crowding neg(ts_mean(turnover_rate_f, 20)) via conjunctive min/sqrt(mul(...))." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.07 --max-total-cost 80.00 --json

# [7/8] W2-07 (Parent C: Last-30m / first-30m & ret-vol correlation, VoV + 0.35x partial vol control)
qsuite llm-mine propose --arena <ARENA_6_ID> --model-id 20 \
  --title "csi800_w2_07_id_last30m_corr_ret_vol" \
  --topic "CSI 800 orthogonal intraday close-vs-open session drift and return-volume correlation stabilized by VoV" \
  --prefer-groups "intraday,ohlcv,cap_valuation" \
  --guidance "HARD GUARDRAILS (CSI 800 5d gate, fee_bps=15.0): (1) Target 2sTO strictly in [0.018, 0.036]; DO NOT cross the 0.050 CSI 800 fee cliff. Use 90d-120d VoV denominator ts_std(log1p(id_vol), anchor) and 22d-32d terminal ts_decay_linear. (2) ANTI-CLONE & TRAP BANS: Strictly BAN id_down_vol_share (4/5 Wave 1 auto-flips, 0/173 IR>=0.80), id_path_efficiency (0/86 IR>=0.80), bare close/vwap - id_smart_vwap_ratio clones of F#70931, sparse where(lt(bench_close, bench_open), x, 0) masks, fundamental (fin_*), ownership, and etf fields. (3) VOL CONTROL: Target corr_vol >= -0.24 using exact dimensionally matched sub(core, mul(0.35, mul(beta, vol))) with single ts_regbeta_if against 20d return std, or soft_rational_squash. (4) MECHANISM: Focus on id_ret_last30m minus/vs id_ret_first30m institutional session drift, id_corr_ret_vol, and id_corr_ret_vol_lag1 persistence." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.07 --max-total-cost 80.00 --json

# [8/8] W2-08 (Parent C: Rank-interacted smart-Q VWAP + Amihud / last-30m volume share)
qsuite llm-mine propose --arena <ARENA_6_ID> --model-id 20 \
  --title "csi800_w2_08_id_smartq_amihud_rank" \
  --topic "CSI 800 quantity-weighted smart VWAP execution coupled with Amihud illiquidity and closing-session volume share" \
  --prefer-groups "intraday,ohlcv,cap_valuation" \
  --guidance "HARD GUARDRAILS (CSI 800 5d gate, fee_bps=15.0): (1) Target 2sTO strictly in [0.018, 0.036]; DO NOT cross the 0.050 CSI 800 fee cliff. Use 90d-120d baseline anchor and 22d-32d terminal ts_decay_linear. (2) ANTI-CLONE & TRAP BANS: Strictly BAN bare close/vwap - id_smart_vwap_ratio clones of F#70931, id_down_vol_share, id_path_efficiency, sparse bench_close < bench_open masks, fundamental (fin_*), ownership, and etf fields. (3) VOL CONTROL: Target corr_vol >= -0.24 via safe_div(x, add(1, abs(x))) plus optional exact dimensionally matched sub(core, mul(0.35, mul(beta, vol))). (4) MECHANISM: Combine cs_rank of id_smart_q_vwap_ratio (quantity-weighted smart execution) with cs_rank of log1p(id_amihud) stability, id_vol_share_last30m vs id_vol_share_first30m balance, and id_skew/id_kurt bounded tail discipline via conjunctive min/sqrt(mul(...))." \
  --max-candidates 200 --max-rounds 25 --max-turnover 0.07 --max-total-cost 80.00 --json
```

---

## 4. 两条数据驱动的可证伪假设（Falsifiable Hypotheses）

- **假设 H1（`5d` 门禁 + `0.05` 换手窗重构带来的产能跃升）**：
  - *预测*：在 `PR #271` 部署 `arena_id = 6`（`0.009 / 0.22 / 15.0 / 0.10 / 0.80`）并将 Wave 2 提示词目标换手收紧至 `[0.018, 0.042]`（`max_turnover = 0.07–0.08`）后，Wave 2 将保持 **`neg-IR` 放行率 = `0.0%`**，去重后总通过率从 Wave 1 的 **`0.32%`（`4/1,235`）** 提升至 **`>= 2.5%`（`>= 30` 条独立 `Accepted`，三父腿均非零且 Parent A 至少产出 `>= 3` 条 `Top5_5d >= +4.0%`）**；同时 `W2-04` 慢窗资金流（`2sTO < 0.04`）`IR >= 0.80` 率将从 `P63` 的 `0.65%` 跃升至 **`>= 10.0%`**。
  - *证伪条件*：若 `Accepted` 总率 `< 1.5%`、出现任何 `1` 条 `neg-IR` 放行，或 `W2-04` 的 `IR >= 0.80` 率 `< 5.0%`，则判定 H1 被证伪（说明 `5d` 放宽不足或单池 `000906.SH` 资金流在更广样本下已失效）。
- **假设 H2（日内去陷阱化 + 反克隆约束 + `0.35×` 量纲一致部分去波）**：
  - *预测*：禁用 `id_down_vol_share`、`id_path_efficiency`、裸 `close/vwap - id_smart_vwap_ratio` 及稀疏 `bench_close < bench_open` 掩码，转向 `id_ret_last30m / id_ret_first30m / id_corr_ret_vol` 与排名交互版 `id_smart_q_vwap_ratio` 并辅以 `0.35×` 量纲一致部分去波后，Parent C 自动翻号率将从 **`1.23%`（`4/326`）降至 `0.0%`**、`corr_dedup` 撞车率从 **`80.0%` 降至 `<= 35.0%`**，且 `IR >= 0.80` 子集中位 `corr_vol` 从 **`-0.353` 抬升至 `>= -0.24`**（中位 `IR >= 0.85` 不下降）。
  - *证伪条件*：若 Parent C 在 `Wave 2` 产出 `0` 条非克隆 `IR >= 0.80` 因子，或高 IR 子集中位 `corr_vol` 仍 `< -0.28`，则 H2 被证伪（需转向 `post_neutralize` 组合层风控而非挖掘侧单因子去波）。

---

## 5. 诚实摩擦日志（Honest Friction Log）

1. **分年度 `2022` 指标在零 `qworker` 只读接口下不可见**：`factor list --arena 5` 对全部 `1,235/1,235` 条返回的 `ts_metrics_json` 均为 `null`，且因未挂载到 `Study 22/24`，`factor show` / `factor eval-show` 返回 `404`。本文严格不伪造 `2022` 数值，改用全区间 `Calmar / max_drawdown` 作回撤韧性代理（`G3`），将真实 `2022` 熊市核验留待 `PR #271` 建好 CSI 800 课题并合法挂载后完成。
2. **Wave 1 提示词字段别名漂移**：自动化 `capabilities --json` 核验发现，`P61` 引用了不存在的 `fin_op_profit_ttm`、`P62` 引用了不存在的 `fin_net_profit_dedt_ttm`（真实字段名为 `fin_profit_dedt_ttm`）。本蓝图 `W2-01..W2-08` 全部 CLI 模板已通过 `capabilities --json` 字段白名单校验。
3. **Wave 1 直接照搬全市场换手窗导致的系统性误投**：`Arena 5` 提示词沿用全市场经验（`target 2sTO [0.035, 0.085]`），忽视了 `000906.SH` 费用悬崖已从 `0.10` 提前至 `0.05`，致使 `576/1,235`（`46.6%`）候选直接落入负期望区间。
4. **`factor list --arena 5` 缺少 `proposal_id / job_id` 外键**：三大父腿（`A=440, B=469, C=326`）可通过互斥 `field_groups` 实现 **100% 精确归因（`0` 混合）**；父腿内部 `60..67` 细分采用确定性 AST/字段指纹归因并验证 **`4/4` 精确 `accepted_count` 闭环**，但个别跨子题边界的被拒样本可能存在轻量交叉归类。
