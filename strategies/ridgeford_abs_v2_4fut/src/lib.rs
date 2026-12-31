pub mod cash_balancer;
pub mod hedge_engine;
pub mod risk_budget;
pub mod roll_scheduler;
pub mod signal_adapter;
pub mod stock_allocator;
pub mod telemetry;
pub mod universe_bucket;

use qsuite_strategy_sdk::*;
use std::collections::BTreeMap;

use crate::cash_balancer::rebalance_subportfolio_cash;
use crate::hedge_engine::{
    ConstituentMatchedHedgeEngine, FixedHedgeEngine, HedgeEngine, HedgeModeKind,
    ShrunkMinVarHedgeEngine,
};
use crate::risk_budget::{DdGuardState, RiskBudgetConfig, RiskTier};
use crate::roll_scheduler::{
    CffexRollScheduler, RollPolicyKind, RollScheduler, execute_roll_plans,
    is_product_tradable_today,
};
use crate::signal_adapter::{DualSlotSignalAdapter, SignalAdapter};
use crate::stock_allocator::{
    CapBalancePolicy, StockAllocator, StockWeightMode, apply_single_weight_cap,
};
use crate::telemetry::StrategyTelemetry;
use crate::universe_bucket::BucketSnapshot;

/// Ridgeford v2 绝对收益七模块预研策略参数（ABI v6）：
/// - 支持三档风险预算预设（CONSERVATIVE / BALANCED / GROWTH）+ 任意单项显式覆盖（-1 表示继承档位默认）；
/// - 并行支持机制 A（SHRUNK_MINVAR）与机制 B（CONSTITUENT_MATCHED）同台 A/B；
/// - 内置 MB-0..MB-3b 温和市值均衡、R0..R3 期货展期状态机与精确开盘执行无偏三因子基差遥测；
/// - 严格权益域内风控：零国债期货、零跨资产 ETF、零 dual_ma 趋势择时、零基差择时。
#[derive(StrategyParams)]
pub struct Params {
    #[param(default = 80, range = 10..=300, desc = "每子桶目标持仓股票数")]
    pub top_k: usize,
    #[param(default = 250, range = 10..=1000, desc = "换手缓冲带排名上限（保留到期子桶内老仓）")]
    pub hold_buffer_k: usize,
    #[param(default = 5, range = 1..=20, desc = "错峰分桶数与滚动周期（交易日）")]
    pub rebalance_days: usize,
    #[param(default = 20, range = 5..=100, desc = "单一申万一级行业数量占比上限（%）")]
    pub max_sector_pct: usize,
    #[param(default = 300, range = 50..=2000, desc = "单票目标权重上限（bps，占股票子账户）")]
    pub max_single_weight_bps: i32,
    #[param(default = 9700, range = 1000..=9900, desc = "股票子账户总目标仓位上限（bps）")]
    pub max_stock_weight_bps: i32,
    #[param(default = 3000, range = 0..=50000, desc = "20日日均成交额流动性下限（万元）")]
    pub min_avg_amount_wan: i64,
    #[param(default = 20, range = 0..=500, desc = "前一日流通市值下限（亿元）")]
    pub min_circ_cap_yi: i64,
    #[param(default = 60, range = 0..=500, desc = "最短上市天数过滤")]
    pub min_list_days: i32,
    #[param(default = true, desc = "是否剔除科创板标的")]
    pub exclude_star: bool,
    #[param(default = 15, range = 0..=200, desc = "股票权重偏离调仓死区（bps）")]
    pub deadband_bps: i32,
    #[param(default = 60, range = 0..=500, desc = "三段式股票调仓双侧交易成本安全垫（bps）")]
    pub cost_buffer_bps: i32,
    #[param(default = 0, range = 0..=250, desc = "因果反波动率加权窗口（0=等权，>0启用夹紧反波加权）")]
    pub inv_vol_lookback_days: usize,
    #[param(
        default = "EQUAL",
        choices = ["EQUAL", "RANK_POWER", "SOFTMAX"],
        desc = "股票桶内配权模式（EQUAL 等权 / RANK_POWER 排名幂次柔和倾斜 / SOFTMAX 截断标准化打分倾斜）"
    )]
    pub weight_mode: String,
    #[param(
        default = 50,
        range = 0..=300,
        desc = "RANK_POWER 幂指数编码 gamma*100（如 50 对应 gamma=0.5，100 对应 gamma=1.0）"
    )]
    pub weight_power_bps: i32,
    #[param(
        default = 200,
        range = 20..=1000,
        desc = "SOFTMAX 温度参数编码 tau*100（如 100 对应 tau=1.0，200 对应 tau=2.0）"
    )]
    pub weight_temp_bps: i32,

    // 模块 1：信号适配（3 槽位热插拔）与可选因果部分波动率正交
    #[param(default = 0, range = 0..=100, desc = "可选第二槽位 alpha_b 融合权重（%，0=关闭）")]
    pub alpha_b_weight_pct: usize,
    #[param(default = 0, range = 0..=100, desc = "可选第三槽位 alpha_c 融合权重（%，0=关闭）")]
    pub alpha_c_weight_pct: usize,
    #[param(default = 0, range = 0..=100, desc = "策略层严格因果部分波动率正交强度 lambda（%，0=关闭，DEP-5 降级兜底）")]
    pub vol_ortho_lambda_pct: usize,
    #[param(default = 20, range = 10..=120, desc = "部分波动率正交回看窗口（交易日）")]
    pub vol_ortho_window: usize,

    // 模块 3：温和市值均衡消融（MB-0..MB-3b）
    #[param(
        default = "NONE",
        choices = ["NONE", "LARGE_MID_MIN", "MIN_CIRC_CAP", "LOG_CAP_TILT", "SAT_SINGLE_CAP"],
        desc = "组合层温和市值均衡模式（MB-0..MB-3b，严格不修改上游截面排名）"
    )]
    pub cap_balance_mode: String,
    #[param(
        default = 0,
        range = 0..=500,
        desc = "市值均衡单参编码（LARGE_MID_MIN: 50/60%; MIN_CIRC_CAP: 40/60亿; LOG_CAP_TILT: gamma*100 如100/200; SAT_SINGLE_CAP: 小盘单票帽bps 如120）"
    )]
    pub cap_balance_param: i32,

    // 模块 4：风险预算三档预设 + 显式单项覆盖（-1 表示继承档位默认值）
    #[param(
        default = "CUSTOM",
        choices = ["CUSTOM", "CONSERVATIVE", "BALANCED", "GROWTH"],
        desc = "标准化风险预算预设档位（静态默认关闭 dd_guard）"
    )]
    pub risk_tier: String,
    #[param(default = -1, range = -1..=5000, desc = "期货子账户目标资金占比 bps（-1=继承档位默认）")]
    pub fut_target_share_bps: i32,
    #[param(default = -1, range = -1..=4500, desc = "期货子账户最低资金占比触发线 bps（-1=继承档位默认）")]
    pub fut_min_share_bps: i32,
    #[param(default = -1, range = -1..=6000, desc = "期货子账户最高资金占比触发线 bps（-1=继承档位默认）")]
    pub fut_max_share_bps: i32,
    #[param(default = -1, range = -1..=90, desc = "期货子账户开仓保证金占用上限 %（-1=继承档位默认）")]
    pub fut_max_margin_pct: i32,
    #[param(default = -1, range = -1..=100, desc = "非 300/500 小盘卫星仓位软上限 U_sat %（-1=继承档位默认）")]
    pub satellite_max_pct: i32,
    #[param(default = 0, range = 0..=50, desc = "卫星桶年化波动率预算上限 %（0=关闭，>0 超额回填 300/500 核心桶）")]
    pub sat_vol_budget_pct: usize,
    #[param(default = false, desc = "是否开启回撤阶梯对冲缓冲消融开关（静态默认 false 关闭）")]
    pub dd_guard_enabled: bool,
    #[param(default = -1, range = -1..=30, desc = "dd_guard 触发回撤阈值 %（-1=继承档位默认）")]
    pub dd_guard_trigger_pct: i32,
    #[param(default = -1, range = -1..=20, desc = "dd_guard 滞回恢复阈值 %（-1=继承档位默认）")]
    pub dd_guard_recover_pct: i32,
    #[param(default = 10, range = 0..=30, desc = "dd_guard 激活时温和提高对冲率步长 %")]
    pub dd_guard_boost_pct: usize,

    // 模块 5：对冲引擎（FIXED | MINVAR / SHRUNK_MINVAR 机制A | CONSTITUENT_MATCHED 机制B）
    #[param(
        default = "SHRUNK_MINVAR",
        choices = ["FIXED", "MINVAR", "SHRUNK_MINVAR", "CONSTITUENT_MATCHED"],
        desc = "股指期货对冲引擎模式"
    )]
    pub hedge_mode: String,
    #[param(default = -1, range = -1..=100, desc = "目标总对冲比例 %（-1=继承档位默认）")]
    pub hedge_ratio_pct: i32,
    #[param(default = -1, range = -1..=100, desc = "IH 腿/50桶对冲比例覆盖 %（-1=同 hedge_ratio_pct）")]
    pub hedge_ratio_ih_pct: i32,
    #[param(default = -1, range = -1..=100, desc = "IF 腿/300桶对冲比例覆盖 %（-1=同 hedge_ratio_pct，支持非对称如 80/60）")]
    pub hedge_ratio_if_pct: i32,
    #[param(default = -1, range = -1..=100, desc = "IC 腿/500桶对冲比例覆盖 %（-1=同 hedge_ratio_pct）")]
    pub hedge_ratio_ic_pct: i32,
    #[param(default = -1, range = -1..=100, desc = "IM 腿/1000桶对冲比例覆盖 %（-1=同 hedge_ratio_pct）")]
    pub hedge_ratio_im_pct: i32,
    #[param(default = -1, range = -1..=100, desc = "目标组合净 Beta 锚定 %（-1=关闭沿用 hedge_ratio_pct；仅 CONSTITUENT_MATCHED 有效，严守零代理对冲）")]
    pub target_net_beta_pct: i32,
    #[param(default = 0, range = 0..=1, desc = "是否启用 IH 独立对冲上证 50 桶 B_50（0=关闭并入 IF，1=开启）")]
    pub enable_ih: usize,
    #[param(default = 0, range = 0..=1, desc = "是否启用 IM 独立对冲中证 1000 桶 B_1000（0=关闭，1=动态探测上市后开启）")]
    pub enable_im: usize,
    #[param(default = 0, range = 0..=1, desc = "IM 上市前卫星上限口径（0=STRICT_PRE_IM_CAP 限制 B_1000+B_other，1=UNIFORM_NON1800_CAP 仅限制 B_other）")]
    pub pre_im_cap_mode: usize,
    #[param(default = 100, range = 0..=100, desc = "FIXED 模式下 IF 占比 %")]
    pub if_share_pct: usize,
    #[param(default = 180, range = 20..=250, desc = "因果 Beta 估计回看窗口（交易日）")]
    pub beta_window_days: usize,
    #[param(default = 35, range = 0..=100, desc = "贝叶斯先验收缩权重 alpha %（机制A向市值先验收缩，机制B向1.0收缩；0=无收缩）")]
    pub beta_prior_shrink_pct: usize,
    #[param(default = -1, range = -1..=30, desc = "期货名义敞口漂移死区 %（-1=继承档位默认）")]
    pub hedge_deadband_pct: i32,

    // 模块 6：期货换月展期调度器（R0..R3）
    #[param(
        default = "DOMINANT",
        choices = ["DOMINANT", "FIXED_D_MINUS", "OI_VOL", "STAGGERED", "QUARTERLY"],
        desc = "期货换月展期策略（R0 Dominant / R1 D-N / R2 OI/Vol / R3a Staggered / R3b Quarterly）"
    )]
    pub roll_policy: String,
    #[param(default = 3, range = 0..=15, desc = "提前换月工作日阈值 D-N（FIXED_D_MINUS / STAGGERED / QUARTERLY）")]
    pub roll_lead_days: i32,
    #[param(default = 3, range = 1..=5, desc = "分批展期天数（STAGGERED 模式）")]
    pub roll_split_days: usize,
}

enum HedgeEngineBox {
    Fixed(FixedHedgeEngine),
    ShrunkMinVar(ShrunkMinVarHedgeEngine),
    ConstituentMatched(ConstituentMatchedHedgeEngine),
}

