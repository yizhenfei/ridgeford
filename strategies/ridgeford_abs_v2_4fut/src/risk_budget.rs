use qsuite_strategy_sdk::*;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum RiskTier {
    Custom,
    Conservative,
    Balanced,
    Growth,
}

impl RiskTier {
    pub fn parse(s: &str) -> StrategyResult<Self> {
        match s {
            "CUSTOM" => Ok(Self::Custom),
            "CONSERVATIVE" => Ok(Self::Conservative),
            "BALANCED" => Ok(Self::Balanced),
            "GROWTH" => Ok(Self::Growth),
            other => Err(format!("invalid risk_tier: {other}")),
        }
    }
}

/// 标准化风险预算契约（与上游冻结 Alpha 信号正交解耦）。
#[derive(Clone, Copy, Debug)]
pub struct RiskBudgetConfig {
    pub tier: RiskTier,
    pub fut_target_share_bps: i32,
    pub fut_min_share_bps: i32,
    pub fut_max_share_bps: i32,
    pub max_stock_weight_bps: i32,
    pub hedge_ratio_pct: usize,
    pub hedge_ratio_ih_pct: usize,
    pub hedge_ratio_if_pct: usize,
    pub hedge_ratio_ic_pct: usize,
    pub hedge_ratio_im_pct: usize,
    pub target_net_beta_pct: Option<usize>,
    pub satellite_max_pct: usize,
    pub sat_vol_budget_pct: usize,
    pub fut_max_margin_pct: usize,
    pub hedge_deadband_pct: usize,
    pub dd_guard_enabled: bool,
    pub dd_guard_trigger_pct: usize,
    pub dd_guard_recover_pct: usize,
    pub dd_guard_boost_pct: usize,
}

impl RiskBudgetConfig {
    /// 生成三档预设默认值；`is_mech_b` 决定机制 A 与机制 B 的预设对冲率映射。
    /// 所有档位静态默认 `dd_guard_enabled = false`（仅由显式消融开关开启）。
    pub fn preset(tier: RiskTier, is_mech_b: bool) -> Self {
        match tier {
            RiskTier::Conservative => Self {
                tier,
                fut_target_share_bps: 2500,
                fut_min_share_bps: 2000,
                fut_max_share_bps: 3000,
                max_stock_weight_bps: 9700,
                hedge_ratio_pct: if is_mech_b { 80 } else { 70 },
                hedge_ratio_ih_pct: if is_mech_b { 80 } else { 70 },
                hedge_ratio_if_pct: if is_mech_b { 80 } else { 70 },
                hedge_ratio_ic_pct: if is_mech_b { 80 } else { 70 },
                hedge_ratio_im_pct: if is_mech_b { 80 } else { 70 },
                target_net_beta_pct: None,
                satellite_max_pct: 25,
                sat_vol_budget_pct: 0,
                fut_max_margin_pct: 60,
                hedge_deadband_pct: 6,
                dd_guard_enabled: false,
                dd_guard_trigger_pct: 6,
                dd_guard_recover_pct: 3,
                dd_guard_boost_pct: 10,
            },
            RiskTier::Balanced => Self {
                tier,
                fut_target_share_bps: 2000,
                fut_min_share_bps: 1500,
                fut_max_share_bps: 2500,
                max_stock_weight_bps: 9700,
                hedge_ratio_pct: if is_mech_b { 70 } else { 50 },
                hedge_ratio_ih_pct: if is_mech_b { 70 } else { 50 },
                hedge_ratio_if_pct: if is_mech_b { 70 } else { 50 },
                hedge_ratio_ic_pct: if is_mech_b { 70 } else { 50 },
                hedge_ratio_im_pct: if is_mech_b { 70 } else { 50 },
                target_net_beta_pct: None,
                satellite_max_pct: 35,
                sat_vol_budget_pct: 0,
                fut_max_margin_pct: 70,
                hedge_deadband_pct: 6,
                dd_guard_enabled: false,
                dd_guard_trigger_pct: 8,
                dd_guard_recover_pct: 4,
                dd_guard_boost_pct: 10,
            },
            RiskTier::Growth => Self {
                tier,
                fut_target_share_bps: 1500,
                fut_min_share_bps: 1100,
                fut_max_share_bps: 1900,
                max_stock_weight_bps: 9700,
                hedge_ratio_pct: if is_mech_b { 50 } else { 30 },
                hedge_ratio_ih_pct: if is_mech_b { 50 } else { 30 },
                hedge_ratio_if_pct: if is_mech_b { 50 } else { 30 },
                hedge_ratio_ic_pct: if is_mech_b { 50 } else { 30 },
                hedge_ratio_im_pct: if is_mech_b { 50 } else { 30 },
                target_net_beta_pct: None,
                satellite_max_pct: 50,
                sat_vol_budget_pct: 0,
                fut_max_margin_pct: 70,
                hedge_deadband_pct: 8,
                dd_guard_enabled: false,
                dd_guard_trigger_pct: 10,
                dd_guard_recover_pct: 5,
                dd_guard_boost_pct: 10,
            },
            RiskTier::Custom => Self {
                tier,
                fut_target_share_bps: 2000,
                fut_min_share_bps: 1500,
                fut_max_share_bps: 2500,
                max_stock_weight_bps: 9700,
                hedge_ratio_pct: 50,
                hedge_ratio_ih_pct: 50,
                hedge_ratio_if_pct: 50,
                hedge_ratio_ic_pct: 50,
                hedge_ratio_im_pct: 50,
                target_net_beta_pct: None,
                satellite_max_pct: 100,
                sat_vol_budget_pct: 0,
                fut_max_margin_pct: 70,
                hedge_deadband_pct: 5,
                dd_guard_enabled: false,
                dd_guard_trigger_pct: 8,
                dd_guard_recover_pct: 4,
                dd_guard_boost_pct: 10,
            },
        }
    }

