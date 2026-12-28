# QSuite Wave 3C（`6f959fbfc248` / `proto = 50`）五门禁双维度生产实测验收报告

- **验收日期**：2026-12-28
- **服务端基线**：`qsuite 0.1.0`，`build_id = 6f959fbfc248-linux-x86_64`，`protocol_version = 50`（含 PR #271 / #274 / #275 / #273 / #279；`PR #281` GP 未纳入 Wave 3C，本轮未运行 GP）
- **本机 CLI 基线**：`~/.local/bin/qsuite`（`qsuite 0.1.0 (6f959fbfc248-macos-aarch64)`，`which -a qsuite` 唯一命中、零 PATH 遮蔽）
- **认证角色**：`{"authenticated": true, "enabled": true, "role": "research", "username": "agent-research-mac", "via_token": true}`
- **新设生产靶场**：**`Arena 6`**（`id = 6`，`cn_a_csi800_sector_size_5d_2018_2024`，`000906.SH` / `H00300.CSI` / `sector_size` / `fee_bps = 15.0` / `ic_horizon = 5` / `2018-01-02..2024-12-31`）
- **盲态与隔离核验**：
  - 执行前（pre-flight）与执行后（post-flight）均实测核验 **`Study 24`（`ridgeford_abs_v2`）与 `Study 26`（`ridgeford_abs_v2_csi800`）**：`current_segment_seq == 1`，`Segment 2` `unlocked_at == null`（**`LOCKED`**）；
  - 全程未运行 `codex exec`、未运行 GP、未启动 8 路 Wave 2、未修改 `.qsuite.toml` / `strategies/` / `factors/` / `main`、未执行 `git push`；
  - 对 `Arena 1 / 3` 零读取任何绩效指标；落盘快照 JSON 经递归校验 **`0` 个 `"eval"` 键、`0` 个 `"evals"` 键、`0` 凭据泄露、`0` 个人路径泄露、`0` OOS 日期泄露**。
- **验收脚本与单测**：[`scripts/accept_qsuite_wave3c_scaffold.py`](../../scripts/accept_qsuite_wave3c_scaffold.py)、[`tests/test_wave3c_scaffold.py`](../../tests/test_wave3c_scaffold.py)、[`tests/test_wave3c_live_acceptance.py`](../../tests/test_wave3c_live_acceptance.py)
- **脱敏验收快照**：[`docs/experiments/data/qsuite_wave3c_acceptance_snapshot.json`](./data/qsuite_wave3c_acceptance_snapshot.json)

---

## 0. 五门禁双维度验收计分总表

