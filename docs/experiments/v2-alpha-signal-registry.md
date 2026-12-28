# Ridgeford `v2` 上游 Alpha 信号登记与门禁裁决台账（全谱 v2.5，`FS#69..122`）

- **文档版本**：v2.5（Offline-16 增补 Arena 5 Phase 2B-AB `6002944` 全谱 `FS#117..122` / `C#4793..4803` / 纯 CSI 800 三腿正交与分散化表 / `A5-H1`–`A5-H2` 与在途 `Backlog #12B` 引注；承接 v2.4 全谱 `FS#98..116` 及 v2.3 全谱 `FS#69..97`、`F#66247..70804`）
- **交付日期**：2026-12-28
- **适用课题与数据范围**：`Study 24`（`ridgeford_abs_v2`），严格限定 Segment 1 样本内（`2018-01-02..2024-12-31`，`1,698` 个交易日）；`all-stock` / `H00300.CSI` / `sector_size` / `exec_price = open` / `min_list_days = 60` / `fee_bps = 15.0`。
- **盲态与零算力合规声明**：
  - `Segment 2`（`2025-01-02 ~ 最新`）全程严格 `LOCKED`，严禁查询或写入任何 `>= 2025-01-01` 样本外结果；
  - 本台账全部指标 100% 溯源至本分支既有样本内实验报告、严格只读 `git show` 核验报告与只读 `qsuite factor-set show --study 24` / `qsuite factor show --study 24` 核验值（零 `qworker`、零写操作、零 `Arena 1/3` 读取、零 Wave 6 CLI、零 `"eval"` / `"evals"` 原始载荷、零个人路径或凭证）。
- **核心互链**：
  - 正式 LLM 挖掘工程手册：[docs/design/ridgeford-v2-llm-mining-playbook.md](../design/ridgeford-v2-llm-mining-playbook.md)
  - 自动化门禁裁决工具：[scripts/check_ec35cb2_longonly_gate.py](../../scripts/check_ec35cb2_longonly_gate.py)
  - 离线确定性回归套件：[tests/test_ec35cb2_longonly_gate.py](../../tests/test_ec35cb2_longonly_gate.py)
  - 关联实验报告：[v2-m1](./v2-m1-cross-family-factor-sets.md)、[v2-m1.5](./v2-m15-alpha-recovery-ablation.md)、[v2-backlog1](./v2-backlog1-post-neutralize-frontier.md)、[v2-backlog2](./v2-backlog2-family-sleeves.md)、[v2-m2-96gems](./v2-m2-96gems-ast-playbook.md)、[v2-m2-wave4](./v2-m2-wave4-audit-and-wave5-calibration.md)、[v2-m2-wave5r2](./v2-m2-wave5r2-audit-and-f6-f7-verdict.md)、[v2-m2-5wave-arena5](./v2-m2-5wave-arena5-validation-and-dedup-audit.md)、[v2-m2-csi800-arena5-w1](./v2-m2-csi800-arena5-wave1-audit-and-study24.md)

---

## 1. 现役双冠冻结清单（Active Champions & `v2.2.0-pre` 实盘锚）

下游 `v2.2.0-pre` 当前维持 **双槽位现役双冠 + `vol_ortho=0, fmin=1250`** 组合基线，两腿底层因子集 `FS#85 ∩ FS#80 = 0`（`Jaccard = 0.000`）：

| 角色 | FactorSet (`Combine`) | 冻结因子 ID | `post_neutralize` | `fee` | `Top5_5d` | `Top10_5d (IR)` | `Top10_20d (IR)` | `IR` | `y2022` | `corr_vol` | `corr_size` | `corr_liq` | `to10_5d` | 轨道 A | `F11 / ec35cb2` 裁决 |
|---|---|---:|---|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|:---:|---|
| **现役慢腿冠军** (`alpha`) | `FS#85` (`C#3260`) | **`F#68490`** | `ss/lb=60/s=0.20` | `15.0` | **`+9.28%`** | `+8.16% (1.76)` | `+7.17% (1.56)` | `2.835` | **`+6.19%`** | `-0.2283` | `+0.4108` | `+0.1429` | `0.1286` | **PASS** | **基准线 PASS** / 升级线待提升 `slow_corr_size_upgrade`（`+0.4108 < +0.435`） |
| **现役快腿冠军** (`alpha_b`) | `FS#80` (`C#3111`) | **`F#66308`** | `ss/lb=60/s=0.50` | `15.0` | **`+10.49%`** | **`+9.33% (1.61)`** | **`+8.74% (1.47)`** | `2.267` | **`+6.92%`** | `-0.2497` | **`+0.3705`** | `+0.0166` | `0.1632` | **PASS** | **`fast_leg` 全硬线 PASS** |
| **零重叠第三腿** (`alpha_c`) | — | *空缺* | — | — | — | — | — | — | — | — | — | — | — | — | `FS#81..97` 全部 `flow_event` 候选均被 `third_ir / third_top10_5d` 拦截，待 `Arena 5 (5d)` 补库 |

- **下游 `v2.2.0-pre` 实盘回测锚（`vol_ortho=0, fmin=1250`）**：
  - **`BT#2332` (`h50`)**：年化 **`13.57%`** / `MDD` **`10.28%`** / `Sharpe` **`1.131`** / `Calmar` **`1.320`**；
  - **`BT#2331` (`h40`)**：年化 **`14.48%`** / `MDD` **`11.80%`** / `Sharpe` **`1.091`**。
- **交接防重声明**：`F#68490` 与 `F#66308` 均已内置 `post_neutralize(style="vol", controls="sector_size", lookback_days=60)`，下游必须保持 `vol_ortho = 0`（严禁双重去波）。
- **H30 实盘反馈与双冠锁死结论（`BT#2376–2397`）**：
  - **`C1b BT#2380`**（`68490 / 66308 / 70808` 权重 `30 / 45 / 25`，`CONSTITUENT_MATCHED U_sat=35% h=80%`）：空单 `IF` 推至 **`39.83%`**、`MaxDD` 压至 **`8.72%`**、`Calmar` 升至 **`1.385`**、换手降至 `3.52x`，但 **`CAGR = 12.08%`**（`SHRUNK_MINVAR 12.62% / 13.56%` 低于现役）；
  - **`F#71184`（`C2 BT#2385`）**：虽样本内 `IR = 3.027`，但沪深 300 桶内年化从 **`18.02%` 跌至 `12.56%`**，全面逊于现役慢冠 `F#68490`；
  - **放宽 `U_sat > 35%`（`BT#2396 / 2397`）**：仅微增年化却将回撤扩至 **`10.59%–11.51%`**；
  - **现役双冠锁死状态**：`[F#68490, F#66308]`（`vol_ortho=0, fmin=1250`）保持锁死；纯 CSI 800 快日内挑战者 `F#72079`（`FS#116`, `C#3840`）已移交林溪做 **H31a 单变量诊断替换 `F#66308`**（不叠加）。

---

## 2. 双轨记账与 `F11 / ec35cb2` 分角色纯多头四硬线规格

全部上游候选必须先经 [scripts/check_ec35cb2_longonly_gate.py](../../scripts/check_ec35cb2_longonly_gate.py) 执行确定性自动化判定，未通过任一硬线一律在台账内标记 `INTERCEPT`，不推下游占用回测自由度。

| 门禁层级 / 角色 | 精确门禁键（`failed_gates`） | 硬性阈值契约 | 说明与设计依据 |
|---|---|---|---|
| **轨道 A 三硬门禁**（全角色） | `track_a_corr_vol` | `\|corr_vol\| <= 0.25` | 轨道 B（`\|corr_vol\| > 0.25`）仅作研究对照 |
| | `track_a_corr_size` | `corr_size >= +0.32` | 抑制微盘暴露，对齐实盘容量底座 |
| | `track_a_to10_5d` | `to10_5d <= 0.18` | 控制 `15 bps` 单边真实摩擦损耗 |
| **`slow_leg`**（慢基本面盾） | `slow_top5_5d` / `slow_top10_5d` / `slow_top10_20d` | `>= 9.0%` / `>= 8.0%` / `>= 7.0%` | 拦截纯多头头部收益弱于现役慢冠的候选 |
| | `slow_y2022_excess` | `>= 5.8%` | 守住 `2022` 熊市防御底线 |
| | `slow_corr_size_upgrade` | `corr_size >= +0.435` | 区分基准锚 `F#68490`（`+0.4108` `baseline PASS`）与升级替换线（`upgrade INTERCEPT`） |
| | `slow_cross_leg_vs_fast` | `top200_overlap_vs_fast <= 0.17` OR `corr_vs_fast <= 0.28` | 与快腿拉开持仓差异；未提供跨腿输入时记入 `pending_checks`（`--require-cross-leg` 下 fail-closed） |
| **`fast_leg`**（快日内引擎） | `fast_top5_5d` / `fast_top10_5d` / `fast_top10_5d_ir` | `>= 9.5%` / `>= 8.8%` / `>= 1.50` | 对标现役快冠 `F#66308` 头部纯多头弹性 |
| | `fast_top10_20d` / `fast_top10_20d_ir` | `>= 8.0%` / `>= 1.35` | 防止短窗过拟合、确保 20d 持续性 |
| | `fast_corr_vs_slow` | `corr_vs_slow <= 0.28` | 保证双腿横截面低相关分散化 |
| | `fast_to10_5d_range` | `to10_5d ∈ [0.13, 0.18]` | 保持适度快调弹性并守住换手上限 |
| | `fast_corr_size_range` | `corr_size ∈ [+0.36, +0.43]` | 既防小盘踩踏又防与超大盘慢腿趋同 |
| **`third_leg`**（零重叠第三腿） | `third_cross_leg_overlap` | `cross_leg_overlap == 0` | 与慢/快双冠因子集物理零重叠（`Jaccard = 0.000`） |
| | `third_ir` | `IR >= 2.20` | 拒绝低信噪比第三腿拉低组合夏普 |
| | `third_top10_5d` | `Top10_5d >= 9.0%` | 要求纯多头头部收益具备实质贡献 |
| | `third_y2022_excess` | `y2022_excess >= 4.5%`（`3.0%` 最低缓冲参考） | 兼顾熊市非拖累与缓冲分级标记 |

```bash
# 离线 CLI 复现示例（输入 JSON 输出结构化 JSON 或 Markdown 裁决表）
uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
  python scripts/check_ec35cb2_longonly_gate.py \
  --input path/to/candidates.json \
  --format markdown
```

---

## 3. 全谱 `FS#69..97`（`29` 套滚动因子集）总览表

全部 `29` 套因子集均经 `qsuite factor-set show --study 24` 核验 `status = ready`、`max_discovery_end_date = "2024-12-31"`、`exclude_sources = ["manual"]`、`exclude_field_groups` 含 `"ownership","etf"`。

- **防双扣边界**：`FS#69..77` 为 Wave 2A 之前历史遗留配置（保留 `round_trip_cost_bps = 35.0`）；自 `FS#78` 起全部省略 `round_trip_cost_bps`（继承 `Study 24 fee_bps = 15.0` 免双扣）。
- **`FS#91` 备注**：`accepted_only = true` 探针集（`79` 去重 / `160/160` 席位），未提交 combine。
- **`FS#95..97` 基线保留声明**：`FS#95` / `FS#96` / `FS#97` 均保留 `accepted_only = false`，作为 **Wave 3B `PR #272` 的 `accepted_only = false` 对照基线**，严禁覆盖或删除。

