# Alpha 侧 `v2` 双分支合入 `main` 前自动化卫生与脱敏预检报告（Offline-6）

- **生成时间（UTC）**：`2026-12-27T10:01:56Z`
- **基准分支**：`origin/main` (`0067051`)
- **受检分支（严格双分支只读隔离）**：`yizhenfei/alpha-wave2b-stage1` (`78a0999`, `+15` commits)、`yizhenfei/alpha-v2-m1-m2-audit` (`877b565`, `+15` commits)
- **总判定状态**：**`WARN`**（硬门禁全 PASS；仅历史共享验收文档存在非阻断 `WARN` 提示，详见 §5）
- **离线安全声明**：由 [`scripts/check_alpha_branch_hygiene.py`](../../scripts/check_alpha_branch_hygiene.py) 100% 离线只读执行；零 `qworker`、零 `qsuite` 写操作、零 `git log --all`、零触碰其他成员分支或 `alpha-v2-m1-m2-audit` 工作目录。

---

## 1. 预检门禁总览（PASS / WARN / FAIL 诊断表）

| 门禁项 | 状态 | 精确诊断摘要 |
|---|---|---|
| 1. 双分支合入冲突面（共同修改文件分歧数） | **PASS** | 共同修改 63 份（共同祖先 45 + cherry-pick 完全一致 18），分歧冲突文件 = 0 |
| 2. `.qsuite.toml` 零改动硬断言 | **PASS** | 2/2 分支相对 `origin/main` diff 严格为空 |
| 3a. PR #256 快照递归零 `"eval"` 键守卫 | **PASS** | 5 份快照总计 0 个 `"eval"` 键 |
| 3b. `configs/factor_sets/*.json` 盲态与防双扣合规 | **PASS** | 18/18 通过；Wave 2A 后 FS#78+ 配置 9 份全部零 `round_trip_cost_bps` |
| 3c. Combine / 报告 / 脚本零 `>= 2025-01-01` 实测 OOS 泄露 | **PASS** | 扫描 62 份文件，未白名单疑似 OOS 泄露 = 0 |
| 4a. 代码/测试/配置脱敏与零凭证硬门禁（`scripts/`, `tests/`, `configs/`） | **PASS** | 扫描 66 份文件：个人绝对路径 = 0，明文凭证 = 0，TI600 白名单引用文件 = 13 |
| 4b. 实验文档脱敏提示扫描（`docs/experiments/*.md`，非阻断 WARN） | **WARN** | 扫描 18 份文档：明文凭证 = 0，历史验收文档含本机 CLI 路径提示 = 2 份（合入后可统一脱敏，当前保留以维持 0 冲突） |

---

## 2. 双分支合入路径、Cherry-Pick 重叠与冲突面分析

| 分支 | HEAD | 相对 `origin/main` 共同祖先 | 新增 Commit 数 | 变更文件总数 |
|---|---|---|---:|---:|
| `yizhenfei/alpha-wave2b-stage1` | `78a0999` | `0067051` (`direct=True`) | `15` | `71` |
| `yizhenfei/alpha-v2-m1-m2-audit` | `877b565` | `0067051` (`direct=True`) | `15` | `81` |

