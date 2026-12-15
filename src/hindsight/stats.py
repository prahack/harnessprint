"""Interval estimates: Wilson for a rate, Newcombe for a difference of rates, CUPED for a difference of means."""

import statistics

MIN_GROUP = 20
Z_95 = statistics.NormalDist().inv_cdf(0.975)


def wilson(k: int, n: int) -> tuple[float, float]:
    """Wilson score 95% interval for k successes in n trials."""
    p = k / n
    centre = (p + Z_95**2 / (2 * n)) / (1 + Z_95**2 / n)
    half = Z_95 * ((p * (1 - p) / n + Z_95**2 / (4 * n * n)) ** 0.5) / (1 + Z_95**2 / n)
    return max(0.0, centre - half), min(1.0, centre + half)


def newcombe(k1: int, n1: int, k2: int, n2: int) -> tuple[float, float, float]:
    """p2 - p1 with Newcombe's hybrid score 95% interval (1998, method 10)."""
    p1, p2 = k1 / n1, k2 / n2
    l1, u1 = wilson(k1, n1)
    l2, u2 = wilson(k2, n2)
    d = p2 - p1
    return d, d - ((p2 - l2) ** 2 + (u1 - p1) ** 2) ** 0.5, d + ((u2 - p2) ** 2 + (p1 - l1) ** 2) ** 0.5


def cuped_difference(y1: list[float], x1: list[float], y2: list[float], x2: list[float]) -> tuple[float, float, float]:
    """mean(y2) - mean(y1) after CUPED adjustment by covariate x, with a Welch normal 95% interval."""
    xs, ys = x1 + x2, y1 + y2
    var_x = statistics.variance(xs)
    theta = statistics.covariance(xs, ys) / var_x if var_x > 0 else 0.0
    x_mean = statistics.fmean(xs)
    adj1 = [y - theta * (x - x_mean) for y, x in zip(y1, x1, strict=True)]
    adj2 = [y - theta * (x - x_mean) for y, x in zip(y2, x2, strict=True)]
    d = statistics.fmean(adj2) - statistics.fmean(adj1)
    se = (statistics.variance(adj1) / len(adj1) + statistics.variance(adj2) / len(adj2)) ** 0.5
    return d, d - Z_95 * se, d + Z_95 * se


def median_iqr(values: list[float]) -> str:
    if not values:
        return "n/a"
    if len(values) == 1:
        return f"{values[0]:.1f}"
    q1, q2, q3 = statistics.quantiles(values, n=4, method="inclusive")
    return f"{q2:.1f} ({q1:.1f}–{q3:.1f})"


def rate(k: int, n: int) -> str:
    if n == 0:
        return "n/a"
    low, high = wilson(k, n)
    return f"{k}/{n} ({low:.0%}–{high:.0%})"


def interval(d: float, low: float, high: float, unit: str) -> str:
    if unit == "pp":
        return f"{d * 100:+.1f} pp ({low * 100:+.1f} to {high * 100:+.1f})"
    return f"{d:+.2f} ({low:+.2f} to {high:+.2f})"
