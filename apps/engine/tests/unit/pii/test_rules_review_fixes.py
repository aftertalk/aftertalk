"""Findings of the review of the rule port: each one masked where it should be, readable where it should be."""

import pii_fakes as fake
import pytest

from aftertalk.pii.rules import analyze

PESEL = fake.pesel()  # 92071509876
CARD = fake.luhn_card()
IBAN_PL = fake.iban("PL", "109010140000071219812875")  # PL34 1090 1014 0000 0712 1981 2875
ID_CARD = fake.id_card("ABA", "00000")  # ABA300000
PASSPORT = fake.passport()  # KZ2407152
PL_DIGITS = "zero jeden dwa trzy cztery pięć sześć siedem osiem dziewięć".split()


def words(digits: str) -> str:
    return " ".join(PL_DIGITS[int(d)] for d in digits)


def _found(text: str) -> list[tuple[str, str]]:
    return [(text[span.start : span.end], span.type) for span in analyze(text)]


def _types(text: str) -> set[str]:
    return {span.type for span in analyze(text)}


def _left(text: str) -> str:
    covered = [False] * len(text)
    for span in analyze(text):
        for i in range(span.start, span.end):
            covered[i] = True
    return "".join(char for char, hidden in zip(text, covered, strict=True) if not hidden)


# 1. An ellipsis inside a written number is a pause, not its end.
@pytest.mark.parametrize(
    ("text", "kind"),
    [
        (f"PESEL {PESEL[:2]} {PESEL[2:4]}... {PESEL[4:6]} {PESEL[6:8]} {PESEL[8:]}", "PESEL"),
        (f"PESEL {PESEL[:4]}…{PESEL[4:]}", "PESEL"),
        ("telefon 602... 340... 567", "PHONE"),
        ("telefon 602 … 340 … 567", "PHONE"),
    ],
)
def test_an_ellipsis_inside_a_number_keeps_it_one_number(text: str, kind: str) -> None:
    assert kind in _types(text)
    assert not any(char.isdigit() for char in _left(text))


def test_an_ellipsis_between_amounts_keeps_them_amounts() -> None:
    assert _found("Kosztowało 120... 150 zł.") == []


# 2. An order word vetoes a number only when the number is that order's.
@pytest.mark.parametrize(
    "text",
    [
        "Umowę proszę na 602 340 567.",
        "SMS z umową na 602340567.",
        "Przesyłka na 602 340 567, to mój numer.",
        "Bestellung an 0151 23456789",
        "договір на 095 123 45 67",
        "zamówienie 602 340 567 dotarło",  # a mobile right after a bare order word is still a phone
    ],
)
def test_a_phone_after_an_order_word_is_still_a_phone(text: str) -> None:
    assert "PHONE" in _types(text), _found(text)


@pytest.mark.parametrize(
    "text",
    [
        # The cloud's own tests: an order's number named by a number word or right after its order word.
        "Numer zamówienia 123456789.",
        "Numer zamówienia to 2024 0012 3456.",
        "Dzwonię w sprawie zgłoszenia 987654321.",
        "Bestellnummer 4500123456.",
        "Замовлення номер 4500123456 від 15.03.2026.",
        "Your order number is 4500123456 and ticket 987654321.",
        "Zamówienie 030 1234567.",
        "Order 030 1234567 was shipped.",
        "faktura nr 123456789",
        "numer zamówienia 602 340 567",  # a mobile named as the order's number by "numer"
        "Proszę podać numer zamówienia.\nTak, 602340567.",
    ],
)
def test_an_order_number_named_as_such_stays_readable(text: str) -> None:
    assert _found(text) == []


# 3. An account number read in fours with a thousand word.
def test_an_account_read_with_thousand_words_is_masked_whole() -> None:
    spoken = (
        "trzydzieści cztery, tysiąc dziewięćdziesiąt, tysiąc czternaście, zero zero zero zero, "
        "zero siedemset dwanaście, tysiąc dziewięćset osiemdziesiąt jeden, dwa tysiące osiemset siedemdziesiąt pięć"
    )
    assert IBAN_PL == "PL34109010140000071219812875"
    text = f"Numer konta {spoken}. Dziękuję."
    assert (spoken, "IBAN") in _found(text)


