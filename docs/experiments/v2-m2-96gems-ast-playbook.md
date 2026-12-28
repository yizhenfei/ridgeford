# `v2-M2` `96` 条高流动近零波 `RejF` 遗珠 `expr_toml` AST 解剖与 Wave 5 反饱和蓝图（Offline-4）

- **交付日期**：2026-12-27
- **离线零算力合规声明**：本报告 **100% 离线** 基于本地永久正式靶场 `Arena 4`（`cn_a_sector_size_2018_2024`，严格样本内 `2018-01-02..2024-12-31`）三波全量原始数据（`scratch/wave2_raw_dump.json`、`scratch/wave3_raw_dump.json`）完成全量 TOML + Factor DSL AST 解析；**零 `qworker` 调用、零 `qsuite` 写操作、零触碰 `Arena 1 / 3` 或 `> 2024-12-31` 数据**。
- **反作弊与研究红线声明**：本文所有结构解剖与复活建议**严禁手写提交因子**，仅作为 **Wave 5 `qsuite llm-mine propose` 机制提示词蓝图** 与 **`Study 24` 滚动因果离线集成** 的结构决策依据。
- **可复现资产**：
  - 离线 AST 解剖脚本：[`scripts/dissect_96_gems_ast.py`](../../scripts/dissect_96_gems_ast.py)（输出 `scratch/m2_96gems_ast_dissection.json`，内置 `discovery_end_date <= 2024-12-31` 守卫与三腿零重叠字段组纯度守卫）
  - 离线确定性单元测试：[`tests/test_96gems_ast_dissection.py`](../../tests/test_96gems_ast_dissection.py)
  - 前序基线：[`v2-m2-3wave-offline-forensics.md`](./v2-m2-3wave-offline-forensics.md)（Offline-2）、[`v2-m2-wave4-calibrated-cli.md`](./v2-m2-wave4-calibrated-cli.md)（Offline-3）

---

## 0. 核心 AST 解剖发现摘要（3 条硬核结论）

1. **「双级 `61–120d + 35–60d` 叠加平滑」铁证：`100.0%`（`96/96`）的遗珠最大窗口落在 `>= 61d`，`98.96%` 叠加了 `21–60d` 末端输出平滑（中位累计平滑滞后 `130.0d`），导致 `100%` 被锁死在 `2sTO ∈ [0.0096, 0.0327]` 并被 `rank_ic_1d < 0.015` 误杀**：
   - 全 96 条遗珠共解析 `425` 次非日频 `ts_*` 调用，其中 **`63.76%`（`271/425`）落在 `61–120d`**，仅 **`4.00%`（`17/425`）`<=20d`**；
   - 按**单因子最大窗口**统计：**`0%` `<=20d`、`0%` `21–40d`、`0%` `41–60d`、`98.96%`（`95/96`）`61–120d`、`1.04%`（`1/96`，`F#67221` `cycle=180`）`>120d`**；
   - 末端输出平滑窗（`output_smooth_window`）中位数高达 **`45.0d`**（`60.42%` 落在 `41–60d`、`37.50%` 落在 `21–40d`，仅 `1.04%` `<=20d`），且 `60.42%`（腿 B/C 甚至 **`100%`**）在 step DAG 中存在二级/三级 `ts_*` 串联平滑（中位累计平滑滞后 **`130.0d`**，腿 B `150.0d`、腿 C `135.0d`），仅 `14.58%` 使用 `ts_decay_linear`。
2. **「Wave 1/2 线性市值尾接毒丸」结构预警：`91.67%`（`88/96`）的遗珠依赖现已禁用的线性加法市值尾接（`add(..., mul(w, cs_rank(cap)))`），`0.0%`（`0/96`）使用乘法容量加权**：
   - AST 表达式树依赖追踪证实：腿 C **`5/5`（`100.0%`）**、腿 B **`13/14`（`92.9%`）**（且 `64.3%` 叠加线性 `risk` 波动尾接）、腿 A **`70/77`（`90.9%`）** 均通过线性加法尾接抬升 `corr_size` / 压低 `corr_vol`；仅腿 B **`F#67520`**（`IR=1.353, Top5=+5.78%`）等少数样本靠原生流动性下限 `ts_min(ts_mean(amount, 20), 80)` 实现零尾接高流动。
   - **Wave 5 中频复活必做「两步外科手术」**：① 将 `80–120d` 特征窗 + `35–60d` 末端 `ts_mean` 压缩为**单级 `10–25d` `ts_decay_linear`**；② 将线性加法 `+ w*cs_rank(cap)` / `+ w*risk` 彻底替换为 **T1 乘法容量加权（`mul(quality, sqrt(cs_rank(circ_cap)))` / `add(0.5, 0.5*cs_rank(circ_cap))`）+ `F#63398` VoV 抵消**。
