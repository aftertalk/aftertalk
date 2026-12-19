"""Identifiers and e-mail addresses as speech-to-text writes them.

Whisper rarely writes a dictated number as one block. A PESEL comes out in pairs ("92 07 15 09 876"), a phone number
with commas ("600, 123, 456"), an IBAN in random chunks ("PL 60 1. 11 09 010 14 ..."). E-mail addresses lose the "@"
("zbyszek.kowalski.example.pl") or keep the spoken word ("jan małpa firma kropka pl").

The number rule joins the digit groups and classifies the result (`classify`): checksum-valid PESEL/NIP, German
Steuer-ID and Ukrainian RNOKPP keep their type, valid phone numbers are phones, a country prefix with a valid IBAN
checksum is an account number, a Luhn-valid card number is a card, and any other run of nine or more digits is a
generic ID number (a customer, policy or account number). Amounts, years, dates, enumerations and parts of product
or invoice codes ("SKU-1234567890", "FV/2024/05/00123") are left alone. A document series with its digits ("ABC
123456", "EA 1234567") is an ID card on its checksum or after a document word. A shorter number or a card code
("VP-4471-2290") is an ID number after a card or customer-number word ("Kundennummer 4471 2290").

Every pattern is bounded (label and group lengths, number of repeats) so a long adversarial turn cannot make the
regex engine backtrack for seconds.
"""

import re

from aftertalk.pii.rules.base import Hit
from aftertalk.pii.rules.classify import CHECKSUM_TYPES, GENERIC, GERMAN_TAX_ID, TYPES, UKRAINIAN_TAX_ID, classify
from aftertalk.pii.rules.context import has_card_word, has_identifier_word, is_order_number, lead
from aftertalk.pii.rules.foreign_ids import DOCUMENT_CONTEXT, DOCUMENT_CONTEXT_WINDOW, NUMBER_WORD
from aftertalk.pii.rules.id_card import validate_polish_id_card
from aftertalk.pii.rules.number_words import spoken_number_value
from aftertalk.pii.rules.units import is_amount_or_time

MIN_DIGITS = 9

# Digit groups joined by 1-5 separators (space, comma, dot, hyphen, slash, an ellipsis: "92 07... 15 09 876"), at most
# 30 groups. One character class, so each separator has one way to match and a failed match never backtracks into it. Optional lead: an
# uppercase country/IBAN prefix glued or spaced ("PL 61", "DE123"), or a phone prefix ("+48", "plus 48", "плюс 380",
# "0048").
SPOKEN_NUMBER = re.compile(
    r"(?<![\w+])"
    r"(?P<lead>[A-Z]{2}\s?(?=\d)|[A-Z](?=\d)|(?:\+|[Pp]lus\s+|[Пп]люс\s+|00)(?=\d))?"
    r"\d{1,30}(?:[ .,\-/…]{1,5}\d{1,30}){0,29}"
    r"(?![\w])"
)
# Polish ID card "ABC 123456" / "ABC 12 34 56" and passport "EA 1234567", as speech-to-text spaces them; a number word
# may stand between the series and the digits ("seria ABC numer 123458"). Labels that precede other numbers ("NIP 526
# 025 02 74") are not document series. Letters + digits is also the shape of amounts, invoices and product codes
# ("PLN 150000", "FV 2024001"), so a hit counts only with a valid ID-card checksum or a document word just before it.
_ID_DOCUMENT = re.compile(
    r"(?<![\w])(?!(?:NIP|KRS|VAT|PIT|CIT|ZUS|NFZ|BIK|PKD|REG)\b)"
    rf"(?:[A-Z]{{3}}{NUMBER_WORD}(?:\s?\d){{6}}|[A-Z]{{2}}{NUMBER_WORD}(?:\s?\d){{7}})(?![\w])"
)
_NUMBER_WORD = re.compile(NUMBER_WORD)
# A run of 6-9 digits standing alone ("123458", "12 34 58"): a document number only after a document word, a customer
# number only after a card or customer-number word.
_SHORT_NUMBER = re.compile(r"(?<![\w+.,/\-])(?<!\d[ \-])\d(?:[ \-]?\d){5,8}(?![\w]|[.,/\-]\d|[ \-]?\d)")
# A charging-card, loyalty-card or customer identifier: two to four capitals, then digit groups ("VP-4471-2290", "VVP,
# 4471 2290"). Only after a card or customer-number word.
_CARD_IDENTIFIER = re.compile(
    r"(?<![\w])(?:[A-ZА-ЩЬЮЯЄІЇҐ]\s?){2,4}[\s,.\-]{0,3}\d{2,6}(?:[\s\-]{1,2}\d{2,6}){0,4}(?![\w]|[\s\-]\d)"
)
_MIN_CARD_DIGITS = 4
_NOT_A_SERIES = frozenset({"PLN", "EUR", "USD", "UAH", "GBP", "CHF", "ISO", "DIN", "NIP", "VAT", "KRS", "PIN", "CVV"})
_IPV4 = re.compile(r"\d{1,3}(?:\.\d{1,3}){3}")

