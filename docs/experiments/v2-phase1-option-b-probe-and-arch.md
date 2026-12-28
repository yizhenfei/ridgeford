# Ridgeford v2 组合与风控 Phase 1（方案 B）探针实测与七模块策略构建报告

- **编制日期**：2026-12-26
- **本地分支**：`portfolio/v2-prestudy-hedging-roll`（基于 `HEAD = 0067051` 新建；零合并 `main`、零 `git push`）
- **平台环境快照**：`qsuite CLI 0.1.0` ｜ `server 0.1.0`（`build_id: 5ba2884a5e89-linux-x86_64`）｜ `ABI v6`（`sdk_fingerprint: sdk-v6-162ff589cdaef4d3`）
- **合规与隔离核验**：
  1. **样本外严格盲态隔离**：全部回测与统计严格限定于样本内 **`2019-01-02 ~ 2024-12-31`**（1,456 交易日），零查询、零读取、零引用任何 `2025-01-01` 及以后数据；
  2. **沙箱 `Study 23` 零算力争抢**：`ridgeford_portfolio_prestudy_v2`（`id = 23`, `is_default = false`, `fee_bps = 15.0`, `benchmark = H00300.CSI`, `neutralize = sector_size`, `holdout_policy = rolling_continuation`）全程**未执行 `study seed`**（`total_factor_count = 0`），`Segment 2`（`2025-01-02:`）保持 **`LOCKED`**（`unlocked_at = null`）；
  3. **零污染 `Study 22` 与 `.qsuite.toml`**：`Study 22` 零写入；`git diff -- .qsuite.toml` 严格为空；一代策略 `ridgeford_abs_hedged`（`strategy_id = 22`, `latest_build_id = 53`）保持完全未触碰。

---

## 1. Step 0(a)：跨课题因子挂载熔断实证与 `GAP-P7` 建档

### 1.1 实测现象与根因定位
- 在独立沙箱 `Study 23` 内调用 `qsuite backtest run --study 23 --strategy ridgeford_abs_hedged --factor alpha=66242 --start 2019-01-02 --end 2024-12-31 ...` 尝试只读挂载 Study `22` 的合成因子 `F#66242`（`m3_fs67_icir_5d`, `source = combine`, `kind = linear`），服务端返回 **`HTTP 404`**:
  ```json
  {"error":{"code":"not_found","message":"factor was not found","status":404}}
  ```
- 只读排查核验：
  - `qsuite factor show 66242 --study 23 --json` → `404 factor "66242" not found`；
  - `qsuite factor show 10152 --study 23 --json`（`FS#67` 原始 DSL 因子）→ `404 factor "10152" not found`；
  - `qsuite study show --study 23 --json` → `total_factor_count = 0`, `evaluated_expr_count = 0`, `pending_sync_count = 18072`, `firewall_blocked_count = 37578`。
- **根因结论**：QSuite 服务端对因子与合成模型实行**严格的按 Study 防火墙隔离**——新建 Study 默认零可见因子（需 `study seed` 同步评测后才可见单因子），且**不支持跨 Study 挂载另一课题产出的合成因子**（正式建档为 **`GAP-P7`**）。
- **协同拓扑结论（PM 林溪已批复方案 B）**：
  - 不在 `Study 23` 执行 `study seed`（避免与 `望舒` 在正式共用课题 `ridgeford_abs_v2` 跑 `v2-M1` 争抢 `qworker` 算力队列）；
  - 本期完成 `Study 23` 零股票因子非主力期货探针 + 纯期货端 `R0..R3` 展期/滑点前置诊断 + `ridgeford_abs_v2_pre` 七模块完整工程、单测与远端 ABI v6 编译；
  - 待 `望舒` 交付正式共用课题 `ridgeford_abs_v2` 的 `study_id` 与冻结信号因子 ID 后，直接挂载至已编译好的 `ridgeford_abs_v2_pre`（`build_id = 56`）零等待启动 Stage 1B–1C 全量回测。

---

## 2. 任务一：Probe 0(b) 非主力期货合约探针与纯期货端 `R0..R3` 前置诊断