impl HedgeEngine for HedgeEngineBox {
    fn compute_target(
        &mut self,
        ctx: &BarOpenContext<'_>,
        stock_notional_yuan: f64,
        total_equity_yuan: f64,
        full_basket: &BTreeMap<Symbol, i32>,
        buckets: &BucketSnapshot,
        budget: &RiskBudgetConfig,
        dd_boost_pct: usize,
        im_tradable_today: bool,
    ) -> hedge_engine::HedgeTarget {
        match self {
            Self::Fixed(e) => e.compute_target(
                ctx,
                stock_notional_yuan,
                total_equity_yuan,
                full_basket,
                buckets,
                budget,
                dd_boost_pct,
                im_tradable_today,
            ),
            Self::ShrunkMinVar(e) => e.compute_target(
                ctx,
                stock_notional_yuan,
                total_equity_yuan,
                full_basket,
                buckets,
                budget,
                dd_boost_pct,
                im_tradable_today,
            ),
            Self::ConstituentMatched(e) => e.compute_target(
                ctx,
                stock_notional_yuan,
                total_equity_yuan,
                full_basket,
                buckets,
                budget,
                dd_boost_pct,
                im_tradable_today,
            ),
        }
    }
}

pub struct RidgefordAbsV24Fut {
    signal_adapter: DualSlotSignalAdapter,
    stock_alloc: StockAllocator,
    budget: RiskBudgetConfig,
    dd_guard: DdGuardState,
    hedge_mode_name: String,
    enable_ih: bool,
    enable_im: bool,
    pre_im_cap_mode: usize,
    hedge_engine: HedgeEngineBox,
    roll_scheduler: CffexRollScheduler,
    last_buckets: BucketSnapshot,
    telemetry: StrategyTelemetry,
}

impl Default for RidgefordAbsV24Fut {
    fn default() -> Self {
        Self {
            signal_adapter: DualSlotSignalAdapter::default(),
            stock_alloc: StockAllocator {
                top_k: 80,
                hold_buffer_k: 250,
                max_sector_pct: 20,
                max_single_weight_bps: 300,
                max_stock_weight_bps: 9700,
                weight_mode: StockWeightMode::Equal,
                cap_policy: CapBalancePolicy::None,
                pool_filter: PoolFilter::default(),
                allocator: WeightAllocator::equal(),
                book: TrancheBook::new(5),
                executor: ThreePassExecutor::new(),
                last_eff_sat_cap_pct: 100,
            },
            budget: RiskBudgetConfig::preset(RiskTier::Custom, false),
            dd_guard: DdGuardState::default(),
            hedge_mode_name: "SHRUNK_MINVAR".to_owned(),
            enable_ih: false,
            enable_im: false,
            pre_im_cap_mode: 0,
            hedge_engine: HedgeEngineBox::ShrunkMinVar(ShrunkMinVarHedgeEngine::new(180, 35)),
            roll_scheduler: CffexRollScheduler::new(RollPolicyKind::Dominant),
            last_buckets: BucketSnapshot::default(),
            telemetry: StrategyTelemetry::default(),
        }
    }
}

impl Strategy for RidgefordAbsV24Fut {
    type Params = Params;

    fn metadata(&self) -> StrategyMeta {
        StrategyMeta {
            name: "ridgeford_abs_v2_4fut".into(),
            version: "2.4.0-4fut".into(),
            description: "Ridgeford v2 四品种股指期货精确成分对冲研究策略（ABI v6：IH+IF+IC+IM 动态乘数 + PIT五桶 + 5桶日终权重与4品种无偏基差遥测）".into(),
        }
    }

    fn init(&mut self, ctx: &mut InitContext<'_>, params: Self::Params) -> StrategyResult<()> {
        if params.hold_buffer_k < params.top_k {
            return Err(format!(
                "hold_buffer_k ({}) must be >= top_k ({})",
                params.hold_buffer_k, params.top_k
            ));
        }
        TopKBufferConfig::new(params.top_k, params.hold_buffer_k, params.max_sector_pct)
            .validate()?;

        let hedge_kind = HedgeModeKind::parse(&params.hedge_mode)?;
        let is_mech_b = hedge_kind == HedgeModeKind::ConstituentMatched;
        let tier = RiskTier::parse(&params.risk_tier)?;
        let mut budget = RiskBudgetConfig::preset(tier, is_mech_b);
        budget.max_stock_weight_bps = params.max_stock_weight_bps;
        if params.fut_target_share_bps >= 0 {
            budget.fut_target_share_bps = params.fut_target_share_bps;
        }
        if params.fut_min_share_bps >= 0 {
            budget.fut_min_share_bps = params.fut_min_share_bps;
        }
        if params.fut_max_share_bps >= 0 {
            budget.fut_max_share_bps = params.fut_max_share_bps;
        }
        if params.fut_max_margin_pct >= 0 {
            budget.fut_max_margin_pct = params.fut_max_margin_pct as usize;
        }
        if params.satellite_max_pct >= 0 {
            budget.satellite_max_pct = params.satellite_max_pct as usize;
        }
        budget.sat_vol_budget_pct = params.sat_vol_budget_pct;
        if params.hedge_ratio_pct >= 0 {
            let h = params.hedge_ratio_pct as usize;
            budget.hedge_ratio_pct = h;
            budget.hedge_ratio_ih_pct = h;
            budget.hedge_ratio_if_pct = h;
            budget.hedge_ratio_ic_pct = h;
            budget.hedge_ratio_im_pct = h;
        }
        if params.hedge_ratio_ih_pct >= 0 {
            budget.hedge_ratio_ih_pct = params.hedge_ratio_ih_pct as usize;
        }
        if params.hedge_ratio_if_pct >= 0 {
            budget.hedge_ratio_if_pct = params.hedge_ratio_if_pct as usize;
        }
        if params.hedge_ratio_ic_pct >= 0 {
            budget.hedge_ratio_ic_pct = params.hedge_ratio_ic_pct as usize;
        }
        if params.hedge_ratio_im_pct >= 0 {
            budget.hedge_ratio_im_pct = params.hedge_ratio_im_pct as usize;
        }
        if params.target_net_beta_pct >= 0 {
            if !is_mech_b {
                return Err(
                    "target_net_beta_pct is only supported with hedge_mode=CONSTITUENT_MATCHED"
                        .to_owned(),
                );
            }
            if params.hedge_ratio_ih_pct >= 0
                || params.hedge_ratio_if_pct >= 0
                || params.hedge_ratio_ic_pct >= 0
                || params.hedge_ratio_im_pct >= 0
            {
                return Err(
                    "target_net_beta_pct cannot be combined with per-leg hedge_ratio_{ih,if,ic,im}_pct overrides"
                        .to_owned(),
                );
            }
            if params.hedge_ratio_pct >= 0 {
                ctx.info(&format!(
                    "target_net_beta_pct ({}%) supersedes static hedge_ratio_pct ({}%)",
                    params.target_net_beta_pct, params.hedge_ratio_pct
                ));
            }
            budget.target_net_beta_pct = Some(params.target_net_beta_pct as usize);
        } else {
            budget.target_net_beta_pct = None;
        }
        if params.hedge_deadband_pct >= 0 {
            budget.hedge_deadband_pct = params.hedge_deadband_pct as usize;
        }
        budget.dd_guard_enabled = params.dd_guard_enabled;
        if params.dd_guard_trigger_pct >= 0 {
            budget.dd_guard_trigger_pct = params.dd_guard_trigger_pct as usize;
        }
        if params.dd_guard_recover_pct >= 0 {
            budget.dd_guard_recover_pct = params.dd_guard_recover_pct as usize;
        }
        budget.dd_guard_boost_pct = params.dd_guard_boost_pct;
        budget.validate()?;

        let cap_policy = CapBalancePolicy::from_params(
            &params.cap_balance_mode,
            params.cap_balance_param,
            params.min_circ_cap_yi,
        )?;
        let eff_min_circ_cap_yi = match cap_policy {
            CapBalancePolicy::MinCircCapYi(yi) => yi,
            _ => params.min_circ_cap_yi,
        };

        let mut pool_filter = PoolFilter::default()
            .with_security_type(Some(SecurityType::Stock))
            .with_min_list_days(params.min_list_days)
            .with_exclude_star(params.exclude_star)
            .with_exclude_st(true)
            .with_exclude_suspended(true);
        if params.min_avg_amount_wan > 0 {
            let yuan = params
                .min_avg_amount_wan
                .checked_mul(10_000)
                .ok_or_else(|| "min_avg_amount_wan overflow".to_owned())?;
            pool_filter = pool_filter
                .with_min_avg_amount(Money::cny_yuan(yuan))
                .with_avg_amount_window(20, 10);
        }
        if eff_min_circ_cap_yi > 0 {
            let yuan = eff_min_circ_cap_yi
                .checked_mul(100_000_000)
                .ok_or_else(|| "min_circ_cap_yi overflow".to_owned())?;
            pool_filter = pool_filter.with_min_circ_cap(Money::cny_yuan(yuan));
        }
        pool_filter.validate()?;

        let weight_mode = StockWeightMode::from_params(
            &params.weight_mode,
            params.weight_power_bps,
            params.weight_temp_bps,
        )?;
        if weight_mode != StockWeightMode::Equal && params.inv_vol_lookback_days > 0 {
            return Err(
                "weight_mode != EQUAL cannot be combined with inv_vol_lookback_days > 0".to_owned(),
            );
        }

        let allocator = if params.inv_vol_lookback_days > 0 {
            if params.inv_vol_lookback_days < 2 {
                return Err("inv_vol_lookback_days must be 0 or >= 2".to_owned());
            }
            let min_obs = (params.inv_vol_lookback_days / 2).clamp(2, 20);
            WeightAllocator::InvVol(InvVolConfig {
                lookback: params.inv_vol_lookback_days,
                min_obs,
                clip_min: 0.5,
                clip_max: 2.0,
                floor_sigma: 0.005,
            })
        } else {
            WeightAllocator::equal()
        };

        let executor = ThreePassExecutor::new()
            .with_stock_deadband(Deadband::Bps(params.deadband_bps))
            .with_skip_deadband_on_entry(true)
            .with_max_total_weight_bps(params.max_stock_weight_bps)
            .with_cost_buffer_bps(params.cost_buffer_bps)
            .with_order_type(OrderType::Market)
            .with_tag("ridgeford_v2_pre");

        let roll_kind = RollPolicyKind::from_params(
            &params.roll_policy,
            params.roll_lead_days,
            params.roll_split_days,
        )?;

        if params.alpha_b_weight_pct.saturating_add(params.alpha_c_weight_pct) > 100 {
            let (wa, wb, wc) = signal_adapter::resolve_slot_weights(
                params.alpha_b_weight_pct,
                params.alpha_c_weight_pct,
            );
            ctx.warn(&format!(
                "alpha_b_weight_pct ({}) + alpha_c_weight_pct ({}) > 100; deterministically normalized to ({:.1}%/{:.1}%/{:.1}%)",
                params.alpha_b_weight_pct,
                params.alpha_c_weight_pct,
                wa * 100.0,
                wb * 100.0,
                wc * 100.0
            ));
        }

        self.signal_adapter = DualSlotSignalAdapter {
            alpha_b_weight_pct: params.alpha_b_weight_pct,
            alpha_c_weight_pct: params.alpha_c_weight_pct,
            vol_ortho_lambda_pct: params.vol_ortho_lambda_pct,
            vol_ortho_window: params.vol_ortho_window,
        };
        self.stock_alloc = StockAllocator {
            top_k: params.top_k,
            hold_buffer_k: params.hold_buffer_k,
            max_sector_pct: params.max_sector_pct,
            max_single_weight_bps: params.max_single_weight_bps,
            max_stock_weight_bps: params.max_stock_weight_bps,
            weight_mode,
            cap_policy,
            pool_filter,
            allocator,
            book: TrancheBook::new(params.rebalance_days),
            executor,
            last_eff_sat_cap_pct: budget.satellite_max_pct,
        };
        let enable_ih = params.enable_ih != 0;
        let enable_im = params.enable_im != 0;
        self.enable_ih = enable_ih;
        self.enable_im = enable_im;
        self.pre_im_cap_mode = params.pre_im_cap_mode;
        self.budget = budget;
        self.dd_guard = DdGuardState::default();
        self.hedge_mode_name = params.hedge_mode.clone();
        self.hedge_engine = match hedge_kind {
            HedgeModeKind::Fixed => HedgeEngineBox::Fixed(FixedHedgeEngine {
                if_share_pct: params.if_share_pct,
            }),
            HedgeModeKind::ShrunkMinVar => HedgeEngineBox::ShrunkMinVar(
                ShrunkMinVarHedgeEngine::new(params.beta_window_days, params.beta_prior_shrink_pct),
            ),
            HedgeModeKind::ConstituentMatched => HedgeEngineBox::ConstituentMatched(
                ConstituentMatchedHedgeEngine::new(
                    params.beta_window_days,
                    params.beta_prior_shrink_pct,
                    enable_ih,
                    enable_im,
                ),
            ),
        };
        self.roll_scheduler = CffexRollScheduler::new(roll_kind);
        self.last_buckets = BucketSnapshot::default();
        self.telemetry = StrategyTelemetry::default();

        let (eff_wa, eff_wb, eff_wc) = signal_adapter::resolve_slot_weights(
            params.alpha_b_weight_pct,
            params.alpha_c_weight_pct,
        );
        ctx.info(&format!(
            "ridgeford_abs_v2_4fut v2.4.0-4fut init: tier={}, slots=({:.0}/{:.0}/{:.0}%), weight_mode={}, top_k={}/{}, sec_cap={}%, hedge={} (en_ih={}, en_im={}, pre_im_cap={}, h_ih={}%, h_if={}%, h_ic={}%, h_im={}%, target_net_beta={:?}, W={}d, shrink={}%), cap_mode={}({}), U_sat={}%, sat_vol={}%, roll={}({},{}), fut_share={}/{}/{}bps, dd_guard={}",
            params.risk_tier,
            eff_wa * 100.0,
            eff_wb * 100.0,
            eff_wc * 100.0,
            self.stock_alloc.weight_mode.label(),
            params.top_k,
            params.hold_buffer_k,
            params.max_sector_pct,
            self.hedge_mode_name,
            self.enable_ih,
            self.enable_im,
            self.pre_im_cap_mode,
            self.budget.hedge_ratio_ih_pct,
            self.budget.hedge_ratio_if_pct,
            self.budget.hedge_ratio_ic_pct,
            self.budget.hedge_ratio_im_pct,
            self.budget.target_net_beta_pct,
            params.beta_window_days,
            params.beta_prior_shrink_pct,
            params.cap_balance_mode,
            params.cap_balance_param,
            self.budget.satellite_max_pct,
            self.budget.sat_vol_budget_pct,
            self.roll_scheduler.policy.label(),
            params.roll_lead_days,
            params.roll_split_days,
            self.budget.fut_min_share_bps,
            self.budget.fut_target_share_bps,
            self.budget.fut_max_share_bps,
            self.budget.dd_guard_enabled
        ));
        Ok(())
    }