3. **三大纯净腿母本分型与反饱和新维清晰落地**：
   - **腿 C（5 条，`Top5 +5.15..+7.27%`）**：高度收敛于**「峰度衰减连续扩散 VoV 骨架」**——正向 `log1p(id_vol) / (1 + log1p(|id_kurt|))`（非被禁用的 `-id_vol`！）减 `ts_std(log1p(id_vol))`，或 `log1p(id_vol)` 一阶自相关连续能量占比（`F#67638`）；压窗至 `10–25d` 后可直达 `2sTO ∈ [0.05, 0.12]`；
   - **腿 B（14 条零重叠 `alpha_c`）**：收敛为 **3 大零基本面经济机制**（B1 基准相对高位占空比与广度 `6` 条、B2 估值隐含盈利/利润率静默修正 `4` 条、B3 销收/股息折价 × `regbeta` 大单流 `4` 条），其中 B1/B2 避开了 `57` 条慢窗去重撞车簇重度拥挤的 `amount + bench_amount + mf_buy_lg/elg` 慢窗（去重簇 `ts_regbeta_if` 占比 `45.5%`、双级平滑 `93.9%`）；
   - **腿 A（77 条基本面）**：最高 `IR` 与 `Top5` 并非传统 `OCF/Assets` 现金转换簇（34 条，中位 `IR 1.217`），而是 **A2 毛利率定价权×经营杠杆（13 条，中位 `IR 1.502, Top5 +4.72%`）**、**A3 现金背书研发/资本开支期权（12 条，中位 `IR 1.267, cliq +0.271`）** 与 **A1 营运资本释放效率（10 条，`F#67232 IR=2.247`）**——三者构成 Wave 5 2022 熊市防御的核心正交新维。

---

## 1. 全量 `ts_*` 时间窗口长度分布与双级平滑法医验证

### 1.1 `96` 条遗珠 vs `57` 条去重撞车簇 vs `90` 条已通过样本：全量窗口分箱对照表

> 统计口径：通过完整递归下降 DSL AST 解析器将 `[params]` 整型常量精确代入全部 18 类 `ts_*` 算子（剔除 `ts_ret(x, 1)` / `ts_delay(x, 1)` 等 `d=1` 日频差分辅助调用），分别按 **① 全部非日频 `ts_*` 调用**、**② 单因子最大窗口（`max_ts_window`）**、**③ 末端输出平滑窗（`output_smooth_window`）** 分箱至 `<=20d / 21-40d / 41-60d / 61-120d / >120d`。

| 样本队列 | 因子数 `N` | 非日频 `ts_*` 总调用 | `<=20d` (调用 / 最大窗 / 末平滑) | `21-40d` (调用 / 最大窗 / 末平滑) | `41-60d` (调用 / 最大窗 / 末平滑) | **`61-120d` (调用 / 最大窗 / 末平滑)** | `>120d` (调用 / 最大窗 / 末平滑) | 中位最大窗 / 中位末平滑 / **累计滞后** | 双级平滑占比 | 中位 `2sTO` / `ic1` / `IR` |
|---|---:|---:|---|---|---|---|---|---:|---:|---|
| **全部 `96` 条遗珠** | `96` | `425` | `4.0%` / `0.0%` / `1.0%` | `14.4%` / `0.0%` / `37.5%` | `17.6%` / `0.0%` / **`60.4%`** | **`63.8%` / `99.0%` / `1.0%`** | `0.2%` / `1.0%` / `0.0%` | `120d` / **`45d`** / **`130d`** | `60.4%` | `0.0181` / `0.0093` / `1.192` |
| ↳ 腿 A 基本面 | `77` | `324` | `2.2%` / `0.0%` / `0.0%` | `11.1%` / `0.0%` / `29.9%` | `21.6%` / `0.0%` / **`68.8%`** | **`64.8%` / `98.7%` / `1.3%`** | `0.3%` / `1.3%` / `0.0%` | `120d` / **`50d`** / `120d` | `50.6%` | `0.0177` / `0.0089` / `1.250` |
| ↳ 腿 B 零重叠 `alpha_c` | `14` | `82` | `11.0%` / `0.0%` / `7.1%` | `26.8%` / `0.0%` / **`71.4%`** | `3.7%` / `0.0%` / `21.4%` | **`58.5%` / `100.0%` / `0.0%`** | `0.0%` / `0.0%` / `0.0%` | `120d` / `40d` / **`150d`** | **`100.0%`** | `0.0236` / `0.0111` / `1.081` |
| ↳ 腿 C 纯快日内 | `5` | `19` | `5.3%` / `0.0%` / `0.0%` | `15.8%` / `0.0%` / **`60.0%`** | `10.5%` / `0.0%` / `40.0%` | **`68.4%` / `100.0%` / `0.0%`** | `0.0%` / `0.0%` / `0.0%` | `90d` / `40d` / **`135d`** | **`100.0%`** | `0.0186` / `0.0073` / `1.036` |
| **`57` 条去重撞车簇** | `57` | `264` | `8.7%` / `0.0%` / `3.6%` | `16.7%` / `0.0%` / `50.0%` | `14.4%` / `3.5%` / `37.5%` | `59.5%` / `94.7%` / `8.9%` | `0.8%` / `1.8%` / `0.0%` | `120d` / `40d` / **`150d`** | **`89.5%`** | `0.0225` / `0.0191` / `1.036` |
| ↳ 其中慢窗 `2sTO<0.04` | `49` | `230` | `8.7%` / `0.0%` / `4.1%` | `14.4%` / `0.0%` / `44.9%` | `16.5%` / `4.1%` / `42.9%` | `59.6%` / `93.9%` / `8.2%` | `0.9%` / `2.0%` / `0.0%` | `120d` / `45d` / **`150d`** | **`93.9%`** | `0.0208` / `0.0178` / `1.036` |
| **`90` 条 `Accepted` 全集** | `90` | `414` | `6.8%` / `0.0%` / `13.5%` | `25.9%` / `1.1%` / `53.9%` | `12.1%` / `4.4%` / `24.7%` | `55.1%` / `93.3%` / `7.9%` | `0.2%` / `1.1%` / `0.0%` | `120d` / `35d` / `132.5d` | `73.3%` | `0.0282` / `0.0186` / `1.057` |
| ↳ 黄金窗 `[0.06, 0.10)` | `9` | `38` | `5.3%` / `0.0%` / **`22.2%`** | **`34.2%`** / `0.0%` / `33.3%` | `5.3%` / `0.0%` / `11.1%` | `55.3%` / `100.0%` / `33.3%` | `0.0%` / `0.0%` / `0.0%` | `100d` / `40d` / `120d` | `55.6%` | **`0.0762` / `0.0205`** / `0.924` |

