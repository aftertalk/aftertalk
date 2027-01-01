"""The mandatory stage: identifiers with a checksum or a document word in the forms the other rules miss."""

import time

import pii_fakes as fake
import pytest

from aftertalk.pii.rules import analyze, mandatory
from aftertalk.pii.rules.number_words import dictated_number, magnitude_numbers

PESEL = fake.pesel()  # 92071509876
NIP = fake.nip()  # 1234560007
CARD = fake.luhn_card()  # 4012345678901239
IBAN_DE = fake.iban("DE", "210501700012345678")
IBAN_GB = fake.iban("GB", "QHTR59036172840396")  # GB76QHTR59036172840396
ID_CARD = fake.id_card()
PASSPORT = fake.passport()

PL_DIGITS = "zero jeden dwa trzy cztery pięć sześć siedem osiem dziewięć".split()
DE_DIGITS = "null eins zwei drei vier fünf sechs sieben acht neun".split()
MASKED_TYPES = {"PESEL", "NIP", "IBAN", "CREDIT_CARD", "ID_CARD", "ID_NUMBER", "PHONE"}


def words(digits: str, table: list[str] = PL_DIGITS) -> str:
    return " ".join(table[int(d)] for d in digits)


def magnitude(digits: str) -> str:
    """The number as speech-to-text writes it with Polish magnitude words ("92 miliardy 71 milionów ...")."""
    names = [("biliard", 15), ("bilion", 12), ("miliard", 9), ("milion", 6), ("tysiąc", 3)]
    value, parts = int(digits), []
    for name, power in names:
        group, value = divmod(value, 10**power)
        if group:
            parts.append(
                f"{group} {name}{'y' if 2 <= group % 10 <= 4 else 'ów'}" if name != "tysiąc" else f"{group} tysięcy"
            )
    parts.append(str(value))
    return " ".join(parts)


def _flat(text: str) -> str:
    return "".join(char for char in text if char.isalnum())


def _left(text: str) -> str:
    """The text with every found span cut out."""
    covered = [False] * len(text)
    for span in analyze(text):
        for i in range(span.start, span.end):
            covered[i] = True
    return "".join(char for char, hidden in zip(text, covered, strict=True) if not hidden)


def _types(text: str) -> set[str]:
    return {span.type for span in analyze(text)}


def test_the_values_are_valid() -> None:
    assert PESEL == "92071509876"
    assert IBAN_GB == "GB76QHTR59036172840396"
    assert mandatory.checksum_type(PESEL, "") == "PESEL"
    assert mandatory.checksum_type(NIP, "NIP") == "NIP"
    assert mandatory.checksum_type(CARD, "") == "CREDIT_CARD"