    fn on_bar_open(&mut self, ctx: &mut BarOpenContext<'_>) -> StrategyResult<()> {
        if ctx.trade_day_index() == 0 {
            return Ok(());
        }

        let sps = ctx.subportfolios();
        let has_fut_sub = sps.len() >= 2
            && sps[0].kind == SubPortfolioKind::Stock
            && sps[1].kind == SubPortfolioKind::IndexFutures;

        // 0. 开盘前记录昨日遗留期货空头手数（用于盘后精确无偏三因子基差核算）
        if has_fut_sub {
            self.telemetry.record_open_lots_snapshot(ctx, 1);
        }

        // 1. 信号适配层（热插拔 alpha / alpha_b / alpha_c + 可选严格因果部分波动率正交）
        let univ = self.signal_adapter.build_ranked(ctx)?;
        if univ.ranked.is_empty() {
            return Ok(());
        }

        // 2. PIT 互斥五桶快照（50 / 300_ex50 / 500 / 1000 / Other）+ IM 动态可交易探测
        let buckets = BucketSnapshot::from_ctx(ctx);
        self.last_buckets = buckets.clone();
        let today = ctx.current_date();
        let im_tradable_today = self.enable_im
            && has_fut_sub
            && is_product_tradable_today(ctx, FutureProduct::Im, today);
        let csi1000_is_core = self.enable_im && (im_tradable_today || self.pre_im_cap_mode == 1);

        // 3. 双子账户现金触发带动态平衡
        let mut fut_needs_cash = false;
        let has_any_hedge = self.budget.target_net_beta_pct.is_some()
            || self.budget.hedge_ratio_ih_pct > 0
            || self.budget.hedge_ratio_if_pct > 0
            || self.budget.hedge_ratio_ic_pct > 0
            || self.budget.hedge_ratio_im_pct > 0;
        if has_fut_sub && has_any_hedge {
            let xfer = rebalance_subportfolio_cash(
                ctx,
                self.budget.fut_min_share_bps,
                self.budget.fut_target_share_bps,
                self.budget.fut_max_share_bps,
            );
            fut_needs_cash = xfer.fut_needs_cash;
            if xfer.xfer_to_fut_yuan > 0.0 {
                self.telemetry.transfers_to_fut += 1;
                self.telemetry.total_xfer_to_fut_yuan += xfer.xfer_to_fut_yuan;
            }
            if xfer.xfer_to_stock_yuan > 0.0 {
                self.telemetry.transfers_to_stock += 1;
                self.telemetry.total_xfer_to_stock_yuan += xfer.xfer_to_stock_yuan;
            }
        }

        // 4. 股票子账户（0）：5 日交错分桶 + 温和市值均衡 + 卫星软上限 + 三段式执行
        let total_eq = ctx.account().total_equity;
        let stock_budget_bps = if has_fut_sub && fut_needs_cash {
            self.budget.max_stock_weight_bps.saturating_sub(500).max(5000)
        } else {
            self.budget.max_stock_weight_bps
        };
        let locked = LockedPositions::scan(ctx, Some(SecurityType::Stock))?;
        let locked_sub_bps = if has_fut_sub {
            let sub_eq = ctx.subportfolios()[0].total_equity;
            if total_eq.is_positive() && sub_eq.is_positive() {
                ((i128::from(locked.locked_bps) * i128::from(total_eq.raw()))
                    / i128::from(sub_eq.raw()))
                    .clamp(0, i128::from(stock_budget_bps)) as i32
            } else {
                locked.locked_bps.clamp(0, stock_budget_bps)
            }
        } else {
            locked.locked_bps.clamp(0, stock_budget_bps)
        };

        self.stock_alloc.build_and_push_tranche(
            ctx,
            &univ.ranked,
            &univ.raw_scores,
            &locked,
            &buckets,
            self.budget.satellite_max_pct,
            self.budget.sat_vol_budget_pct,
            csi1000_is_core,
        )?;
        if self.stock_alloc.book.is_empty() {
            return Ok(());
        }

        let full_basket = self.stock_alloc.book.target_weights_bps();
        let shares3 = buckets.bucket_weight_shares_3(&full_basket);
        self.telemetry.record_bucket_shares(shares3);

        let avail_bps = stock_budget_bps.saturating_sub(locked_sub_bps.max(0)).max(0);
        let stock_targets = if avail_bps > 0 {
            let raw_t = self.stock_alloc.book.target_weights_bps_with_locked(
                &locked.locked,
                locked_sub_bps,
                stock_budget_bps,
            );
            apply_single_weight_cap(&raw_t, self.stock_alloc.max_single_weight_bps, avail_bps)
        } else {
            BTreeMap::new()
        };

        if has_fut_sub {
            self.stock_alloc.executor.execute_in(ctx, 0, &stock_targets)?;
        } else {
            self.stock_alloc.executor.execute(ctx, &stock_targets)?;
        }

        // 5. 期货子账户（1）：风险预算 + 对冲引擎（机制A/B） + 展期状态机（R0..R3）
        if !has_fut_sub || !has_any_hedge {
            return Ok(());
        }

        let dd_boost = self.dd_guard.update(total_eq.to_f64(), &self.budget);
        let stock_sub_eq = ctx.subportfolios()[0].total_equity.to_f64().max(0.0);
        let stock_notional = stock_sub_eq * (f64::from(stock_budget_bps) / 10_000.0);
        let fut_eq = ctx.subportfolios()[1].total_equity.to_f64().max(0.0);
        let total_margin_cap = fut_eq * (self.budget.fut_max_margin_pct as f64 / 100.0);

        let hedge_target = self.hedge_engine.compute_target(
            ctx,
            stock_notional,
            total_eq.to_f64().max(0.0),
            &full_basket,
            &buckets,
            &self.budget,
            dd_boost,
            im_tradable_today,
        );
        self.telemetry.record_target_beta_day(
            hedge_target.diag_eff_hedge_ratio,
            hedge_target.diag_target_beta_saturated,
            hedge_target.diag_net_beta_total_est,
        );

        let ih_plan = self.roll_scheduler.plan_leg(
            ctx,
            FutureProduct::Ih,
            hedge_target.ih_notional_yuan,
            today,
        );
        let if_plan = self.roll_scheduler.plan_leg(
            ctx,
            FutureProduct::If,
            hedge_target.if_notional_yuan,
            today,
        );
        let ic_plan = self.roll_scheduler.plan_leg(
            ctx,
            FutureProduct::Ic,
            hedge_target.ic_notional_yuan,
            today,
        );
        let im_plan = self.roll_scheduler.plan_leg(
            ctx,
            FutureProduct::Im,
            hedge_target.im_notional_yuan,
            today,
        );

        let exec = execute_roll_plans(
            ctx,
            &ih_plan,
            &if_plan,
            &ic_plan,
            &im_plan,
            self.budget.hedge_deadband_pct,
            total_margin_cap,
            today,
            &mut self.telemetry,
        );

        self.telemetry.record_hedge_day_4fut(
            stock_notional,
            [
                exec.ih_notional,
                exec.if_notional,
                exec.ic_notional,
                exec.im_notional,
            ],
            [exec.ih_lots, exec.if_lots, exec.ic_lots, exec.im_lots],
            exec.used_margin,
            fut_eq,
            [
                hedge_target.diag_beta_ih,
                hedge_target.diag_beta_if,
                hedge_target.diag_beta_ic,
                hedge_target.diag_beta_im,
            ],
            hedge_target.diag_net_exposure_est,
            im_tradable_today,
        );
        Ok(())
    }

    fn on_after_trading(&mut self, ctx: &mut AfterTradingContext<'_>) -> StrategyResult<()> {
        self.telemetry.on_after_trading(ctx, &self.last_buckets);
        Ok(())
    }

    fn on_finish(&mut self, ctx: &mut FinishContext<'_>) -> StrategyResult<()> {
        self.telemetry.emit_finish_summary(
            ctx,
            &self.hedge_mode_name,
            self.roll_scheduler.policy.label(),
            self.dd_guard.activations(),
            self.dd_guard.active_days(),
        );
        Ok(())
    }
}

#[cfg(not(test))]
qsuite_strategy_sdk::export_strategy!(RidgefordAbsV24Fut);

#[cfg(test)]
mod tests {
    use super::*;
    use crate::hedge_engine::{shrink_two_factor_betas, solve_nonneg_two_factor_ols};
    use crate::roll_scheduler::{bdays_until, CffexRollScheduler};
    use crate::signal_adapter::partial_vol_orthogonalize;
    use crate::stock_allocator::{
        allocate_rank_power_weights, allocate_softmax_weights, apply_log_cap_tilt_from_caps,
        apply_satellite_single_cap, sector_weight_cap_bps,
    };
    use crate::telemetry::{contract_mtm_pnl_yuan, exact_open_exec_spot_short_pnl};
    use crate::universe_bucket::{
        ConstituentBucket, IDX_CSI1000, IDX_CSI300, IDX_CSI500, IDX_SSE50,
    };
    use qsuite_strategy_sdk::mock::MockContext;

    fn sym(s: &str) -> Symbol {
        Symbol::from_str(s)
    }

