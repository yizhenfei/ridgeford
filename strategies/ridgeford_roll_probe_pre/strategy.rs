use qsuite_strategy_sdk::*;
use std::collections::{BTreeMap, BTreeSet};

const IDX_CSI300: &str = "000300.SH";
const IDX_CSI500: &str = "000905.SH";
const INITIAL_MARGIN_RATE: f64 = 0.12;

#[derive(StrategyParams)]
struct Params {
    #[param(
        default = "PROBE",
        choices = ["PROBE", "DOMINANT", "FIXED_D_MINUS", "OI_VOL", "STAGGERED", "QUARTERLY"],
        desc = "探针与展期模式"
    )]
    roll_policy: String,
    #[param(default = 3, range = 0..=15, desc = "提前换月工作日阈值 D-N")]
    roll_lead_days: i32,
    #[param(default = 3, range = 1..=5, desc = "分批展期天数（STAGGERED 模式）")]
    roll_split_days: usize,
    #[param(default = 2000, range = 0..=50000, desc = "IF 目标空头名义（万元）")]
    if_target_wan: i64,
    #[param(default = 4000, range = 0..=50000, desc = "IC 目标空头名义（万元）")]
    ic_target_wan: i64,
    #[param(default = 5, range = 0..=30, desc = "期货名义敞口漂移死区（%）")]
    hedge_deadband_pct: usize,
    #[param(default = 70, range = 20..=90, desc = "期货子账户保证金占用上限（%）")]
    fut_max_margin_pct: usize,
}

#[derive(Clone, Copy)]
struct ActiveContract {
    symbol: Symbol,
    info: FutureInfoView,
    year: i32,
    month: u32,
}

fn product_prefix(product: FutureProduct) -> &'static str {
    match product {
        FutureProduct::If => "IF",
        FutureProduct::Ic => "IC",
        FutureProduct::Ih => "IH",
        FutureProduct::Im => "IM",
        _ => "IF",
    }
}

fn is_quarter_month(month: u32) -> bool {
    matches!(month, 3 | 6 | 9 | 12)
}

/// 严格计算 `(today, target]` 之间的工作日（周一至周五）个数；若 `today >= target` 返回 0。
fn bdays_until(today: DateInt, target: DateInt) -> i32 {
    if today.is_none() || target.is_none() || today.0 >= target.0 {
        return 0;
    }
    let mut cnt = 0_i32;
    let mut d = today.0 + 1;
    while d <= target.0 {
        // 1970-01-01 (0) is Thursday -> (d + 3).rem_euclid(7): 0=Mon..4=Fri, 5=Sat, 6=Sun
        let wd = (d + 3).rem_euclid(7);
        if wd < 5 {
            cnt += 1;
        }
        d += 1;
    }
    cnt
}

