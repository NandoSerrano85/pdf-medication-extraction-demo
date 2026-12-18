"""The two statistics the eval gate reports. Standard library only.

Taken from the owner's ``eval-gate`` harness (``evalgate.domain.stats``, MIT),
where each function is cross-checked against SciPy and statsmodels.

* Wilson score interval: Wilson (1927); recommended for small samples by
  Brown, Cai and DasGupta (2001).
* Exact McNemar test for two runs over the same cases: McNemar (1947);
  Dietterich (1998).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import NormalDist


@dataclass(frozen=True, slots=True)
class Proportion:
    """A rate with its sample size and Wilson interval. Report them together."""

    successes: int
    n: int
    low: float
    high: float

    @property
    def rate(self) -> float:
        return self.successes / self.n if self.n else 0.0


def wilson_interval(successes: int, n: int, confidence: float = 0.95) -> tuple[float, float]:
    """Wilson score interval for a share of ``n`` checks.

    Used instead of the textbook interval because that one is unreliable on a
    small hand-labeled set and collapses to zero width at 0% or 100%.
    """

    if n < 0 or not 0 <= successes <= max(n, 0):
        raise ValueError(f"need 0 <= successes <= n, got successes={successes}, n={n}")
    if not 0.0 < confidence < 1.0:
        raise ValueError(f"confidence must be in (0, 1), got {confidence}")
    if n == 0:
        return (0.0, 1.0)
    z = NormalDist().inv_cdf(0.5 + confidence / 2.0)
    p = successes / n
    denominator = 1.0 + z * z / n
    centre = (p + z * z / (2 * n)) / denominator
    margin = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominator
    low = 0.0 if successes == 0 else max(0.0, centre - margin)
    high = 1.0 if successes == n else min(1.0, centre + margin)
    return (low, high)


def proportion(successes: int, n: int, confidence: float = 0.95) -> Proportion:
    low, high = wilson_interval(successes, n, confidence)
    return Proportion(successes=successes, n=n, low=low, high=high)


def mcnemar_exact(b: int, c: int) -> float:
    """Two-sided exact McNemar p-value from the two counts of changed checks.

    ``b`` and ``c`` are the checks that exactly one of the two runs got right.
    If the runs were equally good, each such check is a fair coin flip. Returns
    1.0 when no check changed.
    """

    if b < 0 or c < 0:
        raise ValueError(f"counts must be non-negative, got b={b}, c={c}")
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (1 << n)
    return min(1.0, 2.0 * tail)