| 门禁 | 覆盖 PR / 议题 | ① 功能规格满足度 | ② 数值 / 因果 / 口径准确性 | 综合结论 | 核心实证摘要 |
|---|---|---|---|---|---|
| **Gate 1** | `PR #271`（Item `164`：`5d` 主准入门槛） | **PASS** | **PASS** | **`PASS`** | CLI 与服务端均为 `6f959fbfc248` / `proto = 50`；`Arena 1..5` 保持 `ic_horizon = 1`；`Arena 1` 计数 `3378/42548` 及 `10/10` 水印哨兵完好；`3/3` 非法参数拦截（`$0`）；幂等创建 **`Arena 6`（`id = 6`）** 并核验 17 项字段精确持久化 |
| **Gate 2** | `PR #274`（Item `166`：硬排除、禁自动翻号与风格护栏） | **PASS** *(9 项 CLI 参数 + 4/4 HTTP 400 + 持久化 + 模型生成)* | **`SEALED_NO_REBILL_AFTER_TRANSIENT_LOCK`** *(评测落库段封存零重计费)* | **`SEALED_NO_REBILL_AFTER_TRANSIENT_LOCK`** | `--help` 9 项参数齐备；`4/4` 负向探针 `HTTP 400` 拒绝且提案数保持 `67`；`proposal 68` 护栏字段精确落库。`task 6212` 于 `20:10:40Z` 撞上瞬态 `data store lock busy` 退出；平台运维服务端日志第 3 行核实唯一一次模型请求（`GPT-6.3 Astra`, `input=11004`, `output=820` tokens）已正常返回非空响应，按铁律原样封存零重试 |
| **Gate 3** | `PR #275`（Item `184`：`proposal_id / job_id` 血缘归因与 RBAC 隔离） | **PASS** | **PASS** | **`PASS`** | 历史 `Arena 5` 全部 `8/8` 任务（`proposal 60..67` / `job 3448..3455`）双筛选器 ID 集合与总数 100% 一致、逐行外键精确闭合（合计 `1,235` 因子 = `4` acc + `1,231` rej、`277` 条拒收）；`999999` / 跨靶场 / `Arena 2` 管理员遗留脱敏 / `Arena 6` `8/8` 空集合全部零 Oracle；自提 `model_id=1` `proposal 1 / job 3078` 口径差异已显式记录 |
| **Gate 4** | `PR #273`（Item `187`：`positions.csv` 申万一级行业列） | **PASS** | **`UPSTREAM_PIT_STATIC_BACKFILL_FINDING`** | **`PASS_WITH_UPSTREAM_PIT_FINDING`** | `bt 2522`（`141,552` 行）精确 10 列、A 股 `138,642/138,642`（`100.0%`）覆盖 `31` 个申万 2021 一级行业、`IC/IF` 期货 `2,910/2,910`（`100.0%`）干净为空、与 `holdings_attribution` 对账 **`0.000000` 误差**、`bt 2536` 交叉验证一致；但两笔导出均检出 **`0/1,065` 股票发生行业切换**且 **`3,824` 行申万 2021 新行业（`801950..801980`）早于 `2021-12-13` 出现**，指向上游 `security_industry` 表静态回填 |
| **Gate 5** | `PR #279`（复合因子 `factor corr` 修复与超时重试封顶） | **PASS** | **PASS** | **`PASS`** | 串行单笔完成三档：`2×2`（`task 6218`, `319.21s`, `attempts=1`）、`6×6`（`task 6227`, `753.31s`, `attempts=3`）、`15×15`（`task 6245`, `462.72s`, `attempts=10`），全部 `failures=0`、`resource_rejections=0`、`snapshot_bound=1`、`diag_err=0.0`、`sym_err=0.0`，跨档 `corr(68490,66308)` 与 `6×6` 子矩阵误差均为 **`0.00e+00`**，彻底消除 `#3367/#3365/#3349` 死锁 |

---

## 1. Gate 1 — `PR #271`（Item `164`：`5d` 主准入门槛）— `PASS`

### 1.1 版本、协议与存量靶场完整性
- CLI：`qsuite 0.1.0 (6f959fbfc248-macos-aarch64)`（`which -a qsuite` 唯一命中 `~/.local/bin/qsuite`）。
- 服务端：`build_id = 6f959fbfc248-linux-x86_64`，`protocol_version = 50`，`mining_arenas.supported_ic_horizons = [1, 5]`，`default_ic_horizon = 1`，`admission_gate_fields` 含 `ic_horizon`、`min_rank_ic`、`min_rank_ic_ann_ir`。
- 存量 `Arena 1..5` 核验（元数据口径，零 `Arena 1/3` 绩效读取）：

| `arena_id` | 名称 | `ic_horizon` | `accepted_factor_count` | `rejected_factor_count` | 结论 |
|---:|---|---:|---:|---:|---|
| `1` | `legacy_baseline_range` | `1` | `3,378` | `42,548` | **PASS**（合计 `45,926` 完好） |
| `2` | `A股多因子策略_range` | `1` | `2,076` | `18,469` | **PASS** |
| `3` | `A股_2025_01_2025_06` | `1` | `0` | `186` | **PASS** |
| `4` | `cn_a_sector_size_2018_2024` | `1` | `164` | `4,288` | **PASS** |
| `5` | `cn_a_csi800_sector_size_2018_2024` | `1` | `4` | `1,231` | **PASS** |

