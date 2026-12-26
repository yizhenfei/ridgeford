# Ridgeford (岭渡) — A 股多因子量化研究仓库

本仓库承载岭渡基金（Ridgeford）A 股多因子绝对收益核心产品的因果筛选配置、Rust 策略、回测归因脚本、研究纪律与架构蓝图，通过远程 `qsuite` CLI 对接生产环境 `qsuited` 开展研究。

- **一代历史基线**：Study `22`（`ridgeford_csi300_air_v1`）已完成 `M1–M4` 样本内研发并**逻辑封存为只读对照基线**（严禁对其执行任何 QSuite 写操作）。
- **二代架构重构**：全面升级方案见 **[docs/v2-absolute-return-blueprint.md](docs/v2-absolute-return-blueprint.md)**（确立拒绝全风格硬清零中性化，主线正式聚焦机制 A「温和去极端低波 `|corr_vol| <= 0.25` + 温和市值均衡 + `120–250d` 长窗贝叶斯收缩 Beta 对冲」，机制 B 严格成分匹配对冲保留于 `TODO / Future Backlog` 供后续独立探索）与 **[docs/roadmap.md](docs/roadmap.md)**。

## 1. 产品定位与核心研究铁律

完整研究纪律详见 **[docs/research-discipline.md](docs/research-discipline.md)**，核心红线如下：

- **绝对收益核心定位**：优先优化 **CAGR、绝对 MaxDD、Sharpe、Calmar**，取消沪深 300 跟踪误差与精确行业配平硬约束；v2 冻结门禁锚定 `CAGR ≥ 15.0%`、`Absolute MaxDD ≤ 12.0%`、`Sharpe ≥ 1.20`、`Calmar ≥ 1.30`、`50M/100M/200M` 零衰减且零拒单。
- **严格权益域内风控**：纯股高 Alpha 底仓 + 极简低参 CFFEX 股指期货（`IF`/`IC`）部分对冲；严禁国债期货（`T/TF/TL/TS`）、跨资产 ETF、`dual_ma` 趋势择时、基差择时与密网格过拟合。
- **铁律一｜禁止研究员 / Agent 手写因子（防前视偏差）**：严禁手写或 `factor create` 任何新因子，严禁修改 `factors/`。唯一合规因子来源为：① QSuite 平台自动化 LLM / GP 挖掘；② QSuite 平台因果滚动正交因子集筛选（强制 `exclude_sources: ["manual"]` 与 `max_discovery_end_date: "2024-12-31"`）。M1 的 8 个 `manual` 起步因子仅作全链路冒烟与 Baseline v0 归档参照。
- **铁律二｜样本外具体信息严禁入库与脱敏机制原则沉淀（两层边界）**：① **严禁入库 / 推送 GitHub**：任何截断日（`> 2024-12-31`）之后的样本外具体指标（CAGR、Sharpe、MaxDD、胜率、Run ID 等）、具体年份/季度市场走势或面向样本外片段的参数拟合，具体终验报告仅留存于仓库外私有归档；② **允许并鼓励入库**：剥离全部时间标签、具体数字与市场事件后的**时间无关机制性复盘原则与架构注意事项**，以及 `<= 2024-12-31` 样本内实证证据与抽象隔离配置。入库前须执行 `rg` 脱敏门禁自检。
- **样本内外硬隔离与课题封存**：
  - **Segment 1（研发段）**：`2018-01-02 ~ 2024-12-31`（全部因子筛选、组合建模与回测调参严格限定在此区间内）。
  - **Segment 2（留出段）**：`2025-01-02 ~ 最新`（活跃课题严格 `LOCKED`；仅在最终冻结审批后由 Web 端一次性手动推进，随后该课题逻辑封存）。
- **数据与特征红线**：`security_ownership = false`，**严禁引用** `is_soe`、`is_central_soe`、`is_local_soe`、`is_private`、`own_change_days` 5 个空表字段。
- **凭证安全红线**：严禁向本仓库提交任何 API Token、私钥、`~/.config/qsuite/client.toml` 或 `.qsuite/sdk/`、`target/`、大体积原始导出数据。

## 2. 目录结构

