"""What a rule returns, and how a pattern rule scores its matches.

Spec: a match starts at its pattern's base score; one that fails the rule's check is dropped, one that passes gains
CHECK_BONUS (a rule may set a fixed score for a passed check instead); a context word before it (all words of the
entry, in order, among the CONTEXT_WORDS words before the match) adds CONTEXT_BONUS; the score is capped at 1.0, and
`analyze` drops a hit under THRESHOLD.
"""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from aftertalk.api.contract import PiiType

CHECK_BONUS = 0.4
CONTEXT_BONUS = 0.35
CONTEXT_WORDS = 5
# Read back this far for the context words: enough for five long words, so the work per match is constant.
_CONTEXT_CHARS = 200
_WORD = re.compile(r"\w+")

Context = tuple[tuple[str, ...], ...]


@dataclass(frozen=True, slots=True)
class Hit:
    """Characters `start` (inclusive) to `end` (exclusive) of the text are personal data of `type`."""

    start: int
    end: int
    type: PiiType
    score: float


@dataclass(frozen=True, slots=True)
class Pattern:
    regex: re.Pattern[str]
    score: float


def pattern(regex: str, score: float) -> Pattern:
    """A pattern of a checked rule; case is ignored, as the cloud's pattern recognizers ignored it."""
    return Pattern(re.compile(regex, re.IGNORECASE), score)


def context_words(*entries: str) -> Context:
    """Context entries as lists of lower-case words; a word of the text matches an entry word it starts with."""
    return tuple(tuple(_WORD.findall(entry.casefold())) for entry in entries)


def has_context(text: str, start: int, context: Context) -> bool:
    """One of the entries stands, all its words in order, among the CONTEXT_WORDS words before `start`."""
    begin = max(0, start - _CONTEXT_CHARS)
    words = [word.casefold() for word in _WORD.findall(text, begin, start)]
    if begin > 0 and words:
        words = words[1:]  # the first may be cut
    words = words[-CONTEXT_WORDS:]
    for entry in context:
        for i in range(len(words) - len(entry) + 1):
            if all(words[i + k].startswith(part) for k, part in enumerate(entry)):
                return True
    return False


@dataclass(frozen=True, slots=True)
class PatternRule:
    """Matches of `patterns` that pass `check`, scored as the spec says."""

    type: PiiType
    patterns: Sequence[Pattern]
    check: Callable[[str], bool]
    context: Context = ()
    checked_score: float | None = None  # a passed check sets this score instead of adding CHECK_BONUS

    def find(self, text: str) -> list[Hit]:
        hits: list[Hit] = []
        for pat in self.patterns:
            for match in pat.regex.finditer(text):
                if match.start() == match.end() or not self.check(match.group()):
                    continue
                score = self.checked_score if self.checked_score is not None else pat.score + CHECK_BONUS
                hits.append(self.hit(text, match.start(), match.end(), score))
        return hits

    def hit(self, text: str, start: int, end: int, score: float) -> Hit:
        """A hit of this rule at `score`, raised by CONTEXT_BONUS when a context word stands before it."""
        if self.context and has_context(text, start, self.context):
            score += CONTEXT_BONUS
        return Hit(start, end, self.type, min(1.0, score))
