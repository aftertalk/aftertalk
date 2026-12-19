"""German and Ukrainian identifiers, and the payment-card checksum.

Tax numbers carry a check digit, so they are accepted on the checksum alone (by the spoken-number rule):
- German Steuer-ID: 11 digits, ISO 7064 mod 11,10.
- Ukrainian RNOKPP (formerly ІПН): 10 digits, the first five the holder's birth date counted in days, then a check digit.

Document numbers have no usable checksum when read aloud, and "two letters + six digits" or "nine characters" is also
the shape of invoice, order and product numbers. They count only with a document word shortly before them:
- German Personalausweis / Reisepass: 9 characters from a restricted alphabet (+ check digit).
- Ukrainian passport: old booklet "АВ 123456", ID card (9 digits), foreign passport "FA 123456".

Every pattern is bounded, so a long adversarial turn cannot make the regex engine backtrack.
"""

import re
from collections import Counter
from datetime import date

from aftertalk.pii.rules.base import Hit
from aftertalk.pii.rules.context import lead

_RNOKPP_WEIGHTS = (-1, 5, 7, 9, 4, 6, 10, 5, 7)
_RNOKPP_EPOCH = date(1899, 12, 31)
# Nobody alive was born before 1910; the day count also cannot lie in the future.
_RNOKPP_MIN_DAYS = (date(1910, 1, 1) - _RNOKPP_EPOCH).days


def validate_german_tax_id(number: str) -> bool:
    """German Steuer-ID: 11 digits, no leading zero, the digit-repetition rule and the check digit."""
    if len(number) != 11 or not number.isdigit() or number[0] == "0":
        return False
    # In the first ten digits exactly one digit occurs twice or three times, the others at most once.
    counts = sorted(Counter(number[:10]).values(), reverse=True)
    if counts[0] not in (2, 3) or any(count != 1 for count in counts[1:]):
        return False
    product = 10
    for char in number[:10]:
        total = (int(char) + product) % 10 or 10
        product = (total * 2) % 11
    return (11 - product) % 10 == int(number[10])


def validate_rnokpp(number: str, today: date | None = None) -> bool:
    """Ukrainian RNOKPP: 10 digits, a plausible birth-date part and the check digit."""
    if len(number) != 10 or not number.isdigit():
        return False
    days = int(number[:5])
    if not _RNOKPP_MIN_DAYS <= days <= ((today or date.today()) - _RNOKPP_EPOCH).days:
        return False
    checksum = sum(int(char) * weight for char, weight in zip(number[:9], _RNOKPP_WEIGHTS, strict=True))
    return checksum % 11 % 10 == int(number[9])


def luhn_valid(number: str) -> bool:
    """The Luhn checksum of payment card numbers."""
    if not number.isdigit() or not number.isascii():
        return False
    total = 0
    for index, char in enumerate(reversed(number)):
        digit = int(char)
        if index % 2 == 1:
            digit = digit * 2 - 9 if digit > 4 else digit * 2
        total += digit
    return total % 10 == 0


def is_payment_card(number: str) -> bool:
    """13-19 digits with a card-scheme prefix (Visa, Mastercard, Amex, Maestro...) and a valid Luhn sum."""
    return 13 <= len(number) <= 19 and number[0] in "23456" and luhn_valid(number)


# Words that announce an identity document, in Polish, English, German and Ukrainian.
DOCUMENT_CONTEXT = re.compile(
    r"(?:dow[oó]d|paszport|seri[aię](?!l)|dokument|legitymacj"
    r"|passport|identity\s+card|id[\s\-]card|document"
    r"|personalausweis|ausweis|reisepass|passnummer|pass[\s\-]?nr|dokument"
    r"|паспорт|посвідчен|документ|сері[яюї]|id[\s\-]?картк|айді[\s\-]?картк)\w*",
    re.IGNORECASE,
)
DOCUMENT_CONTEXT_WINDOW = 40

# German ID card / passport: a letter then 8 characters from the document alphabet (no vowels, no B D Q S), at least
# four of them digits, and an optional check digit. Characters may be spaced by speech-to-text.
_DE_ALPHABET = "CFGHJKLMNPRTVWXYZ"
_GERMAN_DOCUMENT = re.compile(rf"(?<![\w])[{_DE_ALPHABET}](?:\s?[{_DE_ALPHABET}0-9]){{8}}(?:\s?\d)?(?![\w])")
_GERMAN_DOCUMENT_MIN_DIGITS = 4
# Nine characters and the optional check digit.
GERMAN_DOCUMENT_MAX_LENGTH = 10
# A number word between a document series and its digits ("seria ABC numer 123458", "серії МЕ номер 123456").
NUMBER_WORD = r"(?:\s?(?i:numer|nr\.?|номер|nummer|number|no\.?|№)(?=[\s\d]))?"
# Ukrainian booklet passport: two Cyrillic capitals + six digits ("АВ 123456", "АВ № 12 34 56", "МЕ номер 123456").
_UA_PASSPORT = re.compile(rf"(?<![\w])[А-ЩЬЮЯЄІЇҐ]{{2}}{NUMBER_WORD}\s?\d(?:\s?\d){{5}}(?![\w])")
# Ukrainian foreign passport: two Latin capitals + six digits ("FA 123456").
_UA_FOREIGN_PASSPORT = re.compile(rf"(?<![\w])[A-Z]{{2}}{NUMBER_WORD}\s?\d(?:\s?\d){{5}}(?![\w])")
# Ukrainian ID card: nine digits, only ever with a Ukrainian document word before it.
_UA_ID_CARD = re.compile(r"(?<![\w+])\d(?:[ \-]?\d){8}(?![\w])")
_UA_DOCUMENT_WORD = re.compile(r"(?:паспорт|посвідчен|id[\s\-]?картк|айді[\s\-]?картк)\w*", re.IGNORECASE)

DOCUMENT_SCORE = 0.9


def is_german_document_number(candidate: str) -> bool:
    """A German ID card or passport number as written: the document format with at least four digits."""
    return (
        _GERMAN_DOCUMENT.fullmatch(candidate) is not None
        and sum(char.isdigit() for char in candidate) >= _GERMAN_DOCUMENT_MIN_DIGITS
    )


def has_document_context(text: str, start: int, pattern: re.Pattern[str] = DOCUMENT_CONTEXT) -> bool:
    """A document word stands within the window before `start`."""
    return pattern.search(lead(text, start, DOCUMENT_CONTEXT_WINDOW)) is not None


def find(text: str) -> list[Hit]:
    """German and Ukrainian identity-document numbers after a document word."""
    spans: list[tuple[int, int]] = [
        match.span()
        for match in _GERMAN_DOCUMENT.finditer(text)
        if is_german_document_number(match.group()) and has_document_context(text, match.start())
    ]
    for regex in (_UA_PASSPORT, _UA_FOREIGN_PASSPORT):
        spans.extend(match.span() for match in regex.finditer(text) if has_document_context(text, match.start()))
    spans.extend(
        match.span()
        for match in _UA_ID_CARD.finditer(text)
        if has_document_context(text, match.start(), _UA_DOCUMENT_WORD)
    )
    return [Hit(start, end, "ID_CARD", DOCUMENT_SCORE) for start, end in spans]
