"""The checks behind the rules: PESEL, NIP, REGON, IBAN, ID card, card, German and Ukrainian tax numbers, phone plans."""

from datetime import date

import pii_fakes as fake
import pytest

from aftertalk.pii.rules.foreign_ids import is_payment_card, luhn_valid, validate_german_tax_id, validate_rnokpp
from aftertalk.pii.rules.iban import iban_entity_type, validate_iban, validate_polish_iban_checksum
from aftertalk.pii.rules.id_card import validate_polish_id_card
from aftertalk.pii.rules.nip import normalize_nip, validate_nip_checksum
from aftertalk.pii.rules.pesel import plausible_pesel_birth_date, validate_pesel_checksum, validate_pesel_date
from aftertalk.pii.rules.phone import classify_phone, is_international_phone, validate_polish_phone
from aftertalk.pii.rules.regon import normalize_regon, validate_regon, validate_regon_9, validate_regon_14

PESEL = fake.pesel("850314", "2345")
NIP = fake.nip("734512")
REGON = fake.regon9()


@pytest.mark.parametrize("pesel", [fake.pesel(), PESEL, fake.pesel("030215", "4321"), fake.pesel("441231", "0001")])
def test_valid_pesel_checksum(pesel: str) -> None:
    assert validate_pesel_checksum(pesel) is True


def test_pesel_checksum_handles_whitespace() -> None:
    assert validate_pesel_checksum(f"  {PESEL}  ") is True


@pytest.mark.parametrize(
    "pesel",
    [
        PESEL[:-1] + str((int(PESEL[-1]) + 1) % 10),  # wrong check digit
        "12345678901",
        "00000000000",
        "11111111111",
        PESEL[:-1],
        PESEL + "1",
        PESEL[:-1] + "a",
        f"{PESEL[:2]}-{PESEL[2:]}",
        "",
        "   ",
    ],
)
def test_invalid_pesel_checksum(pesel: str) -> None:
    assert validate_pesel_checksum(pesel) is False


@pytest.mark.parametrize(
    ("birth", "valid"),
    [("850314", True), ("022708", True), ("901231", True), ("850014", False), ("851314", False), ("850300", False)],
)
def test_pesel_date(birth: str, valid: bool) -> None:
    assert validate_pesel_date(fake.pesel(birth, "1234")) is valid


def test_a_plausible_birth_date_is_a_real_day_in_1900_to_2099() -> None:
    assert plausible_pesel_birth_date(PESEL)
    assert not plausible_pesel_birth_date(fake.pesel("850231", "1234"))  # 31 February
    assert not plausible_pesel_birth_date(fake.pesel("858314", "1234"))  # the 1800s


def test_normalize_nip() -> None:
    assert normalize_nip("734-512-00-07") == normalize_nip(" 734 512 00 07 ") == normalize_nip("734.512.00.07")


@pytest.mark.parametrize(
    "nip", [NIP, fake.nip(), f"{NIP[:3]}-{NIP[3:6]}-{NIP[6:8]}-{NIP[8:]}", fake.spaced(NIP, 3, 3, 2, 2)]
)
def test_valid_nip_checksum(nip: str) -> None:
    assert validate_nip_checksum(nip) is True


@pytest.mark.parametrize(
    "nip",
    [NIP[:-1] + str((int(NIP[-1]) + 1) % 10), "1234567890", "0000000000", "9999999999", NIP[:-1], NIP + "1", ""],
)
def test_invalid_nip_checksum(nip: str) -> None:
    assert validate_nip_checksum(nip) is False


def test_regon() -> None:
    assert normalize_regon(f" {REGON[:3]}-{REGON[3:6]} {REGON[6:]} ") == REGON
    assert validate_regon_9(REGON) and validate_regon(f"{REGON[:3]}-{REGON[3:6]}-{REGON[6:]}")
    assert validate_regon_14(fake.regon14(REGON)) and validate_regon(fake.regon14(REGON))
    assert not validate_regon_9("123456789")
    assert not validate_regon_9("000000000")
    assert not validate_regon_14("12345678912345")
    assert not validate_regon("12345")
    assert not validate_regon("")


def test_iban() -> None:
    polish = fake.iban("PL", "1020304050607080901011121314"[:24])
    german = fake.iban("DE", "210501700012345678")
    british = fake.iban("GB", "QHTR59036172840396")
    assert validate_iban(polish) and validate_iban(german) and validate_iban(british)
    assert validate_polish_iban_checksum(polish) and validate_polish_iban_checksum(polish[2:])
    assert iban_entity_type(polish) == "POLISH_IBAN"
    assert iban_entity_type(german) == "IBAN_CODE"
    assert iban_entity_type(german[:-1] + "0" if german[-1] != "0" else german[:-1] + "1") is None
    assert not validate_iban("XX" + german[2:])  # no such country
    assert not validate_polish_iban_checksum(german)


def test_polish_id_card() -> None:
    assert validate_polish_id_card(fake.id_card())
    assert validate_polish_id_card(fake.id_card("KMT", "29384").lower())
    card = fake.id_card()
    assert not validate_polish_id_card(card[:3] + str((int(card[3]) + 1) % 10) + card[4:])
    assert not validate_polish_id_card("AOT" + card[3:])  # O is never used in a series
    assert not validate_polish_id_card(card[:-1])


def test_payment_card() -> None:
    card = fake.luhn_card()
    assert luhn_valid(card) and is_payment_card(card)
    assert not luhn_valid(card[:-1] + str((int(card[-1]) + 1) % 10))
    assert not is_payment_card(fake.luhn_card("9"))  # no card scheme starts with 9


def test_german_tax_id() -> None:
    assert validate_german_tax_id(fake.german_tax_id("4719382651"))
    assert not validate_german_tax_id(fake.german_tax_id("4719382650"))  # no digit repeats
    assert not validate_german_tax_id("0" + fake.german_tax_id("4719382651")[1:])


def test_rnokpp() -> None:
    days = (date(1985, 3, 14) - date(1899, 12, 31)).days
    body = f"{days:05d}1234"
    weights = (-1, 5, 7, 9, 4, 6, 10, 5, 7)
    number = body + str(sum(int(c) * w for c, w in zip(body, weights, strict=True)) % 11 % 10)
    assert validate_rnokpp(number, today=date(2026, 1, 1))
    assert not validate_rnokpp("00001" + number[5:], today=date(2026, 1, 1))  # born in 1900


@pytest.mark.parametrize(
    ("digits", "international", "context", "expected"),
    [
        ("48600123456", True, False, True),
        ("380441234567", True, False, True),
        ("4915123456789", True, False, True),
        ("12125550123", True, False, True),
        ("999123456", True, False, False),  # no such country code here
        ("48100123456", True, False, False),  # no Polish prefix 10
        ("0501234567", False, False, True),  # Ukrainian mobile
        ("015123456789", False, False, True),  # German mobile
        ("0441234567", False, False, True),  # a Ukrainian landline (Kyiv)
        ("02079460018", False, False, False),  # a landline of another plan needs a phone word
        ("02079460018", False, True, True),
        ("380501234567", False, False, False),  # a country code said without the plus needs a phone word
        ("380501234567", False, True, True),
    ],
)
def test_classify_phone(digits: str, international: bool, context: bool, expected: bool) -> None:
    assert classify_phone(digits, international, context) is expected


def test_polish_phone_plan() -> None:
    assert validate_polish_phone("+48 600 123 456") and validate_polish_phone("0048600123456")
    assert not validate_polish_phone("391234567")
    assert is_international_phone("48221234567")
