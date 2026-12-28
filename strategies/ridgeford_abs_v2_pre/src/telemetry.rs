use qsuite_strategy_sdk::*;

use crate::universe_bucket::{IDX_CSI300, IDX_CSI500};

/// 精确开盘执行无偏三因子基差/展期/摩擦归因核算（彻底修复 v1.0.1 `-N_t * r_t` 凸性偏差）：
/// 每日理论现货做空损益严格等于：
/// `-q_{t-1} * m * (O_t - C_{t-1}) - q_t * m * (C_t - O_t)`。
pub fn exact_open_exec_spot_short_pnl(
    prev_lots: i64,
    eod_lots: i64,
    multiplier: f64,
    idx_pre_close: f64,
    idx_open: f64,
    idx_close: f64,
) -> f64 {
    if idx_pre_close <= 0.0 || idx_open <= 0.0 || idx_close <= 0.0 {
        return 0.0;
    }
    -(prev_lots as f64) * multiplier * (idx_open - idx_pre_close)
        - (eod_lots as f64) * multiplier * (idx_close - idx_open)
}

#[derive(Clone, Debug, Default)]
pub struct StrategyTelemetry {
    pub equity_days: usize,
    pub sum_total_equity_yuan: f64,
    pub hedge_days: usize,
    pub sum_if_ratio: f64,
    pub sum_ic_ratio: f64,
    pub sum_if_notional_yuan: f64,
    pub sum_ic_notional_yuan: f64,
    pub sum_b_if: f64,
    pub sum_b_ic: f64,
    pub sum_net_exp_est: f64,
    pub beta_obs_days: usize,
    pub peak_margin_util: f64,
    pub sum_margin_util: f64,
    // IF 持仓天数与非展期开关跳变诊断（检验机制 A 收缩防边角塌缩）
    pub if_active_days: usize,
    pub prev_if_active: bool,
    pub if_switch_flips: usize,
    // 三桶 [300, 500, Other] 每日累计权重
    pub bucket_weights_sum: [f64; 3],
    pub bucket_obs_days: usize,
    // 资金划转统计
    pub transfers_to_fut: usize,
    pub transfers_to_stock: usize,
    pub total_xfer_to_fut_yuan: f64,
    pub total_xfer_to_stock_yuan: f64,
    // 开盘持仓快照 & 精确无偏现货理论损益
    pub prev_if_lots: i64,
    pub prev_ic_lots: i64,
    pub exact_spot_theo_if_yuan: f64,
    pub exact_spot_theo_ic_yuan: f64,
    // 成交与显性费用
    pub stock_turnover_yuan: f64,
    pub fut_turnover_yuan: f64,
    pub fut_commission_yuan: f64,
    // 展期统计（按 IF / IC 分列）
    pub if_rolls: usize,
    pub if_d0_rolls: usize,
    pub if_sum_td_to_exp: i64,
    pub if_sum_vol_share: f64,
    pub if_vol_obs: usize,
    pub ic_rolls: usize,
    pub ic_d0_rolls: usize,
    pub ic_sum_td_to_exp: i64,
    pub ic_sum_vol_share: f64,
    pub ic_vol_obs: usize,
    pub non_dom_fallback_warns: usize,
}

impl StrategyTelemetry {
    pub fn record_open_lots_snapshot(&mut self, ctx: &BarOpenContext<'_>, fut_pindex: usize) {
        let mut if_l = 0_i64;
        let mut ic_l = 0_i64;
        for p in ctx.future_positions(fut_pindex) {
            if p.side != PositionSide::Short || !p.total_qty.is_positive() {
                continue;
            }
            let lots = p.total_qty.to_whole_shares().unwrap_or(0);
            if let Some(info) = ctx.future_info(p.symbol) {
                match info.product {
                    FutureProduct::If => if_l += lots,
                    FutureProduct::Ic => ic_l += lots,
                    _ => {}
                }
            }
        }
        self.prev_if_lots = if_l;
        self.prev_ic_lots = ic_l;
    }

    pub fn record_bucket_shares(&mut self, shares: [f64; 3]) {
        self.bucket_weights_sum[0] += shares[0];
        self.bucket_weights_sum[1] += shares[1];
        self.bucket_weights_sum[2] += shares[2];
        self.bucket_obs_days += 1;
    }

