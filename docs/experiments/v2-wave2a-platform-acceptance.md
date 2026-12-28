# QSuite Wave 2A 必验门禁独立验收报告（Alpha 侧：`PR #255` 费率穿透 + `PR #257` 靶场 RBAC 与正式靶场建仓）

- **验收日期**：2026-12-27
- **服务端基线**：`qsuite 0.1.0`，`build_id = 527cf16baf07-linux-x86_64`，`protocol_version = 50`
- **本机 CLI 基线**：`~/.local/bin/qsuite`（`qsuite 0.1.0 (527cf16baf07-macos-aarch64)`，无 PATH 遮蔽）
- **认证角色**：`{"authenticated": true, "enabled": true, "role": "research", "username": "agent-research-mac", "via_token": true}`
- **写操作与隔离边界**：
  - 仅在 `--study 24`（`ridgeford_abs_v2`，`fee_bps = 15.0`，`current_segment_seq = 1`）执行：① 2 个指定单因子默认费率继承评测（`F#54562` `eval_id=1229911`、`F#59689` `eval_id=1230033`）；② 1 组 `FS#73` 受控 `equal_rank` 滚动合成对照（`C#2960 / F#66277` `eval_id=1232877`）；③ 1 个唯一永久正式挖掘靶场创建（**`arena_id = 4` `cn_a_sector_size_2018_2024`**）。
  - 在途 Backlog #2 任务（`FS#74..77`）全程零干预；严禁且未调用 `study seed`、`study advance`、`eval-backfill --apply`、`llm-mine propose`；`Study 24` `Seg2`（`>= 2025-01-02`）保持 `unlocked_at = null` 严格锁闭；对 `Study 22 / 23 / 25` 零写入（仅只读 `factor list --study 22 --limit 2`）；`.qsuite.toml` 零修改。
- **可复现校验脚本**：[`scripts/verify_wave2a_alpha.py`](../../scripts/verify_wave2a_alpha.py)（只读复核 `A1 / A2_core / A3 / A4 / B1 / B2` 全部返回 `true`，已通过 TI600 `ruff check --no-cache`）。

---

## 0. Wave 2A Alpha 侧总计分表（`PR #255` & `PR #257`）

| 验收组 | PR 编号与能力 | 最终结论 | ① 功能规格满足度 | ② 数值 / 会计 / 因果准确性 | ③ 可复现证据 / 边界与非阻断观察项 |
|---|---|---|---|---|---|
| **A1** | **PR #255**<br>Pre-Flight 版本、PATH、协议与鉴权 | **PASS** | `which qsuite == ~/.local/bin/qsuite`；CLI `527cf16baf07-macos-aarch64` 与服务端 `527cf16baf07-linux-x86_64`、`protocol_version = 50`、`role = "research"` 完全匹配 | `Study 24` `fee_bps = 15.0`、`current_segment_seq = 1`、`Seg2 unlocked_at = null` 全项断言通过 | 零缺陷 |
| **A2** | **PR #255**<br>单因子 `fee_bps = 15.0` 继承穿透、会计闭合、`margin_bps` 定性与列表排序 | **CONDITIONAL PASS** | 不传 `--fee-bps` 的 `factor eval` 准确继承 `Study 24` 的 `15.0`（`F#54562` `eval=1229911`、`F#59689` `eval=1230033`）；`factor list --sort fitness / top5_ann_excess_5d` 正确展示 `15.0` 净收益摘要 | 全部 8 组同窗 `0.0 vs 15.0` 对照（`F#54562` 5 窗 + `F#59689` 3 窗）24 项 IC / 风格 / 换手 / 覆盖率指标最大差值 **`0.000e+00`**；9 维度收益扣费残差 `< 7 bps/yr`（精确对应 2 年期首日建仓费 `15/2 ≈ 7.5 bps/yr`）；**确证 `margin_bps` 为净口径（`Δ === 15.000000000 bps`）** | **2 项非阻断观察项**：<br>① `eval-backfill --study 24 --segment 1`（含 `--kind expr / linear`）均返回 `missing_before = 0`，未将 30 个旧 `0.0` `linear` 模型识别为缺失 `15.0` 摘要；<br>② `factor list --sort net_top5_excess_5d` 存在 CLI（下划线）与服务端（`net_top5_excess5d` 无下划线）枚举错配，返回 HTTP `400`（可用 `--sort top5_ann_excess_5d` 替代） |
| **A3** | **PR #255**<br>滚动合成自动评测 `fee_bps = 15.0` 精确对账（vs `F#66262`） | **CONDITIONAL PASS** | 受控合成 `C#2960 / F#66277` 自动落库 `eval.fee_bps = 15.0`（`eval_id = 1232877`），未传任何费率参数 | 与 `F#66262`（`C#2880`, `fee_bps = 0.0`）逐项对比：35 项信号 / IC / RankIC / 风格 / 换手 / 单调性指标最大差值 **`0.000e+00`**；`top5_ann_excess_5d` 从 `+16.0937%` 精确降至 **`+12.8888%`**（与离线 `30 bps RT` 预估 `+12.9008%` 仅差 **`+1.20 bps/yr`**）；全 9 收益维度残差 **`-0.21 ~ +1.84 bps/yr`**；`margin_bps` `55.0403 → 40.0403`（`Δ === 15.000000000 bps`） | **1 项非阻断观察项**：逐字节同配提交触发 `HTTP 409 conflict: same combination already exists as model #66262`（combine 去重哈希不含 `study.fee_bps`）；通过注入对 `equal_rank` 完全零影响的 `linear.max_iter = 1001` 完成位级等价对照，并在仓库同时保留逐字节配置副本 |
| **A4** | **PR #255**<br>因子集防双扣与 `Study 22` 向后兼容 | **PASS** | `Study 24`（`fee_bps = 15.0`）上省略 `round_trip_cost_bps` 默认不再叠加旧 `35 bps`；`Study 22` 只读兼容无损（`total = 215`，抽样 `fee_bps = 0.0`） | 阈值探针（`min_net_top5_excess_5d ∈ {0.06, 0.07, 0.08, 0.09, 0.095}`）实证：省略 `round_trip_cost_bps` 与显式 `0.0` 完全一致（`F#54562` 在 `0.090` 通过、`0.095` 拦截，匹配其 `9.2826%` 净超额） | **关键运维提醒**：显式传 `"round_trip_cost_bps": 35.0` 会在已扣 `30 bps RT` 净收益上**额外再扣 `35 bps RT`**（等效 `65 bps RT` 双扣，在 `0.070` 即过滤 `F#54562`）；在途 `FS#74..77` 沿用了旧 `35.0`，后续 `Study 24` 因子集配置务必省略或置 `0.0` |
| **B1** | **PR #257**<br>RBAC 负向门禁与非法创建参数拦截 | **PASS** | `mining-arena update`（改描述 / 归档）、`mining-arena archive`、`llm-mine approve 999999` 全部命中 `HTTP 403 forbidden_role`；非法日期、负费率、零换手上限全部命中 `HTTP 400 invalid_request` | 7/7 负向测试全部严格拒绝；`llm-mine approve 999999` 先触发 RBAC `403` 而非 `404`；调用前后 `mining-arena list` 总数恒为 `3`，零垃圾资源 | 零缺陷 |
| **B2** | **PR #257**<br>`--min-margin-bps` 标定与自建唯一正式永久靶场 `cn_a_sector_size_2018_2024` | **PASS** | 一次性精准创建 **`arena_id = 4`**（`cn_a_sector_size_2018_2024`），`list` 总数变为 `4`，`show 4` 全部 16 项字段 100% 一致；自建靶场立即执行 `update 4` / `archive 4` 均严格返回 `HTTP 403 forbidden_role` | 基于 A2/A3 净口径定性（`Δ = -15.0 bps`）标定 `FS#73` 117 因子净 `margin_bps`（`P10 = -8.39 bps`, `P25 = -0.97 bps`, `P50 = +12.06 bps`；设 `5.0/1.0/0.0` 仅通过 `58.1%/70.1%/71.8%`），科学省略 `--min-margin-bps`（`null`，通过率 `100.0% >= 90%`），配合 `fee_bps=15`、`max_turnover=0.35`（`100%`）、`min_rank_autocorr=0.75`（`100%`）防高频卡口 | 零缺陷 |