- `Arena 1` 全局水印哨兵因子（`factor list --arena 1 --kind expr --q <name>` 纯元数据核验）：全部 **`10/10` 完好**（ID `45808, 45793, 45756, 45713, 45706` 保持 `accepted`，ID `45926, 45925, 45924, 45923, 45922` 保持 `rejected`，`discovery_end_date` 全部维持基线 `2026-12-04`）。

### 1.2 负向参数拦截（`$0`）
| 探针 | 传入非法参数 | 退出码 | 拦截响应 | 结论 |
|---|---|---:|---|---|
| `probe_1a` | `--ic-horizon 3d` | `2` | `invalid_argument`: `[possible values: 1d, 5d]` | **PASS** |
| `probe_1b` | `--min-rank-ic 0` | `1` | `HTTP 400 invalid_request`: `min_rank_ic must be finite and within (0.0, 1.0]` | **PASS** |
| `probe_1c` | `--min-rank-ic 1.5` | `1` | `HTTP 400 invalid_request`: `min_rank_ic must be finite and within (0.0, 1.0]` | **PASS** |

3 项探针后 `mining-arena list` 总数仍为 `5`，零脏数据建单。

### 1.3 正式生产 `Arena 6`（`id = 6`）创建与持久化回读
| 字段 | 期望值 | `mining-arena show 6` 实测值 | 判定 |
|---|---|---|---|
| `id` | `6`（幂等新建） | `6` | **PASS** |
| `name` | `cn_a_csi800_sector_size_5d_2018_2024` | `cn_a_csi800_sector_size_5d_2018_2024` | **PASS** |
| `market` / `bar_interval` | `cn_a` / `1d` | `cn_a` / `1d` | **PASS** |
| `universe` / `benchmark` | `000906.SH` / `H00300.CSI` | `000906.SH` / `H00300.CSI` | **PASS** |
| `neutralize` / `exec_price` | `sector_size` / `open` | `sector_size` / `open` | **PASS** |
| `fee_bps` / `min_list_days` | `15.0` / `60` | `15.0` / `60` | **PASS** |
| `start_date` / `end_date` | `2018-01-02` / `2024-12-31` | `2018-01-02` / `2024-12-31` | **PASS** |
| `ic_horizon` | `5`（`5d`） | `5` | **PASS** |
| `min_rank_ic` | `0.009` | `0.009` | **PASS** |
| `min_rank_ic_ann_ir` | `1.531` | `1.531` | **PASS** |
| `min_margin_bps` | `15.0` | `15.0` | **PASS** |
| `max_two_sided_turnover` | `0.10` | `0.1` | **PASS** |
| `min_rank_autocorr_1d` | `0.80` | `0.8` | **PASS** |

---

## 2. Gate 2 — `PR #274`（Item `166`：定向挖掘护栏）— `PASS` / `SEALED_NO_REBILL_AFTER_TRANSIENT_LOCK`

### 2.1 CLI `--help` 契约与负向参数拦截（`$0`）
- `qsuite llm-mine propose --help` 核验全部 `9/9` 目标参数齐备：`--exclude-groups`、`--no-auto-flip`、`--min-corr-vol`、`--min-corr-size`、`--max-turnover`、`--prefer-groups`、`--batch-size`、`--max-candidates`、`--max-rounds`。
- 4 项负向探针（执行前提案数 `67`，执行后仍为 `67`，零建单）：

| 探针 | 非法输入 | 退出码 | 服务端拦截信息 | 判定 |
|---|---|---:|---|---|
| `probe_2a` | `--exclude-groups bogus_group` | `1` | `HTTP 400`: `unknown field group 'bogus_group'` | **PASS** |
| `probe_2b` | `--prefer-groups intraday --exclude-groups intraday` | `1` | `HTTP 400`: `preferred_field_groups and excluded_field_groups cannot overlap: intraday` | **PASS** |
| `probe_2c` | `--min-corr-vol 1.5` | `1` | `HTTP 400`: `min_corr_vol must be finite in [-1.0, 1.0]` | **PASS** |
| `probe_2d` | `--min-corr-size -1.5` | `1` | `HTTP 400`: `min_corr_size must be finite in [-1.0, 1.0]` | **PASS** |

