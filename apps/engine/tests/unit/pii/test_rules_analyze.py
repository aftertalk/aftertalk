"""`analyze`: every rule in every language, the contract types, the threshold and exact offsets."""

import pii_fakes as fake
import pytest

from aftertalk.pii.rules import analyze
from aftertalk.pii.rules.base import CHECK_BONUS, CONTEXT_BONUS, PatternRule, context_words, has_context, pattern
from aftertalk.pii.rules.classify import TYPES
from aftertalk.pii.spans import THRESHOLD

PESEL = fake.pesel("850314", "2345")
NIP = fake.nip("734512")
REGON = fake.regon9()
CARD = fake.luhn_card()
IBAN_PL = fake.iban("PL", "102030405060708090101112")
IBAN_DE = fake.iban("DE", "210501700012345678")
ID_CARD = fake.id_card("KMT", "29384")


def _found(text: str) -> set[tuple[str, str]]:
    return {(text[span.start : span.end], span.type) for span in analyze(text)}


@pytest.mark.parametrize(
    ("text", "value", "kind"),
    [
        (f"PESEL {PESEL}.", PESEL, "PESEL"),
        (f"NIP {NIP[:3]}-{NIP[3:6]}-{NIP[6:8]}-{NIP[8:]}.", f"{NIP[:3]}-{NIP[3:6]}-{NIP[6:8]}-{NIP[8:]}", "NIP"),
        (f"REGON {REGON}.", REGON, "REGON"),
        (f"Konto {IBAN_PL}.", IBAN_PL, "IBAN"),
        (f"IBAN {IBAN_DE}.", IBAN_DE, "IBAN"),
        (f"Karta {fake.spaced(CARD, 4, 4, 4, 4)}.", fake.spaced(CARD, 4, 4, 4, 4), "CREDIT_CARD"),
        (f"Dowód {ID_CARD}.", ID_CARD, "ID_CARD"),
        ("Paszport EA 1234567.", "EA 1234567", "ID_CARD"),
        ("Personalausweis L01X00T47.", "L01X00T47", "ID_CARD"),
        ("Паспорт МЕ 123456.", "МЕ 123456", "ID_CARD"),
        ("Telefon 600 123 456.", "600 123 456", "PHONE"),
        ("Call +380 44 123 45 67.", "+380 44 123 45 67", "PHONE"),
        ("Rufnummer 030 1234567.", "030 1234567", "PHONE"),
        ("Mail jan.kowalski@firma.pl.", "jan.kowalski@firma.pl", "EMAIL"),
        ("Strona https://firma.example/kontakt.", "https://firma.example/kontakt", "URL"),
        ("Router 192.168.1.10.", "192.168.1.10", "IP_ADDRESS"),
        ("Adres 00-950 Warszawa.", "00-950", "POSTAL_CODE"),
        ("Mieszkam przy ulicy Obrońców Westerplatte 40.", "Obrońców Westerplatte", "LOCATION"),
        ("Urodziłem się 12 maja 1985.", "12 maja 1985", "DATE_TIME"),
    ],
)
def test_each_rule_maps_to_its_contract_type(text: str, value: str, kind: str) -> None:
    assert (value, kind) in _found(text)


def test_the_cloud_labels_map_to_contract_types() -> None:
    assert TYPES["POLISH_IBAN"] == TYPES["IBAN_CODE"] == "IBAN"
    assert TYPES["POLISH_PHONE"] == TYPES["PHONE_NUMBER"] == "PHONE"
    assert TYPES["POLISH_ID_CARD"] == TYPES["POLISH_PASSPORT"] == TYPES["ID_DOCUMENT_NUMBER"] == "ID_CARD"
    assert TYPES["GERMAN_TAX_ID"] == TYPES["UKRAINIAN_TAX_ID"] == "NIP"
    assert TYPES["ID_NUMBER"] == "ID_NUMBER"


