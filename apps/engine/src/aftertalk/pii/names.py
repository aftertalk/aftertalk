"""The name detector: people's names and places, found by GLiNER on CPU (item 71, #9).

It runs in every call language: a Polish name in an English call is still a name. A match is kept when it holds a
capitalised word that is not a pronoun, role noun or preposition: on the sample calls the model also returned ordinary
words ("domu", "surveyor", "mąż", "I"), some at high scores. In a turn with no capital letter at all, written by a
transcriber that does not capitalise, a lower-case match is kept when the model is sure of it. Organisations and dates are not asked for: the model returned products and relative dates
("panele", "jutro"), which would hide what the analysis needs, and they are not personal data; dates of birth are found
by the pattern rules. The model is loaded once per
process. In the engine image it is downloaded at build time and read offline; elsewhere the first call downloads it to
the Hugging Face cache. Needs the `pii` extra.
"""

import re
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from aftertalk.api.contract import PiiType
from aftertalk.pii.spans import THRESHOLD, Span

if TYPE_CHECKING:
    from gliner import GLiNER

MODEL_ID = "urchade/gliner_multi_pii-v1"
MODEL_REVISION = "1fcf13e85f4eef5394e1fcd406cf2ca9ea82351d"  # 2024-04-20, the revision the spike measured
# GLiNER loads its backbone's tokenizer by name, without a revision. The engine image build fails unless the download
# is this revision (unchanged since 2023-04-06).
TOKENIZER_ID = "microsoft/mdeberta-v3-base"
TOKENIZER_REVISION = "a0484667b22365f84929a935b5e50a51f71f159d"

LABELS: dict[str, PiiType] = {"person": "PERSON", "location": "LOCATION"}

# Words the model returns as a person that are not names: pronouns and role nouns at the start of a sentence, where
# they are capitalised. A span made only of these is dropped. Lower-case, apostrophe forms included.
NOT_NAMES = frozenset(
    """
    i i'm i've i'd i'll me my we you he she they someone somebody nobody customer client agent advisor adviser
    consultant technician neighbour neighbor driver mr mrs ms miss sir madam
    ja ty on ona ono my wy oni one mnie ktoś nikt klient klientka doradca doradczyni konsultant konsultantka technik
    sąsiad sąsiadka sprawca kierowca pan pani panie panu państwo
    ich du er sie es wir ihr jemand niemand kunde kundin berater beraterin techniker nachbar herr frau
    я ти він вона воно ми ви вони хтось ніхто клієнт клієнтка консультант технік сусід водій пан пані
    u w na do z nas at in on the your our home
    """.split()
)

# In a turn without capitals, a lower-case match is kept at or above this score ("jan kowalski" scores 0.98).
LOWER_CASE_SCORE = 0.85

# Each chunk after the first is read with this many words of the one before, so a name cut at a chunk end is seen whole.
OVERLAP_WORDS = 12

# The model reads at most 384 tokens. A chunk of this many words stays under it for Polish, German and Ukrainian text,
# whose words split into more sub-word tokens than English ones.
CHUNK_WORDS = 120

_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+")
_WORD = re.compile(r"\S+")

_lock = threading.Lock()
_model: "GLiNER | None" = None

Predict = Callable[[str], list[dict[str, Any]]]


def _load() -> "GLiNER":
    global _model
    with _lock:
        if _model is None:
            from gliner import GLiNER  # the `pii` extra; imported here so the CLI starts without torch

            _model = GLiNER.from_pretrained(MODEL_ID, revision=MODEL_REVISION)
            _model.eval()
        return _model


def _predict(text: str) -> list[dict[str, Any]]:
    model = _load()
    return model.predict_entities(text, list(LABELS), threshold=THRESHOLD)


def chunks(text: str) -> list[tuple[int, str]]:
    """The text cut into pieces of at most CHUNK_WORDS words, on sentence ends where it can be, with their offsets.

    A sentence longer than CHUNK_WORDS is cut between words. Joining the pieces at their offsets gives back the text.
    """
    pieces: list[tuple[int, str]] = []
    start = 0
    count = 0
    position = 0
    sentence_starts = [0] + [m.end() for m in _SENTENCE_END.finditer(text)]
    for i, sentence_start in enumerate(sentence_starts):
        sentence_end = sentence_starts[i + 1] if i + 1 < len(sentence_starts) else len(text)
        words = list(_WORD.finditer(text, sentence_start, sentence_end))
        if count and count + len(words) > CHUNK_WORDS:
            pieces.append((start, text[start:sentence_start]))
            start, count = sentence_start, 0
        for word in words:
            if count == CHUNK_WORDS:
                pieces.append((start, text[start : word.start()]))
                start, count = word.start(), 0
            count += 1
        position = sentence_end
    if start < position or not pieces:
        pieces.append((start, text[start:position]))
    return pieces


def _named(span_text: str, score: float, lower_cased: bool) -> bool:
    """Whether the span holds a word not in NOT_NAMES that is capitalised, or, in lower-cased text, a sure match."""
    for word in span_text.split():
        bare = word.strip(".,!?;:\"'()")
        if not bare or bare.lower().replace("’", "'") in NOT_NAMES:
            continue
        if bare[:1].isupper() or (lower_cased and score >= LOWER_CASE_SCORE):
            return True
    return False


def _window_start(text: str, offset: int) -> int:
    """Where to start reading the chunk at `offset`: OVERLAP_WORDS words earlier, or the start of the text."""
    words = list(_WORD.finditer(text, 0, offset))
    return words[-OVERLAP_WORDS].start() if len(words) >= OVERLAP_WORDS else 0


def detect(text: str, predict: Predict | None = None) -> list[Span]:
    """Names and the other labels in the text, as spans at or above the threshold, with character offsets."""
    if not text.strip():
        return []
    run = predict or _predict
    spans: list[Span] = []
    lower_cased = not any(ch.isupper() for ch in text)
    seen: set[tuple[int, int, str]] = set()
    for chunk_offset, chunk in chunks(text):
        if not chunk.strip():
            continue
        offset = _window_start(text, chunk_offset) if chunk_offset else 0
        piece = text[offset : chunk_offset + len(chunk)]
        for entity in run(piece):
            kind = LABELS.get(str(entity.get("label", "")).lower())
            score = float(entity.get("score", 0.0))
            start, end = int(entity["start"]), int(entity["end"])
            if kind is None or score < THRESHOLD or not 0 <= start < end <= len(piece):
                continue
            # Role nouns and forms of address ("technik", "pani") come back as people. The spike dropped person spans
            # without a capitalised word: false positives 45 -> 10 with name recall unchanged (7/7).
            if not _named(piece[start:end], score, lower_cased) or (offset + start, offset + end, kind) in seen:
                continue
            seen.add((offset + start, offset + end, kind))
            spans.append(Span(offset + start, offset + end, kind, min(score, 1.0), "name"))
    return spans