/// 枚举当前交易日活跃的 CFFEX 合约（按 delist_date 升序），覆盖未来 12 个月候选代码。
fn discover_active_contracts(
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

fn is_buy_blocked(fb: &FutureBarOpenView) -> bool {
    if let (Some(open), Some(lu)) = (fb.open_opt(), fb.limit_up_opt()) {
        return open.currency == lu.currency && open.checked_ge(lu).unwrap_or(false);
    }
    false
}

fn is_sell_blocked(fb: &FutureBarOpenView) -> bool {
    if let (Some(open), Some(ld)) = (fb.open_opt(), fb.limit_down_opt()) {
        return open.currency == ld.currency && open.checked_le(ld).unwrap_or(false);
    }
    false
}

fn last_hist_vol_oi(ctx: &BarOpenContext<'_>, sym: Symbol) -> (i64, i64, bool) {
    let hist = ctx.future_history(sym, 5);
    let Some(last) = hist.last() else {
        return (0, 0, false);
    };
    let vol = last
        .volume_opt()
        .and_then(|q| q.to_whole_shares().ok())
        .unwrap_or(0);
    let oi = last
        .open_interest_opt()
        .and_then(|q| q.to_whole_shares().ok())
        .unwrap_or(0);
    let has_px = last.close_opt().is_some() && last.settle_opt().is_some();
    (vol, oi, has_px)
}

struct LegRollState {
    active_sym: Option<Symbol>,
    stagger_from: Option<Symbol>,
    stagger_to: Option<Symbol>,
    stagger_step: usize,
    rolls: usize,
    d0_rolls: usize,
    sum_td_to_exp: i64,
    sum_roll_vol_share: f64,
    roll_vol_obs: usize,
    roll_spread_sum: f64,
    roll_spread_obs: usize,
}

impl Default for LegRollState {
    fn default() -> Self {
        Self {
            active_sym: None,
            stagger_from: None,
            stagger_to: None,
            stagger_step: 0,
            rolls: 0,
            d0_rolls: 0,
            sum_td_to_exp: 0,
            sum_roll_vol_share: 0.0,
            roll_vol_obs: 0,
            roll_spread_sum: 0.0,
            roll_spread_obs: 0,
        }
    }
}

struct RollProbeStrategy {
    roll_policy: String,
    roll_lead_days: i32,
    roll_split_days: usize,
    if_target_yuan: f64,
    ic_target_yuan: f64,
    hedge_deadband_pct: usize,
    fut_max_margin_pct: usize,
    fut_pindex: usize,
    if_state: LegRollState,
    ic_state: LegRollState,
    // Probe 0(b) counters
    days_run: usize,
    non_dom_info_ok: usize,
    non_dom_bar_ok: usize,
    non_dom_hist_ok: usize,
    non_dom_oi_vol_ok: usize,
    non_dom_order_submitted: usize,
    non_dom_fills_ok: usize,
    dual_contract_days: usize,
    probe_samples_logged: usize,
    today_dom_set: BTreeSet<Symbol>,
    // Exact unbiased open-execution accounting
    prev_if_lots: i64,
    prev_ic_lots: i64,
    today_if_open_lots: i64,
    today_ic_open_lots: i64,
    spot_theo_if_yuan: f64,
    spot_theo_ic_yuan: f64,
    sum_if_notional_yuan: f64,
    sum_ic_notional_yuan: f64,
    fut_comm_yuan: f64,
    fut_turnover_yuan: f64,
    fut_fill_count: usize,
    total_rejected_orders: usize,
}

impl Default for RollProbeStrategy {
    fn default() -> Self {
        Self {
            roll_policy: "PROBE".to_owned(),
            roll_lead_days: 3,
            roll_split_days: 3,
            if_target_yuan: 20_000_000.0,
            ic_target_yuan: 40_000_000.0,
            hedge_deadband_pct: 5,
            fut_max_margin_pct: 70,
            fut_pindex: 0,
            if_state: LegRollState::default(),
            ic_state: LegRollState::default(),
            days_run: 0,
            non_dom_info_ok: 0,
            non_dom_bar_ok: 0,
            non_dom_hist_ok: 0,
            non_dom_oi_vol_ok: 0,
            non_dom_order_submitted: 0,
            non_dom_fills_ok: 0,
            dual_contract_days: 0,
            probe_samples_logged: 0,
            today_dom_set: BTreeSet::new(),
            prev_if_lots: 0,
            prev_ic_lots: 0,
            today_if_open_lots: 0,
            today_ic_open_lots: 0,
            spot_theo_if_yuan: 0.0,
            spot_theo_ic_yuan: 0.0,
            sum_if_notional_yuan: 0.0,
            sum_ic_notional_yuan: 0.0,
            fut_comm_yuan: 0.0,
            fut_turnover_yuan: 0.0,
            fut_fill_count: 0,
            total_rejected_orders: 0,
        }
    }
}

impl RollProbeStrategy {
    fn select_leg_targets(
        &mut self,
        ctx: &BarOpenContext<'_>,
        product: FutureProduct,
        target_notional: f64,
        today: DateInt,
    ) -> Vec<(Symbol, f64)> {
        let active = discover_active_contracts(ctx, product, today);
        let dom = ctx.dominant_future(product);
        if active.is_empty() {
            return dom.map(|s| vec![(s, target_notional)]).unwrap_or_default();
        }
        let state = match product {
            FutureProduct::If => &mut self.if_state,
            _ => &mut self.ic_state,
        };

        let policy = if self.roll_policy == "PROBE" {
            "STAGGERED"
        } else {
            self.roll_policy.as_str()
        };

        if policy == "DOMINANT" {
            let Some(d) = dom else {
                return Vec::new();
            };
            if let Some(prev) = state.active_sym
                && prev != d
            {
                let rem = ctx
                    .future_info(prev)
                    .map(|i| bdays_until(today, i.delist_date))
                    .unwrap_or(0);
                state.rolls += 1;
                if rem == 0 {
                    state.d0_rolls += 1;
                }
                state.sum_td_to_exp += i64::from(rem);
                if let (Some(fb_old), Some(fb_new)) = (ctx.future_bar(prev), ctx.future_bar(d))
                    && let (Some(po), Some(pn)) = (fb_old.open_opt(), fb_new.open_opt())
                    && po.to_f64() > 0.0
                {
                    state.roll_spread_sum += (pn.to_f64() - po.to_f64()) / po.to_f64();
                    state.roll_spread_obs += 1;
                }
            }
            state.active_sym = Some(d);
            return vec![(d, target_notional)];
        }

        if policy == "QUARTERLY" {
            let quarters: Vec<ActiveContract> = active
                .iter()
                .copied()
                .filter(|c| is_quarter_month(c.month))
                .collect();
            let chosen = quarters
                .iter()
                .find(|c| bdays_until(today, c.info.delist_date) > self.roll_lead_days)
                .or_else(|| quarters.last())
                .or_else(|| active.last())
                .copied();
            let Some(c) = chosen else {
                return Vec::new();
            };
            // Monotonic delist lock
            let next_sym = if let Some(prev) = state.active_sym {
                let prev_delist = ctx
                    .future_info(prev)
                    .map(|i| i.delist_date.0)
                    .unwrap_or(0);
                if c.info.delist_date.0 < prev_delist
                    && bdays_until(today, DateInt(prev_delist)) > self.roll_lead_days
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
                state.rolls += 1;
                if rem == 0 {
                    state.d0_rolls += 1;
                }
                state.sum_td_to_exp += i64::from(rem);
                if let (Some(fb_old), Some(fb_new)) =
                    (ctx.future_bar(prev), ctx.future_bar(next_sym))
                    && let (Some(po), Some(pn)) = (fb_old.open_opt(), fb_new.open_opt())
                    && po.to_f64() > 0.0
                {
                    state.roll_spread_sum += (pn.to_f64() - po.to_f64()) / po.to_f64();
                    state.roll_spread_obs += 1;
                }
            }
            state.active_sym = Some(next_sym);
            return vec![(next_sym, target_notional)];
        }

        // Non-quarterly: find current contract or initialize to nearest contract with bdays > lead
        let lead = if policy == "OI_VOL" {
            2
        } else {
            self.roll_lead_days
        };
        let pick_fresh = || -> Option<Symbol> {
            active
                .iter()
                .find(|c| bdays_until(today, c.info.delist_date) > lead)
                .or_else(|| active.last())
                .map(|c| c.symbol)
        };

        let cur = match state.active_sym {
            Some(s) if active.iter().any(|c| c.symbol == s) => s,
            _ => {
                let Some(init) = pick_fresh() else {
                    return Vec::new();
                };
                state.active_sym = Some(init);
                return vec![(init, target_notional)];
            }
        };

        let cur_delist = ctx
            .future_info(cur)
            .map(|i| i.delist_date)
            .unwrap_or(DateInt(DATE_NONE));
        let cur_rem = bdays_until(today, cur_delist);
        let next_cand = active
            .iter()
            .find(|c| c.info.delist_date.0 > cur_delist.0 && ctx.future_bar(c.symbol).is_some())
            .map(|c| c.symbol);

        if policy == "FIXED_D_MINUS" {
            if cur_rem <= self.roll_lead_days
                && let Some(nxt) = next_cand
            {
                state.rolls += 1;
                if cur_rem == 0 {
                    state.d0_rolls += 1;
                }
                state.sum_td_to_exp += i64::from(cur_rem);
                if let (Some(fb_old), Some(fb_new)) = (ctx.future_bar(cur), ctx.future_bar(nxt))
                    && let (Some(po), Some(pn)) = (fb_old.open_opt(), fb_new.open_opt())
                    && po.to_f64() > 0.0
                {
                    state.roll_spread_sum += (pn.to_f64() - po.to_f64()) / po.to_f64();
                    state.roll_spread_obs += 1;
                }
                state.active_sym = Some(nxt);
                return vec![(nxt, target_notional)];
            }
            return vec![(cur, target_notional)];
        }

        if policy == "OI_VOL" {
            if let Some(nxt) = next_cand {
                let (v_cur, oi_cur, _) = last_hist_vol_oi(ctx, cur);
                let (v_nxt, oi_nxt, _) = last_hist_vol_oi(ctx, nxt);
                let oi_vol_trigger =
                    oi_cur > 0 && oi_nxt >= oi_cur && (v_cur == 0 || (v_nxt * 10) >= (v_cur * 8));
                let floor_trigger = cur_rem <= 2;
                if oi_vol_trigger || floor_trigger {
                    state.rolls += 1;
                    if cur_rem == 0 {
                        state.d0_rolls += 1;
                    }
                    state.sum_td_to_exp += i64::from(cur_rem);
                    if let (Some(fb_old), Some(fb_new)) = (ctx.future_bar(cur), ctx.future_bar(nxt))
                        && let (Some(po), Some(pn)) = (fb_old.open_opt(), fb_new.open_opt())
                        && po.to_f64() > 0.0
                    {
                        state.roll_spread_sum += (pn.to_f64() - po.to_f64()) / po.to_f64();
                        state.roll_spread_obs += 1;
                    }
                    state.active_sym = Some(nxt);
                    return vec![(nxt, target_notional)];
                }
            }
            return vec![(cur, target_notional)];
        }

        // STAGGERED (also used in PROBE mode to test dual-contract non-dominant simultaneous holding)
        let split_days = self.roll_split_days.max(2);
        if state.stagger_from.is_none() && cur_rem <= self.roll_lead_days && next_cand.is_some() {
            state.stagger_from = Some(cur);
            state.stagger_to = next_cand;
            state.stagger_step = 0;
            state.rolls += 1;
            if cur_rem == 0 {
                state.d0_rolls += 1;
            }
            state.sum_td_to_exp += i64::from(cur_rem);
            if let (Some(nxt), Some(fb_old)) = (next_cand, ctx.future_bar(cur))
                && let Some(fb_new) = ctx.future_bar(nxt)
                && let (Some(po), Some(pn)) = (fb_old.open_opt(), fb_new.open_opt())
                && po.to_f64() > 0.0
            {
                state.roll_spread_sum += (pn.to_f64() - po.to_f64()) / po.to_f64();
                state.roll_spread_obs += 1;
            }
        }
        if let (Some(from_s), Some(to_s)) = (state.stagger_from, state.stagger_to) {
            state.stagger_step += 1;
            let from_rem = ctx
                .future_info(from_s)
                .map(|i| bdays_until(today, i.delist_date))
                .unwrap_or(0);
            if state.stagger_step >= split_days || from_rem <= 1 {
                state.active_sym = Some(to_s);
                state.stagger_from = None;
                state.stagger_to = None;
                state.stagger_step = 0;
                return vec![(to_s, target_notional)];
            }
            let frac_new = (state.stagger_step as f64) / (split_days as f64);
            let frac_old = (1.0 - frac_new).max(0.0);
            return vec![
                (from_s, target_notional * frac_old),
                (to_s, target_notional * frac_new),
            ];
        }

        vec![(cur, target_notional)]
    }
}

impl Strategy for RollProbeStrategy {
    type Params = Params;

    fn metadata(&self) -> StrategyMeta {
        StrategyMeta {
            name: "ridgeford_roll_probe_pre".into(),
            version: "0.1.0".into(),
            description: "Zero-stock-factor CFFEX non-dominant futures probe & R0-R3 roll diagnostics"
                .into(),
        }
    }

    fn init(&mut self, ctx: &mut InitContext<'_>, params: Self::Params) -> StrategyResult<()> {
        self.roll_policy = params.roll_policy;
        self.roll_lead_days = params.roll_lead_days;
        self.roll_split_days = params.roll_split_days;
        self.if_target_yuan = (params.if_target_wan as f64) * 10_000.0;
        self.ic_target_yuan = (params.ic_target_wan as f64) * 10_000.0;
        self.hedge_deadband_pct = params.hedge_deadband_pct;
        self.fut_max_margin_pct = params.fut_max_margin_pct;
        ctx.info(&format!(
            "ridgeford_roll_probe_pre init: policy={}, lead={}, split={}, if_wan={}, ic_wan={}",
            self.roll_policy,
            self.roll_lead_days,
            self.roll_split_days,
            params.if_target_wan,
            params.ic_target_wan
        ));
        Ok(())
    }

    fn on_bar_open(&mut self, ctx: &mut BarOpenContext<'_>) -> StrategyResult<()> {
        let sps = ctx.subportfolios();
        let Some(pidx) = sps
            .iter()
            .position(|sp| sp.kind == SubPortfolioKind::IndexFutures)
        else {
            return Ok(());
        };
        self.fut_pindex = pidx;
        let today = ctx.current_date();
        self.days_run += 1;

        // Snapshot prior-day lots (held into today's open) for unbiased overnight spot PnL
        let mut prev_if = 0_i64;
        let mut prev_ic = 0_i64;
        for p in ctx.future_positions(pidx) {
            if p.side != PositionSide::Short || !p.total_qty.is_positive() {
                continue;
            }
            let lots = p.total_qty.to_whole_shares().unwrap_or(0);
            if let Some(info) = ctx.future_info(p.symbol) {
                match info.product {
                    FutureProduct::If => prev_if += lots,
                    FutureProduct::Ic => prev_ic += lots,
                    _ => {}
                }
            }
        }
        self.prev_if_lots = prev_if;
        self.prev_ic_lots = prev_ic;

        self.today_dom_set.clear();
        if let Some(d) = ctx.dominant_future(FutureProduct::If) {
            self.today_dom_set.insert(d);
        }
        if let Some(d) = ctx.dominant_future(FutureProduct::Ic) {
            self.today_dom_set.insert(d);
        }

        // Probe 0(b): scan non-dominant contracts for IF and IC
        for prod in [FutureProduct::If, FutureProduct::Ic] {
            let dom = ctx.dominant_future(prod);
            let active = discover_active_contracts(ctx, prod, today);
            for c in &active {
                if Some(c.symbol) == dom {
                    continue;
                }
                self.non_dom_info_ok += 1;
                let bar_opt = ctx.future_bar(c.symbol);
                let has_bar = bar_opt
                    .as_ref()
                    .is_some_and(|b| b.open_opt().is_some() && b.pre_settle_opt().is_some());
                if has_bar {
                    self.non_dom_bar_ok += 1;
                }
                let hist = ctx.future_history(c.symbol, 5);
                if !hist.is_empty() {
                    self.non_dom_hist_ok += 1;
                    let (v, oi, has_px) = last_hist_vol_oi(ctx, c.symbol);
                    if v > 0 && oi > 0 && has_px {
                        self.non_dom_oi_vol_ok += 1;
                    }
                }
                if self.roll_policy == "PROBE"
                    && self.probe_samples_logged < 12
                    && today.0 >= DateInt::from_ymd(2023, 1, 1).unwrap().0
                    && today.0 <= DateInt::from_ymd(2023, 4, 28).unwrap().0
                    && bdays_until(today, c.info.delist_date) <= 30
                {
                    let (v, oi, _) = last_hist_vol_oi(ctx, c.symbol);
                    let open_px = bar_opt
                        .and_then(|b| b.open_opt())
                        .map(|p| p.to_f64())
                        .unwrap_or(-1.0);
                    ctx.info(&format!(
                        "PROBE_NON_DOM date={} prod={} dom={} sym={} delist={} mult={} open={:.1} hist_len={} prev_vol={} prev_oi={}",
                        today.format_iso(),
                        product_prefix(prod),
                        dom.map(|s| s.as_str().to_owned()).unwrap_or_else(|| "NONE".to_owned()),
                        c.symbol.as_str(),
                        c.info.delist_date.format_iso(),
                        c.info.multiplier,
                        open_px,
                        hist.len(),
                        v,
                        oi
                    ));
                    self.probe_samples_logged += 1;
                }
            }
        }

        // Compute target legs for IF and IC
        let mut desired: BTreeMap<Symbol, f64> = BTreeMap::new();
        let if_targets = if self.if_target_yuan > 0.0 {
            self.select_leg_targets(ctx, FutureProduct::If, self.if_target_yuan, today)
        } else {
            Vec::new()
        };
        let ic_targets = if self.ic_target_yuan > 0.0 {
            self.select_leg_targets(ctx, FutureProduct::Ic, self.ic_target_yuan, today)
        } else {
            Vec::new()
        };
        if if_targets.len() > 1 || ic_targets.len() > 1 {
            self.dual_contract_days += 1;
        }
        for (s, n) in if_targets.iter().chain(ic_targets.iter()) {
            *desired.entry(*s).or_insert(0.0) += *n;
        }

        // Close any held contracts not in desired or expiring today
        let held_syms: Vec<Symbol> = ctx
            .future_positions(pidx)
            .iter()
            .filter(|p| p.side == PositionSide::Short && p.total_qty.is_positive())
            .map(|p| p.symbol)
            .collect();
        let mut rolled_any = false;
        for sym in held_syms {
            let expiring = ctx
                .future_info(sym)
                .is_some_and(|i| !i.delist_date.is_none() && today >= i.delist_date);
            if expiring || !desired.contains_key(&sym) {
                let blocked = ctx.future_bar(sym).is_some_and(|fb| is_buy_blocked(&fb));
                if !blocked {
                    let _ = ctx.order_future_target_lots(
                        pidx,
                        sym,
                        PositionSide::Short,
                        0,
                        OrderType::Market,
                    );
                    rolled_any = true;
                }
            }
        }

        let fut_eq = ctx.subportfolios()[pidx].total_equity.to_f64().max(0.0);
        let mut avail_margin = fut_eq * (self.fut_max_margin_pct as f64 / 100.0);
        let mut open_if_lots = 0_i64;
        let mut open_ic_lots = 0_i64;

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
            let raw_lots = (target_notional / c_notional).round() as i64;
            let max_lots = (avail_margin / (c_notional * INITIAL_MARGIN_RATE)).floor() as i64;
            let tgt_lots = raw_lots.clamp(0, max_lots.max(0));
            let cur_lots = ctx
                .future_position(pidx, sym, PositionSide::Short)
                .map_or(0, |p| p.total_qty.to_whole_shares().unwrap_or(0));
            let cur_notional = (cur_lots as f64) * c_notional;
            let drift_thresh = target_notional * (self.hedge_deadband_pct as f64 / 100.0);
            let need = rolled_any
                || cur_lots == 0
                || (tgt_lots != cur_lots && (target_notional - cur_notional).abs() >= drift_thresh)
                || desired.len() > 2;
            let blocked = (tgt_lots > cur_lots && is_sell_blocked(&fbar))
                || (tgt_lots < cur_lots && is_buy_blocked(&fbar));

            let eff_lots = if need && !blocked && tgt_lots != cur_lots {
                if !self.today_dom_set.contains(&sym) {
                    self.non_dom_order_submitted += 1;
                }
                // Record roll volume share when opening a new contract
                if cur_lots == 0 && tgt_lots > 0 {
                    let (prev_vol, _, _) = last_hist_vol_oi(ctx, sym);
                    if prev_vol > 0 {
                        let share = (tgt_lots as f64) / (prev_vol as f64);
                        let st = match info.product {
                            FutureProduct::If => &mut self.if_state,
                            _ => &mut self.ic_state,
                        };
                        st.sum_roll_vol_share += share;
                        st.roll_vol_obs += 1;
                    }
                }
                let _ = ctx.order_future_target_lots(
                    pidx,
                    sym,
                    PositionSide::Short,
                    tgt_lots,
                    OrderType::Market,
                );
                tgt_lots
            } else {
                cur_lots
            };

            let act_notional = (eff_lots as f64) * c_notional;
            avail_margin = (avail_margin - act_notional * INITIAL_MARGIN_RATE).max(0.0);
            match info.product {
                FutureProduct::If => {
                    open_if_lots += eff_lots;
                    self.sum_if_notional_yuan += act_notional;
                }
                FutureProduct::Ic => {
                    open_ic_lots += eff_lots;
                    self.sum_ic_notional_yuan += act_notional;
                }
                _ => {}
            }
        }
        self.today_if_open_lots = open_if_lots;
        self.today_ic_open_lots = open_ic_lots;
        Ok(())
    }

    fn on_after_trading(&mut self, ctx: &mut AfterTradingContext<'_>) -> StrategyResult<()> {
        for ord in ctx.today_orders() {
            if ord.status == OrderStatus::Rejected {
                self.total_rejected_orders += 1;
            }
        }
        for fill in ctx.today_fills() {
            self.fut_fill_count += 1;
            self.fut_turnover_yuan += fill.amount.to_f64().abs();
            self.fut_comm_yuan += fill.commission.to_f64().abs();
            if !self.today_dom_set.contains(&fill.symbol) {
                self.non_dom_fills_ok += 1;
            }
        }

        // Exact unbiased open-execution theoretical spot short PnL:
        // -q_{t-1} * m * (O_t - C_{t-1}) - q_t * m * (C_t - O_t)
        let mut eod_if = 0_i64;
        let mut eod_ic = 0_i64;
        for p in ctx.future_positions(self.fut_pindex) {
            if p.side != PositionSide::Short || !p.total_qty.is_positive() {
                continue;
            }
            let lots = p.total_qty.to_whole_shares().unwrap_or(0);
            if let Some(info) = ctx.future_info(p.symbol) {
                match info.product {
                    FutureProduct::If => eod_if += lots,
                    FutureProduct::Ic => eod_ic += lots,
                    _ => {}
                }
            }
        }

        if let Some(ib) = ctx.index_bar(Symbol::from_str(IDX_CSI300)) {
            let (pc, o, c) = (ib.pre_close.to_f64(), ib.open.to_f64(), ib.close.to_f64());
            if pc > 0.0 && o > 0.0 && c > 0.0 {
                self.spot_theo_if_yuan += -(self.prev_if_lots as f64) * 300.0 * (o - pc)
                    - (eod_if as f64) * 300.0 * (c - o);
            }
        }
        if let Some(ib) = ctx.index_bar(Symbol::from_str(IDX_CSI500)) {
            let (pc, o, c) = (ib.pre_close.to_f64(), ib.open.to_f64(), ib.close.to_f64());
            if pc > 0.0 && o > 0.0 && c > 0.0 {
                self.spot_theo_ic_yuan += -(self.prev_ic_lots as f64) * 200.0 * (o - pc)
                    - (eod_ic as f64) * 200.0 * (c - o);
            }
        }
        Ok(())
    }

    fn on_finish(&mut self, ctx: &mut FinishContext<'_>) -> StrategyResult<()> {
        let Some(sp) = ctx.subportfolios().get(self.fut_pindex).copied() else {
            return Ok(());
        };
        if sp.kind != SubPortfolioKind::IndexFutures {
            return Ok(());
        }
        let fut_net_pnl = sp.total_equity.to_f64() - sp.initial_cash.to_f64();
        let spot_theo_tot = self.spot_theo_if_yuan + self.spot_theo_ic_yuan;
        let total_drag = fut_net_pnl - spot_theo_tot;
        let years = (self.days_run as f64) / 252.0;
        let mean_if_notional = if self.days_run > 0 {
            self.sum_if_notional_yuan / (self.days_run as f64)
        } else {
            0.0
        };
        let mean_ic_notional = if self.days_run > 0 {
            self.sum_ic_notional_yuan / (self.days_run as f64)
        } else {
            0.0
        };
        let mean_tot_notional = mean_if_notional + mean_ic_notional;
        let ann_drag_pct = if mean_tot_notional > 0.0 && years > 0.0 {
            (total_drag / (mean_tot_notional * years)) * 100.0
        } else {
            0.0
        };
        let if_mean_td = if self.if_state.rolls > 0 {
            (self.if_state.sum_td_to_exp as f64) / (self.if_state.rolls as f64)
        } else {
            0.0
        };
        let ic_mean_td = if self.ic_state.rolls > 0 {
            (self.ic_state.sum_td_to_exp as f64) / (self.ic_state.rolls as f64)
        } else {
            0.0
        };
        let if_vol_share = if self.if_state.roll_vol_obs > 0 {
            (self.if_state.sum_roll_vol_share / (self.if_state.roll_vol_obs as f64)) * 100.0
        } else {
            0.0
        };
        let ic_vol_share = if self.ic_state.roll_vol_obs > 0 {
            (self.ic_state.sum_roll_vol_share / (self.ic_state.roll_vol_obs as f64)) * 100.0
        } else {
            0.0
        };
        let if_spread_bps = if self.if_state.roll_spread_obs > 0 {
            (self.if_state.roll_spread_sum / (self.if_state.roll_spread_obs as f64)) * 10_000.0
        } else {
            0.0
        };
        let ic_spread_bps = if self.ic_state.roll_spread_obs > 0 {
            (self.ic_state.roll_spread_sum / (self.ic_state.roll_spread_obs as f64)) * 10_000.0
        } else {
            0.0
        };

        ctx.info(&format!(
            "PROBE_SUMMARY policy={} lead={} split={} days={} non_dom_info={} non_dom_bar={} non_dom_hist={} non_dom_oivol={} non_dom_orders={} non_dom_fills={} dual_days={} total_fills={} rejected={}",
            self.roll_policy,
            self.roll_lead_days,
            self.roll_split_days,
            self.days_run,
            self.non_dom_info_ok,
            self.non_dom_bar_ok,
            self.non_dom_hist_ok,
            self.non_dom_oi_vol_ok,
            self.non_dom_order_submitted,
            self.non_dom_fills_ok,
            self.dual_contract_days,
            self.fut_fill_count,
            self.total_rejected_orders
        ));
        ctx.info(&format!(
            "ROLL_DIAG policy={} lead={} fut_net_wan={:.2} spot_theo_wan={:.2} total_drag_wan={:.2} ann_drag_on_notional_pct={:.3} fut_comm_wan={:.2} fut_to_yi={:.2} if_rolls={} if_d0={} if_td={:.2} if_vol_pct={:.3} if_spd_bps={:.1} ic_rolls={} ic_d0={} ic_td={:.2} ic_vol_pct={:.3} ic_spd_bps={:.1}",
            self.roll_policy,
            self.roll_lead_days,
            fut_net_pnl / 10_000.0,
            spot_theo_tot / 10_000.0,
            total_drag / 10_000.0,
            ann_drag_pct,
            self.fut_comm_yuan / 10_000.0,
            self.fut_turnover_yuan / 1e8,
            self.if_state.rolls,
            self.if_state.d0_rolls,
            if_mean_td,
            if_vol_share,
            if_spread_bps,
            self.ic_state.rolls,
            self.ic_state.d0_rolls,
            ic_mean_td,
            ic_vol_share,
            ic_spread_bps
        ));
        Ok(())
    }
}

#[cfg(not(test))]
qsuite_strategy_sdk::export_strategy!(RollProbeStrategy);
