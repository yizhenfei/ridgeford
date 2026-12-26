# Ridgeford（岭渡）A 股多因子绝对收益产品推进路线与 Study 契约

- **版本**：v3.0（2026-12-26 架构演进更新：一代 Study `22` 逻辑封存为历史只读对照基线，确立「铁律二：样本外信息严禁入库」，正式开启 `v2` 绝对收益体系重构路线）
- **核心纪律**：详见 [research-discipline.md](research-discipline.md)（铁律一：零手写因子；铁律二：样本外结果与具体市场信息严禁入库）
- **二代架构蓝图**：详见 [v2-absolute-return-blueprint.md](v2-absolute-return-blueprint.md)
- **样本内实证来源**：一代 `2018–2024` 样本内全链路审计与实验报告（见 [baseline-audit.md](baseline-audit.md)、[m1–m4 实验报告](experiments/m4-absolute-return-risk-control.md)）

---

## 1. 产品契约总览（绝对收益核心定位）

> **绝对收益定位说明**：一代 `M3–M4` 样本内（`2018–2024`）实证表明，严格因果滚动选股底仓（`F#66242` `ic_ir_linear`，`BT#1905`，1 亿 15 bps 实盘成本）在取消沪深 300 硬约束后可达 CAGR `21.59%`、Sharpe `0.97`、换手 `9.0x`、容量 `2.45 亿`，而强行施加沪深 300 行业精确配平会大幅侵蚀 Alpha。自 M4 起及整个 v2 周期，产品目标正式锁定为 **绝对收益（「高收益、低绝对回撤」：优先优化 CAGR、绝对 MaxDD、Sharpe、Calmar）**。

| 维度 | 契约设定 | 说明 |
|---|---|---|
| 产品定位 | **绝对收益（「高收益、低绝对回撤」）** | 优先优化 **CAGR、绝对 MaxDD、Sharpe、Calmar**；取消沪深 300 跟踪误差与精确行业配平硬约束 |
| 风险控制域 | **严格权益域内低自由度风控** | 纯股高 Alpha 底仓 + 极简低参 CFFEX 股指期货（`IF`/`IC`）部分对冲。**严禁国债期货（`T/TF/TL/TS`）、跨资产 ETF、`dual_ma` 趋势择时、基差择时与密网格过拟合** |
| 目标选股域 | 全市场 A 股（`all-stock`） | 剔除 ST、次新（`min_list_days=60`）、停牌、涨跌停及低流动性尾部；v2 增设大中盘均衡约束压缩 `IC` 贴水损耗 |
| 因子与中性化 | 零手写因子 + 严格发现水印 | 严禁手写或修改 `factors/`；一代采用 `sector_size`，v2 升级至 `sector_size_vol`（或组合后置波动率正交化，硬护栏 `|corr_vol| <= 0.25`） |
| 调仓机制 | 5 日分桶滚动调仓 | 每日开盘调 1 个到期子桶（`top_k=80, hold_buffer_k=250, rebalance_days=5`），降低交易时点运气与冲击成本 |
| 参考对照基准 | 一代 `000300.SH`（附注 `H00300.CSI`）；**v2 优先 `H00300.CSI` 全收益** | 仅作横向对照与 β/ρ 归因，避免价格指数低估分红 |
| 样本内外切分与隔离 | Seg1 `2018-01-02 ~ 2024-12-31`；Seg2 `2025-01-02 ~ 最新` | 活跃研发课题 Seg2 严格锁定；按 **铁律二**，一切样本外评测指标与截断期后市场实况严禁写入本仓库 |

---

## 2. 存量审计关键发现与设计依据（Design Rationale）

1. **为何独立建制规范 Study，而非续跑存量 21 个 Study**：
   - 全库 21 个存量 Study 均存在至少一项制度瑕疵：Study 层 `fee_bps` 全部为 `0.0`、19/21 个缺少市值中性化、多个课题开启了 `ignore_discovery_watermark = true`、且 Study 5 / 9 / 19 已解锁 Segment 2 丧失留出隔离属性。
   - 为每代研究新建独立干净的规范 Study（一代 Study `22`，二代规划 `ridgeford_abs_v2`）可保证因子筛选、特征合成、回测与留出终验全程口径一致、可审计且零污染。

