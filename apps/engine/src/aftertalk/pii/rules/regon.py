"""REGON, the Polish business registry number: 9 digits (a company) or 14 (its local unit), each with a check digit."""

from aftertalk.pii.rules.base import PatternRule, context_words, pattern

_WEIGHTS_9 = (8, 9, 2, 3, 4, 5, 6, 7)
_WEIGHTS_14 = (2, 4, 8, 5, 0, 9, 7, 3, 6, 1, 2, 4, 8)


def normalize_regon(regon: str) -> str:
    return regon.replace("-", "").replace(" ", "").strip()


def _check_digit(digits: str, weights: tuple[int, ...]) -> int:
    return sum(int(digit) * weight for digit, weight in zip(digits, weights, strict=False)) % 11 % 10


def validate_regon_9(regon: str) -> bool:
    if len(regon) != 9 or not regon.isdigit() or len(set(regon)) == 1:
        return False
    return _check_digit(regon[:8], _WEIGHTS_9) == int(regon[8])


def validate_regon_14(regon: str) -> bool:
    """A valid 9-digit base and its own check digit over the first 13."""
    if len(regon) != 14 or not regon.isdigit() or not validate_regon_9(regon[:9]):
        return False
    return _check_digit(regon[:13], _WEIGHTS_14) == int(regon[13])


def validate_regon(regon: str) -> bool:
    regon = normalize_regon(regon)
    if len(regon) == 9:
        return validate_regon_9(regon)
    return len(regon) == 14 and validate_regon_14(regon)


RULE = PatternRule(
    "REGON",
    (
        pattern(r"\b\d{14}\b", 0.5),
        pattern(r"\b\d{9}\b", 0.3),
        pattern(r"\b\d{3}-\d{3}-\d{3}\b", 0.5),
    ),
    validate_regon,
    context_words(
        "regon",
        "nr regon",
        "numer regon",
        "rejestr",
        "działalność",
        "firma",
        "przedsiębiorstwo",
        "spółka",
        "company",
        "firmen",
        "компанія",
    ),
)
