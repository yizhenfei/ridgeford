use qsuite_strategy_sdk::*;
use std::collections::{BTreeMap, BTreeSet};

use crate::universe_bucket::{
    BucketSnapshot, ConstituentBucket, IDX_CSI1000, IDX_CSI300, IDX_CSI500, IDX_SSE50,
};

pub const PROD_IH: usize = 0;
pub const PROD_IF: usize = 1;
pub const PROD_IC: usize = 2;
pub const PROD_IM: usize = 3;

pub fn prod_idx(p: FutureProduct) -> Option<usize> {
    match p {
        FutureProduct::Ih => Some(PROD_IH),
        FutureProduct::If => Some(PROD_IF),
        FutureProduct::Ic => Some(PROD_IC),
        FutureProduct::Im => Some(PROD_IM),
        _ => None,
    }
}

pub fn prod_index_code(idx: usize) -> &'static str {
    match idx {
        PROD_IH => IDX_SSE50,
        PROD_IF => IDX_CSI300,
        PROD_IC => IDX_CSI500,
        PROD_IM => IDX_CSI1000,
        _ => IDX_CSI300,
    }
}

pub fn prod_default_mult(idx: usize) -> f64 {
    match idx {
        PROD_IH | PROD_IF => 300.0,
        PROD_IC | PROD_IM => 200.0,
        _ => 300.0,
    }
}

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

/// 单合约无负债盯市日损益纯函数（支持开/平/持有/展期，精确对齐交易所结算口径）。
pub fn contract_mtm_pnl_yuan(
    prev_signed_lots: f64,
    prev_settle: f64,
    eod_signed_lots: f64,
    eod_settle: f64,
    mult: f64,
    trade_signed_qty_px_sum: f64,
    commission_yuan: f64,
) -> f64 {
    (eod_signed_lots * eod_settle - prev_signed_lots * prev_settle - trade_signed_qty_px_sum) * mult
        - commission_yuan
}

#[derive(Clone, Debug)]
pub struct StrategyTelemetry {
    pub equity_days: usize,
    pub sum_total_equity_yuan: f64,
    pub hedge_days: usize,
    pub im_tradable_days: usize,
    // 兼容旧三桶开盘目标权重统计
    pub bucket_weights_sum: [f64; 3],
    pub bucket_obs_days: usize,
    // 新增五桶日终市值权重统计 [B_50, B_300_ex50, B_500, B_1000, B_other]
    pub eod_bucket_weights_sum: [f64; 5],
    pub eod_bucket_obs_days: usize,
    // 四品种分项统计 [IH, IF, IC, IM]
    pub sum_ratio: [f64; 4],
    pub sum_notional_yuan: [f64; 4],
    pub sum_lots: [f64; 4],
    pub active_days: [usize; 4],
    pub sum_beta: [f64; 4],
    pub beta_obs_days: [usize; 4],
    pub sum_net_exp_est: f64,
    pub total_beta_obs_days: usize,
    pub peak_margin_util: f64,
    pub sum_margin_util: f64,
    // IF 跳变诊断（保留兼容）
    pub prev_if_active: bool,
    pub if_switch_flips: usize,
    // 资金划转统计
    pub transfers_to_fut: usize,
    pub transfers_to_stock: usize,
    pub total_xfer_to_fut_yuan: f64,
    pub total_xfer_to_stock_yuan: f64,
    // 开盘快照 & 动态乘数 & 精确无偏现货理论损益 & 分品种盯市损益
    pub prev_lots: [i64; 4],
    pub prev_mult: [f64; 4],
    pub exact_spot_theo_yuan: [f64; 4],
    pub fut_pnl_yuan: [f64; 4],
    // symbol -> (prod_idx, signed_lots, mult, settle_px)
    prev_fut_mtm: BTreeMap<Symbol, (usize, f64, f64, f64)>,
    // 成交与显性费用
    pub stock_turnover_yuan: f64,
    pub fut_turnover_yuan: f64,
    pub fut_commission_yuan: f64,
    // 四品种展期统计 [IH, IF, IC, IM]
    pub rolls: [usize; 4],
    pub d0_rolls: [usize; 4],
    pub sum_td_to_exp: [i64; 4],
    pub sum_vol_share: [f64; 4],
    pub vol_obs: [usize; 4],
    pub non_dom_fallback_warns: usize,
    // 分池对口打分路由诊断（仅 routing_mode=1/2 时累计并输出，确保 mode=0 逐字一致）
    pub routing_mode_obs: usize,
    pub routing_obs_days: usize,
    pub routing_s1000_fallback_days: usize,
    pub routing_sel_sums: [usize; 3],
}

