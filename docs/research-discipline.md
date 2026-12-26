# Ridgeford（岭渡）量化研究核心纪律（Research Discipline）

- **版本**：v2.0（2026-12-26 升级：正式确立「铁律二：样本外信息严禁入库」，完整保留「铁律一：禁止手写因子」）
- **适用范围**：Ridgeford 全仓库所有代际课题（含已封存的一代基线 Study `22` 及新一代 v2 独立课题）与全部研究员 / 自动化 Agent

本文档固化岭渡基金「防前视偏差、防未来信息污染、防过拟合、真实交易成本、可审计复现」的硬性研究红线。任何阶段的因子研发、组合建模、策略迭代、文档撰写与代码提交均须无条件遵守。

---

## 1. 铁律一：禁止研究员 / Agent 手写因子（防前视偏差）

### 1.1 核心理由（Why）
站在当前视角回看 2018–2024 年 A 股历史，研究员或 LLM Agent 凭经验手写因子公式（包括选择特定微盘/反转/财报特征、手工调整窗口期或方向）极易引入**隐性前视偏差（Implicit Look-Ahead Bias）**：即使回测引擎严格限制在 `2018-01-02 ~ 2024-12-31`，因子创意与结构本身仍暗含了事后已知的市场风格演化与极端行情记忆，导致样本内虚高、样本外剧烈衰减。

### 1.2 两条唯一合规因子来源
自 **M2 阶段** 起，严禁研究员或 Agent 手写、提交（`qsuite factor create`）或手工修改任何新 `.toml` 因子。一切入组候选因子只能来自以下两条受平台强约束的合规通道：

1. **QSuite 平台自动化 LLM / GP 挖掘**：在严格限定时间窗口（`end_date <= 2024-12-31`）与目标中性化口径（`sector_size` / `sector_size_vol`）的挖掘靶场（Mining Arena）中，由平台自动化流水线批量生成、评测并写入不可篡改的发现水印（`discovery_end_date`）。
2. **QSuite 平台因果滚动正交因子集筛选**：通过 `qsuite factor-set create --spec` 在 Study 当前已解锁样本段内执行因果滚动窗口筛选，强制开启：
   - `"exclude_sources": ["manual"]`（彻底排除全部人工手写因子）；
   - `"max_discovery_end_date": "2024-12-31"` 与 `rolling.watermark_mode = "segment_end"`（严格发现水印防火墙，零透支截断期后信息）；
   - `"exact_orthogonal": true` 与 `"round_trip_cost_bps": 35.0`（扣费净收益与精确正交去冗余）。

### 1.3 能力缺口处置原则
当现有自动化挖掘靶场或因子集筛选条件无法满足特定研究方向（例如：缺少按底层字段族系设置配额、缺少 `sector_size` 且 `<= 2024-12-31` 的自动化 LLM 靶场、缺少波动率风格中性化能力等）时：
- **必须**基于真实 CLI 命令、JSON 输出与定量归因沉淀需求证据，按 `qsuite-research` 流程提报平台能力需求；
- **严禁**以“临时验证”或“补齐族系”为由绕过纪律手写因子凑数。

### 1.4 M1 历史因子边界说明
`factors/` 目录下于 M1 阶段归档的 **8 个 `manual` 起步因子**（Factor ID `66228`–`66234`、`66236`）及对应 `baseline_v0_core`（`FS#66`）、`baseline_v0_wz_5d`（`F#66237`）、回测 `BT#1882`/`BT#1883` **仅作为全链路工程冒烟测试与 Baseline v0 参照归档保留**。自 M2 起，全部正式因子集通过 `exclude_sources: ["manual"]` 将其彻底排除，且不再向 `factors/` 新增或改动手工因子文件。

---

## 2. 铁律二：样本外（Holdout）结果与具体市场信息严禁入库（防未来信息污染）

### 2.1 核心理由（Why）
仅有“在研发段锁定 Segment 2”的制度门禁尚不足以保障跨代研究的统计独立性。一旦任何样本外（Holdout / Segment 2）的具体收益、回撤、胜负裁决、截断日后市场走势或风格归因被写入 Git 仓库的文档、代码注释、脚本配置或提交历史，后续迭代的人类研究员与自动化 Agent 在检索代码库上下文时便会不可避免地发生**自适应过拟合（Adaptive Overfitting / Holdout Contamination）**——使原本一次性使用的留出段退化为隐性验证集，彻底破坏二代及后续迭代的样本外公信力。

