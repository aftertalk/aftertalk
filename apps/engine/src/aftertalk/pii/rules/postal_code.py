"""Postal codes: Polish "NN-NNN", five bare digits in an address, British postcodes and codes said in words.

German and Ukrainian postal codes are five bare digits, which is also an order number, a price or a standard ("ISO
27001"). They count only with an address word (in Polish, English, German or Ukrainian) shortly before or after, and
never after an order/invoice word or before a currency or unit. The cloud also took them beside a place name its
language model found; rules here have no model, so a capitalised word right after the code takes its place, when a
word of direction or a comma stands before the code and the name ends the phrase ("Proszę wysłać na 10115 Berlin.").
"""

import re

from aftertalk.pii.rules.base import Hit, PatternRule, context_words, pattern
from aftertalk.pii.rules.context import ORDER_WORDS, lead
from aftertalk.pii.rules.number_words import may_start, spoken_digits, tokens
from aftertalk.pii.rules.units import is_amount_or_time

# Five digits standing alone: not part of a longer number, a decimal, a date or an "NN-NNN" code.
_FIVE_DIGITS = re.compile(r"(?<![\w\-+/.,:])(?<!\d\s)\d{5}(?![\w\-/]|[.,:]\d|\s\d)")
# Words that announce or surround an address.
_ADDRESS_CONTEXT = re.compile(
    r"(?<!\w)(?:kod\w*\s+pocztow\w*|adres\w*|ulic\w*|ul\.|zamieszka\w*|miejscowoś\w*"
    r"|postal\s+code|postcode|zip(?:\s+code)?|address\w*|street"
    r"|plz|postleitzahl\w*|\w*stra(?:ß|ss)e|str\.|wohnhaft|wohne|adresse|anschrift"
    r"|індекс\w*|вул\.|вулиц\w*|адрес\w*|проспект\w*|просп\.|м\.\s?(?=[А-ЯЄІЇҐ])|місто|місті)",
    re.IGNORECASE,
)
# Words that make the five digits an order, invoice, article or standard number instead.
_NOT_AN_ADDRESS_BEFORE = re.compile(
    rf"(?:{ORDER_WORDS}|kunden\w*|рахун\w*|seiten?|pages?|stron\w*|ref|modell?|model\w*|raum|room|section"
    r"|sal[aięy]|zimmer|pok[oó]j\w*|iso|din|nr|no|№)"
    r"[\s.:]{0,3}(?:\w+[\s.:]{1,3})?$",
    re.IGNORECASE,
)
# Without an address word: the code after a word of direction ("na", "to", "nach", "на") or a comma, then a capitalised
# place name that ends the phrase ("Proszę wysłać na 10115 Berlin.", "Надішліть на 01001 Київ, будь ласка."). "Wir
# haben 10115 Kunden gewonnen" has no such word before the code; "in 10115 Fällen ..." does not end at the name.
_PLACE_BEFORE = re.compile(r"(?:(?<!\w)(?:na|do|w|we|to|in|into|nach|an|at|на|до|в|у)\s{1,2}|,\s{1,2})$", re.IGNORECASE)
_PLACE_AFTER = re.compile(
    r"\s(?:[A-ZÀ-ÖØ-ÞĄĆĘŁŃÓŚŹŻА-ЩЬЮЯЄІЇҐ][a-zß-öø-ÿąćęłńóśźżа-щьюяєіїґ'’\-]{1,30})(?=\s*(?:[.,;!?]|$))"
)
ADDRESS_WINDOW_BEFORE = 40
ADDRESS_WINDOW_AFTER = 40
FIVE_DIGIT_SCORE = 0.7
# British postcode. The capitals and the space are a shape of their own, unless the end is a unit ("S24 8GB"); written
# otherwise ("ws13 6qt", "WS136QT") it needs an address word.
_BRITISH = re.compile(r"(?<![\w\-])[A-Za-z]{1,2}\d[A-Za-z\d]?\s?\d[ABD-HJLNP-UW-Zabd-hjlnp-uw-z]{2}(?![\w\-])")
_BRITISH_SHAPE = re.compile(r"[A-Z]{1,2}\d[A-Z\d]?\s\d[A-Z]{2}")
# At the start of the text, after a punctuation mark or after "is", "to", "at", "near": not "a BMW X5 3TD".
_BRITISH_BEFORE = re.compile(r"(?:^\s*|[,.;:!?]\s*|(?<!\w)(?:is|it's|to|at|near)\s+)$", re.IGNORECASE)
_UNIT_ENDS = frozenset({"GB", "TB", "KG", "KB", "HZ", "XL", "ST", "ND", "RD", "TH"})
# "kod pocztowy zero siedem, czterysta dziesięć": announced, at most a few words before it, also on the line before.
_POSTAL_CODE_WORD = re.compile(
    r"(?<!\w)(?:kod\w*\s+pocztow\w*|pocztow\w*\s+kod\w*|plz|postleitzahl\w*|postal\s+code|postcode|zip\s+code|індекс\w*)"
    r"(?:[^.!\n]{0,25}|[^.!\n]{0,10}[.!?]?\n[^.!\n]{0,25})$",
    re.IGNORECASE,
)


