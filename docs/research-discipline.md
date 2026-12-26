# Ridgeford（岭渡）量化研究核心纪律（Research Discipline）

- **生效日期**：2026-12-26（自 M2 阶段起强制执行）
- **适用范围**：Ridgeford 全仓库所有课题（首发核心产品：Study `22` `ridgeford_csi300_air_v1`）与全部研究员 / 自动化 Agent

本文档固化岭渡基金「防前视偏差、防过拟合、真实交易成本、可审计复现」的硬性研究红线。任何阶段的因子研发、组合建模、策略迭代与回测归因均须无条件遵守。

---

## 1. 禁止研究员 / Agent 手写因子红线（防前视偏差）

### 1.1 核心理由（Why）
站在 2026 年的当前视角回看 2018–2024 年 A 股历史，研究员或 LLM Agent 凭经验手写因子公式（包括选择特定微盘/反转/财报特征、手工调整窗口期或方向）极易引入**隐性前视偏差（Implicit Look-Ahead Bias）**：即使回测引擎严格限制在 `2018-01-02 ~ 2024-12-31`，因子创意与结构本身仍暗含了事后已知的市场风格演化与极端行情记忆，导致样本内虚高、样本外（2025+）剧烈衰减。

### 1.2 两条唯一合规因子来源
自 **M2 阶段** 起，严禁研究员或 Agent 手写、提交（`qsuite factor create`）或手工修改任何新 `.toml` 因子。一切入组候选因子只能来自以下两条受平台强约束的合规通道：

1. **QSuite 平台自动化 LLM / GP 挖掘**：在严格限定时间窗口（`end_date <= 2024-12-31`）与目标中性化口径（`sector_size`）的挖掘靶场（Mining Arena）中，由平台自动化流水线批量生成、评测并写入不可篡改的发现水印（`discovery_end_date`）。
2. **QSuite 平台因果滚动正交因子集筛选**：通过 `qsuite factor-set create --spec` 在 Study 当前已解锁样本段内执行因果滚动窗口筛选，强制开启：
   - `"exclude_sources": ["manual"]`（彻底排除全部人工手写因子）；
   - `"max_discovery_end_date": "2024-12-31"` 与 `rolling.watermark_mode = "segment_end"`（严格发现水印防火墙，零透支 2025+ 信息）；
   - `"exact_orthogonal": true` 与 `"round_trip_cost_bps": 35.0`（扣费净收益与精确正交去冗余）。

### 1.3 能力缺口处置原则
当现有自动化挖掘靶场或因子集筛选条件无法满足特定研究方向（例如：缺少按底层字段族系设置配额、缺少 `sector_size` 且 `<= 2024-12-31` 的自动化 LLM 靶场等）时：
- **必须**基于真实 CLI 命令、JSON 输出与定量归因沉淀需求证据，按 `qsuite-research` 流程提报平台能力需求；
- **严禁**以“临时验证”或“补齐族系”为由绕过纪律手写因子凑数。

### 1.4 M1 历史因子边界说明
`factors/` 目录下于 M1 阶段归档的 **8 个 `manual` 起步因子**（Factor ID `66228`–`66234`、`66236`）及对应 `baseline_v0_core`（`FS#66`）、`baseline_v0_wz_5d`（`F#66237`）、回测 `BT#1882`/`BT#1883` **仅作为全链路工程冒烟测试与 Baseline v0 参照归档保留**。自 M2 起，全部正式因子集通过 `exclude_sources: ["manual"]` 将其彻底排除，且不再向 `factors/` 新增或改动手工因子文件。

---

## 2. 样本内外严格隔离红线（Segment 2 锁定）

- **研发边界**：Study `22`（`ridgeford_csi300_air_v1`）全部因子筛选、特征合成、组合训练、超参消融与策略风控调试，严格限定在 **Segment 1（`2018-01-02 ~ 2024-12-31`）** 内完成。
- **留出段锁定**：**Segment 2（`2025-01-02 ~ 最新`）** 保持严格 **`LOCKED`（`unlocked_at = null`）**，严禁通过 CLI 或任何方式尝试提前解锁、偷看或推进（`study advance`）。
- **一次性终验**：仅在 M4 冻结全部因子集、模型与策略参数并经人工审批后，由负责人在 QSuite Web 控制台一次性手动推进 Segment 2 完成终验审计。
- **阶段核验**：每个研究里程碑开始前与结束提交前，必须执行 `qsuite study show --study 22 --json` 留存核验快照，确认 `current_segment_seq == 1`、`holdout_policy == "rolling_continuation"`、`ignore_discovery_watermark == false` 且 Segment 2 `unlocked_at == null`。

---

## 3. 发现水印与中性化口径红线

- **严格发现水印**：Study `22` 强制持久化 `ignore_discovery_watermark = false`，且所有因果滚动因子集 spec 显式声明 `"max_discovery_end_date": "2024-12-31"` 与 `rolling.watermark_mode = "segment_end"`，杜绝 2025+ 发现的因子泄漏进历史研发段。
- **双重中性化与已知平台规避**：Study `22` 持久化 `neutralize = sector_size`（行业 + 市值双重中性化）。鉴于当前 `qsuited` 版本 `eval.rs` 对 spec 内 `neutralize` 存在小写 serde 兼容性缺陷，因子集 spec JSON 中**显式省略 `neutralize` 字段**以自动继承 Study `22` 的 `sector_size` 配置，且**不调用**已知返回 HTTP 404 的 `qsuite factor-set accept`。

---

## 4. 真实交易成本与持仓归因口径红线

- **严禁裸跑默认 0 滑点**：新版 `qsuite backtest run` 默认 `--slippage-bps 0` 且 `--risk-free-rate 0`，提交每一笔正式回测**必须**显式传入：
  ```bash
  --slippage-bps 15 --risk-free-rate 0.02 --holdings-attribution
  ```
- **完整税费基线**：核验回测 `summary.config` 包含 `commission_rate = 0.00025`（最低 5 元）、`stamp_duty = Historical`、`transfer_fee_rate = 0.00001`、`dividend_tax = Statutory`、`max_volume_ratio = 0.10`。
- **双基准归因**：主评价基准锁定为 `000300.SH`（便于与历史课题横向对齐），但每份实验报告必须同步附注 **`H00300.CSI` 全收益指数分红拖累对照**（按 `2.0% / 2.5% / 3.0%` 年化股息率折算），防范价格指数高估真实超额。
- **纯股票策略边界**：`csi300_air_staggered` 严格保持纯多头股票架构，**零期货、零债券、零 ETF、零择时**。

---

## 5. 空表字段禁用红线（`security_ownership = false`）

`qsuite capabilities --json` 明确显示 `data_store.tables.security_ownership = false`，但因子 DSL 仍暴露以下 5 个全空字段（覆盖率为 `0.0`）：
- `is_soe`
- `is_central_soe`
- `is_local_soe`
- `is_private`
- `own_change_days`

任何因子表达式、策略过滤逻辑或自动化挖掘字段组配置均**严禁引用**上述 5 个空表字段。

---

## 6. 零凭证入库与干净交付红线

- **零凭证入库**：严禁将任何 QSuite Token、GitHub Token、私钥、`~/.config/qsuite/client.toml`、`.env` 等敏感文件写入或提交至仓库。
- **构建与缓存隔离**：`.qsuite/sdk/`、`target/`、`strategies/**/Cargo.lock` 及大体积原始导出 CSV/Parquet 均须保持被 `.gitignore` 忽略，不得入库。
- **分支与合并治理**：各里程碑实验在独立子分支完成验证与本地 commit，未经复核严禁直接合入 `main` 或静默推送远端。