### 1.2 AST 结构模式对比：为何 96 条遗珠的「高流动近零波」不能照抄其 `expr_toml`？

| AST 结构原语 / 模式 | 全部 `96` 条遗珠 | 腿 A (`77`) | 腿 B (`14`) | 腿 C (`5`) | `57` 条去重簇 | 黄金窗 `Acc [0.06,0.10)` (`9`) | Wave 5 改造指令 |
|---|---:|---:|---:|---:|---:|---:|---|
| **线性加法市值尾接** (`+ w*cs_rank(cap)`) | **`91.7%`** (`88/96`) | `90.9%` | `92.9%` | **`100.0%`** | `86.0%` | `88.9%` | **严禁沿用**：改写为乘法 `sqrt(cs_rank(circ_cap))` 或 `0.5+0.5*cs_rank(circ_cap)` |
| **乘法容量加权** (`mul(q, sqrt/blend(cap))`) | **`0.0%`** (`0/96`) | `0.0%` | `0.0%` | `0.0%` | `7.0%` | `0.0%` | **Wave 5 空白蓝海**：乘法加权 × 中频窗在三波遗珠中仍为 `0%` |
| 线性波动尾接 (`+ w*cs_rank(ts_std)`) | `9.4%` | `0.0%` | **`64.3%`** | `0.0%` | `22.8%` | `66.7%` | **严禁沿用**：腿 B 改用原生基准锚 / `where` 条件掩码 / 量纲正确部分去波 |
| `F#63398` VoV 均值−标准差抵消 | `9.4%` | `6.5%` | `0.0%` | **`80.0%`** | `10.5%` | `0.0%` | **保留并中频化**：腿 C 4/5 核心骨架，Wave 5 扩展至 `10–25d` |
| `ts_decay_linear` 线性衰减平滑 | `14.6%` | `18.2%` | **`0.0%`** | **`0.0%`** | `3.5%` | **`33.3%`** | **强制升级**：替代末端 `35–60d` 等权 `ts_mean` |
| `min(...)` 合取双柱确认 | `33.3%` | **`37.7%`** | `21.4%` | `0.0%` | `28.1%` | `11.1%` | **重点保留**：剔除单边噪声、防 2022 假质量陷阱的利器 |
| 行业→板块双重中性化 | **`67.7%`** | **`75.3%`** | `21.4%` | **`80.0%`** | `35.1%` | `0.0%` | **保留细粒度 `cs_ind_neutralize_industry`**，避免双层叠加过度压平横截面方差 |
| `ts_regbeta_if`（其中双阶连环） | `6.3%` (`3.1%`) | `2.6%` (`0%`) | `28.6%` (`21.4%`) | `0.0%` (`0%`) | `24.6%` (`5.3%`) | `22.2%` (`0%`) | **禁双阶连环**：仅允许单阶且必写 `sub(core, mul(0.45, mul(beta, vol)))` |

**机制验证结论**：`96` 条遗珠被 `rank_ic_1d < 0.015` 误杀，**100% 证实由「`61–120d` 特征窗 + `21–60d` 等权 `ts_mean` 二次末端平滑」双重低通滤波所致**（所有 96 条中位 `2sTO = 0.0181`，无一达到 `0.04`）。对比黄金窗 `Accepted [0.06, 0.10)`：其 `21–40d` 调用占比（`34.2%` vs `14.4%`）、`<=20d` 末端平滑占比（`22.2%` vs `1.0%`）和 `ts_decay_linear` 占比（`33.3%` vs `14.6%`）均显著更高，且 `rank_ic_1d` 中位达 `+0.0205`（为遗珠的 `2.2×`）。

---

## 2. 三大纯净腿高频骨架母本解剖

### 2.1 腿 C 纯快日内（5 条全量逐条解剖，`Top5_5d = +5.15%..+7.27%`）

全部 5 条腿 C 遗珠均严格零 `fin_*`、零 `ownership/etf`，且全部录得极佳的近零波高流动属性（`corr_vol ∈ [-0.147, -0.057]`、`corr_size ∈ [+0.419, +0.501]`、`corr_liq ∈ [+0.123, +0.284]`）。AST 逐条拆解如下：