impl Default for StrategyTelemetry {
    fn default() -> Self {
        Self {
            equity_days: 0,
            sum_total_equity_yuan: 0.0,
            hedge_days: 0,
            im_tradable_days: 0,
            bucket_weights_sum: [0.0; 3],
            bucket_obs_days: 0,
            eod_bucket_weights_sum: [0.0; 5],
            eod_bucket_obs_days: 0,
            sum_ratio: [0.0; 4],
            sum_notional_yuan: [0.0; 4],
            sum_lots: [0.0; 4],
            active_days: [0; 4],
            sum_beta: [0.0; 4],
            beta_obs_days: [0; 4],
            sum_net_exp_est: 0.0,
            total_beta_obs_days: 0,
            peak_margin_util: 0.0,
            sum_margin_util: 0.0,
            prev_if_active: false,
            if_switch_flips: 0,
            transfers_to_fut: 0,
            transfers_to_stock: 0,
            total_xfer_to_fut_yuan: 0.0,
            total_xfer_to_stock_yuan: 0.0,
            prev_lots: [0; 4],
            prev_mult: [300.0, 300.0, 200.0, 200.0],
            exact_spot_theo_yuan: [0.0; 4],
            fut_pnl_yuan: [0.0; 4],
            prev_fut_mtm: BTreeMap::new(),
            stock_turnover_yuan: 0.0,
            fut_turnover_yuan: 0.0,
            fut_commission_yuan: 0.0,
            rolls: [0; 4],
            d0_rolls: [0; 4],
            sum_td_to_exp: [0; 4],
            sum_vol_share: [0.0; 4],
            vol_obs: [0; 4],
            non_dom_fallback_warns: 0,
            routing_mode_obs: 0,
            routing_obs_days: 0,
            routing_s1000_fallback_days: 0,
            routing_sel_sums: [0; 3],
        }
    }
}

impl StrategyTelemetry {
    pub fn record_routing_day(&mut self, mode: usize, used_fallback: bool, sel_counts: [usize; 3]) {
        self.routing_mode_obs = mode;
        self.routing_obs_days += 1;
        if used_fallback {
            self.routing_s1000_fallback_days += 1;
        }
        self.routing_sel_sums[0] += sel_counts[0];
        self.routing_sel_sums[1] += sel_counts[1];
        self.routing_sel_sums[2] += sel_counts[2];
    }
    pub fn record_open_lots_snapshot(&mut self, ctx: &BarOpenContext<'_>, fut_pindex: usize) {
        let mut lots_by_p = [0_i64; 4];
        for p in ctx.future_positions(fut_pindex) {
            if p.side != PositionSide::Short || !p.total_qty.is_positive() {
                continue;
            }
            let lots = p.total_qty.to_whole_shares().unwrap_or(0);
            if let Some(info) = ctx.future_info(p.symbol)
                && let Some(idx) = prod_idx(info.product)
            {
                lots_by_p[idx] += lots;
                self.prev_mult[idx] = f64::from(info.multiplier);
            }
        }
        self.prev_lots = lots_by_p;
    }

    pub fn record_bucket_shares(&mut self, shares3: [f64; 3]) {
        self.bucket_weights_sum[0] += shares3[0];
        self.bucket_weights_sum[1] += shares3[1];
        self.bucket_weights_sum[2] += shares3[2];
        self.bucket_obs_days += 1;
    }

