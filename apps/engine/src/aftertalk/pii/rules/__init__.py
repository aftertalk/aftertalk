"""Pattern rules for personal data: identifiers with checksums, phones, accounts, addresses, e-mail and web addresses.

Ported from the cloud service's recognizers, without Presidio or spaCy. Every rule runs on every text whatever its
language: a Ukrainian or English speaker can dictate a Polish PESEL or phone number, and masking by language would
leak it. Checksums, number plans and context words keep the rules from masking order numbers, amounts and dates.
Any other long number is a generic ID_NUMBER; after an order, invoice or case word it stays readable, as a phone-shaped
number does. The mandatory stage (`mandatory.py`) adds checksum-valid identifiers in forms the other rules miss.
"""

import re
from collections.abc import Callable

from aftertalk.api.contract import PiiType
from aftertalk.pii.rules import (
    credit_card,
    date_of_birth,
    email,
    foreign_ids,
    iban,
    id_card,
    mandatory,
    nip,
    number_words,
    pesel,
    phone,
    postal_code,
    regon,
    spoken,
    street,
    web,
)
from aftertalk.pii.rules.base import Hit
from aftertalk.pii.rules.context import BARE, order_announcement
from aftertalk.pii.rules.phone import is_mobile_number
from aftertalk.pii.spans import THRESHOLD, Span

_RULES: tuple[Callable[[str], list[Hit]], ...] = (
    pesel.RULE.find,
    nip.RULE.find,
    regon.RULE.find,
    id_card.RULE.find,
    credit_card.RULE.find,
    iban.find,
    phone.find,
    postal_code.find,
    foreign_ids.find,
    email.find,
    web.find_urls,
    web.find_ip_addresses,
    date_of_birth.find,
    street.find,
    spoken.find_numbers,
    spoken.find_emails,
    number_words.find,
    mandatory.find,
)
# Numbers accepted on their shape or a number plan, not on a checksum: after an order, invoice or case word they are
# that order's number, not personal data.
_NOT_AFTER_ORDER_WORD = frozenset({"PHONE", "ID_NUMBER"})
# A number written with a country prefix is a phone number even after an order word.
_INTERNATIONAL_PREFIX = re.compile(r"\(?\s?(?:\+|00|plus\b|плюс\b)", re.IGNORECASE)


def _is_order_number(text: str, hit: Hit) -> bool:
    """ "Numer zamówienia 123456789": a phone-shaped or generic number after an order word is the order's number. A
    mobile number right after a bare order word ("zamówienie 602 340 567") is still a phone: only a number word
    ("numer zamówienia 602 340 567") makes it the order's."""
    if hit.type not in _NOT_AFTER_ORDER_WORD or _INTERNATIONAL_PREFIX.match(text, hit.start, hit.end):
        return False
    announcement = order_announcement(text, hit.start)
    if announcement is None:
        return False
    digits = "".join(char for char in text[hit.start : hit.end] if char.isdigit())
    return not (announcement == BARE and is_mobile_number(digits))


def analyze(text: str) -> list[Span]:
    """Every rule match at or above THRESHOLD, as character offsets into `text`, in order. Spans may overlap."""
    best: dict[tuple[int, int, PiiType], float] = {}
    for rule in _RULES:
        for hit in rule(text):
            if hit.score < THRESHOLD or _is_order_number(text, hit):
                continue
            key = (hit.start, hit.end, hit.type)
            best[key] = max(best.get(key, 0.0), hit.score)
    return [Span(start, end, kind, min(1.0, score), "rule") for (start, end, kind), score in sorted(best.items())]


__all__ = ["analyze"]