| `factor_id` & 名称 | 核心指标 (`IR / ic1 / 2sTO / Top5`) | 精确输入字段 | `ts_*` 窗口链路（累计滞后） | VoV 抵消与核心经济骨架 | 原始市值加权写法（须替换） |
|---|---|---|---|---|---|
| **`F#67127`** `directional_diffusion_balance` | `1.236` / `0.0109` / `0.0207` / **`+6.55%`** | `id_vol`, `id_kurt`, `id_skew`, `cap` | `ts_mean/ts_std(85)` → `ts_mean(40)`（**`125d`**） | **峰度衰减扩散 VoV + 偏度方向平衡**：`diffuse = log1p(id_vol) / (1 + log1p(|id_kurt|))`，`cs_rank(ts_mean(diffuse, 85)) - cs_rank(ts_std(log1p(id_vol), 85))` + `0.65 * cs_rank(ts_mean(-sign(id_skew)*weight, 85))` | `cs_ind_neutralize_sector(add(cs_rank(ts_mean(relative, 40)), mul(cs_rank(cap), 0.22)))` |
| **`F#67183`** `diffusion_rank_floor` | `1.113` / `0.0103` / `0.0186` / **`+7.01%`** | `id_vol`, `id_kurt`, `cap` | `ts_mean(20)` → `ts_min(100)` → `ts_mean(35)`（**`155d`**） | **扩散下限 VoV**：20 日局部峰度衰减扩散的 100 日滚底 `ts_min(local_level, 100)` 减去 `0.9 * cs_rank(ts_std(log1p(id_vol), 100))` | `cs_ind_neutralize_sector(add(cs_rank(persistent), mul(cs_rank(cap), 0.25)))` |
| **`F#67638`** `logvol_continuous_variation_share` | `1.036` / `0.0051` / `0.0220` / **`+5.15%`** | `id_vol`, `cap` | `ts_delay(1)` → `ts_mean(100)` → `ts_mean(45)`（**`145d`**） | **一阶自相关连续能量占比**：`ts_mean(logged * ts_delay(logged, 1), 100) / ts_mean(logged^2, 100)` 衡量连续扩散占比（剔除孤立跳跃脉冲），叠加 `0.35 * cs_rank(ts_mean(logged, 100))` | `cs_ind_neutralize_sector(add(cs_rank(persistent), mul(cs_rank(cap), 0.28)))` |
| **`F#67126`** `diffusion_execution_quality` | `1.034` / `0.0073` / `0.0179` / **`+7.27%`** | `id_vol`, `id_kurt`, `id_smart_vwap_ratio`, `vwap`, `high`, `low`, `cap` | `ts_mean/ts_std(90)` → `ts_mean(45)`（**`135d`**） | **峰度衰减扩散 VoV + 聪明钱 VWAP 执行折价**：上述 VoV 扩散骨架 + `0.55 * cs_rank(ts_mean(clip(vwap*(1 - id_smart_vwap_ratio)/(high - low), -0.5, 0.5), 90))` | `cs_ind_neutralize_sector(add(cs_rank(persistent), mul(cs_rank(cap), 0.23)))` |
| **`F#67109`** `intraday_diffusion_continuity` | `0.928` / `0.0050` / `0.0182` / **`+6.99%`** | `id_vol`, `id_kurt`, `cap` | `ts_mean/ts_std(80)` → `ts_mean(40)`（**`120d`**） | **纯峰度衰减扩散 VoV 母本**：`cs_rank(ts_mean(log1p(id_vol)/(1+log1p(|id_kurt|)), 80)) - 0.85 * cs_rank(ts_std(log1p(id_vol), 80))` | `cs_ind_neutralize_sector(add(cs_rank(ts_mean(relative, 40)), mul(cs_rank(cap), 0.24)))` |

#### 腿 C Wave 5 中频复活结构建议（仅作 LLM 提示词机制描述，严禁手写提交）
1. **核心反直觉机制提炼**：5 条顶级腿 C 遗珠全部**正向利用 `log1p(id_vol)`**（而非被禁用的 `-id_vol`），通过 `1 / (1 + log1p(|id_kurt|))` 惩罚跳跃型厚尾、再减去 `ts_std(log1p(id_vol))` 或求一阶自相关连续能量占比，分离出「**平稳、低跳跃、有持续机构承接的连续日内扩散活跃度**」。该机制天然带正流动性、低波动暴露且不伤多头凸性（`Top5 +5.15%..+7.27%`）。
2. **窗长压缩至 `2sTO ∈ [0.05, 0.12]` 的精确改造原则**：
   - 将特征窗从 `80–100d` 压缩至 **`15–25d`**（自相关连续能量占比与 VoV 标准差取 `15–20d` 即可稳健估计）；
   - **砍掉末端 `35–45d` 二次等权 `ts_mean`**，改为单级 **`10–15d` `ts_decay_linear`**（或 `15–20d` 特征窗直出配 `5–10d` `ts_decay_linear`），把累计滞后从 `120–155d` 砍至 **`20–30d`**；
   - **彻底剔除线性加法 `+ 0.22..0.28 * cs_rank(cap)`**，在提示词中要求用 **`mul(quality, sqrt(cs_rank(circ_cap)))`** 或 **`mul(quality, add(0.5, mul(0.5, cs_rank(circ_cap))))`** 配合单层 **`cs_ind_neutralize_industry`**（而非行业+板块双层压平），以释放 `rank_ic_1d >= 0.018` 与 `corr_liq >= +0.08`。

---

### 2.2 腿 B 零重叠 `alpha_c`（14 条机制归类与 57 条去重撞车簇结构对比）

全部 14 条腿 B 遗珠经 AST 字段组纯度守卫检验为 **100% 零 `fin_*`、零 `id_*`、零 `ownership/etf`**。按底层经济机制清晰归为 **3 大母本骨架**（B1 含 2 个子型）：

