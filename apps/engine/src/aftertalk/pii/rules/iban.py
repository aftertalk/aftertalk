"""Bank account numbers: IBAN of any country (ISO 13616: country length + ISO 7064 mod 97-10) and the Polish NRB.

The same checksum for every country, so an invoice or order number that merely starts with two letters is not taken
for an account.
"""

import re

from aftertalk.pii.rules.base import Hit, PatternRule, context_words, pattern

# Total IBAN length per country (SWIFT IBAN registry). A country missing here is not an IBAN.
IBAN_LENGTHS: dict[str, int] = {
    "AD": 24, "AE": 23, "AL": 28, "AT": 20, "AZ": 28, "BA": 20, "BE": 16, "BG": 22, "BH": 22, "BR": 29,
    "BY": 28, "CH": 21, "CR": 22, "CY": 28, "CZ": 24, "DE": 22, "DK": 18, "DO": 28, "EE": 20, "EG": 29,
    "ES": 24, "FI": 18, "FO": 18, "FR": 27, "GB": 22, "GE": 22, "GI": 23, "GL": 18, "GR": 27, "GT": 28,
    "HR": 21, "HU": 28, "IE": 22, "IL": 23, "IQ": 23, "IS": 26, "IT": 27, "JO": 30, "KW": 30, "KZ": 20,
    "LB": 28, "LC": 32, "LI": 21, "LT": 20, "LU": 20, "LV": 21, "MC": 27, "MD": 24, "ME": 22, "MK": 19,
    "MR": 27, "MT": 31, "MU": 30, "NL": 18, "NO": 15, "PK": 24, "PL": 28, "PS": 29, "PT": 25, "QA": 29,
    "RO": 24, "RS": 22, "SA": 24, "SC": 31, "SE": 24, "SI": 19, "SK": 24, "SM": 27, "ST": 25, "SV": 28,
    "TL": 23, "TN": 24, "TR": 26, "UA": 29, "VA": 22, "VG": 24, "XK": 20,
}  # fmt: skip


def normalize_iban(iban: str) -> str:
    """Without spaces and hyphens, in upper case."""
    return iban.replace(" ", "").replace("-", "").upper().strip()


def validate_iban(iban: str) -> bool:
    """An IBAN of a known country with the right length and a valid mod-97 checksum."""
    cleaned = normalize_iban(iban)
    if len(cleaned) < 15 or not cleaned.isascii() or not cleaned.isalnum():
        return False
    if IBAN_LENGTHS.get(cleaned[:2]) != len(cleaned) or not cleaned[2:4].isdigit():
        return False
    rearranged = cleaned[4:] + cleaned[:4]
    numeric = "".join(char if char.isdigit() else str(ord(char) - ord("A") + 10) for char in rearranged)
    return int(numeric) % 97 == 1


def iban_entity_type(iban: str) -> str | None:
    """The cloud's label: POLISH_IBAN for a valid Polish account, IBAN_CODE for any other valid IBAN, else None."""
    if not validate_iban(iban):
        return None
    return "POLISH_IBAN" if normalize_iban(iban).startswith("PL") else "IBAN_CODE"


def validate_polish_iban_checksum(iban: str) -> bool:
    """A Polish IBAN, or an NRB (its 26 digits without "PL"), with a valid checksum."""
    cleaned = normalize_iban(iban)
    if cleaned.isdigit() and len(cleaned) == 26:
        cleaned = "PL" + cleaned
    if not cleaned.startswith("PL") or not cleaned[2:].isdigit():
        return False
    return validate_iban(cleaned)


_CONTEXT = context_words(
    "iban",
    "konto",
    "konta",
    "numer konta",
    "nr konta",
    "rachunek",
    "rachunku",
    "numer rachunku",
    "bankowy",
    "przelew",
    "wpłata",
    "bank",
    "account",
    "kontonummer",
    "überweisung",
    "рахунок",
    "рахунку",
)

POLISH_RULE = PatternRule(
    "IBAN",
    (
        pattern(r"\bPL[\s]?\d{2}[\s]?\d{4}[\s]?\d{4}[\s]?\d{4}[\s]?\d{4}[\s]?\d{4}[\s]?\d{4}\b", 0.9),
        pattern(r"\bPL\d{26}\b", 0.9),
        pattern(r"\b\d{2}[\s]\d{4}[\s]\d{4}[\s]\d{4}[\s]\d{4}[\s]\d{4}[\s]\d{4}\b", 0.6),  # NRB
        pattern(r"\b\d{26}\b", 0.3),
    ),
    validate_polish_iban_checksum,
    _CONTEXT,
)

# Any country, letters in the account part too ("GB29 NWBK 6016 1331 9268 19"): the country and check digits, then
# characters with at most one space or hyphen before each. A pass of a valid IBAN sets the score to 1.0, as the
# generic IBAN recognizer of the cloud did.
_WRITTEN = re.compile(r"(?<![\w])[A-Z]{2}\d{2}(?:[ \-]?[A-Z0-9]){11,30}(?![\w])", re.IGNORECASE)
_GENERIC_RULE = PatternRule("IBAN", (), validate_iban, _CONTEXT, checked_score=1.0)


def find(text: str) -> list[Hit]:
    """Polish IBANs and NRBs, and written IBANs of any country."""
    hits = POLISH_RULE.find(text)
    for match in _WRITTEN.finditer(text):
        written = match.group()
        # The longest stretch that ends before a separator and is a valid IBAN ("DE89 3704 ... 00 1234" keeps the IBAN).
        ends = [len(written)] + [i for i in range(len(written) - 1, 14, -1) if written[i] in " -"]
        for end in ends:
            if validate_iban(written[:end]):
                hits.append(_GENERIC_RULE.hit(text, match.start(), match.start() + end, 1.0))
                break
    return hits