2. **为何强制严格发现水印 + 因果滚动因子集 + 极简低参**：
   - 历史静态选因子、复杂趋势择时切换（如 `dual_ma`）以及样本内高自由度精调对冲参数方案均存在显著的样本外过拟合衰减风险，因此岭渡全系研发严格坚持**因果滚动因子集筛选（`rolling_continuation`）、零趋势/零基差择时与极简低自由度对冲**（具体存量课题留出段评测数据按铁律二不写入仓库）。
   - Study 16 / 17 的表面高收益（样本内 CAGR `26%` / Sharpe `1.46` / MDD `9.8%`）同时叠加了放宽水印与 50% 名义国债期货 `T/TL` 多头（关掉国债立即降至 `17.5%` / Sharpe `0.88`），绝不可当作纯 A 股选股 Alpha 参考。
   - **真实纯股样本内锚点**：Study 21 (`pure_alpha_auto_roll_v1`) 严格因果纯股未对冲基线为 CAGR **`16.83%`** / Sharpe **`0.74`** / MDD **`32.83%`** / 容量 **`1.71 亿`**；Study 13 (`f011_size_neutralize`) 实证加入 `sector_size` 中性化后年化较纯 `sector` 下降约 `3.5%`（`13.50%` / Sharpe `0.73` / MDD `13.02%`），同时容量提升至 **`1.45 亿`**。

3. **主基准与全收益对照**：
   - 一代采用 `000300.SH` 便于与存量 21 个课题横向对齐，并在每份报告中同步附注 `H00300.CSI` 全收益分红拖累估算（按 `2.0%–3.0%/年` 折算）；v2 独立课题优先直接使用全收益指数 `H00300.CSI`。

4. **为何策略层与信号层须协同治理风格暴露**：
   - 一代样本内实证表明，单靠策略层流动性/行业约束无法化解多因子合成放大的低波暴露（`corr_vol: -0.191 → -0.475`）与中小盘偏斜（`72.6%`）；v2 须从源头因子族系配额、波动率中性化、大中盘均衡与长窗贝叶斯收缩 Beta 估计四端协同破局。

5. **平台能力与 ABI 红线**：
   - 服务端 SDK 为 **`ABI v6`（`sdk-v6-162ff589cdaef4d3`）**；所有策略开发前须执行 `qsuite sdk sync` 并通过本地 `cargo check --offline`。
   - `security_ownership` 表当前为 `false`，**严禁引用** `is_soe`、`is_central_soe`、`is_local_soe`、`is_private`、`own_change_days` 5 个全空字段。

6. **双铁律护航（详见 [research-discipline.md](research-discipline.md)）**：
   - **铁律一（零手写因子）**：严禁研究员或 Agent 手写因子，唯一合规来源为平台自动化 LLM / GP 挖掘与因果滚动正交筛选；
   - **铁律二（样本外信息严禁入库）**：一切截断日（`2024-12-31`）之后的样本外结果、留出回放指标与具体市场实况仅存仓库外私有档案，严禁写入代码、文档、配置或提交历史。

---

## 3. 一代课题规格与封存状态（Study `22`: `ridgeford_csi300_air_v1` — 已封存历史基线）

> **逻辑封存声明**：Study `22` 已作为 Ridgeford 一代研究课题逻辑封存为**只读历史对照基线**，**严禁再对 Study `22` 执行任何 QSuite 写操作**。

| 配置项 | 一代持久化值 | 状态说明 |
|---|---|---|
| `id` / `name` | `22` / `ridgeford_csi300_air_v1` | **已逻辑封存（只读历史基线）** |
| `market` / `bar_interval` / `exec_price` | `cn_a` / `1d` / `open` | 实盘可执行口径 |
| `min_list_days` / `universe` | `60` / `all-stock` | 全市场选股 + 策略层流动性护栏 |
| `neutralize` / `benchmark` | `sector_size` / `000300.SH`（附注 `H00300.CSI`） | 一代基准口径 |
| `ignore_discovery_watermark` / `holdout_policy` | `false` / `rolling_continuation` | 严格因果水印 |
| `fee_bps` | `0.0`（筛选层以 `round_trip_cost_bps=35.0` 补偿） | 真实成本统一由回测引擎 `--slippage-bps 15` 扣除 |
| Segment 1（样本内研发段） | `2018-01-02 ~ 2024-12-31` | `M1–M4` 全部样本内实证区间 |

### 一代里程碑归档（`M1–M4` 已完成，Study `22` 已逻辑封存）

