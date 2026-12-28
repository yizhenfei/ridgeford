use qsuite_strategy_sdk::*;
use std::collections::BTreeMap;

use crate::telemetry::StrategyTelemetry;

pub const INITIAL_MARGIN_RATE: f64 = 0.12;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum RollPolicyKind {
    Dominant,
    DaysBeforeExpiry(i32),
    OiVolSwitch,
    StaggeredDays { start_d: i32, days: usize },
    QuarterlyDaysBefore(i32),
}

impl RollPolicyKind {
    pub fn from_params(policy: &str, lead_days: i32, split_days: usize) -> StrategyResult<Self> {
        match policy {
            "DOMINANT" => Ok(Self::Dominant),
            "FIXED_D_MINUS" => Ok(Self::DaysBeforeExpiry(lead_days.max(0))),
            "OI_VOL" => Ok(Self::OiVolSwitch),
            "STAGGERED" => Ok(Self::StaggeredDays {
                start_d: lead_days.max(2),
                days: split_days.clamp(2, 5),
            }),
            "QUARTERLY" => Ok(Self::QuarterlyDaysBefore(lead_days.max(1))),
            other => Err(format!("invalid roll_policy: {other}")),
        }
    }

    pub fn label(&self) -> &'static str {
        match self {
            Self::Dominant => "DOMINANT",
            Self::DaysBeforeExpiry(_) => "FIXED_D_MINUS",
            Self::OiVolSwitch => "OI_VOL",
            Self::StaggeredDays { .. } => "STAGGERED",
            Self::QuarterlyDaysBefore(_) => "QUARTERLY",
        }
    }
}

#[derive(Clone, Copy, Debug)]
pub struct ActiveContract {
    pub symbol: Symbol,
    pub info: FutureInfoView,
    pub year: i32,
    pub month: u32,
}

#[derive(Clone, Debug, Default)]
pub struct RollPlan {
    pub close_orders: Vec<(Symbol, i64)>,
    pub target_contracts: Vec<(Symbol, f64)>,
    pub rolled_this_bar: bool,
    pub roll_td_to_exp: Option<i32>,
    pub fallback_triggered: bool,
}

pub trait RollScheduler {
    fn plan_leg(
        &mut self,
        ctx: &BarOpenContext<'_>,
        product: FutureProduct,
        target_notional_yuan: f64,
        today: DateInt,
    ) -> RollPlan;
}

pub fn product_prefix(product: FutureProduct) -> &'static str {
    match product {
        FutureProduct::If => "IF",
        FutureProduct::Ic => "IC",
        FutureProduct::Ih => "IH",
        FutureProduct::Im => "IM",
        _ => "IF",
    }
}

pub fn is_quarter_month(month: u32) -> bool {
    matches!(month, 3 | 6 | 9 | 12)
}

/// 计算 `(today, target]` 之间工作日（周一至周五）个数；若 `today >= target` 返回 0。
pub fn bdays_until(today: DateInt, target: DateInt) -> i32 {
    if today.is_none() || target.is_none() || today.0 >= target.0 {
        return 0;
    }
    let mut cnt = 0_i32;
    let mut d = today.0 + 1;
    while d <= target.0 {
        let wd = (d + 3).rem_euclid(7);
        if wd < 5 {
            cnt += 1;
        }
        d += 1;
    }
    cnt
}

