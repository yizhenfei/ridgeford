# QSuite Wave 1（PR #254 & PR #242）独立验收报告

- **验收日期**：2026-12-27
- **验收分支**：`portfolio/v2-prestudy-hedging-roll`（基线 `HEAD = 2d88fa7`，零合并 `main`、零 `git push`）
- **生产与客户端版本快照**：
  - CLI：`qsuite 0.1.0 (aa93f3cfbd5d-macos-aarch64)`
  - 服务端：`server_version = 0.1.0` ｜ `build_id = aa93f3cfbd5d-linux-x86_64` ｜ **`protocol_version = 49`**
  - SDK：`ABI v6` ｜ `sdk_fingerprint = sdk-v6-162ff589cdaef4d3`
  - 鉴权：`authenticated = true` ｜ `username = agent-research-mac` ｜ `role = research`
- **合规与零污染红线核验**：
  1. **样本外严格盲态隔离**：复现回测 `BT#2035` 与全部脚本断言严格限定 `2019-01-02 ~ 2024-12-31`（1,456 交易日），脚本内置 `max(trade_date) < 2025-01-01` 硬断言（覆盖 `equity_curve`、`trades`、`positions.csv`），零查询/读取/引用任何 `>= 2025-01-01` 数据；
  2. **存量课题与仓库零污染**：`Study 22 / 23` 零触碰；`Study 24` `Seg2` 保持 `LOCKED`（`unlocked_at = null`）、`fee_bps = 15.0`、`updated_at = 2026-12-26T13:40:44Z` 零变更；`git diff -- strategies/ .qsuite.toml` 严格为空；复用既有策略 `ridgeford_abs_v2_pre`（`build_id = 56`）；`qsuite sdk sync` 后 `.qsuite/` 已被 `.gitignore` 忽略，零脏文件入仓；
  3. **临时草稿课题清理实情（须管理员在 Web 端作废）**：临时课题 `ridgeford_tmp_pr242_accept`（**`Study 25`**，`is_draft = true`，`is_default = false`，`0` 因子/`0` 任务，`Seg2 = LOCKED`）在尝试执行 `qsuite study update 25 --status voided --json` 时被 RBAC 拦截（`HTTP 403 forbidden_role: "changing study status requires admin role (perform in Web console)"`），当前仍为 `status = active`，**需由具备 `admin` 权限的操作员在 Web 控制台完成作废**（详见第 3.4 节）。

---

## 一、PR #254 & PR #242 逐条 PASS / FAIL 验收计分总表

