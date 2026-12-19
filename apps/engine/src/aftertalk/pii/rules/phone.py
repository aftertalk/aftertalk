"""Phone numbers: Polish ones by their number plan, and those of other countries by a small table of number plans.

A Polish number has nine digits after "+48" and starts with a mobile or area prefix. A number written with a country
code ("+380 44 123 45 67", "0049 151 ...") is a phone number outright when the country code and the length of the
national number fit. A national-format number ("050 123 45 67", "030 1234567") is also the shape of an order number,
so the written-phone rule takes it only after a phone word (a North American number written "(415) 555-2671" is
taken without one); `classify_phone` also accepts Ukrainian numbers and German
mobiles alone, as the cloud did. The cloud used python-phonenumbers for this; the table here is coarser (lengths and a
few prefixes, not every country's full plan).
"""

import re
from collections.abc import Callable

from aftertalk.pii.rules.base import Hit, PatternRule, context_words, pattern
from aftertalk.pii.rules.context import PHONE_WORDS, lead
from aftertalk.pii.rules.units import is_amount_or_time

MOBILE_PREFIXES = frozenset({"45", "50", "51", "53", "57", "60", "66", "69", "72", "73", "78", "79", "88"})
# Area codes (not exhaustive, as in the cloud).
LANDLINE_PREFIXES = frozenset(
    "12 13 14 15 16 17 18 22 23 24 25 29 32 33 34 41 42 43 44 46 48 52 54 55 56 58 59 61 62 63 65 67 68 71 74 75 76 "
    "77 81 82 83 84 85 86 87 89 91 94 95".split()
)
VALID_PREFIXES = MOBILE_PREFIXES | LANDLINE_PREFIXES


def normalize_phone(phone: str) -> str:
    """The nine national digits: separators and a "+48", "0048" or "48" country code removed."""
    cleaned = phone.replace(" ", "").replace("-", "").replace("(", "").replace(")", "")
    if cleaned.startswith("+48"):
        return cleaned[3:]
    if cleaned.startswith("0048"):
        return cleaned[4:]
    if cleaned.startswith("48") and len(cleaned) == 11:
        return cleaned[2:]
    return cleaned


def validate_polish_phone(phone: str) -> bool:
    cleaned = normalize_phone(phone)
    return len(cleaned) == 9 and cleaned.isdigit() and cleaned[:2] in VALID_PREFIXES


def _is_amount(text: str, hit: Hit) -> bool:
    return is_amount_or_time(text, hit.end)


POLISH_RULE = PatternRule(
    "PHONE",
    (
        pattern(r"\+48[\s-]?\d{3}[\s-]?\d{3}[\s-]?\d{3}\b", 0.85),
        pattern(r"\b0048[\s-]?\d{3}[\s-]?\d{3}[\s-]?\d{3}\b", 0.85),
        pattern(r"\(48\)[\s-]?\d{3}[\s-]?\d{3}[\s-]?\d{3}\b", 0.85),
        pattern(r"\b\d{3}[\s-]\d{3}[\s-]\d{3}\b", 0.5),
        pattern(r"\b[4-8]\d{8}\b", 0.3),
    ),
    validate_polish_phone,
    context_words(
        "telefon",
        "tel",
        "nr tel",
        "numer telefonu",
        "zadzwoń",
        "kontakt",
        "mobile",
        "komórka",
        "komórkowy",
        "stacjonarny",
        "phone",
        "handy",
        "rufnummer",
        "телефон",
        "телефону",
    ),
)

# Ukrainian codes after the trunk 0: area codes and mobile operators.
_UA_CODES = frozenset(
    {f"{n}" for n in (*range(31, 40), *range(41, 49), *range(50, 58), *range(61, 70), 73, 77, 89, *range(91, 100))}
)
# Country calling code -> shortest and longest national number. Codes are prefix-free, so one at most fits.
_NATIONAL_LENGTHS: dict[str, tuple[int, int]] = {
    "1": (10, 10), "7": (10, 10), "20": (8, 10), "27": (9, 9), "30": (10, 10), "31": (9, 9), "32": (8, 9),
    "33": (9, 9), "34": (9, 9), "36": (8, 9), "39": (6, 11), "40": (9, 9), "41": (9, 9), "43": (4, 13),
    "44": (9, 10), "45": (8, 8), "46": (7, 10), "47": (8, 8), "48": (9, 9), "49": (6, 13), "55": (10, 11),
    "61": (9, 9), "81": (9, 10), "90": (10, 10), "91": (10, 10), "351": (9, 9), "352": (4, 11), "353": (7, 9),
    "354": (7, 9), "355": (8, 9), "356": (8, 8), "357": (8, 8), "358": (5, 12), "359": (7, 9), "370": (8, 8),
    "371": (8, 8), "372": (7, 8), "373": (8, 8), "374": (8, 8), "375": (9, 9), "380": (9, 9), "381": (8, 9),
    "382": (8, 8), "385": (8, 9), "386": (8, 8), "387": (8, 8), "389": (8, 8), "420": (9, 9), "421": (9, 9),
    "423": (7, 9), "972": (8, 9), "995": (9, 9),
}  # fmt: skip

PHONE_CONTEXT = re.compile(rf"(?:{PHONE_WORDS})", re.IGNORECASE)
PHONE_CONTEXT_WINDOW = 40


# Ukrainian mobile operator codes after the trunk 0.
_UA_MOBILE = frozenset({"39", "50", "63", "66", "67", "68", "73", "91", "92", "93", "94", "95", "96", "97", "98", "99"})