### 2.2 严格禁止入库范围（Zero-Tolerance Boundary）
以下全部内容，**一律严禁写入 `ridgeford` 仓库的任何代码、文档、脚本、配置文件、注释或 Git 提交信息（commit message），严禁推送至 GitHub 远端（含任何公开或私有分支）**：

1. **留出段定量评测结果**：任何课题（含历史存量课题、一代 Study `22` 及未来 v2+ 课题）在截断日（`> 2024-12-31`）之后的样本外（Holdout / Segment 2）指标，包括但不限于 CAGR、Sharpe、MaxDD、Calmar、IR、RankIC、超额收益、换手率、分年/分月收益率及回撤窗口；
2. **留出段回放运行记录与终验裁决**：任何 Segment 2 / Holdout `backtest replay` 或因子评测的 Run ID、净值归因、盈亏拆解、通过/否决裁决及具体失败归因；
3. **截断期后具体市场实况**：任何截断日（`2024-12-31`）之后的真实市场指数涨跌幅、风格轮动事件、板块/市值强弱、基差走势、微观流动性冲击或事后复盘描述。

### 2.3 合规留存渠道与单向信息屏障
- **仓库外私有归档**：全部样本外终验报告、留出段运行快照与审计原始记录，**仅留存于仓库之外的私有归档**（PM 私有档案与 Orca 待办附件），仅供人类决策人与投委会审阅；
- **单向脱敏传递**：跨代演进（如一代 → 二代）只能依据 `<= 2024-12-31` 样本内可观测短板与通用统计/工程原理制定架构重构目标，**严禁**将留出段回放分支、留出段数字或截断期后行情特征引入新分支、设计蓝图、实验报告或研发任务书。

### 2.4 仓库内合法信息边界
- **唯一合法实证来源**：一切仓库文档、架构设计蓝图、实验报告与研发任务书，均**只允许引用截断日（`<= 2024-12-31`）以内的样本内可观测实证证据**（例如一代 `2018–2024` M1–M4 样本内数据）与**量化统计第一性原理**；
- **允许出现的抽象规则与元数据**：标准的发现水印规则（如 `"max_discovery_end_date": "2024-12-31"`）、抽象留出段隔离定义（如 `Segment 2: 2025-01-02 ~ 最新 (LOCKED)`）、QSuite 平台环境元数据（数据水位、靶场边界时间窗、文档编制日期）以及时间无关的通用方法论表述（如「历史静态选因子与高自由度择时方案存在显著样本外过拟合衰减风险，故须坚持因果滚动与极简低参」）。

### 2.5 入库前脱敏自检清单（`rg` 扫描门禁）
任何分支在本地 `git commit` 及合入主干前，**必须**执行以下 `rg` 脱敏扫描并完成逐项人工复核：

```bash
# 1. 全量扫描追踪文件与暂存区是否出现截断期后年份与绩效/行情词共现
rg -n '(2025|2026)' README.md docs/ scripts/ strategies/ configs/

# 2. 扫描样本外 / 留出 / replay 相关语句，确认仅含抽象隔离规则，无任何具体指标数值或 Run ID
rg -n -i '(holdout|oos|segment\s*2|seg\s*2|样本外|留出|replay|终验)' \
  README.md docs/ scripts/ strategies/ configs/

# 3. 扫描本次待提交变更（含新增文档与 diff）
git diff --cached | rg -n '(2025|2026|holdout|OOS|Seg2|Segment 2|样本外|留出|崩塌|骤降)'
```

**人工放行检查表（全部勾选后方可提交）**：
- [ ] 上述第 1 条扫描命中项**仅包含**文档日期、平台环境水位/靶场元数据、`Segment 2 (2025-01-02 ~ 最新) LOCKED` 抽象配置或通用方法论说明，**零**截断期后具体收益率、回撤、夏普、指数涨跌或风格走势；
- [ ] 上述第 2 条扫描命中项**零**留出段具体 Run ID、**零**留出段评测数字、**零**终验胜负结论；
- [ ] `git log -1` 提交说明（commit message）同样不含任何留出段结论或截断期后市场描述；
- [ ] 未以任何方式合并、cherry-pick 或引用仓库外的留出段审计分支。

---

## 3. 样本内外严格隔离与课题生命周期红线（Segment 2 锁定）

