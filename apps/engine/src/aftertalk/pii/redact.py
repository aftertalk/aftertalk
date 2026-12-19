"""The `redact` step: personal data as word ranges with numbered tokens, and the redacted text of each turn (item 72).

The pattern rules and the name detector run on each turn's text, the turn's words joined with single spaces. A span that
covers any part of a word covers the whole word. The rules also run on each pair of neighbouring turns joined, so a
question in one turn is context for the answer in the next ("Jaki numer telefonu?" / "030 1234567"), and a number split
across two turns is found in both. Spans of one type that overlap or touch are merged; where spans of different types
overlap, they become one range of the type with the higher score (a rule wins a tie), so no word of either stays
visible and ranges never overlap.
Tokens are numbered per type in order of first appearance in the call; the same text (lower-cased, letters and digits
only) of one type gets the same number, so one person keeps one token.
"""

import json
from bisect import bisect_right
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import cache
from importlib import resources

from aftertalk.api.contract import PiiRange, PiiType
from aftertalk.pii.spans import Span

Find = Callable[[str], list[Span]]


@dataclass(frozen=True, slots=True)
class Redaction:
    pii_ranges: list[PiiRange]  # word indexes count from the first word of the first turn
    turns: list[list[str]]  # each turn's words, each range replaced by its token as one word
    texts: list[str]  # the same, joined with spaces: what the analysis steps see


@dataclass(slots=True)
class _Range:
    first: int  # word index within the turn
    last: int
    type: PiiType
    score: float
    rule: bool


@cache
def _labels() -> dict[str, dict[str, str]]:
    return json.loads(resources.files("aftertalk.pii").joinpath("tokens.json").read_text(encoding="utf-8"))


def token_label(pii_type: PiiType, language: str) -> str:
    """The label a token of this type shows: Polish labels for Polish calls, the type name for every other language."""
    labels = _labels()
    return labels["pl" if language.lower().startswith("pl") else "en"][pii_type]


def _key(words: Sequence[str]) -> str:
    return "".join(ch for word in words for ch in word.lower() if ch.isalnum())


def _word_ranges(words: Sequence[str], spans: list[Span]) -> list[_Range]:
    """Each span as the range of words it touches. Offsets are into the words joined with single spaces."""
    starts: list[int] = []
    position = 0
    for word in words:
        starts.append(position)
        position += len(word) + 1
    found: list[_Range] = []
    for span in spans:
        first = bisect_right(starts, span.start) - 1  # the word the span starts in, or the space after it
        if first >= 0 and span.start >= starts[first] + len(words[first]):
            first += 1  # the span starts on the space after that word
        last = bisect_right(starts, span.end - 1) - 1  # the word holding the span's last character
        first = max(first, 0)
        if first <= last < len(words):
            found.append(_Range(first, last, span.type, span.score, span.source == "rule"))
    return found


def _merge_same_type(ranges: list[_Range]) -> list[_Range]:
    merged: list[_Range] = []
    for r in sorted(ranges, key=lambda r: (r.type, r.first, r.last)):
        last = merged[-1] if merged else None
        if last is not None and last.type == r.type and r.first <= last.last + 1:
            last.last = max(last.last, r.last)
            last.score = max(last.score, r.score)
            last.rule = last.rule or r.rule
        else:
            merged.append(_Range(r.first, r.last, r.type, r.score, r.rule))
    return merged


def _resolve(ranges: list[_Range]) -> list[_Range]:
    """Overlapping ranges become one range covering all their words, typed by the highest score (a rule wins a tie)."""

    # The ranges that overlap one another, directly or through others, form one run of words with no gap: sweep them
    # in word order and keep, per run, the type of its best range.
    def rank(r: _Range) -> tuple[float, bool, int, int]:
        return (-r.score, not r.rule, r.first, -(r.last - r.first))

    kept: list[_Range] = []
    best: _Range | None = None
    for r in sorted(ranges, key=lambda r: (r.first, r.last)):
        current = kept[-1] if kept else None
        if current is not None and best is not None and r.first <= current.last:
            current.last = max(current.last, r.last)
            if rank(r) < rank(best):
                best = r
                current.type, current.score, current.rule = r.type, r.score, r.rule
            continue
        best = r
        kept.append(_Range(r.first, r.last, r.type, r.score, r.rule))
    return kept


def _spans_per_turn(texts: list[str], find_rules: Find, find_names: Find) -> list[list[Span]]:
    """Every turn's spans, plus the rule spans found on each pair of neighbouring turns joined with a space."""
    spans = [find_rules(text) + find_names(text) if text else [] for text in texts]
    for i in range(1, len(texts)):
        before, after = texts[i - 1], texts[i]
        if not before or not after:
            continue
        joint = len(before) + 1  # where `after` starts in the joined text
        for span in find_rules(f"{before} {after}"):
            if span.end <= joint:
                continue  # wholly in the earlier turn: found there already
            if span.start < len(before):
                spans[i - 1].append(Span(span.start, len(before), span.type, span.score, span.source))
            start = max(span.start - joint, 0)
            if span.end - joint > start:
                spans[i].append(Span(start, span.end - joint, span.type, span.score, span.source))
    return spans


def redact(
    turns: Sequence[Sequence[str]],
    language: str,
    *,
    find_rules: Find | None = None,
    find_names: Find | None = None,
) -> Redaction:
    """Find and number the personal data in the turns. `language` picks the token labels only, never the rules."""
    if find_rules is None:
        from aftertalk.pii.rules import analyze as find_rules
    if find_names is None:
        from aftertalk.pii.names import detect as find_names

    words_per_turn = [list(words) for words in turns]
    texts = [" ".join(words) for words in words_per_turn]
    spans = _spans_per_turn(texts, find_rules, find_names)

    numbers: dict[tuple[PiiType, str], int] = {}
    counts: dict[PiiType, int] = {}
    pii_ranges: list[PiiRange] = []
    redacted: list[list[str]] = []
    base = 0
    for words, found in zip(words_per_turn, spans, strict=True):
        ranges = _resolve(_merge_same_type(_word_ranges(words, found)))
        out: list[str] = []
        cursor = 0
        for r in ranges:
            key = (r.type, _key(words[r.first : r.last + 1]))
            if key not in numbers:
                counts[r.type] = counts.get(r.type, 0) + 1
                numbers[key] = counts[r.type]
            token = f"[{token_label(r.type, language)}_{numbers[key]}]"
            pii_ranges.append(PiiRange(start_word=base + r.first, end_word=base + r.last, type=r.type, token=token))
            out.extend(words[cursor : r.first])
            out.append(token)
            cursor = r.last + 1
        out.extend(words[cursor:])
        redacted.append(out)
        base += len(words)
    return Redaction(pii_ranges=pii_ranges, turns=redacted, texts=[" ".join(t) for t in redacted])
