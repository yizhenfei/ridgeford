# QSuite

Active studies: Study 24 (`ridgeford_abs_v2`, `all-stock`), parallel Study 26 (`ridgeford_abs_v2_csi800`, `000906.SH`), and Study 27 (`ridgeford_abs_v2_csi1000`, `000852.SH`). Study 22 (`ridgeford_csi300_air_v1`) is archived read-only.

Keep factors in `factors/` and strategies in `strategies/`. Markets supported: `cn_a` (cross-sectional) and `crypto` (time-series CTA). Run `qsuite capabilities --json` (or `qsuite capabilities --market crypto --json`) before research. Keep OOS data out of parameter selection. Avoid proxy hedging built on fragile historical correlations; enforce native constituent-matched hedging with 0% hedge on non-index stocks (or restrict selection to hedgeable index pools) per `docs/proxy-hedging-research-conclusion.md` and `docs/research-discipline.md` §8.