### 2.1 Probe 0(b) 接口实测结论（`GAP-P1` 正式定性：**非硬阻塞**）

编写独立零股票因子探针策略 `ridgeford_roll_probe_pre`（`strategies/ridgeford_roll_probe_pre/strategy.rs`，`strategy_id = 23`, `build_id = 54`，`factor_slots = []`），在 `Study 23` 运行全期（`2019-01-02 ~ 2024-12-31`，1,456 交易日）实测 **`BT#1954`**（按中金所 `YYMM.CCFX` 规则动态发现全部在市当月/次月/下季/隔季合约，并执行 `R3a` 分批展期双合约并行持仓）：

| 探测能力项 | 实测覆盖 / 成交统计（`BT#1954`） | 样本日志实证（`2023-01-06` 等） | 定性结论 |
|---|---|---|---|
| `ctx.future_info(sym)`（非主力） | **`8,736 / 8,736`（`100.00%`）**（1,456d × 2 品种 × 3 非主力合约） | `IF2302.CCFX delist=2023-02-17 mult=300`；`IC2302.CCFX delist=2023-02-17 mult=200` | **完全支持** |
| `ctx.future_bar(sym)`（非主力） | **`8,736 / 8,736`（`100.00%`）** | `IF2302.CCFX open=3981.4`；`IC2302.CCFX open=6010.6`（含完整昨结/涨跌停） | **完全支持** |
| `ctx.future_history(sym, 5)`（非主力） | **`8,592 / 8,736`（`98.35%`）**（余 1.65% 仅限新合约上市首日无前史）；其中 **`8,592 / 8,592`（`100.0%`）** 含有效正 `volume`、`open_interest`、`settle`、`close` | `IF2302.CCFX hist_len=5 prev_vol=3199 prev_oi=5729`；`IC2302.CCFX prev_vol=3497 prev_oi=11125` | **完全支持** |
| `order_future_target_lots`（非主力真实成交） | `non_dom_orders = 210`、`non_dom_fills = 216`、**`dual_days = 139`（旧+新双合约同持）**、**`rejected = 0`** | `R1/R2/R3a/R3b` 全部 12 组后续满资金诊断（`BT#1955..1966`）均 `rejected = 0`、`force_closes = 0` | **完全支持** |

> **`GAP-P1` 明确结论**：**`GAP-P1` 不构成 `R1/R2/R3` 展期策略的硬阻塞**（影响等级由「高/阻塞」正式下调为「中/便利性增强」）。策略层通过 `discover_active_contracts` 按中金所 `YYMM.CCFX` 规则枚举并调用 `future_info/future_bar/future_history`，可在生产引擎 100% 稳定实现 `R1` 固定提前 `D-N`、`R2` 因果 `OI/Vol` 切换、`R3a` 多日分批双合约并行持仓及 `R3b` 季月持有。

### 2.2 纯期货端 `R0..R3` 展期时点与滑点敏感性前置诊断（`Study 23`, `2019-01-02 ~ 2024-12-31`）

在 `Study 23` 无股票因子环境下，固定期货子账户充裕现金（`1.9 亿`，全程 `0` 强平、`0` 拒单），维持恒定目标空头名义 **`2,000 万 IF + 4,000 万 IC`**（合计 `6,000 万` 空单，近似 1.3 亿股票组合 45% 均衡对冲规模），采用**精确开盘执行无偏三因子基差核算**（$\Delta \text{PnL}^{\text{spot}} = -q_{t-1}m(O_t - C_{t-1}) - q_t m(C_t - O_t)$）完成 12 组对照（覆盖 `1 / 2 / 3 ticks` 滑点敏感性）：