### 2.2 `proposal 68 / task 6212` 护栏持久化核验与服务端取证封存
- `proposal 68`（`w3c_accept_g2_csi800_5d_smoke`，`model_id = 20` 免审批直通）在 `Arena 6` 创建并精确持久化全部护栏参数：`auto_flip_sign = false`、`effective_auto_flip_sign = false`、`preferred_field_groups = ["fundamental", "cap_valuation"]`、`excluded_field_groups = ["intraday", "ownership", "etf", "crypto_orderflow", "crypto_perp", "crypto_sentiment"]`、`effective_min_corr_vol = -0.25`、`effective_min_corr_size = 0.0`、`effective_max_two_sided_turnover = 0.048`、`batch_size = 4`、`max_candidates = 4`、`max_rounds = 1`（`effective_config_hash = def556d4439408aa919ec3c97a35672e9e9385c7085968f58dee71db3a80c505`）。
- **封存与零重计费说明**：`task 6212` 运行窗口为 `2026-12-27T20:10:16.645Z..20:10:40.749Z`，在等待 `provider_response`（`22.8s`）返回后报 `mining wave exit status: 1`，`Arena 6` 零因子、零拒收落库。经平台运维服务端专属日志第 3 行取证核实：
  - 唯一一次模型请求（`GPT-6.3 Astra`，`input = 11,004` tokens，`output = 820` tokens）**已正常返回非空响应**；
  - 退出根因系同时段（`20:08:24Z` 起，并发回测 `jobs 6205..6211` 亦报 `data store lock busy`）生产 `qsuited` 持有行情数据仓全文件排他写锁，而非 Wave 3C 功能缺陷；
  - 遵照协调指令，**原样封存 `proposal 68 / task 6212`，严禁重提/重试或产生额外模型计费**；Gate 2 的 CLI 护栏/负向拦截/持久化/模型生成阶段记为 **`PASS`**，评测落库段记为 **`SEALED_NO_REBILL_AFTER_TRANSIENT_LOCK`**。

---

## 3. Gate 3 — `PR #275`（Item `184`：`proposal_id / job_id` 血缘归因与 RBAC 隔离）— `PASS`

### 3.1 历史 `Arena 5` Wave 1 全量 `8/8` 任务外键闭合核验
对 `proposal 60..67` / `job 3448..3455` 逐一执行 `factor list --arena 5 --proposal/--job --limit 200` 与 `mining-arena rejections 5 --proposal/--job --limit 200`，验证双筛选器 ID 集合与总数 100% 全等，且全部返回记录的 `proposal_id` 与 `job_id` 100% 精确匹配：

| `proposal_id` | `job_id` | 标题 | `generated` | `factor_list` | `accepted` | `rejected` | `rejections` | `f + r` | 预评测差额 | 拒收原因分布 | `--proposal == --job` |
|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---|---|
| `60` | `3448` | `csi800_w1_01_fcf_yield_debt_shield` | `200` | `162` | `1` | `161` | `23` | `185` | `15` | `quality_failed: 23` | **PASS** |
| `61` | `3449` | `csi800_w1_02_margin_power_wc_release` | `200` | `152` | `0` | `152` | `43` | `195` | `5` | `quality_failed: 43` | **PASS** |
| `62` | `3450` | `csi800_w1_03_earn_accel_pead_reprice` | `200` | `137` | `0` | `137` | `60` | `197` | `3` | `quality_failed: 60` | **PASS** |
| `63` | `3451` | `csi800_w1_04_elg_net_accum_pullback` | `195` | `164` | `0` | `164` | `10` | `174` | `21` | `quality_failed: 10` | **PASS** |
| `64` | `3452` | `csi800_w1_05_relhigh_anchor_chip_lock` | `195` | `132` | `1` | `131` | `54` | `186` | `9` | `quality_failed: 54` | **PASS** |
| `65` | `3453` | `csi800_w1_06_div_holder_event_repair` | `200` | `162` | `1` | `161` | `29` | `191` | `9` | `quality_failed: 27, too_correlated: 2` | **PASS** |
| `66` | `3454` | `csi800_w1_07_id_smart_vwap_vov` | `196` | `159` | `1` | `158` | `33` | `192` | `4` | `quality_failed: 28, too_correlated: 5` | **PASS** |
| `67` | `3455` | `csi800_w1_08_id_asym_downside_path_vov` | `194` | `167` | `0` | `167` | `25` | `192` | `2` | `quality_failed: 25` | **PASS** |
| **合计** | **8 笔** | `Arena 5` 全量 Wave 1 | **`1,580`** | **`1,235`** | **`4`** | **`1,231`** | **`277`** | **`1,512`** | **`68`** | — | **100% 闭合** |