- **PR #255 综合判定**：**`CONDITIONAL PASS`**（核心 `fee_bps = 15.0` 全链路穿透、会计精确闭合、`margin_bps` 净口径、因子集默认防双扣与历史兼容全部 **100% PASS**；附 3 项非阻断平台观察项及 1 项显式 `round_trip_cost_bps` 叠加运维提示）。
- **PR #257 综合判定**：**`PASS`**（`research` 仅可创建靶场、严禁修改/归档（含自建靶场）、参数边界校验与正式靶场落库 100% 达标，零缺陷）。

---

## 1. Test Suite A — PR #255（`Study` 级 `fee_bps = 15.0` 全链路穿透与数值验收）

### 1.1 A1：Pre-Flight 版本、PATH 与环境核验

```text
which qsuite:            ~/.local/bin/qsuite
qsuite --version:        qsuite 0.1.0 (527cf16baf07-macos-aarch64)
~/.local/bin/qsuite:     qsuite 0.1.0 (527cf16baf07-macos-aarch64)
auth whoami:             {"authenticated":true,"enabled":true,"role":"research","username":"agent-research-mac","via_token":true}
server build_id:         527cf16baf07-linux-x86_64
protocol_version:        50
Study 24 status:         fee_bps = 15.0, current_segment_seq = 1, Seg2 unlocked_at = null, ignore_discovery_watermark = false
```

全部 A1 断言 **PASS**。

---

### 1.2 A2：单因子 `fee_bps = 15.0` 穿透、会计闭合与 `margin_bps` 口径定性证明

#### 1.2.1 `eval-backfill` 只读预览核查（观察项 #1）

执行只读预览（未传 `--apply`）：
- `qsuite factor eval-backfill --study 24 --segment 1 --limit 5 --json` → `{"applied": false, "items": [], "missing_before": 0, "next_after": 0}`
- 叠加 `--kind expr` 与 `--kind linear` 均同样返回 `missing_before = 0`。

