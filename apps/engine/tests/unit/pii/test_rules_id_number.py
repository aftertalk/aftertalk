"""Generic ID numbers (a customer, policy or account number) and the smaller gaps found against the cloud."""

import pytest

from aftertalk.pii.rules import analyze


def _found(text: str) -> list[tuple[str, str]]:
    return [(text[span.start : span.end], span.type) for span in analyze(text)]


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("Festnetz 030 1234567.", "030 1234567"),
        ("Мій телефон 380 50 123 45 67.", "380 50 123 45 67"),
        ("Telefon 600 12345 678.", "600 12345 678"),
        ("Meine Ladekarte hat die Nummer VP-4471-2290.", "VP-4471-2290"),
        ("Numer karty to VP-4471-2290.", "VP-4471-2290"),
        ("My card number is VP-4471-2290.", "VP-4471-2290"),
        ("Kundennummer 4471 2290.", "4471 2290"),
        ("numer klienta to 583021", "583021"),
        ("Numer klienta 123456789012", "123456789012"),
        ("PESEL 92071509870, chyba źle.", "92071509870"),  # a wrong check digit: still a number to hide
        (
            "My number is zero seven seven, uh, zero zero nine, like, zero zero one two three.",
            "zero seven seven, uh, zero zero nine, like, zero zero one two three",
        ),
        ("My number is o seven seven o o nine o o one two three.", "o seven seven o o nine o o one two three"),
        (
            "It is nought seven seven nought nought nine nought nought one two three.",
            "nought seven seven nought nought nine nought nought one two three",
        ),
        (
            "P L dwa zero dwa sześć, zero zero osiem jeden pięć dwa",
            "P L dwa zero dwa sześć, zero zero osiem jeden pięć dwa",
        ),
    ],
)
def test_long_or_announced_numbers_are_masked(text: str, value: str) -> None:
    assert any(found == value and kind in {"ID_NUMBER", "PHONE"} for found, kind in _found(text)), _found(text)


@pytest.mark.parametrize(
    "text",
    [
        "faktura FV/2024/05/00123",
        "FV/2025/03/117",
        "numer sprawy 2024 0512 3344",
        "Aktenzeichen 2024 0512 3344",
        "1 2 3 4 5 6 7 8 9 10 11",
        "kod produktu SKU-1234567890",
        "XQ12.ABCD.5713.2290.4468.03",
        "zamówienie 600100200",
        "faktura nr 123456789",
        "Order number 123456789012 shipped.",
        "Kwota 1 250 000 000 zł.",
        "Spotkanie 15.03.2026 o 14:30.",
        "w latach 2019 2020 2021 2022 2023",
        "Mamy 120 000 000 sztuk.",
    ],
)
def test_codes_order_numbers_amounts_and_lists_are_no_id_numbers(text: str) -> None:
    assert _found(text) == []


@pytest.mark.parametrize(
    ("text", "value", "kind"),
    [
        ("My number is (415) 555-2671.", "(415) 555-2671", "PHONE"),
        ("Ich wohne in 10115 Berlin.", "10115", "POSTAL_CODE"),
        ("Proszę wysłać na 10115 Berlin.", "10115", "POSTAL_CODE"),
        ("Please send it to 10115 Berlin.", "10115", "POSTAL_CODE"),
        ("Надішліть на 01001 Київ, будь ласка.", "01001", "POSTAL_CODE"),
        ("My address is 5 Long Street, 10115 Berlin.", "10115", "POSTAL_CODE"),
    ],
)
def test_us_phones_and_postcodes_before_a_city_are_masked(text: str, value: str, kind: str) -> None:
    assert (value, kind) in _found(text)


@pytest.mark.parametrize(
    "text",
    [
        "Wir haben 10115 Kunden gewonnen.",
        "Bestellung 54321 ist da.",
        "Das kostet 12345 Euro.",
        "Mam auto rocznik 2019.",
        "Samochód, rocznik 2019, przebieg 80 tysięcy.",
        "Urodziłem się, model 2019.",
        "Version 10.2.3.4 ist installiert.",
        "Zainstalowana wersja 1.0.0.12.",
    ],
)
def test_cities_cars_models_and_versions_stay_readable(text: str) -> None:
    assert _found(text) == []


def test_a_birth_year_and_an_ip_address_are_still_found() -> None:
    assert ("85", "DATE_TIME") in _found("Jestem rocznik 85.")
    assert ("192.168.1.10", "IP_ADDRESS") in _found("Router 192.168.1.10.")