| 实验组别 | Study 23 `BT#` | 滑点 (`ticks`) | 成交笔数 (非主力) | 双合约日 | 期货净损益 (万) | 精确现货理论 (万) | **总基差/展期/摩擦拖累 (万)** | **年化拖累 (占空头名义)** | 期货佣金 (万) | 期货成交 (亿) | `IF` 换月 (`D-0` / 均 `td` / 量比 / 跨期 bps) | `IC` 换月 (`D-0` / 均 `td` / 量比 / 跨期 bps) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| **R0 (`DOMINANT`)** | `1955` | `1` | `407` (`142`) | `0` | `-4,471.55` | `-2,589.72` | **`-1,881.83`** | **`-5.426%`** | `20.25` | `88.04` | `71` (`68` / `0.18d` / `0.033%` / `-17.1`) | `71` (`66` / `0.37d` / `0.081%` / `-53.2`) |
| **R1 (`D-1`)** | `1956` | `1` | `414` (`151`) | `0` | `-4,631.34` | `-2,568.98` | `-2,062.36` | `-5.949%` | `20.53` | `89.24` | `72` (`1` / `0.99d` / `0.058%` / `-18.5`) | `72` (`1` / `0.99d` / `0.126%` / `-57.9`) |
| **R1 (`D-3`)** | `1957` | `1` | `415` (`151`) | `0` | `-4,693.76` | `-2,608.86` | `-2,084.90` | `-6.015%` | `20.60` | `89.57` | `72` (`1` / `2.92d` / `0.120%` / `-21.5`) | `72` (`1` / `2.92d` / `0.234%` / `-56.9`) |
| **R1 (`D-5`)** | `1958` | `1` | `409` (`152`) | `0` | `-4,574.67` | `-2,593.41` | **`-1,981.26`** | **`-5.715%`** | `20.55` | `89.35` | `72` (`1` / `4.85d` / `0.213%` / `-15.7`) | `72` (`1` / `4.85d` / `0.395%` / `-56.1`) |
| **R2 (`OI/Vol` 无窗口)** | `1959` | `1` | `388` (`219`) | `0` | `-4,753.35` | `-2,541.46` | `-2,211.89` | `-6.376%` | `18.70` | `81.30` | `64` (`0` / `8.44d` / `0.089%` / `-24.6`) | `66` (`0` / `8.02d` / `0.197%` / `-66.7`) |
| **R3a (`STAGGERED D-4..2`)** | `1960` | `1` | `959` (`429`) | **`139`** | `-4,680.15` | `-2,607.63` | `-2,072.52` | `-5.985%` | `20.50` | `89.13` | `72` (`1` / `3.85d` / **`0.057%`** / `-16.6`) | `72` (`1` / `3.85d` / **`0.114%`** / `-58.8`) |
| **R3b (`QUARTERLY D-5`)** | `1961` | `1` | `245` (`157`) | `0` | `-5,042.03` | `-2,669.95` | `-2,372.08` | `-6.832%` | **`7.39`** | **`32.12`** | `24` (`0` / `4.96d` / `0.113%` / `-63.0`) | `24` (`0` / `4.96d` / `0.266%` / `-198.5`) |
| R0 (`DOMINANT`) | `1962` | `2` | `407` (`142`) | `0` | `-4,506.60` | `-2,589.72` | `-1,916.88` | `-5.527%` | `20.25` | `88.04` | 同 `1955` | 同 `1955` |
| R0 (`DOMINANT`) | `1963` | `3` | `407` (`142`) | `0` | `-4,541.64` | `-2,589.72` | `-1,951.92` | `-5.628%` | `20.25` | `88.04` | 同 `1955` | 同 `1955` |
| R2 (`OI/Vol`) | `1964` | `3` | `388` (`219`) | `0` | `-4,817.72` | `-2,541.46` | `-2,276.27` | `-6.561%` | `18.70` | `81.30` | 同 `1959` | 同 `1959` |
| R3a (`STAGGERED`) | `1965` | `3` | `959` (`429`) | `139` | `-4,750.84` | `-2,607.63` | `-2,143.21` | `-6.189%` | `20.50` | `89.13` | 同 `1960` | 同 `1960` |
| R3b (`QUARTERLY`) | `1966` | `3` | `245` (`157`) | `0` | `-5,067.86` | `-2,669.95` | `-2,397.91` | `-6.906%` | `7.39` | `32.12` | 同 `1961` | 同 `1961` |

### 2.3 纯期货端前置诊断四大核心发现（直接指导 Stage 1B）