| 机制母本 | 因子数量与清单 | 中位 `IR` / `Top5_5d` | 中位 `cvol / cliq` | 中位 `2sTO` / 累计滞后 | 核心经济机制（AST 提炼） |
|---|---|---:|---:|---:|---|
| **B1：基准相对占空比 / 广度 & 股息底确认** (`6` 条) | **B1a 占空比/广度（4 条）**：`F#66661`, `F#67511`, `F#67485`, `F#67403`<br>**B1b 相对底×股息（2 条）**：`F#67239`, `F#67215` | **`1.248`** / **`+4.84%`** *(B1a)*<br>`0.992` / `+2.81%` *(B1b)* | **`-0.066`** / `+0.191`<br>`-0.077` / **`+0.212`** | `0.0263` / `187.5d`<br>`0.0216` / `162.5d` | 以 `relative = close / bench_close` 剥离大盘 Beta，计算相对近高点占空比（`where(gt(relative/ts_max, 0.98), 1, 0)`）或周度正收益广度（`ts_mean(sign(ts_ret(relative, 5)), 120)`），**减去**滞后总涨幅与 `turnover_rate_f` 换手关注度（或与 `ts_rank(dv_ratio, 120)` 取 `min` 合取确认）。 |
| **B2：估值隐含盈利/利润率静默修正** (`4` 条) | `F#66524`, `F#67512`, `F#67605`, `F#67541` | `0.964` / `+0.84%` | `-0.134` / `+0.189` | `0.0301` / `72.5d` | **零 `fin_*` 代理盈利修正**：用 `1/pe_ttm`、`cap/pe_ttm` 或 `ps_ttm/pe_ttm`（隐含净利率）的 `120d` 变动作为盈利上修代理，**减去**近期 `35–40d` 相对涨幅与 `turnover_rate_f` 拥挤度，捕捉「盈利已上修但市场尚未拥挤追涨」的静默差。 |
| **B3：销收/股息估值折价 × 净化机构资金流** (`4` 条) | **`F#67520`**, `F#67281`, **`F#67549`**, `F#67430` | `1.081` / **`+5.21%`** | `-0.127` / `+0.133` | `0.0128` / `132.5d` | 以 `1/ps_ttm`、`pb/ps_ttm`（隐含销账率）或 `dv_ttm * pe_ttm`（隐含派息率）为估值底座，叠加机构大单流（`mf_main_net_amount/amount`、`mf_buy_lg - mf_sell_lg`）；其中 **`F#67520` 是 14 条中唯一零线性尾接的极品**（以 `ts_min(ts_mean(amount, 20), 80)` 做原生流动性地板）。 |

#### 腿 B 14 条遗珠 vs `57` 条去重撞车簇（含 `22` 条腿 B 慢窗撞车）的结构差异诊断

| 对比维度 | 腿 B 14 条遗珠 | 腿 B 慢窗去重撞车簇 (`n=22`) | 全部 `57` 条去重撞车簇 | 差异与 Wave 5 破局含义 |
|---|---:|---:|---:|---|
| 最大窗口 `>= 61d` 占比 | `100.0%` | `100.0%` | `96.5%` | 两者都被锁死在慢窗；**脱离撞车的第一杠杆是将窗长从 `120d` 压到 `10–25d`** |
| 双级平滑占比 / `ts_decay_linear` 占比 | `100.0%` / `0.0%` | `90.9%` / `0.0%` | `89.5%` / `3.5%` | 慢窗去重池 **`0%` 用 `ts_decay_linear`**，中频衰减天然低相关 |
| `ts_regbeta_if` 使用占比 | `28.6%`（集中于 B3） | **`45.5%`** | `24.6%` | 撞车簇高度扎堆 `regbeta` 残差化慢窗大单（`amount/bench_amount/mf_buy_elg/lg`） |
| 核心字段偏好 | `bench_close (8)`, `ps_ttm (5)`, `turnover_rate_f (5)`, `pe_ttm (4)`, `dv_ratio (2)` | `cap (16)`, `amount (12)`, `bench_amount (4)`, `mf_buy_elg/lg (4)` | — | **B1（相对占空比/周广度−拥挤度）与 B2（估值隐含净利率静默修正）**在去重撞车簇中极稀缺 |
| 线性 `vol` / `cap` 尾接占比 | `64.3%` / `92.9%` | `31.8%` / `72.7%` | `22.8%` / `86.0%` | 腿 B 遗珠需在 Wave 5 剥除 `add(edge, control)` 线性尾接，改为 **`F#67520` 式流动性地板 + `sqrt(cs_rank(circ_cap))` 乘法加权** |

---

### 2.3 腿 A 慢基本面（77 条全量字段统计与 Top 15 结构解剖）

全 77 条腿 A 遗珠中位 `IR = 1.250`、`2sTO = 0.0177`、`corr_vol = -0.11`、`corr_liq = +0.24`，全部通过了零 `id_*` 纯度检验。

#### (1) 全 77 条腿 A 高频字段与基本面组合统计

- **Top 12 单字段频次**：`fin_ocf_ttm (52, 67.5%)`、`fin_total_assets (50, 64.9%)`、`cap (49, 63.6%)`、`circ_cap (41, 53.2%)`、`fin_revenue_ttm (30, 39.0%)`、`fin_net_profit_ttm (22, 28.6%)`、`fin_profit_dedt_ttm (20, 26.0%)`、`free_cap (17, 22.1%)`、`close (17, 22.1%)`、`fin_money_cap (16, 20.8%)`、`fin_gross_margin (12, 15.6%)`、`fin_cur_assets (11, 14.3%)` / `fin_cur_liab (10, 13.0%)` / `fin_capex_ttm (10, 13.0%)`。
- **Top 8 基本面共现字段对**：`fin_ocf_ttm + fin_total_assets (34)`、`fin_net_profit_ttm + fin_ocf_ttm (22)`、`fin_revenue_ttm + fin_total_assets (18)`、`fin_net_profit_ttm + fin_total_assets (16)`、`fin_money_cap + fin_revenue_ttm (13)`、`fin_ocf_ttm + fin_revenue_ttm (13)`、`fin_gross_margin + fin_revenue_ttm (12)`、`fin_cur_assets + fin_cur_liab (10)`。
- **高频组合算子骨架**：`min(cs_rank(pillar1), cs_rank(pillar2))` 双柱合取确认（`37.7%`）+ `cs_ind_neutralize_industry` 细行业内对比（`75.3%` 双重中性化）+ 估值分母锚（`cap` / `cap + fin_total_liab` 企业价值 / `ts_mean(cap, 120)`）。