@pytest.mark.parametrize(
    "text",
    [
        "Na koncie mam tysiąc dwieście złotych.",
        "Mam tysiąc dziewięćdziesiąt, tysiąc czternaście, zero zero zero zero problemów.",  # no account word
        "Kupiłem dwa tysiące osiemset sztuk.",
    ],
)
def test_thousand_words_outside_an_account_stay_amounts(text: str) -> None:
    assert _found(text) == []


# 4. A document series read letter by letter, without "jak".
@pytest.mark.parametrize(
    "text",
    [
        f"dowód A B A {words(ID_CARD[3:])}. Dziękuję.",
        f"dowód a b a {ID_CARD[3:]}. Dziękuję.",
        f"paszport k z {words(PASSPORT[2:])}. Dziękuję.",
    ],
)
def test_a_series_read_letter_by_letter_is_masked_with_its_digits(text: str) -> None:
    assert "ID_CARD" in _types(text)
    assert _left(text).replace(" ", "") in {"dowód.Dziękuję.", "paszport.Dziękuję."}, _left(text)


@pytest.mark.parametrize(
    "text",
    [
        f"Mój numer to a b a {ID_CARD[3:]}.",  # no document word
        f"dowód a b a {(int(ID_CARD[3]) + 1) % 10}{ID_CARD[4:]}.",  # wrong check digit
        f"dowód, opłata a b a {ID_CARD[3:]} złotych",
    ],
)
def test_letters_and_digits_without_a_document_stay_readable(text: str) -> None:
    assert "a b a" in _left(text)


# 5. Quantities with units and count nouns.
@pytest.mark.parametrize(
    "text",
    [
        "licznik 123 456 789 kWh",
        "123 456 789 litrów",
        "1 500 000 000 rekordów",
        "384 400 000 metrów",
        "999 999 999 bajtów",
        "12 345 678 901 obserwujących",
        "Polska ma 38 000 000 mieszkańców",
    ],
)
def test_quantities_stay_readable(text: str) -> None:
    assert _found(text) == []


# 6. No bridging over an expiry date.
@pytest.mark.parametrize(
    ("text", "value", "kind"),
    [
        ("Numer dowodu ABC123458 ważny do 2030.", "ABC123458", "ID_CARD"),
        (f"Karta {fake.spaced(CARD, 4, 4, 4, 4)} ważna do 12/27", fake.spaced(CARD, 4, 4, 4, 4), "CREDIT_CARD"),
    ],
)
def test_an_expiry_date_is_not_part_of_the_number(text: str, value: str, kind: str) -> None:
    found = _found(text)
    assert (value, kind) in found or kind in _types(text)
    assert all("20" not in part and "12/" not in part for part, _ in found if "ważn" in part), found
    assert not any("ważn" in part for part, _ in found), found


# 7. A serial number is not a document.
def test_a_serial_number_is_an_id_number() -> None:
    assert _types("Serial number SN 123456789") == {"ID_NUMBER"}
    assert "ID_CARD" in _types("Seria i numer dowodu ABC 123456")


# 8. A company's birthday or a birthday sale is no date of birth.
@pytest.mark.parametrize(
    "text",
    [
        "Na urodziny firmy 15 maja robimy promocję.",
        "Birthday sale ends on May 12.",
        "Urodziny sklepu 3 czerwca 2025, zapraszamy.",
    ],
)
def test_a_company_birthday_is_no_date_of_birth(text: str) -> None:
    assert _found(text) == []


def test_a_persons_birthday_is_still_a_date_of_birth() -> None:
    assert ("12 maja 1985", "DATE_TIME") in _found("Urodziłem się 12 maja 1985.")
    assert ("May 12, 1985", "DATE_TIME") in _found("My birthday is May 12, 1985.")


# 9. Opening hours.
@pytest.mark.parametrize(
    "text", ["Godziny 8 16 9 17 10 18", "Öffnungszeiten 8 16 9 17 10 18", "Opening hours 9 17 10 18 10 14"]
)
def test_opening_hours_stay_readable(text: str) -> None:
    assert _found(text) == []
