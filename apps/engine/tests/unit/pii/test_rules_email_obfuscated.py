"""Email addresses written to dodge filters or spaced out by speech-to-text (review of M4)."""

import time

import pytest

from aftertalk.pii.rules import analyze


@pytest.mark.parametrize(
    ("text", "address"),
    [
        ("pisz na jan.kowalski(at)gmail.com dzięki", "jan.kowalski(at)gmail.com"),
        ("jan.kowalski [at] gmail [dot] com", "jan.kowalski [at] gmail [dot] com"),
        ("to jan @ gmail . com ok", "jan @ gmail . com"),
        ("napisz: jan@gmail .com", "jan@gmail .com"),
    ],
)
def test_the_whole_address_is_masked(text: str, address: str) -> None:
    emails = [text[s.start : s.end] for s in analyze(text) if s.type == "EMAIL"]
    assert address in emails


@pytest.mark.parametrize("text", ["cena 5 @ 2.50 zł", "spotkanie o 5 @ biuro . x", "ala ma kota."])
def test_prices_and_sentences_are_not_addresses(text: str) -> None:
    assert [s for s in analyze(text) if s.type == "EMAIL"] == []


@pytest.mark.parametrize("unit", ["a.", "a @ ", "a (at) ", "b . "])
def test_adversarial_input_stays_fast(unit: str) -> None:
    started = time.perf_counter()
    analyze(unit * 20_000)
    assert time.perf_counter() - started < 5