| 验收项 | 验收子项 | ① 功能规格满足度 | ② 数值 / 会计闭合准确性 | ③ 可复现缺陷 / 观察证据（若有） |
|---|---|---:|---:|---|
| **Pre-Flight** | 客户端/服务端版本与 `Study 24` 基线核验 | **PASS** | N/A | 客户端与服务端均对齐 `aa93f3cfbd5d`、`protocol_version = 49`；`Study 24` `Seg2 = LOCKED`、`fee_bps = 15.0`。 |
| **PR #254 (1.1)** | ABI v6 `FuturePositionView::pre_settle` SDK 文档澄清 | **PASS** | N/A | `.qsuite/sdk/qsuite-strategy-sdk/src/types.rs#L1355-L1387` 完整清晰区分盘前（$S_{T-1}$）与盘后 `settle_eod` 原地结转（$S_T$，缺 `settle` 回退 `close`），并给出 `ctx.future_bar(symbol)?.pre_settle` 替代写法，与历史 `v1.0.1` 实测完全一致。 |
| **PR #254 (1.2)** | 复跑 `BT#2024` → `BT#2035` 绩效一致性与新旧导出对照 | **PASS** | **PASS** | `BT#2035` 与 `BT#2024` 的 `final_equity`（`192,124,707.8451`）、`CAGR`、`MaxDD`、`Sharpe`、`Calmar`、`Sortino`、1,456 日净值曲线、19,746 笔成交及 5 项费用/税费/滑点总额**逐位一致**；旧 `BT#2024` 仍为 `0/19,746` 非空，新 `BT#2035` 已回填 `9,726/19,746`。 |
| **PR #254 (1.3a)** | 成交 `realized_pnl` 覆盖率与开/平仓约定核验 | **PASS** | **PASS** | 全部平仓/减仓成交 **`9,726 / 9,726`（`100.00%`）**非空有限值（股票卖出 `9,477` + 期货买平 `249`），与 `metrics.closed_trades = 9726` 精确相等；全部开仓/加仓成交 **`10,020 / 10,020`（`100.00%`）**严格为 `null`；`0` 笔 `0.0`、`0` 笔 `NaN/inf`、`0` 例外。 |
| **PR #254 (1.3b)** | 精确 `Δ NAV` 会计闭合对账 | **PASS** | **PASS**（引擎内部 `0.0000` 元；CSV 外推残差 `-36.9058` 元 / `-0.0037 bps`） | **非阻断精度观察**：`export.json` + `positions.csv` 直接重构残差为 **`-36.9058` 元（`-0.003691 bps`）**，已通过三层独立证据严密证明 **100% 源于 `positions.csv` 将股票 `avg_cost` 截断为 4 位小数输出**（引擎内部全精度记账零误差：1,760 个无除权闭环股票持仓周期 `max |diff| = 0.000000` 元、全期 1,455 日 `0` 日超 4 位截断理论界、首日纯买入即产生 `-73.4198` 元 CSV 截断差）。建议后续导出在 `positions.csv` 增列 `cost_basis` 或保留 6–8 位小数。 |
| **PR #254 (1.3c)** | 期货分腿独立交叉验真（`IF` & `IC` 逐笔对账） | **PASS** | **PASS** | 独立逐笔核算器验证净双边费口径完全吻合：`IF` 总差 **`+0.000000` 元**（最大单笔 `0.000183` 元）、`IC` 总差 **`-0.000000` 元**（最大单笔 `0.000082` 元）；`144/144` 展期零漏、`0` 空头符号翻转；股指期货双腿净利合计 **`-36,652,325.4248` 元（`-3,665.2325 万`）**与逐日 MTM 及策略遥测 `-3,665.23 万` 精确平账。注：`BT#2035` 无当日开平（`close_today = 0`），仅实测了 `0.23‱` 开/平昨费率路径（误差 `<= 0.000040` 元）。 |
| **PR #242 (2.1)** | `qsuite study update --help` 暴露 `--fee-bps` 规格 | **PASS** | N/A | `--fee-bps <FEE_BPS>` 正确暴露，说明清晰标明 `One-sided transaction fee in bps (0..=500, draft studies only)`。 |
| **PR #242 (2.2)** | 非草稿 `Study 24` 修改拦截（`409 Conflict`） | **PASS** | **PASS** | `qsuite study update 24 --fee-bps 10 --json` 返回 `RC = 1`、`HTTP 409`、`code = "conflict"`；复查 `Study 24` `fee_bps = 15.0`、`Seg2 = LOCKED` 零变化。 |
| **PR #242 (2.3)** | 草稿课题（`Study 25`）正/负向持久化与 `NaN/inf` 边界校验 | **PASS** | **PASS** | 正向 `0 -> 15 -> 20 -> 15` 及闭合端点 `0 / 500` 均落库持久；负向 `--fee-bps=-1` / `501` 被服务端 `HTTP 400` 拦截，`NaN / nan / inf / =-inf / Infinity` 被客户端有限 JSON 数值解析器 `RC = 2` 拦截，测后 `fee_bps` 维持 `15.0` 零污染。 |
| **PR #242 (2.4)** | 临时草稿课题 `Study 25` 作废清理（`--status voided`） | **BLOCKED (RBAC)** | N/A | **流程/权限阻塞项（非 PR #242 缺陷）**：`research` 角色调用 `qsuite study update 25 --status voided --json` 返回 `HTTP 403 forbidden_role`（需 `admin` 在 Web 控制台操作）。**须管理员在 Web 端手动将 `Study 25` 置为 `voided`**。 |

---

## 二、验收项一：PR #254 详细验收证据

### 2.1 SDK 文档核查（`FuturePositionView::pre_settle`）— **PASS**

