use qsuite_strategy_sdk::*;
use std::collections::{BTreeMap, BTreeSet};

pub const IDX_CSI300: &str = "000300.SH";
pub const IDX_CSI500: &str = "000905.SH";

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum ConstituentBucket {
    Csi300,
    Csi500,
    OtherSmall,
}

/// 严格 Point-in-Time（<= T-1）互斥三桶快照：300 ∩ 500 = ∅，交集防御优先归属 300 桶。
#[derive(Clone, Debug, Default)]
pub struct BucketSnapshot {
    pub csi300: BTreeSet<Symbol>,
    pub csi500: BTreeSet<Symbol>,
}

impl BucketSnapshot {
    pub fn from_slices(csi300_syms: &[Symbol], csi500_syms: &[Symbol]) -> Self {
        let mut csi300 = BTreeSet::new();
        for &s in csi300_syms {
            csi300.insert(s);
        }
        let mut csi500 = BTreeSet::new();
        for &s in csi500_syms {
            if !csi300.contains(&s) {
                csi500.insert(s);
            }
        }
        Self { csi300, csi500 }
    }

    pub fn from_ctx(ctx: &BarOpenContext<'_>) -> Self {
        let s300 = ctx.index_constituents(Symbol::from_str(IDX_CSI300));
        let s500 = ctx.index_constituents(Symbol::from_str(IDX_CSI500));
        Self::from_slices(s300, s500)
    }

    pub fn classify(&self, sym: Symbol) -> ConstituentBucket {
        if self.csi300.contains(&sym) {
            ConstituentBucket::Csi300
        } else if self.csi500.contains(&sym) {
            ConstituentBucket::Csi500
        } else {
            ConstituentBucket::OtherSmall
        }
    }

    pub fn is_core_300_500(&self, sym: Symbol) -> bool {
        self.csi300.contains(&sym) || self.csi500.contains(&sym)
    }

    pub fn partition_weights(
        &self,
        weights: &BTreeMap<Symbol, i32>,
    ) -> (
        BTreeMap<Symbol, i32>,
        BTreeMap<Symbol, i32>,
        BTreeMap<Symbol, i32>,
    ) {
        let mut w300 = BTreeMap::new();
        let mut w500 = BTreeMap::new();
        let mut wother = BTreeMap::new();
        for (&sym, &w) in weights {
            if w <= 0 {
                continue;
            }
            match self.classify(sym) {
                ConstituentBucket::Csi300 => {
                    w300.insert(sym, w);
                }
                ConstituentBucket::Csi500 => {
                    w500.insert(sym, w);
                }
                ConstituentBucket::OtherSmall => {
                    wother.insert(sym, w);
                }
            }
        }
        (w300, w500, wother)
    }

    /// 返回归一化三桶权重占比 `[w_300, w_500, w_other]`，和为 1.0（空篮子返回 `[0, 0, 0]`）。
    pub fn bucket_weight_shares(&self, weights: &BTreeMap<Symbol, i32>) -> [f64; 3] {
        let mut sums = [0.0_f64; 3];
        for (&sym, &w) in weights {
            if w <= 0 {
                continue;
            }
            let wf = f64::from(w);
            match self.classify(sym) {
                ConstituentBucket::Csi300 => sums[0] += wf,
                ConstituentBucket::Csi500 => sums[1] += wf,
                ConstituentBucket::OtherSmall => sums[2] += wf,
            }
        }
        let tot = sums[0] + sums[1] + sums[2];
        if tot <= 0.0 {
            [0.0, 0.0, 0.0]
        } else {
            [sums[0] / tot, sums[1] / tot, sums[2] / tot]
        }
    }
}