def test_rules_never_return_names_or_organizations() -> None:
    text = "Dzień dobry, mówi Anna Kowalska z firmy Przykład sp. z o.o."
    assert {span.type for span in analyze(text)} <= {"LOCATION"}
    assert all(span.source == "rule" for span in analyze(f"PESEL {PESEL}"))


@pytest.mark.parametrize(
    "text",
    [
        f"Sure, my PESEL is {PESEL}, thank you.",
        f"Meine polnische Nummer ist {PESEL}.",
        f"Мій PESEL {PESEL}, дякую.",
        f"Yes, it's {fake.spaced(PESEL, 2, 2, 2, 2, 3)}.",
    ],
)
def test_a_polish_pesel_is_found_in_any_language(text: str) -> None:
    assert "PESEL" in {span.type for span in analyze(text)}


def test_a_bare_nine_digit_number_is_a_generic_id_number() -> None:
    # Not a Polish phone (prefix 39), not a REGON (wrong check digit): a long number said in a call is an identifier.
    assert _found("To jest 391234567.") == {("391234567", "ID_NUMBER")}
    assert _found("It is 391234567.") == {("391234567", "ID_NUMBER")}


@pytest.mark.parametrize("before", ["numer dowodu", "passport number", "Reisepass", "паспорт"])
def test_a_nine_digit_number_after_a_document_word_is_masked(before: str) -> None:
    text = f"{before} 391234567."
    assert ("391234567", "ID_CARD") in _found(text)


def test_a_phone_number_after_an_order_word_is_the_orders_number() -> None:
    assert analyze("Numer zamówienia 600123456.") == []
    assert ("+48 600 123 456", "PHONE") in _found("Numer zamówienia, telefon +48 600 123 456.")


def test_offsets_slice_the_original_text() -> None:
    text = (
        f"Zażółć gęślą jaźń 🙂 — PESEL {PESEL}, tel. +48 600 123 456,\n"
        f"mail ann@example.pl, konto {IBAN_PL}, kod 31-123 Kraków."
    )
    spans = analyze(text)
    assert spans == sorted(spans, key=lambda span: (span.start, span.end, span.type))
    found = {text[span.start : span.end] for span in spans}
    assert {PESEL, "+48 600 123 456", "ann@example.pl", IBAN_PL, "31-123"} <= found
    for span in spans:
        assert 0 <= span.start < span.end <= len(text)
        assert text[span.start : span.end] == text[span.start : span.end].strip()


def test_every_span_meets_the_threshold() -> None:
    text = f"PESEL {PESEL}, NIP {NIP}, REGON {REGON}, www.firma.pl, 1.2.3.4"
    assert all(THRESHOLD <= span.score <= 1.0 for span in analyze(text))


def test_empty_and_plain_text() -> None:
    assert analyze("") == []
    assert analyze("Dzień dobry, w czym mogę pomóc?") == []


def test_scoring_follows_the_spec() -> None:
    rule = PatternRule("NIP", (pattern(r"\b\d{3}\b", 0.1),), lambda text: text != "000", context_words("numer nip"))
    plain, bad, announced, far = (
        rule.find("to 123"),
        rule.find("to 000"),
        rule.find("numer NIP to 123"),
        rule.find("numer NIP one two three four five 123"),
    )
    assert [hit.score for hit in plain] == [pytest.approx(0.1 + CHECK_BONUS)]
    assert bad == []
    assert [hit.score for hit in announced] == [pytest.approx(0.1 + CHECK_BONUS + CONTEXT_BONUS)]
    assert [hit.score for hit in far] == [pytest.approx(0.1 + CHECK_BONUS)]  # more than five words before


def test_a_context_entry_needs_all_its_words_in_order() -> None:
    context = context_words("numer konta")
    assert has_context("numer konta to 1", 15, context)
    assert has_context("numeru kontaktowego 1", 20, context)  # a word starts with the entry word
    assert not has_context("konta numer to 1", 15, context)
    assert not has_context("numer to 1", 9, context)