执行 `qsuite sdk sync` 后，`.qsuite/sdk/qsuite-strategy-sdk` 与服务端指纹 `sdk-v6-162ff589cdaef4d3` 对齐且 `git status --short` 保持完全干净。

精确定义与文档注释位于 [`.qsuite/sdk/qsuite-strategy-sdk/src/types.rs`（L1355–L1387）](../../.qsuite/sdk/qsuite-strategy-sdk/src/types.rs#L1355-L1387)，关键原文摘录：

```rust
    /// 中金所金融期货单方向持仓视图（按当日无负债盯市制度维护）。
    ///
    /// # 盘前与盘后阶段语义差异
    ///
    /// - **`on_before_trading` / `on_bar_open`（盘前与开盘）**：当日尚未执行盘后盯市结算，
    ///   `pre_settle` 与 `last_price` 均为**昨日结算价 $S_{T-1}$**，`yesterday_qty` 为昨日结转持仓，
    ///   `today_qty == 0`，`unrealized_pnl == 0`。
    /// - **`on_bar_close` / `on_after_trading`（收盘与盘后）**：引擎已在回调前完成当日撮合与
    ///   当日无负债盯市结算（`settle_eod`），因此 `pre_settle` 与 `last_price` 均已原地结转为
    ///   **当日结算价 $S_T$**（取自 `FutureDailyBar::settle`，若行情源缺失结算价则入库时已回退为当日 `close`），
    ///   当日新开仓已滚转并入 `yesterday_qty`（`today_qty == 0`），且 `unrealized_pnl == 0`
    ///   （当日盯市盈亏已结转入 `available_cash` 与 `realized_pnl`）。
    ///
    /// > **提示**：若在 `on_bar_close` 或 `on_after_trading` 中需要读取交易日 $T$ 的
    /// > 真实**昨日结算价 $S_{T-1}$** 或 **当日收盘价 $C_T$**，请直接调用
    /// > `ctx.future_bar(symbol)` 读取 `FutureBarView::pre_settle` / `close` / `settle`。
    struct FuturePositionView {
        ...
        /// 全量持仓加权开仓均价（不含开仓手续费，跨日盯市不重置）。
        avg_open_price: Price,
        /// 昨仓盯市结算基准价：
        /// - `on_before_trading` / `on_bar_open` 返回**昨日结算价 $S_{T-1}$**；
        /// - `on_bar_close` / `on_after_trading` 因已完成当日无负债盯市结算（`settle_eod`），
        ///   已原地结转为**当日结算价 $S_T$**（即次日盯市基准价；数据源缺 `settle` 时入库已回退为当日 `close`）。
        /// - 盘后如需读取昨日结算价 $S_{T-1}$，请使用 `let y = ctx.future_bar(symbol).ok_or("missing bar")?.pre_settle;`。
        pre_settle: Price,
```

- **与历史 `v1.0.1` 实测比对**：一代策略 `ridgeford_abs_hedged` v1.0.1（[strategy.rs#L927-L934](../../strategies/ridgeford_abs_hedged/strategy.rs#L927-L934)）曾在 `on_after_trading` 中误将 `p.pre_settle` 当作昨结 $S_{T-1}$ 乘以当日现货指数收益率 $r_T$，因引擎已在盘后完成 `settle_eod` 将 `pre_settle` 原地结转为今结 $S_T$，导致实际计算变为 $-N_T \cdot r_T$（引入约 $-N r^2$ 的系统性负向凸性偏差，低估基差拖累约 `1.2%/年`）。新文档不仅在结构体与字段两处精确阐明了盘前（$S_{T-1}$）与盘后（$S_T$ / `close` 回退）的差异，还同步说明了 `avg_open_price`（不含开仓手续费）、`yesterday_qty` / `today_qty` 与 `unrealized_pnl == 0` 的盘后结转语义，并给出了 `ctx.future_bar(symbol)` 的准确用法。**判定：PASS**。

---

### 2.2 全新回测复现 `BT#2024`（→ `BT#2035`）与新旧导出对比 — **PASS**

在 `Study 24` 复用 `ridgeford_abs_v2_pre`（`build_id = 56`），按与 `BT#2024` 逐项一致参数（`alpha = 66253`、`80/20`、`vol_ortho_lambda_pct = 50`、`MB-0`、`SHRUNK_MINVAR W=120 α=25% h=50%`、`R1 FIXED_D_MINUS D-5`、`dd_guard = false`、`100M`、`2019-01-02 ~ 2024-12-31`、`--slippage-bps 15 --risk-free-rate 0.02 --holdings-attribution`）复跑产出 **`BT#2035`**（`task_id = 2870`）：

| 核对项 | 旧运行 `BT#2024` | 新运行 `BT#2035` | 差异 / 核验 |
|---|---:|---:|---|
| 期末净值 `final_equity`（元） | `192,124,707.8451` | `192,124,707.8451` | `0.0000`（逐位一致） |
| `CAGR` | `0.11964852207594112` (`11.96%`) | `0.11964852207594112` (`11.96%`) | `0`（逐位一致） |
| `MaxDD` | `0.11745162130382761` (`11.75%`) | `0.11745162130382761` (`11.75%`) | `0`（逐位一致） |
| `Sharpe` (`rf = 2%`) | `0.9430588338917323` | `0.9430588338917323` | `0`（逐位一致） |
| `Calmar` / `Sortino` | `1.0187047292129796` / `1.3690343354858654` | `1.0187047292129796` / `1.3690343354858654` | `0`（逐位一致） |
| 成交笔数 `total_fills` / `closed_trades` | `19,746` / `9,726` | `19,746` / `9,726` | `0`（逐位一致） |
| 1,456 日 `equity_curve` 逐日对比 | 1,456 行 | 1,456 行 | `100%` 逐字段全等 |
| 费用/税费/滑点汇总（`metrics` vs `∑trades`） | 佣金 `1,474,106.1638`、印花税 `2,346,404.9841`、过户费 `51,568.9033`、红利税 `1,457,786.6877`、滑点 `8,214,481.0600` | 完全一致；且 4 项成交侧费用 `metrics - ∑trades = 0.0000` | **PASS** |
| 导出 `trades[].realized_pnl` 非空笔数 | **`0 / 19,746`（全部 `null`）** | **`9,726 / 19,746`（全部平仓/减仓已回填）** | **PASS** |

---

### 2.3 会计与数值闭合准确性硬门禁（由 [`scripts/verify_wave1_pr254_pr242.py`](../../scripts/verify_wave1_pr254_pr242.py) 独立复现）

#### 2.3.1 成交 `realized_pnl` 覆盖率与动作约定核验 — **PASS**

| 资产 | 动作分类 | 总笔数 | 非空数 | 覆盖率 | `null` 数 | `0.0` 数 | `NaN/inf` 数 | 导出 `∑realized_pnl`（元） | 实测约定核验 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| 股票 | 开仓买入（`stock_open_buy`） | `2,309` | `0` | `0.00%` | `2,309` | `0` | `0` | `0.0000` | 严格 `null`（0 例外） |
| 股票 | 加仓买入（`stock_add_buy`） | `7,457` | `0` | `0.00%` | `7,457` | `0` | `0` | `0.0000` | 严格 `null`（0 例外） |
| 股票 | 部分减仓卖出（`stock_partial_sell`） | `7,260` | `7,260` | **`100.00%`** | `0` | `0` | `0` | `+100,357,141.2508` | 100% 有限非空 |
| 股票 | 全部平仓卖出（`stock_full_close`） | `2,217` | `2,217` | **`100.00%`** | `0` | `0` | `0` | `+19,898,751.4833` | 100% 有限非空 |
| 期货 | 开空（`fut_open_short`） | `146` | `0` | `0.00%` | `146` | `0` | `0` | `0.0000` | 严格 `null`（0 例外） |
| 期货 | 加空（`fut_add_short`） | `108` | `0` | `0.00%` | `108` | `0` | `0` | `0.0000` | 严格 `null`（0 例外） |
| 期货 | 平今（`fut_close_today`） | `0` | `0` | — | `0` | `0` | `0` | `0.0000` | 本策略仅开盘单次调仓，无平今 |
| 期货 | 展期平仓（`fut_roll_close`） | `144` | `144` | **`100.00%`** | `0` | `0` | `0` | `-29,542,290.1131` | 100% 有限非空（IF 72 + IC 72） |
| 期货 | 平昨减仓（`fut_partial_reduce_yd`） | `105` | `105` | **`100.00%`** | `0` | `0` | `0` | `-10,991,153.0413` | 100% 有限非空（IF 61 + IC 44） |
| **合计** | **全量成交（平仓 `9,726` + 开加仓 `10,020`）** | **`19,746`** | **`9,726`** | **平仓 `100.00%`** | **`10,020`** | **`0`** | **`0`** | **`+79,722,449.5797`** | **严格零例外** |

#### 2.3.2 精确 `Δ NAV` 会计闭合对账 — **PASS**（附 4 位小数导出截断严密根因证明）

| 会计要素 | 金额（元） | 占初始资金（`bps`） | 口径与来源说明 |
|---|---:|---:|---|
| 初始资金 `initial_capital` | `100,000,000.0000` | `10,000.0000` | 股票子户 `80,000,000` + 期货子户 `20,000,000` |
| 期末净值 `ending_nav`（`2024-12-31`） | `192,124,707.8451` | `19,212.4708` | `cash 39,012,111.2451 + stock_mv 144,592,779.0000 + margin_used 8,519,817.6000`（严格平账 `0.0000`） |
| **实际 `Δ NAV = ending_nav - initial_capital`** | **`+92,124,707.8451`** | **`+9,212.4708`** | 真值基准 |
| ① `∑(stock realized_pnl)`（9,477 笔卖出） | `+120,255,892.7341` | `+12,025.5893` | **净双边费 + 含除息成本调减**（买入手续费/过户费计入 `avg_cost`，除息日按每股税后红利调减 `avg_cost`） |
| ② `∑(future realized_pnl)`（249 笔买平） | `-40,533,443.1544` | `-4,053.3443` | **净双边费**（`IF -5,831,333.0477` + `IC -34,702,110.1067`） |
| ③a 期末股票毛未实现盈亏（92 只，扣未平仓显性买费前） | `+8,556,793.0069` | `+855.6793` | 成交价已含买滑点 `218,705.4958` 元；`avg_cost` 已含累计税后现金分红调减 |
| ③b 减：期末股票未平仓开仓显性费用（佣金+过户费） | `-35,689.3769` | `-3.5689` | 开仓时已从现金扣除并计入 `positions.csv` 的 `avg_cost` |
| **③ 期末股票净未实现盈亏（`mv - qty * avg_cost_csv`）** | **`+8,521,103.6300`** | **`+852.1104`** | `144,592,779.0000 - 136,071,675.3700`（`positions.csv` `avg_cost` 4 位小数） |
| ④a 期末期货毛未实现盈亏（`IF2501 -2` / `IC2501 -60`） | `+3,882,840.0000` | `+388.2840` | 按期末结/收价（`3938.8` / `5719.6`）对比开仓均价（`4010.2` / `6039.6`，已含开仓 1 tick 滑点）；`IF +42,840` + `IC +3,840,000` |
| ④b 减：期末期货未平仓开仓显性佣金 | `-1,722.2704` | `-0.1722` | `IF2501 55.3408` + `IC2501 1,666.9296`（开仓时已从现金扣除，且**未计入** `avg_open_price`） |
| **④ 期末期货净未实现盈亏（`gross - open_comm`）** | **`+3,881,117.7296`** | **`+388.1118`** | `IF +42,784.6592` + `IC +3,838,333.0704` |
| ⑤ 外部现金流项（利息 / 资金费 / 退市 / 划转 / 分红） | **`0.0000`** | **`0.0000`** | 现金利息 `0`、资金费 `0`、退市 `0`、跨子户划转（22 笔入期 / 6 笔入股）总账户净抵 `0`；全期 313 个除息日累计税后现金红利 **`+10,855,278.7563` 元**（已扣法定红利税 `1,457,786.6877` 元）因引擎同步按每股税后红利下调股票 `avg_cost`（全期 488 笔调减，`min(avg_cost) = 0.9703 > 0` 零截断），**已 100% 闭环体现于 ① + ③ 中，绝不可重复累加** |
| **重构 `Δ NAV = ① + ② + ③ + ④ + ⑤`** | **`+92,124,670.9393`** | **`+9,212.4671`** | 直接基于 `export.json` + `positions.csv` |
| **精确残差 `residual = 重构 Δ NAV - 实际 Δ NAV`** | **`-36.9058`** | **`-0.003691`** | 相对 1 亿本金 `-0.0037 bps`（`4.0e-7` 相对误差） |
| 消除 57 只无除权期末股 `avg_cost` 4 位截断后残差 | **`-22.7409`** | **`-0.002274`** | 仅替换 57 只无除权期末股精确未舍入成本即回收 `+14.1649` 元 |

**`-36.9058` 元残差的四重独立根因铁证（证实引擎内部记账 `0.0000` 元零误差，残差 100% 属 `positions.csv` 4 位小数导出截断）**：
1. **首日纯买入即现 CSV 截断误差**：`2019-01-03` 当日仅发生 80 笔股票买入、0 笔卖出、0 笔分红，然而 `∑(qty * avg_cost_csv) - ∑(buy_amt + buy_comm + buy_tf) = -73.4198` 元，直接证实 `positions.csv` 将 `avg_cost` 四舍五入至 `0.0001` 元/股；
2. **全期 1,455 交易日严格零超界**：逐日检验 `Δ(cash + book_cost_csv) - ∑stock_realized_pnl`，全期 **`0 / 1,455` 个交易日**超出双侧 4 位小数截断理论界 `0.00005 × (qty_{t-1} + qty_t)`；
3. **1,760 个无除权闭环股票持仓零误差**：对全部 1,760 个「开仓→全平且期间无除权」的股票持仓周期独立按全精度 `Decimal` 重算 `∑(sell_amt - sell_fees) - ∑(buy_amt + buy_fees)`，与 `export.json` 导出的 `∑realized_pnl` 对比：**总差 `+0.000000` 元、最大单周期误差 `0.000000` 元**；且全部 12 个「清仓当日恰逢除息」周期的 `export_rp - pure_trade_rp` 逐笔精确吻合当日税后现金红利（例如 `600563.SH 2019-06-14` 精确 `5,733.0000` 元、`000631.SZ 2019-04-30` 精确 `9,856.0000` 元、`300496.SZ 2022-04-12` 精确 `823.5000` 元）；
4. **35 只含除权期末持仓落在 1σ 截断噪声内**：期末 92 只股票合计 `25,200,700` 股（4 位截断理论 1σ RMS 为 `88.80` 元）；去除 57 只无除权股截断差 `+14.1649` 元后，剩余 35 只含除权股（`10,423,200` 股，1σ RMS `58.43` 元）仅余 `-22.7409` 元（`0.39σ`）。
- **结论**：引擎内部 `realized_pnl` 回填与会计核算**精确闭合（PASS）**；同时客观记录一条**非阻断导出体验建议**：若后续 `positions.csv` 将 `avg_cost` 精度提升至 6–8 位小数或增补 `cost_basis` 列，外部工具仅凭 CSV 即可将 `Δ NAV` 残差直接压至 `0.0000` 元。

#### 2.3.3 期货分腿独立交叉验真（`IF` 与 `IC` 逐笔对账）— **PASS**

独立开盘执行逐笔核算器按单合约跟踪空头持仓手数、加权开仓均价、累计开仓佣金池与平仓费率（`0.23‱` 开/平昨、`2.3‱` 平今），验证全部 503 笔期货成交佣金率最大误差仅 **`0.000040` 元**：

| 指标 | `IF` 腿（乘数 `300`） | `IC` 腿（乘数 `200`） | 期货子账户合计 |
|---|---:|---:|---:|
| 开/加空笔数 / 平仓笔数（展期 + 减仓 + 平今） | `132` / `133` (`72 + 61 + 0`) | `122` / `116` (`72 + 44 + 0`) | `254` / `249` (`144 + 105 + 0`) |
| 累计开仓佣金 / 平仓佣金（元） | `8,955.0095` / `9,033.3790` | `83,884.8093` / `83,012.2270` | `92,839.8188` / `92,045.6060`（合计 `184,885.4248`，与遥测 `18.49 万` 吻合） |
| 导出 `∑realized_pnl`（元） | **`-5,831,333.0477`** | **`-34,702,110.1067`** | **`-40,533,443.1544`** |
| 独立核算净双边费 `∑realized_pnl`（元） | **`-5,831,333.0477`** | **`-34,702,110.1067`** | **`-40,533,443.1544`** |
| **总差额 `export - calc`（元）** | **`+0.000000`** | **`-0.000000`** | **`0.000000`** |
| **最大单笔绝对差额（元）** | **`0.000183`**（`order_id=5578`, `IF2005`, `2020-05-08`） | **`0.000082`**（`order_id=13819`, `IC2206`, `2022-06-07`） | `<= 0.0002` 元（纯 4 位小数存储舍入） |
| 差额 `> 0.01` 元笔数 / 空头符号翻转 / 漏展期 | `0` / `0` / `0` | `0` / `0` / `0` | **`0` / `0` / `0`** |
| 期末未平仓合约（手数 / 均价 / 期末结收价） | `IF2501.CCFX`（`-2` / `4010.2` / `3938.8`） | `IC2501.CCFX`（`-60` / `6039.6` / `5719.6`） | 2 张合约 |
| 期末毛浮盈 / 减未平开仓佣金 / **净浮盈**（元） | `+42,840.0000` / `-55.3408` / **`+42,784.6592`** | `+3,840,000.0000` / `-1,666.9296` / **`+3,838,333.0704`** | `+3,882,840.0000` / `-1,722.2704` / **`+3,881,117.7296`** |
| **分腿总净利（元 / 万元）** | **`-5,788,548.3885`（`-578.8548 万`）** | **`-30,863,777.0363`（`-3,086.3777 万`）** | **`-36,652,325.4248`（`-3,665.2325 万`）** |
| 与策略遥测 `logs.txt` & 逐日 MTM 交叉比对 | — | — | 逐日 MTM = `-36,652,325.4248` 元（差 `0.0000`）；遥测 `fut_net_wan = -3665.23 万`（完全一致） |

---

## 三、验收项二：PR #242 详细验收证据

### 3.1 CLI 规格核验 — **PASS**

执行 `qsuite study update --help` 确认参数已正确暴露：
```text
      --fee-bps <FEE_BPS>
          One-sided transaction fee in bps (0..=500, draft studies only)
```

### 3.2 非草稿 `Study 24` 的 `409 Conflict` 防护校验 — **PASS**

- 执行：`qsuite study update 24 --fee-bps 10 --json`
- 实际输出：`exit_code = 1`
  ```json
  {"error":{"code":"conflict","message":"study contract is locked after research activity begins","status":409}}
  ```
- 立即复查 `qsuite study show --study 24 --json`：
  - `id = 24`, `status = "active"`, `is_draft = false`, **`fee_bps = 15.0`**, `segments[1] = {"seq": 2, "start_date": "2025-01-02", "end_date": null, "unlocked_at": null}`（`LOCKED`）, `updated_at = "2026-12-26T13:40:44Z"` —— **全字段零污染**。

### 3.3 草稿态正/负向全闭环校验（临时课题 `ridgeford_tmp_pr242_accept` → **`Study 25`**）— **PASS**

1. **创建临时草稿课题**（未传 `--set-default`）：
   - 命令：`qsuite study create --name ridgeford_tmp_pr242_accept --template standard_2seg --universe all-stock --benchmark H00300.CSI --neutralize sector_size --segment 2018-01-02:2024-12-31 --segment 2025-01-02: --json`
   - 落库核验：`id = 25`, `is_draft = true`, `is_default = false`, 初始默认 `fee_bps = 0.0`, `Seg1 = 2018-01-02:2024-12-31`, `Seg2 = 2025-01-02:`（`unlocked_at = null`）；`git diff -- .qsuite.toml` 为空（0 行）。
2. **正向更新持久化闭环**（每次更新后均通过 `qsuite study show --study 25 --json` 独立回读验证）：
   - `0.0 → 15.0`（`RC = 0`，回读 `fee_bps = 15.0`）→ `20.0`（`RC = 0`，回读 `fee_bps = 20.0`）→ `15.0`（`RC = 0`，回读 `fee_bps = 15.0`）；
   - 额外验证闭区间端点：`0`（`RC = 0`，`fee_bps = 0.0`）→ `500`（`RC = 0`，`fee_bps = 500.0`）→ 恢复 `15`（`RC = 0`，`fee_bps = 15.0`）。
3. **负向边界输入校验全表**：

| 测试输入命令（针对 `Study 25`） | 退出码 | 拦截层级 / HTTP | 错误码与完整错误信息 | 判定 |
|---|---:|---|---|---|
| `--fee-bps -1`（空格分隔） | `2` | CLI (`clap`) / `null` | `invalid_argument`: `unexpected argument '-1' found` | **PASS**（按负号 flag 拦截） |
| `--fee-bps=-1`（等号传值） | `1` | 服务端 / **`400`** | `invalid_request`: `fee_bps must be finite and within 0..=500` | **PASS** |
| `--fee-bps 501` | `1` | 服务端 / **`400`** | `invalid_request`: `fee_bps must be finite and within 0..=500` | **PASS** |
| `--fee-bps NaN` | `2` | CLI / `null` | `invalid_argument`: `invalid value 'NaN' for '--fee-bps <FEE_BPS>': invalid number at line 1 column 1` | **PASS** |
| `--fee-bps nan` | `2` | CLI / `null` | `invalid_argument`: `invalid value 'nan' for '--fee-bps <FEE_BPS>': invalid number at line 1 column 1` | **PASS** |
| `--fee-bps inf` | `2` | CLI / `null` | `invalid_argument`: `invalid value 'inf' for '--fee-bps <FEE_BPS>': invalid number at line 1 column 1` | **PASS** |
| `--fee-bps -inf`（空格分隔） | `2` | CLI (`clap`) / `null` | `invalid_argument`: `unexpected argument '-i' found` | **PASS** |
| `--fee-bps=-inf`（等号传值） | `2` | CLI / `null` | `invalid_argument`: `invalid value '-inf' for '--fee-bps <FEE_BPS>': invalid number at line 1 column 3` | **PASS** |
| `--fee-bps Infinity` | `2` | CLI / `null` | `invalid_argument`: `invalid value 'Infinity' for '--fee-bps <FEE_BPS>': invalid number at line 1 column 1` | **PASS** |

- 全部 9 组负向输入结束后回读 `qsuite study show --study 25 --json`：`fee_bps` 仍精确保持 **`15.0`**，`updated_at` 未发生任何变化。

### 3.4 临时草稿课题作废清理与 RBAC 实情 — **BLOCKED (`HTTP 403`)**

- 执行：`qsuite study update 25 --status voided --json`
- 实际输出：`exit_code = 1`
  ```json
  {"error":{"code":"forbidden_role","message":"changing study status requires admin role (perform in Web console)","status":403}}
  ```
- 回读 `qsuite study show --study 25 --json`：`status = "active"`, `is_draft = true`, `is_default = false`, `fee_bps = 15.0`, `total_factor_count = 0`, `Seg2 = LOCKED`。
- **说明**：受限于生产环境 `research` Token（`agent-research-mac`）的既有 RBAC 权限边界，研究端 CLI 无法自行修改课题状态（含作废自己创建的空草稿课题）。`Study 25`（`ridgeford_tmp_pr242_accept`）已标注临时测试用途、无任何因子与任务且未设为默认课题，**请协调具备 `admin` 权限的负责人于 Web 控制台手动将其置为 `voided`**（同时可顺带评估是否需要允许 `research` 角色作废 `is_draft == true` 且零研究活动的空草稿课题）。

---

## 四、一键复现命令

```bash
# 1. 静态检查独立验收脚本
uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
  ruff check --no-cache scripts/verify_wave1_pr254_pr242.py

# 2. 执行 PR #254 独立全量验收（含 OOS 防火墙、SDK 文档、BT#2024 vs BT#2035、Δ NAV 闭合、IF/IC 逐笔对账与只读线网守卫）
uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
  python scripts/verify_wave1_pr254_pr242.py --check-live
```