    #[allow(clippy::too_many_arguments)]
    pub fn record_hedge_day_4fut(
        &mut self,
        stock_notional: f64,
        notionals: [f64; 4],
        lots: [i64; 4],
        used_margin: f64,
        fut_eq: f64,
        betas: [f64; 4],
        diag_net_exp: f64,
        im_tradable_today: bool,
    ) {
        if im_tradable_today {
            self.im_tradable_days += 1;
        }
        if stock_notional > 0.0 {
            for i in 0..4 {
                self.sum_ratio[i] += notionals[i] / stock_notional;
                self.sum_notional_yuan[i] += notionals[i];
                self.sum_lots[i] += lots[i] as f64;
                if notionals[i] > 1.0 {
                    self.active_days[i] += 1;
                }
            }
            self.hedge_days += 1;
        }
        for i in 0..4 {
            if betas[i] > 0.0 {
                self.sum_beta[i] += betas[i];
                self.beta_obs_days[i] += 1;
            }
        }
        self.sum_net_exp_est += diag_net_exp;
        self.total_beta_obs_days += 1;

        let cur_if_active = notionals[PROD_IF] > 1.0;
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
        if let Some(idx) = prod_idx(product) {
            self.rolls[idx] += 1;
            if td_to_exp == 0 {
                self.d0_rolls[idx] += 1;
            }
            self.sum_td_to_exp[idx] += i64::from(td_to_exp);
            if let Some(vs) = vol_share {
                self.sum_vol_share[idx] += vs;
                self.vol_obs[idx] += 1;
            }
        }
    }