    #[test]
    fn test_universe_bucket_5bucket_mutual_exclusion() {
        let s50 = sym("600519.SH");
        let s300 = sym("000001.SZ");
        let s500 = sym("000002.SZ");
        let s1000 = sym("002405.SZ");
        let sother = sym("300999.SZ");
        let snap = BucketSnapshot::from_slices(
            &[s50],
            &[s50, s300],
            &[s300, s500],
            &[s50, s300, s500, s1000],
        );
        assert!(snap.sse50.is_disjoint(&snap.csi300_ex50));
        assert!(snap.sse50.is_disjoint(&snap.csi500));
        assert!(snap.sse50.is_disjoint(&snap.csi1000));
        assert!(snap.csi300_ex50.is_disjoint(&snap.csi500));
        assert!(snap.csi300_ex50.is_disjoint(&snap.csi1000));
        assert!(snap.csi500.is_disjoint(&snap.csi1000));
        assert_eq!(snap.classify(s50), ConstituentBucket::Sse50);
        assert_eq!(snap.classify(s300), ConstituentBucket::Csi300Ex50);
        assert_eq!(snap.classify(s500), ConstituentBucket::Csi500);
        assert_eq!(snap.classify(s1000), ConstituentBucket::Csi1000);
        assert_eq!(snap.classify(sother), ConstituentBucket::Other);

        assert!(!snap.is_core(s1000, false));
        assert!(snap.is_core(s1000, true));
        assert!(snap.is_satellite(s1000, false));
        assert!(!snap.is_satellite(s1000, true));
        assert!(snap.is_satellite(sother, true));

        let mut w = BTreeMap::new();
        w.insert(s50, 1000);
        w.insert(s300, 1500);
        w.insert(s500, 2500);
        w.insert(s1000, 3000);
        w.insert(sother, 2000);
        let parts = snap.partition_5_weights(&w);
        assert_eq!(parts[0].values().sum::<i32>(), 1000);
        assert_eq!(parts[1].values().sum::<i32>(), 1500);
        assert_eq!(parts[2].values().sum::<i32>(), 2500);
        assert_eq!(parts[3].values().sum::<i32>(), 3000);
        assert_eq!(parts[4].values().sum::<i32>(), 2000);

        let s5 = snap.bucket_weight_shares_5(&w);
        assert!((s5[0] - 0.10).abs() < 1e-9);
        assert!((s5[1] - 0.15).abs() < 1e-9);
        assert!((s5[2] - 0.25).abs() < 1e-9);
        assert!((s5[3] - 0.30).abs() < 1e-9);
        assert!((s5[4] - 0.20).abs() < 1e-9);
        assert!((s5.iter().sum::<f64>() - 1.0).abs() < 1e-9);

        let s3 = snap.bucket_weight_shares_3(&w);
        assert!((s3[0] - 0.25).abs() < 1e-9);
        assert!((s3[1] - 0.25).abs() < 1e-9);
        assert!((s3[2] - 0.50).abs() < 1e-9);
    }

    #[test]
    fn test_signal_adapter_partial_vol_ortho() {
        let syms = [
            sym("600001.SH"),
            sym("600002.SH"),
            sym("600003.SH"),
            sym("600004.SH"),
            sym("600005.SH"),
            sym("600006.SH"),
            sym("600007.SH"),
            sym("600008.SH"),
        ];
        // 构造强负相关于波动率的低波拥挤信号
        let mut scores = BTreeMap::new();
        let mut vols = BTreeMap::new();
        let mut caps = BTreeMap::new();
        for (i, &s) in syms.iter().enumerate() {
            let v = 0.01 + 0.005 * (i as f64);
            let sc = -2.0 * v + 0.001 * ((i % 3) as f64);
            scores.insert(s, sc);
            vols.insert(s, v);
            caps.insert(s, 1.0);
        }
        let corr = |a: &BTreeMap<Symbol, f64>, b: &BTreeMap<Symbol, f64>| -> f64 {
            let n = syms.len() as f64;
            let ma = syms.iter().map(|s| a[s]).sum::<f64>() / n;
            let mb = syms.iter().map(|s| b[s]).sum::<f64>() / n;
            let cov: f64 = syms.iter().map(|s| (a[s] - ma) * (b[s] - mb)).sum();
            let va: f64 = syms.iter().map(|s| (a[s] - ma).powi(2)).sum();
            let vb: f64 = syms.iter().map(|s| (b[s] - mb).powi(2)).sum();
            cov / (va * vb).sqrt()
        };
        let c0 = corr(&scores, &vols).abs();
        let s50 = partial_vol_orthogonalize(&scores, &vols, &caps, 0.50);
        let s100 = partial_vol_orthogonalize(&scores, &vols, &caps, 1.00);
        let c50 = corr(&s50, &vols).abs();
        let c100 = corr(&s100, &vols).abs();
        assert!(c0 > 0.90);
        assert!(c50 < c0);
        assert!(c100 < 1e-6);
    }

    #[test]
    fn test_mech_a_shrunk_minvar_prevents_corner_collapse() {
        // 构造高度共线性序列，原始 NNLS 塌缩至 IF=0, IC>0
        let mut r1 = Vec::new();
        let mut r2 = Vec::new();
        let mut rp = Vec::new();
        for i in 0..60 {
            let base = ((i as f64) * 0.37).sin() * 0.015;
            let f1 = base + ((i as f64) * 1.13).cos() * 0.002;
            let f2 = base * 1.05 - ((i as f64) * 0.71).sin() * 0.002;
            let p = 0.90 * f2 - 0.05 * f1 + ((i as f64) * 2.1).cos() * 0.001;
            r1.push(f1);
            r2.push(f2);
            rp.push(p);
        }
        let raw = solve_nonneg_two_factor_ols(&rp, &r1, &r2, 1.5).expect("ols");
        assert!(raw.0 <= 1e-6, "expected IF corner collapse in raw NNLS, got {:?}", raw);
        assert!(raw.1 > 0.7);

        let s0 = shrink_two_factor_betas(raw, 0.40, 0.90, 0.0);
        let s25 = shrink_two_factor_betas(raw, 0.40, 0.90, 0.25);
        let s50 = shrink_two_factor_betas(raw, 0.40, 0.90, 0.50);
        assert!((s0.0 - raw.0).abs() < 1e-9);
        assert!(s25.0 > 0.05 && s50.0 > s25.0);
        assert!(s50.1 < s25.1 && s25.1 < s0.1);
    }

    #[test]
    fn test_constituent_matched_4fut_modes() {
        let shares = [0.10, 0.15, 0.25, 0.30, 0.20];
        let n_yuan = 100_000_000.0;

        // 1. G0 模式：enable_ih=false, im_active=false -> 严格等价 BT#2365
        let t_g0 = ConstituentMatchedHedgeEngine::compute_from_5bucket_betas(
            n_yuan, shares, 0.90, 0.95, 0.92, 1.05, 0.80, 0.80, 0.80, 0.80, false, false,
        );
        assert_eq!(t_g0.ih_notional_yuan, 0.0);
        assert_eq!(t_g0.im_notional_yuan, 0.0);
        assert!((t_g0.if_notional_yuan - n_yuan * 0.80 * 0.25 * 0.95).abs() < 1e-6);
        assert!((t_g0.ic_notional_yuan - n_yuan * 0.80 * 0.25 * 0.92).abs() < 1e-6);
        assert!((t_g0.diag_net_exposure_est - (0.30 + 0.20 + 0.20 * 0.25 * 0.95 + 0.20 * 0.25 * 0.92)).abs() < 1e-9);

        // 2. 全 4 品种：enable_ih=true, im_active=true -> 严格零跨成分代理
        let t_4 = ConstituentMatchedHedgeEngine::compute_from_5bucket_betas(
            n_yuan, shares, 0.90, 0.96, 0.92, 1.04, 0.80, 0.80, 0.80, 0.80, true, true,
        );
        assert!((t_4.ih_notional_yuan - n_yuan * 0.80 * 0.10 * 0.90).abs() < 1e-6);
        assert!((t_4.if_notional_yuan - n_yuan * 0.80 * 0.15 * 0.96).abs() < 1e-6);
        assert!((t_4.ic_notional_yuan - n_yuan * 0.80 * 0.25 * 0.92).abs() < 1e-6);
        assert!((t_4.im_notional_yuan - n_yuan * 0.80 * 0.30 * 1.04).abs() < 1e-6);
        let exp_net_4 = 0.20
            + 0.20 * 0.10 * 0.90
            + 0.20 * 0.15 * 0.96
            + 0.20 * 0.25 * 0.92
            + 0.20 * 0.30 * 1.04;
        assert!((t_4.diag_net_exposure_est - exp_net_4).abs() < 1e-9);

        // 3. 纯 B_other 桶 -> 4 品种全 0 空单
        let t_other = ConstituentMatchedHedgeEngine::compute_from_5bucket_betas(
            n_yuan,
            [0.0, 0.0, 0.0, 0.0, 1.0],
            1.0,
            1.0,
            1.0,
            1.0,
            0.80,
            0.80,
            0.80,
            0.80,
            true,
            true,
        );
        assert_eq!(t_other.ih_notional_yuan, 0.0);
        assert_eq!(t_other.if_notional_yuan, 0.0);
        assert_eq!(t_other.ic_notional_yuan, 0.0);
        assert_eq!(t_other.im_notional_yuan, 0.0);
        assert!((t_other.diag_net_exposure_est - 1.0).abs() < 1e-9);
    }

    #[test]
    fn test_u_sat_zero_pure_csi1800_selection() {
        let s1000 = sym("002405.SZ");
        let sother = sym("300999.SZ");
        let snap = BucketSnapshot::from_slices(&[], &[], &[], &[s1000]);
        assert!(snap.is_satellite(s1000, false));
        assert!(!snap.is_satellite(s1000, true));
        assert!(snap.is_satellite(sother, false));
        assert!(snap.is_satellite(sother, true));
        let top_k = 120_usize;
        assert_eq!((top_k * 0_usize) / 100, 0);
    }

    #[test]
    fn test_cap_balance_mb3a_and_mb3b() {
        let s_big = sym("600519.SH");
        let s_mid = sym("000858.SZ");
        let s_sat1 = sym("300101.SZ");
        let s_sat2 = sym("300102.SZ");
        let snap = BucketSnapshot::from_slices(&[], &[s_big], &[s_mid], &[]);

        let mut eq_w = BTreeMap::new();
        eq_w.insert(s_big, 200);
        eq_w.insert(s_mid, 200);
        eq_w.insert(s_sat1, 200);
        eq_w.insert(s_sat2, 200);

        // MB-3a: 对数市值倾斜保持名单不变且大盘权重严格大于小盘
        let mut caps = BTreeMap::new();
        caps.insert(s_big, 2000.0);
        caps.insert(s_mid, 300.0);
        caps.insert(s_sat1, 30.0);
        caps.insert(s_sat2, 25.0);
        let tilted = apply_log_cap_tilt_from_caps(&eq_w, &caps, 1.5, 0.65, 1.55, 300, 800);
        assert_eq!(tilted.len(), 4);
        assert!(tilted[&s_big] > tilted[&s_mid]);
        assert!(tilted[&s_mid] > tilted[&s_sat1]);
        assert!((tilted.values().sum::<i32>() - 800).abs() <= 4);

        // MB-3b: 非核心单票帽 120 bps，溢出回流核心桶（上限 300 bps）
        let capped = apply_satellite_single_cap(&eq_w, &snap, 120, 300, 800, false);
        assert!(capped[&s_sat1] <= 120);
        assert!(capped[&s_sat2] <= 120);
        assert!(capped[&s_big] > 200 && capped[&s_big] <= 300);
        assert!(capped[&s_mid] > 200 && capped[&s_mid] <= 300);
        assert_eq!(capped.values().sum::<i32>(), 800);
    }