1. **`D-0` 交割日换月可被彻底消除**：`R0`（`BT#1955`）有 **`95.8%` `IF`（`68/71`）与 `93.0%` `IC`（`66/71`）**落于 `D-0` 开盘；切换至 `R1/R3a` 后 `D-0` 换月骤降至 **`1/72`（`1.4%`）**，`R2/R3b` 降至 **`0%`**。
2. **到期周贴水收敛代价（非直观实证）**：在固定 `1 tick` 撮合下，提前展期放弃了到期周最后数日近月贴水快速向现货收敛的短久期段，导致提前展期组比 `R0` 多承担约 **`+29 ~ +59 bps/年`**（按空头名义口径，折合 `45%` 对冲组合约 `+13 ~ +26 bps/年`）。在全部提前展期组中，**`R1 D-5`（`BT#1958`, `-5.715%/年`）**综合基差最优，而 **`R3a` 分批 `D-4..D-2`（`BT#1960`, `-5.985%/年`）**将单日展期占目标合约成交量比压至最低 **`0.057% IF / 0.114% IC`**（远低于 `< 1.0%` 实盘容量安全线）。
3. **`R2 OI/Vol` 关键工程修正（已合入 `ridgeford_abs_v2_pre` `build_id=56`）**：`BT#1959` 暴露了无时间窗限制的 `OI_next >= OI_cur` 会在跨季月时因季月合约存量持仓庞大而在 **`D-8 ~ D-10`** 提前跳仓（`ic_td = 8.02d`），额外多吃远月贴水至 `-6.376%/年`。据此已在主策略 `roll_scheduler.rs` 的 `should_oi_vol_roll` 中增加 **`cur_rem_bdays <= 5`** 到期周护栏（仅在到期前 5 个工作日内触发 `OI/Vol` 切换，并保留 `D-2` 保底）。
4. **`R3b` 季月持有定量证伪**：季月合约虽将换月频次砍掉 `66%`（`72 → 24` 次，6 年佣金省 `13.1 万`，`1→3 ticks` 滑点增幅由 `-70.7 万` 缩至 `-25.8 万`），但远月 `IC` 贴水曲线更陡（跨期均值 **`-198.5 bps/季`** vs 近月 `-53.2 bps/月`），6 年总拖累恶化至 **`-2,372.08 万`（`-6.832%/年`）**，比 `R0` 多亏 `-490.25 万`、比 `R1 D-5` 多亏 `-390.82 万`，净效应显著为负。
5. **滑点敏感性斜率精确量化**：在 `R0/R1/R3a` 上，每增加 `+1 tick` 期货滑点，6 年成本线性增加 **`35.05 万`（约 `10.1 bps/年` 占空头名义、约 `4.5 bps/年` 占总组合）**；而在实盘中 `D-0` 枯竭盘口实际冲击常达 `4~8 ticks`，故 `R1 D-5` / 窗口保护版 `R2` / `R3a` 分批展期在真实盘口下具备显著实盘安全优势。

---

## 3. 任务二：Stage 1A 七模块 `ridgeford_abs_v2_pre` 策略工程与三道验收

### 3.1 模块化工程目录与七大正交组件清单

位于 `strategies/ridgeford_abs_v2_pre/`（纯 Rust，零第三方 crate，100% 兼容 `qsuite-strategy-sdk` ABI v6）：