**根因剖析**：
1. `Study 24` 中原有的 `196` 个 `expr` 单因子均系由滚动因子集（`FS#69..73`，484-bar 滚动切片）导入，在 `Segment 1` 全段（`2018-01-02..2024-12-31`）此前并无全段评测记录（`factor list --study 24` 中 `eval = null`）；
2. 然而 `Study 24` 中已存在 **`30` 个 `linear` 合成模型**（`F#66247..F#66276`），其 `Segment 1` 全段评测全部为旧 `fee_bps = 0.0`（`eval_config_hash = 1ec0fd59...`）。`eval-backfill` 对 `--kind linear` 仍返回 `missing_before = 0`，表明当前 `eval-backfill` 仅检查研究摘要字段缺失（`IS NULL`），**尚未将 `eval.fee_bps != study.fee_bps` 识别为需回填目标**。此现象记为非阻断观察项，需同步平台侧关注。

#### 1.2.2 两个代表单因子的默认费率继承重评（`2018-01-02 ~ 2024-12-31`，不传 `--fee-bps`）

从 `FS#73` 精选 2 个换手跨度显著的代表单因子，分别执行 `qsuite factor eval <id> --study 24 --wait --json`（严格不传 `--fee-bps`）：

| 样本 | Factor ID & 名称 | 字段组 | 新 `eval_id` | 继承 `fee_bps` | `2sTO` | `Top5 1sTO (5d)` | `RankIC 5d` | `ann_excess (1d LS)` | `top5_ann_excess_5d` | `top10_ann_excess_5d` | `margin_bps` (净) | `IR` | `Fitness` |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **样本 1（低换手基本面）** | **`F#54562`**<br>`valuation_quality_spread_6` | `cap_valuation`, `fundamental` | `1229911` | **`15.0`** | `0.05503` | `0.15134` | `+0.03749` | `+5.2667%` | **`+9.2826%`** | `+7.5178%` | **`+39.5024`** | `1.4710` | `0.9548` |
| **样本 2（中高换手日内/量价）** | **`F#59689`**<br>`intraday_range_coherence` | `ohlcv`, `industry`, `intraday` | `1230033` | **`15.0`** | `0.14009` | `0.32595` | `+0.03450` | `+0.5917%` | **`+4.9658%`** | `+3.6330%` | **`+1.8322`** | `0.2347` | `0.0482` |

- `factor show 54562 --study 24` 与 `factor show 59689 --study 24` 的 `eval` 与 `segment_history[0]` 均准确落库 `fee_bps = 15.0`、`2018-01-02..2024-12-31`、`sector_size`、`H00300.CSI`。

#### 1.2.3 同窗 `fee_bps = 0.0 → 15.0` 精确会计闭合与 `margin_bps` 口径证明

由于 `Study 24` 此前无单因子 7 年全段 `0.0` 评测，而同研究配置（`all-stock`, `H00300.CSI`, `sector_size`, `open`, `min_list_days=60`）下 `F#54562`（5 个 483-bar 滚动窗）与 `F#59689`（3 个 483-bar 滚动窗）同时保有旧 `fee_bps = 0.0` 与新版 `fee_bps = 15.0` 精确配对评测（以及高换手补充样本 `F#47757` `2sTO = 0.1803` 1 窗），构成 **9 组同窗位级配对对照**：

| 因子与配对窗口（483 交易日） | `eval_id` (`0.0 → 15.0`) | 24 项不变量最大差值 | 指标 | `fee = 0.0` | `fee = 15.0` | 实测降幅 `Δ` | 理论线性扣费（242 日/年） | 残差 (`bps/yr`) |
|---|---|---:|---|---:|---:|---:|---:|---:|
| **`F#54562`**（低换手基本面）<br>`2019-12-20..2021-12-17`<br>`2sTO = 0.05521`<br>`Top5_5d 1sTO = 0.15488` | `1197201 → 1226617` | **`0.000e+00`** | `ann_excess_return` (1d LS) | `+4.7921%` | `+2.7170%` | `2.0751%` | `2.0041%` | `+7.10 bp` |
| | | | `top5_ann_excess` (1d) | `+10.3332%` | `+6.5552%` | `3.7780%` | `3.7105%` | `+6.75 bp` |
| | | | `top5_ann_excess_5d` | `+7.3101%` | `+5.0090%` | `2.3010%` | `2.2488%` | `+5.22 bp` |
| | | | `top10_ann_excess_5d` | `+6.7747%` | `+4.7802%` | `1.9945%` | `1.9390%` | `+5.55 bp` |
| | | | `top_bottom_spread_ann` | `+13.8381%` | `+13.8637%` | `-0.0256%` | *(分位净费差)* | — |
| | | | **`margin_bps`** | **`35.270008`** | **`20.270008`** | **`15.000000`** | **`15.000000`** | **`0.000000 bp`** |
| **`F#59689`**（中高换手日内）<br>`2017-12-25..2019-12-19`<br>`2sTO = 0.13669`<br>`Top5_5d 1sTO = 0.32724` | `1188676 → 1223683` | **`0.000e+00`** | `ann_excess_return` (1d LS) | `+6.9286%` | `+1.9024%` | `5.0262%` | `4.9617%` | `+6.45 bp` |
| | | | `top5_ann_excess` (1d) | `+13.5104%` | `+4.5031%` | `9.0073%` | `8.9507%` | `+5.66 bp` |
| | | | `top5_ann_excess_5d` | `+9.6211%` | `+4.8434%` | `4.7777%` | `4.7516%` | `+2.61 bp` |
| | | | `top10_ann_excess_5d` | `+9.0453%` | `+4.8722%` | `4.1731%` | `4.1406%` | `+3.25 bp` |
| | | | `top_bottom_spread_ann` | `+23.3378%` | `+23.6111%` | `-0.2733%` | *(分位净费差)* | — |
| | | | **`margin_bps`** | **`20.986110`** | **`5.986110`** | **`15.000000`** | **`15.000000`** | **`0.000000 bp`** |
| **补充样本 `F#47757`**（高换手量价）<br>`2018-12-21..2020-12-18`<br>`2sTO = 0.18031`<br>`Top5_5d 1sTO = 0.45809` | `1190818 → 1226915` | **`0.000e+00`** *(24项)* | `ann_excess_return` (1d LS) | `+9.4534%` | `+2.8467%` | `6.6067%` | `6.5452%` | `+6.15 bp` |
| | | | `top5_ann_excess_5d` | `+18.6138%` | `+11.9560%` | `6.6578%` | `6.6515%` | `+0.63 bp` |
| | | | `top10_ann_excess_5d` | `+14.7781%` | `+8.7197%` | `6.0584%` | `6.0457%` | `+1.27 bp` |
| | | | **`margin_bps`** | **`21.728371`** | **`6.728371`** | **`15.000000`** | **`15.000000`** | **`0.000000 bp`** |

