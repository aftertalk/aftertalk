"""Polish ID card (dowód osobisty): three letters of the series, then six digits, the first a check digit.

The Polish passport check (two letters, seven digits) is here too; the mandatory stage uses it.
"""

from aftertalk.pii.rules.base import PatternRule, context_words, pattern

# The series never uses O or Q.
_SERIES_LETTERS = "ABCDEFGHIJKLMNPRSTUVWXYZ"
_WEIGHTS = (7, 3, 1, 0, 7, 3, 1, 7, 3)  # 0 at the check digit


def normalize_id_card(id_card: str) -> str:
    return id_card.replace(" ", "").upper().strip()


def char_to_value(char: str) -> int:
    """Digits as themselves, letters A=10 ... Z=35."""
    return int(char) if char.isdigit() else ord(char) - ord("A") + 10


def validate_polish_id_card(id_card: str) -> bool:
    """Three series letters and six digits whose weighted sum mod 10 is the check digit (the fourth character)."""
    clean = normalize_id_card(id_card)
    if len(clean) != 9 or not clean[3:].isdigit() or not clean[3:].isascii():
        return False
    if any(char not in _SERIES_LETTERS for char in clean[:3]):
        return False
    total = sum(char_to_value(char) * weight for char, weight in zip(clean, _WEIGHTS, strict=True))
    return total % 10 == int(clean[3])


def validate_polish_passport(passport: str) -> bool:
    """A Polish passport number "AB1234567": two series letters and seven digits whose weighted sum (weights 7, 3, 9,
    1, 7, 3, 1, 7, 3; A=10 ... Z=35) is divisible by 10."""
    clean = normalize_id_card(passport)
    if len(clean) != 9 or not (clean[:2].isascii() and clean[:2].isalpha() and clean[2:].isdigit()):
        return False
    if not clean[2:].isascii():
        return False
    weights = (7, 3, 9, 1, 7, 3, 1, 7, 3)
    return sum(char_to_value(char) * weight for char, weight in zip(clean, weights, strict=True)) % 10 == 0


RULE = PatternRule(
    "ID_CARD",
    (
        pattern(r"\b[A-Z]{3}\s\d{6}\b", 0.7),
        pattern(r"\b[A-Z]{3}\d{6}\b", 0.6),
    ),
    validate_polish_id_card,
    context_words(
        "dowód",
        "dowodu",
        "dowód osobisty",
        "nr dowodu",
        "numer dowodu",
        "seria",
        "dokument tożsamości",
        "tożsamość",
        "id card",
        "identity card",
        "ausweis",
        "personalausweis",
        "посвідчення",
        "паспорт",
    ),
)