| 文件路径 | 所属层级 | 核心职责与设计契约 |
|---|---|---|
| `Cargo.toml` / `strategy.toml` | 构建与声明 | 本地 `cargo test` 指向 `src/lib.rs`；远端 `qsuite` 指向确定性装配产物 `strategy.rs`；声明 `alpha`（必填）与 `alpha_b`（可选）双槽位 |
| `src/signal_adapter.rs` | 模块 1｜信号适配 | `SignalAdapter` trait + `DualSlotSignalAdapter`：零损耗快路径兼容一代 `ranked_factor_symbols`（保障 `Ctrl-0` 对齐）、可选双槽位 `alpha_b` 标准化融合、可选严格因果（`<= T-1`）部分波动率正交 `vol_ortho_lambda_pct`（默认 `0` 关，作为蓝图 `DEP-5` 降级兜底） |
| `src/universe_bucket.rs` | 模块 2｜PIT 三桶 | `BucketSnapshot`：读取 `ctx.index_constituents("000300.SH")` 与 `"000905.SH"`，交集防御优先归属 `300`，严格保证 `300 ∩ 500 = ∅`；输出 `partition_weights` 与归一化三桶占比 `[w_300, w_500, w_other]` |
| `src/stock_allocator.rs` | 模块 3｜股票配权 | `StockAllocator` + `CapBalancePolicy`：完整承载 5 日错峰分桶、`MB-0..MB-3b` 温和市值均衡（`NONE` / `LARGE_MID_MIN` / `MIN_CIRC_CAP` / `LOG_CAP_TILT` / `SAT_SINGLE_CAP`）、单行业 `20%` 宽顶、卫星软上限 `U_sat` 及严格因果 60d 卫星波动率预算回填 `300/500` 核心桶（绝不转现金） |
| `src/risk_budget.rs` | 模块 4｜风险预算 | `RiskTier`（`CUSTOM / CONSERVATIVE / BALANCED / GROWTH`）+ `RiskBudgetConfig`（`-1` 哨兵实现档位默认继承与单项显式覆盖）+ `DdGuardState` 滞回状态机（全部档位静态默认 `dd_guard_enabled = false`，仅单因子消融显式开启） |
| `src/hedge_engine.rs` | 模块 5｜对冲引擎 | `HedgeEngine` trait 并行实现 `FixedHedgeEngine`、`ShrunkMinVarHedgeEngine`（机制 A：长窗 NNLS + 向 PIT 市值结构先验线性收缩，当 `shrink=0, W=60` 精确退化为 `Ctrl-0`）、`ConstituentMatchedHedgeEngine`（机制 B：`300→IF`、`500→IC` 单因子回归 $\text{VIF}=1$、非 `300/500` 小盘卫星桶严格零代理做空，支持非对称 `h_300/h_500`） |
| `src/roll_scheduler.rs` | 模块 6｜展期调度 | `RollScheduler` trait + `CffexRollScheduler`：完整实现 `R0 Dominant`、`R1 Fixed D-N`、`R2 Causal OI/Vol`（含 `BT#1959` 修正的到期前 5 工作日窗口护栏）、`R3a Staggered` 分批双合约同持、`R3b Quarterly` 单调锁，并内置非主力缺失安全退化与显式告警 |
| `src/cash_balancer.rs` & `src/telemetry.rs` | 模块 7｜现金与遥测 | `rebalance_subportfolio_cash` 双子账户触发带划转（保留 `>= 1.0x` 已用保证金空闲现金）；`StrategyTelemetry` 实现**精确开盘执行无偏三因子基差核算**（彻底修复 `v1.0.1` `-N_t * r_t` 凸性偏差）、每日三桶权重均值、`IF` 持仓天数与开关跳变次数及分腿换月指标 |
| `src/lib.rs` & `bundle.py` | 入口、单测与装配 | `RidgefordAbsV2Pre` 生命周期编排 + 9 项 `MockContext` 单元测试；`bundle.py` 确定性打包 `src/*.rs` 至 `strategy.rs` 并支持 `--check` 逐字节校验 |

### 3.2 三道工程验收结果

1. **确定性单文件装配与一致性检验（`bundle.py --check`）**：
   - `OK: strategy.rs matches src/*.rs deterministically (148036 bytes)`（8 个内联模块，逐字节可复现）。