DOCUMENT_SCORE = 0.8
SHORT_DOCUMENT_SCORE = 0.75
NUMBER_SCORE = 0.85
CARD_IDENTIFIER_SCORE = 0.8
# A capital or digit and a separator right before the digits, or a separator and a capital right after them: the
# digits are one part of a code ("SKU-1234567890", "FV/2024/05/00123", "XQ12.ABCD.5713.2290"), not a number of their
# own. Upper case only, so "nr.123456789012" stays a number.
_CODE_BEFORE = re.compile(r"[A-Z0-9][\-./_]$")
_CODE_AFTER = re.compile(r"[\-./_][A-Z]")
# A round number before a word is a count ("1 500 000 000 osób", "38 000 000 mieszkańców").
_COUNT_NOUN_AFTER = re.compile(r"\s{1,3}[^\W\d_]{2,}")
# Opening hours: "Godziny 8 16 9 17 10 18", "Öffnungszeiten 8 16", "hours 9 17 10 18".
_HOURS_BEFORE = re.compile(
    r"(?<!\w)(?:godzin\w*|hours?|uhr|öffnungszeit\w*|oeffnungszeit\w*|sprechzeit\w*|годин\w*|часы|графік\w*)",
    re.IGNORECASE,
)


def _id_document_type(text: str, start: int, end: int) -> str | None:
    """POLISH_ID_CARD for a checksum-valid "ABC 123456"; after a document word POLISH_PASSPORT for "EA 1234567" and
    ID_DOCUMENT_NUMBER for any other series; None when neither holds."""
    squashed = re.sub(r"\s", "", _NUMBER_WORD.sub("", text[start:end]))
    if len(squashed) == 9 and squashed[:3].isalpha() and validate_polish_id_card(squashed):
        return "POLISH_ID_CARD"
    if DOCUMENT_CONTEXT.search(lead(text, start, DOCUMENT_CONTEXT_WINDOW)) is None:
        return None
    return "POLISH_PASSPORT" if squashed[:2].isalpha() and not squashed[2].isalpha() else "ID_DOCUMENT_NUMBER"


# The series of a document as speech-to-text may write it: lower case, or in Cyrillic ("paszport numer fk 583021").
_SERIES_BEFORE = re.compile(r"(?<!\w)([^\W\d_]{2,3})[\s\-]{1,2}$")
NOT_A_SERIES_WORD = frozenset(
    "nr no to jest mam ma na od do ten ta tu i a o w z dla moj mój tak numer is the my it id ist der die das und "
    "nein ja was now bei ale nie czy się też już not and but or war bin hat це є мій моя та так ні на мм ее".split()
)


def _with_series(text: str, start: int) -> int:
    if DOCUMENT_CONTEXT.search(lead(text, start, DOCUMENT_CONTEXT_WINDOW)) is None:
        return start
    offset = max(0, start - 8)
    series = _SERIES_BEFORE.search(text[offset:start])
    if series is None or series.group(1).lower() in NOT_A_SERIES_WORD or series.group(1).upper() in _NOT_A_SERIES:
        return start
    return offset + series.start(1)


def _is_spaced_date(span: str) -> bool:
    """Three groups that read as a date: "2031 05 12" or "12 05 2024"."""
    groups = re.findall(r"\d+", span)
    if len(groups) != 3:
        return False
    if len(groups[0]) == 4 and len(groups[1]) == 2 and len(groups[2]) == 2:
        year, month, day = (int(g) for g in groups)
    elif len(groups[2]) == 4 and len(groups[0]) == 2 and len(groups[1]) == 2:
        day, month, year = (int(g) for g in groups)
    else:
        return False
    return 1900 <= year <= 2099 and 1 <= month <= 12 and 1 <= day <= 31