    #[allow(clippy::too_many_arguments)]
    pub fn record_hedge_day(
        &mut self,
        stock_notional: f64,
        act_if_notional: f64,
        act_ic_notional: f64,
        used_margin: f64,
        fut_eq: f64,
        diag_beta_if: f64,
        diag_beta_ic: f64,
        diag_net_exp: f64,
    ) {
        if stock_notional > 0.0 {
            self.sum_if_ratio += act_if_notional / stock_notional;
            self.sum_ic_ratio += act_ic_notional / stock_notional;
            self.sum_if_notional_yuan += act_if_notional;
            self.sum_ic_notional_yuan += act_ic_notional;
            self.hedge_days += 1;
        }
        self.sum_b_if += diag_beta_if;
        self.sum_b_ic += diag_beta_ic;
        self.sum_net_exp_est += diag_net_exp;
        self.beta_obs_days += 1;

        let cur_if_active = act_if_notional > 1.0;
        if cur_if_active {
            self.if_active_days += 1;
        }
        if self.hedge_days > 1 && cur_if_active != self.prev_if_active {
            self.if_switch_flips += 1;
        }
        self.prev_if_active = cur_if_active;

        if fut_eq > 0.0 {
            let mu = used_margin / fut_eq;
            self.sum_margin_util += mu;
            if mu > self.peak_margin_util {
                self.peak_margin_util = mu;
            }
        }
    }

    pub fn record_roll_event(
        &mut self,
        product: FutureProduct,
        td_to_exp: i32,
        vol_share: Option<f64>,
    ) {
        match product {
            FutureProduct::If => {
                self.if_rolls += 1;
                if td_to_exp == 0 {
                    self.if_d0_rolls += 1;
                }
                self.if_sum_td_to_exp += i64::from(td_to_exp);
                if let Some(vs) = vol_share {
                    self.if_sum_vol_share += vs;
                    self.if_vol_obs += 1;
                }
            }
            FutureProduct::Ic => {
                self.ic_rolls += 1;
                if td_to_exp == 0 {
                    self.ic_d0_rolls += 1;
                }
                self.ic_sum_td_to_exp += i64::from(td_to_exp);
                if let Some(vs) = vol_share {
                    self.ic_sum_vol_share += vs;
                    self.ic_vol_obs += 1;
                }
            }
            _ => {}
        }
    }

    pub fn on_after_trading(&mut self, ctx: &AfterTradingContext<'_>) {
        let tot_eq = ctx.account().total_equity.to_f64();
        if tot_eq > 0.0 && tot_eq.is_finite() {
            self.sum_total_equity_yuan += tot_eq;
            self.equity_days += 1;
        }
        for fill in ctx.today_fills() {
            let amt = fill.amount.to_f64().abs();
            if ctx.future_info(fill.symbol).is_some() {
                self.fut_turnover_yuan += amt;
                self.fut_commission_yuan += fill.commission.to_f64().abs();
            } else {
                self.stock_turnover_yuan += amt;
            }
        }

        let sps = ctx.subportfolios();
        if sps.len() >= 2 && sps[1].kind == SubPortfolioKind::IndexFutures {
            let mut eod_if = 0_i64;
            let mut eod_ic = 0_i64;
            for p in ctx.future_positions(1) {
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
                self.exact_spot_theo_if_yuan += exact_open_exec_spot_short_pnl(
                    self.prev_if_lots,
                    eod_if,
                    300.0,
                    ib.pre_close.to_f64(),
                    ib.open.to_f64(),
                    ib.close.to_f64(),
                );
            }
            if let Some(ib) = ctx.index_bar(Symbol::from_str(IDX_CSI500)) {
                self.exact_spot_theo_ic_yuan += exact_open_exec_spot_short_pnl(
                    self.prev_ic_lots,
                    eod_ic,
                    200.0,
                    ib.pre_close.to_f64(),
                    ib.open.to_f64(),
                    ib.close.to_f64(),
                );
            }
        }
    }