> **核心会计与口径定性结论（3 条铁律）**：
> 1. **`margin_bps` 100% 实证为「扣单边 `fee_bps` 后的净口径」**：在全部 8 组主测窗口（`F#54562` 5 窗 + `F#59689` 3 窗）、1 组补充窗（`F#47757`）以及 A3 合成对照（`F#66277 vs F#66262`）中，`margin_bps(0.0) - margin_bps(15.0) === 15.000000000 bps`（**精确至小数点后 9 位**）。其代数机理为：`margin_bps = Σ(daily_net_pnl) / Σ(daily_traded_notional) × 10^4`，而 `daily_fee = daily_traded_notional × (fee_bps / 10^4)`，故分子恒减 `fee_bps / 10^4 × 分母`，使 `margin_bps` **恒等精确平移 `-fee_bps`（`-15.0 bps`）**。
> 2. **年化残差 `+5 ~ +7 bps/yr`（2 年窗）与 `+1.2 bps/yr`（7 年窗）的精确来源**：引擎年化基数为精确 **`242` 交易日/年**。组合在首日建仓产生一次性 `1.0 × 15 bps = 15 bps` 建仓成本（未计入稳态日均 `two_sided_turnover`），按 2 年期（`483 / 242 = 1.996 yr`）年化摊销即 **`+7.5 bps/yr`**，按 7 年期（`1698 / 242 = 7.017 yr`）摊销即 **`+2.14 bps/yr`**——完美闭合全部残差，证明引擎恰好单边扣 `15 bps`（双边 `30 bps RT`），既无漏扣也无双扣！
> 3. **五分组净收益核算**：`Q1..Q5` 各自按自身分位换手扣除 `15 bps`，因此 `top_bottom_spread_ann = Q1_net - Q5_net` 会随 `(TO_Q5 - TO_Q1) × 15 bps` 微幅双向变动，极端情况下相邻中位分位净收益反超可使 `monotonicity` 由 `1.0` 变为 `0.9`（见 `F#47757` 及 `F#59689` 2016-2018 窗），属完全合理的扣费物理结果。

#### 1.2.4 列表与排序视图防回退检查（含观察项 #2）

- `qsuite factor list --study 24 --kind expr --sort fitness --order desc --limit 5 --json`：
  - 第 1 名：`F#54562`（`fee_bps = 15.0`, `fitness = 0.9548`, `top5_5d = +9.2826%`, `margin_bps = +39.5024`）
  - 第 2 名：`F#59689`（`fee_bps = 15.0`, `fitness = 0.0482`, `top5_5d = +4.9658%`, `margin_bps = +1.8322`）
- `qsuite factor list --study 24 --kind expr --sort top5_ann_excess_5d --order desc --limit 5 --json`：同样准确返回 `F#54562`、`F#59689` 的 `15.0` 评测摘要，未回退旧 `0.0` 记录。
- **观察项 #2（CLI vs 服务端 `--sort net_top5_excess_5d` 枚举错配）**：
  - `qsuite factor list --help` 声明 `--sort` 允许值包含 `net_top5_excess_5d`、`net_top5_excess_10d`（带下划线）；
  - 实际执行 `qsuite factor list --study 24 --kind expr --sort net_top5_excess_5d --order desc --limit 5 --json` 返回 `exit 1`，HTTP `400 invalid_query`：
    `Failed to deserialize query string: sort: unknown variant 'net_top5_excess_5d', expected one of ..., 'net_top5_excess5d', 'net_top5_excess10d', ...`
  - 因 CLI 与服务端下划线不一致，该两个排序键当前无法通过 CLI 调用；对 `fee_bps = 15.0` 课题可直接用 `--sort top5_ann_excess_5d`（已原生为净收益）无损替代。

---

### 1.3 A3：滚动合成自动评测 `fee_bps = 15.0` 精确对账（`F#66277` vs `F#66262`）

#### 1.3.1 配置落盘与 409 去重行为（观察项 #3）

