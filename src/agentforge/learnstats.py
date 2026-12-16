"""Small, deterministic statistics shared by the M4 adaptive modules (standard library only).

- `wilson(successes, n)`: the 95% Wilson score interval for a success rate. It is honest for small samples: with 3
  successes in 3 runs the lower bound is 0.44, not 1.0.
- `Tally`: success/failure counts from experience outcomes. Outcomes that are not evidence either way (unverified,
  cancelled, blocked, successful_execution) are counted as `ignored`, never as success.
- `better(a, b)`: a is better than b only when a's lower bound is above b's point estimate and both have at least
  `min_samples` decided outcomes. Anything weaker is "insufficient evidence".
"""

from __future__ import annotations

import math
import statistics
import time
from dataclasses import dataclass, field

from .outcome import LEARNING_SIGNAL

Z95 = 1.96
DEFAULT_MIN_SAMPLES = 5
RECENT_DAYS = 30


def wilson(successes: int, n: int, z: float = Z95) -> tuple[float, float]:
    if n <= 0:
        return (0.0, 1.0)
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


@dataclass
class Tally:
    successes: int = 0
    failures: int = 0
    ignored: int = 0
    recent_successes: int = 0
    recent_n: int = 0
    durations: list = field(default_factory=list)
    context_chars: list = field(default_factory=list)
    ids: list = field(default_factory=list)

    @property
    def n(self) -> int:
        return self.successes + self.failures

    def add(self, exp, now: float | None = None) -> None:
        sig = LEARNING_SIGNAL.get(exp.outcome or "unverified")
        if sig is None:
            self.ignored += 1
            return
        self.ids.append(exp.id)
        recent = (now or time.time()) - (exp.created or 0) <= RECENT_DAYS * 86400
        if sig:
            self.successes += 1
            self.recent_successes += int(recent)
            if exp.duration_s is not None:
                self.durations.append(exp.duration_s)
            if exp.context_chars is not None:
                self.context_chars.append(exp.context_chars)
        else:
            self.failures += 1
        self.recent_n += int(recent)

    def to_dict(self, min_samples: int = DEFAULT_MIN_SAMPLES) -> dict:
        lo, hi = wilson(self.successes, self.n)
        return {
            "decided": self.n,
            "successes": self.successes,
            "failures": self.failures,
            "not_evidence": self.ignored,
            "success_rate": round(self.successes / self.n, 3) if self.n else None,
            "interval95": [round(lo, 3), round(hi, 3)],
            "recent_rate": round(self.recent_successes / self.recent_n, 3) if self.recent_n else None,
            "median_duration_s": round(statistics.median(self.durations), 3) if self.durations else None,
            "median_context_chars": int(statistics.median(self.context_chars)) if self.context_chars else None,
            "sufficient": self.n >= min_samples,
        }


def better(a: Tally, b: Tally, min_samples: int = DEFAULT_MIN_SAMPLES) -> bool:
    if a.n < min_samples or b.n < min_samples:
        return False
    return wilson(a.successes, a.n)[0] > b.successes / b.n
