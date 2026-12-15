import statistics

from hindsight.stats import cuped_difference, newcombe, wilson


def test_wilson_matches_published_value() -> None:
    low, high = wilson(8, 10)
    assert (round(low, 4), round(high, 4)) == (0.4902, 0.9433)


def test_newcombe_matches_published_example() -> None:
    # Newcombe 1998, method 10: 56/70 vs 48/80 gives (0.0524, 0.3339) for p1 - p2.
    d, low, high = newcombe(48, 80, 56, 70)
    assert (round(d, 4), round(low, 4), round(high, 4)) == (0.2, 0.0524, 0.3339)


def test_cuped_narrows_the_interval_when_the_covariate_predicts_the_outcome() -> None:
    x1, x2 = [float(i) for i in range(30)], [float(i) for i in range(30)]
    y1 = [2 * x for x in x1]
    y2 = [2 * x + 1 for x in x2]
    d, low, high = cuped_difference(y1, x1, y2, x2)
    plain = 1.96 * (statistics.variance(y1) / 30 + statistics.variance(y2) / 30) ** 0.5
    assert round(d, 6) == 1.0
    assert high - low < plain / 100