    pub fn emit_finish_summary(
        &self,
        ctx: &mut FinishContext<'_>,
        hedge_mode: &str,
        roll_policy: &str,
        dd_activations: usize,
        dd_active_days: usize,
    ) {
        if self.bucket_obs_days > 0 {
            let bd = self.bucket_obs_days as f64;
            ctx.info(&format!(
                "v2_pre_buckets: days={}, w_300={:.2}%, w_500={:.2}%, w_other={:.2}%",
                self.bucket_obs_days,
                (self.bucket_weights_sum[0] / bd) * 100.0,
                (self.bucket_weights_sum[1] / bd) * 100.0,
                (self.bucket_weights_sum[2] / bd) * 100.0
            ));
        }

        if self.hedge_days > 0 {
            let d = self.hedge_days as f64;
            let mean_if = self.sum_if_ratio / d;
            let mean_ic = self.sum_ic_ratio / d;
            let mean_mu = self.sum_margin_util / d;
            let if_day_pct = (self.if_active_days as f64 / d) * 100.0;
            let tot_notional = self.sum_if_notional_yuan + self.sum_ic_notional_yuan;
            let if_notional_share = if tot_notional > 0.0 {
                (self.sum_if_notional_yuan / tot_notional) * 100.0
            } else {
                0.0
            };
            let bd = self.beta_obs_days.max(1) as f64;
            ctx.info(&format!(
                "v2_pre_hedge: mode={}, roll={}, days={}, mean_if={:.2}%, mean_ic={:.2}%, if_share_of_short={:.2}%, if_days={:.1}%, if_flips={}, mean_b_if={:.3}, mean_b_ic={:.3}, mean_net_exp={:.2}%, mean_mu={:.2}%, peak_mu={:.2}%, dd_act={}, dd_days={}, xfer_fut={}, xfer_stk={}",
                hedge_mode,
                roll_policy,
                self.hedge_days,
                mean_if * 100.0,
                mean_ic * 100.0,
                if_notional_share,
                if_day_pct,
                self.if_switch_flips,
                self.sum_b_if / bd,
                self.sum_b_ic / bd,
                (self.sum_net_exp_est / bd) * 100.0,
                mean_mu * 100.0,
                self.peak_margin_util * 100.0,
                dd_activations,
                dd_active_days,
                self.transfers_to_fut,
                self.transfers_to_stock
            ));
        }

        let if_td = if self.if_rolls > 0 {
            self.if_sum_td_to_exp as f64 / self.if_rolls as f64
        } else {
            0.0
        };
        let ic_td = if self.ic_rolls > 0 {
            self.ic_sum_td_to_exp as f64 / self.ic_rolls as f64
        } else {
            0.0
        };
        let if_vs = if self.if_vol_obs > 0 {
            (self.if_sum_vol_share / self.if_vol_obs as f64) * 100.0
        } else {
            0.0
        };
        let ic_vs = if self.ic_vol_obs > 0 {
            (self.ic_sum_vol_share / self.ic_vol_obs as f64) * 100.0
        } else {
            0.0
        };
        ctx.info(&format!(
            "v2_pre_rolls: if_rolls={}, if_d0={}, if_mean_td={:.2}, if_vol_share={:.3}%, ic_rolls={}, ic_d0={}, ic_mean_td={:.2}, ic_vol_share={:.3}%, non_dom_fallbacks={}",
            self.if_rolls,
            self.if_d0_rolls,
            if_td,
            if_vs,
            self.ic_rolls,
            self.ic_d0_rolls,
            ic_td,
            ic_vs,
            self.non_dom_fallback_warns
        ));

        let sps = ctx.subportfolios();
        if sps.len() >= 2 && self.equity_days > 0 {
            let years = (self.equity_days as f64) / 252.0;
            let mean_eq = self.sum_total_equity_yuan / (self.equity_days as f64);
            let stock_to = if mean_eq > 0.0 && years > 0.0 {
                self.stock_turnover_yuan / mean_eq / years
            } else {
                0.0
            };
            let fut_to = if mean_eq > 0.0 && years > 0.0 {
                self.fut_turnover_yuan / mean_eq / years
            } else {
                0.0
            };
            let s0 = sps[0];
            let s1 = sps[1];
            let stock_net_pnl = (s0.total_equity.to_f64() - s0.initial_cash.to_f64())
                + self.total_xfer_to_fut_yuan
                - self.total_xfer_to_stock_yuan;
            let fut_net_pnl = (s1.total_equity.to_f64() - s1.initial_cash.to_f64())
                - self.total_xfer_to_fut_yuan
                + self.total_xfer_to_stock_yuan;
            let exact_spot_tot = self.exact_spot_theo_if_yuan + self.exact_spot_theo_ic_yuan;
            let exact_basis_drag = fut_net_pnl - exact_spot_tot;
            let ann_drag_on_eq_pct = if mean_eq > 0.0 && years > 0.0 {
                (exact_basis_drag / (mean_eq * years)) * 100.0
            } else {
                0.0
            };
            ctx.info(&format!(
                "v2_pre_pnl_exact: stock_net_wan={:.2}, fut_net_wan={:.2}, exact_spot_if_wan={:.2}, exact_spot_ic_wan={:.2}, exact_spot_tot_wan={:.2}, exact_basis_drag_wan={:.2}, ann_drag_on_eq_pct={:.3}%, fut_comm_wan={:.2}, stock_ann_to={:.2}x, fut_ann_to={:.2}x",
                stock_net_pnl / 10_000.0,
                fut_net_pnl / 10_000.0,
                self.exact_spot_theo_if_yuan / 10_000.0,
                self.exact_spot_theo_ic_yuan / 10_000.0,
                exact_spot_tot / 10_000.0,
                exact_basis_drag / 10_000.0,
                ann_drag_on_eq_pct,
                self.fut_commission_yuan / 10_000.0,
                stock_to,
                fut_to
            ));
        }
    }
}