def is_mobile_number(digits: str) -> bool:
    """A mobile number by its number plan: Polish (with or without 48), German "01[5-7]...", Ukrainian "0[mobile] ..."."""
    local = digits
    for code in ("0048", "48"):
        if local.startswith(code) and len(local) == len(code) + 9:
            local = local[len(code) :]
    if len(local) == 9 and local[:2] in MOBILE_PREFIXES:
        return True
    return _german_mobile(digits) or (len(digits) == 10 and digits[0] == "0" and digits[1:3] in _UA_MOBILE)


def has_phone_context(text: str, start: int) -> bool:
    """A phone word stands shortly before `start`."""
    return PHONE_CONTEXT.search(lead(text, start, PHONE_CONTEXT_WINDOW)) is not None


def _national_fits(code: str, national: str) -> bool:
    low, high = _NATIONAL_LENGTHS[code]
    if not low <= len(national) <= high or national[0] == "0":
        return False
    if code == "48":
        return national[:2] in VALID_PREFIXES
    if code == "380":
        return national[:2] in _UA_CODES
    if code == "1":
        return national[0] >= "2" and national[3] >= "2"
    return True


def is_international_phone(digits: str) -> bool:
    """`digits` (country code first, no "+"/"00") fit a country's number plan."""
    for size in (1, 2, 3):
        code = digits[:size]
        if code in _NATIONAL_LENGTHS:
            return _national_fits(code, digits[size:])
    return False


def _ukrainian(digits: str) -> bool:
    return len(digits) == 10 and digits[0] == "0" and digits[1:3] in _UA_CODES


def _german_mobile(digits: str) -> bool:
    return len(digits) in (11, 12) and digits[:2] == "01" and digits[2] in "567"


def _national_landline(digits: str) -> bool:
    """A trunk 0 and a national number of a German, British or French length ("030 1234567", "020 7946 0018")."""
    return 7 <= len(digits) <= 12 and digits[0] == "0" and digits[1] != "0"


def classify_phone(digits: str, international: bool, context: bool) -> bool:
    """Whether a joined digit run is a phone number outside the Polish number plan.

    `international`: the run was introduced by "+", "plus" or "00". `context`: a phone word stands before it. A
    Ukrainian number ("050 123 45 67") or a German mobile ("0151 ...") is accepted on its own; landlines of other
    plans vary in length and would swallow order numbers, so they need the phone word.
    """
    if international:
        return is_international_phone(digits)
    if not digits.startswith("0"):
        # "380 50 123 45 67" / "49 151 ..." said without the plus: only with a phone word.
        return context and len(digits) >= 11 and is_international_phone(digits)
    return _ukrainian(digits) or _german_mobile(digits) or (context and _national_landline(digits))


INTERNATIONAL_SCORE = 0.75
CONTEXT_SCORE = 0.7
_SEPARATORS = " -./()"
# "+380 44 123 45 67", "(+49) 151 2345 6789", "0049-30-1234567": seven to seventeen digits after "+" or "00".
_INTERNATIONAL = re.compile(r"(?<![\w+])\(?(?:\+|00)(?:[ \-./()]{0,2}\d){7,17}(?![\w])")
# "050 123 45 67", "(030) 1234567" after a phone word.
_NATIONAL = re.compile(r"(?<![\w+])\(?0(?:[ \-./()]{0,2}\d){6,11}(?![\w])")
# "212 555 0123", "(212) 555-0123" after a phone word.
_NANP = re.compile(r"(?<![\w+])\(?[2-9]\d{2}\)?[ \-.]?[2-9]\d{2}[ \-.]?\d{4}(?![\w])")
# "(415) 555-2671": the area code in brackets and the hyphen are a shape of their own, a phone without a phone word.
_NANP_WRITTEN = re.compile(r"(?<![\w+(])\([2-9]\d{2}\) ?[2-9]\d{2}-\d{4}(?![\w]|-\d)")


def _longest(written: str, valid: Callable[[str], bool]) -> int:
    """The length of the longest stretch of `written`, ending before a separator, whose digits are `valid`."""
    ends = [len(written)] + [i for i in range(len(written) - 1, 0, -1) if written[i] in _SEPARATORS]
    for end in ends:
        digits = "".join(char for char in written[:end] if char.isdigit())
        if digits and valid(digits):
            return end
    return 0


def _international(digits: str) -> bool:
    """Digits of a number written with "+" (country code first) or "00" (then the country code)."""
    return is_international_phone(digits)


def find_written(text: str) -> list[Hit]:
    """Phone numbers of any country written with a country code, and national ones after a phone word."""
    hits: list[Hit] = []
    for match in _INTERNATIONAL.finditer(text):
        written = match.group()
        plus = "+" in written
        end = _longest(written, _international if plus else lambda digits: _international(digits[2:]))
        if end:
            hits.append(Hit(match.start(), match.start() + end, "PHONE", INTERNATIONAL_SCORE))
    for match in _NANP_WRITTEN.finditer(text):
        if not is_amount_or_time(text, match.end()):
            hits.append(Hit(match.start(), match.end(), "PHONE", CONTEXT_SCORE))
    for regex, valid in (
        (_NATIONAL, lambda digits: classify_phone(digits, international=False, context=True)),
        (_NANP, lambda digits: len(digits) == 10),
    ):
        for match in regex.finditer(text):
            if not has_phone_context(text, match.start()) or is_amount_or_time(text, match.end()):
                continue
            end = _longest(match.group(), valid)
            if end:
                hits.append(Hit(match.start(), match.start() + end, "PHONE", CONTEXT_SCORE))
    return hits


def find(text: str) -> list[Hit]:
    """Polish phone numbers (not amounts: "120 000 000 zł") and written phone numbers of any country."""
    return [hit for hit in POLISH_RULE.find(text) if not _is_amount(text, hit)] + find_written(text)
