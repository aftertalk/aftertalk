"""NIP, the Polish tax number: 10 digits, the last a check digit (weights 6 5 7 2 3 4 5 6 7, sum mod 11)."""

from aftertalk.pii.rules.base import PatternRule, context_words, pattern

_WEIGHTS = (6, 5, 7, 2, 3, 4, 5, 6, 7)


def normalize_nip(nip: str) -> str:
    return nip.replace("-", "").replace(" ", "").replace(".", "").strip()


def validate_nip_checksum(nip: str) -> bool:
    """The weighted sum of the first nine digits mod 11 is the last digit (a sum giving 10 is never valid)."""
    nip = normalize_nip(nip)
    if len(nip) != 10 or not nip.isdigit() or len(set(nip)) == 1:
        return False
    check = sum(int(nip[i]) * weight for i, weight in enumerate(_WEIGHTS)) % 11
    return check != 10 and check == int(nip[9])


RULE = PatternRule(
    "NIP",
    (
        pattern(r"\b\d{3}-\d{3}-\d{2}-\d{2}\b", 0.7),
        pattern(r"\b\d{3}-\d{2}-\d{2}-\d{3}\b", 0.7),
        pattern(r"\b\d{10}\b", 0.3),
        pattern(r"\b\d{3}\s\d{3}\s\d{2}\s\d{2}\b", 0.6),
        pattern(r"\b\d{3}\.\d{3}\.\d{2}\.\d{2}\b", 0.7),
        pattern(r"\b\d{3}\.\d{2}\.\d{2}\.\d{3}\b", 0.7),
        pattern(r"\b\d(?:\s\d){9}\b", 0.3),  # dictated digit by digit
    ),
    validate_nip_checksum,
    context_words(
        "nip",
        "nr nip",
        "numer nip",
        "identyfikacji podatkowej",
        "podatkowy",
        "faktura",
        "vat",
        "tax",
        "steuernummer",
        "податковий",
    ),
)
