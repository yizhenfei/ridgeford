# Alpha 侧 `v2` 合并前工程 QA 与防回退红线清单（Offline-3）

- **交付日期**：2026-12-27
- **适用分支**：`yizhenfei/alpha-wave2b-stage1`（`v2-M2` 合并前 QA 门禁与 Wave 4+ 发令前校验）
- **定位**：汇总当前仓库已验证的盲态隔离、PR #255 费率穿透、PR #256 五阶段水印守恒、三波 `4,160` 候选法医谱系与 TI600 离线单测门禁，作为 Alpha 侧合入 `v2` 前的一站式可执行放行清单。

---

## 1. 盲态隔离与零未来数据泄露红线（Blind-State Guard）

| 检查项 | 门禁标准 | 验证方式 / 证据资产 |
|---|---|---|
| **1.1 快照递归零 `"eval"` 键** | 全部 5 份已提交 PR #256 纯元数据快照递归扫描 **`0` 个 `"eval"` 键**（严禁任何 `Arena 1 / 3` 或 `> 2024-12-31` 评测指标泄露） | `tests/test_wave2b_and_m2_audits.py::test_committed_pr256_snapshots_have_zero_eval_keys` + 对抗注入自检 |
| **1.2 元数据白名单剥离** | `audit_v2_m2_wave{1,2,3}.py` 的 `extract_meta()` 严格仅保留 `META_KEYS` 白名单字段，输入含嵌套 `"eval"` 时 100% 剥离 | `tests/test_wave2b_and_m2_audits.py::test_extract_meta_strips_eval_payload_across_all_audit_scripts` |
| **1.3 `Arena 4` 严格样本内边界** | 全部三波入库评测因子（`2,161` 条 = `90 Acc + 2,071 RejF`）100% 满足 `discovery_end_date == "2024-12-31"`；绝不碰 `Study 24` 未解锁 Segment 2（`unlocked_at = null`） | `scripts/analyze_m2_3wave_forensics.py`（`all_in_sample_2024_12_31 == True`） |
| **1.4 工作区配置零污染** | `.qsuite.toml` 零改动；临时文件仅放 `scratch/`（不提交进 Git）；不触碰 `Study 22 / 23 / 24 / 25`、不 `git push`、不合 `main` | `git status -sb` + `git diff --name-only .qsuite.toml` |

---

## 2. PR #255 费率穿透与防双扣红线（`Study 24`, `fee_bps = 15.0`）

> 依据 [`v2-wave2a-platform-acceptance.md`](./v2-wave2a-platform-acceptance.md) 实测验证基线（A1–A4）：

- **2.1 会计闭环基线**：
  - `Study 24`（`fee_bps = 15.0`，等效双边 `30 bps RT`）单因子与滚动合成自动评测无需传 `--fee-bps` 即准确继承 `15.0`；
  - 24–35 项信号 / IC / RankIC / 风格 / 换手 / 覆盖率指标与 `fee_bps = 0.0` 对照最大差值 **`0.000e+00`**；
  - **`margin_bps` 已确证为净口径**（`Δ === 15.000000000 bps`）。
- **2.2 因子集防双扣铁律（合并前必查配置）**：
  - 在 `Study 24`（`fee_bps = 15.0`）上新建或更新 `configs/factor_sets/*.json` 时，**务必省略 `round_trip_cost_bps` 或显式置 `0.0`**；
  - **严禁沿用旧 `round_trip_cost_bps: 35.0`**（显式传入会在已扣 `30 bps RT` 的净收益上叠加再扣 `35 bps RT`，形成等效 **`65 bps RT` 双扣**，误杀高价值慢/中速因子）；
  - `Study 22`（`fee_bps = 0.0`）历史配置保持只读兼容，不作破坏性修改。
- **2.3 三项已知非阻断平台观察项（防踩坑备忘）**：
  1. `factor list --sort` 使用 `--sort top5_ann_excess_5d`（勿用 `--sort net_top5_excess_5d`，CLI 下划线与服务端枚举错配会返回 HTTP 400）；
  2. `eval-backfill --study 24 --segment 1` 暂不将旧 `0.0` `linear` 模型标为缺失 `15.0` 摘要；
  3. 滚动合成去重哈希不含 `study.fee_bps`，同配跨费率对照可能触发 HTTP 409。