#### (2) 按经济主题聚类：真正跑出最高 `IR` 与 `Top5` 的 2022 熊市防御新正交维度

| 主题集群 | 因子数 | 代表 Top 遗珠 | 中位 **`IR`** | 中位 **`Top5_5d`** | 中位 `cvol` | 中位 `cliq` | 中位 `2sTO` | 核心经济机制（Wave 5 熊市防御价值） |
|---|---:|---|---:|---:|---:|---:|---:|---|
| **A2：毛利率定价权 × 经营杠杆** | `13` | `F#67122` (`2.396`), `F#67234` (`2.022`), `F#67478` (`1.998`), `F#67495` (`1.885`), `F#67529` (`1.847`) | **`1.502`** | **`+4.72%`** | `-0.119` | `+0.232` | `0.0178` | **`min(ts_delta(扣非净利率), ts_delta(毛利率))` + `毛利润 / EV`**：2022 通胀与需求收缩期，唯独具备上游定价权与经营杠杆弹性的龙头守住盈利预期。 |
| **A3：现金背书研发 / 资本开支期权** | `12` | `F#67231` (`1.813, Top5 +6.01%`), `F#66806`, `F#67262`, `F#66776`, `F#67308` | `1.267` | `+3.97%` | **`-0.092`** | **`+0.271`** | `0.0149` | **`(OCF - RD/CapEx) / Assets` + `min(RD/Cap, 扣非ROA增量)`**：区分「自造血高研发真成长」与「烧钱讲故事伪成长」，天然大盘高流动且抗熊市杀估值。 |
| **A4：现金转换与应计下限防御** | `34` | `F#66516` (`1.996`), `F#66539` (`1.973`), `F#66484` (`1.877`), `F#67049` (`1.874`), `F#66614` (`1.800`) | `1.217` | `+2.84%` | `-0.118` | `+0.250` | `0.0167` | `(OCF - NetProfit)/Assets` 应计差与 `OCF / EV`；数量最多（44%），与既有 `F#67524` 重叠度较高，Wave 5 不再重复堆量。 |
| **A1：营运资本释放 × 现金收益率** | `10` | `F#67232` (`2.247`), `F#67091` (`2.207`), `F#67480` (`2.054`), `F#67072` (`1.895`), `F#66360` | `1.159` | `+2.53%` *(Top 4 达 `+4.60%`)* | **`-0.093`** | `+0.230` | `0.0204` | **`noncash_wc = fin_cur_assets - fin_money_cap - fin_cur_liab`**，以 **`min(-ts_delta(noncash_wc/rev), 营收增长)` + `OCF/Cap`** 识别「应收/存货周转释放现金支撑扩张」的高议价供应链龙头。 |
| **A5：其他基本面质量** | `8` | `F#67307`, `F#66784`, `F#67287` | `1.169` | `+3.40%` | `-0.107` | `+0.226` | `0.0204` | 资产负债表缓冲与相对趋势追赶。 |

#### (3) 腿 A Top 15 遗珠 AST 精确解剖表

