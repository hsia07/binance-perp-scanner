"""Small stdlib-only stats helpers shared by the analysis modules. No
numpy dependency for these - keeps the calibration package trivially
testable and avoids float-precision surprises for simple aggregates.
"""

import statistics
from typing import List, Optional

MIN_SAMPLE_SIZE = 5  # chosen before any outcome data existed, documented once here


def safe_mean(values: List[float]) -> Optional[float]:
    values = [v for v in values if v is not None]
    return statistics.mean(values) if values else None


def safe_median(values: List[float]) -> Optional[float]:
    values = [v for v in values if v is not None]
    return statistics.median(values) if values else None


def win_rate(returns: List[float]) -> Optional[float]:
    returns = [r for r in returns if r is not None]
    if not returns:
        return None
    return sum(1 for r in returns if r > 0) / len(returns)


def sample_status(n: int) -> str:
    return "INSUFFICIENT_SAMPLE" if n < MIN_SAMPLE_SIZE else "OK"


def pearson_correlation(xs: List[float], ys: List[float]) -> Optional[float]:
    """Simple Pearson r over paired (x,y) where both are non-None. None if
    fewer than 2 valid pairs or zero variance in either series."""
    pairs = [(x, y) for x, y in zip(xs, ys) if x is not None and y is not None]
    if len(pairs) < 2:
        return None
    xs_v = [p[0] for p in pairs]
    ys_v = [p[1] for p in pairs]
    mean_x, mean_y = statistics.mean(xs_v), statistics.mean(ys_v)
    cov = sum((x - mean_x) * (y - mean_y) for x, y in pairs)
    var_x = sum((x - mean_x) ** 2 for x in xs_v)
    var_y = sum((y - mean_y) ** 2 for y in ys_v)
    if var_x == 0 or var_y == 0:
        return None
    return cov / (var_x ** 0.5 * var_y ** 0.5)