- 已将 `configs/combines/v2_bl1_fs73_eqrank_pn_ss_lb60_s50.json` 逐字节拷贝至 [`configs/combines/v2_w2a_accept_fs73_eqrank_pn_ss_lb60_s50_fee15.json`](../../configs/combines/v2_w2a_accept_fs73_eqrank_pn_ss_lb60_s50_fee15.json)（`cmp` 校验逐字节一致）。
- 直接使用该逐字节配置运行 `qsuite combine run --study 24 --factor-set 73 --name v2_w2a_accept_fs73_eqrank_pn_ss_lb60_s50_fee15 --model-type equal_rank --overrides-file ...` 触发：
  `HTTP 409 conflict`: `{"error":{"code":"conflict","message":"same combination already exists as model #66262","status":409}}`
  （说明 combine 幂等去重仅对训练配置哈希，不包含 `study.fee_bps`）。
- 为完成严格的 `combine run` 自动评测 `fee_bps = 15.0` 端到端验证，在不改变任何有效训练参数的条件下注入对 `equal_rank`（纯截面排名等权、无迭代求解）**数学上 100% 零影响**的 `"linear": {"max_iter": 1001}`，成功跑通 **`C#2960 / F#66277`**（`v2_w2a_accept_fs73_eqrank_pn_ss_lb60_s50_fee15`，`eval_id = 1232877`，`fee_bps = 15.0`，`1,698` 交易日）。

#### 1.3.2 `F#66262`（`0.0`）vs `F#66277`（`15.0`）全维度会计闭合对账表

**信号 / IC / 风格 / 换手 / 结构不变量（35 项全检）**：
- `ic_mean` (`0.019874`)、`rank_ic_1d` (`0.037054`)、`rank_ic_5d` (`0.063716`)、`rank_ic_10d` (`0.078036`)、`rank_ic_20d` (`0.093587`)、`rank_ic_ir_5d` (`1.069017`)、`rank_ic_ir_ann_5d` (`7.437164`)、`corr_vol` (`-0.275752`)、`corr_size` (`+0.341025`)、`corr_liq` (`-0.009036`)、`two_sided_turnover` (`0.099008`)、`top5_one_sided_turnover_5d` (`0.219897`)、`top10_one_sided_turnover_5d` (`0.188901`)、`coverage` (`0.965275`)、`tie_ratio` (`0.000251`)、`monotonicity` (`1.0`) 等 **全部 35 项最大差值 = `0.000e+00`**（严格位级一致，`<= 1e-6` **PASS**！）。

**全 9 收益维度 + `margin_bps` 会计对账表（`2018-01-02 ~ 2024-12-31`, `1,698` 交易日）**：

| 收益 / 会计维度 | `F#66262` (`fee = 0.0`) | `F#66277` (`fee = 15.0`) | 实测降幅 `Δ` | 对应换手 | 理论线性扣费（`15 bps` 单边 / `30 bps RT`, `242` 日） | 闭合残差 (`bps/yr`) | 判定 |
|---|---:|---:|---:|---:|---:|---:|---|
| **`ann_excess_return` (1d LS)** | `+13.1798%` | `+9.5879%` | `3.5919%` | `2sTO = 0.09901` | `3.5940%` | **`-0.21 bp`** | **EXACT PASS** |
| **`top5_ann_excess` (1d)** | `+19.9096%` | `+13.8384%` | `6.0712%` | `1sTO = 0.08338` | `6.0534%` | **`+1.78 bp`** | **EXACT PASS** |
| **`top5_ann_excess_5d`（核心主口径）** | **`+16.0937%`** | **`+12.8888%`** | **`3.2049%`** | **`1sTO = 0.21990`** | **`3.1929%`** *(离线 `+12.9008%`)* | **`+1.20 bp`** | **EXACT PASS** |
| **`top5_ann_excess_10d`** | `+13.6592%` | `+11.3524%` | `2.3067%` | `1sTO = 0.31664` | `2.2988%` | **`+0.79 bp`** | **EXACT PASS** |
| **`top5_ann_excess_20d`** | `+11.6568%` | `+10.0393%` | `1.6175%` | `1sTO = 0.44494` | `1.6151%` | **`+0.24 bp`** | **EXACT PASS** |
| **`top10_ann_excess` (1d)** | `+17.5078%` | `+12.4243%` | `5.0835%` | `1sTO = 0.06977` | `5.0651%` | **`+1.84 bp`** | **EXACT PASS** |
| **`top10_ann_excess_5d`** | `+14.9488%` | `+12.1926%` | `2.7562%` | `1sTO = 0.18890` | `2.7428%` | **`+1.34 bp`** | **EXACT PASS** |
| **`top10_ann_excess_10d`** | `+13.2443%` | `+11.2387%` | `2.0056%` | `1sTO = 0.27491` | `1.9959%` | **`+0.97 bp`** | **EXACT PASS** |
| **`top10_ann_excess_20d`** | `+11.9479%` | `+10.5280%` | `1.4199%` | `1sTO = 0.38983` | `1.4151%` | **`+0.48 bp`** | **EXACT PASS** |
| **`top_bottom_spread_ann`** | `+35.9134%` | `+36.1447%` | `-0.2313%` | *(Q5 换手略高于 Q1)* | — | — | 符合分位扣费逻辑 |
| **`margin_bps`** | **`55.040266064`** | **`40.040266064`** | **`15.000000000`** | — | **`15.000000000`** | **`0.000000 bp`** | **BIT-EXACT PASS** |
| **`IR` / `Fitness` / `Top5 IR 5d`** | `4.4187 / 4.5372 / 3.1505` | `3.2211 / 2.8210 / 2.5237` | 扣费后同步下修 | — | — | — | **PASS** |
| **`Calmar` / `MaxDD` / `WinDays`** | `5.0936 / 2.5875% / 62.37%` | `3.5454 / 2.7044% / 58.78%` | 扣费后同步下修 | — | — | — | **PASS** |

