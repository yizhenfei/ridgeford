# Ridgeford (岭渡) — A 股多因子量化研究仓库

本仓库承载岭渡基金（Ridgeford）首发核心产品 **「沪深 300 全市场空气指增 v1（`ridgeford_csi300_air_v1`）」** 的全部因子源码、Rust 策略、回测归因脚本与实验记录，通过远程 `qsuite` CLI 对接生产环境 `qsuited` 开展研究。

## 1. 产品契约与研究红线

- **绑定课题**：Study `22`（`ridgeford_csi300_air_v1`），配置见 [.qsuite.toml](.qsuite.toml) 与 [docs/study-v1-spec.md](docs/study-v1-spec.md)。
- **核心设定**：`market = cn_a`、`universe = all-stock`、`benchmark = 000300.SH`（归因同步附注 `H00300.CSI` 全收益分红拖累）、`neutralize = sector_size`、`holdout_policy = rolling_continuation`、`ignore_discovery_watermark = false`。
- **样本内外硬隔离**：
  - **Segment 1（研发段）**：`2018-01-02 ~ 2024-12-31`（全部因子挖掘、筛选、组合建模与回测调参严格限定在此区间内）。
  - **Segment 2（留出段）**：`2025-01-02 ~ 最新`（`LOCKED`，在 M4 冻结参数并经人工在 Web 端审批前严禁解锁或推进）。
- **数据与特征红线**：`security_ownership = false`，**严禁引用** `is_soe`、`is_central_soe`、`is_local_soe`、`is_private`、`own_change_days` 5 个空表字段；优先使用金融语义明确的无量纲化算子，不滥用 `to_raw_number`。
- **纯股票策略红线**：`csi300_air_staggered` 为纯多头股票 5 日分桶滚动策略，**零期货、零债券、零 ETF、零择时**。
- **凭证安全红线**：严禁向本仓库提交任何 API Token、私钥、`~/.config/qsuite/client.toml` 或 `.qsuite/sdk/`、`target/`、大体积原始导出数据。

## 2. 目录结构

```text
ridgeford/
├── .gitignore                        # 忽略 .qsuite/sdk/、target/、reports/raw/ 及任何凭证
├── .qsuite.toml                      # 绑定正式 Study 22（不含任何凭证）
├── README.md                         # 本说明文档
├── docs/
│   ├── roadmap.md                    # 产品契约与 M1–M4 推进路线
│   ├── study-v1-spec.md              # Study 22 配置快照与 CLI/平台约束记录
│   ├── baseline-audit.md             # 2026-12-26 存量资产只读基线审计归档
│   └── experiments/                  # 各阶段实验与归因报告（如 m1-baseline-v0.md）
├── factors/
│   ├── price_volume/                 # 量价与日内微观结构（含 id_* 日内聚合）
│   ├── fundamental/                  # 基本面估值、盈利质量与成长
│   └── flow_event/                   # 资金流、两融与筹码事件
├── strategies/
│   └── csi300_air_staggered/         # ABI v6 纯股票 5 日分桶滚动策略
│       ├── Cargo.toml
│       ├── strategy.toml
│       └── strategy.rs
└── scripts/                          # 只读回测归因、分年超额与全收益对照分析脚本
```

## 3. 常用 `qsuite` 工作流

```bash
# 1. 环境与能力自省（每次开工先核验）
qsuite auth whoami --json
qsuite capabilities --json
qsuite study show --json

# 2. 同步与服务端 ABI v6 一致的本地策略 SDK
qsuite sdk sync --json

# 3. 因子静态校验 → 入库（显式写入 2024-12-31 发现水印）→ 样本内评测
qsuite factor check factors/price_volume/<factor>.toml --json
qsuite factor create factors/price_volume/<factor>.toml --name <name> --desc "<desc>" --watermark 2024-12-31 --json
qsuite factor eval <factor_id> --wait --json

# 4. 因子集与滚动线性/非线性组合
qsuite factor-set create --name <set_name> --factors <id1,id2,...> --json
qsuite factor-set accept <set_id> --json
qsuite combine run --factor-set <set_id> --overrides '<json>' --wait --json
qsuite combine show <run_id> --json

# 5. 策略本地检查 → 远端编译 → 真实成本回测
cargo check --offline --manifest-path strategies/csi300_air_staggered/Cargo.toml
qsuite strategy push strategies/csi300_air_staggered --compile --wait --json
qsuite backtest run \
  --strategy csi300_air_staggered \
  --name baseline_v0_50m \
  --factor alpha=<combine_factor_id> \
  --start 2019-01-02 --end 2024-12-31 \
  --cash 50000000 \
  --slippage-bps 15 \
  --risk-free-rate 0.02 \
  --holdings-attribution \
  --wait --json
```

> **重要提醒**：新版 `qsuite backtest run` 默认 `--slippage-bps 0` 且 `--risk-free-rate 0`，提交正式样本内回测时**必须显式传入** `--slippage-bps 15 --risk-free-rate 0.02 --holdings-attribution`。