def _has_address_word(text: str, start: int, end: int) -> bool:
    return (
        _ADDRESS_CONTEXT.search(text, max(0, start - ADDRESS_WINDOW_BEFORE), start) is not None
        or _ADDRESS_CONTEXT.search(text, end, end + ADDRESS_WINDOW_AFTER) is not None
    )


def _place_after(text: str, start: int, end: int) -> bool:
    return (
        _PLACE_AFTER.match(text, end) is not None and _PLACE_BEFORE.search(text, max(0, start - 6), start) is not None
    )


def _not_an_address(text: str, start: int) -> bool:
    return _NOT_AN_ADDRESS_BEFORE.search(text[max(0, start - 30) : start]) is not None


def five_digit_postal_codes(text: str) -> list[tuple[int, int]]:
    """Spans of five-digit postal codes (German, Ukrainian, ...) that have an address word around them."""
    spans: list[tuple[int, int]] = []
    for match in _FIVE_DIGITS.finditer(text):
        start, end = match.span()
        if not is_amount_or_time(text, end) and not _not_an_address(text, start):
            if _has_address_word(text, start, end) or _place_after(text, start, end):
                spans.append((start, end))
    return spans


def british_postcodes(text: str) -> list[tuple[int, int]]:
    """A shape of product codes too ("Golf R32 5DR"), so the phrase or an address word decides."""
    spans: list[tuple[int, int]] = []
    for match in _BRITISH.finditer(text):
        start, end = match.span()
        if _not_an_address(text, start):
            continue
        shaped = _BRITISH_SHAPE.fullmatch(match.group(0)) is not None and match.group(0)[-2:] not in _UNIT_ENDS
        announced = shaped and _BRITISH_BEFORE.search(text[max(0, start - 10) : start]) is not None
        if not (announced or _has_address_word(text, start, end)):
            continue
        if spans and not text[spans[-1][1] : start].strip():  # one span for a run of them
            spans[-1] = (spans[-1][0], end)
        else:
            spans.append((start, end))
    return spans


def spoken_postal_codes(text: str) -> list[tuple[int, int]]:
    """Five digits said in words right after "kod pocztowy", "Postleitzahl", "postcode", "індекс"."""
    found = tokens(text)
    spans: list[tuple[int, int]] = []
    i = 0
    while i < len(found):
        if not may_start(found, i):
            i += 1
            continue
        run = found[i : i + 60]
        spoken = spoken_digits(text, run)
        if spoken is None:
            i += 1
            continue
        digits, _, used, _ = spoken
        start, end = run[0][1], run[used - 1][2]
        in_words = any(not token[0].isdigit() for token in run[:used])
        if in_words and len(digits) == 5 and not is_amount_or_time(text, end):
            if _POSTAL_CODE_WORD.search(lead(text, start)):
                spans.append((start, end))
        i += used
    return spans


def validate_polish_postal_code(postal_code: str) -> bool:
    """ "NN-NNN" with digits."""
    cleaned = postal_code.replace(" ", "").strip()
    return len(cleaned) == 6 and cleaned[2] == "-" and cleaned.replace("-", "").isdigit()


RULE = PatternRule(
    "POSTAL_CODE",
    (pattern(r"\b\d{2}-\d{3}\b", 0.7),),
    validate_polish_postal_code,
    context_words(
        "kod",
        "kod pocztowy",
        "pocztowy",
        "adres",
        "miejscowość",
        "miasto",
        "ulica",
        "ul",
        "postal code",
        "postcode",
        "zip",
        "address",
        "plz",
        "postleitzahl",
        "adresse",
        "індекс",
        "адреса",
    ),
)


def find(text: str) -> list[Hit]:
    """Polish codes (minus "10-150 zł" ranges), plus five-digit, British and spoken codes in an address."""
    hits = [hit for hit in RULE.find(text) if not is_amount_or_time(text, hit.end)]
    spans = {*five_digit_postal_codes(text), *spoken_postal_codes(text), *british_postcodes(text)}
    hits.extend(RULE.hit(text, start, end, FIVE_DIGIT_SCORE) for start, end in sorted(spans))
    return hits