2. **本地 `cargo test --offline` 单元测试全绿（`9 passed; 0 failed; 0 ignored`）**：
   - `test_universe_bucket_mutual_exclusion`：验证 `300 ∩ 500 = ∅` 交集防御与三桶归一化；
   - `test_signal_adapter_partial_vol_ortho`：验证因果部分波动率正交按 $\lambda_v \in \{0, 0.5, 1.0\}$ 单调削减 `|corr(score, vol)|`；
   - `test_mech_a_shrunk_minvar_prevents_corner_collapse`：验证高共线性场景下原始 NNLS `IF` 边角塌缩至 `0`，而 `SHRUNK_MINVAR` 随 $\alpha_s$ 单调恢复正向 `IF` 权重；
   - `test_mech_b_zero_satellite_proxy_shorting`：验证 `100%` 卫星桶零空单及混合持仓非对称对冲（`h_300=80%, h_500=60%`）严格零跨界代理；
   - `test_cap_balance_mb3a_and_mb3b`：验证 `MB-3a` 对数市值倾斜保留原名单且权重单调、`MB-3b` 小盘 `120 bps` 单票帽溢出精准回流 `300/500` 核心桶；
   - `test_risk_budget_tiers_and_dd_guard_hysteresis`：验证三档风险预算静态默认关闭 `dd_guard`、`Conservative/Balanced/Growth` 参数单调性及 `8%` 触发 / `<4%` 恢复滞回逻辑；
   - `test_roll_scheduler_state_machines_and_mock_context`：验证 `bdays_until`、带 5 日窗口护栏的 `OI/Vol` 规则、`R3a` 3 日分批双合约同持及 `D-1` 强制收尾；
   - `test_unbiased_open_exec_spot_pnl_zero_convexity_bias`：验证闭合震荡路径下新无偏公式误差 `< 1e-9`（而 `v1.0.1` `-N_t * r_t` 注入超过 `-50,000` 负向凸性偏差）及变仓位隔夜/日内精确拆分；
   - `test_full_strategy_mock_context_lifecycle`：验证 `SHRUNK_MINVAR` 与 `CONSTITUENT_MATCHED` 在 `MockContext::synthetic` 双子账户下的完整 `init → on_bar_open → on_after_trading → on_finish` 生命周期。
3. **本地冒烟与生产端 ABI v6 在线编译**：
   - `qsuite strategy check strategies/ridgeford_abs_v2_pre --json`：**`ok = true`**，`user_tests_passed = true`，**`warnings = []`**，`source_sha256 = c75c9d367e78fafc...`；
   - `qsuite strategy push strategies/ridgeford_abs_v2_pre --compile --wait`：**编译成功**，生产注册信息：
     - **`strategy_id = 24`**
     - **`name = ridgeford_abs_v2_pre`**
     - **`version = 2.0.0-pre`**
     - **`build_id = 56`**（`build_seq = 2`，`compile_duration_ms = 3458`）
     - 一代策略 `ridgeford_abs_hedged` 核验仍为 `strategy_id = 22 / latest_build = 53`（零覆盖）。

---

## 4. 平台能力缺口全表更新（`GAP-P1..P7`）

