"""PESEL, the Polish personal number: 11 digits, YYMMDD birth date (century in the month), serial and check digit."""

from datetime import date

from aftertalk.pii.rules.base import PatternRule, context_words, pattern

_WEIGHTS = (1, 3, 7, 9, 1, 3, 7, 9, 1, 3)


def normalize_pesel(pesel: str) -> str:
    """Without the spaces of digits dictated one by one or split in two groups."""
    return pesel.replace(" ", "").strip()


def validate_pesel_checksum(pesel: str) -> bool:
    """The check digit is (10 - weighted sum mod 10) mod 10; a run of one digit is never a PESEL."""
    pesel = normalize_pesel(pesel)
    if len(pesel) != 11 or not pesel.isdigit() or len(set(pesel)) == 1:
        return False
    total = sum(int(pesel[i]) * weight for i, weight in enumerate(_WEIGHTS))
    return (10 - total % 10) % 10 == int(pesel[10])


def validate_pesel_date(pesel: str) -> bool:
    """Month 1-12 in any century encoding (01-12, 21-32, 41-52, 61-72, 81-92) and day 1-31."""
    pesel = normalize_pesel(pesel)
    if len(pesel) != 11 or not pesel.isdigit():
        return False
    month = int(pesel[2:4]) % 20 or 20
    day = int(pesel[4:6])
    return 1 <= month <= 12 and 1 <= day <= 31


def plausible_pesel_birth_date(pesel: str) -> bool:
    """A real calendar date of birth in 1900-2099 (months 01-12 and 21-32).

    Stricter than `validate_pesel_date`: a number is read as a PESEL ahead of a phone number ("48 61 ...") only when
    this holds.
    """
    pesel = normalize_pesel(pesel)
    if len(pesel) != 11 or not pesel.isdigit():
        return False
    year, month, day = int(pesel[0:2]), int(pesel[2:4]), int(pesel[4:6])
    if 1 <= month <= 12:
        year += 1900
    elif 21 <= month <= 32:
        year, month = year + 2000, month - 20
    else:
        return False
    try:
        date(year, month, day)
    except ValueError:
        return False
    return True


def _check(text: str) -> bool:
    return validate_pesel_checksum(text) and validate_pesel_date(text)


RULE = PatternRule(
    "PESEL",
    (
        pattern(r"\b\d{11}\b", 0.3),
        pattern(r"\b\d(?:\s\d){10}\b", 0.3),  # dictated digit by digit
        pattern(r"\b\d{5}\s\d{6}\b", 0.3),  # split in two by speech-to-text
        pattern(r"\b\d{6}\s\d{5}\b", 0.3),
    ),
    _check,
    context_words(
        "pesel",
        "numer pesel",
        "nr pesel",
        "identyfikacyjny",
        "dowód osobisty",
        "tożsamość",
        "personal number",
        "identification number",
        "identifikationsnummer",
        "ідентифікаційний",
    ),
)