    #[test]
    fn test_risk_budget_tiers_and_dd_guard_hysteresis() {
        for tier in [RiskTier::Conservative, RiskTier::Balanced, RiskTier::Growth] {
            let cfg_a = RiskBudgetConfig::preset(tier, false);
            let cfg_b = RiskBudgetConfig::preset(tier, true);
            assert!(!cfg_a.dd_guard_enabled);
            assert!(!cfg_b.dd_guard_enabled);
            assert!(cfg_a.validate().is_ok());
            assert!(cfg_b.validate().is_ok());
            assert!(cfg_b.hedge_ratio_pct > cfg_a.hedge_ratio_pct);
        }
        let cons = RiskBudgetConfig::preset(RiskTier::Conservative, false);
        let bal = RiskBudgetConfig::preset(RiskTier::Balanced, false);
        let grow = RiskBudgetConfig::preset(RiskTier::Growth, false);
        assert_eq!(cons.fut_target_share_bps, 2500);
        assert_eq!(bal.fut_target_share_bps, 2000);
        assert_eq!(grow.fut_target_share_bps, 1500);
        assert!(cons.satellite_max_pct < bal.satellite_max_pct);
        assert!(bal.satellite_max_pct < grow.satellite_max_pct);

        // 验证 dd_guard 滞回（8% 触发 +10%，回落至 5% 保持激活，降至 3.5% 恢复关闭）
        let mut cfg = bal;
        cfg.dd_guard_enabled = true;
        let mut guard = DdGuardState::default();
        assert_eq!(guard.update(100.0, &cfg), 0);
        assert_eq!(guard.update(93.0, &cfg), 0); // dd=7% < 8%
        assert_eq!(guard.update(91.5, &cfg), 10); // dd=8.5% >= 8% -> active
        assert!(guard.is_active());
        assert_eq!(guard.update(95.0, &cfg), 10); // dd=5% >= 4% -> stays active
        assert_eq!(guard.update(96.5, &cfg), 0); // dd=3.5% < 4% -> recovers
        assert!(!guard.is_active());
        assert_eq!(guard.activations(), 1);
    }

    #[test]
    fn test_roll_scheduler_state_machines_and_mock_context() {
        let mon = DateInt::from_ymd(2023, 2, 13).unwrap();
        let fri = DateInt::from_ymd(2023, 2, 17).unwrap();
        assert_eq!(bdays_until(mon, fri), 4);
        assert_eq!(bdays_until(fri, fri), 0);

        // OI/Vol 规则测试（含到期前 5 工作日窗口防季月过早跳仓）
        assert!(!CffexRollScheduler::should_oi_vol_roll(10_000, 5_000, 15_000, 6_000, 10)); // D-10 不提前跳
        assert!(!CffexRollScheduler::should_oi_vol_roll(10_000, 5_000, 8_000, 4_500, 4));
        assert!(CffexRollScheduler::should_oi_vol_roll(10_000, 5_000, 10_500, 4_100, 4));
        assert!(CffexRollScheduler::should_oi_vol_roll(10_000, 5_000, 1_000, 500, 2)); // D-2 保底

        // 分批展期权重演进测试
        let (o1, n1) = CffexRollScheduler::staggered_weights(1, 3, 4);
        assert!((o1 - 2.0 / 3.0).abs() < 1e-12 && (n1 - 1.0 / 3.0).abs() < 1e-12);
        let (o2, n2) = CffexRollScheduler::staggered_weights(2, 3, 3);
        assert!((o2 - 1.0 / 3.0).abs() < 1e-12 && (n2 - 2.0 / 3.0).abs() < 1e-12);
        assert_eq!(CffexRollScheduler::staggered_weights(3, 3, 2), (0.0, 1.0));
        assert_eq!(CffexRollScheduler::staggered_weights(1, 3, 1), (0.0, 1.0)); // D-1 强制完成

        // MockContext 端到端测试 R1 D-3 & R3a 分批换月
        let dates = vec![
            DateInt::from_ymd(2023, 2, 13).unwrap(), // D-4
            DateInt::from_ymd(2023, 2, 14).unwrap(), // D-3
            DateInt::from_ymd(2023, 2, 15).unwrap(), // D-2
            DateInt::from_ymd(2023, 2, 16).unwrap(), // D-1
        ];
        let mut ctx = MockContext::new(dates.clone()).with_futures_subportfolio(Money::cny_yuan(20_000_000));
        let if_cur = sym("IF2302.CCFX");
        let if_nxt = sym("IF2303.CCFX");
        let mk_bar = |s: Symbol, d: DateInt, px: i64, vol: i64, oi: i64| FutureBarView {
            symbol: s,
            trade_date: d,
            pre_close: Price::cny_yuan(px),
            pre_settle: Price::cny_yuan(px),
            open: Price::cny_yuan(px),
            high: Price::cny_yuan(px + 20),
            low: Price::cny_yuan(px - 20),
            close: Price::cny_yuan(px),
            settle: Price::cny_yuan(px),
            volume: Qty::shares(vol),
            amount: Money::cny_yuan(px * vol * 300),
            open_interest: Qty::shares(oi),
            limit_up: Price::cny_yuan(px + 400),
            limit_down: Price::cny_yuan(px - 400),
        };
        let info_cur = FutureInfoView {
            symbol: if_cur,
            product: FutureProduct::If,
            underlying_index: sym(IDX_CSI300),
            multiplier: 300,
            tick_size: Price::cny_raw(200),
            list_date: DateInt::from_ymd(2022, 12, 19).unwrap(),
            delist_date: DateInt::from_ymd(2023, 2, 17).unwrap(),
            last_delivery_date: DateInt::from_ymd(2023, 2, 17).unwrap(),
        };
        let info_nxt = FutureInfoView {
            symbol: if_nxt,
            product: FutureProduct::If,
            underlying_index: sym(IDX_CSI300),
            multiplier: 300,
            tick_size: Price::cny_raw(200),
            list_date: DateInt::from_ymd(2023, 1, 23).unwrap(),
            delist_date: DateInt::from_ymd(2023, 3, 17).unwrap(),
            last_delivery_date: DateInt::from_ymd(2023, 3, 17).unwrap(),
        };
        let bars_cur: Vec<FutureBarView> = dates.iter().map(|&d| mk_bar(if_cur, d, 4100, 5000, 10000)).collect();
        let bars_nxt: Vec<FutureBarView> = dates.iter().map(|&d| mk_bar(if_nxt, d, 4090, 6000, 12000)).collect();
        ctx.add_future(info_cur, bars_cur);
        ctx.add_future(info_nxt, bars_nxt);

        let mut sched = CffexRollScheduler::new(RollPolicyKind::StaggeredDays { start_d: 3, days: 3 });
        // Day 0 (D-4): 持有近月 if_cur
        ctx.set_day_phase(0, TradingPhase::OnBarOpen);
        let p0 = {
            let oc = BarOpenContext::new(&mut ctx);
            sched.plan_leg(&oc, FutureProduct::If, 12_000_000.0, dates[0])
        };
        assert_eq!(p0.target_contracts.len(), 1);
        assert_eq!(p0.target_contracts[0].0, if_cur);

        // Day 1 (D-3): 启动 3 日分批，同时持有 if_cur (2/3) + if_nxt (1/3)
        ctx.set_day_phase(1, TradingPhase::OnBarOpen);
        let p1 = {
            let oc = BarOpenContext::new(&mut ctx);
            sched.plan_leg(&oc, FutureProduct::If, 12_000_000.0, dates[1])
        };
        assert!(p1.rolled_this_bar);
        assert_eq!(p1.target_contracts.len(), 2);
        assert_eq!(p1.target_contracts[0].0, if_cur);
        assert_eq!(p1.target_contracts[1].0, if_nxt);

        // Day 3 (D-1): 强制完成全切 if_nxt
        ctx.set_day_phase(2, TradingPhase::OnBarOpen);
        {
            let oc = BarOpenContext::new(&mut ctx);
            let _ = sched.plan_leg(&oc, FutureProduct::If, 12_000_000.0, dates[2]);
        }
        ctx.set_day_phase(3, TradingPhase::OnBarOpen);
        let p3 = {
            let oc = BarOpenContext::new(&mut ctx);
            sched.plan_leg(&oc, FutureProduct::If, 12_000_000.0, dates[3])
        };
        assert_eq!(p3.target_contracts.len(), 1);
        assert_eq!(p3.target_contracts[0].0, if_nxt);
    }

    #[test]
    fn test_unbiased_open_exec_spot_pnl_zero_convexity_bias() {
        // 构造一个震荡回原点的指数路径（起止点均为 5000），恒定做空 10 手 IC (m=200)
        // 精确无基差现货做空净损益必为 0.0，而 v1.0.1 的 -N_t * r_t 会因凸性误差产生显著负偏差！
        let path: [(f64, f64, f64); 4] = [
            (5000.0, 5050.0, 5200.0),
            (5200.0, 5150.0, 4900.0),
            (4900.0, 4920.0, 5100.0),
            (5100.0, 5040.0, 5000.0),
        ];
        let lots = 10_i64;
        let mult = 200.0_f64;
        let mut exact_sum = 0.0_f64;
        let mut biased_v1_sum = 0.0_f64;
        for &(pc, o, c) in &path {
            exact_sum += exact_open_exec_spot_short_pnl(lots, lots, mult, pc, o, c);
            let r = (c - pc) / pc;
            // v1.0.1 错误公式：使用当日收盘价估值 N_t 乘以 r_t -> 注入 -N_{t-1} * r_t^2 负向偏差
            biased_v1_sum -= (lots as f64) * mult * c * r;
        }
        assert!(exact_sum.abs() < 1e-9, "exact spot short PnL must be 0 on closed loop, got {exact_sum}");
        assert!(biased_v1_sum < -50_000.0, "v1.0.1 formula should exhibit large negative convexity bias, got {biased_v1_sum}");

        // 变仓位场景：Day 1 开盘前持 10 手，开盘加仓至 20 手（隔夜 10 手吃 O-C_prev，日内 20 手吃 C-O）
        let exact_change = exact_open_exec_spot_short_pnl(10, 20, 200.0, 5000.0, 5050.0, 5100.0);
        let manual = -10.0 * 200.0 * (5050.0 - 5000.0) - 20.0 * 200.0 * (5100.0 - 5050.0);
        assert!((exact_change - manual).abs() < 1e-9);
    }

    #[test]
    fn test_unbiased_4fut_spot_and_mtm_accounting() {
        let path: [(f64, f64, f64); 4] = [
            (5000.0, 5050.0, 5200.0),
            (5200.0, 5150.0, 4900.0),
            (4900.0, 4920.0, 5100.0),
            (5100.0, 5040.0, 5000.0),
        ];
        let mut s300 = 0.0;
        let mut s200 = 0.0;
        for &(pc, o, c) in &path {
            s300 += exact_open_exec_spot_short_pnl(5, 5, 300.0, pc, o, c);
            s200 += exact_open_exec_spot_short_pnl(10, 10, 200.0, pc, o, c);
        }
        assert!(s300.abs() < 1e-9 && s200.abs() < 1e-9);

        // 单合约开仓->持仓->平仓三日无负债盯市闭合校验（IM=200）
        let p1 = contract_mtm_pnl_yuan(0.0, 0.0, -2.0, 6010.0, 200.0, -2.0 * 6000.0, 55.2);
        let p2 = contract_mtm_pnl_yuan(-2.0, 6010.0, -2.0, 5980.0, 200.0, 0.0, 0.0);
        let p3 = contract_mtm_pnl_yuan(-2.0, 5980.0, 0.0, 0.0, 200.0, 2.0 * 5950.0, 55.2);
        let exp_tot = 2.0 * (6000.0 - 5950.0) * 200.0 - 110.4;
        assert!((p1 + p2 + p3 - exp_tot).abs() < 1e-9);
    }

