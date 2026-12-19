"""What a run of digits dictated or split by speech-to-text is, as the cloud's spoken-number recognizers decided it.

The labels are the cloud's (PESEL, POLISH_PHONE, GERMAN_TAX_ID, ...); `TYPES` maps them to the contract's. ID_NUMBER,
the cloud's label for any other long number (a customer, policy or account number dictated in a call), stays
ID_NUMBER: a long dictated number in a support call is almost always an identifier. The number rules keep amounts,
dates, years, counting lists, codes and order or case numbers out of it.
"""

import re

from aftertalk.api.contract import PiiType
from aftertalk.pii.rules.foreign_ids import is_payment_card, validate_german_tax_id, validate_rnokpp
from aftertalk.pii.rules.iban import iban_entity_type
from aftertalk.pii.rules.nip import validate_nip_checksum
from aftertalk.pii.rules.pesel import plausible_pesel_birth_date, validate_pesel_checksum, validate_pesel_date
from aftertalk.pii.rules.phone import classify_phone, has_phone_context, validate_polish_phone

GENERIC = "ID_NUMBER"
GERMAN_TAX_ID = "GERMAN_TAX_ID"
UKRAINIAN_TAX_ID = "UKRAINIAN_TAX_ID"

# The cloud's labels -> the contract's types. A tax number of another country is a tax number (NIP); a document
# number of any country is an ID card.
TYPES: dict[str, PiiType | None] = {
    "PESEL": "PESEL",
    "NIP": "NIP",
    GERMAN_TAX_ID: "NIP",
    UKRAINIAN_TAX_ID: "NIP",
    "POLISH_IBAN": "IBAN",
    "IBAN_CODE": "IBAN",
    "POLISH_PHONE": "PHONE",
    "PHONE_NUMBER": "PHONE",
    "CREDIT_CARD": "CREDIT_CARD",
    "POLISH_ID_CARD": "ID_CARD",
    "POLISH_PASSPORT": "ID_CARD",
    "ID_DOCUMENT_NUMBER": "ID_CARD",
    GENERIC: "ID_NUMBER",
}

# Labels accepted on a checksum: proof enough that the joined digits are one number.
CHECKSUM_TYPES = frozenset({"PESEL", "NIP", "POLISH_IBAN", "IBAN_CODE", "CREDIT_CARD", GERMAN_TAX_ID, UKRAINIAN_TAX_ID})

# Words that announce a tax number, for a 10- or 11-digit number that two countries' checksums both fit.
_UA_TAX_CONTEXT = re.compile(r"(?:рнокпп|іпн|ідентифікаційн|податков|rnokpp|україн|ukrai[nń])\w*", re.IGNORECASE)
_DE_TAX_CONTEXT = re.compile(r"(?:steuer|idnr|identifikationsnummer|deutsch|german|niemieck|німецьк)\w*", re.IGNORECASE)
_TAX_CONTEXT_WINDOW = 60


def tax_id(digits: str, before: str) -> str | None:
    """PESEL/NIP, German Steuer-ID or Ukrainian RNOKPP for a checksum-valid 10/11-digit number.

    When two countries' checksums fit, a tax word before the number decides, else the Polish number wins. (The cloud
    also let the call language decide; rules here know no language.)
    """
    context = before[-_TAX_CONTEXT_WINDOW:]
    candidates: list[str] = []
    if len(digits) == 11:
        if validate_pesel_checksum(digits) and validate_pesel_date(digits):
            candidates.append("PESEL")
        if validate_german_tax_id(digits):
            candidates.append(GERMAN_TAX_ID)
        preferred = GERMAN_TAX_ID if _DE_TAX_CONTEXT.search(context) else "PESEL"
    elif len(digits) == 10:
        if validate_nip_checksum(digits):
            candidates.append("NIP")
        if validate_rnokpp(digits):
            candidates.append(UKRAINIAN_TAX_ID)
        preferred = UKRAINIAN_TAX_ID if _UA_TAX_CONTEXT.search(context) else "NIP"
        if re.search(r"\bnip\b", context, re.IGNORECASE):
            preferred = "NIP"
    else:
        return None
    if not candidates:
        return None
    return preferred if preferred in candidates else candidates[0]


def plausible_tax_id(digits: str, before: str) -> str | None:
    """`tax_id`, but a PESEL only with a real 1900-2099 birth date: a Polish landline such as "48 61 ..." (month 61)
    can pass the PESEL checksum."""
    found = tax_id(digits, before)
    return found if found is not None and (found != "PESEL" or plausible_pesel_birth_date(digits)) else None


def checksum_label(digits: str, before: str) -> str | None:
    """The label of a run of digits that passes a checksum on its own (tax number, payment card, Polish account), else
    None. The mandatory stage accepts a stretch of digits on this alone."""
    found = plausible_tax_id(digits, before)
    if found is not None:
        return found
    if is_payment_card(digits):
        return "CREDIT_CARD"
    if len(digits) == 26:
        return iban_entity_type(f"PL{digits}")
    return None


def classify(digits: str, lead: str, before: str = "") -> str:
    """The cloud's label for `digits`; `lead` is what was said in front ("PL", "+", "plus", "00"), `before` the text
    before the number."""
    country = lead.strip() if re.fullmatch(r"[A-Z]{1,2}", lead.strip()) else ""
    if len(country) == 2:  # "PL 61 1090 ...", "DE 89 3704 ...", "UA 21 3223 ..."
        return iban_entity_type(f"{country}{digits}") or GENERIC
    if len(digits) == 26 and not country and iban_entity_type(f"PL{digits}"):
        return "POLISH_IBAN"
    if country:  # one letter in front: a foreign VAT or document ID, not a number that can be checked
        return GENERIC
    phone_lead = bool(lead.strip())  # "+", "plus", "плюс", "00"
    phone_context = has_phone_context(before, len(before))
    if not phone_lead:
        # A checksum-valid PESEL or tax number is never read as a phone number: "48 0..." is a PESEL of someone born
        # in 1948 before it is "+48" and nine digits. A PESEL must carry a real 1900-2099 birth date to win, so a
        # Polish landline such as "48 61 ..." (month 61) stays a phone.
        found = plausible_tax_id(digits, before)
        if found is not None:
            return found
    local = digits
    for code in ("0048", "48"):
        if local.startswith(code) and len(local) == len(code) + 9:
            local = local[len(code) :]
            phone_lead = True
            break
    if phone_lead and len(local) == 9 and validate_polish_phone(local):
        return "POLISH_PHONE"
    if lead.strip() and classify_phone(digits, international=True, context=phone_context):
        return "PHONE_NUMBER"  # "+380 44 123 45 67", "plus 49 151 ..."
    found = tax_id(digits, before)
    if found is not None:
        return found
    if is_payment_card(digits):
        return "CREDIT_CARD"
    if len(local) == 9 and validate_polish_phone(local):
        return "POLISH_PHONE"
    if classify_phone(digits, international=False, context=phone_context):
        return "PHONE_NUMBER"  # "050 123 45 67", "0151 23456789", "380 50 ..." after a phone word
    if len(digits) == 10 and digits.startswith("0") and validate_polish_phone(digits[1:]):
        return "POLISH_PHONE"  # "0 600 700 800", the old Polish trunk prefix
    return GENERIC
