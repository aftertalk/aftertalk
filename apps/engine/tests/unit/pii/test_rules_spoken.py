"""Numbers and e-mail addresses as speech-to-text writes them (ported from the cloud's spoken recognizer tests)."""

import time

import pii_fakes as fake
import pytest

from aftertalk.pii.rules.spoken import find_emails, find_numbers

PESEL = fake.pesel()  # 92071509876, born 15.07.1992
NIP = fake.nip()
IBAN = fake.iban("PL", "102030405060708090101112")
SPACED_IBAN = f"{IBAN[:2]} {IBAN[2:4]} " + " ".join(IBAN[i : i + 4] for i in range(4, 28, 4))
ID_CARD = fake.id_card("KMT", "29384")


def _numbers(text: str) -> list[tuple[str, str]]:
    return [(hit.type, text[hit.start : hit.end]) for hit in find_numbers(text)]


def _emails(text: str) -> list[str]:
    return [text[hit.start : hit.end] for hit in find_emails(text)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (f"PESEL {fake.spaced(PESEL, 2, 2, 2, 2, 3)}.", [("PESEL", fake.spaced(PESEL, 2, 2, 2, 2, 3))]),
        ("Tak, 600, 123, 456.", [("PHONE", "600, 123, 456")]),
        ("Plus 48. 791-356-204.", [("PHONE", "Plus 48. 791-356-204")]),
        ("Numer +48 600 123 456 proszę.", [("PHONE", "+48 600 123 456")]),
        ("Numer 0048 600 123 456 proszę.", [("PHONE", "0048 600 123 456")]),
        (f"NIP {fake.spaced(NIP, 3, 3, 2, 2)}.", [("NIP", fake.spaced(NIP, 3, 3, 2, 2))]),
        (f"Konto {SPACED_IBAN}.", [("IBAN", SPACED_IBAN)]),
        (f"PESEL: {', '.join(PESEL)}.", [("PESEL", ", ".join(PESEL))]),
        ("Telefon 6, 0, 0, 1, 2, 3, 4, 5, 6.", [("PHONE", "6, 0, 0, 1, 2, 3, 4, 5, 6")]),
        ("Mein Handy: 0151 2345 6789.", [("PHONE", "0151 2345 6789")]),
        ("Мій номер 050 123 45 67.", [("PHONE", "050 123 45 67")]),
        ("Dowód ABC 123456, proszę.", [("ID_CARD", "ABC 123456")]),
        ("dowód ABC 12 34 56", [("ID_CARD", "ABC 12 34 56")]),
        ("Paszport EA 1234567.", [("ID_CARD", "EA 1234567")]),
        # A valid ID-card checksum needs no document word
        (f"Numer {ID_CARD[:3]} {ID_CARD[3:]}, zgadza się.", [("ID_CARD", f"{ID_CARD[:3]} {ID_CARD[3:]}")]),
        # a German tax number chosen by its word over the Polish reading
        (
            f"Steuer-ID {fake.spaced(fake.german_tax_id('4719382651'), 2, 3, 3, 3)}",
            [("NIP", fake.spaced(fake.german_tax_id("4719382651"), 2, 3, 3, 3))],
        ),
    ],
)
def test_dictated_numbers_are_found(text: str, expected: list[tuple[str, str]]) -> None:
    assert _numbers(text) == expected


@pytest.mark.parametrize(
    ("text", "number"),
    [
        # Long numbers that pass no checksum: a generic ID number, as the cloud masked them.
        ("PL 60 1. 11 09 010 14 000 70 121 98 12 87 4.", "PL 60 1. 11 09 010 14 000 70 121 98 12 87 4"),
        ("D123 456789 Können Sie", "D123 456789"),
        ("Mój PESEL to 85041012345.", "85041012345"),
        ("Numer 12345678901234 klienta", "12345678901234"),
        # a PESEL of someone born in 1948 with a wrong check digit is not mistaken for a +48 phone
        ("PESEL 48051401459.", "48051401459"),
    ],
)
def test_long_numbers_without_a_check_are_generic_id_numbers(text: str, number: str) -> None:
    assert _numbers(text) == [("ID_NUMBER", number)]