```text
ridgeford/
├── .gitignore                        # 忽略 .qsuite/sdk/、target/、reports/raw/ 及任何凭证
├── .qsuite.toml                      # 一代只读基线 Study 22 配置（不含任何凭证；v2 就绪后切换新课题）
├── README.md                         # 本说明文档
├── configs/
│   └── factor_sets/                  # 因果滚动正交因子集筛选 spec JSON（可复现）
├── docs/
│   ├── research-discipline.md        # 核心研究纪律（铁律一禁手写因子、铁律二留出信息禁入库与 rg 脱敏门禁）
│   ├── v2-absolute-return-blueprint.md # 二代绝对收益重构蓝图（拒绝全风格硬清零、聚焦机制 A 长窗收缩 Beta 主线、机制 B 归入 Backlog）
│   ├── roadmap.md                    # 产品契约、一代封存基线归档与 v2-M0..M4 推进路线
│   ├── study-v1-spec.md              # 一代 Study 22 配置快照与 CLI/平台约束记录
│   ├── baseline-audit.md             # 2026-12-26 存量资产只读基线审计归档（已按铁律二脱敏）
│   └── experiments/                  # 一代 2018–2024 样本内实验与归因报告（m1..m4）
├── factors/                          # 仅保留 M1 Baseline v0 历史归档因子（严禁新增或修改）
│   ├── price_volume/
│   ├── fundamental/
│   └── flow_event/
├── strategies/
│   ├── csi300_air_staggered/         # ABI v6 纯股票 5 日分桶滚动策略（Track 1 历史对照）
│   └── ridgeford_abs_hedged/         # ABI v6 绝对收益策略（纯股高 Alpha + 极简 IF/IC 股指期货部分对冲）
└── scripts/                          # 只读回测归因、因子集族系审计与压力窗分析脚本
```

## 3. 常用 `qsuite` 工作流（面向活跃研究课题）

> **注意**：一代 Study `22` 已逻辑封存，严禁对其执行任何写操作；以下命令中的 `<study_id>` 仅用于新建的活跃研究课题（如 `v2-M1` 建制后的 `ridgeford_abs_v2`）。

```bash
# 1. 环境与能力自省（每次开工先核验活跃课题 Segment 2 LOCKED）
qsuite auth whoami --json
qsuite capabilities --json
qsuite study show --study <study_id> --json

# 2. 同步与服务端 ABI v6 一致的本地策略 SDK
qsuite sdk sync --json

# 3. 平台因果滚动正交因子集筛选（强制 exclude_sources=["manual"] 与 max_discovery_end_date="2024-12-31"）
qsuite factor-set create \
  --study <study_id> \
  --name <factor_set_name> \
  --spec @configs/factor_sets/<spec>.json \
  --wait --json

# 4. 严格因果滚动因子合成（embargo_days >= label_horizon + 1）
qsuite combine run --study <study_id> --factor-set <set_id> --name <combo_name> \
  --model-type ic_ir_linear --overrides '{"embargo_days":6,"label_horizon":5,"preprocess":"cs_zscore"}' --wait --json
qsuite combine show <run_id> --study <study_id> --json

# 5. 策略本地检查 → 远端编译 → 真实成本回测
cargo check --offline --manifest-path strategies/ridgeford_abs_hedged/Cargo.toml
qsuite strategy push strategies/ridgeford_abs_hedged --compile --wait --json
qsuite backtest run \
  --study <study_id> \
  --strategy ridgeford_abs_hedged \
  --name <run_name> \
  --factor alpha=<combine_factor_id> \
  --start 2019-01-02 --end 2024-12-31 \
  --subportfolio stock:80000000 --subportfolio index_futures:20000000 \
  --future-margin-rate 0.12 --future-maintenance-margin-rate 0.08 \
  --future-open-commission-rate 0.000023 --future-close-yesterday-commission-rate 0.000023 --future-close-today-commission-rate 0.00023 \
  --future-slippage-ticks 1 --slippage-bps 15 --risk-free-rate 0.02 \
  --holdings-attribution --wait --json
```

> **重要提醒**：新版 `qsuite backtest run` 默认 `--slippage-bps 0` 且 `--risk-free-rate 0`，提交正式样本内回测时**必须显式传入** `--slippage-bps 15 --risk-free-rate 0.02 --holdings-attribution`。入库前必须执行 [docs/research-discipline.md](docs/research-discipline.md) 第 2.5 节的 `rg` 脱敏门禁扫描。