注：预评测差额（`68/1,580 = 4.30%`）系进入 `EvalCandidates` 前的语法/量纲/去重过滤丢弃项；全部 `accepted` 数与 `job_progress.accepted_count` 逐笔吻合，且总数与 `Arena 5` 台账（`1,235` 因子 = `4` acc + `1,231` rej、`277` 条拒收）精确一致。

### 3.2 RBAC 与零存在 Oracle 探针
| 探测类别 | 命令目标 | 实测响应 | 结论 |
|---|---|---|---|
| 不存在 ID（`Arena 5`） | `--proposal 999999` / `--job 999999`（因子+拒收共 4 笔） | 全部 `rc=0, total=0, items=[]` | **PASS** |
| 跨靶场隔离（`Arena 5`） | `--proposal 1` / `--job 3078`（因子+拒收共 4 笔） | 全部 `rc=0, total=0, items=[]` | **PASS** |
| `Arena 6` 空/封存校验 | `--proposal/job 999999` 及 `68/6212`（因子+拒收共 8 笔） | 全部 `rc=0, total=0, items=[]` | **PASS** |
| 非本人历史任务脱敏（`Arena 2`） | `factor list --limit 20` / `rejections --limit 20` | `20/20` 均将 `proposal_id` 与 `job_id` 脱敏为 `null` | **PASS** |
| 非本人历史任务反查（`Arena 2`） | `--job 1`（因子+拒收共 2 笔） | 全部 `rc=0, total=0, items=[]`（与 `999999` 完全不可区分） | **PASS**（零 Oracle） |
| 本人提交 `model_id=1` 提案 | `Arena 4` `proposal 1 / job 3078` | `factor list=7, rejections=9`（`7+9=16 == generated`）；`llm-mine show 1` 返回 `job_id=3078`；`tasks show 3078` 返回 **`HTTP 404`** | **PASS**（属主口径见 §6） |

---

## 4. Gate 4 — `PR #273`（Item `187`：`positions.csv` 申万一级行业列）— `PASS_WITH_UPSTREAM_PIT_FINDING`

### 4.1 `bt 2522` 与 `bt 2536` 导出结构、覆盖率与对账闭合（功能规格 `PASS`）
| 检查项 | `bt 2522`（主验） | `bt 2536`（交叉复核） | 判定 |
|---|---|---|---|
| 样本区间（严格 IS `<= 2024-12-31`） | `2019-01-03..2024-12-31`（`1,455` 日） | `2019-01-03..2024-12-31` | **PASS** |
| 列结构（前 8 列保持不变 + 末尾追加 2 列） | `trade_date, security_id, qty, sellable_qty, avg_cost, close_price, market_value, weight, sector_code, sector_name` | 同左 | **PASS** |
| 总行数 / A 股持仓行 | `141,552` / `138,642` | `141,830` / `138,642` | **PASS** |
| A 股行业非空合法率 | **`138,642 / 138,642`（`100.0%`）**，`31` 个申万 2021 一级行业 | **`138,642 / 138,642`（`100.0%`）** | **PASS** |
| 股指期货行业空值率 | **`2,910 / 2,910`（`IC: 1,455, IF: 1,455`）** 干净为空 | **`3,188 / 3,188`** 干净为空 | **PASS** |
| 日度归一化行业权重和 | `[0.9999999999999997, 1.0000000000000002]` | — | **PASS** |
| 对账 `mean_sector_count` | `25.587629` vs `25.587629`（`abs_diff = 0.0`） | — | **PASS** |
| 对账 `mean_top3_sector_weight` | `0.289457` vs `0.289457`（`abs_diff = 0.0`） | — | **PASS** |
| 对账 `peak_sector_weight` | `0.190650` vs `0.190650`（`abs_diff = 0.0`，`2020-08-19 801150 医药生物`） | — | **PASS** |

