"""Dates of birth in every language, and the dates that stay readable (ported from the cloud's tests)."""

import time

import pytest

from aftertalk.pii.rules.date_of_birth import find


def _dates(text: str) -> list[str]:
    return [text[hit.start : hit.end] for hit in find(text)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Urodziłem się 12 maja 1985 roku w Krakowie.", ["12 maja 1985 roku"]),
        ("Data urodzenia: 12.05.1985.", ["12.05.1985"]),
        ("Data urodzenia 1985-05-12, tak.", ["1985-05-12"]),
        ("Jestem rocznik 1985.", ["1985"]),
        ("My date of birth is 12/05/1985.", ["12/05/1985"]),
        ("I was born on May 12th, 1985 in Leeds.", ["May 12th, 1985"]),
        ("Born on the 12th of May 1985.", ["12th of May 1985"]),
        ("Ich bin am 12. Mai 1985 geboren.", ["12. Mai 1985"]),
        ("Mein Geburtsdatum ist der 12.05.1985.", ["12.05.1985"]),
        ("Я народився 12 травня 1985 року.", ["12 травня 1985 року"]),
        ("Дата народження 12.05.1985.", ["12.05.1985"]),
        ("Дата рождения 12 мая 1985 года.", ["12 мая 1985 года"]),
        ("Data urodzenia 12 05 1985.", ["12 05 1985"]),
        ("Data urodzenia 12,05,1985, tak.", ["12,05,1985"]),
        ("Geburtsdatum 12 05 85.", ["12 05 85"]),
        ("Data urodzenia 12051985.", ["12051985"]),
        ("Date of birth 19850512.", ["19850512"]),
        ("Date of birth: 1985-05-12T00:00.", ["1985-05-12T00:00"]),
        ("Jestem rocznik 85.", ["85"]),
        ("Rok urodzenia: 85.", ["85"]),
        ("Urodzony w 1985 roku.", ["1985 roku"]),
        ("Jahrgang 85, ja.", ["85"]),
        ("I was born in '85.", ["'85"]),
        ("Рік народження 85.", ["85"]),
        ("Urodziłem się 12 maja.", ["12 maja"]),
        ("I was born on May 12th.", ["May 12th"]),
        ("Urodziłem się dwunastego maja 1985 roku.", ["dwunastego maja 1985 roku"]),
        (
            "Urodziłem się dwunastego maja tysiąc dziewięćset osiemdziesiątego piątego roku.",
            ["dwunastego maja tysiąc dziewięćset osiemdziesiątego piątego roku"],
        ),
        ("Я народився 12 травня вісімдесят п'ятого року.", ["12 травня вісімдесят п'ятого року"]),
        ("Ich bin am zwölften Mai 1985 geboren.", ["zwölften Mai 1985"]),
        ("Geboren am zwölften Mai neunzehnhundertfünfundachtzig.", ["zwölften Mai neunzehnhundertfünfundachtzig"]),
        ("Born on the twelfth of May nineteen eighty-five.", ["twelfth of May nineteen eighty-five"]),
        ("Urodziłem się dwanaście maja 1985.", ["dwanaście maja 1985"]),
        ("I was born May twelve, 1985.", ["May twelve, 1985"]),
        ("Data urodzenia, " + "chwileczkę, " * 8 + "12.05.1985.", ["12.05.1985"]),
    ],
)
def test_dates_of_birth_are_found(text: str, expected: list[str]) -> None:
    assert _dates(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Urodziłem się 12 maja 1985, a umowę podpisałem 3 czerwca 2024.", ["12 maja 1985"]),
        ("Rocznik 85, zamówienie z 12 maja 2024.", ["85"]),
        ("12 maja 1985 się urodziłem.", ["12 maja 1985"]),
        ("Urodzony 12.05.1985, żona urodzona 14.06.1987.", ["12.05.1985", "14.06.1987"]),
        ("Numer 12051985, tak się urodziłem.", []),
        ("Data urodzenia, numer klienta 99887766.", []),
        ("Data urodzenia z umowy: 12.05.1985.", ["12.05.1985"]),
        ("Data urodzenia? 12 maja 1985.", ["12 maja 1985"]),
    ],
)
def test_one_birth_word_announces_one_date(text: str, expected: list[str]) -> None:
    assert _dates(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Faktura z 15 marca 2024 roku, termin płatności 29.03.2024.",
        "The delivery is planned for May 12th, 2025.",
        "Der Termin ist am 12. Mai 2025 um 10 Uhr.",
        "Замовлення від 12 травня 2025 року.",
        "W 2023 kupiłem u państwa pralkę.",
        "Data urodzenia się zgadza, wizyta 12.05.2025.",
        "Urodziłem się w Krakowie, umowa z 12.05.2024.",
        "Date of birth confirmed, the delivery is on 12/05/2025.",
        "Urodziłem się w Krakowie, a mam 2000 złotych długu.",
        "Born in Warsaw, I moved here in 2015.",
        "Data urodzenia potwierdzona, dziękuję. Przelew wyślemy 15 maja.",
        "Date of birth confirmed. The refund goes out on May 12.",
    ],
)
def test_other_dates_stay(text: str) -> None:
    assert _dates(text) == []


@pytest.mark.parametrize(
    "unit", ["12 ", "1,", "1985-", "urodz ", "rocznik ", "12 maja ", "dwunastego ", "twenty-", "1"]
)
def test_a_hostile_50k_turn_is_scanned_in_linear_time(unit: str) -> None:
    text = ("data urodzenia " + unit * 50000)[:50000]
    started = time.perf_counter()
    _dates(text)
    assert time.perf_counter() - started < 1.0