    #[test]
    fn test_4fut_roll_scheduler_dynamic_multipliers_and_im_probe() {
        let d_pre = DateInt::from_ymd(2022, 7, 21).unwrap();
        let d_list = DateInt::from_ymd(2022, 7, 22).unwrap();
        let d_delist = DateInt::from_ymd(2022, 8, 19).unwrap();
        let mut ctx = MockContext::new(vec![d_pre, d_list])
            .with_futures_subportfolio(Money::cny_yuan(20_000_000));

        let mk_bar = |s: Symbol, d: DateInt, px: i64, mult: i64| FutureBarView {
            symbol: s,
            trade_date: d,
            pre_close: Price::cny_yuan(px),
            pre_settle: Price::cny_yuan(px),
            open: Price::cny_yuan(px),
            high: Price::cny_yuan(px + 20),
            low: Price::cny_yuan(px - 20),
            close: Price::cny_yuan(px),
            settle: Price::cny_yuan(px),
            volume: Qty::shares(5000),
            amount: Money::cny_yuan(px * 5000 * mult),
            open_interest: Qty::shares(10000),
            limit_up: Price::cny_yuan(px + 400),
            limit_down: Price::cny_yuan(px - 400),
        };
        let ih_sym = sym("IH2208.CCFX");
        let im_sym = sym("IM2208.CCFX");
        ctx.add_future(
            FutureInfoView {
                symbol: ih_sym,
                product: FutureProduct::Ih,
                underlying_index: sym(IDX_SSE50),
                multiplier: 300,
                tick_size: Price::cny_raw(200),
                list_date: DateInt::from_ymd(2022, 6, 20).unwrap(),
                delist_date: d_delist,
                last_delivery_date: d_delist,
            },
            vec![mk_bar(ih_sym, d_pre, 2850, 300), mk_bar(ih_sym, d_list, 2860, 300)],
        );
        ctx.add_future(
            FutureInfoView {
                symbol: im_sym,
                product: FutureProduct::Im,
                underlying_index: sym(IDX_CSI1000),
                multiplier: 200,
                tick_size: Price::cny_raw(200),
                list_date: d_list,
                delist_date: d_delist,
                last_delivery_date: d_delist,
            },
            vec![mk_bar(im_sym, d_pre, 7000, 200), mk_bar(im_sym, d_list, 7000, 200)],
        );

        ctx.set_day_phase(0, TradingPhase::OnBarOpen);
        {
            let oc = BarOpenContext::new(&mut ctx);
            assert!(is_product_tradable_today(&oc, FutureProduct::Ih, d_pre));
            assert!(!is_product_tradable_today(&oc, FutureProduct::Im, d_pre));
        }
        ctx.set_day_phase(1, TradingPhase::OnBarOpen);
        {
            let oc = BarOpenContext::new(&mut ctx);
            assert!(is_product_tradable_today(&oc, FutureProduct::Ih, d_list));
            assert!(is_product_tradable_today(&oc, FutureProduct::Im, d_list));
        }
    }

    #[test]
    fn test_full_4fut_mock_context_lifecycle() {
        let mut ctx = MockContext::synthetic("cn_a", &["alpha", "alpha_b", "alpha_c"])
            .with_futures_subportfolio(Money::cny_yuan(20_000_000));
        let d0 = ctx.current_date();
        let d_delist = DateInt(d0.0 + 30);
        for (code, prod, idx, mult, px) in [
            ("IH2303.CCFX", FutureProduct::Ih, IDX_SSE50, 300, 2700),
            ("IF2303.CCFX", FutureProduct::If, IDX_CSI300, 300, 4000),
            ("IC2303.CCFX", FutureProduct::Ic, IDX_CSI500, 200, 6000),
            ("IM2303.CCFX", FutureProduct::Im, IDX_CSI1000, 200, 6800),
        ] {
            let s = sym(code);
            let info = FutureInfoView {
                symbol: s,
                product: prod,
                underlying_index: sym(idx),
                multiplier: mult,
                tick_size: Price::cny_raw(200),
                list_date: DateInt(d0.0 - 30),
                delist_date: d_delist,
                last_delivery_date: d_delist,
            };
            let bars: Vec<FutureBarView> = (0..3)
                .map(|i| FutureBarView {
                    symbol: s,
                    trade_date: DateInt(d0.0 + i),
                    pre_close: Price::cny_yuan(px),
                    pre_settle: Price::cny_yuan(px),
                    open: Price::cny_yuan(px),
                    high: Price::cny_yuan(px + 10),
                    low: Price::cny_yuan(px - 10),
                    close: Price::cny_yuan(px),
                    settle: Price::cny_yuan(px),
                    volume: Qty::shares(5000),
                    amount: Money::cny_yuan(px * 5000 * i64::from(mult)),
                    open_interest: Qty::shares(10000),
                    limit_up: Price::cny_yuan(px + 400),
                    limit_down: Price::cny_yuan(px - 400),
                })
                .collect();
            ctx.add_future(info, bars);
        }

        for (en_ih, en_im, pre_cap) in [
            ("0", "0", "0"),
            ("1", "0", "0"),
            ("0", "1", "0"),
            ("0", "1", "1"),
            ("1", "1", "0"),
        ] {
            let mut strat = RidgefordAbsV24Fut::default();
            let mut pmap = BTreeMap::new();
            pmap.insert("top_k".to_owned(), "10".to_owned());
            pmap.insert("hold_buffer_k".to_owned(), "20".to_owned());
            pmap.insert("min_avg_amount_wan".to_owned(), "0".to_owned());
            pmap.insert("min_circ_cap_yi".to_owned(), "0".to_owned());
            pmap.insert("min_list_days".to_owned(), "0".to_owned());
            pmap.insert("risk_tier".to_owned(), "CUSTOM".to_owned());
            pmap.insert("hedge_mode".to_owned(), "CONSTITUENT_MATCHED".to_owned());
            pmap.insert("hedge_ratio_pct".to_owned(), "80".to_owned());
            pmap.insert("satellite_max_pct".to_owned(), "20".to_owned());
            pmap.insert("enable_ih".to_owned(), en_ih.to_owned());
            pmap.insert("enable_im".to_owned(), en_im.to_owned());
            pmap.insert("pre_im_cap_mode".to_owned(), pre_cap.to_owned());
            pmap.insert("roll_policy".to_owned(), "FIXED_D_MINUS".to_owned());
            pmap.insert("roll_lead_days".to_owned(), "5".to_owned());
            let parsed = Params::from_map(&pmap).expect("params");

            ctx.set_day_phase(0, TradingPhase::Init);
            {
                let mut ic = InitContext::new(&mut ctx);
                strat.init(&mut ic, parsed).expect("init");
            }
            for day in 0..3 {
                ctx.set_day_phase(day, TradingPhase::OnBarOpen);
                {
                    let mut oc = BarOpenContext::new(&mut ctx);
                    strat.on_bar_open(&mut oc).expect("open");
                }
                ctx.set_day_phase(day, TradingPhase::AfterTrading);
                {
                    let mut ac = AfterTradingContext::new(&mut ctx);
                    strat.on_after_trading(&mut ac).expect("after");
                }
            }
            ctx.set_day_phase(2, TradingPhase::Finish);
            {
                let mut fc = FinishContext::new(&mut ctx);
                strat.on_finish(&mut fc).expect("finish");
            }
        }
    }

    #[test]
    fn test_full_strategy_mock_context_lifecycle() {
        let mut ctx = MockContext::synthetic("cn_a", &["alpha", "alpha_b"])
            .with_futures_subportfolio(Money::cny_yuan(20_000_000));
        let d0 = ctx.current_date();
        let d_delist = DateInt(d0.0 + 30);
        let mk_fut = |code: &str, prod: FutureProduct, idx: &str, mult: i32, px: i64| {
            let s = sym(code);
            let info = FutureInfoView {
                symbol: s,
                product: prod,
                underlying_index: sym(idx),
                multiplier: mult,
                tick_size: Price::cny_raw(200),
                list_date: DateInt(d0.0 - 30),
                delist_date: d_delist,
                last_delivery_date: d_delist,
            };
            let bars: Vec<FutureBarView> = (0..3)
                .map(|i| FutureBarView {
                    symbol: s,
                    trade_date: DateInt(d0.0 + i),
                    pre_close: Price::cny_yuan(px),
                    pre_settle: Price::cny_yuan(px),
                    open: Price::cny_yuan(px),
                    high: Price::cny_yuan(px + 10),
                    low: Price::cny_yuan(px - 10),
                    close: Price::cny_yuan(px),
                    settle: Price::cny_yuan(px),
                    volume: Qty::shares(5000),
                    amount: Money::cny_yuan(px * 5000 * i64::from(mult)),
                    open_interest: Qty::shares(10000),
                    limit_up: Price::cny_yuan(px + 400),
                    limit_down: Price::cny_yuan(px - 400),
                })
                .collect();
            (info, bars)
        };
        let (if_info, if_bars) = mk_fut("IF2303.CCFX", FutureProduct::If, IDX_CSI300, 300, 4000);
        let (ic_info, ic_bars) = mk_fut("IC2303.CCFX", FutureProduct::Ic, IDX_CSI500, 200, 6000);
        ctx.add_future(if_info, if_bars);
        ctx.add_future(ic_info, ic_bars);

        for mode in ["SHRUNK_MINVAR", "CONSTITUENT_MATCHED"] {
            let mut strat = RidgefordAbsV24Fut::default();
            let mut pmap = BTreeMap::new();
            pmap.insert("top_k".to_owned(), "10".to_owned());
            pmap.insert("hold_buffer_k".to_owned(), "20".to_owned());
            pmap.insert("min_avg_amount_wan".to_owned(), "0".to_owned());
            pmap.insert("min_circ_cap_yi".to_owned(), "0".to_owned());
            pmap.insert("min_list_days".to_owned(), "0".to_owned());
            pmap.insert("risk_tier".to_owned(), "BALANCED".to_owned());
            pmap.insert("hedge_mode".to_owned(), mode.to_owned());
            pmap.insert("roll_policy".to_owned(), "DOMINANT".to_owned());
            let parsed = Params::from_map(&pmap).expect("params");

            ctx.set_day_phase(0, TradingPhase::Init);
            {
                let mut ic = InitContext::new(&mut ctx);
                strat.init(&mut ic, parsed).expect("init");
            }
            for day in 0..3 {
                ctx.set_day_phase(day, TradingPhase::OnBarOpen);
                {
                    let mut oc = BarOpenContext::new(&mut ctx);
                    strat.on_bar_open(&mut oc).expect("open");
                }
                ctx.set_day_phase(day, TradingPhase::AfterTrading);
                {
                    let mut ac = AfterTradingContext::new(&mut ctx);
                    strat.on_after_trading(&mut ac).expect("after");
                }
            }
            ctx.set_day_phase(2, TradingPhase::Finish);
            {
                let mut fc = FinishContext::new(&mut ctx);
                strat.on_finish(&mut fc).expect("finish");
            }
        }
    }

    #[test]
    fn test_rank_power_and_softmax_weights_monotonic_and_capped() {
        // 构造 20 只标的，分布在 5 个行业（每行业 4 只），其中 S0 故意占据前 4 排名以触发行业顶与单票帽投影
        let syms: Vec<Symbol> = (0..20)
            .map(|i| sym(&format!("600{:03}.SH", 100 + i)))
            .collect();
        let mut sectors = BTreeMap::new();
        let mut raw_scores = BTreeMap::new();
        for (i, &s) in syms.iter().enumerate() {
            let sec = format!("SEC_{}", i / 4);
            sectors.insert(s, sec);
            // 包含 1 个极端正异常值验证 SOFTMAX [-3, 3] 截断防坍缩
            let sc = if i == 0 { 1000.0 } else { 20.0 - (i as f64) };
            raw_scores.insert(s, sc);
        }

        // 打乱入选顺序（模拟缓冲带保留老仓排在前面），验证按 ranked 正确恢复信号单调性
        let mut shuffled = syms.clone();
        shuffled.reverse();

        let total_bps = 9700;
        let single_cap = 600;
        let sec_cap = sector_weight_cap_bps(total_bps, 22); // 2134 bps

        // 1. RANK_POWER (gamma = 0.5 & 1.0)
        for gamma in [0.5_f64, 1.0_f64] {
            let w = allocate_rank_power_weights(
                &shuffled,
                &syms,
                &sectors,
                gamma,
                single_cap,
                sec_cap,
                total_bps,
            );
            assert_eq!(w.len(), 20);
            assert_eq!(w.values().copied().sum::<i32>(), total_bps);
            for (&s, &wb) in &w {
                assert!(wb > 0 && wb <= single_cap, "single cap violated for {s}: {wb}");
            }
            let mut sec_totals: BTreeMap<&str, i32> = BTreeMap::new();
            for (&s, &wb) in &w {
                *sec_totals.entry(sectors[&s].as_str()).or_insert(0) += wb;
            }
            for (sec, st) in &sec_totals {
                assert!(*st <= sec_cap, "sector cap violated for {sec}: {st} > {sec_cap}");
            }
            // 同行业内严格非增单调（排名越靠前权重 >= 排名靠后）
            for grp in 0..5 {
                for j in 0..3 {
                    let hi = syms[grp * 4 + j];
                    let lo = syms[grp * 4 + j + 1];
                    assert!(
                        w[&hi] >= w[&lo],
                        "RANK_POWER gamma={gamma} monotonicity violated in SEC_{grp}: {} ({}) < {} ({})",
                        hi, w[&hi], lo, w[&lo]
                    );
                }
            }
            // 未触行业顶的相邻行业间严格按排名倾斜（SEC_1 > SEC_4）
            assert!(sec_totals["SEC_1"] > sec_totals["SEC_4"]);
        }

        // 2. SOFTMAX (tau = 2.0 & 1.0)
        for tau in [2.0_f64, 1.0_f64] {
            let w = allocate_softmax_weights(
                &shuffled,
                &syms,
                &raw_scores,
                &sectors,
                tau,
                single_cap,
                sec_cap,
                total_bps,
            );
            assert_eq!(w.len(), 20);
            assert_eq!(w.values().copied().sum::<i32>(), total_bps);
            for (&s, &wb) in &w {
                assert!(wb > 0 && wb <= single_cap, "SOFTMAX single cap violated for {s}: {wb}");
            }
            let mut sec_totals: BTreeMap<&str, i32> = BTreeMap::new();
            for (&s, &wb) in &w {
                *sec_totals.entry(sectors[&s].as_str()).or_insert(0) += wb;
            }
            for (sec, st) in &sec_totals {
                assert!(*st <= sec_cap, "SOFTMAX sector cap violated for {sec}: {st} > {sec_cap}");
            }
            // 验证 [-3, 3] 截断防极端值坍缩：最差标的不坍缩为 0 且单票帽受控
            assert!(w[&syms[19]] > 50, "SOFTMAX tau={tau} tail collapsed: {}", w[&syms[19]]);
            for grp in 0..5 {
                for j in 0..3 {
                    let hi = syms[grp * 4 + j];
                    let lo = syms[grp * 4 + j + 1];
                    assert!(
                        w[&hi] >= w[&lo],
                        "SOFTMAX tau={tau} monotonicity violated in SEC_{grp}: {} ({}) < {} ({})",
                        hi, w[&hi], lo, w[&lo]
                    );
                }
            }
        }
    }