# Two capitals before a number that are a label, not a country code ("ID 123...", "NR 123...", "IP 192...").
_LABEL_LEADS = frozenset({"ID", "NR", "IP"})
_DATE_INSIDE = re.compile(r"\b\d{1,2}[./]\d{1,2}[./](?:19|20)\d{2}\b")
_YEAR = re.compile(r"(?:19|20)\d{2}")
_POSTAL_INSIDE = re.compile(r"\b\d{2}-\d{3}\b")


def _short_number_type(text: str, match: re.Match[str]) -> str | None:
    """ID_CARD for a 6-9 digit run after a document word, ID_NUMBER after a card or customer-number word; None for
    an amount, a date, an order's number or a run without such a word."""
    start, end = match.span()
    if is_amount_or_time(text, end) or _DATE_INSIDE.search(text, max(0, start - 6), end + 5):
        return None
    if is_order_number(text, start) or _is_spaced_date(match.group()):
        return None  # "paszport ważny do 2031 05 12": the expiry date, not the number
    if DOCUMENT_CONTEXT.search(lead(text, start, DOCUMENT_CONTEXT_WINDOW)) is not None:
        return "ID_CARD"
    return "ID_NUMBER" if has_card_word(text, start) else None


def _is_card_identifier(text: str, match: re.Match[str]) -> bool:
    """ "VP-4471-2290" after a card or customer-number word; not a currency before an amount ("PLN 2500")."""
    span = match.group()
    letters = "".join(char for char in span if char.isalpha())
    digits = sum(char.isdigit() for char in span)
    if letters in _NOT_A_SERIES or digits < _MIN_CARD_DIGITS or is_amount_or_time(text, match.end()):
        return False
    return has_card_word(text, match.start())


def _is_count(text: str, end: int, groups: list[str]) -> bool:
    return len(groups) > 1 and groups[-1] == "000" and _COUNT_NOUN_AFTER.match(text, end) is not None


def _is_hours(text: str, start: int, groups: list[str]) -> bool:
    return all(len(g) <= 2 and int(g) <= 24 for g in groups) and _HOURS_BEFORE.search(lead(text, start, 40)) is not None


def _is_code_part(text: str, start: int, end: int) -> bool:
    return _CODE_BEFORE.search(text, max(0, start - 2), start) is not None or _CODE_AFTER.match(text, end) is not None


def _counting(groups: list[str]) -> bool:
    """Three or more groups that count up by one, whatever separates them ("1 2 3 4 5 6 7 8 9 10 11")."""
    return len(groups) >= 3 and _counts_up(groups)


def _counts_up(groups: list[str]) -> bool:
    return all(int(b) == int(a) + 1 for a, b in zip(groups, groups[1:], strict=False))


def _shape_veto_only(span: str, groups: list[str], following: str) -> bool:
    """The span was refused only for its shape (a date, a postal code or ",NN" inside it), not for a currency or unit
    after it, a year list or a counting list. A checksum-valid identifier overrides such a veto."""
    if is_amount_or_time(following, 0) or all(_YEAR.fullmatch(g) for g in groups):
        return False
    return not ("," in span and _counts_up(groups))


def _looks_like_amount_date_or_list(span: str, groups: list[str], following: str) -> bool:
    if is_amount_or_time(following, 0) or re.search(r",\d{2}$", span):
        return True  # "1 250 000,00 zł", "1.250.000 Euro", "1 250 000 гривень"
    if _DATE_INSIDE.search(span):
        return True  # "15.03.2026, 14:30"
    if all(_YEAR.fullmatch(g) for g in groups):
        return True  # "2019, 2020, 2021"
    if "," in span and _counts_up(groups):
        return True  # "1, 2, 3, 4, 5, 6, 7, 8, 9"; "9, 2, 0, 7, ..." is a number read digit by digit
    return bool(_POSTAL_INSIDE.search(span)) and len("".join(groups)) <= 12  # "12/14, 00-950"


