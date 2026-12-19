"""E-mail, web and IP addresses, postal codes and streets (ported from the cloud's rule-gap tests)."""

import time
import unicodedata

import pytest

from aftertalk.pii.rules import email, postal_code, spoken, street, web


def emails(text: str) -> list[str]:
    return [text[hit.start : hit.end] for hit in [*email.find(text), *spoken.find_emails(text)]]


def streets(text: str) -> list[str]:
    return [text[hit.start : hit.end] for hit in street.find(text)]


def postal(text: str) -> list[str]:
    return [text[hit.start : hit.end] for hit in postal_code.find(text)]


@pytest.mark.parametrize(
    ("text", "address"),
    [
        ("lucjan kropka bednarek małpa bednarek myślnik instalacje kropka pl", None),
        ("proszę na tomek podkreślnik lis osiemdziesiąt pięć małpa gmail kropka com", 2),
        ("na mail jan kropka nowak dwadzieścia dwa małpa wp kropka pl", 2),
        ("write to peter nineteen ninety at gmail dot com", 2),
        ("my email is seun.adeyemi@fastmail.example", 3),
        ("adres biuro@kowalex-pol.plp", 1),
        ("(jan.kowalski+test@firma.pl)", None),
        (unicodedata.normalize("NFD", "to zażółć@firma.pl"), 1),
        ("a" * 70 + "@firma.pl", None),
        ("jan@a.b.c.d.e.f.g.h.i.j.k.pl", None),
        ("jan@192.168.1.10", None),
    ],
)
def test_email_is_masked_whole(text: str, address: int | None) -> None:
    expected = text.strip("()") if address is None else " ".join(text.split()[address:])
    assert expected in emails(text)


@pytest.mark.parametrize("text", ["nas na @sklep", "cena @ 5 zł", "@", "a@b", "jan@", "@firma.pl", "5@2.50"])
def test_no_email(text: str) -> None:
    assert emails(text) == []


def test_web_and_ip_addresses() -> None:
    text = "Wejdź na https://sklep.example.com/koszyk, firma.pl albo 10.0.0.12 lub fe80::1."
    urls = {text[hit.start : hit.end] for hit in web.find_urls(text)}
    assert {"https://sklep.example.com/koszyk", "firma.pl"} <= urls
    assert [text[hit.start : hit.end] for hit in web.find_ip_addresses(text)] == ["10.0.0.12", "fe80::1"]
    assert web.find_urls("umowa.pdf i v2.4.1") == []
    assert web.find_ip_addresses("wersja 1.2.3.400") == []


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("Adres: Długa 5, 00-950 Warszawa", "00-950"),
        ("PLZ 10115 Berlin", "10115"),
        ("Postleitzahl 10115", "10115"),
        ("індекс 01001, Київ", "01001"),
        ("kod pocztowy osiemdziesiąt, dwieście trzydzieści dwa", "osiemdziesiąt, dwieście trzydzieści dwa"),
        ("kod pocztowy to zero dwa pięć siedem siedem", "zero dwa pięć siedem siedem"),
        ("Postleitzahl eins null eins eins fünf", "eins null eins eins fünf"),
        (
            "Proszę podać kod pocztowy.\nTrzydzieści jeden, sto dwadzieścia trzy.",
            "Trzydzieści jeden, sto dwadzieścia trzy",
        ),
        ("Lichfield, WS13 6QT.", "WS13 6QT"),
        ("SW1A 1AA", "SW1A 1AA"),
        ("my postcode is sw1a1aa", "sw1a1aa"),
    ],
)
def test_postal_code(text: str, code: str) -> None:
    assert postal(text) == [code]


@pytest.mark.parametrize(
    "text",
    [
        "Kosztuje 10-150 zł.",
        "Numer zamówienia 10115.",
        "ISO 27001",
        "Zapłaciłem 12345 złotych.",
        "kod rabatowy jeden dwa trzy cztery pięć",
        "kod pocztowy dwadzieścia pięćset złotych",
        "Galaxy S24 8GB",
        "order AB1 2CD",
        "ws13 6qt",
        "a BMW X5 3TD and",
        "a Golf R32 5DR",
        "Mam model H7 5SL od roku",
        "X-WS13 6QT",
    ],
)
def test_no_postal_code(text: str) -> None:
    assert postal(text) == []


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("ulica Obrońców Westerplatte 40", "Obrońców Westerplatte"),
        ("przy ul. 3 Maja", "3 Maja"),
        ("na ulicy generała maczka osiemnaście", "generała maczka"),
        ("in der Bahnhofstraße in Delmenhorst", "Bahnhofstraße"),
        ("wohne im Fliederweg 17", "Fliederweg"),
        ("Fliederweg 17, 04177 Leipzig", "Fliederweg"),
        ("It's 42 Hawthorn Crescent, Lichfield", "Hawthorn Crescent"),
        ("вулиця Лесі Українки 5", "Лесі Українки"),
        ("os. Złotego Wieku 3", "Złotego Wieku"),
        ("na ulicy polnej dwadzieścia pięć mieszkania trzy", "polnej"),
    ],
)
def test_street(text: str, name: str) -> None:
    assert streets(text) == [name]


@pytest.mark.parametrize(
    "text",
    [
        "na ulicy było zimno o dwunastej",
        "plac budowy jest zamknięty",
        "Der Arbeitsplatz 3 ist frei",
        "auf der Bundesstraße",
        "Galaxy 24",
        "Mamy pakiet Monitoring 24h",
        "Versandweg 2 Tage",
        "4 Centre Court tickets",
        "Na naszym osiedlu Orange położył światłowód",
        "Na ulicy mieszka sto osób",
    ],
)
def test_no_street(text: str) -> None:
    assert streets(text) == []


@pytest.mark.parametrize(
    "text",
    [
        "@" * 50_000,
        "a." * 25_000 + "@",
        "a" * 50_000 + "@b.pl",
        "dwa małpa wp kropka pl " * 2_000,
        "jan kropka " * 4_500,
        "ul. Aa Bb Cc Dd " * 3_000,
        "a" * 50_000 + "straße",
        "1 Aa " * 10_000,
        "WS13 6Q " * 6_000,
        "kod pocztowy " * 3_800,
        "zero siedem, " * 3_800,
        "1.1." * 12_500,
    ],
    ids=lambda text: text[:12],
)
def test_hostile_text_is_fast(text: str) -> None:
    started = time.perf_counter()
    emails(text)
    streets(text)
    postal(text)
    web.find_urls(text)
    web.find_ip_addresses(text)
    assert time.perf_counter() - started < 5