    #[test]
    fn test_mock_context_weight_modes_e2e() {
        let mut ctx = MockContext::synthetic("cn_a", &["alpha", "alpha_b"])
            .with_futures_subportfolio(Money::cny_yuan(20_000_000));
        let d0 = ctx.current_date();
        let d_delist = DateInt(d0.0 + 30);
        for (code, prod, idx, mult, px) in [
            ("IF2303.CCFX", FutureProduct::If, IDX_CSI300, 300, 4000),
            ("IC2303.CCFX", FutureProduct::Ic, IDX_CSI500, 200, 6000),
        ] {
            let s = sym(code);
            let info = FutureInfoView {
                symbol: s,
                product: prod,
                underlying_index: sym(idx),
                multiplier: mult,
                tick_size: Price::cny_raw(200),
                list_date: DateInt(d0.0 - 30),
                delist_date: d_delist,
                last_delivery_date: d_delist,
            };
            let bars: Vec<FutureBarView> = (0..3)
                .map(|i| FutureBarView {
                    symbol: s,
                    trade_date: DateInt(d0.0 + i),
                    pre_close: Price::cny_yuan(px),
                    pre_settle: Price::cny_yuan(px),
                    open: Price::cny_yuan(px),
                    high: Price::cny_yuan(px + 10),
                    low: Price::cny_yuan(px - 10),
                    close: Price::cny_yuan(px),
                    settle: Price::cny_yuan(px),
                    volume: Qty::shares(5000),
                    amount: Money::cny_yuan(px * 5000 * i64::from(mult)),
                    open_interest: Qty::shares(10000),
                    limit_up: Price::cny_yuan(px + 400),
                    limit_down: Price::cny_yuan(px - 400),
                })
                .collect();
            ctx.add_future(info, bars);
        }

        for (mode, p_key, p_val) in [
            ("EQUAL", "weight_power_bps", "50"),
            ("RANK_POWER", "weight_power_bps", "100"),
            ("SOFTMAX", "weight_temp_bps", "200"),
        ] {
            let mut strat = RidgefordAbsV24Fut::default();
            let mut pmap = BTreeMap::new();
            pmap.insert("top_k".to_owned(), "10".to_owned());
            pmap.insert("hold_buffer_k".to_owned(), "20".to_owned());
            pmap.insert("max_sector_pct".to_owned(), "25".to_owned());
            pmap.insert("max_single_weight_bps".to_owned(), "1500".to_owned());
            pmap.insert("min_avg_amount_wan".to_owned(), "0".to_owned());
            pmap.insert("min_circ_cap_yi".to_owned(), "0".to_owned());
            pmap.insert("min_list_days".to_owned(), "0".to_owned());
            pmap.insert("weight_mode".to_owned(), mode.to_owned());
            pmap.insert(p_key.to_owned(), p_val.to_owned());
            pmap.insert("risk_tier".to_owned(), "BALANCED".to_owned());
            pmap.insert("hedge_mode".to_owned(), "SHRUNK_MINVAR".to_owned());
            pmap.insert("roll_policy".to_owned(), "DOMINANT".to_owned());
            let parsed = Params::from_map(&pmap).expect("params");

            ctx.set_day_phase(0, TradingPhase::Init);
            {
                let mut ic = InitContext::new(&mut ctx);
                strat.init(&mut ic, parsed).expect("init");
            }
            for day in 0..3 {
                ctx.set_day_phase(day, TradingPhase::OnBarOpen);
                {
                    let mut oc = BarOpenContext::new(&mut ctx);
                    strat.on_bar_open(&mut oc).expect("open");
                }
                ctx.set_day_phase(day, TradingPhase::AfterTrading);
                {
                    let mut ac = AfterTradingContext::new(&mut ctx);
                    strat.on_after_trading(&mut ac).expect("after");
                }
            }
            // 验证生成的股票桶权重非负、受单票帽约束且总额不超过预算
            if !strat.stock_alloc.book.is_empty() {
                let basket = strat.stock_alloc.book.target_weights_bps();
                let sum: i32 = basket.values().copied().sum();
                assert!(sum > 0 && sum <= 9700, "{mode}: invalid basket sum {sum}");
                for (&s, &wb) in &basket {
                    assert!(wb > 0 && wb <= 1500, "{mode}: single cap violated {s}={wb}");
                }
            }
            ctx.set_day_phase(2, TradingPhase::Finish);
            {
                let mut fc = FinishContext::new(&mut ctx);
                strat.on_finish(&mut fc).expect("finish");
            }
        }
    }

    #[test]
    fn test_mock_context_three_slot_e2e_wc0_degradation_and_overflow_guard() {
        let mk_ctx = |slots: &[&str]| {
            let mut ctx = MockContext::synthetic("cn_a", slots)
                .with_futures_subportfolio(Money::cny_yuan(15_000_000));
            let d0 = ctx.current_date();
            let d_delist = DateInt(d0.0 + 30);
            for (code, prod, idx, mult, px) in [
                ("IF2303.CCFX", FutureProduct::If, IDX_CSI300, 300, 4000),
                ("IC2303.CCFX", FutureProduct::Ic, IDX_CSI500, 200, 6000),
            ] {
                let s = sym(code);
                let info = FutureInfoView {
                    symbol: s,
                    product: prod,
                    underlying_index: sym(idx),
                    multiplier: mult,
                    tick_size: Price::cny_raw(200),
                    list_date: DateInt(d0.0 - 30),
                    delist_date: d_delist,
                    last_delivery_date: d_delist,
                };
                let bars: Vec<FutureBarView> = (0..3)
                    .map(|i| FutureBarView {
                        symbol: s,
                        trade_date: DateInt(d0.0 + i),
                        pre_close: Price::cny_yuan(px),
                        pre_settle: Price::cny_yuan(px),
                        open: Price::cny_yuan(px),
                        high: Price::cny_yuan(px + 10),
                        low: Price::cny_yuan(px - 10),
                        close: Price::cny_yuan(px),
                        settle: Price::cny_yuan(px),
                        volume: Qty::shares(5000),
                        amount: Money::cny_yuan(px * 5000 * i64::from(mult)),
                        open_interest: Qty::shares(10000),
                        limit_up: Price::cny_yuan(px + 400),
                        limit_down: Price::cny_yuan(px - 400),
                    })
                    .collect();
                ctx.add_future(info, bars);
            }
            ctx
        };

        let run_case = |slots: &[&str], wb: usize, wc: usize| -> BTreeMap<Symbol, i32> {
            let mut ctx = mk_ctx(slots);
            let mut strat = RidgefordAbsV24Fut::default();
            let mut pmap = BTreeMap::new();
            pmap.insert("top_k".to_owned(), "10".to_owned());
            pmap.insert("hold_buffer_k".to_owned(), "20".to_owned());
            pmap.insert("min_avg_amount_wan".to_owned(), "0".to_owned());
            pmap.insert("min_circ_cap_yi".to_owned(), "0".to_owned());
            pmap.insert("min_list_days".to_owned(), "0".to_owned());
            pmap.insert("alpha_b_weight_pct".to_owned(), wb.to_string());
            pmap.insert("alpha_c_weight_pct".to_owned(), wc.to_string());
            pmap.insert("vol_ortho_lambda_pct".to_owned(), "0".to_owned());
            pmap.insert("risk_tier".to_owned(), "CUSTOM".to_owned());
            pmap.insert("hedge_mode".to_owned(), "SHRUNK_MINVAR".to_owned());
            pmap.insert("hedge_ratio_pct".to_owned(), "50".to_owned());
            pmap.insert("fut_target_share_bps".to_owned(), "1500".to_owned());
            pmap.insert("fut_min_share_bps".to_owned(), "1250".to_owned());
            pmap.insert("fut_max_share_bps".to_owned(), "1900".to_owned());
            pmap.insert("roll_policy".to_owned(), "FIXED_D_MINUS".to_owned());
            pmap.insert("roll_lead_days".to_owned(), "5".to_owned());
            let parsed = Params::from_map(&pmap).expect("params");

            ctx.set_day_phase(0, TradingPhase::Init);
            {
                let mut ic = InitContext::new(&mut ctx);
                strat.init(&mut ic, parsed).expect("init");
            }
            for day in 0..3 {
                ctx.set_day_phase(day, TradingPhase::OnBarOpen);
                {
                    let mut oc = BarOpenContext::new(&mut ctx);
                    strat.on_bar_open(&mut oc).expect("open");
                }
                ctx.set_day_phase(day, TradingPhase::AfterTrading);
                {
                    let mut ac = AfterTradingContext::new(&mut ctx);
                    strat.on_after_trading(&mut ac).expect("after");
                }
            }
            ctx.set_day_phase(2, TradingPhase::Finish);
            {
                let mut fc = FinishContext::new(&mut ctx);
                strat.on_finish(&mut fc).expect("finish");
            }
            if wc == 0 {
                assert!(
                    !ctx.queried_factor_slots().contains("alpha_c"),
                    "alpha_c must not be queried when alpha_c_weight_pct == 0"
                );
            }
            strat.stock_alloc.book.target_weights_bps()
        };

        // 1. 正常三槽位运行 (25 / 35 / 40)
        let b_3slot = run_case(&["alpha", "alpha_b", "alpha_c"], 35, 40);
        assert!(!b_3slot.is_empty());
        assert!(b_3slot.values().copied().sum::<i32>() <= 9700);

        // 2. w_c == 0 退化一致性（挂不挂 alpha_c 均输出完全相同的目标持仓篮子）
        let b_dual_2slot = run_case(&["alpha", "alpha_b"], 40, 0);
        let b_dual_3slot_wc0 = run_case(&["alpha", "alpha_b", "alpha_c"], 40, 0);
        assert_eq!(b_dual_2slot, b_dual_3slot_wc0);

        // 3. 越界权重 w_b + w_c > 100 安全归一化无 panic
        let b_overflow = run_case(&["alpha", "alpha_b", "alpha_c"], 70, 50);
        assert!(!b_overflow.is_empty());
        assert!(b_overflow.values().copied().sum::<i32>() <= 9700);
    }

