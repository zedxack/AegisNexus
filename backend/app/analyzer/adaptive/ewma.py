"""Exponentially weighted mean/variance (pure).

West/Finch incremental form: with d = x - mean, incr = alpha*d
    mean' = mean + incr
    var'  = (1 - alpha) * (var + d * incr)
The effective alpha is max(alpha, 1/(n+1)) while n is small, so the first samples form a plain
running average instead of being dominated by the very first value.
"""

from dataclasses import dataclass
from math import sqrt
from typing import Any


@dataclass(slots=True)
class Ewma:
    mean: float = 0.0
    var: float = 0.0
    n: int = 0

    def update(self, x: float, alpha: float) -> None:
        if self.n == 0:
            self.mean, self.var, self.n = x, 0.0, 1
            return
        a = max(alpha, 1.0 / (self.n + 1))
        d = x - self.mean
        incr = a * d
        self.mean += incr
        self.var = (1.0 - a) * (self.var + d * incr)
        self.n += 1

    @property
    def std(self) -> float:
        return sqrt(max(self.var, 0.0))

    def to_json(self) -> dict[str, Any]:
        return {"mean": self.mean, "var": self.var, "n": self.n}

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> "Ewma":
        return cls(float(d["mean"]), float(d["var"]), int(d["n"]))