### 4.2 关键上游数据发现：静态申万 2021 回填（`0 / 1,065` 行业切换）
- 跨 `2019-01-03..2024-12-31` 全区间：两笔回测均持仓 `1,065` 只唯一 A 股（其中 `153` 只跨越 `<= 2020` 至 `>= 2023`，`318` 只跨越申万 2021 正式切换日 `2021-12-13`），**但发生行业代码或名称切换的股票数为 `0 / 1,065`（`0.0%`）**。
- 申万 2021 才正式拆设的 4 个一级新行业合计 **`3,824` 行**早在 **`2021-12-13` 之前**已出现（旧申万 2014 代码如 `801020 采掘` 零出现）：
  - `801950 煤炭`：`2021-12-13` 前 `483` 行 / `4` 股（自 `2019-01-03` 起，如 `000723.SZ`、`601898.SH`）；
  - `801960 石油石化`：`2021-12-13` 前 `1,289` 行 / `11` 股（自 `2019-01-03` 起，如 `600028.SH`、`600339.SH`、`601857.SH`）；
  - `801970 环保`：`2021-12-13` 前 `1,937` 行 / `18` 股（自 `2019-01-03` 起，如 `000598.SZ`、`600008.SH`、`600461.SH`）；
  - `801980 美容护理`：`2021-12-13` 前 `115` 行 / `3` 股（自 `2020-01-03` 起，如 `603605.SH`、`600315.SH`、`300132.SZ`）。
- 归因判断：PR #273 导出代码与 `holdings_attribution` 单一真源完全一致（`0.0` 误差）；该发现指向**上游行情仓 `security_industry` 表仅存储了申万 2021 回溯统一快照而非历史多区间 PIT 变更表**，已单列移交平台核查（故 Gate 4 判定为 **`PASS_WITH_UPSTREAM_PIT_FINDING`**）。

---

## 5. Gate 5 — `PR #279`（复合因子 `factor corr` 修复与超时重试封顶）— `PASS`

按严禁并发原则，在 `Study 24`（`segment_seq = 1`，`date_range = ["2018-01-02", "2024-12-31"]`）上顺序单笔执行三档复合因子相关性实测：

| 档位 | 对标历史死锁 | `task_id` | 因子数 | 端到端耗时 | `snapshot_bound` | `attempts` / `failures` | `resource_rejections` | `worker_elapsed_ms` | `round_trip_ms` | `data_fetch_ms` | `queue_wait_ms` | `memory_wait_ms` | `peak_reserved_bytes` | `diag_err` / `sym_err` | 非对角值域 |
|---|---|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---|---|
| **`2×2`** | `#3367`（取消，`300s`，`worker_ms=0`） | **`6218`** | `2` | `319.21s` | `1`（`20:55:36Z`） | `1` / **`0`** | `0` | `308,150` | `308,195` | `51,888` | `0` | `0` | `5.69 GB` | `0.0` / `0.0` | `[0.281086, 0.281086]` |
| **`6×6`** | `#3365`（取消，空计数） | **`6227`** | `6` | `753.31s` | `1`（`21:01:17Z`） | `3` / **`0`** | `0` | `1,262,098` | `1,262,237` | `70,428` | `1,159,675` | `0` | `7.62 GB` | `0.0` / `0.0` | `[0.174941, 0.817481]` |
| **`15×15`** | `#3349`（`8` 次/`7` 败，~`55min` 取消） | **`6245`** | `15` | `462.72s` | `1`（`21:13:56Z`） | `10` / **`0`** | `0` | `1,845,685` | `1,845,139` | `899,849` | `368,815` | `0` | `14.14 GB` | `0.0` / `0.0` | `[0.003938, 0.999631]` |

