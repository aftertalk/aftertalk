"""A span of personal data found in a turn's text: what the rules and the name detector return, and `redact` merges."""

from dataclasses import dataclass
from typing import Literal

from aftertalk.api.contract import PiiType

SpanSource = Literal["rule", "name"]

# Rule matches under this score are dropped (spec: the `redact` step). The name detector uses the same threshold.
THRESHOLD = 0.5


@dataclass(frozen=True, slots=True)
class Span:
    """Characters `start` (inclusive) to `end` (exclusive) of the text are personal data of `type`."""

    start: int
    end: int
    type: PiiType
    score: float
    source: SpanSource

    def __post_init__(self) -> None:
        if not 0 <= self.start < self.end:
            raise ValueError("a span needs 0 <= start < end")
        if not 0.0 <= self.score <= 1.0:
            raise ValueError("a span score is between 0 and 1")
