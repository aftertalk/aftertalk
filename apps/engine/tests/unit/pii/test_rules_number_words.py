"""Identifiers dictated as number words are found in every language (ported from the cloud's tests)."""

import time

import pytest

from aftertalk.pii.rules.number_words import find, spoken_number_value

LANGUAGES = ["pl", "en", "uk", "de"]
# 92071509876: an invented, checksum-valid PESEL (born 15.07.1992).
SPOKEN_PESEL = {
    "pl": "Dziewięćdziesiąt dwa, zero siedem, piętnaście, zero dziewięć, osiemset siedemdziesiąt sześć",
    "en": "ninety two, zero seven, fifteen, zero nine, eight hundred seventy six",
    "uk": "дев'яносто два, нуль сім, п'ятнадцять, нуль дев'ять, вісімсот сімдесят шість",
    "de": "zweiundneunzig, null sieben, fünfzehn, null neun, achthundertsechsundsiebzig",
}
HESITATING_PESEL = {
    "pl": "Dziewięćdziesiąt dwa, eee, zero siedem, yyy piętnaście, zero dziewięć, osiemset siedemdziesiąt sześć",
    "en": "ninety two, um, zero seven, uh fifteen, zero nine, erm, eight hundred seventy six",
    "uk": "дев'яносто два, е, нуль сім, ну п'ятнадцять, нуль дев'ять, ем, вісімсот сімдесят шість",
    "de": "zweiundneunzig, äh, null sieben, ähm fünfzehn, null neun, achthundertsechsundsiebzig",
}


def _hits(text: str) -> list[tuple[str, str]]:
    return [(hit.type, text[hit.start : hit.end]) for hit in find(text)]


def test_a_pesel_in_polish_words_is_found() -> None:
    text = f"Do weryfikacji poproszę PESEL. {SPOKEN_PESEL['pl']}. Dziękuję."
    assert _hits(text) == [("PESEL", SPOKEN_PESEL["pl"])]


@pytest.mark.parametrize("spoken_in", LANGUAGES)
def test_a_pesel_read_in_any_language_is_found(spoken_in: str) -> None:
    text = f"PESEL: {SPOKEN_PESEL[spoken_in]}."
    assert _hits(text) == [("PESEL", SPOKEN_PESEL[spoken_in])]


def test_a_number_with_a_wrong_checksum_is_a_generic_id_number() -> None:
    spoken = "Osiemdziesiąt pięć, zero cztery, dziesięć, dwanaście, trzysta czterdzieści pięć"
    assert _hits(f"Poproszę numer PESEL. {spoken}.") == [("ID_NUMBER", spoken)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Mój numer to sześćset, sto dwadzieścia trzy, czterysta pięćdziesiąt sześć.", "PHONE"),
        ("Call me on six hundred, one two three, four five six.", "PHONE"),
        ("My number is six oh oh, one two three, four double five.", "PHONE"),
        ("Meine Nummer ist sechshundert, einhundertdreiundzwanzig, vierhundertsechsundfünfzig.", "PHONE"),
        ("Мій номер шістсот, сто двадцять три, чотириста п'ятдесят шість.", "PHONE"),
        ("Jeden, dwa, trzy, cztery, pięć, sześć, zero, zero, zero, siedem", "NIP"),
    ],
)
def test_other_identifiers_in_words(text: str, expected: str) -> None:
    hits = _hits(text)
    assert len(hits) == 1, hits
    assert hits[0][0] == expected


def test_an_iban_hit_covers_its_country_prefix() -> None:
    # PL59 1090 1014 0000 0712 1981 0000, invented (see pii_fakes.iban).
    text = "Konto PL pięćdziesiąt dziewięć, 1090 1014 0000 0712 1981 0000."
    assert _hits(text) == [("IBAN", "PL pięćdziesiąt dziewięć, 1090 1014 0000 0712 1981 0000")]


@pytest.mark.parametrize(
    "text",
    [
        "To kosztuje tysiąc dwieście pięćdziesiąt złotych.",
        "Sto dwadzieścia trzy, czterysta pięćdziesiąt sześć, siedemset osiemdziesiąt dziewięć złotych.",
        "Jeden, dwa, trzy, cztery, pięć, sześć, siedem, osiem, dziewięć, dziesięć.",
        "One, two, three, four, five, six, seven, eight, nine, ten.",
        "Eins, zwei, drei, vier, fünf, sechs, sieben, acht, neun.",
        "Один, два, три, чотири, п'ять, шість, сім, вісім, дев'ять.",
        "Das kostet dreihundertfünfzig Euro und dauert zwanzig Minuten.",
        "We had twenty three calls and two hundred fifty orders.",
        "O dziewiątej, o dziesiątej i o jedenastej.",
        "Двісті сорок гривень, триста п'ятдесят гривень.",
        "Zadzwonię za pięć minut, mam dwa pytania i jedną prośbę.",
        "Mam dwa u siebie i trzy w domu.",
    ],
)
def test_amounts_lists_and_small_numbers_stay(text: str) -> None:
    assert _hits(text) == []


@pytest.mark.parametrize("language", LANGUAGES)
def test_hesitations_inside_a_dictated_pesel_do_not_hide_it(language: str) -> None:
    text = f"PESEL: {HESITATING_PESEL[language]}. Dziękuję."
    assert _hits(text) == [("PESEL", HESITATING_PESEL[language])]


@pytest.mark.parametrize("apostrophe", ["'", "’", "‘", "ʼ", "`"])
def test_every_ukrainian_apostrophe_spelling_is_read(apostrophe: str) -> None:
    spoken = SPOKEN_PESEL["uk"].replace("'", apostrophe)
    assert _hits(f"PESEL: {spoken}.") == [("PESEL", spoken)]


def test_phone_in_hundreds_after_a_call_word() -> None:
    digits = "sześćset osiem, sto pięćdziesiąt dwa, dziewięćset trzydzieści siedem"
    assert _hits(f"dzwońcie na {digits}")
    for before in ("dzwonię, było", "Dzwonię na infolinię, bo ceny to", "Dzwonek na drzwiach kosztował"):
        assert not _hits(f"{before} {digits}")


def test_word_values() -> None:
    assert spoken_number_value("czternaście") == 14
    assert spoken_number_value("dreißig") == 30
    assert spoken_number_value("fuenf") == 5
    assert spoken_number_value("п'ять") == 5
    assert spoken_number_value("achthundertsechsundsiebzig") == 876
    assert spoken_number_value("okno") is None


def test_a_long_adversarial_turn_stays_fast() -> None:
    text = "dwa " * 5000 + "złotych " + "zero, " * 5000
    started = time.monotonic()
    _hits(text)
    assert time.monotonic() - started < 3.0
