"""Mean and 95% confidence interval over seeds (Student t), without scipy."""
from __future__ import annotations

import math

# two-sided 95% critical values t(0.975, df)
_T975 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228,
         11: 2.201, 12: 2.179, 13: 2.160, 14: 2.145, 15: 2.131, 16: 2.120, 17: 2.110, 18: 2.101, 19: 2.093,
         20: 2.086, 21: 2.080, 22: 2.074, 23: 2.069, 24: 2.064, 25: 2.060, 26: 2.056, 27: 2.052, 28: 2.048,
         29: 2.045, 30: 2.042, 40: 2.021, 60: 2.000, 120: 1.980}
_Z975 = 1.960


def t975(df: int) -> float:
    """t quantile for a 95% two-sided interval; table values, linear in 1/df between 30, 40, 60, 120, inf."""
    if df < 1:
        raise ValueError("df must be >= 1")
    if df in _T975:
        return _T975[df]
    keys = [30, 40, 60, 120]
    for lo, hi in zip(keys, keys[1:]):
        if lo < df < hi:
            w = (1 / df - 1 / hi) / (1 / lo - 1 / hi)
            return _T975[hi] + w * (_T975[lo] - _T975[hi])
    w = (1 / df) / (1 / 120)        # df > 120: between 120 and infinity
    return _Z975 + w * (_T975[120] - _Z975)


def clean(values) -> list[float]:
    return [float(v) for v in values if v is not None and v != "" and not math.isnan(float(v))]


def mean_ci(values) -> tuple[float, float, int]:
    """(mean, half-width of the 95% CI, n) over the non-missing values. n < 2 -> half-width nan; n = 0 -> nan."""
    v = clean(values)
    n = len(v)
    if n == 0:
        return math.nan, math.nan, 0
    m = sum(v) / n
    if n < 2:
        return m, math.nan, n
    sd = math.sqrt(sum((x - m) ** 2 for x in v) / (n - 1))
    return m, t975(n - 1) * sd / math.sqrt(n), n


def fmt_ci(m: float, h: float, n: int, digits: int = 2) -> str:
    if n == 0 or math.isnan(m):
        return "-"
    if math.isnan(h):
        return f"{m:.{digits}f} (n={n})"
    return f"{m:.{digits}f} ± {h:.{digits}f}"