| 排名 | `factor_id` & 名称 | 主题 | `IR` / `Top5_5d` / `ic1` | 最大窗 / 末平滑 / 滞后 | 核心字段组合 | 关键结构特征（Wave 5 需改造点） |
|---:|---|---|---:|---:|---|---|
| 1 | **`67122`** `gross_profit_operating_leverage` | A2 | `2.396` / `+5.86%` / `0.0142` | `120` / `35` / `120` | `fin_profit_dedt_ttm`, `fin_gross_margin`, `fin_revenue_ttm`, `fin_total_liab`, `cap`, `circ_cap` | `min(dedt_margin_chg, gm_chg)` + `GP/EV`；差 `ic1` 仅 `0.0008`，去 `35d` `ts_mean` 改 `10-20d` 动态估值分母重定价即可过门 |
| 2 | **`67232`** `working_capital_release_efficiency` | A1 | `2.247` / `+4.60%` / `0.0114` | `120` / `40` / `120` | `fin_cur_assets`, `fin_cur_liab`, `fin_money_cap`, `fin_revenue_ttm`, `fin_ocf_ttm`, `fin_total_assets` | `min(-delta(NWC/rev), rev_delta/assets)` + `OCF/cap`；含 `+0.36*rank(circ_cap)` 需转乘法 |
| 3 | **`67091`** `working_capital_funded_expansion` | A1 | `2.207` / `+4.99%` / `0.0108` | `120` / `40` / `120` | `fin_cur_assets`, `fin_cur_liab`, `fin_money_cap`, `fin_revenue_ttm`, `fin_revenue_yoy`, `fin_ocf_ttm` | `min(rev_yoy, -delta(NWC/rev))` + `OCF/cap`；同上，用 `free_cap` 线性尾接需转乘法 |
| 4 | **`67480`** `working_capital_cash_release_2` | A1 | `2.054` / `+4.12%` / `0.0109` | `120` / `60` / `180` | `fin_cur_assets`, `fin_cur_liab`, `fin_money_cap`, `fin_revenue_ttm`, `fin_ocf_ttm`, `cap` | 双级滞后 `180d`（`ts_mean(cap, 120)` + `ts_mean(relative, 60)`）严重压低 `ic1` |
| 5 | **`67234`** `pricing_power_sales_resilience` | A2 | `2.022` / `+5.83%` / `0.0114` | `120` / `35` / `120` | `fin_gross_margin`, `fin_revenue_ttm`, `fin_revenue_yoy`, `cap`, `free_cap` | `min(gm_delta, min(rev_yoy, delay(rev_yoy)))` + `rev/cap`；连续两期增速地板防业绩单季脉冲 |
| 6 | **`67478`** `organic_margin_operating_leverage` | A2 | `1.998` / `+5.32%` / `0.0105` | `120` / `60` / `120` | `fin_profit_dedt_ttm`, `fin_revenue_ttm`, `cap`, `circ_cap` | `min(dedt_margin_delta, rev_ret)` + `rev/cap`；末端 `60d` 平滑过重 |
| 7 | **`66516`** `cash_conversion_downside_resilience` | A4 | `1.996` / `+4.85%` / `0.0078` | `120` / `60` / `180` | `fin_ocf_ttm`, `fin_net_profit_ttm`, `fin_total_assets`, `circ_cap` | `ts_min(cash_roa, 120) - 0.5*ts_std(cash_roa, 120)` 基本面 VoV 抵消 + `60d` 末平滑 |
| 8 | **`66539`** `cash_backing_peer_persistence` | A4 | `1.973` / `+3.96%` / `0.0069` | `120` / `60` / `120` | `fin_ocf_ttm`, `fin_net_profit_ttm`, `fin_total_assets`, `circ_cap` | 细行业内现金转换与现金 ROA 合取 `120d + 60d` 双长窗平滑 |
| 9 | **`67072`** `working_capital_release_quality_2` | A1 | `1.895` / `+2.57%` / `0.0093` | `120` / `40` / `120` | `fin_cur_assets`, `fin_cur_liab`, `fin_money_cap`, `fin_ocf_ttm`, `fin_revenue_ttm` | `NWC` 释放 + 现金利润率 `OCF/rev` + `OCF/cap` |
| 10 | **`67495`** `gross_profit_conversion_acceleration` | A2 | `1.885` / `+4.72%` / `0.0102` | `120` / `50` / `170` | `fin_gross_margin`, `fin_profit_dedt_ttm`, `fin_revenue_ttm`, `cap`, `circ_cap` | 扣非净利率/毛利率转化效率提升（费用率收缩）+ `GP/ts_mean(cap, 120)` |
| 11 | **`66484`** `cash_conversion_floor` | A4 | `1.877` / `+3.40%` / `0.0097` | `120` / `60` / `120` | `fin_ocf_ttm`, `fin_net_profit_ttm`, `fin_total_assets`, `circ_cap` | `min(ts_min(conversion, 120), ts_mean(cash_roa, 60))` 现金下限双合取 |
| 12 | **`67049`** `enterprise_accrual_resilience` | A4 | `1.874` / `+4.24%` / `0.0100` | `100` / `35` / `100` | `fin_ocf_ttm`, `fin_net_profit_ttm`, `fin_money_cap`, `fin_total_assets`, `fin_total_liab`, `cap` | 企业价值口径 `OCF / (cap + liab - money_cap)` + `cash/liab - accruals/assets` |
| 13 | **`67529`** `gross_margin_asset_turnover_balance` | A2 | `1.847` / **`+6.26%`** / `0.0132` | `120` / `55` / `175` | `fin_gross_margin`, `fin_revenue_ttm`, `fin_total_assets`, `fin_equity`, `cap`, `circ_cap` | 杜邦拆解 `min(delta(资产周转率), delta(毛利率))` + `毛利/资产` + `B/P`（全表最高 `Top5`） |
| 14 | **`67231`** `cash_backed_research_option` | A3 | `1.813` / **`+6.01%`** / `0.0103` | `120` / `40` / `120` | `fin_rd_exp_ttm`, `fin_ocf_ttm`, `fin_profit_dedt_ttm`, `fin_total_assets`, `cap`, `free_cap` | `min(RD/cap, delta(dedt_ROA))` + `(OCF - RD)/assets` 研发自造血期权 |
| 15 | **`66614`** `cash_productivity_accrual_filter` | A4 | `1.800` / `+4.13%` / `0.0070` | `120` / `50` / `170` | `fin_ocf_sq`, `fin_ocf_ttm`, `fin_net_profit_ttm`, `fin_total_assets`, `circ_cap` | 单季 `fin_ocf_sq/assets` 持续性 + TTM 现金盈余双滤波 |

---

## 3. Wave 5 反饱和蓝图预演（覆盖 Wave 4 之后仍未触及的 3 大低饱和正交方向）

在 [`v2-m2-wave4-calibrated-cli.md`](./v2-m2-wave4-calibrated-cli.md) 的 8 条 Wave 4 路线（W4-01 通用现金流防御、W4-02 F9 墓碑软惩罚、W4-03 股息大单、W4-04 纯大单、W4-05 两融逆向、W4-06 治理/PEAD 基础事件、W4-07 日内偏度/上下行量 VoV、W4-08 日内×基准流动）之外，结合本次 96 条遗珠 AST 解剖与 57 条去重饱和图谱，明确列出 **3 个 Wave 4 尚未覆盖、去重冲突最低、直接面向 `2sTO ∈ [0.05, 0.12]` 中频复活的 Wave 5 优先正交方向**：