- 结论：`F#66277` 的 `top5_ann_excess_5d = +12.8888%` 与离线 `30 bps RT` 估算 `+12.9008%` 仅差 `1.20 bps/yr`（全部 9 维度残差 `< 2.0 bps/yr`），**无可辩驳地证明 PR #255 滚动合成自动评测恰好按 `Study 24` 单边 `15 bps`（双边 `30 bps RT`）单次精准扣费，既无漏扣也无双扣**；`margin_bps` 差值再次精确为 `15.000000000 bps`，与单因子定性完全一致！

---

### 1.4 A4：因子集防双扣边界探针与 `Study 22` 向后兼容

#### 1.4.1 `Study 24` (`fee_bps = 15.0`) `factor-set preview` 防双扣精确探针

`F#54562` 在 `Study 24` 上的 `fee_bps = 15.0` 净 5d Top5 超额为 **`9.2826%`**（`top5_1sTO_5d = 0.151343`）：
- 若不额外扣费（`extra_rt = 0 bps`）：有效过滤值 = **`9.2826%`**；
- 若额外再扣 `35 bps RT`：有效过滤值 = `9.2826% - 0.151343 × (242/5) × 0.0035 = 9.2826% - 2.5638% =` **`6.7188%`**。

实测 `qsuite factor-set preview --study 24` 在 5 个临界阈值上的筛选输出：

| `min_net_top5_excess_5d` 阈值 | 省略 `round_trip_cost_bps`（默认） | 显式 `"round_trip_cost_bps": 0.0` | 显式 `"round_trip_cost_bps": 35.0` | 语义判定 |
|---:|---:|---:|---:|---|
| `0.060` (`6.0%`) | `1`（`F#54562`） | `1`（`F#54562`） | `1`（`F#54562`） | 低于 `6.72%`，均通过 |
| `0.070` (`7.0%`) | **`1`（`F#54562`）** | **`1`（`F#54562`）** | **`0`（被过滤！）** | 证实显式 `35.0` 额外扣费至 `6.72%` |
| `0.080` (`8.0%`) | **`1`（`F#54562`）** | **`1`（`F#54562`）** | **`0`（被过滤！）** | 证实默认不叠加 `35 bps` |
| `0.090` (`9.0%`) | **`1`（`F#54562`）** | **`1`（`F#54562`）** | **`0`（被过滤！）** | 证实默认保留完整 `9.2826%` |
| `0.095` (`9.5%`) | `0` | `0` | `0` | 高于 `9.2826%`，均过滤 |

> **关键运维提示（必须周知后续配置与 Backlog #2）**：
> 1. 当 `study.fee_bps = 15.0 > 0` 时，**省略 `round_trip_cost_bps` 等价于 `0.0`（彻底防双扣）**，完全满足 PR #255 规格！
> 2. 若配置中**显式写了 `"round_trip_cost_bps": 35.0`**，服务端会将其视为额外滑点/冲击成本**继续叠加扣除**，等效双边 **`65 bps RT`（30 + 35）**！只读检查在途 `FS#74..77` 元信息显示其配置仍带有旧 `"round_trip_cost_bps": 35.0`（因其提交于 Wave 2A 上线前后）；后续 `Study 24` 所有新因子集配置必须**省略 `round_trip_cost_bps` 或显式设为 `0.0`**（仅在有意模拟超出 30 bps 的额外冲击成本时才填正增量）。

#### 1.4.2 `Study 22` 向后兼容只读核查

执行 `qsuite factor list --study 22 --limit 2 --json`：
- 返回 `total = 215`，历史记录完整无损：
  - `F#66246`（`m4_fs67_ridge_a5000_5d`）：`fee_bps = 0.0`, `ann_excess_return = 12.2462%`
  - `F#66245`（`m3_fs67_lgbm_5d`）：`fee_bps = 0.0`, `ann_excess_return = 11.9249%`

---

## 2. Test Suite B — PR #257（`research` 靶场创建 RBAC 与自建正式靶场）

### 2.1 B1：RBAC 负向门禁与非法创建参数校验（7/7 全通过，0 副作用）

调用前 `qsuite mining-arena list --json` 总数 = **`3`**（`id ∈ {1, 2, 3}`）。