| FactorSet | 名称 | `include_field_groups` | `exclude_field_groups` | `sort_by` | `accepted_only` | 去重 / 席位填满 | `rt_cost_bps` | `∩FS#85 / ∩FS#80` |
|---|---|---|---|---|:---:|---:|---:|---:|
| `FS#69` | `v2_m1_noquota_v1` | all | ownership,etf | `net_top5_excess_5d` | `false` | `106` / `288/288` | 35.0 | 21 / 14 |
| `FS#70` | `v2_m1_quota_v1` | all | ownership,etf | `net_top5_excess_5d` | `false` | `106` / `288/288` | 35.0 | 22 / 10 |
| `FS#71` | `v2_m15_fs67_parity_v1` | all | ownership,etf | `net_top5_excess_5d` | `false` | `105` / `280/280` | 35.0 | 18 / 13 |
| `FS#72` | `v2_m15_relax_size_v1` | all | ownership,etf | `net_top5_excess_5d` | `false` | `110` / `288/288` | 35.0 | 20 / 11 |
| `FS#73` | `v2_m15_balanced_quota_v1` | all | ownership,etf | `net_top5_excess_5d` | `false` | `117` / `336/336` | 35.0 | 26 / 13 |
| `FS#74` | `v2_bl2_sleeve_fund_v1` | fundamental | ownership,etf,intraday,flow_margin | `net_top5_excess_5d` | `false` | `79` / `192/192` | 35.0 | 41 / 0 |
| `FS#75` | `v2_bl2_sleeve_flow_event_v1` | flow_margin,event | ownership,etf,intraday | `net_top5_excess_5d` | `false` | `75` / `160/160` | 35.0 | 6 / 0 |
| `FS#76` | `v2_bl2_sleeve_intraday_v1` | intraday | ownership,etf,fundamental,flow_margin,event | `net_top5_excess_5d` | `false` | `76` / `160/160` | 35.0 | 0 / 32 |
| `FS#77` | `v2_bl2_sleeve_pv_v1` | ohlcv,cap_valuation,benchmark | ownership,etf,fundamental,flow_margin,event,intraday | `net_top5_excess_5d` | `false` | `71` / `160/160` | 35.0 | 0 / 0 |
| `FS#78` | `v2_bl3_sleeve_fund_20d_v1` | fundamental | ownership,etf,intraday,flow_margin | `top5_ann_excess_20d` | `false` | `79` / `192/192` | — (免双扣) | 21 / 0 |
| `FS#79` | `v2_bl3_cross_20d_v1` | all | ownership,etf | `top5_ann_excess_20d` | `false` | `121` / `336/336` | — (免双扣) | 14 / 12 |
| `FS#80` | `v2_bl3_sleeve_intraday_lgcap_v1` | intraday | ownership,etf,fundamental,flow_margin,event | `top5_ann_excess_10d` | `false` | `74` / `160/160` | — (免双扣) | 0 / 74 |
| `FS#81` | `v2_m2_w1_sleeve_flow_event_ortho_v1` | flow_margin,event | ownership,etf,fundamental,intraday | `net_top5_excess_5d` | `false` | `70` / `160/160` | — (免双扣) | 0 / 0 |
| `FS#82` | `v2_m2_w1_sleeve_fund_lgcap_lowto_v1` | fundamental | ownership,etf,intraday,flow_margin | `net_top5_excess_5d` | `false` | `78` / `192/192` | — (免双扣) | 48 / 0 |
| `FS#83` | `v2_m2_w1_cross_balanced_v1` | all | ownership,etf | `net_top5_excess_5d` | `false` | `118` / `336/336` | — (免双扣) | 34 / 10 |
| `FS#84` | `v2_m2_w2_sleeve_flow_event_ortho_v2` | flow_margin,event | ownership,etf,fundamental,intraday | `net_top5_excess_5d` | `false` | `71` / `160/160` | — (免双扣) | 0 / 0 |
| `FS#85` | `v2_m2_w2_sleeve_fund_sweetspot_v1` | fundamental | ownership,etf,intraday,flow_margin | `net_top5_excess_5d` | `false` | `79` / `192/192` | — (免双扣) | 79 / 0 |
| `FS#86` | `v2_m2_w2_cross_balanced_v2` | all | ownership,etf | `net_top5_excess_5d` | `false` | `122` / `336/336` | — (免双扣) | 32 / 9 |
| `FS#87` | `v2_m2_w3_sleeve_fund_native_v21` | fundamental | ownership,etf,intraday,flow_margin | `net_top5_excess_5d` | `false` | `78` / `192/192` | — (免双扣) | 59 / 0 |
| `FS#88` | `v2_m2_w3_sleeve_flow_event_clean_v3` | flow_margin,event | ownership,etf,fundamental,intraday | `net_top5_excess_5d` | `false` | `69` / `156/160` | — (免双扣) | 0 / 0 |
| `FS#89` | `v2_m2_w3_sleeve_intraday_native_v2` | intraday | ownership,etf,fundamental,flow_margin,event | `top5_ann_excess_10d` | `false` | `57` / `137/160` | — (免双扣) | 0 / 24 |
| `FS#90` | `v2_m2_w3_sleeve_intraday_native_v2b` | intraday | ownership,etf,fundamental,flow_margin,event | `top5_ann_excess_10d` | `false` | `65` / `149/160` | — (免双扣) | 0 / 25 |
| `FS#91` | `v2_m2_w3_sleeve_flow_event_acc_v3b` | flow_margin,event | ownership,etf,fundamental,intraday | `net_top5_excess_5d` | `true` | `79` / `160/160` | — (免双扣) | 0 / 0 |
| `FS#92` | `v2_m2_w3_sleeve_fund_lgcap_v22` | fundamental | ownership,etf,intraday,flow_margin | `net_top5_excess_5d` | `false` | `81` / `192/192` | — (免双扣) | 54 / 0 |
| `FS#93` | `v2_m2_w3_sleeve_flow_event_irsort_v4` | flow_margin,event | ownership,etf,fundamental,intraday | `top5_ir_5d` | `false` | `65` / `140/140 (7sl)` | — (免双扣) | 0 / 0 |
| `FS#94` | `v2_m2_w3_sleeve_intraday_irsort_v21` | intraday | ownership,etf,fundamental,flow_margin,event | `top5_ir_10d` | `false` | `73` / `160/160` | — (免双扣) | 0 / 25 |
| `FS#95` | `v2_m2_w4_sleeve_fund_lgcap_irsort_v23` | fundamental | ownership,etf,intraday,flow_margin | `top5_ir_5d` | `false` | `75` / `192/192` | — (免双扣) | 22 / 0 |
| `FS#96` | `v2_m2_w4_sleeve_intraday_longhead_v30` | intraday | ownership,etf,fundamental,flow_margin,event | `top5_ann_excess_10d` | `false` | `74` / `160/160` | — (免双扣) | 0 / 26 |
| `FS#97` | `v2_m2_w4_sleeve_flow_event_irsort_v5` | flow_margin,event | ownership,etf,fundamental,intraday | `top5_ir_5d` | `false` | `70` / `157/160` | — (免双扣) | 0 / 0 |

### 3.2 新增因子集总览表（`FS#98..116`，`19` 套，v2.4 增补）

全部 `FS#98..116` 严格遵守 `max_discovery_end_date = "2024-12-31"`、`exclude_sources = ["manual"]`、零 `round_trip_cost_bps` / 零 `neutralize`（免双扣）及 `0` 因果违规（`FS#101 / FS#102` 为 `parent_set_id` fail-closed `0` 切片验证集）。