    pub fn validate(&self) -> StrategyResult<()> {
        if self.fut_min_share_bps > self.fut_target_share_bps
            || self.fut_target_share_bps > self.fut_max_share_bps
        {
            return Err(
                "require fut_min_share_bps <= fut_target_share_bps <= fut_max_share_bps".to_owned(),
            );
        }
        if self.dd_guard_enabled && self.dd_guard_recover_pct >= self.dd_guard_trigger_pct {
            return Err(
                "require dd_guard_recover_pct < dd_guard_trigger_pct when dd_guard_enabled"
                    .to_owned(),
            );
        }
        if let Some(tb) = self.target_net_beta_pct
            && tb > 100
        {
            return Err("target_net_beta_pct must be <= 100".to_owned());
        }
        Ok(())
    }
}

/// 严格因果回撤阶梯对冲缓冲状态机（默认关闭，仅用于单因子消融对照）。
/// 通过温和提高期货对冲率（而非卖出股票）保护尾部，并带滞回恢复防震荡。
#[derive(Clone, Debug, Default)]
pub struct DdGuardState {
    peak_equity: f64,
    active: bool,
    activations: usize,
    active_days: usize,
}

impl DdGuardState {
    pub fn update(&mut self, current_equity: f64, cfg: &RiskBudgetConfig) -> usize {
        if !cfg.dd_guard_enabled || current_equity <= 0.0 || !current_equity.is_finite() {
            self.active = false;
            return 0;
        }
        if current_equity > self.peak_equity {
            self.peak_equity = current_equity;
        }
        let dd_pct = if self.peak_equity > 0.0 {
            ((self.peak_equity - current_equity) / self.peak_equity).max(0.0) * 100.0
        } else {
            0.0
        };
        if !self.active && dd_pct >= (cfg.dd_guard_trigger_pct as f64) {
            self.active = true;
            self.activations += 1;
        } else if self.active && dd_pct < (cfg.dd_guard_recover_pct as f64) {
            self.active = false;
        }
        if self.active {
            self.active_days += 1;
            cfg.dd_guard_boost_pct
        } else {
            0
        }
    }

    pub fn is_active(&self) -> bool {
        self.active
    }

    pub fn activations(&self) -> usize {
        self.activations
    }

    pub fn active_days(&self) -> usize {
        self.active_days
    }
}
