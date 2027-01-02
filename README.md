# Ridgeford (岭渡) — A 股多因子绝对收益量化研究仓库

本仓库承载岭渡基金（Ridgeford）A 股多因子绝对收益产品的因果筛选配置、Rust 策略源码、回测归因脚本、自动化挖掘手册、验收报告与研究路线图，通过远程 `qsuite` CLI 对接生产环境 `qsuited` 开展样本内研发。

> **核心演进总览（V1 → V2 → V3 → V4）**：
> - **V4 风格纯度筛选与暴露平衡演进（演进定版）**：**[docs/design/ridgeford-v4-style-balanced-factor-pool-design.md](docs/design/ridgeford-v4-style-balanced-factor-pool-design.md)** ｜ 冻结参数快照 **[configs/strategies/v4_cm3_50_frozen.json](configs/strategies/v4_cm3_50_frozen.json)**（锁定 V3 零拟合 `CM3 50%` 底座 `ridgeford_abs_v2_4fut build=59`，聚焦源头 `style_r2_total <= 20%` 纯度筛选与「大小盘双腿事前抵消 + `post_neutralize vol 0.65` 事后撇清」两段式风格平衡，定版模型 `F#76812` / 样本内锚点 `BT#2722`；严守铁律二，仓库不记录任何留出段表现）。
> - **V3 单变量对冲精准度演进（演进定版）**：**[docs/design/ridgeford-v3-hedge-precision-design.md](docs/design/ridgeford-v3-hedge-precision-design.md)** ｜ 冻结参数快照 **[configs/strategies/v3_cm3_50_frozen.json](configs/strategies/v3_cm3_50_frozen.json)** ｜ 反代理对冲正式结论 **[docs/proxy-hedging-research-conclusion.md](docs/proxy-hedging-research-conclusion.md)**（严格锁定 V1 `F#66242` 底座与选股逻辑，复用 `ridgeford_abs_v2_4fut build=59`，定版零拟合 `CM3 50%`、`B_other = 0%`、`β ≡ 1.0`；严守铁律二，仓库不记录任何留出段表现）。
> - **V2 探索总览与历史归档**：**[docs/archive/v2/v2-research-progress-and-next-plan.md](docs/archive/v2/v2-research-progress-and-next-plan.md)** — 汇总 V2 样本内（`2018–2024`）自动化挖掘规律、滞后缓冲带降换手、三指数真实成分匹配对冲（`IF+IC+IM`）与分池对口打分路由探索；双 `5d` 靶场收官报告见 **[docs/archive/v2/v2-h36a-dual-5d-arena-cm3-report.md](docs/archive/v2/v2-h36a-dual-5d-arena-cm3-report.md)**（`ridgeford_abs_v2_dualpool` `id=26 build=60`）。

[GP 因子池扩展方法研究](docs/design/gp-factor-pool-expansion.md)以靶场新增准入因子数衡量搜索效率。[P1 评估预算对照](docs/experiments/gp-pool-p1.md)比较种群规模、代数和重启次数。[P2 训练期指纹对照](docs/experiments/gp-pool-p2.md)检验存量相关性惩罚恢复后的扩池效果。H36b 的组合应用见 [P0 扩池归因](docs/experiments/gp-pool-p0.md)。

## 1. 课题状态与核心治理红线

| 课题 ID | 名称 | 标的池 / 基准 | 状态 / 治理口径 | 定位 |
|---:|---|---|---|---|
| **`29`** | `ridgeford_abs_v4` | `all-stock` / `H00300.CSI` | 演进定版（`rolling_continuation`） | V4 风格纯度筛选与暴露平衡升级（`F#76812`，`BT#2722`） |
| **`28`** | `ridgeford_abs_v3` | `all-stock` / `000300.SH` | 演进定版（`frozen_last_fold`） | V3 单变量对冲精准度升级（零拟合 `CM3 50%`，`BT#2696`） |
| **`26`** | `ridgeford_abs_v2_csi800` | `000906.SH` / `H00300.CSI` | `Seg1` 研发中 / **`Seg2 LOCKED`** | 原生中证 800 平行课题 |
| **`27`** | `ridgeford_abs_v2_csi1000` | `000852.SH` / `H00852.CSI` | `Seg1` 研发中 / **`Seg2 LOCKED`** | 原生中证 1000 平行课题 |
| `24` | `ridgeford_abs_v2` | `all-stock` / `H00300.CSI` | 已归档（`completed`） | V2 探索课题（默认配置文件暂保留 `study = "24"`） |
| `22` | `ridgeford_csi300_air_v1` | `all-stock` / `000300.SH` | 只读归档 | 一代历史基线（严禁写入） |

核心研究与工程红线（完整细则见 [docs/research-discipline.md](docs/research-discipline.md)）：

