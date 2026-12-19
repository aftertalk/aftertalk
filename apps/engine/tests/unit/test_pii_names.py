"""The name detector (item 71): chunking long turns and mapping model output, with a fake model."""

import pytest

from aftertalk.pii import names


def test_chunks_join_back_to_the_text() -> None:
    text = " ".join(f"word{i}." if i % 7 == 6 else f"word{i}" for i in range(500))
    pieces = names.chunks(text)
    assert "".join(piece for _, piece in pieces) == text
    for offset, piece in pieces:
        assert text[offset : offset + len(piece)] == piece
        assert len(piece.split()) <= names.CHUNK_WORDS


def test_a_sentence_longer_than_a_chunk_is_cut_between_words() -> None:
    text = " ".join("x" for _ in range(names.CHUNK_WORDS * 2 + 5))
    pieces = names.chunks(text)
    assert len(pieces) == 3 and "".join(p for _, p in pieces) == text


def test_short_text_is_one_chunk() -> None:
    assert names.chunks("Dzień dobry, Anna.") == [(0, "Dzień dobry, Anna.")]


def test_detect_shifts_offsets_and_maps_labels() -> None:
    text = ("Zdanie. " * names.CHUNK_WORDS) + "Rozmawia Anna Nowak z Warszawy."

    def predict(piece: str) -> list[dict]:
        found = []
        for word, label, score in (
            ("Anna Nowak", "person", 0.9),
            ("Warszawy", "location", 0.7),
            ("Rozmawia", "date", 0.3),
        ):
            at = piece.find(word)
            if at >= 0:
                found.append({"start": at, "end": at + len(word), "label": label, "score": score})
        return found

    spans = names.detect(text, predict)
    assert [(text[s.start : s.end], s.type, s.source) for s in spans] == [
        ("Anna Nowak", "PERSON", "name"),
        ("Warszawy", "LOCATION", "name"),
    ]  # the low-score "date" is dropped


def test_detect_ignores_unknown_labels_and_bad_offsets() -> None:
    out = [
        {"start": 0, "end": 99, "label": "person", "score": 0.9},
        {"start": 0, "end": 2, "label": "email", "score": 0.9},
    ]
    assert names.detect("ab", lambda _: out) == []


def test_a_person_without_a_capital_is_dropped() -> None:
    out = [
        {"start": 0, "end": 7, "label": "person", "score": 0.6},
        {"start": 8, "end": 13, "label": "person", "score": 0.9},
    ]
    assert [s.start for s in names.detect("technik Piotr", lambda _: out)] == [8]


def test_pronouns_and_role_nouns_are_not_names() -> None:
    text = "I think Doradca said Pan Piotr"
    out = [
        {"start": 0, "end": 1, "label": "person", "score": 0.9},
        {"start": 8, "end": 15, "label": "person", "score": 0.9},
        {"start": 21, "end": 30, "label": "person", "score": 0.9},
    ]
    assert [text[s.start : s.end] for s in names.detect(text, lambda _: out)] == ["Pan Piotr"]


def test_only_people_and_places_are_asked_for() -> None:
    assert names.LABELS == {"person": "PERSON", "location": "LOCATION"}


def test_a_lower_case_place_is_dropped() -> None:
    text = "U nas w domu"
    out = [
        {"start": 0, "end": 5, "label": "location", "score": 0.95},  # "U nas": only stop words
        {"start": 8, "end": 12, "label": "location", "score": 0.95},  # "domu": lower case in capitalised text
    ]
    assert names.detect(text, lambda _: out) == []


def test_empty_text_does_not_load_the_model() -> None:
    assert names.detect("   ", lambda _: pytest.fail("called")) == []


def test_real_model_finds_a_polish_name() -> None:
    pytest.importorskip("gliner")
    spans = names.detect("Dzień dobry, nazywam się Katarzyna Wiśniewska i dzwonię w sprawie szkody.")
    assert any(s.type == "PERSON" for s in spans)


def test_in_lower_cased_text_a_sure_name_is_kept_and_an_unsure_one_dropped() -> None:
    text = "nazywam się jan kowalski a technik przyjdzie"
    out = [
        {"start": 12, "end": 24, "label": "person", "score": 0.98},
        {"start": 27, "end": 34, "label": "person", "score": 0.61},
    ]
    assert [text[s.start : s.end] for s in names.detect(text, lambda _: out)] == ["jan kowalski"]


def test_a_name_at_a_chunk_end_is_read_with_the_words_before_it() -> None:
    filler = "Zdanie. " * (names.CHUNK_WORDS - 1)
    text = filler + "Rozmawia Jan Kowalski."
    seen: list[str] = []

    def predict(piece: str) -> list[dict]:
        seen.append(piece)
        at = piece.find("Jan Kowalski")
        return [{"start": at, "end": at + 12, "label": "person", "score": 0.9}] if at >= 0 else []

    spans = names.detect(text, predict)
    assert len(seen) == 2 and seen[1].startswith("Zdanie.")  # the second chunk carries words of the first
    assert [text[s.start : s.end] for s in spans] == ["Jan Kowalski"]  # found once, not twice