def find_numbers(text: str) -> list[Hit]:
    """Long numbers split into groups by speech-to-text, document numbers with their series, and card or customer
    numbers after their word."""
    hits: list[Hit] = []
    for match in _ID_DOCUMENT.finditer(text):
        if _id_document_type(text, match.start(), match.end()) is not None:
            hits.append(Hit(match.start(), match.end(), "ID_CARD", DOCUMENT_SCORE))
    hits.extend(
        Hit(match.start(), match.end(), "ID_NUMBER", CARD_IDENTIFIER_SCORE)
        for match in _CARD_IDENTIFIER.finditer(text)
        if _is_card_identifier(text, match)
    )
    found = [(hit.start, hit.end) for hit in hits]
    for match in _SHORT_NUMBER.finditer(text):
        if any(start <= match.start() and match.end() <= end for start, end in found):
            continue
        short = _short_number_type(text, match)
        if short is not None:
            hits.append(Hit(_with_series(text, match.start()), match.end(), short, SHORT_DOCUMENT_SCORE))
    for match in SPOKEN_NUMBER.finditer(text):
        span = match.group(0).rstrip(" .,-/…")
        number_lead = match.group("lead") or ""
        start = match.start()
        if number_lead.strip() in _LABEL_LEADS:  # "Steuer-ID 86 095 742 719": a label, not a country prefix
            start, span, number_lead = start + len(number_lead), span[len(number_lead) :], ""
        groups = re.findall(r"\d+", span)
        digits = "".join(groups)
        if len(digits) < MIN_DIGITS or _IPV4.fullmatch(span):
            continue  # "192.168.1.10" is the IP address rule's
        label = classify(digits, number_lead, lead(text, start, 80))
        following = text[start + len(span) :]
        if _looks_like_amount_date_or_list(span, groups, following) and not (
            # A checksum-valid identifier announced by its word is masked even when a list, date or currency word
            # stands beside it ("PESEL 92 07 15 09 876, 100 zł później").
            label in CHECKSUM_TYPES and (has_identifier_word(text, start) or _shape_veto_only(span, groups, following))
        ):
            continue
        if label == GENERIC and (
            _is_code_part(text, start, start + len(span))
            or _counting(groups)
            or _is_count(text, start + len(span), groups)
            or _is_hours(text, start, groups)
        ):
            continue  # "SKU-1234567890", "1 2 3 4 5 6 7 8 9 10 11", "38 000 000 mieszkańców", "Godziny 8 16 9 17"
        kind = TYPES.get(label)
        if kind is not None:
            # A German/Ukrainian tax number was chosen over the Polish reading by a tax word.
            score = 1.0 if label in (GERMAN_TAX_ID, UKRAINIAN_TAX_ID) else NUMBER_SCORE
            hits.append(Hit(start, start + len(span), kind, score))
    return hits


_TLDS = r"(?:pl|com|eu|de|net|org|ua|info|io|uk|cz|sk|at|ch|fr|it|es|nl|be|lt|lv|ee|ru|us|co|biz|online|app|dev)"
_AT_WORDS = r"(?:małpa|malpa|małpka|malpka|at|собака)"
_DOT_WORDS = r"(?:kropka|dot|punkt|крапка|точка)"
# "myślnik", "podkreślnik": joins two labels like a dot does.
_HYPHEN_WORDS = (
    r"(?:myślnik|minus|kreska|podkreślnik|podkreślenie|dash|hyphen|underscore|bindestrich|unterstrich"
    r"|дефіс|тире|підкреслення)"
)
_JOIN = rf"(?:\.|\s+(?:{_DOT_WORDS}|{_HYPHEN_WORDS})\s+)"
# One address label: 1-63 word characters or hyphens.
_LABEL = r"[^\W_][\w\-]{0,62}"
# "jan kropka kowalski małpa firma kropka pl", "anna at example dot com", "jan.kowalski@firma.pl" with spaces. Spoken
# AT/DOT words need whitespace on both sides, so they never match inside a word.
_SPOKEN_EMAIL = re.compile(
    rf"(?<![\w@.\-])"
    rf"{_LABEL}(?:{_JOIN}{_LABEL}){{0,4}}"
    rf"(?:\s*@\s*|\s+{_AT_WORDS}\s+)"
    rf"{_LABEL}(?:{_JOIN}{_LABEL}){{0,3}}"
    rf"(?:\.|\s+{_DOT_WORDS}\s+){_TLDS}(?![\w])",
    re.IGNORECASE,
)
# "zbyszek.kmaupa.example.pl": an address whose "@" became a dot or a garbled word. Three to six dotted labels with no
# spaces, ending in a known top-level domain.
_DOTTED_ADDRESS = re.compile(
    rf"(?<![\w@.\-/])(?!www\.)[^\W\d_][\w\-]{{1,62}}(?:\.[\w\-]{{2,63}}){{1,4}}\.{_TLDS}(?![\w\-]|\.\w)",
    re.IGNORECASE,
)
# "Thomas.becker.example.": speech-to-text dropped both the "@" and the domain ending. Three or four dotted words of 3+
# letters each, no digits, no spaces, not a file name.
_DOTTED_WORDS = re.compile(r"(?<![\w@.\-/])[^\W\d_]{3,30}(?:\.[^\W\d_]{3,30}){2,3}(?![\w\-]|\.\w)")
_FILE_EXTENSIONS = frozenset(
    "pdf doc docx xls xlsx csv txt jpg jpeg png gif zip exe html json xml".split()
)  # fmt: skip
# Polish abbreviations that look like dotted labels ("np.ul.Długa").
_ABBREVIATIONS = frozenset({"np", "ul", "al", "os", "tj", "tzn", "ok", "nr", "tel", "godz", "itd", "itp", "pl"})