| 阶段 | 状态 | 核心样本内交付与基线锚点（`2019–2024`, 1 亿, `15 bps`, `rf=2%`） | 归档报告 |
|---|---|---|---|
| **M1｜仓库建制与 Baseline v0** | 已完成 | 初始化仓库、创建 Study `22`、跑通 ABI v6 纯股分桶策略与 50M/100M 真实成本回测（`BT#1883`: CAGR `3.98%`, 换手 `28.2x`） | [m1-baseline-v0.md](experiments/m1-baseline-v0.md) |
| **M2｜零手写因果滚动因子集** | 已完成 | 确立铁律一；零手写构建 `FS#67`（8 切片 35 因子）；`BT#1890` (`k80/buf250`) CAGR `20.87%`、IR `1.03`、换手 `8.3x`、容量 `2.46 亿`；沉淀 6 项平台缺口 | [m2-factor-set-selection.md](experiments/m2-factor-set-selection.md) |
| **M3｜多模型合成与纯股风控消融** | 已完成 | 严因果 `embargo=6` 确立 `ic_ir_linear` (`F#66242`, `BT#1905`: CAGR `21.59%`, MaxDD `23.92%`, Sharpe `0.97`, Calmar `0.90`)；揭示合成 `corr_vol = -0.475` 锁死 Beta 的机理 | [m3-models-and-risk-control.md](experiments/m3-models-and-risk-control.md) |
| **M4｜绝对收益双轨风控前沿** | 已完成 | 证伪纯股事后降波；确立极简 `IF/IC` `MINVAR 60d 50%` 胜出（`BT#1931` 80/20: CAGR `13.43%`, MaxDD `10.78%`, Sharpe `1.07`, Calmar `1.25`; `BT#1940` 85/15: CAGR `14.06%`, MaxDD `11.69%`, Calmar `1.20`），50M/100M/200M 零衰减零拒单 | [m4-absolute-return-risk-control.md](experiments/m4-absolute-return-risk-control.md) |

> **留出终验治理说明**：任何课题的留出段（Segment 2）终验流程均在人工审批后由 Web 控制台一次性推进，且终验结论严格留存于仓库外私有档案（遵守 [铁律二](research-discipline.md)），不写入本路线图。

---

## 4. 二代绝对收益重构阶段总览（`v2-M0 → v2-M4`）

基于一代 `2018–2024` 样本内暴露的三大结构性瓶颈（`corr_vol` 合成放大至 `-0.475`、中小盘占 `72.6%` 引发 `-639.6 万` `IC` 贴水拖累、短窗 `60d` 二元 OLS 共线性估计方差偏大），v2 设立全新独立课题 **`ridgeford_abs_v2`**，沿以下 5 个里程碑推进（完整数学模型、架构图、Design Rationale 与平台依赖详见 **[docs/v2-absolute-return-blueprint.md](v2-absolute-return-blueprint.md)**）：

| 阶段 | 状态 | 核心任务与交付 | 关键样本内门禁（`2019–2024`, 真实成本） |
|---|---|---|---|
| **`v2-M0`｜纪律升级与蓝图冻结** | **进行中** | 落盘铁律二、完成主干脱敏审计、冻结 v2 绝对收益重构架构蓝图 | 全仓 `rg` 脱敏扫描零残留；零修改 `factors/` 与 Study `22` |
| **`v2-M1`｜新课题建制与波动率可控多族系因子池** | 待平台依赖就绪 | 验收 QSuite 升级（`fee_bps=15`、族系配额、`sector_size` 严水印靶场、波动率中性化），创建 `ridgeford_abs_v2` 并构建多族系滚动因子集 `FS-v2` | `manual=0`、水印 `<= 2024-12-31`、合成 **`|corr_vol| <= 0.25`**、`corr_size >= 0.00`、`RankIC 5d >= 0.075` |
| **`v2-M2`｜大中盘均衡纯股底座与模型消融** | 待 `v2-M1` 完成 | 开展 `equal_rank / ic_ir_linear / 高正则 ridge` 严因果（`embargo=6`）消融与温和市值均衡约束验证 | 1 亿纯股底座：中小盘占比 **`<= 50%`**、换手 `<= 12x`、有效容量 `>= 2.5 亿`、`50M/100M/200M` 零衰减 |
| **`v2-M3`｜长窗贝叶斯收缩 Beta 对冲与规模检验** | 待 `v2-M2` 完成 | 研发 `ridgeford_abs_hedged` v2.0（`120d–250d` 长窗 + 结构性市值先验收缩 + 边界护栏与滞回带），完成正交前沿、5 大压力窗与全规模实证 | **`CAGR >= 15.0%`**、**`绝对 MaxDD <= 12.0%`**、**`Sharpe >= 1.20`**、**`Calmar >= 1.30`**、`IF` 对冲占比 `>= 30%`、年化基差拖累 `<= 0.60%`、零拒单零强平 |
| **`v2-M4`｜参数冻结与一次性留出终验** | 待 `v2-M3` 达标审批 | 冻结唯一候选并经投委会审批后于 Web 端单次推进 `v2 Study` Segment 2 | 严格执行铁律二：留出终验报告仅归档于仓库外私有渠道，绝不入库 |
