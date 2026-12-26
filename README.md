# Ridgeford (岭渡) — A 股多因子量化研究仓库

本仓库承载岭渡基金（Ridgeford）首发 A 股多因子核心产品（自 M4 起正式定位切换为 **「高收益、低绝对回撤」绝对收益产品**，绑定 Study `22` `ridgeford_csi300_air_v1`）的全部因果筛选配置、Rust 策略、回测归因脚本与实验记录，通过远程 `qsuite` CLI 对接生产环境 `qsuited` 开展研究。

## 1. 产品定位（M4 绝对收益切换）与研究红线

完整研究纪律与防前视偏差规范详见 **[docs/research-discipline.md](docs/research-discipline.md)** 与 **[docs/roadmap.md](docs/roadmap.md)**，核心红线如下：

- **产品目标切换（自 M4 起生效）**：核心目标正式由「沪深 300 指数增强」切换为 **绝对收益（「高收益、低绝对回撤」：优先优化 CAGR、绝对 MaxDD、Sharpe、Calmar）**。参考验收方向：`CAGR ≥ 15%–20%+`、`Absolute MaxDD ≤ 12%–15%`、`Sharpe ≥ 1.2–1.5+`、`Calmar ≥ 1.2–1.5+`、`50M/100M/200M` 零衰减且零拒单；`000300.SH`（附注 `H00300.CSI`）仅作参考对照基准，取消一切沪深 300 跟踪误差、行业配平与成分股核心锚定硬约束。
- **权益域内风控边界（M4）**：双轨同口径验证 **Track 1（纯股内部风控：`csi300_air_staggered` v1.2.0）** 与 **Track 2（极简低参股指期货 `IF`/`IC` 部分对冲：`ridgeford_abs_hedged`）**；严禁国债期货（`T/TF/TL/TS`）、跨资产 ETF、`dual_ma` 趋势择时与密网格过拟合。
- **禁止研究员 / Agent 手写因子红线（自 M2 起强制执行）**：为防止站在 2026 视角引入隐性前视偏差，**严禁手写或 `factor create` 任何新因子**。唯一合规因子来源为：① QSuite 平台自动化 LLM / GP 挖掘；② QSuite 平台因果滚动正交因子集筛选（强制 `exclude_sources: ["manual"]` 与 `max_discovery_end_date: "2024-12-31"`）。M1 的 8 个 `manual` 起步因子仅作全链路冒烟与 Baseline v0 归档参照，自 M2 起全部排除。
- **绑定课题**：Study `22`（`ridgeford_csi300_air_v1`），配置见 [.qsuite.toml](.qsuite.toml) 与 [docs/study-v1-spec.md](docs/study-v1-spec.md)。
- **核心设定**：`market = cn_a`、`universe = all-stock`、`benchmark = 000300.SH`（仅作对照附注，同步附注 `H00300.CSI`）、`neutralize = sector_size`、`holdout_policy = rolling_continuation`、`ignore_discovery_watermark = false`。
- **样本内外硬隔离**：
  - **Segment 1（研发段）**：`2018-01-02 ~ 2024-12-31`（全部因子筛选、组合建模与回测调参严格限定在此区间内）。
  - **Segment 2（留出段）**：`2025-01-02 ~ 最新`（`LOCKED`，在 M4 冻结参数并经人工在 Web 端审批进入 M5 前严禁解锁或推进）。
- **数据与特征红线**：`security_ownership = false`，**严禁引用** `is_soe`、`is_central_soe`、`is_local_soe`、`is_private`、`own_change_days` 5 个空表字段。
- **凭证安全红线**：严禁向本仓库提交任何 API Token、私钥、`~/.config/qsuite/client.toml` 或 `.qsuite/sdk/`、`target/`、大体积原始导出数据。

## 2. 目录结构

```text
ridgeford/
├── .gitignore                        # 忽略 .qsuite/sdk/、target/、reports/raw/ 及任何凭证
├── .qsuite.toml                      # 绑定正式 Study 22（不含任何凭证）
├── README.md                         # 本说明文档
├── configs/
│   └── factor_sets/                  # 因果滚动正交因子集筛选 spec JSON（可复现）
├── docs/
│   ├── research-discipline.md        # 核心研究纪律（禁手写因子、严水印、真实成本等红线）
│   ├── roadmap.md                    # 产品契约与 M1–M5 推进路线
│   ├── study-v1-spec.md              # Study 22 配置快照与 CLI/平台约束记录
│   ├── baseline-audit.md             # 2026-12-26 存量资产只读基线审计归档
│   └── experiments/                  # 各阶段实验与归因报告（m1..m4）
├── factors/                          # 仅保留 M1 Baseline v0 历史归档因子（自 M2 起严禁新增手写因子）
│   ├── price_volume/
│   ├── fundamental/
│   └── flow_event/
├── strategies/
│   ├── csi300_air_staggered/         # ABI v6 纯股票 5 日分桶滚动策略（Track 1：含反波加权/目标波动率仓位管理）
│   └── ridgeford_abs_hedged/         # ABI v6 绝对收益策略（Track 2：纯股高 Alpha + 极简 IF/IC 股指期货部分对冲）
└── scripts/                          # 只读回测归因、因子集族系审计与压力窗分析脚本
```

## 3. 常用 `qsuite` 工作流

```bash
# 1. 环境与能力自省（每次开工先核验 Study 22 Segment 2 LOCKED）
qsuite auth whoami --json
qsuite capabilities --json
qsuite study show --study 22 --json

# 2. 同步与服务端 ABI v6 一致的本地策略 SDK
qsuite sdk sync --json

# 3. 平台因果滚动正交因子集筛选（强制 exclude_sources=["manual"]，省略 neutralize 继承 Study 22）
qsuite factor-set create \
  --study 22 \
  --name m2_roll_net_lowto_v1 \
  --spec @configs/factor_sets/m2_roll_net_lowto_v1.json \
  --wait --json

# 4. 零调参滚动线性 / 非线性组合
qsuite combine run --study 22 --factor-set <set_id> --name <combo_name> \
  --model-type winsor_zscore --overrides '{"label_horizon":5,"preprocess":"cs_zscore"}' --wait --json
qsuite combine show <run_id> --study 22 --json

# 5. 策略本地检查 → 远端编译 → 真实成本回测
cargo check --offline --manifest-path strategies/csi300_air_staggered/Cargo.toml
qsuite strategy push strategies/csi300_air_staggered --compile --wait --json
qsuite backtest run \
  --study 22 \
  --strategy csi300_air_staggered \
  --name m2_roll_50m \
  --factor alpha=<combine_factor_id> \
  --start 2019-01-02 --end 2024-12-31 \
  --cash 50000000 \
  --slippage-bps 15 \
  --risk-free-rate 0.02 \
  --holdings-attribution \
  --wait --json
```

> **重要提醒**：新版 `qsuite backtest run` 默认 `--slippage-bps 0` 且 `--risk-free-rate 0`，提交正式样本内回测时**必须显式传入** `--slippage-bps 15 --risk-free-rate 0.02 --holdings-attribution`。
