use qsuite_strategy_sdk::*;
use std::collections::{BTreeMap, BTreeSet};

pub const IDX_SSE50: &str = "000016.SH";
pub const IDX_CSI300: &str = "000300.SH";
pub const IDX_CSI500: &str = "000905.SH";
pub const IDX_CSI1000: &str = "000852.SH";

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum ConstituentBucket {
    Sse50,
    Csi300Ex50,
    Csi500,
    Csi1000,
    Other,
}

/// 分池对口打分路由池（严格互斥）：
/// - `Pool800 = s300 ∪ s500`（含 `Sse50 / Csi300Ex50 / Csi500`）；
/// - `Pool1000 = s1000 \ Pool800`；
/// - `PoolSat = Outside_1800`。
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum RoutingPool {
    Pool800,
    Pool1000,
    PoolSat,
}

/// 严格 Point-in-Time（<= T-1）互斥五桶快照：
/// B_50 / B_300_ex50 / B_500 / B_1000 / B_other 两两互不相交（交集按大盘优先防御去重）。
#[derive(Clone, Debug, Default)]
pub struct BucketSnapshot {
    pub sse50: BTreeSet<Symbol>,
    pub csi300_ex50: BTreeSet<Symbol>,
    pub csi500: BTreeSet<Symbol>,
    pub csi1000: BTreeSet<Symbol>,
}

impl BucketSnapshot {
    pub fn from_slices(
        sse50_syms: &[Symbol],
        csi300_syms: &[Symbol],
        csi500_syms: &[Symbol],
        csi1000_syms: &[Symbol],
    ) -> Self {
        let mut sse50 = BTreeSet::new();
        for &s in sse50_syms {
            sse50.insert(s);
        }
        let mut csi300_ex50 = BTreeSet::new();
        for &s in csi300_syms {
            if !sse50.contains(&s) {
                csi300_ex50.insert(s);
            }
        }
        let mut csi500 = BTreeSet::new();
        for &s in csi500_syms {
            if !sse50.contains(&s) && !csi300_ex50.contains(&s) {
                csi500.insert(s);
            }
        }
        let mut csi1000 = BTreeSet::new();
        for &s in csi1000_syms {
            if !sse50.contains(&s) && !csi300_ex50.contains(&s) && !csi500.contains(&s) {
                csi1000.insert(s);
            }
        }
        Self {
            sse50,
            csi300_ex50,
            csi500,
            csi1000,
        }
    }

    pub fn from_ctx(ctx: &BarOpenContext<'_>) -> Self {
        let s50 = ctx.index_constituents(Symbol::from_str(IDX_SSE50));
        let s300 = ctx.index_constituents(Symbol::from_str(IDX_CSI300));
        let s500 = ctx.index_constituents(Symbol::from_str(IDX_CSI500));
        let s1000 = ctx.index_constituents(Symbol::from_str(IDX_CSI1000));
        Self::from_slices(s50, s300, s500, s1000)
    }

    pub fn classify(&self, sym: Symbol) -> ConstituentBucket {
        if self.sse50.contains(&sym) {
            ConstituentBucket::Sse50
        } else if self.csi300_ex50.contains(&sym) {
            ConstituentBucket::Csi300Ex50
        } else if self.csi500.contains(&sym) {
            ConstituentBucket::Csi500
        } else if self.csi1000.contains(&sym) {
            ConstituentBucket::Csi1000
        } else {
            ConstituentBucket::Other
        }
    }

    pub fn routing_pool(&self, sym: Symbol) -> RoutingPool {
        match self.classify(sym) {
            ConstituentBucket::Sse50
            | ConstituentBucket::Csi300Ex50
            | ConstituentBucket::Csi500 => RoutingPool::Pool800,
            ConstituentBucket::Csi1000 => RoutingPool::Pool1000,
            ConstituentBucket::Other => RoutingPool::PoolSat,
        }
    }

    pub fn is_csi300_union(&self, sym: Symbol) -> bool {
        self.sse50.contains(&sym) || self.csi300_ex50.contains(&sym)
    }

    pub fn is_core(&self, sym: Symbol, csi1000_is_core: bool) -> bool {
        match self.classify(sym) {
            ConstituentBucket::Sse50
            | ConstituentBucket::Csi300Ex50
            | ConstituentBucket::Csi500 => true,
            ConstituentBucket::Csi1000 => csi1000_is_core,
            ConstituentBucket::Other => false,
        }
    }

    pub fn is_satellite(&self, sym: Symbol, csi1000_is_core: bool) -> bool {
        !self.is_core(sym, csi1000_is_core)
    }

    /// 按 `[B_50, B_300_ex50, B_500, B_1000, B_other]` 严格互斥切分权重表。
    pub fn partition_5_weights(&self, weights: &BTreeMap<Symbol, i32>) -> [BTreeMap<Symbol, i32>; 5] {
        let mut out: [BTreeMap<Symbol, i32>; 5] = Default::default();
        for (&sym, &w) in weights {
            if w <= 0 {
                continue;
            }
            let idx = match self.classify(sym) {
                ConstituentBucket::Sse50 => 0,
                ConstituentBucket::Csi300Ex50 => 1,
                ConstituentBucket::Csi500 => 2,
                ConstituentBucket::Csi1000 => 3,
                ConstituentBucket::Other => 4,
            };
            out[idx].insert(sym, w);
        }
        out
    }

    /// 返回归一化五桶权重占比 `[w_50, w_300_ex50, w_500, w_1000, w_other]`，和为 1.0。
    pub fn bucket_weight_shares_5(&self, weights: &BTreeMap<Symbol, i32>) -> [f64; 5] {
        let mut sums = [0.0_f64; 5];
        for (&sym, &w) in weights {
            if w <= 0 {
                continue;
            }
            let wf = f64::from(w);
            let idx = match self.classify(sym) {
                ConstituentBucket::Sse50 => 0,
                ConstituentBucket::Csi300Ex50 => 1,
                ConstituentBucket::Csi500 => 2,
                ConstituentBucket::Csi1000 => 3,
                ConstituentBucket::Other => 4,
            };
            sums[idx] += wf;
        }
        let tot: f64 = sums.iter().sum();
        if tot <= 0.0 {
            [0.0; 5]
        } else {
            [
                sums[0] / tot,
                sums[1] / tot,
                sums[2] / tot,
                sums[3] / tot,
                sums[4] / tot,
            ]
        }
    }

    /// 兼容三桶占比 `[w_50 + w_300_ex50, w_500, w_1000 + w_other]`。
    pub fn bucket_weight_shares_3(&self, weights: &BTreeMap<Symbol, i32>) -> [f64; 3] {
        let s5 = self.bucket_weight_shares_5(weights);
        [s5[0] + s5[1], s5[2], s5[3] + s5[4]]
    }
}
