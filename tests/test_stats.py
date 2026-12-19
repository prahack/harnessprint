import math

from harnessprint.stats import interval, newcombe, welch_difference, wilson


def test_wilson_matches_published_value() -> None:
    low, high = wilson(8, 10)
    assert (round(low, 4), round(high, 4)) == (0.4902, 0.9433)


def test_newcombe_matches_published_example() -> None:
    # Newcombe 1998, method 10: 56/70 vs 48/80 gives (0.0524, 0.3339) for p1 - p2.
    d, low, high = newcombe(48, 80, 56, 70)
    assert (round(d, 4), round(low, 4), round(high, 4)) == (0.2, 0.0524, 0.3339)


def test_welch_matches_hand_calculation() -> None:
    # Means 3 and 6, variances 2.5 and 10, so se = sqrt(2.5/5 + 10/5) = 1.5811.
    d, low, high = welch_difference([1, 2, 3, 4, 5], [2, 4, 6, 8, 10])
    assert (d, round(low, 3), round(high, 3)) == (3, -0.099, 6.099)


def test_ratio_interval_back_transforms_a_log_difference() -> None:
    assert interval(math.log(0.5), math.log(0.25), math.log(1.0), "ratio") == "×0.50 (×0.25 to ×1.00)"
