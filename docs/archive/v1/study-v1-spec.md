# Study v1 规格快照与平台约束（Study `22`: `ridgeford_csi300_air_v1`）

> **历史归档**：本文档属于 V1（`Study 22` 只读基线）历史档案，已被 V3/V4 演进替代。现行规范请见 [research-discipline.md](../../research-discipline.md) 与 [V4 定版设计](../../design/ridgeford-v4-style-balanced-factor-pool-design.md)。

- **记录时间**：2026-12-26
- **服务端环境**：`qsuite CLI 0.1.0` ｜ `server 0.1.0` (`build_id: f14bb59d4c0e-linux-x86_64`, `protocol_version: 47`)
- **鉴权身份**：`<research-account>`（`role: research`）
- **SDK ABI 版本**：`abi_version = 6`，`sdk_fingerprint = sdk-v6-162ff589cdaef4d3`
- **行情数据水位**：`1990-12-19 ~ 2026-12-18`（日内聚合 `intraday_agg_daily`: `2010–2026`；`generated_at: 2026-12-24T10:14:12Z`）

---

## 1. 创建与更新命令（完整可复现）

```bash
# 1. 创建两段式正式 Study（严格发现水印，Seg2 自动锁定）
qsuite study create \
  --name ridgeford_csi300_air_v1 \
  --template standard_2seg \
  --universe all-stock \
  --benchmark 000300.SH \
  --neutralize sector_size \
  --segment 2018-01-02:2024-12-31 \
  --segment 2025-01-02: \
  --description "Ridgeford CSI300 Air-Enhanced v1 (all-stock, sector_size, 000300.SH, strict watermark, Seg2 LOCKED)" \
  --json

# 2. 在草稿态下将留出策略更新为 rolling_continuation
qsuite study update 22 --holdout-policy rolling_continuation --json

# 3. 核验持久化配置
qsuite study show --study 22 --json
```

---

## 2. `qsuite study show --study 22 --json` 核验快照

| 字段 | 实测持久化值 | 契约核验 |
|---|---|---|
| `study.id` | `22` | ✅ |
| `study.name` | `ridgeford_csi300_air_v1` | ✅ |
| `study.status` | `active` | ✅ |
| `study.market` | `cn_a` | ✅ |
| `study.bar_interval` | `1d` | ✅ |
| `study.exec_price` | `open` | ✅ |
| `study.min_list_days` | `60` | ✅ |
| `study.universe` | `all-stock` | ✅ |
| `study.benchmark` | `000300.SH` | ✅（归因同步附注 `H00300.CSI`） |
| `study.neutralize` | `sector_size` | ✅ |
| `study.ignore_discovery_watermark` | `false` | ✅（严格发现水印） |
| `study.holdout_policy` | `rolling_continuation` | ✅（已通过 `study update` 锁定） |
| `study.current_segment_seq` | `1` | ✅ |
| `segments[0]`（样本内研发段） | `2018-01-02 ~ 2024-12-31`（`unlocked_at: 2026-12-26T04:39:50Z`） | ✅ |
| `segments[1]`（样本外留出段） | `2025-01-02 ~ null`（**`unlocked_at: null` / LOCKED**） | ✅ |
| `study.fee_bps` | `0.0` | ⚠️ 见第 3 节平台约束与补偿策略 |

阶段映射（`phases`）：
- `factor_screening` → Segment `1`
- `factor_combine` → Segment `1`
- `strategy_backtest` → Segment `1`
- `holdout_audit` → Segment `2`（LOCKED）

---

## 3. 已核实的 CLI 能力、平台缺口与补偿红线

### 3.1 新版 CLI 已具备的关键能力（实测可用）
- **`qsuite study update <id>`**：支持在草稿态修改 `--holdout-policy`（`frozen_last_fold | rolling_continuation`）、`--neutralize`、`--ignore-discovery-watermark`、`--exec-price`、`--min-list-days`、`--benchmark`、`--universe` 等字段。
- **`qsuite backtest run` 真实成本与归因参数**：支持显式指定 `--slippage-bps`、`--slippage-ticks`、`--risk-free-rate`、`--holdings-attribution`、`--phase-sweep`、`--tag`、`--note` 等参数。
  - **操作红线**：CLI 默认 `--slippage-bps 0` 与 `--risk-free-rate 0`，正式样本内回测**必须显式传入** `--slippage-bps 15 --risk-free-rate 0.02 --holdings-attribution`。

### 3.2 留存的平台与 CLI 缺口（供后续协同跟进）

| 编号 | 缺口项 | 复现与现状 | 本课题补偿/规避措施 |
|---|---|---|---|
| **GAP-1** | Study 层 `fee_bps` 无法通过 CLI 配置 | `qsuite study create` 与 `qsuite study update` 均未暴露 `--fee-bps` 参数，Study 22 持久化为 `fee_bps = 0.0`。因子单因子评测阶段 `turnover_drag` 不会被 Study 费率自动扣除。 | 在因子筛选与 `curate` 阶段叠加显式换手硬约束（主力因子日单边换手 `≤ 12%`），并在回测阶段始终开启真实成本（`--slippage-bps 15` + 佣金/印花税/过户费/红利税）。 |
| **GAP-2** | `security_ownership` 表缺失但 DSL 暴露 5 个空字段 | `qsuite capabilities --json` 显示 `data_store.tables.security_ownership = false`，但 `factor_dsl.builtin_fields` 仍暴露 `is_soe`、`is_central_soe`、`is_local_soe`、`is_private`、`own_change_days`（覆盖率 `0.0`）。 | 仓库硬性红线：**严禁**在任何因子表达式中引用上述 5 个空表字段。 |
| **GAP-3** | `qsuite study create --template` 可用模板名未在 `--help` 或 `capabilities` 中自省列出 | `qsuite study create --help` 未列出合法模板名（实际合法模板为 `standard_2seg`），且 `study create` 默认生成 `holdout_policy = frozen_last_fold` 需额外执行 `study update`。 | 已在本规范文档固化标准建库两步命令（`study create --template standard_2seg` + `study update --holdout-policy rolling_continuation`）。 |
| **GAP-4** | `qsuite factor-set accept <id>` 返回 HTTP 404 | 对已创建的 `ready` 因子集执行 `qsuite factor-set accept 66 --json` 返回 `{"error":{"code":"not_found","message":"API route was not found","status":404}}`（CLI 命令与 `server 0.1.0` 路由不匹配）。 | 新建因子集创建后即处于 `status = ready`，可直接传入 `qsuite combine run --factor-set 66` 运行组合，不阻塞主链路；记录供平台侧排查。 |
