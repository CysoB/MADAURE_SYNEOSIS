"""Count distributions, forecasting models and proper scores (deterministic, no LLM).

Every model maps the history of block counts (oldest first; a block is the question's
horizon, e.g. 7 days) to a distribution of the next block's count. The engine keeps the model
with the best backtest Brier score, not the most sophisticated one."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

MAX_K = 2000


@dataclass(frozen=True)
class Pmf:
    probs: tuple[float, ...]

    def sf(self, k: int) -> float:
        """P(Y >= k)."""
        if k <= 0:
            return 1.0
        return max(0.0, min(1.0, 1.0 - sum(self.probs[:k])))

    @property
    def mean(self) -> float:
        return sum(k * p for k, p in enumerate(self.probs))

    def quantile(self, q: float) -> int:
        total = 0.0
        for k, p in enumerate(self.probs):
            total += p
            if total >= q:
                return k
        return len(self.probs) - 1


def _truncate(probs: list[float]) -> Pmf:
    total = sum(probs)
    return Pmf(tuple(p / total for p in probs))


def poisson(mean: float) -> Pmf:
    mean = max(mean, 1e-3)
    probs, p, k, total = [], math.exp(-mean), 0, 0.0
    while k < MAX_K and (k <= mean or total < 0.9995):
        probs.append(p)
        total += p
        k += 1
        p *= mean / k
    return _truncate(probs)


def negative_binomial(mean: float, size: float) -> Pmf:
    """NB with the given mean and dispersion `size` (variance = mean + mean²/size)."""
    mean, size = max(mean, 1e-3), max(size, 1e-3)
    ratio = mean / (size + mean)
    probs, p, k, total = [], math.exp(size * math.log(size / (size + mean))), 0, 0.0
    while k < MAX_K and (k <= mean or total < 0.9995):
        probs.append(p)
        total += p
        p *= (k + size) / (k + 1) * ratio
        k += 1
    return _truncate(probs)


def empirical(history: Sequence[int], weight: float = 0.97) -> Pmf:
    """Observed frequencies, mixed with a Poisson so that no count gets probability 0."""
    smooth = poisson(sum(history) / len(history))
    top = max(max(history) + 1, len(smooth.probs))
    probs = [(1 - weight) * (smooth.probs[k] if k < len(smooth.probs) else 0.0) for k in range(top)]
    for value in history:
        probs[value] += weight / len(history)
    return _truncate(probs)


# --- models --------------------------------------------------------------------------------

Model = Callable[[Sequence[int], float], Pmf]
RECENT = 8
CLIMATE = 104


def climatology(history: Sequence[int], season: float) -> Pmf:
    return empirical(history[-CLIMATE:])


def persistence(history: Sequence[int], season: float) -> Pmf:
    return poisson(history[-1] + 0.5)


def poisson_recent(history: Sequence[int], season: float) -> Pmf:
    recent = history[-RECENT:]
    return poisson(sum(recent) / len(recent) + 0.1)


def negbin_seasonal(history: Sequence[int], season: float) -> Pmf:
    recent = history[-RECENT:]
    mean = (sum(recent) / len(recent) + 0.1) * season
    window = history[-52:]
    m = sum(window) / len(window)
    var = sum((x - m) ** 2 for x in window) / max(len(window) - 1, 1)
    if var <= m * 1.05:
        return poisson(mean)
    return negative_binomial(mean, m * m / (var - m))


MODELS: dict[str, Model] = {
    "climatology": climatology,
    "persistence": persistence,
    "poisson": poisson_recent,
    "negbin_seasonal": negbin_seasonal,
}
REFERENCES = ("climatology", "persistence")


# --- scores --------------------------------------------------------------------------------


def brier(p: float, outcome: int) -> float:
    return (p - outcome) ** 2


def log_loss(p: float, outcome: int, eps: float = 1e-6) -> float:
    p = min(max(p, eps), 1 - eps)
    return -math.log(p) if outcome else -math.log(1 - p)


def crps(pmf: Pmf, observed: int) -> float:
    """Continuous ranked probability score of a count distribution (lower is better)."""
    total, cdf = 0.0, 0.0
    for k in range(max(len(pmf.probs), observed + 1)):
        cdf += pmf.probs[k] if k < len(pmf.probs) else 0.0
        total += (cdf - (1.0 if observed <= k else 0.0)) ** 2
    return total