---

## 3. PR #256 五阶段水印守恒与 `arena_rejections` 完整性红线

| 不变量编号 | 五阶段守恒断言（基线 → 试点 → Wave 1 → Wave 2 → Wave 3） | 精确验收基线 | 回归测试护栏 |
|---|---|---|---|
| **W-1** | `--kind expr --max-discovery-end-date 2024-12-31 --exclude-source manual` | **`20,547 → 20,554 (+7) → 21,117 (+563) → 21,981 (+864) → 22,715 (+734)`**，总增量 **`+2,168 === 7 + 563 + 864 + 734`** | `test_five_stage_watermark_conservation_exact` |
| **W-2** | 合规 `all kinds === expr` 且 `manual` 来源恒定 | 全五阶段 `all_kinds == expr` 且 **`manual === 116`** 零漂移 | `test_five_stage_watermark_conservation_exact` |
| **W-3** | `Arena 1`（`2026-12-04`）纯元数据哨兵与非目标靶场零漂移 | **`10/10` 哨兵**恒为 `2026-12-04`；`Arena 1 = 45,926`、`Arena 2 = 20,545`、`Arena 3 = 186` 计数零变动 | `test_watermark_guard_rejects_corrupted_snapshots` |
| **W-4** | 历史旧因子（`id <= 66236`）复命中与 `arena_rejections` 纯净度 | `rehit_historical_count == 0`、`rehit_over_watermark_rejected_tightened == 0`；累计 `1,715` 条 `arena_rejections`（`1,714 quality_failed + 1 合法 too_correlated`），**`0` 例 `TooComplex / stored_equivalent_expr / parse_error`** | 5 份快照 `p1_checks / p2_checks` 全 `True` |

> **Wave 4 完工后增量延续规则**：第 6 阶段快照须保持 `Δ_compliant === N_new_wave4 + N_rehit_acc`、10 哨兵零变动、`0` 个 `"eval"` 键，且将新快照加入 `tests/test_wave2b_and_m2_audits.py` 扩展六阶段闭环。

---

## 4. Wave 1 → Wave 4 挖掘提示词避坑红线与 `v2` Alpha 信号谱系总登记

### 4.1 提示词与实盘对齐红线（Wave 4+ 发令前必过静态检查）

1. **换手窗锁定 `2sTO ∈ [0.05, 0.12]`**：强制 `10–25d` + `ts_decay_linear`，避开 `< 0.04`（`75.6%` 高 IR 被 `rank_ic_1d < 0.015` 斩杀 + `50–67%` 慢窗去重撞车）与 `> 0.12`（扣费致 `IR >= 0.80` 跌至 `3.7%`）。
2. **根治自动翻号防回退（`86.7% → 33.3% → 0.0%`）**：全线严禁线性加法 `cap/vol` 尾接；统一采用乘法容量加权 **`mul(quality, sqrt(cs_rank(circ_cap)))`**（`72.0%` 高流动低波率）或 **`mul(quality, add(0.5, mul(0.5, cs_rank(circ_cap))))`**。
3. **量纲正确部分去波 + 禁硬剥波**：统一显式写出 **`sub(core, mul(0.45, mul(beta, vol)))`**；严禁错量纲 `sub(core, w*beta)`（`IR -0.558`）、双阶连环 `ts_regbeta_if`（`IR -0.146 / Top5 -3.37%`）与行业 OLS 硬剥波（`0/20` 全灭）；实盘优先 `s=0.00` 原生免去波范式（`F#67524` 标杆）。
4. **三支零重叠纯净腿与字段白名单**：
   - 全 8 路绑定 `--arena 4 --model-id 20`，零出现非标字段与不存在算子（100% 对齐 `capabilities.json`）；
   - 全线禁 `ownership / etf`；腿 A（W4-01/02）禁 `id_*`；腿 B（W4-03..06）禁 `fin_*` 与 `id_*`；腿 C（W4-07/08）禁 `fin_*` 与 `-id_vol`；W4-02（F9 墓碑治理）显式禁硬截断，仅用连续平滑软惩罚 `log1p(to_raw_number(raw_close))`。