/// 枚举当前交易日活跃的 CFFEX 合约（按 delist_date 升序）。
/// 经 Study 23 Probe 0(b)（BT#1954）实测确认：生产引擎对非主力合约 100% 开放 future_info/future_bar/future_history 与撮合成交。
pub fn discover_active_contracts(
    ctx: &BarOpenContext<'_>,
    product: FutureProduct,
    today: DateInt,
) -> Vec<ActiveContract> {
    let (y0, m0, _) = today.to_ymd();
    let prefix = product_prefix(product);
    let mut out = Vec::new();
    for offset in 0..12_i32 {
        let total_m = (m0 as i32 - 1) + offset;
        let y = y0 + total_m.div_euclid(12);
        let m = (total_m.rem_euclid(12) + 1) as u32;
        let yy = (y % 100).rem_euclid(100);
        let code = format!("{prefix}{yy:02}{m:02}.CCFX");
        let Some(sym) = Symbol::parse(&code) else {
            continue;
        };
        let Some(info) = ctx.future_info(sym) else {
            continue;
        };
        if !info.list_date.is_none() && today < info.list_date {
            continue;
        }
        if !info.delist_date.is_none() && today > info.delist_date {
            continue;
        }
        out.push(ActiveContract {
            symbol: sym,
            info,
            year: y,
            month: m,
        });
    }
    out.sort_by_key(|c| (c.info.delist_date.0, c.year, c.month));
    out
}

pub fn last_hist_vol_oi(ctx: &BarOpenContext<'_>, sym: Symbol) -> (i64, i64) {
    let hist = ctx.future_history(sym, 5);
    let Some(last) = hist.last() else {
        return (0, 0);
    };
    let vol = last
        .volume_opt()
        .and_then(|q| q.to_whole_shares().ok())
        .unwrap_or(0);
    let oi = last
        .open_interest_opt()
        .and_then(|q| q.to_whole_shares().ok())
        .unwrap_or(0);
    (vol, oi)
}

pub fn is_future_buy_blocked(fbar: &FutureBarOpenView) -> bool {
    if let (Some(open), Some(lu)) = (fbar.open_opt(), fbar.limit_up_opt()) {
        return open.currency == lu.currency && open.checked_ge(lu).unwrap_or(false);
    }
    false
}

pub fn is_future_sell_blocked(fbar: &FutureBarOpenView) -> bool {
    if let (Some(open), Some(ld)) = (fbar.open_opt(), fbar.limit_down_opt()) {
        return open.currency == ld.currency && open.checked_le(ld).unwrap_or(false);
    }
    false
}

#[derive(Clone, Debug, Default)]
struct LegState {
    active_sym: Option<Symbol>,
    stagger_from: Option<Symbol>,
    stagger_to: Option<Symbol>,
    stagger_step: usize,
}

/// 统一期货换月展期调度器（支持 R0 Dominant / R1 D-N / R2 Causal OI/Vol / R3a Staggered / R3b Quarterly）。
#[derive(Clone, Debug)]
pub struct CffexRollScheduler {
    pub policy: RollPolicyKind,
    if_state: LegState,
    ic_state: LegState,
}

impl CffexRollScheduler {
    pub fn new(policy: RollPolicyKind) -> Self {
        Self {
            policy,
            if_state: LegState::default(),
            ic_state: LegState::default(),
        }
    }

    fn leg_state_mut(&mut self, product: FutureProduct) -> &mut LegState {
        match product {
            FutureProduct::If => &mut self.if_state,
            _ => &mut self.ic_state,
        }
    }

    /// 纯决策辅助（便于单元测试）：因果 OI/Vol 切换触发条件。
    /// 结合 Study 23 BT#1959 实测教训，将 OI/Vol 跨越限定在到期前 5 个工作日内（避免季月高 OI 在 D-10 提前跳仓吃远月贴水）。
    pub fn should_oi_vol_roll(
        oi_cur: i64,
        vol_cur: i64,
        oi_nxt: i64,
        vol_nxt: i64,
        cur_rem_bdays: i32,
    ) -> bool {
        let oi_vol = cur_rem_bdays <= 5
            && oi_cur > 0
            && oi_nxt >= oi_cur
            && (vol_cur == 0 || vol_nxt * 10 >= vol_cur * 8);
        oi_vol || cur_rem_bdays <= 2
    }

    /// 纯决策辅助（便于单元测试）：计算分批展期第 `step` 日（1-based）旧/新合约分配比例。
    pub fn staggered_weights(step: usize, total_days: usize, from_rem_bdays: i32) -> (f64, f64) {
        let d = total_days.max(2);
        if step >= d || from_rem_bdays <= 1 {
            (0.0, 1.0)
        } else {
            let w_new = (step as f64) / (d as f64);
            ((1.0 - w_new).max(0.0), w_new)
        }
    }
}