@pytest.mark.parametrize(
    ("text", "value", "kind"),
    [
        # IBANs spelled, dictated or mixed
        (f"IBAN {' '.join(IBAN_DE)}", IBAN_DE, "IBAN"),
        (f"IBAN D E {words(IBAN_DE[2:], DE_DIGITS)}", IBAN_DE[2:], "IBAN"),
        (
            f"Im Feld steht GB76 Q H T R 5903 {words('6172', DE_DIGITS)} 8403 {words('96', DE_DIGITS)}.",
            "59036172840396",
            "IBAN",
        ),
        (f"IBAN DE {IBAN_DE[2:4]} {fake.spaced(IBAN_DE[4:], 4, 4, 4, 4, 2)}", IBAN_DE[2:], "IBAN"),
        (f"iban {IBAN_DE.lower()}", IBAN_DE[2:], "IBAN"),
        # magnitude words
        (f"Mój PESEL to {magnitude(PESEL)}. Dziękuję.", PESEL, "PESEL"),
        (f"numer NIP {magnitude(NIP)}. Dziękuję.", NIP, "NIP"),
        (f"Proszę przepisać {magnitude(PESEL)}.", PESEL, "PESEL"),
        # odd separators
        (f"PESEL {PESEL[:4]}\u2013{PESEL[4:]}", PESEL, "PESEL"),
        (f"PESEL {PESEL[:5]}\u00a0{PESEL[5:]}", PESEL, "PESEL"),
        (f"PESEL {PESEL[:5]}_{PESEL[5:]}", PESEL, "PESEL"),
        # glued to a word or a unit
        (f"pesel{PESEL}", PESEL, "PESEL"),
        (f"{PESEL}zł", PESEL, "PESEL"),
        # documents
        (f"paszport {PASSPORT.lower()}", PASSPORT[2:], "ID_CARD"),
        (f"dowód: {ID_CARD[:3]}-{ID_CARD[3:]}", ID_CARD[3:], "ID_CARD"),
        (f"Numer paszportu{PASSPORT}, proszę.", PASSPORT, "ID_CARD"),
        (f"Numer paszportu to {' '.join(PASSPORT[:2])} {words(PASSPORT[2:])}.", PASSPORT[2:], "ID_CARD"),
        (f"Numer paszportu to {PASSPORT[:2]}, ee, {PASSPORT[2:]}.", PASSPORT[2:], "ID_CARD"),
        (f"Numer paszportu to K jak Karol Z jak Zygmunt {PASSPORT[2:]}. Dziękuję.", PASSPORT[2:], "ID_CARD"),
    ],
)
def test_loose_forms_are_masked(text: str, value: str, kind: str) -> None:
    assert kind in _types(text), analyze(text)
    assert value not in _flat(_left(text))


def test_a_checksum_valid_pesel_inside_a_longer_announced_run_is_masked() -> None:
    text = "PESEL 92 05 09 53 704 540 826 875"
    assert "PESEL" in _types(text)
    assert not any(char.isdigit() for char in _left(text))


@pytest.mark.parametrize(
    "text",
    [
        f"telefon 601 234 567 {fake.spaced(CARD, 2, 2, 2, 2, 2, 2, 2, 2)}",
        f"mój numer 601 234 567 {fake.spaced(CARD, 4, 4, 4, 4)}",
        f"numer {fake.spaced(CARD, 4, 4, 4, 4)} 09 30 062",
    ],
)
def test_a_card_read_right_after_another_number_is_masked_whole(text: str) -> None:
    assert "CREDIT_CARD" in _types(text)
    assert CARD not in _flat(_left(text))
    assert not any(char.isdigit() for char in _left(text))


def test_magnitude_numbers_are_read_by_place_value() -> None:
    assert list(magnitude_numbers("92 miliardy 71 milionów 509 tysięcy 876")) == [("92071509876", 0, 39)]
    assert list(magnitude_numbers("miliard 234 miliony 560 tysięcy 7")) == [("1234560007", 0, 33)]
    assert list(magnitude_numbers("budżet 1 miliard 100 milionów")) == []  # round: no units group


def test_dictated_number_reads_digits_and_words() -> None:
    assert dictated_number("sześć sześć 5 dwa. Dalej", 0) == ("6652", 17)
    assert dictated_number("ee, 2 4 0", 0, hesitation_first=True) == ("240", 9)
    assert dictated_number("tak 1 2", 0) is None