# "anna siedemdziesiąt dwa małpa ...": a number said at the end of the first label, and what is no label before it.
_WORD_BEFORE = re.compile(r"(?<![\w@.\-])([^\W_]{1,40})\s{1,2}$")
_JOINED_BEFORE = re.compile(rf"(?<![\w@.\-])[^\W_]{{1,40}}{_JOIN}$", re.IGNORECASE)
_MAX_NUMBER_WORDS = 6
_NOT_A_LABEL = frozenset(
    "na to jest mail mejl maila mejla email adres adresem adresu pod i a z tak oraz proszę mój moja mam dla od "
    "bought have got need want sold kupiłem kupiłam mamy mieliśmy habe hatte kaufte купив купила "
    "is at my the it's mail address ist an auf die meine lautet und на це пошта моя є та".split()
)
SPOKEN_EMAIL_SCORE = 0.75
DOTTED_EMAIL_SCORE = 0.6


def _is_number(word: str) -> bool:
    return word.isdigit() or spoken_number_value(word) is not None


def _start_of_local(text: str, start: int) -> int:
    """The start of a dictated address with the number words, and the label they belong to, before `start`."""
    first = re.match(r"[^\W_]+", text[start : start + 41])
    if first is None or not _is_number(first.group(0)):
        return start
    for _ in range(_MAX_NUMBER_WORDS):
        offset = max(0, start - 45)
        before = _WORD_BEFORE.search(text[offset:start])
        if before is None or before.group(1).lower() in _NOT_A_LABEL:
            return start
        start = offset + before.start(1)
        if not _is_number(before.group(1)):
            for _ in range(4):
                offset = max(0, start - 70)
                joined = _JOINED_BEFORE.search(text[offset:start])
                if joined is None:
                    break
                start = offset + joined.start()
            return start
    return start


def _is_website(labels: list[str]) -> bool:
    """ "www.firma.com" and "allegro.com.pl" are web addresses; an e-mail missing its "@" has a person part instead."""
    return labels[0] == "www" or (len(labels) == 3 and labels[1] in {"com", "net", "org", "edu", "gov"})


def find_emails(text: str) -> list[Hit]:
    """E-mail addresses dictated aloud or transcribed without the "@"."""
    hits = [
        Hit(
            match.start() if "@" in match.group(0) else _start_of_local(text, match.start()),
            match.end(),
            "EMAIL",
            SPOKEN_EMAIL_SCORE,
        )
        for match in _SPOKEN_EMAIL.finditer(text)
    ]
    for regex in (_DOTTED_ADDRESS, _DOTTED_WORDS):
        for match in regex.finditer(text):
            labels = match.group(0).lower().split(".")
            if labels[0] in _ABBREVIATIONS or labels[-1] in _FILE_EXTENSIONS or _is_website(labels):
                continue
            hits.append(Hit(match.start(), match.end(), "EMAIL", DOTTED_EMAIL_SCORE))
    return hits