impl RollScheduler for CffexRollScheduler {
    fn plan_leg(
        &mut self,
        ctx: &BarOpenContext<'_>,
        product: FutureProduct,
        target_notional_yuan: f64,
        today: DateInt,
    ) -> RollPlan {
        let mut plan = RollPlan::default();
        if target_notional_yuan <= 0.0 {
            return plan;
        }
        let dom = ctx.dominant_future(product);
        let policy = self.policy;
        let state = self.leg_state_mut(product);

        // R0: Dominant 基线（与一代 ridgeford_abs_hedged 完全等价）
        if policy == RollPolicyKind::Dominant {
            if let Some(d) = dom {
                if let Some(prev) = state.active_sym
                    && prev != d
                {
                    let rem = ctx
                        .future_info(prev)
                        .map(|i| bdays_until(today, i.delist_date))
                        .unwrap_or(0);
                    plan.close_orders.push((prev, 0));
                    plan.rolled_this_bar = true;
                    plan.roll_td_to_exp = Some(rem);
                }
                state.active_sym = Some(d);
                plan.target_contracts.push((d, target_notional_yuan));
            }
            return plan;
        }

        // 非主力合约发现；若引擎未提供非主力合约则安全退化至 dominant 并标记告警
        let active = discover_active_contracts(ctx, product, today);
        let tradable: Vec<ActiveContract> = active
            .into_iter()
            .filter(|c| ctx.future_bar(c.symbol).is_some())
            .collect();
        if tradable.is_empty() {
            plan.fallback_triggered = true;
            if let Some(d) = dom {
                if let Some(prev) = state.active_sym
                    && prev != d
                {
                    plan.close_orders.push((prev, 0));
                    plan.rolled_this_bar = true;
                    plan.roll_td_to_exp = Some(0);
                }
                state.active_sym = Some(d);
                plan.target_contracts.push((d, target_notional_yuan));
            }
            return plan;
        }

        match policy {
            RollPolicyKind::QuarterlyDaysBefore(lead) => {
                let quarters: Vec<ActiveContract> = tradable
                    .iter()
                    .copied()
                    .filter(|c| is_quarter_month(c.month))
                    .collect();
                let chosen = quarters
                    .iter()
                    .find(|c| bdays_until(today, c.info.delist_date) > lead)
                    .or_else(|| quarters.last())
                    .or_else(|| tradable.last())
                    .copied();
                let Some(c) = chosen else {
                    return plan;
                };
                // 合约到期日单调锁（防反复回跳近月）
                let next_sym = if let Some(prev) = state.active_sym {
                    let prev_delist = ctx.future_info(prev).map(|i| i.delist_date.0).unwrap_or(0);
                    if c.info.delist_date.0 < prev_delist
                        && bdays_until(today, DateInt(prev_delist)) > lead
                        && ctx.future_bar(prev).is_some()
                    {
                        prev
                    } else {
                        c.symbol
                    }
                } else {
                    c.symbol
                };
                if let Some(prev) = state.active_sym
                    && prev != next_sym
                {
                    let rem = ctx
                        .future_info(prev)
                        .map(|i| bdays_until(today, i.delist_date))
                        .unwrap_or(0);
                    plan.close_orders.push((prev, 0));
                    plan.rolled_this_bar = true;
                    plan.roll_td_to_exp = Some(rem);
                }
                state.active_sym = Some(next_sym);
                plan.target_contracts.push((next_sym, target_notional_yuan));
                plan
            }
            RollPolicyKind::DaysBeforeExpiry(lead) => {
                let cur = match state.active_sym {
                    Some(s) if tradable.iter().any(|c| c.symbol == s) => s,
                    _ => {
                        let init = tradable
                            .iter()
                            .find(|c| bdays_until(today, c.info.delist_date) > lead)
                            .or_else(|| tradable.last())
                            .map(|c| c.symbol);
                        if let Some(s) = init {
                            state.active_sym = Some(s);
                            plan.target_contracts.push((s, target_notional_yuan));
                        }
                        return plan;
                    }
                };
                let cur_delist = ctx
                    .future_info(cur)
                    .map(|i| i.delist_date)
                    .unwrap_or(DateInt(DATE_NONE));
                let cur_rem = bdays_until(today, cur_delist);
                let next_cand = tradable
                    .iter()
                    .find(|c| c.info.delist_date.0 > cur_delist.0)
                    .map(|c| c.symbol);
                if cur_rem <= lead
                    && let Some(nxt) = next_cand
                {
                    plan.close_orders.push((cur, 0));
                    plan.rolled_this_bar = true;
                    plan.roll_td_to_exp = Some(cur_rem);
                    state.active_sym = Some(nxt);
                    plan.target_contracts.push((nxt, target_notional_yuan));
                } else {
                    if cur_rem <= lead && next_cand.is_none() {
                        plan.fallback_triggered = true;
                    }
                    plan.target_contracts.push((cur, target_notional_yuan));
                }
                plan
            }
            RollPolicyKind::OiVolSwitch => {
                let cur = match state.active_sym {
                    Some(s) if tradable.iter().any(|c| c.symbol == s) => s,
                    _ => {
                        let init = tradable
                            .iter()
                            .find(|c| bdays_until(today, c.info.delist_date) > 2)
                            .or_else(|| tradable.last())
                            .map(|c| c.symbol);
                        if let Some(s) = init {
                            state.active_sym = Some(s);
                            plan.target_contracts.push((s, target_notional_yuan));
                        }
                        return plan;
                    }
                };
                let cur_delist = ctx
                    .future_info(cur)
                    .map(|i| i.delist_date)
                    .unwrap_or(DateInt(DATE_NONE));
                let cur_rem = bdays_until(today, cur_delist);
                let next_cand = tradable
                    .iter()
                    .find(|c| c.info.delist_date.0 > cur_delist.0)
                    .map(|c| c.symbol);
                if let Some(nxt) = next_cand {
                    let (v_cur, oi_cur) = last_hist_vol_oi(ctx, cur);
                    let (v_nxt, oi_nxt) = last_hist_vol_oi(ctx, nxt);
                    if Self::should_oi_vol_roll(oi_cur, v_cur, oi_nxt, v_nxt, cur_rem) {
                        plan.close_orders.push((cur, 0));
                        plan.rolled_this_bar = true;
                        plan.roll_td_to_exp = Some(cur_rem);
                        state.active_sym = Some(nxt);
                        plan.target_contracts.push((nxt, target_notional_yuan));
                        return plan;
                    }
                }
                plan.target_contracts.push((cur, target_notional_yuan));
                plan
            }
            RollPolicyKind::StaggeredDays { start_d, days } => {
                let cur = match state.active_sym {
                    Some(s) if tradable.iter().any(|c| c.symbol == s) => s,
                    _ => {
                        let init = tradable
                            .iter()
                            .find(|c| bdays_until(today, c.info.delist_date) > start_d)
                            .or_else(|| tradable.last())
                            .map(|c| c.symbol);
                        if let Some(s) = init {
                            state.active_sym = Some(s);
                            plan.target_contracts.push((s, target_notional_yuan));
                        }
                        return plan;
                    }
                };
                let cur_delist = ctx
                    .future_info(cur)
                    .map(|i| i.delist_date)
                    .unwrap_or(DateInt(DATE_NONE));
                let cur_rem = bdays_until(today, cur_delist);
                let next_cand = tradable
                    .iter()
                    .find(|c| c.info.delist_date.0 > cur_delist.0)
                    .map(|c| c.symbol);

                if state.stagger_from.is_none() && cur_rem <= start_d && next_cand.is_some() {
                    state.stagger_from = Some(cur);
                    state.stagger_to = next_cand;
                    state.stagger_step = 0;
                    plan.rolled_this_bar = true;
                    plan.roll_td_to_exp = Some(cur_rem);
                }

                if let (Some(from_s), Some(to_s)) = (state.stagger_from, state.stagger_to) {
                    state.stagger_step += 1;
                    let from_rem = ctx
                        .future_info(from_s)
                        .map(|i| bdays_until(today, i.delist_date))
                        .unwrap_or(0);
                    let (w_old, w_new) = Self::staggered_weights(state.stagger_step, days, from_rem);
                    if w_old <= 0.0 {
                        plan.close_orders.push((from_s, 0));
                        state.active_sym = Some(to_s);
                        state.stagger_from = None;
                        state.stagger_to = None;
                        state.stagger_step = 0;
                        plan.target_contracts.push((to_s, target_notional_yuan));
                    } else {
                        plan.target_contracts
                            .push((from_s, target_notional_yuan * w_old));
                        plan.target_contracts
                            .push((to_s, target_notional_yuan * w_new));
                    }
                    return plan;
                }
                plan.target_contracts.push((cur, target_notional_yuan));
                plan
            }
            RollPolicyKind::Dominant => unreachable!(),
        }
    }
}