### 4.2 `v2` Alpha 信号谱系总登记册（三波 `4,160` 候选严格样本内 `<= 2024-12-31` 汇总）

| 资产层 / 纯净腿 | 产出规模 | 核心代表因子（`Arena 4`, `discovery_end_date == 2024-12-31`） | `Study 24` 角色与实盘范式适配度 |
|---|---:|---|---|
| **三波正式 `Accepted` 总池** | **`90` 条**（W1 `60` + W2 `21` + W3 `9`） | Wave 3 Tier 1（`5` 条全员 `cliq >= +0.05` & `csz >= +0.26`）：`F#67863`（腿 B 总冠 `IR=1.368, cvol=-0.200`）、`F#68388` / `F#68301` / `F#68484`（腿 C VoV 高流动）、`F#68373`（腿 B 2022 防御 `mbps=+82.1`） | 零 `fin_*` 重叠即刻补齐三支纯净腿；Wave 2 冠军慢腿 `F#67524 (s=0.00)` 已成实盘总冠标杆 |
| **高价值 `RejF` 遗珠 — 腿 A 基本面** | **`77` 条**（`100%` 仅卡 `ic1 < 0.015`） | `F#67122`（`IR=2.396, cvol=-0.147, Top5=+5.86%`）、`F#67232`（`IR=2.247, cvol=-0.118`）、`F#67234`（`IR=2.022, cliq=+0.254`）、`F#66516`（`IR=1.996, cvol=-0.082`） | 天然近零波高流动慢底座，可直接纳入 `Study 24` `s=0.00` 滚动因果切片候选池 |
| **高价值 `RejF` 遗珠 — 腿 B 零重叠 `alpha_c`** | **`14` 条**（零 `fin_*` & 零 `id_*`） | `F#67520`（`IR=1.353, Top5=+5.78%, mbps=+96.6`）、`F#67511`（`IR=1.294, cvol=-0.084, cliq=+0.268`）、`F#67403`（`IR=1.138, cvol=-0.023, Top5=+6.39%`） | 补齐第 3 腿高流动原生免去波候选，零算力即插即测 |
| **高价值 `RejF` 遗珠 — 腿 C 纯快日内** | **`5` 条**（全员 `cvol ∈ [-0.147,-0.057]`） | `F#67127`（`IR=1.236, Top5=+6.55%`）、`F#67183`（`IR=1.113, Top5=+7.01%`）、`F#67638`（`cvol=-0.057, cliq=+0.284`）、`F#67126`（`Top5=+7.27%`）、`F#67109`（`Top5=+6.99%`） | 解放 `F#66308` 摆脱 `s=0.50` 依赖的直接零泄露离线候选池 |
| **慢窗去重撞车池（`RejF` 过全 5 门禁）** | **`57` 条**（W1 `24` + W2 `22` + W3 `11`） | 饱和红海：`intraday+cap_val+ohlcv`（`66.7%`）、`benchmark+ohlcv`（`66.7%`）、`fundamental+cap_val`（`50.0%`） | 佐证 Wave 4 必须切入 `2sTO ∈ [0.05, 0.12]` 中频窗；未饱和蓝海为事件（`0%`）与纯大单（`0%`） |

---

## 5. 合并前一键离线门禁命令（TI600 `ruff + pytest` + 护栏核验）

```bash
# 1) TI600 Ruff 静态检查（零告警）
uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
  ruff check --no-cache scripts/ tests/

# 2) TI600 全量离线 pytest 回归（覆盖 PR #256 五阶段水印 + 盲态零 eval + 三波法医逻辑 + Wave 4 八路 CLI 合规）
uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
  pytest -q tests/

# 3) Git 安全护栏核验（确认 .qsuite.toml 零改动、无 scratch/ 跟踪污染、仅在工作分支）
git status -sb && git diff --stat .qsuite.toml
```