| FactorSet | 名称 / 定位 | 来源提交 | `accepted_only` | `parent_set_id / auto_import` | 去重 / 席位填满 | 纯净度 / 关键特征 | `∩FS#85 / ∩FS#80` |
|---|---|---|---|---|---|---|---:|
| `FS#98` | `w3b_pr272_accept_only_parity_v1` | `f5335ef` (Wave 3B) | `true` | `null / true` | `34` / `98/160` | `34/34` `100%` accepted、`A4_Noise 0.0%`、`mean_ir 0.491725`（Gate A PASS） | 0 / 0 |
| `FS#99` | `v2_m2_w5_sleeve_flow_event_vol31_v6` (N16a) | `114eca3` (Backlog #9B) | `false` | `null / true` | `70` / `158/160` | `|cvol|<=0.31, min_ir=0.85`、`A4_Noise 12.7%` | 0 / 0 |
| `FS#100` | `v2_m2_w5_sleeve_fund_lgcap_pyr55_v24` (N15a) | `114eca3` (Backlog #9B) | `false` | `null / true` | `81` / `192/192` | `net_top5_excess5d, min_ir=0.80, min_pyr=0.55`、`A4_Noise 13.5%` | 51 / 0 |
| `FS#101` | `PR #272` `parent_set_id` 继承验证 (`include_ids=[]`) | `f5335ef` (Wave 3B) | `true` | `91 / false` | `0` / `failed (0 切片)` | `parent_set_id` fail-closed（零泄露，Study 本地 `accepted=0`） | 0 / 0 |
| `FS#102` | `PR #272` `parent_set_id` 探针 (`[66300,66315]`) | `f5335ef` (Wave 3B) | `true` | `91 / false` | `0` / `failed (0 切片)` | `parent_set_id` fail-closed（Study 本地 `accepted=0`） | 0 / 0 |
| `FS#103` | `PR #272` `include_ids` 双态 (`accepted_only=false`) | `f5335ef` (Wave 3B) | `false` | `91 / false` | `2` / `ready` | 完整纳入 `[66300, 66315]`（PASS） | 0 / 0 |
| `FS#104` | `PR #272` `include_ids` 双态 (`accepted_only=true`) | `f5335ef` (Wave 3B) | `true` | `null / true` | `1` / `ready` | 严格输出 `[66300]` 剔除 `66315`（PASS） | 0 / 0 |
| `FS#105` | `v2_m2_w5_sleeve_flow_event_vol31_acc_v7` (N17b) | `7dc506c` (Backlog #10B) | `true` | `null / true` | `32` / `101/160 (63.1%)` | `100%` accepted / `0.0% A4_Noise`、解锁 `F#68801 / 69985` | 0 / 0 |
| `FS#106` | `v2_m2_w5_sleeve_fund_lgcap_clean_acc_v26` (N17d) | `7dc506c` (Backlog #10B) | `true` | `null / true` | `69` / `192/192 (100%)` | `100%` accepted / `0.0% A4_Noise`、`N17a` 孪生对照 | 12 / 0 |
| `FS#107` | `v2_m2_w5_sleeve_fund_lgcap_pyr55_acc_v25` (N17a) | `7dc506c` (Backlog #10B) | `true` | `null / true` | `69` / `192/192 (100%)` | `100%` accepted / `0.0% A4_Noise`、解锁 `F#70089` | 12 / 0 |
| `FS#108` | `v2_m2_w5_sleeve_flow_event_vol31_acc_t5ir50_v8` (N17c) | `7dc506c` (Backlog #10B) | `true` | `null / true` | `33` / `106/160 (66.2%)` | `100%` accepted / `0.0% A4_Noise`、松 `ir=0.70/t5ir=0.50` | 0 / 0 |
| `FS#109` | `v2_m2_w5_sleeve_fund_lgcap_acc_vol24_v27` (N19a) | `e6d5a4b` (Backlog #11B) | `true` | `null / true` | `65` / `192/192 (100%)` | `|cvol|<=0.24`、`100%` accepted / `0.0% A4_Noise`、自动入池 `F#68742` (`4` 席) | 9 / 0 |
| `FS#110` | `v2_m2_w5_sleeve_fund_lgcap_acc_vol22_v28` (N19b) | `e6d5a4b` (Backlog #11B) | `true` | `null / true` | `56` / `186/192 (96.9%)` | `|cvol|<=0.22`、`100%` accepted / `0.0% A4_Noise`、自动入池 `F#68742` (`5` 席) | 8 / 0 |
| `FS#111` | `csi800_w1_all_acc_v1` | `11e3f38` (Arena 5 W1) | `true` | `null / true` | `4` / `8 切片` | `1d` 门禁饥饿对照：`[70931, 71189, 71627, 71716]`、`0/8` 因果违规 | 0 / 0 |
| `FS#112` | `csi800_w1_sleeve_fund_v1` | `11e3f38` (Arena 5 W1) | `true` | `null / true` | `1` / `8 切片` | `1d` 门禁饥饿对照：`[71716]` | 0 / 0 |
| `FS#113` | `csi800_w1_sleeve_intraday_v1` | `11e3f38` (Arena 5 W1) | `true` | `null / true` | `1` / `8 切片` | `1d` 门禁饥饿对照：`[70931]` | 0 / 0 |
| `FS#114` | `csi800_w1_sleeve_flow_event_v1` | `11e3f38` (Arena 5 W1) | `true` | `null / true` | `2` / `8 切片` | `1d` 门禁饥饿对照：`[71189, 71627]` | 0 / 0 |
| `FS#115` | `csi800_w1_parent_intraday_v1` | `11e3f38` (Phase 2B-C) | — | 静态父集 | `326` | `Parent C 326` 枚纯事前日内 CSI 800 因子（`326/326 evaluated`） | 0 / 0 |
| `FS#116` | `csi800_w1_causal5d_intraday_v1` | `11e3f38` (Phase 2B-C) | `false` | `115 / false` | `27` / `8/8 切片` | 因果 `5d` 子集、`0/8` 因果违规、`100% Arena 5` 纯净 | 0 / 0 |

### 3.3 新增因子集总览表（`FS#117..122`，`6` 套，v2.5 增补，溯源 `git show 6002944`）

全部 `FS#117..122` 基于纯事前（ex-ante）`classify_parent_leg(field_groups)` 互斥划分（`A ∩ B = A ∩ C = B ∩ C = ∅`），严格满足 **`100% Arena 5`**、`max_discovery_end_date = "2024-12-31"`、`0` `manual` / `ownership` / `etf`。全部 3 套因果 `5d` 滚动子集（`FS#120/122/121`）省略 `round_trip_cost_bps` 与 `neutralize`（服务端实测 `rt=null / neut=null`），经盲态安全版 `scripts/audit_factor_set.py` 核验 **`0/0/0/0/0`** 违规（`man/wm/own/etf/causal`）、`100.0% Arena 5` 纯净及 **`0` 跨腿重叠**（`FS#120 ∩ FS#122 = FS#120 ∩ FS#116 = FS#122 ∩ FS#116 = 0`）。

| FactorSet | 名称 / 定位 | 来源提交 | `accepted_only` | `parent_set_id / auto_import` | 去重 / 席位填满 | 纯净度 / 关键特征（含 `2sTO < 0.05` 悬崖占比） | `∩FS#85 / ∩FS#80` |
|---|---|---|---|---|---|---|---:|
| `FS#117` | `csi800_w1_parent_fund_v1` | `6002944` (Phase 2B-AB) | — | 静态父集 | `440` (`Parent A`) | 纯事前 `fundamental`（`70828..72065`，`440/440` Study 24 Seg1 已评估，`100% Arena 5`） | 0 / 0 |
| `FS#118` | `csi800_w1_parent_flow_event_v1` | `6002944` (Phase 2B-AB) | — | 静态父集 | `469` (`Parent B`) | 纯事前 `flow_margin/event/benchmark`（`70832..72059`，`469/469` 已评估，`100% Arena 5`） | 0 / 0 |
| `FS#119` | `csi800_w1_parent_all_v1` | `6002944` (Phase 2B-AB) | — | 静态父集 | `1,235` (`Parent All`) | `A ∪ B ∪ C` 全并发联合母集（`100% Arena 5`） | 0 / 0 |
| `FS#120` | `csi800_w1_causal5d_fund_v1` | `6002944` (Phase 2B-AB) | `false` | `117 / false` | `68` / `189/192 (98.4%)` | `0/0/0/0/0` 违规、`100% Arena 5`、`0` 跨腿重叠、`2sTO < 0.05` 占比 **`63.2%`**（`43/68`, `p50=0.0388`）、`mean IR 0.644`、`Jaccard 0.412–0.600` | 0 / 0 |
| `FS#122` | `csi800_w1_causal5d_flow_event_v1` | `6002944` (Phase 2B-AB) | `false` | `118 / false` | `39` / `124/160 (77.5%)` | `0/0/0/0/0` 违规、`100% Arena 5`、`0` 跨腿重叠、`2sTO < 0.05` 占比 **`25.6%`**（`10/39`, `p50=0.0686`）、`mean IR 0.115`、`Jaccard 0.417–0.583` | 0 / 0 |
| `FS#121` | `csi800_w1_causal5d_all_v1` | `6002944` (Phase 2B-AB) | `false` | `119 / false` | `77` / `192/192 (100.0%)` | `0/0/0/0/0` 违规、`100% Arena 5`、`2sTO < 0.05` 占比 **`57.1%`**（`44/77`, `p50=0.0434`）、构成 `A=42/B=19/C=16`（`sl5/sl6` 增配 `intraday` 至 `29%/46%`）、`mean IR 0.663` | 0 / 0 |

- **四子池 `2sTO < 0.05` 悬崖占比横向对照**：**`63.2%` (`FS#120 fund`, `43/68`) / `25.6%` (`FS#122 flow_event`, `10/39`) / `74.1%` (`FS#116 intraday`, `20/27`, `sl 102/160=63.8%`) / `57.1%` (`FS#121 all`, `44/77`)**；四子池均 `0/0/0/0/0` 违规、`100% Arena 5` 纯净、三条独立腿彼此 `0` 跨腿重叠。

---

## 4. 历史里程碑演进台账（`FS#69..83`，`F#66247..67672`）

本节收录 `FS#69..83` 中全部关键代表信号（`Study 24` 只读核验 `end_date == "2024-12-31"`；注意 `fee = 0.0` 历史行不可与 `fee = 15.0` 行未折算直接横比收益）。完整 `FS#69..77` 其余对照见 [v2-m15](./v2-m15-alpha-recovery-ablation.md)、[v2-backlog1](./v2-backlog1-post-neutralize-frontier.md) 与 [v2-backlog2](./v2-backlog2-family-sleeves.md)。

| FactorSet | Combine | 因子 ID | 名称 | `s` | `fee` | `Top5_5d` | `Top10_5d (IR)` | `Top10_20d (IR)` | `IR` | `y2022` | `cvol` | `csz` | `cliq` | `to10_5d` | 轨道 A |
|---|---|---:|---|---:|---:|---:|---|---|---:|---:|---:|---:|---:|---:|---|
| `FS#69` | `C#2788` | `F#66247` | `v2_m1_noquota_v1_icir_5d` | 0.00 | 0.0 | +13.27% | +12.49% (2.47) | +9.70% (1.89) | 3.424 | +12.35% | -0.4086 | +0.3353 | -0.1048 | 0.1709 | FAIL(corr_vol) |
| `FS#70` | `C#2789` | `F#66248` | `v2_m1_quota_v1_icir_5d` | 0.00 | 0.0 | +13.24% | +11.99% (2.31) | +9.17% (1.75) | 3.327 | +11.66% | -0.3997 | +0.3357 | -0.0957 | 0.1642 | FAIL(corr_vol) |
| `FS#70` | `C#2790` | `F#66249` | `v2_m1_quota_v1_eqrank_5d` | 0.00 | 0.0 | +13.53% | +12.30% (2.33) | +9.80% (1.90) | 3.356 | +10.73% | -0.3796 | +0.3770 | -0.0558 | 0.1538 | FAIL(corr_vol) |
| `FS#69` | `C#2791` | `F#66250` | `v2_m1_noquota_v1_eqrank_5d` | 0.00 | 0.0 | +13.21% | +12.46% (2.47) | +10.04% (1.97) | 3.457 | +11.19% | -0.3866 | +0.3806 | -0.0569 | 0.1614 | FAIL(corr_vol) |
| `FS#71` | `C#2851` | `F#66251` | `v2_m15_fs67_parity_v1_eqrank_5d` | 0.00 | 0.0 | +15.47% | +14.38% (2.68) | +11.14% (1.96) | 3.270 | +13.74% | -0.4654 | +0.3014 | -0.1666 | 0.1720 | FAIL(corr_vol+corr_size) |
| `FS#73` | `C#2853` | `F#66253` | `v2_m15_balanced_quota_v1_eqrank_5d` | 0.00 | 0.0 | +15.81% | +14.58% (2.85) | +11.58% (2.18) | 3.511 | +13.23% | -0.4124 | +0.3102 | -0.1178 | 0.1718 | FAIL(corr_vol+corr_size) |
| `FS#71` | `C#2854` | `F#66254` | `v2_m15_fs67_parity_v1_icir_5d` | 0.00 | 0.0 | +15.97% | +14.12% (2.81) | +10.64% (2.04) | 3.321 | +13.89% | -0.4754 | +0.2632 | -0.2051 | 0.1793 | FAIL(corr_vol+corr_size) |
| `FS#73` | `C#2856` | `F#66256` | `v2_m15_balanced_quota_v1_icir_5d` | 0.00 | 0.0 | +15.91% | +14.10% (2.90) | +10.89% (2.10) | 3.579 | +13.94% | -0.4249 | +0.2705 | -0.1559 | 0.1852 | FAIL(corr_vol+corr_size+to10_5d) |
| `FS#73` | `C#2871` | `F#66259` | `v2_wave1_fs73_eqrank_pn_vol50` | 0.50 | 0.0 | +15.80% | +14.22% (3.18) | +11.47% (2.43) | 4.207 | +12.26% | -0.2499 | +0.3335 | -0.0205 | 0.1915 | FAIL(to10_5d) |
| `FS#73` | `C#2880` | `F#66262` | `v2_bl1_fs73_eqrank_pn_ss_lb60_s50` | 0.50 | 0.0 | +16.09% | +14.95% (3.47) | +11.95% (2.68) | 4.419 | +11.99% | -0.2758 | +0.3410 | -0.0090 | 0.1889 | FAIL(corr_vol+to10_5d) |
| `FS#73` | `C#2889` | `F#66268` | `v2_bl1_fs73_eqrank_pn_ss_lb60_s20` | 0.20 | 0.0 | +15.99% | +14.79% (3.13) | +11.59% (2.32) | 3.825 | +12.91% | -0.3635 | +0.3239 | -0.0775 | 0.1775 | FAIL(corr_vol) |
| `FS#73` | `C#2890` | `F#66269` | `v2_bl1_fs73_eqrank_pn_ss_lb60_s35` | 0.35 | 0.0 | +16.02% | +15.01% (3.31) | +11.83% (2.48) | 4.105 | +12.52% | -0.3217 | +0.3331 | -0.0444 | 0.1828 | FAIL(corr_vol+to10_5d) |
| `FS#73` | `C#2887` | `F#66274` | `v2_bl1_fs73_icir_pn_ss_lb60_s50` | 0.50 | 0.0 | +16.30% | +14.56% (3.65) | +10.67% (2.53) | 4.547 | +13.05% | -0.2847 | +0.3008 | -0.0464 | 0.2041 | FAIL(corr_vol+corr_size+to10_5d) |
| `FS#73` | `C#2960` | `F#66277` | `v2_w2a_accept_fs73_eqrank_pn_ss_lb60_s50_fee15` | 0.50 | 15.0 | +12.89% | +12.19% (2.83) | +10.53% (2.35) | 3.221 | +8.05% | -0.2758 | +0.3410 | -0.0090 | 0.1889 | FAIL(corr_vol+to10_5d) |
| `FS#74` | `C#2979` | `F#66281` | `v2_bl2_fs74_fund_eqrank_pn_ss_lb60_s20` | 0.20 | 15.0 | +10.60% | +9.06% (1.90) | +8.09% (1.68) | 2.773 | +6.33% | -0.2751 | +0.3251 | +0.0377 | 0.1247 | FAIL(corr_vol) |
| `FS#74` | `C#2978` | `F#66282` | `v2_bl2_fs74_fund_eqrank_s00` | 0.00 | 15.0 | +10.08% | +9.29% (1.83) | +7.98% (1.59) | 2.612 | +6.90% | -0.3172 | +0.3174 | +0.0037 | 0.1225 | FAIL(corr_vol+corr_size) |
| `FS#74` | `C#2980` | `F#66283` | `v2_bl2_fs74_fund_eqrank_pn_ss_lb60_s35` | 0.35 | 15.0 | +10.49% | +8.93% (1.96) | +7.96% (1.72) | 2.895 | +5.84% | -0.2411 | +0.3300 | +0.0643 | 0.1269 | **PASS** |
| `FS#76` | `C#2981` | `F#66284` | `v2_bl2_fs76_intraday_eqrank_s00` | 0.00 | 15.0 | +10.98% | +9.75% (1.43) | +9.04% (1.27) | 2.229 | +10.52% | -0.3739 | +0.3136 | -0.1198 | 0.1211 | FAIL(corr_vol+corr_size) |
| `FS#76` | `C#2982` | `F#66285` | `v2_bl2_fs76_intraday_eqrank_pn_ss_lb60_s50` | 0.50 | 15.0 | +11.65% | +10.88% (1.78) | +9.94% (1.63) | 2.358 | +8.86% | -0.2347 | +0.3439 | -0.0119 | 0.1325 | **PASS** |
| `FS#76` | `C#2983` | `F#66286` | `v2_bl2_fs76_intraday_eqrank_pn_ss_lb60_s75` | 0.75 | 15.0 | +11.87% | +10.21% (1.74) | +9.79% (1.67) | 2.239 | +7.13% | -0.1499 | +0.3521 | +0.0497 | 0.1423 | **PASS** |
| `FS#77` | `C#2985` | `F#66288` | `v2_bl2_fs77_pv_eqrank_pn_ss_lb60_s50` | 0.50 | 15.0 | +9.44% | +8.49% (1.65) | +8.02% (1.48) | 1.682 | +10.71% | -0.3162 | +0.3721 | -0.0489 | 0.1459 | FAIL(corr_vol) |
| `FS#78` | `C#3079` | `F#66297` | `v2_bl3_fs78_fund20d_eqrank_s00` | 0.00 | 15.0 | +10.03% | +9.66% (2.31) | +7.86% (1.78) | 2.881 | +4.04% | -0.2467 | +0.2632 | +0.0246 | 0.1524 | FAIL(corr_size) |
| `FS#78` | `C#3080` | `F#66301` | `v2_bl3_fs78_fund20d_eqrank_pn_ss_lb60_s35` | 0.35 | 15.0 | +10.24% | +9.64% (2.44) | +8.23% (1.97) | 3.110 | +3.44% | -0.1872 | +0.2691 | +0.0695 | 0.1555 | FAIL(corr_size) |
| `FS#78` | `C#3081` | `F#66306` | `v2_bl3_fs78_fund20d_icir_20d_emb21_pn_ss_lb60_s35` | 0.35 | 15.0 | +9.81% | +8.58% (2.24) | +7.24% (1.68) | 3.070 | +5.73% | -0.2116 | +0.2570 | +0.0410 | 0.1569 | FAIL(corr_size) |
| `FS#80` | `C#3112` | `F#66307` | `v2_bl3_fs80_id_lgcap_eqrank_s00` | 0.00 | 15.0 | +10.13% | +9.66% (1.46) | +8.45% (1.22) | 2.146 | +8.74% | -0.3758 | +0.3435 | -0.0830 | 0.1479 | FAIL(corr_vol) |
| **`FS#80`** | `C#3111` | **`F#66308`** | `v2_bl3_fs80_id_lgcap_eqrank_pn_ss_lb60_s50` | 0.50 | 15.0 | **+10.49%** | **+9.33% (1.61)** | **+8.74% (1.47)** | 2.267 | **+6.92%** | -0.2497 | **+0.3705** | +0.0166 | 0.1632 | **PASS** *(现役快冠)* |
| `FS#79` | `C#3147` | `F#66528` | `v2_bl3_fs79_cross20d_eqrank_pn_ss_lb60_s50` | 0.50 | 15.0 | +10.43% | +10.40% (2.55) | +8.99% (2.12) | 3.383 | +6.99% | -0.2464 | +0.3337 | -0.0103 | 0.1869 | FAIL(to10_5d) |
| `FS#79` | `C#3148` | `F#66577` | `v2_bl3_fs79_cross20d_icir_20d_emb21_pn_ss_lb60_s50` | 0.50 | 15.0 | +10.17% | +9.33% (2.46) | +7.69% (1.87) | 3.048 | +7.89% | -0.2804 | +0.2834 | -0.0709 | 0.2016 | FAIL(corr_vol+corr_size+to10_5d) |
| `FS#81` | `C#3174` | `F#67532` | `v2_m2_w1_fs81_flowevt_eqrank_s00` | 0.00 | 15.0 | +8.09% | +7.83% (1.53) | +7.50% (1.57) | 1.692 | +4.92% | -0.3820 | +0.4473 | -0.0323 | 0.1526 | FAIL(corr_vol) |
| `FS#81` | `C#3175` | `F#67517` | `v2_m2_w1_fs81_flowevt_eqrank_s35` | 0.35 | 15.0 | +8.23% | +7.75% (1.70) | +7.46% (1.72) | 1.773 | +3.80% | -0.2942 | +0.4771 | +0.0416 | 0.1629 | FAIL(corr_vol) |
| `FS#81` | `C#3176` | `F#67579` | `v2_m2_w1_fs81_flowevt_eqrank_s50` | 0.50 | 15.0 | +8.60% | +7.87% (1.80) | +7.63% (1.89) | 1.759 | +3.19% | -0.2507 | +0.4872 | +0.0761 | 0.1683 | FAIL(corr_vol) |
| `FS#81` | `C#3181` | `F#67631` | `v2_m2_w1_fs81_flowevt_eqrank_s55` | 0.55 | 15.0 | +8.07% | +7.80% (1.80) | +7.73% (1.95) | 1.743 | +2.96% | -0.2355 | +0.4901 | +0.0878 | 0.1701 | **PASS** |
| `FS#82` | `C#3177` | `F#67524` | `v2_m2_w1_fs82_fund_eqrank_s00` | 0.00 | 15.0 | +8.95% | +8.48% (1.72) | +7.74% (1.54) | 2.687 | +3.37% | -0.2300 | +0.4258 | +0.1584 | 0.1167 | **PASS** *(旧慢腿总冠)* |
| `FS#82` | `C#3178` | `F#67491` | `v2_m2_w1_fs82_fund_eqrank_s35` | 0.35 | 15.0 | +8.90% | +8.05% (1.72) | +7.55% (1.53) | 2.791 | +2.65% | -0.1771 | +0.4333 | +0.2003 | 0.1187 | **PASS** |
| `FS#83` | `C#3179` | `F#67589` | `v2_m2_w1_fs83_cross_eqrank_s00` | 0.00 | 15.0 | +11.91% | +9.87% (2.01) | +9.06% (1.78) | 2.811 | +7.59% | -0.3756 | +0.4255 | -0.0057 | 0.1580 | FAIL(corr_vol) |
| `FS#83` | `C#3180` | `F#67672` | `v2_m2_w1_fs83_cross_eqrank_s50` | 0.50 | 15.0 | +11.23% | +10.10% (2.38) | +8.71% (1.95) | 3.264 | +5.86% | -0.2484 | +0.4601 | +0.1003 | 0.1719 | **PASS** *(墓碑 7：实盘 6/6 2022 转负)* |

---

## 5. `FS#84..97` 全量 `41` 条信号双轨 + `F11 / ec35cb2` 裁决总账（`F#68411..70804`）

全部 `41` 条信号均为 `fee_bps = 15.0`、`end_date = "2024-12-31"`、`equal_rank`，裁决结果由 `scripts/check_ec35cb2_longonly_gate.py` 逐条计算核验（`third_leg` 已显式传入 `cross_leg_overlap = |FS ∩ (FS#85 ∪ FS#80)|`；跨腿相关性与 `top200_overlap_vs_fast` 未在无 `qworker` 模式下重算，按可选 pending 处理）。

### 5.1 `FS#84..86`（Wave 2 集成，共 `13` 条）

| FactorSet | Combine | 因子 ID | 角色 | `s` | `Top5_5d` | `Top10_5d (IR)` | `Top10_20d (IR)` | `IR` | `y2022` | `cvol` | `csz` | `cliq` | `to10_5d` | `∩85/∩80` | 轨道 A | `F11 / ec35cb2` 裁决 | `failed_gates` |
|---|---|---:|---|---:|---:|---|---|---:|---:|---:|---:|---:|---:|:---:|---|---|---|
| `FS#84` | `C#3251` | `F#68486` | `third_leg` | 0.00 | +6.38% | +5.87% (1.06) | +6.09% (1.23) | 1.408 | +4.65% | -0.2886 | +0.5627 | +0.1085 | 0.1185 | 0/0 | FAIL(corr_vol) | **INTERCEPT** | `track_a_corr_vol`, `third_ir`, `third_top10_5d` |
| `FS#84` | `C#3252` | `F#68481` | `third_leg` | 0.25 | +6.40% | +5.82% (1.16) | +5.74% (1.24) | 1.399 | +4.05% | -0.2404 | +0.5767 | +0.1487 | 0.1226 | 0/0 | PASS | **INTERCEPT** | `third_ir`, `third_top10_5d`, `third_y2022_excess` |
| `FS#84` | `C#3253` | `F#68467` | `third_leg` | 0.40 | +5.88% | +5.56% (1.17) | +5.74% (1.29) | 1.365 | +3.64% | -0.2093 | +0.5836 | +0.1735 | 0.1268 | 0/0 | PASS | **INTERCEPT** | `third_ir`, `third_top10_5d`, `third_y2022_excess` |
| `FS#84` | `C#3258` | `F#68489` | `third_leg` | 0.20 | +6.57% | +5.94% (1.16) | +5.79% (1.25) | 1.405 | +4.18% | -0.2504 | +0.5741 | +0.1405 | 0.1221 | 0/0 | FAIL(corr_vol) | **INTERCEPT** | `track_a_corr_vol`, `third_ir`, `third_top10_5d`, `third_y2022_excess` |
| `FS#85` | `C#3231` | `F#68436` | `slow_leg` | 0.25 | +9.36% | +7.98% (1.72) | +7.02% (1.54) | 2.860 | +6.07% | -0.2194 | +0.4121 | +0.1499 | 0.1292 | 79/0 | PASS | **INTERCEPT** | `slow_top10_5d`, `slow_corr_size_upgrade` |
| `FS#85` | `C#3232` | `F#68411` | `slow_leg` | 0.00 | +8.88% | +8.03% (1.66) | +7.29% (1.51) | 2.723 | +6.64% | -0.2625 | +0.4051 | +0.1153 | 0.1264 | 79/0 | FAIL(corr_vol) | **INTERCEPT** | `track_a_corr_vol`, `slow_top5_5d`, `slow_corr_size_upgrade` |
| `FS#85` | `C#3233` | `F#68435` | `slow_leg` | 0.35 | +9.44% | +7.98% (1.77) | +7.12% (1.57) | 2.902 | +5.80% | -0.2013 | +0.4144 | +0.1639 | 0.1300 | 79/0 | PASS | **INTERCEPT** | `slow_top10_5d`, `slow_corr_size_upgrade` |
| `FS#85` | `C#3259` | `F#68492` | `slow_leg` | 0.15 | +9.28% | +8.09% (1.74) | +7.14% (1.54) | 2.809 | +6.31% | -0.2370 | +0.4095 | +0.1359 | 0.1277 | 79/0 | PASS | **INTERCEPT** | `slow_corr_size_upgrade` |
| **`FS#85`** | `C#3260` | **`F#68490`** | `slow_leg` | 0.20 | +9.28% | +8.16% (1.76) | +7.17% (1.56) | 2.835 | +6.19% | -0.2283 | +0.4108 | +0.1429 | 0.1286 | 79/0 | PASS | **BASELINE PASS / UPGRADE INTERCEPT** | `slow_corr_size_upgrade` |
| `FS#86` | `C#3254` | `F#68485` | `track_a_only` | 0.40 | +10.89% | +9.27% (2.05) | +8.89% (1.88) | 3.093 | +5.95% | -0.2645 | +0.4740 | +0.1007 | 0.1603 | 32/9 | FAIL(corr_vol) | **INTERCEPT** | `track_a_corr_vol` |
| `FS#86` | `C#3255` | `F#68488` | `track_a_only` | 0.00 | +10.28% | +9.66% (1.92) | +9.12% (1.76) | 2.757 | +7.15% | -0.3586 | +0.4476 | +0.0219 | 0.1525 | 32/9 | FAIL(corr_vol) | **INTERCEPT** | `track_a_corr_vol` |
| `FS#86` | `C#3256` | `F#68487` | `track_a_only` | 0.50 | +10.98% | +9.15% (2.07) | +8.50% (1.81) | 3.156 | +5.58% | -0.2378 | +0.4790 | +0.1217 | 0.1627 | 32/9 | PASS | **PASS** *(仅跨族轨道 A，非纯净腿)* | — |
| `FS#86` | `C#3261` | `F#68491` | `track_a_only` | 0.25 | +10.78% | +9.47% (2.01) | +9.10% (1.84) | 2.977 | +6.46% | -0.3021 | +0.4651 | +0.0700 | 0.1572 | 32/9 | FAIL(corr_vol) | **INTERCEPT** | `track_a_corr_vol` |

### 5.2 `FS#87..91`（Wave 3 初轮集成，共 `11` 条；`FS#91` 为 `accepted_only=true` 无 combine）

| FactorSet | Combine | 因子 ID | 角色 | `s` | `Top5_5d` | `Top10_5d (IR)` | `Top10_20d (IR)` | `IR` | `y2022` | `cvol` | `csz` | `cliq` | `to10_5d` | `∩85/∩80` | 轨道 A | `F11 / ec35cb2` 裁决 | `failed_gates` |
|---|---|---:|---|---:|---:|---|---|---:|---:|---:|---:|---:|---:|:---:|---|---|---|
| `FS#87` | `C#3305` | `F#68495` | `slow_leg` | 0.00 | +8.61% | +8.06% (1.69) | +7.02% (1.40) | 2.660 | +5.38% | -0.2523 | +0.3869 | +0.1159 | 0.1297 | 59/0 | FAIL(corr_vol) | **INTERCEPT** | `track_a_corr_vol`, `slow_top5_5d`, `slow_y2022_excess`, `slow_corr_size_upgrade` |
| `FS#87` | `C#3314` | `F#68498` | `slow_leg` | 0.15 | +8.51% | +7.78% (1.70) | +6.93% (1.39) | 2.732 | +5.08% | -0.2290 | +0.3905 | +0.1344 | 0.1309 | 59/0 | PASS | **INTERCEPT** | `slow_top5_5d`, `slow_top10_5d`, `slow_top10_20d`, `slow_y2022_excess`, `slow_corr_size_upgrade` |
| `FS#88` | `C#3313` | `F#68497` | `third_leg` | 0.00 | +5.26% | +6.24% (1.08) | +5.92% (1.15) | 1.340 | +4.07% | -0.2382 | +0.6100 | +0.1890 | 0.1024 | 0/0 | PASS | **INTERCEPT** | `third_ir`, `third_top10_5d`, `third_y2022_excess` |
| `FS#88` | `C#3319` | `F#68502` | `third_leg` | 0.15 | +4.92% | +6.01% (1.08) | +5.47% (1.07) | 1.330 | +3.72% | -0.2145 | +0.6165 | +0.2089 | 0.1040 | 0/0 | PASS | **INTERCEPT** | `third_ir`, `third_top10_5d`, `third_y2022_excess` |
| `FS#89` | `C#3304` | `F#68493` | `fast_leg` | 0.00 | +6.61% | +6.52% (1.00) | +5.32% (0.80) | 1.931 | +5.97% | -0.2731 | +0.4758 | +0.1040 | 0.1060 | 0/24 | FAIL(corr_vol) | **INTERCEPT** | `track_a_corr_vol`, `fast_top5_5d`, `fast_top10_5d`, `fast_top10_5d_ir`, `fast_top10_20d`, `fast_top10_20d_ir`, `fast_to10_5d_range`, `fast_corr_size_range` |
| `FS#89` | `C#3311` | `F#68494` | `fast_leg` | 0.20 | +6.89% | +6.54% (1.03) | +5.15% (0.80) | 1.920 | +5.33% | -0.2330 | +0.4855 | +0.1371 | 0.1084 | 0/24 | PASS | **INTERCEPT** | `fast_top5_5d`, `fast_top10_5d`, `fast_top10_5d_ir`, `fast_top10_20d`, `fast_top10_20d_ir`, `fast_to10_5d_range`, `fast_corr_size_range` |
| `FS#89` | `C#3312` | `F#68496` | `fast_leg` | 0.15 | +6.81% | +6.62% (1.04) | +5.31% (0.82) | 1.928 | +5.51% | -0.2433 | +0.4833 | +0.1288 | 0.1078 | 0/24 | PASS | **INTERCEPT** | `fast_top5_5d`, `fast_top10_5d`, `fast_top10_5d_ir`, `fast_top10_20d`, `fast_top10_20d_ir`, `fast_to10_5d_range`, `fast_corr_size_range` |
| `FS#90` | `C#3317` | `F#68501` | `fast_leg` | 0.15 | +7.51% | +7.42% (1.16) | +6.42% (0.98) | 1.921 | +6.20% | -0.2614 | +0.4673 | +0.1069 | 0.1152 | 0/25 | FAIL(corr_vol) | **INTERCEPT** | `track_a_corr_vol`, `fast_top5_5d`, `fast_top10_5d`, `fast_top10_5d_ir`, `fast_top10_20d`, `fast_top10_20d_ir`, `fast_to10_5d_range`, `fast_corr_size_range` |
| `FS#90` | `C#3318` | `F#68500` | `fast_leg` | 0.00 | +7.62% | +7.43% (1.14) | +6.11% (0.91) | 1.911 | +6.67% | -0.2923 | +0.4593 | +0.0811 | 0.1129 | 0/25 | FAIL(corr_vol) | **INTERCEPT** | `track_a_corr_vol`, `fast_top5_5d`, `fast_top10_5d`, `fast_top10_5d_ir`, `fast_top10_20d`, `fast_top10_20d_ir`, `fast_to10_5d_range`, `fast_corr_size_range` |
| `FS#90` | `C#3320` | `F#68499` | `fast_leg` | 0.20 | +7.61% | +7.64% (1.20) | +6.57% (1.01) | 1.919 | +6.03% | -0.2507 | +0.4697 | +0.1157 | 0.1162 | 0/25 | FAIL(corr_vol) | **INTERCEPT** | `track_a_corr_vol`, `fast_top5_5d`, `fast_top10_5d`, `fast_top10_5d_ir`, `fast_top10_20d`, `fast_top10_20d_ir`, `fast_to10_5d_range`, `fast_corr_size_range` |
| `FS#90` | `C#3321` | **`F#68503`** | `fast_leg` | 0.25 | +7.40% | +7.50% (1.19) | +6.44% (1.00) | 1.914 | +5.84% | -0.2398 | +0.4720 | +0.1245 | 0.1171 | 0/25 | PASS | **INTERCEPT** | `fast_top5_5d`, `fast_top10_5d`, `fast_top10_5d_ir`, `fast_top10_20d`, `fast_top10_20d_ir`, `fast_to10_5d_range`, `fast_corr_size_range` |

### 5.3 `FS#92..94`（N11b / N12b 消融，共 `8` 条）

| FactorSet | Combine | 因子 ID | 角色 | `s` | `Top5_5d` | `Top10_5d (IR)` | `Top10_20d (IR)` | `IR` | `y2022` | `cvol` | `csz` | `cliq` | `to10_5d` | `∩85/∩80` | 轨道 A | `F11 / ec35cb2` 裁决 | `failed_gates` |
|---|---|---:|---|---:|---:|---|---|---:|---:|---:|---:|---:|---:|:---:|---|---|---|
| `FS#92` | `C#3339` | `F#69553` | `slow_leg` | 0.00 | +8.60% | +8.42% (1.70) | +7.40% (1.62) | 2.527 | +4.32% | -0.2627 | +0.4699 | +0.1572 | 0.1290 | 54/0 | FAIL(corr_vol) | **INTERCEPT** | `track_a_corr_vol`, `slow_top5_5d`, `slow_y2022_excess` |
| `FS#92` | `C#3340` | **`F#69596`** | `slow_leg` | 0.15 | +8.61% | +8.28% (1.71) | +7.30% (1.60) | 2.584 | +4.02% | -0.2393 | +0.4744 | +0.1764 | 0.1298 | 54/0 | PASS | **INTERCEPT** | `slow_top5_5d`, `slow_y2022_excess` |
| `FS#92` | `C#3341` | `F#69574` | `slow_leg` | 0.20 | +8.48% | +8.27% (1.72) | +7.27% (1.60) | 2.600 | +3.93% | -0.2313 | +0.4757 | +0.1829 | 0.1303 | 54/0 | PASS | **INTERCEPT** | `slow_top5_5d`, `slow_y2022_excess` |
| `FS#93` | `C#3347` | `F#69624` | `third_leg` | 0.00 | +7.23% | +7.20% (1.34) | +6.40% (1.16) | 1.551 | +4.89% | -0.2591 | +0.5893 | +0.1632 | 0.1011 | 0/0 | FAIL(corr_vol) | **INTERCEPT** | `track_a_corr_vol`, `third_ir`, `third_top10_5d` |
| `FS#93` | `C#3348` | `F#69625` | `third_leg` | 0.15 | +7.41% | +7.10% (1.39) | +6.11% (1.13) | 1.559 | +4.54% | -0.2327 | +0.5969 | +0.1851 | 0.1031 | 0/0 | PASS | **INTERCEPT** | `third_ir`, `third_top10_5d` |
| `FS#94` | `C#3342` | `F#69616` | `fast_leg` | 0.00 | +7.49% | +7.39% (1.30) | +6.68% (1.16) | 1.987 | +5.79% | -0.3314 | +0.4595 | +0.0432 | 0.1343 | 0/25 | FAIL(corr_vol) | **INTERCEPT** | `track_a_corr_vol`, `fast_top5_5d`, `fast_top10_5d`, `fast_top10_5d_ir`, `fast_top10_20d`, `fast_top10_20d_ir`, `fast_corr_size_range` |
| `FS#94` | `C#3343` | `F#69608` | `fast_leg` | 0.25 | +7.37% | +7.19% (1.32) | +6.95% (1.28) | 1.995 | +4.87% | -0.2757 | +0.4758 | +0.0904 | 0.1383 | 0/25 | FAIL(corr_vol) | **INTERCEPT** | `track_a_corr_vol`, `fast_top5_5d`, `fast_top10_5d`, `fast_top10_5d_ir`, `fast_top10_20d`, `fast_top10_20d_ir`, `fast_corr_size_range` |
| `FS#94` | `C#3344` | **`F#69609`** | `fast_leg` | 0.30 | +7.27% | +7.33% (1.35) | +6.94% (1.30) | 1.985 | +4.64% | -0.2637 | +0.4787 | +0.1002 | 0.1403 | 0/25 | FAIL(corr_vol) | **INTERCEPT** | `track_a_corr_vol`, `fast_top5_5d`, `fast_top10_5d`, `fast_top10_5d_ir`, `fast_top10_20d`, `fast_top10_20d_ir`, `fast_corr_size_range` |

### 5.4 `FS#95..97`（Wave 4+5r2 集成，共 `9` 条；**保留作为 Wave 3B `PR #272` 的 `accepted_only=false` 对照基线**）

| FactorSet | Combine | 因子 ID | 角色 | `s` | `Top5_5d` | `Top10_5d (IR)` | `Top10_20d (IR)` | `IR` | `y2022` | `cvol` | `csz` | `cliq` | `to10_5d` | `∩85/∩80` | 轨道 A | `F11 / ec35cb2` 裁决 | `failed_gates` |
|---|---|---:|---|---:|---:|---|---|---:|---:|---:|---:|---:|---:|:---:|---|---|---|
| `FS#95` | `C#3382` | `F#70797` | `slow_leg` | 0.00 | +8.36% | +8.39% (1.79) | +7.18% (1.51) | 2.549 | +5.64% | -0.2697 | +0.3767 | +0.0942 | 0.1176 | 22/0 | FAIL(corr_vol) | **INTERCEPT** | `track_a_corr_vol`, `slow_top5_5d`, `slow_y2022_excess`, `slow_corr_size_upgrade` |
| `FS#95` | `C#3383` | `F#70796` | `slow_leg` | 0.20 | +8.51% | +8.32% (1.83) | +7.11% (1.52) | 2.667 | +5.24% | -0.2353 | +0.3824 | +0.1219 | 0.1196 | 22/0 | PASS | **INTERCEPT** | `slow_top5_5d`, `slow_y2022_excess`, `slow_corr_size_upgrade` |
| `FS#95` | `C#3384` | **`F#70798`** | `slow_leg` | 0.15 | +8.50% | +8.40% (1.83) | +7.32% (1.56) | 2.638 | +5.35% | -0.2441 | +0.3811 | +0.1149 | 0.1188 | 22/0 | PASS | **INTERCEPT** | `slow_top5_5d`, `slow_y2022_excess`, `slow_corr_size_upgrade` |
| `FS#96` | `C#3385` | **`F#70799`** | `fast_leg` | 0.25 | +8.35% | +8.26% (1.31) | +7.10% (1.11) | 2.159 | +7.55% | -0.2292 | +0.4474 | +0.0974 | 0.1353 | 0/26 | PASS | **INTERCEPT** | `fast_top5_5d`, `fast_top10_5d`, `fast_top10_5d_ir`, `fast_top10_20d`, `fast_top10_20d_ir`, `fast_corr_size_range` |
| `FS#96` | `C#3386` | `F#70801` | `fast_leg` | 0.00 | +8.19% | +7.86% (1.21) | +6.86% (1.01) | 2.159 | +8.37% | -0.2800 | +0.4356 | +0.0566 | 0.1318 | 0/26 | FAIL(corr_vol) | **INTERCEPT** | `track_a_corr_vol`, `fast_top5_5d`, `fast_top10_5d`, `fast_top10_5d_ir`, `fast_top10_20d`, `fast_top10_20d_ir`, `fast_corr_size_range` |
| `FS#96` | `C#3387` | `F#70800` | `fast_leg` | 0.35 | +8.28% | +8.32% (1.33) | +7.25% (1.16) | 2.134 | +7.11% | -0.2074 | +0.4513 | +0.1143 | 0.1373 | 0/26 | PASS | **INTERCEPT** | `fast_top5_5d`, `fast_top10_5d`, `fast_top10_5d_ir`, `fast_top10_20d`, `fast_top10_20d_ir`, `fast_corr_size_range` |
| `FS#97` | `C#3388` | **`F#70803`** | `third_leg` | 0.15 | +8.46% | +8.03% (1.54) | +7.73% (1.52) | 1.873 | +4.57% | -0.2471 | +0.6152 | +0.1678 | 0.1082 | 0/0 | PASS | **INTERCEPT** | `third_ir`, `third_top10_5d` |
| `FS#97` | `C#3389` | `F#70802` | `third_leg` | 0.20 | +8.34% | +7.88% (1.53) | +7.78% (1.55) | 1.874 | +4.43% | -0.2381 | +0.6176 | +0.1752 | 0.1091 | 0/0 | PASS | **INTERCEPT** | `third_ir`, `third_top10_5d`, `third_y2022_excess` |
| `FS#97` | `C#3390` | `F#70804` | `third_leg` | 0.00 | +8.54% | +7.83% (1.46) | +7.65% (1.47) | 1.857 | +4.95% | -0.2733 | +0.6075 | +0.1457 | 0.1066 | 0/0 | FAIL(corr_vol) | **INTERCEPT** | `track_a_corr_vol`, `third_ir`, `third_top10_5d` |

### 5.5 六大已拦截代表候选精确复盘（与 `tests/test_ec35cb2_longonly_gate.py` 100% 吻合）

| 候选因子 ID | 所属集 (`Combine`) | 角色 | 轨道 A | `verdict` | 精确未过门禁键 `failed_gates` | 核心拦截原因 |
|---:|---|---|:---:|:---:|---|---|
| `F#68503` | `FS#90` (`C#3321`) | `fast_leg` | PASS | **INTERCEPT** | `fast_top5_5d`, `fast_top10_5d`, `fast_top10_5d_ir`, `fast_top10_20d`, `fast_top10_20d_ir`, `fast_to10_5d_range`, `fast_corr_size_range` | 头部收益与 IR 全面弱于 `F#66308`，`to10_5d=0.1171 < 0.13` 且 `csz=+0.4720 > 0.43` |
| `F#69596` | `FS#92` (`C#3340`) | `slow_leg` | PASS | **INTERCEPT** | `slow_top5_5d`, `slow_y2022_excess` | `Top5_5d=+8.61% < 9.0%` 且 `y2022=+4.02% < 5.8%`（大盘达标 `csz=+0.4744` 但 2022 防御失守） |
| `F#69609` | `FS#94` (`C#3344`) | `fast_leg` | FAIL | **INTERCEPT** | `track_a_corr_vol`, `fast_top5_5d`, `fast_top10_5d`, `fast_top10_5d_ir`, `fast_top10_20d`, `fast_top10_20d_ir`, `fast_corr_size_range` | `cvol=-0.2637` 越线、`csz=+0.4787 > 0.43` 且头部多头收益/IR 全线不足 |
| `F#70798` | `FS#95` (`C#3384`) | `slow_leg` | PASS | **INTERCEPT** | `slow_top5_5d`, `slow_y2022_excess`, `slow_corr_size_upgrade` | `Top5_5d=+8.50%`、`y2022=+5.35%`、`csz=+0.3811 < +0.435`（`PR #272` 对照保留） |
| `F#70799` | `FS#96` (`C#3385`) | `fast_leg` | PASS | **INTERCEPT** | `fast_top5_5d`, `fast_top10_5d`, `fast_top10_5d_ir`, `fast_top10_20d`, `fast_top10_20d_ir`, `fast_corr_size_range` | `y2022=+7.55%` 亮眼但头部收益/IR 全面低于 `F#66308` 且 `csz=+0.4474 > 0.43` |
| `F#70803` | `FS#97` (`C#3388`) | `third_leg` | PASS | **INTERCEPT** | `third_ir`, `third_top10_5d` | 零重叠与 `y2022=+4.57%` 达标，但 `IR=1.873 < 2.20` 且 `Top10_5d=+8.03% < 9.0%` |

---

## 6. Wave 4 + Wave 5r2 Tier 1 新星与顶级遗珠索引（对接 `Arena 5 (5d)`）

全部单因子均严格满足 `discovery_end_date == "2024-12-31"`、`source == "llm"`；算子模板、F-8/F-9 裁决与挖掘红线详见 [docs/design/ridgeford-v2-llm-mining-playbook.md](../design/ridgeford-v2-llm-mining-playbook.md)。

### 6.1 Wave 4 Tier 1 `Accepted` 新星（`11` 条，全员原生正向；摘自 [v2-m2-wave4](./v2-m2-wave4-audit-and-wave5-calibration.md)）

| 腿 | 路号 | `F#` | 名称 | `cvol` | `csz` | `cliq` | `2sTO` | `Top5 5d` | `mbps` | `IR` / `Fit` | 定位 |
|---|---|---:|---|---:|---:|---:|---:|---:|---:|---|---|
| 腿 A | W4-01 | `69070` | `cash_backed_margin_persistence` | -0.1351 | +0.3175 | +0.1553 | 0.0637 | +2.04% | +16.29 | 0.960 / 0.430 | 四波首破全三维 `Accepted`（`s=0.00`） |
| 腿 A | W4-01 | `68742` | `cash_collection_earnings_gap` | -0.1901 | +0.2632 | +0.0518 | 0.0573 | +5.25% | +34.80 | 1.697 / 1.054 | Wave 4 全场总冠 |
| 腿 A | W4-01 | `68511` | `dividend_liability_cushion` | -0.1543 | +0.4490 | +0.2150 | 0.0329 | +3.16% | +32.44 | 1.159 / 0.527 | 准全三维 `cliq` 最高慢盾 |
| 腿 A | W4-01 | `68697` | `earnings_surprise_absorption` | -0.1612 | +0.3313 | +0.1610 | 0.0748 | +1.19% | +13.89 | 0.846 / 0.380 | 准全三维中频盈利吸收 |
| 腿 A | W4-01 | `69068` | `margin_floor_orderly_discount` | -0.2348 | +0.3366 | +0.0621 | 0.0461 | +1.85% | +34.98 | 1.192 / 0.665 | 高 `IR` 高容量慢盾副手 |
| 腿 B | W4-06 | `68846` | `forecast_revision_valuation_confirmation` | -0.2483 | +0.4586 | +0.1435 | 0.0359 | +2.32% | +38.32 | 1.222 / 0.630 | 腿 B 纯事件 `IR` 冠军 |
| 腿 B | W4-06 | `68748` | `repurchase_income_discount_rank_compression` | -0.2612 | +0.4655 | +0.1018 | 0.0412 | +5.05% | +32.66 | 0.993 / 0.506 | 腿 B 纯治理回购多头王 |
| 腿 B | W4-06 | `68801` | `pledge_income_compressed_tail_defense` | -0.3017 | +0.5671 | +0.1470 | 0.0263 | +3.56% | +46.96 | 1.022 / 0.498 | 超大盘低质押 2022 盾 |
| 腿 B | W4-06 | `68884` | `forecast_express_delivery_surprise` | -0.3341 | +0.6170 | +0.0894 | 0.0394 | +2.60% | +32.44 | 0.928 / 0.460 | 最大盘快报 PEAD |
| 腿 C | W4-07 | `68679` | `sell_cushion_peer_consistency` | -0.2841 | +0.4483 | +0.1485 | 0.0679 | +3.10% | +14.64 | 1.001 / 0.439 | 腿 C 中频 VoV 主力 |
| 腿 C | W4-07 | `68719` | `skew_tail_absorption_balance` | -0.3884 | +0.4713 | +0.0932 | 0.0533 | +4.76% | +22.34 | 0.922 / 0.442 | 腿 C 高凸性中频 VoV 副手 |

### 6.2 Wave 5r2 Tier 1 `Accepted` 新星（`14` 条，全员原生正向；摘自 [v2-m2-wave5r2](./v2-m2-wave5r2-audit-and-f6-f7-verdict.md)）

| 腿 | 路号 | `F#` | 名称 | `cvol` | `csz` | `cliq` | `2sTO` | `Top5 5d` | `mbps` | `IR` / `Fit` | 定位 |
|---|---|---:|---|---:|---:|---:|---:|---:|---:|---|---|
| 腿 A | W5-01 | `70773` | `cycle_incremental_cash_productivity` | -0.1256 | +0.3166 | +0.1063 | 0.0666 | +0.55% | +17.80 | 0.869 / 0.414 | Wave 5r2 唯一全三维 `Accepted` |
| 腿 A | W5-01 | `70427` | `release_recurring_cash_floor` | -0.1564 | +0.2690 | +0.1034 | 0.0566 | +2.52% | +23.96 | 1.288 / 0.660 | 高 `IR` 准全三维主力 |
| 腿 A | W5-02 | `70089` | `cash_conversion_attention_asymmetry` | -0.2040 | +0.6288 | +0.2388 | 0.0283 | +3.35% | +58.12 | 1.376 / 0.775 | 超大盘高流动 `IR` 亚军 |
| 腿 A | W5-02 | `70313` | `franchise_book_premium_compression` | -0.1995 | +0.6468 | +0.2906 | 0.0386 | +1.98% | +29.99 | 0.915 / 0.434 | 极低波高流动大盘盾 |
| 腿 A | W5-02 | `70648` | `capital_light_growth_funding` | -0.2291 | +0.6348 | +0.2201 | 0.0464 | +1.96% | +29.33 | 0.996 / 0.509 | 轻资产自造血大盘副手 |
| 腿 A | W5-02 | `69796` | `operating_scale_attention_divergence` | -0.2540 | +0.6776 | +0.2609 | 0.0317 | +3.57% | +40.72 | 0.928 / 0.463 | 经营规模关注度背离 |
| 腿 A | W5-02 | `69685` | `quiet_research_margin_defense` | -0.2815 | +0.7455 | +0.2655 | 0.0536 | +4.05% | +27.59 | 0.919 / 0.490 | 研发毛利防御多头王 |
| 腿 A | W5-02 | `69791` | `funded_expansion_float_neglect` | -0.2887 | +0.6925 | +0.1967 | 0.0433 | +3.52% | +37.00 | 0.945 / 0.525 | 现金自筹扩张大盘高流动 |
| 腿 A | W5-01 | `69912` | `collection_directional_absorption` | -0.1479 | +0.1535 | -0.0152 | 0.0863 | +4.00% | +22.15 | 1.571 / 0.954 | Wave 5r2 `Accepted` `IR` 总冠 |
| 腿 B | W5-04 | `69985` | `sales_discount_margin_conversion` | -0.2963 | +0.6002 | +0.1738 | 0.0280 | +3.85% | +61.35 | 1.213 / 0.700 | 腿 B `IR` & `mbps` 双冠 |
| 腿 B | W5-04 | `69984` | `payout_normalization_pledge_shield` | -0.2376 | +0.5638 | +0.1734 | 0.0385 | +2.60% | +31.80 | 0.930 / 0.452 | 腿 B 分红低质押盾 |
| 腿 B | W5-04 | `69699` | `earnings_revision_float_defense` | -0.2123 | +0.6370 | +0.2622 | 0.0299 | +0.54% | +42.02 | 0.987 / 0.486 | 腿 B 最低波超大盘盾 |
| 腿 C | W5-08 | `69687` | `diffusion_energy_vov` | -0.2409 | +0.9019 | +0.4490 | 0.0571 | +2.91% | +18.45 | 0.895 / 0.404 | 五波最高市值/流动性日内王 |
| 腿 C | W5-07 | `70132` | `diffusion_upside_participation_floor` | -0.2310 | +0.4715 | +0.1643 | 0.0945 | +3.57% | +10.58 | 0.916 / 0.402 | 腿 C 峰度扩散 VoV 主力 |

### 6.3 顶级 `RejF` 遗珠索引（`Arena 5 (5d)` F-8 样本外验证与 F-9 去重置换重点回收池）

| 遗珠来源与类别 | 代表 `F#`（腿） | 关键实证指标 | 落选原因 / `Arena 5 (5d)` 回收判定 |
|---|---|---|---|
| **Offline-9 F-8 点名四星** | `70051` (腿 A)、`70501` (腿 C)、`70657` (腿 C)、`70500` (腿 C) | `70051`: `IR=1.421, csz=+0.7032, cliq=+0.3712, mbps=+78.09, Top5=+4.11%`<br>`70501`: `IR=1.324, cvol=-0.1371, Top5=+6.51%`<br>`70657`: `IR=1.218, csz=+0.5468, Top5=+6.04%`<br>`70500`: `IR=1.070, cvol=-0.0569, Top5=+5.08%` | 仅卡 `Arena 4 ic1 < 0.015`；在冻结 `b9279fc` `Arena 5 (5d)` 门槛下 **`4/4` 全部 `PASS`** |
| **F-9 去重置换顶星（Wave 5r2）** | `70715` (腿 C)、`69975` (腿 C)、`70282` (腿 C)、`70572` (腿 A)、`70744` (腿 A)、`70167` (腿 B)、`70739` (腿 B) | `70715`: `IR=1.653, Top5=+4.11%` (`dup of #69687`)<br>`69975`: `IR=1.538, cvol=-0.1876, Top5=+7.39%`<br>`70282`: `IR=1.532, Top5=+4.90%, mbps=+33.2`<br>`70572`: `IR=1.324, cvol=-0.1497` (`3D` 感知升级 `70427`)<br>`70744`: `IR=1.314, Top5=+5.89%`<br>`70167`: `IR=1.364, mbps=+79.22, Top5=+5.46%`<br>`70739`: `IR=1.217, mbps=+81.89, Top5=+6.22%` | 均已通过全部 5 项数值门禁，被波内/跨波 FIFO `\|corr\| >= 0.60` 拦截；推荐在 Wave 6 随 `allow_replace`（`ΔIR >= +0.15` + 风格非退化护栏）回收 |
| **Wave 4 高价值遗珠** | `69251` (腿 A)、`68814` (腿 A)、`68876` (腿 A)、`69130` (腿 A)、`68691` (腿 B)、`68913` (腿 C)、`69076` (腿 C) | `69251`: 全三维 `IR=1.008, Top5=+4.49%, mbps=14.10`<br>`68814`: `IR=1.639, Top5=+3.48%, csz=+0.3658, cliq=+0.1453`<br>`68876`: `IR=1.067, cvol=-0.1104`<br>`69130`: `IR=0.952, cvol=-0.1173, mbps=14.92`<br>`68691`: `mbps=+95.17, csz=+0.5141`<br>`68913`: `IR=1.031, cvol=-0.2442`<br>`69076`: `IR=1.006, cliq=+0.1013` | `68876` 已获 Offline-9 `b9279fc PASS`；`69251 / 69130` 分别因 `mbps=14.10 / 14.92 < 15.0` 卡线灵敏度边界，其余待 Wave 6 `Arena 5` 统一重评 |
| **三波 96 遗珠代表** | `67122` (腿 A)、`67232` (腿 A)、`67127` (腿 C)、`67183` (腿 C)、`67126` (腿 C)、`67638` (腿 C)、`67520` (腿 B) | `67122`: `IR=2.396`；`67232`: `IR=2.247`<br>`67127`: `IR=1.236, Top5=+6.55%`；`67183`: `IR=1.113, Top5=+7.01%`<br>`67126`: `IR=1.034, Top5=+7.27%`；`67638`: `IR=1.036, Top5=+5.15%`<br>`67520`: `IR=1.353, Top5=+5.78%`（零线性尾接） | 受双级等权 `ts_mean` 平滑锁死 `2sTO <= 0.033`；机制已抽象至 Playbook §4.3 供 `Arena 5 (5d)` 中频复活 |

---

## 7. v2.4 增量登记总账（`FS#98..116`、`F#70805..72079`、Offline-13 `arena_id = 6`）

全部新增合成信号均核验 `fee_bps = 15.0`、`end_date = "2024-12-31"`、`monotonicity = 1.0`；不含任何样本外信息或 `"eval"` / `"evals"` 原始键。

### 7.1 `Wave 3B` 与 `Backlog #9B–#11B` 核心信号裁决表

| 批次 / 提交 | FactorSet (`Combine`) | 因子 ID | 定位 / `s` | `Top5_5d` | `Top10_5d (IR)` | `Top10_20d (IR)` | `IR / Fit` | `y2022 (DD)` | `7y DD` | `cvol` | `csz` | `cliq` | `to10_5d` | 裁决与关键结论 |
|---|---|---:|---|---:|---|---|---|---:|---:|---:|---:|---:|---:|---|
| Wave 3B (`f5335ef`) | `FS#98` (`C#3400`) | `F#70805` | `PR #272` Gate A / `0.00` | +8.45% | +7.80% (1.47) | +5.80% (1.09) | 1.4243 / 0.9387 | +8.6% (2.28%) | 4.39% | -0.3766 | +0.4765 | -0.0009 | 0.1476 | **Gate A PASS**（`34/34 100%` accepted、`A4_Noise 0.0%`、`mean_ir 0.491725`） |
| Backlog #9B (`114eca3`) | `FS#99` (`C#3405`) | **`F#70808`** | `N16a` 第 3 腿 / `0.25` | +8.62% | **+8.65% (1.75)** | **+8.46% (1.69)** | **1.995** / 1.411 | +4.8% (2.93%) | 3.71% | -0.2475 | **+0.6275** | +0.1832 | 0.1127 | **INTERCEPT**（`0` 重叠；轨 A 全历史第 3 腿纪录，差 `IR/T5/2022/Noise`） |
| Backlog #9B (`114eca3`) | `FS#100` (`C#3409`) | `F#70810` | `N15a` 慢 2.4 / `0.15` | +8.59% | +8.00% (1.66) | +7.52% (1.63) | 2.592 / 1.981 | +4.1% (2.42%) | 4.06% | -0.2302 | **+0.4799** | +0.1855 | 0.1292 | **INTERCEPT**（`A4_Noise 13.5%`，`2022` 与 `IR` 受噪音拖累） |
| Backlog #9B (`114eca3`) | `FS#100` (`C#3410`) | `F#70811` | `N15a` 慢 2.4 / `0.20` | +8.59% | +7.96% (1.66) | +7.45% (1.64) | 2.603 / 1.981 | +4.0% (2.45%) | 4.04% | -0.2226 | **+0.4812** | **+0.1916** | 0.1293 | **INTERCEPT**（慢腿历史最高 `csz/cliq`） |
| Backlog #10B (`7dc506c`) | `FS#107` (`C#3461`) | **`F#71184`** | `N17a` 慢腿 / `0.55` | +9.27% | +9.12% (2.47) | +7.03% (1.75) | **3.027** / 2.370 | +4.8% (1.89%) | **3.22%** | -0.2422 | **+0.4680** | +0.1503 | 0.1617 | 研究 PASS → **H30 `C2 BT#2385` 沪深 300 桶年化 `18.02% → 12.56%` 逊于 `F#68490`** |
| Backlog #10B (`7dc506c`) | `FS#106` (`C#3462`) | `F#71285` | `N17d` 慢孪生 / `0.55` | +9.27% | +9.26% (2.48) | +7.04% (1.70) | 2.971 / 2.312 | +4.8% (1.89%) | **3.22%** | -0.2442 | +0.4611 | +0.1443 | 0.1612 | `N17a` 孪生次选（`Top200 vs 66308 = 17.7%`） |
| Backlog #10B (`7dc506c`) | `FS#105` (`C#3458`) | `F#71261` | `N17b` 第 3 腿 / `0.55` | +8.59% | +7.06% (1.70) | +6.76% (1.51) | 1.670 / 1.044 | +5.0% (2.70%) | 3.51% | -0.2402 | +0.6022 | +0.1555 | 0.1415 | **INTERCEPT**（`3-leg div_mult 1.2902×`，受 `accepted` 稀疏拖累） |
| Backlog #10B (`7dc506c`) | `FS#108` (`C#3459`) | `F#71153` | `N17c` 第 3 腿 / `0.55` | +8.40% | +7.04% (1.70) | +7.04% (1.64) | 1.650 / 1.029 | +5.3% (2.50%) | 3.49% | -0.2483 | +0.6124 | +0.1633 | 0.1489 | **INTERCEPT**（`accepted` 供给不足） |
| Backlog #11B (`e6d5a4b`) | `FS#109` (`C#3507`) | **`F#72075`** | `N19a vol24` / `0.45` | +9.91% | +9.48% (2.45) | +7.93% (1.83) | 2.970 / 2.353 | +5.44% (1.79%) | 3.32% | -0.2403 | +0.4204 | +0.1300 | 0.1516 | **`8/10 INTERCEPT`**（`Top200 vs 66308 = 16.99%`；差 `csz/2022`） |
| Backlog #11B (`e6d5a4b`) | `FS#110` (`C#3508`) | **`F#72074`** | `N19b vol22` / `0.45` | **+10.46%** | **+9.62% (2.57)** | **+8.14% (2.05)** | 3.011 / **2.397** | **+5.74% (1.29%)** | 3.26% | -0.2303 | +0.3359 | +0.0888 | 0.1551 | **`9/10 INTERCEPT`**（`Top200 vs 66308 = 15.92%`；`csz +0.3359 < +0.45`） |

- **Wave 3B `PR #272` 语义核验补充**：`FS#101/102` 验证 `parent_set_id` fail-closed（零泄露；`auto_import_global=false` 下检查 Study 本地 `accepted` 计数 `0` 而报 `0` 切片失败）；`FS#103/104` 验证 `include_ids` 双态一致性（`accepted_only=false` 纳入 `[66300, 66315]`、`accepted_only=true` 严格保留 `[66300]`）。
- **`F#68742` 溯源确诊非导入 Bug（`e6d5a4b`）**：`F#68742`（`cash_collection_earnings_gap`, `W4 accepted`, `arena_ids=[4]`）此前已由 `auto_import_global` 完整跑完 `Study 24` 全部 7 个 `484-bar` 滚动窗，仅因未入选任一切片而不写入 `study_factors`（致 `--study 24` 返回 `404`）；其在 `FS#107` 落选系 `slice 4` 硬门禁 + 5 窗排序落败 + `slice 2` 同源兄弟模板正交撞车，收紧 `|cvol| <= 0.24 / 0.22` 后立即自动入池（`FS#109` 占 `4` 席 `[2, 3, 4, 5]`、`FS#110` 占 `5` 席 `[2, 3, 4, 5, 7]`）。

### 7.2 CSI 800 `Arena 5` Wave 1 & Phase 2B-C 因果 `5d` 子集（`11e3f38`）

- **`FS#111..114` 饥饿对照**：旧 `1d` 门禁（`rank_ic_1d >= 0.015`）在 `Arena 5` `1,235` 枚因子中仅放行 `4` 枚 `Accepted`（`0.25%` 产出率），导致 `accepted_only=true` 因子集被饿死至 **`4 / 1 / 1 / 2`** 枚（`FS#111=[70931,71189,71627,71716]`, `FS#112=[71716]`, `FS#113=[70931]`, `FS#114=[71189,71627]`）；
- **`FS#115 -> FS#116`（Option B）**：静态父集 `FS#115`（`Parent C 326` 枚纯事前日内因子）→ 因果 `5d` 滚动子集 **`FS#116`**（`27u`, `8/8` 切片, **`0/8` 因果违规**, `100% Arena 5` 纯净, `∩85/∩80 = 0/0`）；

| Combine | 因子 ID | `s` | `IR / Fit` | `mbps` | `Top5_5d` | `Top10_5d (IR)` | `Top10_20d (IR)` | `cvol` | `csz` | `cliq` | `to10_5d` | `y2022 (IR)` | `y2024 DD` | 轨道 A | 裁决与校准相关性 |
|---|---:|---:|---|---:|---:|---|---|---:|---:|---:|---:|---:|---:|:---:|---|
| `C#3838` | `F#72076` | 0.00 | 2.095 / 1.398 | 45.58 | +8.52% | +7.71% (1.34) | +6.92% (1.15) | -0.3075 | +0.3283 | -0.0030 | 0.1475 | +5.37% | 4.40% | FAIL(`cvol`) | **INTERCEPT** |
| `C#3837` | `F#72077` | 0.15 | 2.103 / 1.368 | 42.52 | +9.20% | +7.61% (1.36) | +6.70% (1.14) | -0.2796 | +0.3340 | +0.0189 | 0.1509 | +4.88% | 4.41% | FAIL(`cvol`) | **INTERCEPT** |
| `C#3839` | `F#72078` | 0.25 | 2.094 / 1.335 | 40.16 | +9.16% | +7.23% (1.32) | +6.41% (1.10) | -0.2600 | +0.3374 | +0.0341 | 0.1538 | +4.54% | 4.42% | FAIL(`cvol`) | **INTERCEPT** |
| **`C#3840`** | **`F#72079`** | **0.35** | **2.065 / 1.285** | **37.52** | **+9.02%** | **+6.85% (1.28)** | **+6.17% (1.09)** | **-0.2396** | **+0.3405** | **+0.0496** | **0.1572** | **+4.17% (2.27)** | **4.63%** | **PASS** | `all-stock ec35cb2 INTERCEPT`；`ρ_hat +0.1791 vs F#68490 / +0.6513 vs F#66308`；**移交林溪做 H31a 替换 `F#66308`** |

### 7.3 Offline-13（`39ad001`）冻结口径与待建 `arena_id = 6` 参数包

- **CSI 800 换手悬崖提前 `2×`**：较全市场 `Arena 4`（`0.10`），`000906.SH` 悬崖提前至 **`0.05`**（`[0.02, 0.03)` `IR >= 0.80` 率 `20.23%`、`[0.05, 0.06)` 崩至 `0.59%`、`neg-IR = 40.0%`）；
- **PM 冻结待建 `arena_id = 6`（`cn_a_csi800_sector_size_5d_2018_2024`）**：
  - 冻结五维参数包：**`0.009 / 0.22 / 15.0 / 0.10 / 0.80`**（`min_rank_ic_5d = 0.009`, `min_rank_ic_ir_5d = 0.22`, `min_margin_bps = 15.0`, `max_two_sided_turnover = 0.10`, `min_rank_autocorr_1d = 0.80`）；
  - 靶场边界：`universe = "000906.SH"`, `benchmark = "H00300.CSI"`, `neutralize = "sector_size"`, `fee_bps = 15.0`, `discovery_end_date = "2024-12-31"`；实测 `neg-IR` 拦截率 `100.0%`、`G7 = 95/98`（扩池 `23.8×`）；
  - **Wave 2 挖掘目标**：将目标换手收紧至 **`2sTO ∈ [0.018, 0.042]`**，避开 `0.05` 悬崖；
- **收口状态**：**`Parent A (440) + Parent B (469)` 已于 `Item 337`（`6002944`）全量收口并完成 `v2.5` 增补登记（详见 §3.3 与 §8）。**

---

## 8. v2.5 增量登记总账（Arena 5 Phase 2B-AB，`6002944`，`FS#117..122`、`C#4793..4803`）

本节指标严格只读溯源 `git show 6002944:docs/experiments/v2-m2-csi800-arena5-phase2b-ab-study24.md`；全部 `11` 组新组合（Wave-1 `9` 组 + Wave-2 `s=0.50` 救援 `2` 组：`flow` 与 `all`）均核验 **`fee_bps = 15.0`**、**`end_date = "2024-12-31"`**、**`monotonicity = 1.000`** 及完整 `7/7` 逐年归因（`s=0.00` 彻底省略 `post_neutralize`；不含任何 `"eval"` / `"evals"` 原始键）。

### 8.1 全量 `11` 组新组合（`C#4793..4803`）与 Track-A 领头信号总表

| 腿别 (`FS#`) | Combine (`F#`) | `s` | 轨道 | `IC 5d/20d` | `Top5_5d` (`IR`) | `Top10_5d (IR)` | `Top10_20d (IR)` | `AnnEx / IR / Fit` | `m_bps` | `to10_5d (2sTO)` | `cvol / csz / cliq` | `2022 (DD)` | `2024 (DD)` | `7y DD` |
|---|---|---:|---|---|---|---|---|---|---:|---|---|---:|---:|---:|
| `fund` (`120`) | `C#4798` (`F#72084`) | `0.00` | B | `0.0492/0.0718` | `+8.62%` | `+8.10% (1.75)` | `+6.81% (1.52)` | `+6.78% / 2.385 / 1.756` | `54.5` | `0.1790 (0.0514)` | `-0.2669 / +0.1806 / -0.0222` | `+3.97% (2.04%)` | `+5.63% (6.12%)` | `6.12%` |
| **`fund` (`120`)** | **`C#4795` (`F#72089`)** | **`0.15`** | **A★** | `0.0471/0.0689` | **`+8.77%` (`1.67`)** | `+7.95% (1.76)` | `+6.70% (1.52)` | **`+6.61% / 2.405 / 1.749`** | `52.8` | `0.1803 (0.0518)` | `-0.2454 / +0.1821 / -0.0063` | `+3.77% (1.99%)` | `+5.35% (5.97%)` | `5.97%` |
| **`fund` (`120`)** | **`C#4794` (`F#72087`)** | **`0.25`** | **A** | `0.0457/0.0669` | `+8.73%` (`1.67`) | `+7.88% (1.77)` | `+6.51% (1.47)` | `+6.48% / 2.410 / 1.735` | `51.4` | `0.1814 (0.0522)` | `-0.2306 / +0.1829 / +0.0045` | `+3.62% (1.95%)` | `+5.12% (5.86%)` | `5.86%` |
| `flow` (`122`) | `C#4793` (`F#72081`) | `0.00` | B | `0.0546/0.0829` | `+7.22%` | `+6.66% (1.23)` | `+6.58% (1.22)` | `+6.21% / 1.868 / 1.317` | `42.1` | `0.2102 (0.0611)` | `-0.3423 / +0.0385 / -0.2735` | `+5.99% (1.59%)` | `+3.64% (6.79%)` | `6.79%` |
| `flow` (`122`) | `C#4801` (`F#72083`) | `0.15` | B | `0.0521/0.0795` | `+6.92%` | `+6.41% (1.23)` | `+6.52% (1.22)` | `+6.00% / 1.891 / 1.310` | `39.9` | `0.2135 (0.0622)` | `-0.3108 / +0.0390 / -0.2533` | — | — | `6.62%` |
| `flow` (`122`) | `C#4796` (`F#72085`) | `0.25` | B | `0.0502/0.0769` | `+6.98%` | `+6.35% (1.23)` | `+6.61% (1.25)` | `+5.82% / 1.899 / 1.296` | `38.1` | `0.2154 (0.0632)` | `-0.2884 / +0.0393 / -0.2389` | `+5.44% (1.44%)` | `+2.81% (6.53%)` | `6.53%` |
| **`flow` (`122`)** | **`C#4803` (`F#72090`)** | **`0.50`** | **A★** | `0.0451/0.0698` | `+6.45%` (`1.08`) | `+5.73% (1.18)` | `+6.85% (1.37)` | `+5.26% / 1.879 / 1.219` | `32.9` | `0.2211 (0.0661)` | `-0.2280 / +0.0397 / -0.1994` | `+4.76% (1.42%)` | `+1.73% (6.30%)` | `6.30%` |
| `all` (`121`) | `C#4797` (`F#72086`) | `0.00` | B | `0.0595/0.0899` | `+9.15%` | `+8.26% (1.60)` | `+7.89% (1.74)` | `+7.61% / 2.397 / 1.870` | `61.1` | `0.1770 (0.0515)` | `-0.3520 / +0.2480 / -0.0764` | `+6.57% (2.08%)` | `+6.21% (4.14%)` | `4.14%` |
| `all` (`121`) | `C#4800` (`F#72088`) | `0.15` | B | `0.0571/0.0865` | `+8.97%` | `+8.09% (1.59)` | `+7.74% (1.78)` | `+7.43% / 2.443 / 1.884` | `58.6` | `0.1805 (0.0525)` | `-0.3227 / +0.2532 / -0.0536` | — | — | `3.83%` |
| `all` (`121`) | `C#4799` (`F#72082`) | `0.25` | B | `0.0552/0.0840` | `+8.65%` | `+7.97% (1.61)` | `+7.55% (1.80)` | `+7.27% / 2.463 / 1.878` | `56.3` | `0.1823 (0.0534)` | `-0.3018 / +0.2563 / -0.0377` | `+6.12% (2.07%)` | `+5.74% (3.72%)` | `3.72%` |
| **`all` (`121`)** | **`C#4802` (`F#72091`)** | **`0.50`** | **A★** | `0.0500/0.0767` | `+8.43%` (`1.54`) | `+7.93% (1.69)` | `+7.23% (1.81)` | **`+6.73% / 2.457 / 1.803`** | `49.4` | `0.1888 (0.0563)` | `-0.2452 / +0.2628 / +0.0044` | **`+5.52% (2.06%)`** | **`+4.87% (3.35%)`** | **`3.41%`** *(Calmar `1.971`)* |
| **`id` (`116`*)** | **`C#3840` (`F#72079`)** | **`0.35`** | **A★** | `0.0354/0.0550` | **`+9.02%` (`1.31`)** | `+6.85% (1.28)` | `+6.17% (1.09)` | `+4.84% / 2.065 / 1.285` | `37.5` | **`0.1572`** `(0.0533)` | `-0.2396 / +0.3405 / +0.0496` | `+4.17% (2.08%)` | `+3.61% (4.63%)` | `4.63%` |

- **Track-A 领头信号定位与 `CONSTITUENT_MATCHED` 边界**：`F#72089`（Leg A `fund s15`，备选更低波 `F#72087 s25`）、`F#72090`（Leg B `flow s50`）、`F#72079`（Leg C `intraday s35`，`Item 320`）、`F#72091`（Unified `all s50`，`sl5/sl6` 自动增配 `intraday` 至 `29%/46%` 将 `2024 DD` 压至 `3.35%`）；全市场 `lgcap` 护栏（`csz >= +0.32 & to10_5d <= 0.18`）下仅 `F#72079` 同时达标，其余 3 条原生在 `000906.SH` 挖掘，适配 `H31b` `CONSTITUENT_MATCHED` 成分股内选股口径以避免双重市值偏向。

### 8.2 纯中证 800 三腿正交与分散化表（`export-scores` + `fc_3322` 二次校准，零 `factor corr`）

基于 `export-scores`（`849,500` 行、`1,699` 日、`bad=0`）与固定 `fc_3322` 二次校准（`n=15`, `MAE = 0.0140`, `MaxErr = 0.0357`）：

- **成对 `Top-200` 重合（`Jaccard`） / 校准 Spearman**：
  - `F#72089 (fund)` vs `F#72079 (intraday)`：**`8.41%`**（`J=0.0442`） / **`+0.0894`**
  - `F#72090 (flow_event)` vs `F#72079 (intraday)`：**`7.50%`**（`J=0.0391`） / **`+0.0902`**
  - `F#72089 (fund)` vs `F#72090 (flow_event)`：**`20.92%`**（`J=0.1174`） / **`+0.3685`**
  - 对照现役双冠：`F#72090` vs `F#68490 / F#66308` = `14.88% (+0.2549) / 9.59% (+0.1518)`；`F#72089` vs `F#68490 / F#66308` = `31.64% (+0.5774) / 11.52% (+0.1627)`；`F#72079` vs `F#68490 / F#66308` = `14.05% (+0.1791) / 43.34% (+0.6514)`。

| 组合方案（权重） | `div_mult` | `blend_corr_size` | `blend_corr_liq` | `blend_corr_vol` | 相对基线比较 |
|---|---:|---:|---:|---:|---|
| 现役全市场 3 腿基线 `[68490, 66308, 70808] (34/51/15)` | **`1.2739×`** | `+0.5385` | `+0.1077` | `-0.3084` | 现役 3 腿基线 |
| **纯 Arena 5 3 腿 `[72089, 72079, 72090] (34/51/15)`** | **`1.4425×`** | `+0.3484` | `-0.0098` | `-0.3460` | **`+0.1686×`** vs 现役基线（`H31b` 主推荐） |
| **纯 Arena 5 等权 3 腿 `[72089, 72079, 72090] (33/33/33)`** | **`1.4823×`** | `+0.2778` | `-0.0772` | `-0.3523` | **`+0.2084×`** vs 现役基线（`SHRUNK_MINVAR` 基准） |
| 混编 3 腿 `[68490, 66308, 72090] (34/51/15)` | **`1.3547×`** | `+0.4532` | `+0.0367` | `-0.3240` | `+0.0808×`（补 `flow` 正交腿） |
| 混编 3 腿 `[72089, 66308, 70808] (34/51/15)` | **`1.3506×`** | `+0.4659` | `+0.0456` | `-0.3349` | `+0.0767×` |
| 纯 Arena 5 2 腿 `[72089, 72079] (40/60)` | `1.3328×` | `+0.3694` | `+0.0363` | `-0.3224` | `+0.0971×` vs 现役 2 腿 `[68490, 66308]` (`1.2357×`) |

### 8.3 假设 `A5-H1` / `A5-H2` 与在途 `Backlog #12B` 引用说明

- **假设 `A5-H1`**：`FS#122 flow_event` 中 `74.4%` (`29/39`) 因子位于 `CSI 800` `2sTO = 0.05` 扣费悬崖右侧（`p50 = 0.0686`），致 `F#72090` 的 `2024` 净超额跌至 `+1.73% (IR 0.44)`、`to10_5d = 0.2211`、`m_bps = 32.9`。待 `Arena 6`（`max_2sTO <= 0.10`）新矿上线后收紧 `max_two_sided_turnover: 0.20 -> 0.08`，可证伪预测 `2024 >= +3.5%`、`to10_5d <= 0.18`、`IR >= 2.10` 且与 `intraday` `Top-200 <= 12%`；若 `fill < 50%` 或 `IR < 2.0`，则证伪「纯换手拖拽假说」，确认弱势源自流动性因子失效（`cliq = -0.1994`）。
- **假设 `A5-H2`**：在 `H31b` `CONSTITUENT_MATCHED` + `SHRUNK_MINVAR` 回测下，纯 `Arena 5` 3 腿 `[72089, 72079, 72090]`（等权 `div_mult = 1.4823×`）预测可击败单一 `Parent All` `F#72091`（`Calmar 1.971 / IR 2.457`），可证伪预测 `Calmar >= 2.2` 且 `7y IR >= 2.65`；若仍跑输 `F#72091`，则说明 `FS#121` 在 `sl5/sl6` 的滚动动态族系切换（`intraday` `29%/46%`）优于静态协方差收缩权重。
- **在途 `Backlog #12B` 引用说明**：`Backlog #12B` 正在独立工作树 `alpha-v2-m1-m2-audit` 并行运行（本分支严格隔离、零跨工作树读写），其产出结果与 `H31a / H31b` 回测裁决**待 `Backlog #12B` 完工后统一增补入 `v2.6`**。

---

## 9. 边界声明与待办交接

1. **严格只读与零冲突边界**：本台账位于 `docs/experiments/v2-alpha-signal-registry.md`，配套门禁工具独立位于 `scripts/check_ec35cb2_longonly_gate.py`，零改动 `scripts/audit_combine_signals.py`、`.qsuite.toml` 及两份历史共享验收文档，维持与并行分支 `yizhenfei/alpha-v2-m1-m2-audit` 的 `0` 分叉冲突面。
2. **后续跟进**：Offline-16 已完成 `v2.5` 信号谱系登记（`FS#117..122`）与 `Arena 6` Hybrid GP 种子模板刷新（`FS#120 / FS#122`）；待 `Backlog #12B` 完工、Wave 3C `PR #279/#281/#271/#275` 上线 `--live` 验收（`scripts/accept_qsuite_wave3c_scaffold.py`）、`arena_id = 6` 建场与 `H31a / H31b` 回测裁决落地后，统一推进 **`v2.6`**。