    #[test]
    fn test_target_net_beta_math_and_zero_proxy_invariants() {
        let eq = 100_000_000.0;
        let stock_n = 75_000_000.0; // equity_scale = 0.75
        let shares = [0.10, 0.20, 0.30, 0.20, 0.20]; // hedgeable = 0.80 (with IH+IM), other = 0.20

        // 1. 可达目标：所有 beta=1.0 -> gross_total=0.75, hedgeable_total=0.60, target=0.40 -> h=(0.75-0.40)/0.60
        let t_hit = ConstituentMatchedHedgeEngine::compute_from_5bucket_betas_with_target_beta(
            stock_n, eq, shares, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 0.40, 0, true, true,
        );
        let exp_h = (0.75 - 0.40) / 0.60;
        assert!((t_hit.diag_eff_hedge_ratio.unwrap() - exp_h).abs() < 1e-12);
        assert!(!t_hit.diag_target_beta_saturated);
        assert!((t_hit.diag_net_beta_total_est.unwrap() - 0.40).abs() < 1e-12);
        assert!((t_hit.ih_notional_yuan - stock_n * exp_h * 0.10).abs() < 1e-6);
        assert!((t_hit.im_notional_yuan - stock_n * exp_h * 0.20).abs() < 1e-6);

        // 2. 饱和封顶：目标过低（0.10 < unhedgeable 0.15）-> h 封顶 1.0，零代理超额空单
        let t_sat = ConstituentMatchedHedgeEngine::compute_from_5bucket_betas_with_target_beta(
            stock_n, eq, shares, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 0.10, 0, true, true,
        );
        assert!((t_sat.diag_eff_hedge_ratio.unwrap() - 1.0).abs() < 1e-12);
        assert!(t_sat.diag_target_beta_saturated);
        assert!((t_sat.diag_net_beta_total_est.unwrap() - 0.15).abs() < 1e-12);
        assert!((t_sat.if_notional_yuan - stock_n * 0.20).abs() < 1e-6);

        // 3. 纯 B_other 桶 -> h=0.0，四品种空单全 0（严格零代理对冲）
        let t_other = ConstituentMatchedHedgeEngine::compute_from_5bucket_betas_with_target_beta(
            stock_n,
            eq,
            [0.0, 0.0, 0.0, 0.0, 1.0],
            1.0,
            1.0,
            1.0,
            1.0,
            1.0,
            1.1,
            0.40,
            0,
            true,
            true,
        );
        assert_eq!(t_other.diag_eff_hedge_ratio, Some(0.0));
        assert!(t_other.diag_target_beta_saturated);
        assert_eq!(t_other.ih_notional_yuan, 0.0);
        assert_eq!(t_other.if_notional_yuan, 0.0);
        assert_eq!(t_other.ic_notional_yuan, 0.0);
        assert_eq!(t_other.im_notional_yuan, 0.0);

        // 4. 目标高于 gross_beta -> h=0.0，不反向做多股指期货
        let t_hi = ConstituentMatchedHedgeEngine::compute_from_5bucket_betas_with_target_beta(
            stock_n, eq, shares, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 0.90, 0, true, true,
        );
        assert_eq!(t_hi.diag_eff_hedge_ratio, Some(0.0));
        assert!(!t_hi.diag_target_beta_saturated);
        assert!((t_hi.diag_net_beta_total_est.unwrap() - 0.75).abs() < 1e-12);

        // 5. dd_boost 叠加并夹紧在 1.0
        let t_boost = ConstituentMatchedHedgeEngine::compute_from_5bucket_betas_with_target_beta(
            stock_n, eq, shares, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 0.40, 10, true, true,
        );
        assert!((t_boost.diag_eff_hedge_ratio.unwrap() - (exp_h + 0.10)).abs() < 1e-12);
        let t_boost_cap =
            ConstituentMatchedHedgeEngine::compute_from_5bucket_betas_with_target_beta(
                stock_n, eq, shares, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 0.20, 20, true, true,
            );
        assert!((t_boost_cap.diag_eff_hedge_ratio.unwrap() - 1.0).abs() < 1e-12);

        // 6. IM 上市前（im_active_today=false）：IM 严格为 0，仅按可对冲桶 (300+500) 反推
        let t_pre_im = ConstituentMatchedHedgeEngine::compute_from_5bucket_betas_with_target_beta(
            stock_n, eq, shares, 0.0, 1.0, 1.0, 0.0, 1.0, 1.0, 0.40, 0, false, false,
        );
        // hedgeable_stock = 0.30 + 0.30 = 0.60 -> hedgeable_total = 0.45, gross_total = 0.75
        let exp_h_pre = (0.75 - 0.40) / 0.45;
        assert_eq!(t_pre_im.im_notional_yuan, 0.0);
        assert!((t_pre_im.diag_eff_hedge_ratio.unwrap() - exp_h_pre).abs() < 1e-12);
        assert!((t_pre_im.if_notional_yuan - stock_n * exp_h_pre * 0.30).abs() < 1e-6);
        assert!((t_pre_im.ic_notional_yuan - stock_n * exp_h_pre * 0.30).abs() < 1e-6);
    }

    #[test]
    fn test_target_net_beta_init_validation() {
        let try_init = |pairs: &[(&str, &str)]| -> StrategyResult<Option<usize>> {
            let mut ctx = MockContext::new(vec![DateInt::from_ymd(2024, 1, 2).unwrap()])
                .with_futures_subportfolio(Money::cny_yuan(20_000_000));
            ctx.set_day_phase(0, TradingPhase::Init);
            let mut pmap = BTreeMap::new();
            for &(k, v) in pairs {
                pmap.insert(k.to_owned(), v.to_owned());
            }
            let parsed = Params::from_map(&pmap).expect("params");
            let mut strat = RidgefordAbsV24Fut::default();
            let mut ic = InitContext::new(&mut ctx);
            strat.init(&mut ic, parsed)?;
            Ok(strat.budget.target_net_beta_pct)
        };

        assert_eq!(
            try_init(&[("hedge_mode", "CONSTITUENT_MATCHED")]).unwrap(),
            None
        );
        assert_eq!(
            try_init(&[
                ("hedge_mode", "CONSTITUENT_MATCHED"),
                ("hedge_ratio_pct", "50"),
                ("target_net_beta_pct", "40"),
            ])
            .unwrap(),
            Some(40)
        );
        assert!(
            try_init(&[("hedge_mode", "FIXED"), ("target_net_beta_pct", "40")]).is_err()
        );
        assert!(
            try_init(&[
                ("hedge_mode", "SHRUNK_MINVAR"),
                ("target_net_beta_pct", "40"),
            ])
            .is_err()
        );
        assert!(
            try_init(&[
                ("hedge_mode", "CONSTITUENT_MATCHED"),
                ("hedge_ratio_if_pct", "50"),
                ("target_net_beta_pct", "40"),
            ])
            .is_err()
        );
    }

    #[test]
    fn test_target_net_beta_mock_context_e2e() {
        let mk_ctx = || {
            let mut ctx = MockContext::synthetic("cn_a", &["alpha"]);
            ctx.set_cash(Money::cny_yuan(80_000_000));
            let mut ctx = ctx.with_futures_subportfolio(Money::cny_yuan(20_000_000));
            let d0 = ctx.current_date();
            let d_delist = DateInt(d0.0 + 30);
            for (code, prod, idx, mult, px) in [
                ("IF2303.CCFX", FutureProduct::If, IDX_CSI300, 300, 4000),
                ("IC2303.CCFX", FutureProduct::Ic, IDX_CSI500, 200, 6000),
            ] {
                let s = sym(code);
                let info = FutureInfoView {
                    symbol: s,
                    product: prod,
                    underlying_index: sym(idx),
                    multiplier: mult,
                    tick_size: Price::cny_raw(200),
                    list_date: DateInt(d0.0 - 30),
                    delist_date: d_delist,
                    last_delivery_date: d_delist,
                };
                let bars: Vec<FutureBarView> = (0..3)
                    .map(|i| FutureBarView {
                        symbol: s,
                        trade_date: DateInt(d0.0 + i),
                        pre_close: Price::cny_yuan(px),
                        pre_settle: Price::cny_yuan(px),
                        open: Price::cny_yuan(px),
                        high: Price::cny_yuan(px + 10),
                        low: Price::cny_yuan(px - 10),
                        close: Price::cny_yuan(px),
                        settle: Price::cny_yuan(px),
                        volume: Qty::shares(5000),
                        amount: Money::cny_yuan(px * 5000 * i64::from(mult)),
                        open_interest: Qty::shares(10000),
                        limit_up: Price::cny_yuan(px + 400),
                        limit_down: Price::cny_yuan(px - 400),
                    })
                    .collect();
                ctx.add_future(info, bars);
            }
            ctx
        };

        let run_case = |hedge_ratio_pct: &str, target_net_beta_pct: &str| {
            let mut ctx = mk_ctx();
            let mut strat = RidgefordAbsV24Fut::default();
            let mut pmap = BTreeMap::new();
            pmap.insert("top_k".to_owned(), "10".to_owned());
            pmap.insert("hold_buffer_k".to_owned(), "20".to_owned());
            pmap.insert("min_avg_amount_wan".to_owned(), "0".to_owned());
            pmap.insert("min_circ_cap_yi".to_owned(), "0".to_owned());
            pmap.insert("min_list_days".to_owned(), "0".to_owned());
            pmap.insert("risk_tier".to_owned(), "CUSTOM".to_owned());
            pmap.insert("hedge_mode".to_owned(), "CONSTITUENT_MATCHED".to_owned());
            pmap.insert("hedge_ratio_pct".to_owned(), hedge_ratio_pct.to_owned());
            pmap.insert(
                "target_net_beta_pct".to_owned(),
                target_net_beta_pct.to_owned(),
            );
            pmap.insert("beta_prior_shrink_pct".to_owned(), "100".to_owned());
            pmap.insert("roll_policy".to_owned(), "FIXED_D_MINUS".to_owned());
            pmap.insert("roll_lead_days".to_owned(), "5".to_owned());
            let parsed = Params::from_map(&pmap).expect("params");

            ctx.set_day_phase(0, TradingPhase::Init);
            {
                let mut ic = InitContext::new(&mut ctx);
                strat.init(&mut ic, parsed).expect("init");
            }
            for day in 0..3 {
                ctx.set_day_phase(day, TradingPhase::OnBarOpen);
                {
                    let mut oc = BarOpenContext::new(&mut ctx);
                    strat.on_bar_open(&mut oc).expect("open");
                }
                ctx.set_day_phase(day, TradingPhase::AfterTrading);
                {
                    let mut ac = AfterTradingContext::new(&mut ctx);
                    strat.on_after_trading(&mut ac).expect("after");
                }
            }
            ctx.set_day_phase(2, TradingPhase::Finish);
            {
                let mut fc = FinishContext::new(&mut ctx);
                strat.on_finish(&mut fc).expect("finish");
            }
            (strat.telemetry, ctx.logs().to_vec())
        };

        // 1. 关闭锚定（target_net_beta_pct = -1）：完全走原路径，零 target_beta 记账与日志
        let (tel_off, logs_off) = run_case("50", "-1");
        assert_eq!(tel_off.target_beta_days, 0);
        assert!(tel_off.hedge_days >= 1);
        assert!(
            logs_off
                .iter()
                .all(|(_, msg)| !msg.contains("v2_target_net_beta:"))
        );

        // 2. 开启锚定且静态 hedge_ratio_pct = 0：仍正常激活；MockContext 合成池 w_300=100%, equity_scale=0.776 -> h=(0.776-0.40)/0.776
        let (tel_on, logs_on) = run_case("0", "40");
        let exp_h = (0.776_f64 - 0.40_f64) / 0.776_f64;
        assert_eq!(tel_on.target_beta_days, 2);
        assert_eq!(tel_on.target_beta_sat_days, 0);
        assert!(((tel_on.sum_eff_hedge_ratio / 2.0) - exp_h).abs() < 1e-9);
        assert!(((tel_on.sum_net_beta_total_est / 2.0) - 0.40).abs() < 1e-9);
        assert!(tel_on.sum_notional_yuan[1] > 0.0); // IF shorts opened
        assert_eq!(tel_on.sum_notional_yuan[0], 0.0); // IH disabled
        assert_eq!(tel_on.sum_notional_yuan[2], 0.0); // zero CSI500 weight -> zero IC proxy
        assert_eq!(tel_on.sum_notional_yuan[3], 0.0); // IM disabled
        assert!(
            logs_on
                .iter()
                .any(|(_, msg)| msg.contains("supersedes static hedge_ratio_pct (0%)"))
        );
        assert!(
            logs_on
                .iter()
                .any(|(_, msg)| msg.contains("v2_target_net_beta:"))
        );
    }
}