- **双分支分叉共同祖先（`git merge-base`）**：`bee54ba`（`docs(wave2a): complete Alpha-side PR #255/#257 acceptance and create arena #4`）
- **共同修改文件总计**：`63` 份 = 分叉前共同祖先完全一致 **`45` 份** + 分叉后已 cherry-pick 字节完全一致 **`18` 份** + 内容分歧冲突 **`0` 份**
- **`yizhenfei/alpha-wave2b-stage1` 独有文件（`8` 份）**：`docs/experiments/v2-alpha-qa-and-forensics-checklist.md`, `docs/experiments/v2-m2-96gems-ast-playbook.md`, `docs/experiments/v2-m2-wave4-calibrated-cli.md`, `scripts/audit_v2_m2_wave4.py`, `scripts/dissect_96_gems_ast.py`, `tests/test_96gems_ast_dissection.py`, `tests/test_wave4_audit_harness.py`, `tests/test_wave4_cli_and_forensics.py`
- **`yizhenfei/alpha-v2-m1-m2-audit` 独有文件（`18` 份）**：`configs/combines/v2_bl3_icir_10d_emb11_pn_ss_lb60_s50.json`, `configs/combines/v2_bl3_icir_20d_emb21_pn_ss_lb60_s35.json`, `configs/combines/v2_bl3_icir_20d_emb21_pn_ss_lb60_s50.json`, `configs/combines/v2_m2_w1_eqrank_pn_ss_lb60_s55.json`, `configs/combines/v2_m2_w2_eqrank_pn_ss_lb60_s40.json`, `configs/factor_sets/v2_bl3_cross_20d_v1.json`, `configs/factor_sets/v2_bl3_sleeve_fund_20d_v1.json`, `configs/factor_sets/v2_bl3_sleeve_intraday_lgcap_v1.json`, `configs/factor_sets/v2_m2_w1_cross_balanced_v1.json`, `configs/factor_sets/v2_m2_w1_sleeve_flow_event_ortho_v1.json`, `configs/factor_sets/v2_m2_w1_sleeve_fund_lgcap_lowto_v1.json`, `configs/factor_sets/v2_m2_w2_cross_balanced_v2.json`, `configs/factor_sets/v2_m2_w2_sleeve_flow_event_ortho_v2.json`, `configs/factor_sets/v2_m2_w2_sleeve_fund_sweetspot_v1.json`, `docs/experiments/v2-backlog3-multi-horizon-and-m2-map.md`, `docs/experiments/v2-m2-wave1-study24-integration.md`, `docs/experiments/v2-m2-wave2-study24-integration.md`, `scripts/audit_v2_m2_gap_map.py`

### 2.1 分叉后已 Cherry-Pick 完全一致的提交（零冲突确认）

- `docs(v2-m2): audit Wave 1 (proposals 10..17), verify PR #256 watermark closure, and draft Wave 2 8-way plan`
- `docs(v2-m2): complete Wave 2 (proposals 18..25) audit, PR #256 3rd watermark check, and Wave 4 notes`
- `docs(v2-m2): complete Wave 3 (proposals 26..33) audit, PR #256 4th watermark check, and Wave 4 8-slot plan`
- `docs(wave2b): complete Alpha-side Stage 1 acceptance, PR #256 baseline snapshot, and Arena 4 pilot proposal #1`
- `docs(wave2b): complete Stage 2 acceptance, PR #256 post-run watermark audit, and 8-way v2-M2 Wave 1 draft`
- `test+docs(v2-m2): add offline PR #256 audit pytest suite (27/27) and 3-wave 4,160-candidate forensics`

### 2.2 推荐线性合入顺序

- 1. 待 `yizhenfei/alpha-v2-m1-m2-audit` 在途 Study 24 实验（N9/N10）收口后，率先将其快进/线性合入 `origin/main`（包含共同祖先 `bee54ba`、全部 Study 24 集成与 BL3/Wave1/Wave2 因子集）；
- 2. 随后将 `yizhenfei/alpha-wave2b-stage1` 独有提交（Offline-3/4/5/6 工具、CLI 速查卡与 pytest 回归套件）线性 rebase 或无冲突 merge 至新 `main`（两分支共同修改的 63 份文件 100% 字节一致，冲突面为 0）；
- 3. 若需在 `yizhenfei/alpha-v2-m1-m2-audit` 收口前先行将离线 QA/单测工具合入 `main`，亦可反向先合 `yizhenfei/alpha-wave2b-stage1` 再由 `yizhenfei/alpha-v2-m1-m2-audit` 线性 rebase（因 0 份分歧冲突文件，正反顺序均零内容冲突）。

---

## 3. `.qsuite.toml` 零改动硬断言

| 分支 | 状态 | 相对 `origin/main` Diff 字节数 |
|---|---|---:|
| `yizhenfei/alpha-wave2b-stage1` | **PASS** | `0` |
| `yizhenfei/alpha-v2-m1-m2-audit` | **PASS** | `0` |

---

## 4. 盲态零样本外数据与 PR #256 快照守卫

### 4.1 PR #256 元数据快照递归零 `"eval"` 键校验