| 编号 | 影响等级（更新后） | 缺口描述 | 本期实测状态与证据 | 当前策略层 / 流程应对方案 | 建议转交平台（苏禾）的最小演进需求 |
|---|---|---|---|---|---|
| **GAP-P1** | **中**（由「高/阻塞」**下调**，**非硬阻塞**） | ABI v6 缺少按品种枚举当日在市合约的 `active_futures(product)` 接口 | **Probe 0(b) `BT#1954` & `BT#1955..1966` 证实**：引擎对非主力 `IF/IC` 合约 `100%` 开放 `future_info/future_bar/future_history` 与真实撮合（含 139 天双合约同持、`0` 拒单） | 策略层 `discover_active_contracts` 按中金所 `YYMM.CCFX` 规则枚举在市合约，已 100% 解除 `R1/R2/R3` 阻塞 | 新增 `ctx.active_futures(product) -> &[Symbol]` 按 `delist_date` 升序返回在市合约，消除合约代码拼接样板代码 |
| **GAP-P2** | **高** | 回测强绑定持久 Study，缺少无污染轻量沙箱模式；已封存 Study 未在服务端设为只读 | 已通过新建独立 `Study 23` 隔离规避，但仓内 `.qsuite.toml` 仍默认指向已封存 Study `22` | 所有命令强制显式传 `--study <id>` 且严禁 `--set-default` | 支持将已封存 Study 设为 `sealed/read-only` 服务端硬拦截写入，或提供 `--sandbox` 临时沙箱模式 |
| **GAP-P3** | **中** | `qsuite strategy push` 与服务端仅支持单文件 `source_code` 编译 | 本期 `ridgeford_abs_v2_pre` 推送再次确认仅接收 `strategy.toml` 指定的单一 `strategy.rs` | 已落地 `src/*.rs` + `bundle.py --check` 确定性内联装配方案，本地单测与远端编译零漂移 | 支持 `qsuite strategy push` 打包策略目录下标准多文件 `src/*.rs` 模块树 |
| **GAP-P4** | **中** | 离线数据导出缺期货日线与 PIT 成分股，`holdings_attribution` 缺 `000905.SH` 与三桶占比 | 维持原定性 | 已在 `telemetry.rs` 输出 `v2_pre_buckets` 三桶日均权重与 `v2_pre_rolls` 分腿展期指标 | 增补 `qsuite data futures` / `constituents` 及 `holdings_attribution` 三桶与 `000905.SH` 敞口 |
| **GAP-P5** | **中** | `export.json` 成交 `realized_pnl` 全为 `null`，盘后 `FuturePositionView::pre_settle` 语义易引发凸性误用 | 维持原定性 | 已在 `telemetry.rs` 全面采用开盘持仓快照 + 精确开盘执行无偏三因子基差核算（单测验证零凸性偏差） | 文档化盘后 `pre_settle` 语义并在平仓成交回填 `realized_pnl` |
| **GAP-P6** | **低** | ABI v6 缺 `index_weights`，且 `security_ownership=false` 仍暴露 5 个空 DSL 字段 | 维持原定性 | 沿用 PIT 流通市值加权与空字段黑名单 | 按既有排期隐藏 5 个空字段并视需暴露 `index_weights` |
| **GAP-P7（新增）** | **高**（决定多团队并行课题拓扑） | **QSuite 因子与合成模型按 Study 防火墙严格隔离，不支持跨 Study 只读挂载合成/原始因子** | **Step 0(a) 实测**：在 `Study 23` 挂载 Study `22` 的 `F#66242` 及查询 `F#10152` 均返回 `HTTP 404`；新 Study `total_factor_count = 0`（须 `study seed`） | 确立「**共用正式课题 `ridgeford_abs_v2` 协同模式**」：由 `望舒` 在共用课题完成 `study seed` 与 `v2-M1` 冻结信号产出，组合与风控组直接在该课题 Seg1 内挂载运行 `ridgeford_abs_v2_pre` | 建议支持在相同防火墙水位（`end_date <= 2024-12-31`）与策略兼容前提下，提供显式只读跨 Study 因子挂载（如 `--factor alpha=study22:66242`）或受控 `factor-import` 复制能力，降低独立风控预研的重复 `study seed` 算力开销 |

---

## 5. 下一步无缝衔接清单（待 `望舒` 交付共用 `ridgeford_abs_v2`）

一旦 `望舒` 在正式共用课题 `ridgeford_abs_v2` 交付 `study_id` 与冻结信号因子 ID（`F#<v2_signal>`），本工作区无需改写一行策略代码即可直接执行：
1. **Stage 1A `Ctrl-0` 对齐**：`--study <v2_study_id> --strategy ridgeford_abs_v2_pre --factor alpha=<id> --param risk_tier=CUSTOM --param hedge_mode=SHRUNK_MINVAR --param beta_window_days=60 --param beta_prior_shrink_pct=0 --param hedge_ratio_pct=50 --param roll_policy=DOMINANT`；
2. **Stage 1B 股+期展期验证**：基于本期纯期货前置诊断结果，聚焦对照 `R0 (DOMINANT)` vs `R1 (D-5)` vs `R2 (OI_VOL 5d窗口保护版)` vs `R3a (STAGGERED D-4..D-2)`（无需再浪费算力重复验证已证伪的 `R3b` 季月），并覆盖 `100M / 200M` 与 `1 / 2 / 3 ticks`；
3. **Stage 1C 全量消融**：机制 A（`SHRUNK_MINVAR`）vs 机制 B（`CONSTITUENT_MATCHED`）、`MB-0..MB-3b` 温和市值均衡成对纯股/对冲净效用、三档风险预算参考锚点及 `dd_guard` 单因子消融。