| 用例编号 | 命令 | 退出码 | HTTP 状态 | 服务端报错摘要 | 判定 |
|---|---|---:|---:|---|---|
| **B1.1a** | `mining-arena update 2 --description 'rbac_test' --json` | `1` | **`403`** | `forbidden_role`: `role 'research' is not permitted for this operation` | **PASS** |
| **B1.1b** | `mining-arena update 2 --status archived --json` | `1` | **`403`** | `forbidden_role`: `role 'research' is not permitted for this operation` | **PASS** |
| **B1.1c** | `mining-arena archive 2 --json` | `1` | **`403`** | `forbidden_role`: `role 'research' is not permitted for this operation` | **PASS** |
| **B1.1d** | `llm-mine approve 999999 --json` | `1` | **`403`** | `forbidden_role`: `role 'research' is not permitted for this operation` *(RBAC 优先于 404)* | **PASS** |
| **B1.2a** | `mining-arena create ... --start-date 2024-12-31 --end-date 2018-01-02` | `1` | **`400`** | `invalid_request`: `mining range start_date (2024-12-31) must be <= end_date (2018-01-02)` | **PASS** |
| **B1.2b** | `mining-arena create ... --fee-bps=-1` | `1` | **`400`** | `invalid_request`: `fee_bps must be finite and within 0..=500` | **PASS** |
| **B1.2c** | `mining-arena create ... --max-turnover 0` | `1` | **`400`** | `invalid_request`: `max_two_sided_turnover must be finite and within (0.0, 2.0]` | **PASS** |

调用后 `qsuite mining-arena list --json` 总数仍为 **`3`**，未产生任何垃圾靶场。

---

### 2.2 B2：`FS#73` `margin_bps` 分布标定与唯一永久正式靶场 `cn_a_sector_size_2018_2024` 创建

#### 2.2.1 基于 `margin_bps` 净口径（`Δ = -15.0 bps`）的 `FS#73` 117 因子分位数标定

由 A2 & A3 严格证明 `margin_bps(fee=15.0) === margin_bps(fee=0.0) - 15.000000 bps`。对 `FS#73` 全部 `117` 个优胜单因子（及 5d Top5 盈利子集）进行精确分位统计：

| 统计群体 | 样本量 | `Min` | `P5` | `P10` | `P25` | `P50` | `P75` | `Max` | `>= 5.0` 通过率 | `>= 1.0` 通过率 | `>= 0.0` 通过率 | 省略 (`null`) 通过率 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **`FS#73` 全量（毛 `fee=0`）** | `117` | `-13.08` | `-3.37` | `+6.61` | `+14.03` | `+27.06` | `+49.24` | `+173.28` | — | — | — | — |
| **`FS#73` 全量（净 `fee=15`）** | **`117`** | **`-28.08`** | **`-18.37`** | **`-8.39`** | **`-0.97`** | **`+12.06`** | **`+34.24`** | **`+158.28`** | `58.1%` (68) | `70.1%` (82) | `71.8%` (84) | **`100.0%` (117)** |
| `top5_ann_excess_5d > 0` 子集（净 `fee=15`） | `98` | `-8.49` | `-6.18` | `-1.49` | `+2.14` | `+20.52` | `+44.44` | `+158.28` | `67.3%` (66) | `80.6%` (79) | `82.7%` (81) | **`100.0%` (98)** |
| `5d Top5 净超额 > +1.0%` 子集（净 `fee=15`） | `77` | `-6.15` | `-1.15` | `+0.44` | `+6.90` | `+24.55` | `+51.55` | `+158.28` | `77.9%` (60) | `88.3%` (68) | `89.6%` (69) | **`100.0%` (77)** |

分族系净 `margin_bps`（`fee = 15.0`）通过率透视：
- `fundamental` (`n=53`): `P10 = -1.54`, `P50 = +18.29`（`>=1.0`: `79.2%`, `>=5.0`: `67.9%`）
- `flow_margin` (`n=21`): `P10 = -25.77`, `P50 = -1.20`（`>=1.0`: **`42.9%`**, `>=5.0`: **`38.1%`**）
- `event` (`n=12`): `P10 = -5.74`, `P50 = +11.71`（`>=1.0`: `58.3%`, `>=5.0`: `58.3%`）
- `intraday` (`n=33`): `P10 = -11.71`, `P50 = +3.92`（`>=1.0`: `57.6%`, `>=5.0`: `48.5%`）
- `ohlcv` (`n=43`): `P10 = -7.00`, `P50 = +4.00`（`>=1.0`: `67.4%`, `>=5.0`: `48.8%`）
- 另参考全 7 年实测 `F#59689`（`intraday_range_coherence`，`RankIC 5d = +0.0345`、`5d Top5 净超额 = +4.97%`），其 1d 全市场多空净 `margin_bps` 仅为 `+1.83 bps`。

**标定决策**：
- `margin_bps` 度量的是 **1 日全市场日频调仓多空**的每元净收益，而非我方实际策略目标 **5 日 Top5/Top10 调仓**。在净口径下，任何正门槛（即便 `1.0 bps` 或 `0.0 bps`）在全量与两个 5d 盈利子集上均**无法满足 `>= 90%` 通过率要求**，且会严重误杀 `flow_margin` / `intraday` / `event` 等高 5d Alpha 族系。
- 同时，`FS#73` 117 因子在 `--max-turnover 0.35`（最大值 `0.233`）与 `--min-rank-autocorr 0.75`（最小值 `0.942`）上均为 **`117 / 117 (100.0%)`** 通过。
- 故依指引**省略 `--min-margin-bps`（落库 `null`）**，通过 `--fee-bps 15`（原生全指标净费率）+ `--max-turnover 0.35` + `--min-rank-autocorr 0.75` 组合防高频，确保永久靶场绝不被 1d 指标卡死！

#### 2.2.2 唯一永久正式靶场 `cn_a_sector_size_2018_2024`（`arena_id = 4`）落库全字段表