/// 执行期货子账户（1）完整多腿计划：平非目标/到期合约、开/调目标合约（支持分批双合约并行持仓），并记录遥测。
#[allow(clippy::too_many_arguments)]
pub fn execute_roll_plans(
    ctx: &mut BarOpenContext<'_>,
    if_plan: &RollPlan,
    ic_plan: &RollPlan,
    deadband_pct: usize,
    total_margin_cap: f64,
    today: DateInt,
    telemetry: &mut StrategyTelemetry,
) -> (f64, f64, f64) {
    let mut desired: BTreeMap<Symbol, f64> = BTreeMap::new();
    for &(s, n) in if_plan
        .target_contracts
        .iter()
        .chain(ic_plan.target_contracts.iter())
    {
        if n > 0.0 {
            *desired.entry(s).or_insert(0.0) += n;
        }
    }

    if if_plan.fallback_triggered {
        telemetry.non_dom_fallback_warns += 1;
        ctx.warn("roll_scheduler IF non-dominant contract unavailable; fell back to dominant");
    }
    if ic_plan.fallback_triggered {
        telemetry.non_dom_fallback_warns += 1;
        ctx.warn("roll_scheduler IC non-dominant contract unavailable; fell back to dominant");
    }

    // 1. 先平仓一切到期、不在目标列表中的空单，以及一切多余多单
    let mut close_shorts: Vec<Symbol> = Vec::new();
    let mut close_longs: Vec<Symbol> = Vec::new();
    for p in ctx.future_positions(1) {
        if !p.total_qty.is_positive() {
            continue;
        }
        let expiring = ctx
            .future_info(p.symbol)
            .is_some_and(|i| !i.delist_date.is_none() && today >= i.delist_date);
        if p.side == PositionSide::Short {
            if expiring || !desired.contains_key(&p.symbol) {
                close_shorts.push(p.symbol);
            }
        } else {
            close_longs.push(p.symbol);
        }
    }
    let mut rolled_any = if_plan.rolled_this_bar || ic_plan.rolled_this_bar;
    for sym in close_shorts {
        let blocked = ctx
            .future_bar(sym)
            .is_some_and(|fb| is_future_buy_blocked(&fb));
        if !blocked {
            let _ = ctx.order_future_target_lots(1, sym, PositionSide::Short, 0, OrderType::Market);
            rolled_any = true;
        }
    }
    for sym in close_longs {
        let blocked = ctx
            .future_bar(sym)
            .is_some_and(|fb| is_future_sell_blocked(&fb));
        if !blocked {
            let _ = ctx.order_future_target_lots(1, sym, PositionSide::Long, 0, OrderType::Market);
        }
    }

    // 2. 按目标列表执行各合约手数调整（含保证金帽、漂移死区与涨跌停顺延）
    let mut used_margin = 0.0_f64;
    let mut act_if_notional = 0.0_f64;
    let mut act_ic_notional = 0.0_f64;
    let in_stagger = if_plan.target_contracts.len() > 1 || ic_plan.target_contracts.len() > 1;

    for (&sym, &target_notional) in &desired {
        let (Some(info), Some(fbar)) = (ctx.future_info(sym), ctx.future_bar(sym)) else {
            continue;
        };
        if !info.delist_date.is_none() && today >= info.delist_date {
            continue;
        }
        let Some(px) = fbar.open_opt().or_else(|| fbar.pre_settle_opt()) else {
            continue;
        };
        let c_notional = px.to_f64() * f64::from(info.multiplier);
        if c_notional <= 0.0 || !c_notional.is_finite() {
            continue;
        }
        let avail_margin = (total_margin_cap - used_margin).max(0.0);
        let raw_lots = (target_notional / c_notional).round() as i64;
        let max_safe_lots = (avail_margin / (c_notional * INITIAL_MARGIN_RATE)).floor() as i64;
        let target_lots = raw_lots.clamp(0, max_safe_lots.max(0));
        let cur_lots = ctx
            .future_position(1, sym, PositionSide::Short)
            .map_or(0, |p| p.total_qty.to_whole_shares().unwrap_or(0));

        let buy_blocked = is_future_buy_blocked(&fbar);
        let sell_blocked = is_future_sell_blocked(&fbar);

        let eff_lots = if target_lots == 0 {
            if cur_lots > 0 && !buy_blocked {
                let _ =
                    ctx.order_future_target_lots(1, sym, PositionSide::Short, 0, OrderType::Market);
                0
            } else {
                cur_lots
            }
        } else {
            let cur_notional = (cur_lots as f64) * c_notional;
            let drift_thresh = target_notional * (deadband_pct as f64 / 100.0);
            let need_rebal = rolled_any
                || in_stagger
                || cur_lots == 0
                || (target_lots != cur_lots
                    && (target_notional - cur_notional).abs() >= drift_thresh);
            let blocked =
                (target_lots > cur_lots && sell_blocked) || (target_lots < cur_lots && buy_blocked);
            if need_rebal && !blocked && target_lots != cur_lots {
                let _ = ctx.order_future_target_lots(
                    1,
                    sym,
                    PositionSide::Short,
                    target_lots,
                    OrderType::Market,
                );
                target_lots
            } else {
                cur_lots
            }
        };

        let act_n = (eff_lots as f64) * c_notional;
        used_margin += act_n * INITIAL_MARGIN_RATE;
        match info.product {
            FutureProduct::If => act_if_notional += act_n,
            FutureProduct::Ic => act_ic_notional += act_n,
            _ => {}
        }
    }

    // 3. 记录换月遥测事件（含新合约昨日成交量占比）
    if let Some(td) = if_plan.roll_td_to_exp {
        let vol_share = if_plan.target_contracts.last().and_then(|&(s, n)| {
            let info = ctx.future_info(s)?;
            let fb = ctx.future_bar(s)?;
            let px = fb.open_opt().or_else(|| fb.pre_settle_opt())?.to_f64();
            let lots = (n / (px * f64::from(info.multiplier))).round();
            let (pv, _) = last_hist_vol_oi(ctx, s);
            (pv > 0).then_some(lots / (pv as f64))
        });
        telemetry.record_roll_event(FutureProduct::If, td, vol_share);
    }
    if let Some(td) = ic_plan.roll_td_to_exp {
        let vol_share = ic_plan.target_contracts.last().and_then(|&(s, n)| {
            let info = ctx.future_info(s)?;
            let fb = ctx.future_bar(s)?;
            let px = fb.open_opt().or_else(|| fb.pre_settle_opt())?.to_f64();
            let lots = (n / (px * f64::from(info.multiplier))).round();
            let (pv, _) = last_hist_vol_oi(ctx, s);
            (pv > 0).then_some(lots / (pv as f64))
        });
        telemetry.record_roll_event(FutureProduct::Ic, td, vol_share);
    }

    (act_if_notional, act_ic_notional, used_margin)
}