- **跨档数值逐位一致性**：
  - `corr(68490, 66308)`：`2×2 = 0.281086001714`、`6×6 = 0.281086001714`、`15×15 = 0.281086001714`（`diff_2x2_vs_6x6 = 0.00e+00`，`diff_2x2_vs_15x15 = 0.00e+00`）；
  - 完整 `6×6` 子矩阵（`68490, 66308, 72079, 72089, 72090, 72091`）在 `6×6` 与 `15×15` 间最大绝对误差 **`0.00e+00`**。
- **因子组合明细**：
  - `2×2`：`68490, 66308`（`overlap_days = 1,697`）；
  - `6×6`：`68490, 66308, 72079, 72089, 72090, 72091`（`overlap_days = 1,697`）；
  - `15×15`：上述 6 项 + `72088, 72087, 72086, 72085` + `72065, 72064, 72063, 72062, 72061`（`overlap_days = 1,697..1,698`）。
- **结论与残留核验**：`task 6218 / 6227 / 6245` 全部 `status = completed`、`failures = 0`、`resource_rejections = 0`、`memory_wait_ms = 0`，`15×15` 分块并行在 `462.72s` 内完赛（相较 `#3349` 的 `2,866s` 取消提速逾 `6×`），`tasks list --kind factor_eval` 确认零残留运行/卡死任务。

---

## 6. 平台 / CLI 契约细节、摩擦与脚手架适配记录

1. **`PR #271` `ic_horizon` 字段类型**：线上 JSON 序列化为整数 `1` / `5`（与 `capabilities.mining_arenas.supported_ic_horizons = [1, 5]` 一致），而非字符串 `"1d"` / `"5d"`；[`scripts/accept_qsuite_wave3c_scaffold.py`](../../scripts/accept_qsuite_wave3c_scaffold.py) 已完成向后兼容扩展，同时支持历史预估键名与线上实装键名。
2. **全局 vs 靶场因子状态视角**：`factor list --market cn_a` 返回全局状态 `draft`，需携带 `--arena <id>` 方返回靶场准入状态（`accepted` / `rejected`）。
3. **Gate 2 瞬态锁封存（`proposal 68 / task 6212`）**：生产 `qsuited` 于 `20:08:24Z` 左右持有行情仓全文件排他写锁导致 `task 6212` 在 `GPT-6.3 Astra` 正常返回后退出；已按协调指令原样封存零重计费，待后续正式开挖时顺带复核 `Arena 6` 落库链路。
4. **Gate 3 属主可见性边界（`proposal 1 / job 3078`）**：本人提交的 `model_id = 1` 历史提案在 `factor list` / `rejections` 按提案归属可见（与 `llm-mine show 1` 返回 `job_id = 3078` 一致），而 `tasks show 3078` 仍保持 `HTTP 404`；非本人遗留 `Arena 2` 任务全部脱敏为 `null` 且与 `999999` 不可区分。
5. **Gate 4 上游 `security_industry` PIT 缺口**：导出表完全忠实于 `holdings_attribution`（`0.0` 误差），但 `bt 2522` 与 `bt 2536` 均呈 `0/1,065` 行业切换且 `3,824` 行申万 2021 新代码早于 `2021-12-13`，建议平台单独核查上游行业历史区间数据灌入。
6. **Gate 5 CLI 语法与响应结构**：`factor corr` 须显式传 `--factors <csv_ids>`；返回矩阵嵌套于 `resp.result.corr`，顶层 `resp.status` 为 `"succeeded"`（`tasks show` 为 `"completed"`）。