### 方向 1（腿 A 新维）：营运资本释放 × 毛利率定价权 × 研发自造血「中频价量重定价版」
- **为何在 Wave 4 之外且低饱和**：W4-01 聚焦常规 `OCF / 扣非 / 股息` 现金流防御，W4-02 聚焦 F9 低价困境软惩罚；而本次 AST 解剖发现腿 A 遗珠中 **`IR` 与 `Top5` 断层领先的三大正交会计维度**——**A1 营运资本释放（`fin_cur_assets - fin_money_cap - fin_cur_liab` / 营收）**、**A2 毛利率定价权×杜邦资产周转双升（`F#67122`, `F#67529` `Top5 +6.26%`）**、**A3 现金背书研发期权（`F#67231` `Top5 +6.01%`）**——在三波均因 `120d + 35..60d` 双重平滑被锁死在 `2sTO ~ 0.017`，在 `[0.05, 0.12]` 中频带完全空白！
- **Wave 5 LLM 提示词机制设计要点**：
  - 慢频财报变化仅保留单次财报差分（不做 `60d` 二次等权 `ts_mean`），**改用 `10–25d` 每日动态估值分母（`cap` / `cap + fin_total_liab`）与 `10–20d` 相对量价确认（`close/bench_close` 回调承接或 `turnover_rate_f` 静默换手）驱动中频重定价**，以单级 `10–15d` `ts_decay_linear` 锁 `2sTO ∈ [0.05, 0.12]`；
  - 保留 `min(cs_rank(a), cs_rank(b))` 合取双柱确认与单层 `cs_ind_neutralize_industry`，以 **`mul(quality, sqrt(cs_rank(circ_cap)))`** 彻底替换 Wave 1/2 线性市值尾接。

### 方向 2（腿 C 新维）：日内「峰度衰减连续扩散 VoV + 自相关连续能量占比」中频复活版
- **为何在 Wave 4 之外且低饱和**：W4-07 主攻 `id_skew / id_down_vol_share / id_vol_share_first30m/last30m` 行为微观结构，W4-08 主攻 `id_* × bench_amount` 基准流动性；两者均**尚未覆盖**腿 C 5 条顶级遗珠（`F#67127 / 67183 / 67126 / 67638 / 67109`，全员 `Top5 +5.15%..+7.27%`）所独有的 **「正向 `log1p(id_vol)` 峰度衰减连续扩散 VoV」与「一阶自相关连续能量占比（`F#67638`）」** 机制！同时避开了已高度饱和（`66.7%` 撞车率）的 `2sTO < 0.04` 慢窗日内红海。
- **Wave 5 LLM 提示词机制设计要点**：
  - 明确区分被禁用的 `-id_vol` 与本次解剖证实的**正向峰度衰减连续扩散**（`log1p(id_vol) / (1 + log1p(|id_kurt|))` 减 `ts_std(log1p(id_vol))`，以及 `ts_mean(logged * ts_delay(logged, 1), w) / ts_mean(logged^2, w)` 连续能量占比），可叠加 `id_smart_vwap_ratio` 执行优势或 `id_path_efficiency` 路径效率；
  - 强制压缩 `80–100d` 特征窗至 **`15–25d`**、以 **`10–15d` `ts_decay_linear`** 替代 `35–45d` 末端 `ts_mean`，并用 **`mul(quality, sqrt(cs_rank(circ_cap)))`** 替换原 `+ 0.22..0.28 * cs_rank(cap)` 线性尾接。

### 方向 3（腿 B 零重叠 `alpha_c` 蓝海）：零撞车事件供给锁定 × 相对占空比/隐含盈利静默修正中频融合
- **为何在 Wave 4 之外且低饱和**：
  - 一方面，Offline-2 已证明 **`event + cap_val + ohlcv` 簇全三波去重撞车率为 `0.0%`**（唯一零撞车蓝海），Wave 4 仅分配了 W4-06 单个基础事件槽位，尚未探索**「供给收缩事件（回购 `evt_repurchase_amount_90d`、解禁真空 `evt_float_ratio_30d/90d`、股东户数筹码收敛 `evt_holder_num_chg`、质押缓解 `evt_pledge_ratio`）× 腿 B1 基准相对高位占空比/周广度或腿 B2 估值隐含净利率静默修正」**的跨维度中频交互；
  - 另一方面，腿 B 遗珠独有的 **B1（`close/bench_close` 近高占空比/周正广度减去换手关注度）** 与 **B2（`ps_ttm/pe_ttm` 隐含净利率修正减去静默关注度）** 在 `57` 条慢窗去重池中几乎未被占满，且 Wave 4 8 路中无一覆盖 B1/B2 骨架。
- **Wave 5 LLM 提示词机制设计要点**：
  - 严格保持零 `fin_*`、零 `id_*` 纯度（纯腿 B `alpha_c`），优先组合 **`event, benchmark, cap_valuation, ohlcv`**（零重叠于 W4-03/04/05 的 `flow_margin`）；
  - 将原 B1/B2 的 `120d + 35..60d` 双级平滑压缩至 **`15–25d` 基准占空比/周广度 + `10–15d` `ts_decay_linear`**；
  - **彻底弃用原 B1/B2 的线性 `control = w1*rank(cap) + w2*risk` 尾接**，改用 **`F#67520` 式原生流动性下限（`ts_min(ts_mean(amount, 10), 20)`）+ 乘法 `sqrt(cs_rank(circ_cap))` + `where` 条件掩码** 锁定 `2sTO ∈ [0.05, 0.12]`、`corr_vol ∈ [-0.15, +0.10]`、`corr_liq >= +0.08`。

---

## 4. 离线验证与复现命令

```bash
# 1. 重新执行 100% 离线 AST 解剖（仅读取本地 Arena 4 样本内 dumps，零 qworker）
uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
  python scripts/dissect_96_gems_ast.py --out scratch/m2_96gems_ast_dissection.json

# 2. 运行离线静态检查与全量 pytest 回归套件
uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
  ruff check --no-cache scripts/dissect_96_gems_ast.py tests/test_96gems_ast_dissection.py && \
uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
  pytest -q tests/
```
