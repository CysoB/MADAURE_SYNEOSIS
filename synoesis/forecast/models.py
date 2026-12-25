"""Count distributions, forecasting models and proper scores (deterministic, no LLM).

Every model maps the history of block counts (oldest first; a block is the question's
horizon, e.g. 7 days) to a distribution of the next block's count. The engine keeps the model
with the best backtest Brier score, not the most sophisticated one."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np
from scipy.special import gammaln

MAX_K = 2000
_K = np.arange(MAX_K, dtype=float)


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


def _from_logs(logs: np.ndarray, mean: float) -> Pmf:
    """Up to the count that leaves less than 0.05 % of the mass, and past the mean. Working
    with logarithms keeps a mean of several hundred from vanishing."""
    probs = np.exp(logs)
    enough = np.flatnonzero((np.cumsum(probs) >= 0.9995) & (_K >= math.floor(mean)))
    return _truncate(probs[: int(enough[0]) + 1 if len(enough) else MAX_K].tolist())


def poisson(mean: float) -> Pmf:
    mean = max(mean, 1e-3)
    return _from_logs(_K * math.log(mean) - mean - gammaln(_K + 1), mean)


def negative_binomial(mean: float, size: float) -> Pmf:
    """NB with the given mean and dispersion `size` (variance = mean + mean²/size)."""
    mean, size = max(mean, 1e-3), max(size, 1e-3)
    shape = gammaln(_K + size) - gammaln(size) - gammaln(_K + 1)
    logs = shape + size * math.log(size / (size + mean)) + _K * math.log(mean / (size + mean))
    return _from_logs(logs, mean)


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
    probs = np.zeros(max(len(pmf.probs), observed + 1))
    probs[: len(pmf.probs)] = pmf.probs
    reached = np.arange(len(probs)) >= observed
    return float(((np.cumsum(probs) - reached) ** 2).sum())