# The cloud's own list of things its mandatory stage must leave alone, as vetoes here (no ID number, no checksum type).
# A phone number is still a phone number here: the phone rule runs too.
KEPT = [
    "Kwota 1 250 000,00 zł",
    "PLN 2500",
    "Zapłaciłem 2500 PLN",
    "milion dwieście pięćdziesiąt tysięcy złotych",
    "pięćset dwadzieścia sześć tysięcy",
    "12.05.2024",
    "12.05.2024 r. i 2024-05-12",
    "lata 2019, 2020, 2021, 2022",
    "w latach 2019 2020 2021 2022 2023",
    "numer zamówienia 2024/05/123456",
    "faktura FV/2024/05/00123",
    "zamówienie 1234567890",
    "numer sprawy 2024 0512 3344",
    "jeden dwa trzy cztery pięć sześć siedem osiem dziewięć dziesięć",
    "one two three four five six seven eight nine ten",
    "1 2 3 4 5 6 7 8 9 10 11",
    "1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11",
    "norma ISO 27001 i ISO 9001",
    "kod produktu SKU-1234567890",
    "model XJ-9000-2024",
    "numer klienta 4111",
    "koniec numeru karty 1111",
    "ABC123456",
    f"Mój numer to{PASSPORT}.",
    f"paszport wysłany, numer zamówienia to{PASSPORT}",
    f"numer paszportu to{PASSPORT[:2]}{(int(PASSPORT[2]) + 1) % 10}{PASSPORT[3:]}",
    f"numer paszportu to{PASSPORT}1",
    f"numer paszportu toX{PASSPORT}",
    "paszport kosztuje200 zł, termin14 dni",
    f"Mój numer to K Z {words(PASSPORT[2:])}.",
    f"paszport, opłata K Z {words(PASSPORT[2:])} złotych",
    f"numer paszportu to K jak Natalia Z jak Zygmunt {words(PASSPORT[2:])}",
    f"numer dowodu to K jak Karol {' '.join(f'{c} jak {c}x' for c in ID_CARD[:3])} {words(ID_CARD[3:])}",
    f"Mój PESEL to {magnitude(PESEL)} złotych",
    "92 miliardy 71 milionów 124 tysiące 500,00 zł",
    "92 miliardy 71 milionów 124 tysiące 500zł",
    "budżet wynosi 1 miliard 100 milionów",
    "kredyt na 2 miliony 300 tysięcy",
    "Polska ma 38 milionów 400 tysięcy mieszkańców",
    "na świecie żyje 8 miliardów 100 milionów ludzi",
    "Mój PESEL to 92 miliardy 71 milionów 509 tysięcy 877",
    "numer zamówienia 12 miliardów 345 milionów 678 tysięcy 901",
    # More of the cloud's over-masking, kept readable here
    "FV/2025/03/117",
    "XQ12.ABCD.5713.2290.4468.03",
    "zamówienie 600100200",
    "faktura nr 123456789",
    "Rechnungsnummer 2024001234 vom 15.03.2026.",
    "Zapłaciłem 1 250 000 zł za 300 sztuk 15.03.2026 o 14:30.",
    "Numer zamówienia 12345, termin 15.03.2026 o 14:30.",
    "Zapłaciłem kartą PLN 2500.",
    "Faktura FV 2024 0012 dotarła.",
    "Na ekranie jest kod AB 4471 2290.",
]


@pytest.mark.parametrize("text", KEPT)
def test_the_cloud_kept_list_stays_readable(text: str) -> None:
    assert _types(text) <= {"PHONE", "DATE_TIME"}, [(text[s.start : s.end], s.type) for s in analyze(text)]
    assert "ID_NUMBER" not in _types(text)


def test_a_checksum_valid_number_after_an_order_word_is_still_masked() -> None:
    # The price of a checksum: an order number that is a valid PESEL is masked whatever it is called.
    assert "PESEL" in _types(f"numer faktury {PESEL}")


@pytest.mark.parametrize(
    "text",
    [
        "D E " * 5_000,
        "DE 1 " * 4_000,
        "A B " * 5_000,
        "K jak Karol " * 1_700,
        "D wie Dora " * 1_800,
        "1 tysiąc " * 2_300,
        "92 miliardy " * 1_700,
        "PESEL " + "12 " * 6_600,
        "1\u2013" * 10_000,
        "paszport A B jeden " * 1_000,
        ("DE " + "eins, " * 40) * 80,
        "P L dwa " * 2_500,
        "Kartennummer VP " * 1_250,
        "GB76 Q H T R 5903 sechs " * 800,
    ],
    ids=lambda text: text[:14],
)
def test_hostile_text_is_fast(text: str) -> None:
    started = time.perf_counter()
    analyze(text[:20_000])
    assert time.perf_counter() - started < 2
