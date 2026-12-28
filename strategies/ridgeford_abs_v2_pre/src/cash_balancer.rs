use qsuite_strategy_sdk::*;

pub const MIN_TRANSFER_YUAN: i64 = 500_000;

#[derive(Clone, Copy, Debug, Default)]
pub struct CashBalanceOutcome {
    pub fut_needs_cash: bool,
    pub xfer_to_fut_yuan: f64,
    pub xfer_to_stock_yuan: f64,
}

pub fn cny_mul_bps(m: Money, bps: i32) -> Money {
    if m.is_none() || bps <= 0 {
        return Money::zero(m.currency, m.scale);
    }
    let raw = ((i128::from(m.raw()) * i128::from(bps)) / 10_000) as i64;
    Money::from_raw(raw, m.currency, m.scale)
}

pub fn yuan_to_money_like(yuan: i64, template: Money) -> Money {
    let scale_factor = 10_i128.pow(u32::from(template.scale));
    let raw = (i128::from(yuan) * scale_factor) as i64;
    Money::from_raw(raw, template.currency, template.scale)
}

/// 双子账户现金触发带动态平衡：
/// - 期货子账户占比低于 `fut_min_share_bps` 时从股票子账户划补保证金垫；
/// - 高于 `fut_max_share_bps` 时在保留 >= 1.0x 已用保证金空闲现金的前提下回划股票复利。
pub fn rebalance_subportfolio_cash(
    ctx: &mut BarOpenContext<'_>,
    fut_min_share_bps: i32,
    fut_target_share_bps: i32,
    fut_max_share_bps: i32,
) -> CashBalanceOutcome {
    let mut out = CashBalanceOutcome::default();
    let total_eq = ctx.account().total_equity;
    let sps = ctx.subportfolios();
    if sps.len() < 2
        || sps[0].kind != SubPortfolioKind::Stock
        || sps[1].kind != SubPortfolioKind::IndexFutures
    {
        return out;
    }
    let stock_sub = sps[0];
    let fut_sub = sps[1];
    let min_transfer = yuan_to_money_like(MIN_TRANSFER_YUAN, total_eq);
    let target_fut_eq = cny_mul_bps(total_eq, fut_target_share_bps);
    let min_fut_eq = cny_mul_bps(total_eq, fut_min_share_bps);
    let max_fut_eq = cny_mul_bps(total_eq, fut_max_share_bps);

    if !fut_sub.total_equity.is_none() && fut_sub.total_equity.raw() < min_fut_eq.raw() {
        out.fut_needs_cash = true;
        let need_raw = target_fut_eq.raw().saturating_sub(fut_sub.total_equity.raw());
        let stock_avail_raw = if stock_sub.available_cash.is_none() {
            0
        } else {
            ((i128::from(stock_sub.available_cash.raw()) * 85) / 100) as i64
        };
        let amt_raw = need_raw.min(stock_avail_raw).max(0);
        if amt_raw >= min_transfer.raw() {
            let amt = Money::from_raw(amt_raw, total_eq.currency, total_eq.scale);
            if ctx.transfer_cash(0, 1, amt).is_ok() {
                out.xfer_to_fut_yuan = amt.to_f64();
            }
        }
    } else if !fut_sub.total_equity.is_none() && fut_sub.total_equity.raw() > max_fut_eq.raw() {
        let excess_raw = fut_sub.total_equity.raw().saturating_sub(target_fut_eq.raw());
        let margin_used = if fut_sub.margin_used.is_none() {
            0
        } else {
            fut_sub.margin_used.raw()
        };
        let fut_avail = if fut_sub.available_cash.is_none() {
            0
        } else {
            fut_sub.available_cash.raw()
        };
        let min_free_cash = margin_used;
        let transferable_raw = excess_raw
            .min(fut_avail.saturating_sub(min_free_cash))
            .max(0);
        if transferable_raw >= min_transfer.raw() {
            let amt = Money::from_raw(transferable_raw, total_eq.currency, total_eq.scale);
            if ctx.transfer_cash(1, 0, amt).is_ok() {
                out.xfer_to_stock_yuan = amt.to_f64();
            }
        }
    }
    out
}