- **100% 平台自动化挖掘与因果筛选（铁律一）**：严禁手写或 `factor create` 任何新因子；全部因果滚动因子集强制 `"exclude_sources": ["manual"]`、`"max_discovery_end_date": "2024-12-31"` 与 `embargo_days >= label_horizon + 1`（原生 `fee_bps = 15.0` 课题严禁再填 `round_trip_cost_bps` 防双扣）。永久禁用空表字段组 `ownership`（`is_soe` / `is_central_soe` / `is_local_soe` / `is_private` / `own_change_days`）与 `etf`。
- **双层样本外物理隔离（铁律二）**：样本内研发严格限定于 `2018-01-02 ~ 2024-12-31`（回测 `2019-01-02 ~ 2024-12-31`）；`Study 26 / 27` 的 `Segment 2`（`2025-01-02 ~ 最新`）全程 `LOCKED`。严禁向公开仓库提交任何课题的 `>= 2025-01-01` 样本外具体业绩、回撤、夏普、Run ID、行情或原始 `"eval"` / `"evals"` JSON 键。
- **反代理对冲红线（§8）**：严禁依赖脆弱历史相关性的跨成分代理做空与隐式比例拟合，强制执行原生 1:1 成分匹配对冲与指数外 `B_other = 0%`（或上游选股域限定），详见 [docs/proxy-hedging-research-conclusion.md](docs/proxy-hedging-research-conclusion.md) 与 [docs/research-discipline.md](docs/research-discipline.md) §8。
- **历史行业分类风险标注**：平台底层申万行业分类表存在历史静态回填路径，现阶段暂不改造历史进出区间表；凡依赖行业分类的存量归因、约束、表达式与中性化结果均统一标注**「行业历史时点口径待核」**并保持封存。
- **权益域内风控边界**：纯股底仓 + 极简低参股指期货（`IF` / `IC` / `IM`）部分对冲；严禁国债期货、跨资产 ETF、`dual_ma` 趋势择时与基差择时。
- **公开仓库脱敏红线**：严禁提交 API Token、私钥、私网/Tailscale IP、个人本机绝对路径、`.env`、`client.toml`、`.qsuite/sdk/`、`target/`、`scratch/` 或大体积行情/导出文件。

## 2. 仓库目录地图

```text
ridgeford/
├── .gitignore                        # 忽略 .qsuite/sdk/、target/、scratch/、reports/raw/ 及任何凭证
├── .qsuite.toml                      # 脱敏默认课题配置（当前保留 study = "24"，不含任何凭证或 IP）
├── AGENTS.md                         # 仓库研究与样本外隔离指引
├── README.md                         # 本说明文档
├── configs/
│   ├── combines/                     # 严格因果滚动多因子合成配置 JSON
│   ├── factor_sets/                  # 因果滚动正交因子集筛选 spec JSON
│   ├── gp/                           # 受控遗传规划演化配置 JSON
│   └── strategies/                   # 策略冻结参数快照（含 V3/V4 CM3 50% 冻结快照）
├── docs/
│   ├── design/                       # 现行定版设计（V4 风格平衡、V3 对冲精准度）与活跃 GP 扩池方法研究
│   ├── experiments/                  # 活跃 GP 扩池实验报告（P0–P2）与 data/gp_pool_*.json 快照
│   ├── archive/
│   │   ├── v1/                       # 一代 Study 22 只读归档（规格、审计、路线图与 M1–M4 实验报告）
│   │   └── v2/                       # 二代探索期精简归档（总览、H36a 收官、蓝图、挖掘/组合/运维手册与预冻结档案）
│   ├── proxy-hedging-research-conclusion.md # 项目级反代理对冲研究结论与强制架构守则
│   └── research-discipline.md        # 核心研究纪律与脱敏门禁（v3.0）
├── factors/                          # 仅保留 M1 Baseline v0 历史归档因子（严禁新增或修改）
├── strategies/
│   ├── ridgeford_abs_v2_dualpool/    # V2 5 槽位分池对口打分路由策略（IF+IC+IM，id=26, build_id=60）
│   ├── ridgeford_abs_v2_pre/         # V2 主策略（IF+IC / CM3，远端已部署 id=24, build_id=58）
│   ├── ridgeford_abs_v2_4fut/        # 四品种扩展策略（本地源码已升至 2.4.0-4fut 含 target_net_beta_pct；V3·V4 冻结配置锚定远端已编译 id=25, build_id=59）
│   ├── ridgeford_roll_probe_pre/     # 展期执行探针策略
│   ├── ridgeford_abs_hedged/         # 一代绝对收益对照策略
│   └── csi300_air_staggered/         # 一代纯股对照策略
├── scripts/                          # 通用归因/审计工具、GP 扩池脚本、卫生门禁与挖掘预置脚本
└── tests/                            # 离线确定性单元测试与文档/卫生回归套件
```

## 3. 离线校验与测试命令

在已同步包含 `pytest`、`ruff`、`pandas`、`polars` 等依赖的本地 Python 环境（通过 `uv` 或虚拟环境激活）下运行；本地运行外部 Tushare PIT 成分脚本时，可通过环境变量 `RIDGEFORD_TUSHARE_INDEX_WEIGHT_ROOT` 指定月度 `index_weight` 根目录：

```bash
# 1. Python 静态检查与全量离线单元测试
ruff check --no-cache scripts tests
pytest

# 2. 策略单文件打包逐字节确定性校验
python3 strategies/ridgeford_abs_v2_pre/bundle.py --check
python3 strategies/ridgeford_abs_v2_4fut/bundle.py --check
python3 strategies/ridgeford_abs_v2_dualpool/bundle.py --check

# 3. Rust 策略离线单元测试（需先执行 qsuite sdk sync 准备 .qsuite/sdk/）
cargo test --offline --manifest-path strategies/ridgeford_abs_v2_dualpool/Cargo.toml
cargo test --offline --manifest-path strategies/ridgeford_abs_v2_pre/Cargo.toml
cargo test --offline --manifest-path strategies/ridgeford_abs_v2_4fut/Cargo.toml
cargo test --offline --manifest-path strategies/ridgeford_roll_probe_pre/Cargo.toml
cargo test --offline --manifest-path strategies/ridgeford_abs_hedged/Cargo.toml
cargo test --offline --manifest-path strategies/csi300_air_staggered/Cargo.toml

# 4. 只读确认活跃课题 Segment 2 处于 LOCKED 盲态
qsuite study list --json
```

> **提示**：正式样本内回测须显式传入 `--slippage-bps 15 --risk-free-rate 0.02 --holdings-attribution`。`scripts/propose_dual_5d_arenas_wave.py` 默认处于只读 `--dry-run` 模式，在平台发版放行前不会触发任何模型调用或计费。