- **研发边界**：每个正式研究课题（一代已封存基线 Study `22` 及新一代独立 v2 课题）的全部因子筛选、特征合成、组合训练、超参消融与策略风控调试，严格限定在 **Segment 1（`2018-01-02 ~ 2024-12-31`）** 内完成。
- **留出段锁定**：**Segment 2（`2025-01-02 ~ 最新`）** 保持严格 **`LOCKED`（`unlocked_at = null`）**，严禁通过 CLI 或任何方式尝试提前解锁、偷看或推进（`study advance`）。
- **一次性终验与逻辑封存**：仅在最终阶段冻结全部因子集、模型与策略参数并经人工审批后，由负责人在 QSuite Web 控制台一次性手动推进 Segment 2 完成终验审计；**一旦某课题完成留出终验，该课题即视为逻辑封存（只读历史对照基线），严禁继续向其执行任何 QSuite 写操作**，下一代迭代必须新建零污染独立 Study。
- **阶段核验**：每个活跃研究里程碑开始前与结束提交前，必须执行 `qsuite study show --study <id> --json` 留存核验快照，确认 `current_segment_seq == 1`、`holdout_policy == "rolling_continuation"`、`ignore_discovery_watermark == false` 且 Segment 2 `unlocked_at == null`。

---

## 4. 发现水印与中性化口径红线

- **严格发现水印**：全部正式课题强制持久化 `ignore_discovery_watermark = false`，且所有因果滚动因子集 spec 显式声明 `"max_discovery_end_date": "2024-12-31"` 与 `rolling.watermark_mode = "segment_end"`，杜绝截断日后发现的因子泄漏进历史研发段。
- **中性化口径与平台兼容性**：一代 Study `22` 持久化 `neutralize = sector_size`（行业 + 市值双重中性化）；v2 课题在平台能力就绪后升级为 `sector_size_vol`（或 `sector_size` + 组合层波动率正交化）。在 `qsuited` 修复 `eval.rs` lowercase serde 缺陷前，因子集 spec JSON 中**显式省略 `neutralize` 字段**以自动继承所在 Study 配置，且**不调用**已知返回 HTTP 404 的 `qsuite factor-set accept`。

---

## 5. 真实交易成本与持仓归因口径红线

- **严禁裸跑默认 0 滑点**：新版 `qsuite backtest run` 默认 `--slippage-bps 0` 且 `--risk-free-rate 0`，提交每一笔正式回测**必须**显式传入：
  ```bash
  --slippage-bps 15 --risk-free-rate 0.02 --holdings-attribution
  ```
- **完整税费基线**：核验回测 `summary.config` 包含 `commission_rate = 0.00025`（最低 5 元）、`stamp_duty = Historical`、`transfer_fee_rate = 0.00001`、`dividend_tax = Statutory`、`max_volume_ratio = 0.10`；含股指期货对冲策略须同步启用 CFFEX 真实手续费（开仓/平昨 `0.000023`、平今 `0.00023`）、保证金率（初始 `12%` / 维持 `8%`）与 **`1 tick` 滑点**。
- **全收益基准对照**：凡以价格指数 `000300.SH` 作为对照基准的报告，必须同步附注 **`H00300.CSI` 全收益指数分红拖累对照**（按 `2.0% / 2.5% / 3.0%` 年化股息率折算），v2 课题优先直接采用 `H00300.CSI` 全收益基准，防范价格指数高估真实超额。
- **严格权益域内风控边界**：纯股基线策略保持纯多头股票架构；绝对收益对冲策略仅允许使用 CFFEX 股指期货（`IF`/`IC`）执行低自由度结构化对冲，**严禁国债期货（`T/TF/TL/TS`）、跨资产 ETF、`dual_ma` 趋势择时与基差择时**。

---

## 6. 空表字段禁用红线（`security_ownership = false`）

`qsuite capabilities --json` 明确显示 `data_store.tables.security_ownership = false`，但因子 DSL 仍暴露以下 5 个全空字段（覆盖率为 `0.0`）：
- `is_soe`
- `is_central_soe`
- `is_local_soe`
- `is_private`
- `own_change_days`

任何因子表达式、策略过滤逻辑或自动化挖掘字段组配置均**严禁引用**上述 5 个空表字段。

---

## 7. 零凭证入库与干净交付红线

- **零凭证入库**：严禁将任何 QSuite Token、GitHub Token、私钥、`~/.config/qsuite/client.toml`、`.env` 等敏感文件写入或提交至仓库。
- **构建与缓存隔离**：`.qsuite/sdk/`、`target/`、`strategies/**/Cargo.lock` 及大体积原始导出 CSV/Parquet 均须保持被 `.gitignore` 忽略，不得入库。
- **分支与合并治理**：各里程碑实验在独立子分支完成验证与本地 commit，未经脱敏扫描（见第 2.5 节）与人工复核严禁直接合入 `main` 或推送远端。
