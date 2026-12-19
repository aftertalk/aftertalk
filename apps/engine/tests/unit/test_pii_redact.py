"""The redact step (item 72): word ranges, merging, overlap resolution and token numbering, with fake detectors."""

import re

import pytest

from aftertalk.api.contract import PiiType
from aftertalk.pii.redact import redact, token_label
from aftertalk.pii.spans import Span


def finder(pattern: str, pii_type: PiiType, score: float = 0.9, source: str = "rule"):
    """A detector that marks every match of the regex."""

    def find(text: str) -> list[Span]:
        return [Span(m.start(), m.end(), pii_type, score, source) for m in re.finditer(pattern, text)]  # type: ignore[arg-type]

    return find


def none(text: str) -> list[Span]:
    return []


def words(*turns: str) -> list[list[str]]:
    return [t.split() for t in turns]


def test_a_name_becomes_one_numbered_token_and_keeps_its_number() -> None:
    names = finder(r"Anna Nowak|Anny Nowak|Anna", "PERSON", source="name")
    result = redact(
        words("Dzień dobry, Anna Nowak.", "Czy to pani Anna Nowak?"), "pl", find_rules=none, find_names=names
    )
    assert [r.token for r in result.pii_ranges] == ["[OSOBA_1]", "[OSOBA_1]"]
    assert result.texts == ["Dzień dobry, [OSOBA_1]", "Czy to pani [OSOBA_1]"]
    assert (result.pii_ranges[0].start_word, result.pii_ranges[0].end_word) == (2, 3)
    assert (result.pii_ranges[1].start_word, result.pii_ranges[1].end_word) == (7, 8)  # counted across turns


def test_different_texts_get_different_numbers_per_type() -> None:
    names = finder(r"Anna|Piotr", "PERSON", source="name")
    phones = finder(r"\d{3} \d{3} \d{3}", "PHONE")
    result = redact(words("Anna i Piotr, numer 600 100 200, Anna"), "en", find_rules=phones, find_names=names)
    assert [r.token for r in result.pii_ranges] == ["[PERSON_1]", "[PERSON_2]", "[PHONE_1]", "[PERSON_1]"]


def test_comparison_ignores_case_and_punctuation() -> None:
    names = finder(r"(?i)anna", "PERSON", source="name")
    result = redact(words("Anna,", "ANNA!"), "en", find_rules=none, find_names=names)
    assert {r.token for r in result.pii_ranges} == {"[PERSON_1]"}


def test_a_span_inside_a_word_covers_the_whole_word() -> None:
    result = redact(
        words("mail jan@example.com, thanks"), "en", find_rules=finder(r"jan@example\.com", "EMAIL"), find_names=none
    )
    assert result.texts == ["mail [EMAIL_1] thanks"]  # the comma went with the word


def test_touching_spans_of_one_type_merge_and_overlapping_types_become_one_range() -> None:
    rules = lambda t: [Span(0, 3, "PHONE", 0.7, "rule"), Span(4, 7, "PHONE", 0.6, "rule")]  # noqa: E731
    names = lambda t: [Span(4, 11, "PERSON", 0.65, "name")]  # noqa: E731
    result = redact(words("600 100 Jan"), "en", find_rules=rules, find_names=names)
    assert [(r.start_word, r.end_word, r.type) for r in result.pii_ranges] == [(0, 2, "PHONE")]  # "Jan" too


def test_on_a_tie_the_rule_wins() -> None:
    rules = lambda t: [Span(0, 4, "POSTAL_CODE", 0.8, "rule")]  # noqa: E731
    names = lambda t: [Span(0, 4, "DATE_TIME", 0.8, "name")]  # noqa: E731
    result = redact(words("1234 x"), "en", find_rules=rules, find_names=names)
    assert [r.type for r in result.pii_ranges] == ["POSTAL_CODE"]


def test_the_higher_score_wins_across_types() -> None:
    rules = lambda t: [Span(0, 4, "POSTAL_CODE", 0.6, "rule")]  # noqa: E731
    names = lambda t: [Span(0, 4, "DATE_TIME", 0.9, "name")]  # noqa: E731
    result = redact(words("1234 x"), "en", find_rules=rules, find_names=names)
    assert [r.type for r in result.pii_ranges] == ["DATE_TIME"]


def test_empty_turns_and_no_findings() -> None:
    result = redact([[], ["hello"]], "en", find_rules=none, find_names=none)
    assert result.pii_ranges == [] and result.texts == ["", "hello"]


@pytest.mark.parametrize(
    ("language", "label"), [("pl", "OSOBA"), ("pl-PL", "OSOBA"), ("en", "PERSON"), ("uk", "PERSON"), ("de", "PERSON")]
)
def test_labels_follow_the_call_language(language: str, label: str) -> None:
    assert token_label("PERSON", language) == label


def test_every_contract_type_has_both_labels() -> None:
    from typing import get_args

    for pii_type in get_args(PiiType):
        assert token_label(pii_type, "pl") and token_label(pii_type, "en") == pii_type


def test_a_short_winner_inside_a_longer_span_does_not_leave_the_rest_visible() -> None:
    text = "Mój mail to Jan Kowalski małpa nowak-serwis kropka pl"
    rules = lambda t: [Span(t.index("Jan"), len(t), "EMAIL", 0.75, "rule")]  # noqa: E731
    names = lambda t: [Span(t.index("Jan"), t.index(" małpa"), "PERSON", 1.0, "name")]  # noqa: E731
    result = redact(words(text), "pl", find_rules=rules, find_names=names)
    assert result.texts == ["Mój mail to [OSOBA_1]"]


def test_a_question_in_one_turn_is_context_for_the_answer_in_the_next() -> None:
    def rules(text: str) -> list[Span]:
        m = re.search(r"telefonu\? (\d{3} \d{7})", text)
        return [Span(m.start(1), m.end(1), "PHONE", 0.9, "rule")] if m else []

    result = redact(words("Jaki numer telefonu?", "030 1234567"), "pl", find_rules=rules, find_names=none)
    assert result.texts == ["Jaki numer telefonu?", "[TELEFON_1]"]


def test_a_number_split_across_two_turns_is_masked_in_both() -> None:
    rules = finder(r"601 234 567", "PHONE")
    result = redact(words("mój numer to 601 234", "567 dziękuję"), "pl", find_rules=rules, find_names=none)
    assert result.texts == ["mój numer to [TELEFON_1]", "[TELEFON_2] dziękuję"]
    assert [(r.start_word, r.end_word) for r in result.pii_ranges] == [(3, 4), (5, 5)]


def test_a_long_turn_with_many_findings_is_fast() -> None:
    import time

    turn = ["slowo", "600"] * 20_000
    rules = finder(r"600", "PHONE")
    started = time.perf_counter()
    result = redact([turn], "en", find_rules=rules, find_names=none)
    assert len(result.pii_ranges) == 20_000
    assert time.perf_counter() - started < 5