| 快照文件 | 来源分支 | 状态 | `"eval"` 键计数 |
|---|---|---|---:|
| `docs/experiments/data/v2_m2_wave1_pr256_audit_snapshot.json` | `yizhenfei/alpha-wave2b-stage1` | **PASS** | `0` |
| `docs/experiments/data/v2_m2_wave2_pr256_audit_snapshot.json` | `yizhenfei/alpha-wave2b-stage1` | **PASS** | `0` |
| `docs/experiments/data/v2_m2_wave3_pr256_audit_snapshot.json` | `yizhenfei/alpha-wave2b-stage1` | **PASS** | `0` |
| `docs/experiments/data/wave2b_pr256_postrun_snapshot.json` | `yizhenfei/alpha-wave2b-stage1` | **PASS** | `0` |
| `docs/experiments/data/wave2b_pr256_prerun_snapshot.json` | `yizhenfei/alpha-wave2b-stage1` | **PASS** | `0` |

### 4.2 `configs/factor_sets/*.json` 盲态截止日与防双扣校验

| 配置文件 | 分支 | 代际分类 | 含 `round_trip_cost_bps` | 状态 | 说明 |
|---|---|---|---|---|---|
| `configs/factor_sets/v2_bl2_sleeve_flow_event_v1.json` | `yizhenfei/alpha-wave2b-stage1` | Wave 2A 前 (FS#69-77) | `True` | **PASS** | legacy pre-Wave 2A config retains round_trip_cost_bps=35.0 |
| `configs/factor_sets/v2_bl2_sleeve_fund_v1.json` | `yizhenfei/alpha-wave2b-stage1` | Wave 2A 前 (FS#69-77) | `True` | **PASS** | legacy pre-Wave 2A config retains round_trip_cost_bps=35.0 |
| `configs/factor_sets/v2_bl2_sleeve_intraday_v1.json` | `yizhenfei/alpha-wave2b-stage1` | Wave 2A 前 (FS#69-77) | `True` | **PASS** | legacy pre-Wave 2A config retains round_trip_cost_bps=35.0 |
| `configs/factor_sets/v2_bl2_sleeve_pv_v1.json` | `yizhenfei/alpha-wave2b-stage1` | Wave 2A 前 (FS#69-77) | `True` | **PASS** | legacy pre-Wave 2A config retains round_trip_cost_bps=35.0 |
| `configs/factor_sets/v2_bl3_cross_20d_v1.json` | `yizhenfei/alpha-v2-m1-m2-audit` | Wave 2A 后 (FS#78+) | `False` | **PASS** | 合规（无双扣） |
| `configs/factor_sets/v2_bl3_sleeve_fund_20d_v1.json` | `yizhenfei/alpha-v2-m1-m2-audit` | Wave 2A 后 (FS#78+) | `False` | **PASS** | 合规（无双扣） |
| `configs/factor_sets/v2_bl3_sleeve_intraday_lgcap_v1.json` | `yizhenfei/alpha-v2-m1-m2-audit` | Wave 2A 后 (FS#78+) | `False` | **PASS** | 合规（无双扣） |
| `configs/factor_sets/v2_m15_balanced_quota_v1.json` | `yizhenfei/alpha-wave2b-stage1` | Wave 2A 前 (FS#69-77) | `True` | **PASS** | legacy pre-Wave 2A config retains round_trip_cost_bps=35.0 |
| `configs/factor_sets/v2_m15_fs67_parity_v1.json` | `yizhenfei/alpha-wave2b-stage1` | Wave 2A 前 (FS#69-77) | `True` | **PASS** | legacy pre-Wave 2A config retains round_trip_cost_bps=35.0 |
| `configs/factor_sets/v2_m15_relax_size_v1.json` | `yizhenfei/alpha-wave2b-stage1` | Wave 2A 前 (FS#69-77) | `True` | **PASS** | legacy pre-Wave 2A config retains round_trip_cost_bps=35.0 |
| `configs/factor_sets/v2_m1_noquota_v1.json` | `yizhenfei/alpha-wave2b-stage1` | Wave 2A 前 (FS#69-77) | `True` | **PASS** | legacy pre-Wave 2A config retains round_trip_cost_bps=35.0 |
| `configs/factor_sets/v2_m1_quota_v1.json` | `yizhenfei/alpha-wave2b-stage1` | Wave 2A 前 (FS#69-77) | `True` | **PASS** | legacy pre-Wave 2A config retains round_trip_cost_bps=35.0 |
| `configs/factor_sets/v2_m2_w1_cross_balanced_v1.json` | `yizhenfei/alpha-v2-m1-m2-audit` | Wave 2A 后 (FS#78+) | `False` | **PASS** | 合规（无双扣） |
| `configs/factor_sets/v2_m2_w1_sleeve_flow_event_ortho_v1.json` | `yizhenfei/alpha-v2-m1-m2-audit` | Wave 2A 后 (FS#78+) | `False` | **PASS** | 合规（无双扣） |
| `configs/factor_sets/v2_m2_w1_sleeve_fund_lgcap_lowto_v1.json` | `yizhenfei/alpha-v2-m1-m2-audit` | Wave 2A 后 (FS#78+) | `False` | **PASS** | 合规（无双扣） |
| `configs/factor_sets/v2_m2_w2_cross_balanced_v2.json` | `yizhenfei/alpha-v2-m1-m2-audit` | Wave 2A 后 (FS#78+) | `False` | **PASS** | 合规（无双扣） |
| `configs/factor_sets/v2_m2_w2_sleeve_flow_event_ortho_v2.json` | `yizhenfei/alpha-v2-m1-m2-audit` | Wave 2A 后 (FS#78+) | `False` | **PASS** | 合规（无双扣） |
| `configs/factor_sets/v2_m2_w2_sleeve_fund_sweetspot_v1.json` | `yizhenfei/alpha-v2-m1-m2-audit` | Wave 2A 后 (FS#78+) | `False` | **PASS** | 合规（无双扣） |

### 4.3 `configs/combines/*.json`、实验报告与脚本 `>= 2025-01-01` 扫描汇总

- 共扫描 `62` 份文件（含全部新增/修改 combine 配置、实验报告与脚本），**未白名单疑似实测 OOS 泄露 = `0`**。
- 已显式白名单归类的合法日期引用：`WHITELIST_ARENA1_SENTINEL` (`37`)、`WHITELIST_ARENA3_METADATA` (`5`)、`WHITELIST_SEG2_LOCKED` (`18`)、`WHITELIST_TIMESTAMP_OR_DOC_DATE` (`40`)。

---

## 5. 脱敏与零硬编码路径 / 凭证检查

- **硬门禁范围（`scripts/`, `tests/`, `configs/` 共 `66` 份）**：`FAIL = 0`，`WARN = 0`，**全部通过**（零个人绝对路径、零明文 API Key / Token / Bearer 凭证）。
- **TI600 共享研究环境路径白名单（`/Volumes/TI600/environments/quant`）**：在 `13` 份脚本/测试文件中出现（均为文档字符串/CLI 示例约定），已显式白名单归类。
- **实验文档提示扫描（`docs/experiments/*.md` 共 `18` 份）**：明文凭证 `FAIL = 0`，本机 CLI 路径 `WARN = 2` 份。

| 文档路径 | 来源分支 | 级别 | 命中行号 | 处置建议 |
|---|---|---|---|---|
| `docs/experiments/v2-wave2a-platform-acceptance.md` | `yizhenfei/alpha-wave2b-stage1` | **WARN** | `L5, L35` | 属双分支共享历史验收文档（记录 `which qsuite`），为保持与 `alpha-v2-m1-m2-audit` 0 冲突当前不改；两分支合入后可统一脱敏为 `~/.local/bin/qsuite` |
| `docs/experiments/v2-wave2b-stage1-acceptance.md` | `yizhenfei/alpha-wave2b-stage1` | **WARN** | `L5, L35` | 属双分支共享历史验收文档（记录 `which qsuite`），为保持与 `alpha-v2-m1-m2-audit` 0 冲突当前不改；两分支合入后可统一脱敏为 `~/.local/bin/qsuite` |

---

## 6. 离线复现命令

```bash
uv run --no-sync --offline --no-cache --project /Volumes/TI600/environments/quant \
  python scripts/check_alpha_branch_hygiene.py \
  --base-ref origin/main \
  --branches yizhenfei/alpha-wave2b-stage1 yizhenfei/alpha-v2-m1-m2-audit \
  --md-out docs/experiments/v2-alpha-branch-hygiene-report.md \
  --json-out scratch/v2_alpha_branch_hygiene.json
```