@pytest.mark.parametrize(
    "text",
    [
        "Zapłaciłem 1 250,50 zł dnia 15.03.2026 o 14:30.",
        "Kwota 1 250 000,00 zł.",
        "Kwota 125 000 000 PLN.",
        "w latach 2019, 2020, 2021",
        "dnia 15.03.2026, 14:30",
        "Punkty 1, 2, 3, 4, 5, 6, 7, 8, 9.",
        "Adres 12/14, 00-950 Warszawa",
        "Numer zamówienia to 4471 2290.",
        "Widzę już 22 kW, to wersja 4.02.",
        "kropka pl 600 to cena",
        "Zapłata 125 000 000 gr do 15 grudnia",
        "Odliczamy 1, 2, 3, 4, 5, 6, 7, 8, 9, 10.",
        "Kwota PLN 150000 netto.",
        "Faktura FV 2024001 jest opłacona.",
        "Kod produktu XYZ 998877.",
        "Rejestracja WA 1234567.",
        "Serwer 192.168.100.200",
    ],
)
def test_amounts_years_dates_and_lists_are_left_alone(text: str) -> None:
    assert _numbers(text) == []


def test_lowercase_pl_is_not_an_iban_prefix() -> None:
    assert _numbers("firma kropka pl 600 123 456") == [("PHONE", "600 123 456")]


@pytest.mark.parametrize(
    ("text", "number"),
    [
        ("paszport numer fk 583021 a", "fk 583021"),
        ("паспорт ен 472918", "ен 472918"),
        ("dowód osobisty dbk 482913", "dbk 482913"),
        ("paszport numer to 583021", "583021"),
    ],
)
def test_document_series(text: str, number: str) -> None:
    assert _numbers(text) == [("ID_CARD", number)]


@pytest.mark.parametrize("word", ["now", "was", "ale", "nie"])
def test_an_ordinary_word_is_no_series(word: str) -> None:
    assert _numbers(f"paszport {word} 583021") == [("ID_CARD", "583021")]


def test_a_customer_number_after_its_word_is_an_id_number() -> None:
    assert _numbers("numer klienta to 583021") == [("ID_NUMBER", "583021")]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Mój mail to jan małpa firma kropka pl.", ["jan małpa firma kropka pl"]),
        ("jan kropka kowalski małpa gmail kropka com", ["jan kropka kowalski małpa gmail kropka com"]),
        ("zbyszek.kmaupa.example.pl", ["zbyszek.kmaupa.example.pl"]),
        ("Thomas.becker.example.", ["Thomas.becker.example"]),
        ("write to anna at example dot com please", ["anna at example dot com"]),
        ("adres jan.kowalski @ firma.pl dziękuję", ["jan.kowalski @ firma.pl"]),
        (
            "mój mail to danusia siedemdziesiąt dwa małpa wp kropka pl",
            ["danusia siedemdziesiąt dwa małpa wp kropka pl"],
        ),
        ("mail to siedemdziesiąt dwa małpa wp kropka pl", ["siedemdziesiąt dwa małpa wp kropka pl"]),
        ("ist klaus bindestrich meyer at web punkt de", ["klaus bindestrich meyer at web punkt de"]),
        ("I bought five at amazon dot com", ["five at amazon dot com"]),
    ],
)
def test_dictated_emails_are_found(text: str, expected: list[str]) -> None:
    assert _emails(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Poprawka jest w wersji 4.03.",
        "Wejdź na voltpunkt.pl i zaloguj się.",
        "Wejdź na www.voltpunkt.pl i zaloguj się.",
        "Proszę podać datę. Data. Piętnasty marca.",
        "Zapłata. Dziękuję. Rata. Tak.",
        "Das kommt später. Wir melden uns.",
        "that is. Ok, Kot at home. Yes.",
        "Оплата пакету. Дякую. Інтернет працює. Так.",
        "Plik v2.4.1 i raport.final.pdf, m.in.w, np.ul.Długa",
        "Proszę wejść na www.firma.com albo allegro.com.pl.",
        "małpa w zoo",
    ],
)
def test_ordinary_text_is_not_an_email(text: str) -> None:
    assert _emails(text) == []


@pytest.mark.parametrize("unit", ["at", "a.", "a-", "-a", ".a", "1.1x", "1-1a", "at ", "a kropka ", "1 ", "1,"])
def test_patterns_stay_fast_on_long_adversarial_turns(unit: str) -> None:
    text = unit * (50_000 // len(unit))
    started = time.monotonic()
    _emails(text)
    _numbers(text)
    assert time.monotonic() - started < 2.0