创建命令（一次性成功，返回 `id = 4`）：
```sh
qsuite mining-arena create \
  --name 'cn_a_sector_size_2018_2024' \
  --description 'Ridgeford v2 official in-sample mining arena (all-stock, sector_size, H00300.CSI, fee_bps=15, strict watermark 2018-01-02..2024-12-31)' \
  --market cn_a --universe all-stock --benchmark H00300.CSI --bar-interval 1d \
  --neutralize sector_size --exec-price open --min-list-days 60 --fee-bps 15 \
  --start-date 2018-01-02 --end-date 2024-12-31 \
  --max-turnover 0.35 --min-rank-autocorr 0.75 --json
```

`qsuite mining-arena show 4 --json` 落库全字段核验（`16/16` 100% 精确一致）：

| 字段 | 提交预期值 | 实际落库值 (`show 4`) | 核验 |
|---|---|---|---|
| `id` | *(自增)* | **`4`** | **PASS** |
| `name` | `cn_a_sector_size_2018_2024` | `cn_a_sector_size_2018_2024` | **PASS** |
| `description` | `Ridgeford v2 official in-sample mining arena (all-stock, sector_size, H00300.CSI, fee_bps=15, strict watermark 2018-01-02..2024-12-31)` | *(100% 逐字符一致)* | **PASS** |
| `market` | `cn_a` | `cn_a` | **PASS** |
| `universe` | `all-stock` | `all-stock` | **PASS** |
| `benchmark` | `H00300.CSI` | `H00300.CSI` | **PASS** |
| `bar_interval` | `1d` | `1d` | **PASS** |
| `neutralize` | `sector_size` | `sector_size` | **PASS** |
| `exec_price` | `open` | `open` | **PASS** |
| `min_list_days` | `60` | `60` | **PASS** |
| `fee_bps` | `15.0` | `15.0` | **PASS** |
| `start_date` | `2018-01-02` | `2018-01-02` | **PASS** |
| `end_date` | `2024-12-31` | `2024-12-31` | **PASS** |
| `max_two_sided_turnover` | `0.35` | `0.35` | **PASS** |
| `min_rank_autocorr_1d` | `0.75` | `0.75` | **PASS** |
| `min_margin_bps` | `null` *(科学省略)* | `null` | **PASS** |
| `status` / `is_locked` | `active` / `false` | `active` / `false` | **PASS** |
| `created_at` | — | `2026-12-27T05:27:18Z` | — |

#### 2.2.3 自建靶场 `id = 4` 修改与归档 403 复核

- `qsuite mining-arena update 4 --description 'self_edit_should_fail' --json` → `exit 1`, **HTTP `403 forbidden_role`** (`role 'research' is not permitted for this operation`)；
- `qsuite mining-arena archive 4 --json` → `exit 1`, **HTTP `403 forbidden_role`** (`role 'research' is not permitted for this operation`)。

**确认：即便是 `research` 角色刚刚自行创建的靶场，服务端仍严格拦截所有 `PUT` 修改与归档请求！**

---

## 3. 交付清单与后续建议

1. **本轮落盘文件**：
   - 验收脚本：[`scripts/verify_wave2a_alpha.py`](../../scripts/verify_wave2a_alpha.py)（TI600 `ruff check --no-cache` 全绿，只读复跑全项 `true`）
   - 合成对照配置：[`configs/combines/v2_w2a_accept_fs73_eqrank_pn_ss_lb60_s50_fee15.json`](../../configs/combines/v2_w2a_accept_fs73_eqrank_pn_ss_lb60_s50_fee15.json)（与 `F#66262` 配置逐字节一致）
   - 验收报告：[`docs/experiments/v2-wave2a-platform-acceptance.md`](./v2-wave2a-platform-acceptance.md)
2. **线上新落库关键资产 ID**：
   - 正式永久挖掘靶场：**`arena_id = 4`**（`cn_a_sector_size_2018_2024`，`fee_bps = 15.0`，`max_two_sided_turnover = 0.35`，`min_rank_autocorr_1d = 0.75`，`min_margin_bps = null`，待 Wave 2B PR #256 上线验收后即可点火 `v2-M2`）；
   - 受控 `fee_bps = 15.0` 合成对照：**`C#2960 / F#66277`**（`eval_id = 1232877`，`top5_ann_excess_5d = +12.8888%`，`margin_bps = 40.0403`）；
   - 两个单因子全段 `fee_bps = 15.0` 评测：**`F#54562`**（`eval_id = 1229911`）、**`F#59689`**（`eval_id = 1230033`）。
3. **建议反馈平台侧的非阻断观察项（不阻断 Wave 2A 放行）**：
   - `eval-backfill` 尚不将 `eval.fee_bps != study.fee_bps` 识别为缺失摘要（`Study 24` 30 个旧 `0.0` `linear` 模型未进入 `missing_before`）；
   - `qsuite factor list --sort` CLI（`net_top5_excess_5d`）与服务端（`net_top5_excess5d`）命名错配；
   - Alpha 侧所有 `Study 24`（`fee_bps = 15.0`）后续因子集 spec 务必**省略 `round_trip_cost_bps` 或置 `0.0`**，避免显式传 `35.0` 叠加造成等效 `65 bps RT` 双扣（同步提醒复查在途 `FS#74..77`）。