    pub fn on_after_trading(&mut self, ctx: &AfterTradingContext<'_>, last_buckets: &BucketSnapshot) {
        let tot_eq = ctx.account().total_equity.to_f64();
        if tot_eq > 0.0 && tot_eq.is_finite() {
            self.sum_total_equity_yuan += tot_eq;
            self.equity_days += 1;
        }

        let sps = ctx.subportfolios();
        let has_fut_sub = sps.len() >= 2
            && sps[0].kind == SubPortfolioKind::Stock
            && sps[1].kind == SubPortfolioKind::IndexFutures;

        // 1. 记录日终五桶市值权重 [B_50, B_300_ex50, B_500, B_1000, B_other]
        let stk_positions = if has_fut_sub {
            ctx.positions_in(0)
        } else {
            ctx.positions()
        };
        let mut mv_b = [0.0_f64; 5];
        for p in stk_positions {
            let mv = p.market_value.to_f64();
            if mv <= 0.0 || !mv.is_finite() {
                continue;
            }
            let b_idx = match last_buckets.classify(p.symbol) {
                ConstituentBucket::Sse50 => 0,
                ConstituentBucket::Csi300Ex50 => 1,
                ConstituentBucket::Csi500 => 2,
                ConstituentBucket::Csi1000 => 3,
                ConstituentBucket::Other => 4,
            };
            mv_b[b_idx] += mv;
        }
        let mv_tot: f64 = mv_b.iter().sum();
        if mv_tot > 0.0 {
            for i in 0..5 {
                self.eod_bucket_weights_sum[i] += mv_b[i] / mv_tot;
            }
            self.eod_bucket_obs_days += 1;
        }

        // 2. 统计成交并按合约收集期货交易现金流
        let mut fut_tr_sum: BTreeMap<Symbol, (usize, f64, f64, f64)> = BTreeMap::new();
        for fill in ctx.today_fills() {
            let amt = fill.amount.to_f64().abs();
            if let Some(info) = ctx.future_info(fill.symbol) {
                self.fut_turnover_yuan += amt;
                let comm = fill.commission.to_f64().abs();
                self.fut_commission_yuan += comm;
                if let Some(idx) = prod_idx(info.product) {
                    let q = fill.qty.to_f64();
                    let dq = if fill.side == Side::Buy { q } else { -q };
                    let px = fill.price.to_f64();
                    let mult = f64::from(info.multiplier);
                    let entry = fut_tr_sum.entry(fill.symbol).or_insert((idx, mult, 0.0, 0.0));
                    entry.2 += dq * px;
                    entry.3 += comm;
                }
            } else {
                self.stock_turnover_yuan += amt;
            }
        }

        if has_fut_sub {
            // 3. 日终四品种空头手数与动态乘数（兼构建今日盯市基准映射）
            let mut eod_lots = [0_i64; 4];
            let mut eod_mult = self.prev_mult;
            let mut cur_fut_mtm: BTreeMap<Symbol, (usize, f64, f64, f64)> = BTreeMap::new();
            for p in ctx.future_positions(1) {
                if !p.total_qty.is_positive() {
                    continue;
                }
                let q = p.total_qty.to_f64();
                let lots_i = p.total_qty.to_whole_shares().unwrap_or(0);
                let signed_q = if p.side == PositionSide::Short { -q } else { q };
                let Some(info) = ctx.future_info(p.symbol) else {
                    continue;
                };
                let Some(idx) = prod_idx(info.product) else {
                    continue;
                };
                let mult = f64::from(info.multiplier);
                let settle_px = p.pre_settle.to_f64();
                if p.side == PositionSide::Short {
                    eod_lots[idx] += lots_i;
                }
                eod_mult[idx] = mult;
                cur_fut_mtm.insert(p.symbol, (idx, signed_q, mult, settle_px));
            }

            // 4. 分品种精确盯市损益核算（含日内开平平仓已实现损益与手续费）
            let mut all_syms: BTreeSet<Symbol> = BTreeSet::new();
            all_syms.extend(self.prev_fut_mtm.keys().copied());
            all_syms.extend(cur_fut_mtm.keys().copied());
            all_syms.extend(fut_tr_sum.keys().copied());
            for sym in all_syms {
                let prev = self.prev_fut_mtm.get(&sym).copied();
                let cur = cur_fut_mtm.get(&sym).copied();
                let tr = fut_tr_sum.get(&sym).copied();
                let (idx, mult) = match (prev, cur, tr) {
                    (Some((i, _, m, _)), _, _) => (i, m),
                    (_, Some((i, _, m, _)), _) => (i, m),
                    (_, _, Some((i, m, _, _))) => (i, m),
                    (None, None, None) => continue,
                };
                let (pq, pcp) = prev.map_or((0.0, 0.0), |(_, q, _, px)| (q, px));
                let (cq, ccp) = cur.map_or((0.0, 0.0), |(_, q, _, px)| (q, px));
                let (tr_sum, comm) = tr.map_or((0.0, 0.0), |(_, _, s, c)| (s, c));
                self.fut_pnl_yuan[idx] +=
                    contract_mtm_pnl_yuan(pq, pcp, cq, ccp, mult, tr_sum, comm);
            }
            self.prev_fut_mtm = cur_fut_mtm;

            // 5. 四品种精确开盘执行无偏现货理论空头损益（动态乘数）
            for i in 0..4 {
                if self.prev_lots[i] == 0 && eod_lots[i] == 0 {
                    continue;
                }
                let mult = if eod_mult[i] > 0.0 {
                    eod_mult[i]
                } else {
                    prod_default_mult(i)
                };
                if let Some(ib) = ctx.index_bar(Symbol::from_str(prod_index_code(i))) {
                    self.exact_spot_theo_yuan[i] += exact_open_exec_spot_short_pnl(
                        self.prev_lots[i],
                        eod_lots[i],
                        mult,
                        ib.pre_close.to_f64(),
                        ib.open.to_f64(),
                        ib.close.to_f64(),
                    );
                }
            }
            self.prev_mult = eod_mult;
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

        if self.eod_bucket_obs_days > 0 {
            let ed = self.eod_bucket_obs_days as f64;
            ctx.info(&format!(
                "v2_4fut_buckets_eod: days={}, w_50={:.2}%, w_300_ex50={:.2}%, w_500={:.2}%, w_1000={:.2}%, w_other={:.2}%",
                self.eod_bucket_obs_days,
                (self.eod_bucket_weights_sum[0] / ed) * 100.0,
                (self.eod_bucket_weights_sum[1] / ed) * 100.0,
                (self.eod_bucket_weights_sum[2] / ed) * 100.0,
                (self.eod_bucket_weights_sum[3] / ed) * 100.0,
                (self.eod_bucket_weights_sum[4] / ed) * 100.0
            ));
        }

        if self.routing_obs_days > 0 {
            let rd = self.routing_obs_days as f64;
            ctx.info(&format!(
                "v2_dualpool_routing: mode={}, days={}, s1000_fallbacks={}, mean_sel_800={:.2}, mean_sel_1000={:.2}, mean_sel_sat={:.2}",
                self.routing_mode_obs,
                self.routing_obs_days,
                self.routing_s1000_fallback_days,
                self.routing_sel_sums[0] as f64 / rd,
                self.routing_sel_sums[1] as f64 / rd,
                self.routing_sel_sums[2] as f64 / rd
            ));
        }

        if self.hedge_days > 0 {
            let d = self.hedge_days as f64;
            let mean_r = [
                self.sum_ratio[0] / d,
                self.sum_ratio[1] / d,
                self.sum_ratio[2] / d,
                self.sum_ratio[3] / d,
            ];
            let mean_lots = [
                self.sum_lots[0] / d,
                self.sum_lots[1] / d,
                self.sum_lots[2] / d,
                self.sum_lots[3] / d,
            ];
            let tot_notional: f64 = self.sum_notional_yuan.iter().sum();
            let shares = if tot_notional > 0.0 {
                [
                    (self.sum_notional_yuan[0] / tot_notional) * 100.0,
                    (self.sum_notional_yuan[1] / tot_notional) * 100.0,
                    (self.sum_notional_yuan[2] / tot_notional) * 100.0,
                    (self.sum_notional_yuan[3] / tot_notional) * 100.0,
                ]
            } else {
                [0.0; 4]
            };
            let mean_b = [
                if self.beta_obs_days[0] > 0 {
                    self.sum_beta[0] / (self.beta_obs_days[0] as f64)
                } else {
                    0.0
                },
                if self.beta_obs_days[1] > 0 {
                    self.sum_beta[1] / (self.beta_obs_days[1] as f64)
                } else {
                    0.0
                },
                if self.beta_obs_days[2] > 0 {
                    self.sum_beta[2] / (self.beta_obs_days[2] as f64)
                } else {
                    0.0
                },
                if self.beta_obs_days[3] > 0 {
                    self.sum_beta[3] / (self.beta_obs_days[3] as f64)
                } else {
                    0.0
                },
            ];
            let mean_mu = self.sum_margin_util / d;
            let if_day_pct = (self.active_days[PROD_IF] as f64 / d) * 100.0;
            let bd = self.total_beta_obs_days.max(1) as f64;
            ctx.info(&format!(
                "v2_pre_hedge: mode={}, roll={}, days={}, mean_if={:.2}%, mean_ic={:.2}%, if_share_of_short={:.2}%, if_days={:.1}%, if_flips={}, mean_b_if={:.3}, mean_b_ic={:.3}, mean_net_exp={:.2}%, mean_mu={:.2}%, peak_mu={:.2}%, dd_act={}, dd_days={}, xfer_fut={}, xfer_stk={}",
                hedge_mode,
                roll_policy,
                self.hedge_days,
                mean_r[PROD_IF] * 100.0,
                mean_r[PROD_IC] * 100.0,
                shares[PROD_IF],
                if_day_pct,
                self.if_switch_flips,
                mean_b[PROD_IF],
                mean_b[PROD_IC],
                (self.sum_net_exp_est / bd) * 100.0,
                mean_mu * 100.0,
                self.peak_margin_util * 100.0,
                dd_activations,
                dd_active_days,
                self.transfers_to_fut,
                self.transfers_to_stock
            ));
            ctx.info(&format!(
                "v2_4fut_hedge: im_tradable_days={}, mean_ih={:.2}%, mean_if={:.2}%, mean_ic={:.2}%, mean_im={:.2}%, lots_ih={:.2}, lots_if={:.2}, lots_ic={:.2}, lots_im={:.2}, share_ih={:.2}%, share_if={:.2}%, share_ic={:.2}%, share_im={:.2}%, b_ih={:.3}, b_if={:.3}, b_ic={:.3}, b_im={:.3}",
                self.im_tradable_days,
                mean_r[0] * 100.0,
                mean_r[1] * 100.0,
                mean_r[2] * 100.0,
                mean_r[3] * 100.0,
                mean_lots[0],
                mean_lots[1],
                mean_lots[2],
                mean_lots[3],
                shares[0],
                shares[1],
                shares[2],
                shares[3],
                mean_b[0],
                mean_b[1],
                mean_b[2],
                mean_b[3]
            ));
        }

        let mean_td = |i: usize| -> f64 {
            if self.rolls[i] > 0 {
                self.sum_td_to_exp[i] as f64 / self.rolls[i] as f64
            } else {
                0.0
            }
        };
        let mean_vs = |i: usize| -> f64 {
            if self.vol_obs[i] > 0 {
                (self.sum_vol_share[i] / self.vol_obs[i] as f64) * 100.0
            } else {
                0.0
            }
        };
        ctx.info(&format!(
            "v2_pre_rolls: if_rolls={}, if_d0={}, if_mean_td={:.2}, if_vol_share={:.3}%, ic_rolls={}, ic_d0={}, ic_mean_td={:.2}, ic_vol_share={:.3}%, non_dom_fallbacks={}",
            self.rolls[PROD_IF],
            self.d0_rolls[PROD_IF],
            mean_td(PROD_IF),
            mean_vs(PROD_IF),
            self.rolls[PROD_IC],
            self.d0_rolls[PROD_IC],
            mean_td(PROD_IC),
            mean_vs(PROD_IC),
            self.non_dom_fallback_warns
        ));
        ctx.info(&format!(
            "v2_4fut_rolls: ih_rolls={}/d0={}/td={:.2}/vs={:.3}%, if_rolls={}/d0={}/td={:.2}/vs={:.3}%, ic_rolls={}/d0={}/td={:.2}/vs={:.3}%, im_rolls={}/d0={}/td={:.2}/vs={:.3}%, non_dom_fallbacks={}",
            self.rolls[0], self.d0_rolls[0], mean_td(0), mean_vs(0),
            self.rolls[1], self.d0_rolls[1], mean_td(1), mean_vs(1),
            self.rolls[2], self.d0_rolls[2], mean_td(2), mean_vs(2),
            self.rolls[3], self.d0_rolls[3], mean_td(3), mean_vs(3),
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
            let exact_spot_tot: f64 = self.exact_spot_theo_yuan.iter().sum();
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
                self.exact_spot_theo_yuan[PROD_IF] / 10_000.0,
                self.exact_spot_theo_yuan[PROD_IC] / 10_000.0,
                exact_spot_tot / 10_000.0,
                exact_basis_drag / 10_000.0,
                ann_drag_on_eq_pct,
                self.fut_commission_yuan / 10_000.0,
                stock_to,
                fut_to
            ));

            let mut drag_p = [0.0_f64; 4];
            let mut ann_drag_p = [0.0_f64; 4];
            let mut short_drag_p = [0.0_f64; 4];
            for i in 0..4 {
                drag_p[i] = self.fut_pnl_yuan[i] - self.exact_spot_theo_yuan[i];
                if mean_eq > 0.0 && years > 0.0 {
                    ann_drag_p[i] = (drag_p[i] / (mean_eq * years)) * 100.0;
                }
                let short_ny = self.sum_notional_yuan[i] / 252.0;
                if short_ny > 1.0 {
                    short_drag_p[i] = (drag_p[i] / short_ny) * 100.0;
                }
            }
            ctx.info(&format!(
                "v2_4fut_pnl_exact: fut_ih_wan={:.2}, fut_if_wan={:.2}, fut_ic_wan={:.2}, fut_im_wan={:.2}, spot_ih_wan={:.2}, spot_if_wan={:.2}, spot_ic_wan={:.2}, spot_im_wan={:.2}, drag_ih_wan={:.2}, drag_if_wan={:.2}, drag_ic_wan={:.2}, drag_im_wan={:.2}, ann_drag_ih_pct={:.3}%, ann_drag_if_pct={:.3}%, ann_drag_ic_pct={:.3}%, ann_drag_im_pct={:.3}%, short_drag_ih_pct={:.3}%, short_drag_if_pct={:.3}%, short_drag_ic_pct={:.3}%, short_drag_im_pct={:.3}%",
                self.fut_pnl_yuan[0] / 10_000.0,
                self.fut_pnl_yuan[1] / 10_000.0,
                self.fut_pnl_yuan[2] / 10_000.0,
                self.fut_pnl_yuan[3] / 10_000.0,
                self.exact_spot_theo_yuan[0] / 10_000.0,
                self.exact_spot_theo_yuan[1] / 10_000.0,
                self.exact_spot_theo_yuan[2] / 10_000.0,
                self.exact_spot_theo_yuan[3] / 10_000.0,
                drag_p[0] / 10_000.0,
                drag_p[1] / 10_000.0,
                drag_p[2] / 10_000.0,
                drag_p[3] / 10_000.0,
                ann_drag_p[0],
                ann_drag_p[1],
                ann_drag_p[2],
                ann_drag_p[3],
                short_drag_p[0],
                short_drag_p[1],
                short_drag_p[2],
                short_drag_p[3]
            ));
        }
    }
}
