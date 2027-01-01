"""The mandatory stage: identifiers with a checksum or a document word, in forms the other rules miss.

Ported from the cloud service's mandatory stage. There it ran before any text left the service and masked these
identifiers whatever the request or the project; here it is one more rule, and its hits join the others. It only
adds masking, and it accepts nothing on its shape alone: a checksum (PESEL, NIP, IBAN, payment card, ID card,
passport) or a document word decides.

What it finds:
- numbers written with separators the other rules do not know (an en dash, a no-break space, an underscore: "PESEL
  4405–1401458"), by running the checksum rules again on the text with those separators made spaces;
- inside a long run of digit groups announced by an identifier word ("PESEL 92 05 09 53 704 540 826 875", "telefon
  601 234 567 41 11 11 11 11 11 11 11"), every stretch of whole groups that passes a checksum;
- digits glued to a word or a unit ("pesel44051401458", "44051401458zł");
- a Polish ID card with any short separator ("dowód: ABA-300000"), a lower-case IBAN or passport ("iban
  de89370400440532013000", "paszport ea1234567"), a passport glued to the word before it or dictated after its series,
  a passport or ID card whose series is spelled ("K jak Karol Z jak Zygmunt 2407152");
- a number written with Polish magnitude words ("92 miliardy 71 milionów 509 tysięcy 876");
- an IBAN spelled or dictated character by character ("IBAN D E 8 9 3 7 ...", "D E acht neun ...", "GB76 Q H T R 5903
  sechs eins ..."), and a written IBAN with letters after the country ("GB29.NWBK.6016.1331.9268.19");
- a German ID card or passport whose letters are spelled ("T wie Theodor 4820 ...").

Every pattern is bounded and every loop reads a bounded stretch of text, so a long adversarial turn stays fast.
"""

import re

from aftertalk.api.contract import PiiType
from aftertalk.pii.rules import credit_card, foreign_ids, iban, id_card, nip, number_words, pesel, spoken
from aftertalk.pii.rules.base import Hit
from aftertalk.pii.rules.classify import TYPES, checksum_label
from aftertalk.pii.rules.context import has_identifier_word, is_order_number, lead
from aftertalk.pii.rules.foreign_ids import (
    GERMAN_DOCUMENT_MAX_LENGTH,
    has_document_context,
    is_german_document_number,
)
from aftertalk.pii.rules.iban import IBAN_LENGTHS, iban_entity_type
from aftertalk.pii.rules.id_card import validate_polish_id_card, validate_polish_passport
from aftertalk.pii.rules.number_words import dictated_number, magnitude_numbers
from aftertalk.pii.rules.spoken import NOT_A_SERIES_WORD, SPOKEN_NUMBER
from aftertalk.pii.rules.units import is_amount_or_time

SCORE = 0.9
# The contract types this stage finds; the cloud's labels map to them.
MANDATORY_TYPES: frozenset[PiiType] = frozenset({"PESEL", "NIP", "IBAN", "CREDIT_CARD", "ID_CARD"})
_LABEL_TYPES: dict[str, PiiType] = {
    **{label: kind for label, kind in TYPES.items() if kind in MANDATORY_TYPES},
    "GERMAN_ID_DOCUMENT": "ID_CARD",
}

# The checksum and document rules, run again on the text with odd separators made spaces.
_RULES = (
    pesel.RULE.find,
    nip.RULE.find,
    id_card.RULE.find,
    credit_card.RULE.find,
    iban.find,
    foreign_ids.find,
    spoken.find_numbers,
    number_words.find,
)

# A run this long is more than one identifier; shorter runs are judged whole by the spoken-number rule.
_MIN_SPLIT_DIGITS = 12
_MAX_WINDOW_DIGITS = 26
_CARD_OR_ACCOUNT = frozenset({"CREDIT_CARD", "POLISH_IBAN", "IBAN_CODE"})
_DIGIT_GROUP = re.compile(r"\d+")
_BEFORE = 80
# Digits glued to a word or a unit ("pesel44051401458", "44051401458zł"): no word boundary for the pattern rules, so
# they are checked here on the checksum alone.
_GLUED_DIGITS = re.compile(r"(?<!\d)\d{10,26}(?!\d)")
# A Polish ID card with any short separator between series and number ("ABA-300000", "ABA - 300 000").
_ID_CARD_ANY_SEPARATOR = re.compile(
    r"(?<![^\W\d_])(?!(?i:nip|krs|vat|pit|cit|zus|nfz|bik|pkd|reg|tel|nr)\b)([A-Za-z]{3})[\s\-./]{0,3}"
    r"((?:\d[\s\-]?){5}\d)(?![\s\-./]?\d)"
)
# An IBAN of any country in lower case, spaced or with its letters and digits spelled one by one ("iban de89 3704 ...",
# "IBAN D E 8 9 3 7 ..."), and a lower-case or spaced passport ("paszport ea1234567").
_LOOSE_IBAN = re.compile(r"(?<![^\W\d_])([A-Za-z])[\s\-]{0,2}([A-Za-z])[\s\-.]{0,2}(\d(?:[\s\-.]{0,2}\d){12,31})(?!\d)")
_LOOSE_PASSPORT = re.compile(r"(?<![^\W\d_])([A-Za-z]{2})[\s\-]{0,2}((?:\d\s?){6}\d)(?!\d)")
# A passport series glued to the word before it ("paszportuAB1234567", "numer paszportu toAB1234567"): two capitals
# right after a lower-case letter and seven digits. The series may be the end of any word, so a hit counts only with a
# document word before it and a valid passport check digit.
_GLUED_PASSPORT = re.compile(r"(?<=[^\W\d_])([A-Z]{2})(\d{7})(?![^\W_])")
# A passport series read out before its digits ("E D sześć sześć ...", "ED, ee, 6 6 5 ..."): two capitals, apart or
# together, standing alone. Seven digits after it, the passport check digit and a document word make it a passport.
_SERIES_BEFORE_DICTATION = re.compile(r"(?<![^\W\d_])([A-Z]) ?([A-Z])(?![^\W\d_])[\s,.:;\-–—…]{1,4}")
_PASSPORT_DIGITS = 7
# A series read letter by letter, in either case, before its digits ("dowód A B A trzy zero zero ...", "dowód a b a
# 300000", "paszport k z dwa cztery ..."): two or three letters standing alone, apart. Three letters and six digits
# with the ID card check digit, or two and seven with the passport check digit, after a document word.
_LETTERS_BEFORE_DICTATION = re.compile(
    r"(?<![^\W\d_])([A-Za-z])[ ,]{1,2}([A-Za-z])(?:[ ,]{1,2}([A-Za-z]))?(?![^\W\d_])[\s,.:;\-–—…]{1,4}"
)
# A series spelled with the Polish spelling alphabet before its digits ("K jak Karol Z jak Zygmunt 2407152"): each
# capital standing alone, "jak", then a word starting with that same letter. The whole run of such letters is taken
# (up to eight, then the run is too long for any document), so its length decides the document: two letters and seven
# digits with the passport check digit, or three letters and six digits with the ID card check digit.
_SPELLED_SERIES = re.compile(
    r"(?<![^\W\d_])(?:(?P<letter>[A-Z])\s{1,3}jak\s{1,3}(?i:(?P=letter))[^\W\d_]{0,30}[\s,.:;\-–—…]{1,4}){2,8}"
)
_SPELLED_LETTER = re.compile(r"(?<![^\W\d_])[A-Z](?=\s{1,3}jak\s)")
_SPELLED_DOCUMENTS = {
    2: ("POLISH_PASSPORT", _PASSPORT_DIGITS, validate_polish_passport),
    3: ("POLISH_ID_CARD", 6, validate_polish_id_card),
}
# Label tokens of earlier masking ("[DOWOD_OSOBISTY]", "[ID_DOCUMENT]"): they hold document and number words, so they
# are blanked before analysis, or masked text would announce the next number as a document.
_LABEL_TOKEN = re.compile(r"\[[A-Z][A-Z_]{1,40}\]")
# Separators speech-to-text or a keyboard puts inside a number that the patterns do not know.
_ODD_SEPARATOR = re.compile(r"(?<=\d)[\u2010-\u2015\u2212\u00a0\u202f\u2007_\n\t](?=\d)")
# An IBAN read out character by character: the country letters, apart or together ("D E", "GB"), then digit words,
# digit runs and the letters of a bank code standing alone ("G B acht fünf K O P A vier null ..."). The parts are joined
# until they reach the country's IBAN length; only the IBAN checksum makes them an account number. A lookahead, so a
# pair of capitals inside a bank code is tried as a country too.
_DICTATED_IBAN_COUNTRY = re.compile(r"(?<![^\W\d_])(?=([A-Z]) ?([A-Z])(?![^\W\d_]))")
# The country may be glued to its two check digits, as written ("GB29 N W B K 6016 eins drei ..."): exactly two digits
# right after the two capitals together, then no letter or digit; the rest is read as above.
_DICTATED_IBAN_CHECK_DIGITS = re.compile(r"\d{2}(?![^\W_])")
# One line: a number read out does not go on past a line break (the next field of a form starts there).
_DICTATED_IBAN_GAP = re.compile(r"[ \t,.:;\-–—…]{1,4}")
_DICTATED_IBAN_LETTERS = re.compile(r"(?<![^\W\d_])[A-Z]{1,4}(?![^\W\d_])")
# A pause where a dictated IBAN may end; a mark glued to the next digit ("46.7", "46,7") is a written separator inside
# one number, not a pause.
_DICTATED_IBAN_PAUSE = re.compile(r"[,.;:…](?!\d)")
# A letter spelled with a spelling alphabet: the capital standing alone, a connector ("wie", "as in", "for", "jak"),
# then a word; it counts only when the word starts with that same letter ("D wie Dora", "K as in Kilo").
_SPELLED_IBAN_LETTER = re.compile(r"(?<![^\W\d_])([A-Z])\s{1,3}(?:wie|as\s{1,3}in|for|jak)\s{1,3}([^\W\d_]{1,30})")
# A German document whose letters are spelled ("T wie Theodor 4820 R wie Richard 17 ..."): from a spelled letter on,
# spelled letters, capitals standing alone and runs of written digits are joined into one number. After nine
# characters only one space may come before a part, as before the check digit of a written number: "..., 3 Kopien"
# after them is the next phrase.
_SPELLED_DOCUMENT_GAP = re.compile(r"[ \t,\-–—]{1,4}")
_SPELLED_DOCUMENT_CHECK_DIGIT_GAP = re.compile(r" ")
_WRITTEN_DIGITS = re.compile(r"\d{1,30}(?![^\W_])")
# How far one run of digits inside a dictated IBAN is read, as far as the number-word reader looks ahead.
_DICTATED_IBAN_WINDOW = 600
# A written IBAN with letters after the country ("GB29.NWBK.6016.1331.9268.19", "gb29nwbk60161331926819"): the country
# and its two check digits, then exactly the country's IBAN length of letters and digits, glued or in groups of four
# (the last one shorter) with one separator throughout, all letters of one case. Accepted only on the IBAN checksum.
_WRITTEN_IBAN_START = re.compile(r"(?<![^\W_])[A-Za-z]{2}\d{2}")
_WRITTEN_IBAN_GROUP = re.compile(r"[A-Za-z0-9]{1,40}")
_WRITTEN_IBAN_SEPARATORS = " .-"
_ACCOUNT_OR_CARD_WORD = re.compile(
    r"(?<!\w)(?:kart\w*|card\w*|karte\w*|картк\w*|карт[аиуі]|kont[aou]\w*|konto\w*|rachun\w*|account\w*|iban\w*"
    r"|nrb|bankverbindung\w*|рахун\w*)",
    re.IGNORECASE,
)


def _hit(label: str, start: int, end: int) -> Hit:
    return Hit(start, end, _LABEL_TYPES[label], SCORE)


def analysis_view(text: str) -> str:
    """The text the stage reads: label tokens blanked and odd separators made spaces, same length and offsets."""
    text = _LABEL_TOKEN.sub(lambda m: "[" + "x" * (len(m.group()) - 2) + "]", text)
    return _ODD_SEPARATOR.sub(" ", text)


def checksum_type(digits: str, before: str) -> str | None:
    """The cloud's label of a run of digits that passes a mandatory checksum, else None."""
    return checksum_label(digits, before)


def _has_card_or_account_word(text: str, start: int) -> bool:
    return _ACCOUNT_OR_CARD_WORD.search(lead(text, start, 60)) is not None


def _announced_parts(text: str) -> list[Hit]:
    """Checksum-valid stretches of whole digit groups inside a long run announced by an identifier word."""
    hits: list[Hit] = []
    for match in SPOKEN_NUMBER.finditer(text):
        groups = [
            (m.start() + match.start(), m.end() + match.start(), m.group())
            for m in _DIGIT_GROUP.finditer(match.group())
        ]
        if sum(len(g[2]) for g in groups) < _MIN_SPLIT_DIGITS or not has_identifier_word(text, match.start()):
            continue
        before = text[max(0, match.start() - _BEFORE) : match.start()]
        account_word = _has_card_or_account_word(text, match.start())
        windows: list[tuple[int, int, str]] = []
        for i in range(len(groups)):
            digits = ""
            for j in range(i, len(groups)):
                digits += groups[j][2]
                if len(digits) > _MAX_WINDOW_DIGITS:
                    break
                label = checksum_type(digits, before)
                if label is not None:
                    windows.append((i, j, label))
        # A card or account stretch that starts or ends the run is accepted ("numer 5879 5422 0587 9156 09 30",
        # "telefon 601 234 567 4111 1111 1111 1111"). One strictly inside the run needs its own word ("karta",
        # "konto") or a PESEL/tax stretch right next to it: a stretch in the middle of a 24-digit parcel number is
        # not a card.
        last = len(groups) - 1
        tax_edges = {(i, j) for i, j, label in windows if label not in _CARD_OR_ACCOUNT}
        for i, j, label in windows:
            if label in _CARD_OR_ACCOUNT and not account_word and 0 < i and j < last:
                if not any(end == i - 1 or start == j + 1 for start, end in tax_edges):
                    continue
            hits.append(_hit(label, groups[i][0], groups[j][1]))
    return hits


def _spelled_letter(text: str, start: int) -> tuple[str, int] | None:
    """A letter spelled at `start` ("D wie Dora") and where its spelling word ends; None when the word does not start
    with that letter (then it is no spelling)."""
    match = _SPELLED_IBAN_LETTER.match(text, start)
    if match is None or match.group(2)[0].casefold() != match.group(1).casefold():
        return None
    return match.group(1), match.end()


def _iban_letters(text: str, start: int) -> tuple[str, int] | None:
    """The letters of a dictated IBAN at `start`: one spelled letter, or up to four capitals standing alone."""
    spelled = _spelled_letter(text, start)
    if spelled is not None:
        return spelled
    letters = _DICTATED_IBAN_LETTERS.match(text, start)
    return None if letters is None else (letters.group(), letters.end())


def _written_digits(text: str, start: int) -> tuple[str, int] | None:
    """A run of written digits at `start` that no letter is glued to, and where it ends."""
    digits = _WRITTEN_DIGITS.match(text, start)
    return None if digits is None else (digits.group(), digits.end())


def _iban_digits(text: str, start: int, wanted: int) -> tuple[str, int] | None:
    """The digits read out at `start` inside a dictated IBAN, at most `wanted` of them, and where they end.

    They stop at the next letter standing alone (a part of the bank code) and at the end of the line. When more digits
    are read than the IBAN still needs, the IBAN may end at a pause (",", ".", ...) inside them ("..., null null. Eine
    Frage noch"); never inside one breath.
    """
    window_end = min(len(text), start + _DICTATED_IBAN_WINDOW)
    next_letter = _DICTATED_IBAN_LETTERS.search(text, start, window_end)
    if next_letter is not None:
        window_end = next_letter.start()
    line_end = text.find("\n", start, window_end)
    if line_end != -1:
        window_end = line_end
    window = text[start:window_end]
    dictated = dictated_number(window, 0)
    if dictated is None:
        return None
    digits, end = dictated
    if len(digits) > wanted:
        for pause in _DICTATED_IBAN_PAUSE.finditer(window, 0, end):
            shorter = dictated_number(window[: pause.start()], 0)
            if shorter is not None and len(shorter[0]) == wanted:
                digits, end = shorter
                break
    return digits, start + end


def _spelled_countries(text: str) -> list[tuple[int, str, int]]:
    """IBAN country letters whose first letter is spelled ("D wie Dora E wie Emil", "D wie Dora E"): where they start,
    the two letters and where the second one ends."""
    found: list[tuple[int, str, int]] = []
    for match in _SPELLED_IBAN_LETTER.finditer(text):
        first = _spelled_letter(text, match.start())
        if first is None:
            continue
        gap = _DICTATED_IBAN_GAP.match(text, first[1])
        second = None if gap is None else _iban_letters(text, gap.end())
        if second is not None and len(second[0]) == 1:
            found.append((match.start(), first[0] + second[0], second[1]))
    return found


def _dictated_ibans(text: str) -> list[Hit]:
    """An IBAN read out character by character, bank-code letters included; accepted on its checksum."""
    hits: list[Hit] = []
    countries = [(m.start(), m.group(1) + m.group(2), m.end(2)) for m in _DICTATED_IBAN_COUNTRY.finditer(text)]
    countries.extend(_spelled_countries(text))
    for start, country, country_end in countries:
        length = IBAN_LENGTHS.get(country)
        if length is None:
            continue
        number, end = country, country_end
        check_digits = _DICTATED_IBAN_CHECK_DIGITS.match(text, end) if end - start == 2 else None
        if check_digits is not None:
            number, end = number + check_digits.group(), check_digits.end()
        while len(number) < length:
            gap = _DICTATED_IBAN_GAP.match(text, end)
            if gap is None:
                break
            letters = _iban_letters(text, gap.end())
            if letters is not None:
                number, end = number + letters[0], letters[1]
                continue
            part = _iban_digits(text, gap.end(), length - len(number))
            if part is None:
                break
            number, end = number + part[0], part[1]
        if len(number) == length:
            label = iban_entity_type(number)
            if label is not None:
                hits.append(_hit(label, start, end))
    return hits


def _written_iban_end(text: str, start: int, country_end: int) -> int | None:
    """Where a written IBAN starting at `start` ends: exactly its country's length of letters and digits, glued or in
    groups of four with one separator, and no further letter or digit right after it; None for any other shape."""
    length = IBAN_LENGTHS.get(text[start : start + 2].upper())
    if length is None:
        return None
    if country_end < len(text) and text[country_end].isalnum():
        glued = _WRITTEN_IBAN_GROUP.match(text, start)
        end = glued.end() if glued else start
        return end if end - start == length else None
    if country_end >= len(text) or text[country_end] not in _WRITTEN_IBAN_SEPARATORS:
        return None
    separator, read, end = text[country_end], 4, country_end
    while read < length and end < len(text) and text[end] == separator:
        group = _WRITTEN_IBAN_GROUP.match(text, end + 1)
        if group is None or len(group.group()) > 4 or (len(group.group()) < 4 and read + len(group.group()) < length):
            return None  # only the last group may be shorter than four
        read, end = read + len(group.group()), group.end()
    if read != length:
        return None
    after = text[end + 1] if end + 1 < len(text) else ""
    if end < len(text) and text[end] == separator and (after.isdigit() or (separator != " " and after.isalnum())):
        return None  # one more group after a complete IBAN: a longer number
    return end


def _written_ibans(text: str) -> list[Hit]:
    """A written IBAN with letters after the country, glued or in groups of four; accepted on its checksum."""
    hits: list[Hit] = []
    for match in _WRITTEN_IBAN_START.finditer(text):
        end = _written_iban_end(text, match.start(), match.end())
        if end is None:
            continue
        candidate = re.sub(r"[^A-Za-z0-9]", "", text[match.start() : end])
        if not (candidate.isupper() or candidate.islower()):
            continue  # "GB85 kopa40 ...": words of mixed case are prose, not one written number
        label = iban_entity_type(candidate.upper())
        if label is not None:
            hits.append(_hit(label, match.start(), end))
    return hits


def _spelled_german_documents(text: str) -> list[Hit]:
    """A German ID card or passport number whose letters are spelled ("C wie Cäsar 4820 ..."), spelling included."""
    hits: list[Hit] = []
    for match in _SPELLED_IBAN_LETTER.finditer(text):
        spelled = _spelled_letter(text, match.start())
        if spelled is None or not has_document_context(text, match.start()):
            continue
        number, end = spelled
        while len(number) <= GERMAN_DOCUMENT_MAX_LENGTH:
            gap_pattern = (
                _SPELLED_DOCUMENT_GAP
                if len(number) < GERMAN_DOCUMENT_MAX_LENGTH - 1
                else _SPELLED_DOCUMENT_CHECK_DIGIT_GAP
            )
            gap = gap_pattern.match(text, end)
            part = None if gap is None else _iban_letters(text, gap.end()) or _written_digits(text, gap.end())
            if part is None:
                break
            number, end = number + part[0], part[1]
        if is_german_document_number(number):
            hits.append(_hit("GERMAN_ID_DOCUMENT", match.start(), end))
    return hits


def _spelled_series(text: str) -> list[Hit]:
    """A passport or ID card whose series is spelled ("K jak Karol Z jak Zygmunt 2407152"), spelling included."""
    hits: list[Hit] = []
    for match in _SPELLED_SERIES.finditer(text):
        series = "".join(_SPELLED_LETTER.findall(match.group()))
        document = _SPELLED_DOCUMENTS.get(len(series))
        if document is None or not has_document_context(text, match.start()) or is_order_number(text, match.start()):
            continue
        dictated = dictated_number(text, match.end(), hesitation_first=True)
        if dictated is None:
            continue
        label, length, valid = document
        digits, end = dictated
        if len(digits) == length and valid(series + digits) and not is_amount_or_time(text, end):
            hits.append(_hit(label, match.start(), end))
    return hits


def _passports(text: str) -> list[Hit]:
    """Passports in lower case, glued to the word before them, or dictated after their series; ID cards and passports
    whose series is read letter by letter."""
    hits: list[Hit] = []
    for match in _LOOSE_PASSPORT.finditer(text):
        if match.group(1).lower() in NOT_A_SERIES_WORD:
            continue  # "paszport do 1234567": a word, not a series
        if has_document_context(text, match.start()):
            hits.append(_hit("POLISH_PASSPORT", match.start(), match.end()))
    for match in _GLUED_PASSPORT.finditer(text):
        if (
            text[match.start() - 1].islower()
            and match.group(1).lower() not in NOT_A_SERIES_WORD
            and validate_polish_passport(match.group())
            and has_document_context(text, match.start())
            and not is_order_number(text, match.start())
        ):
            hits.append(_hit("POLISH_PASSPORT", match.start(), match.end()))
    for match in _LETTERS_BEFORE_DICTATION.finditer(text):
        series = "".join(letter for letter in match.groups() if letter).upper()
        if not has_document_context(text, match.start()) or is_order_number(text, match.start()):
            continue
        label, length, valid = _SPELLED_DOCUMENTS[len(series)]
        dictated = dictated_number(text, match.end(), hesitation_first=True)
        if dictated is None:
            continue
        digits, end = dictated
        if len(digits) == length and valid(series + digits) and not is_amount_or_time(text, end):
            hits.append(_hit(label, match.start(), end))
    for match in _SERIES_BEFORE_DICTATION.finditer(text):
        series = match.group(1) + match.group(2)
        if (
            series.lower() in NOT_A_SERIES_WORD
            or not has_document_context(text, match.start())
            or is_order_number(text, match.start())
        ):
            continue
        dictated = dictated_number(text, match.end(), hesitation_first=True)
        if dictated is None:
            continue
        digits, end = dictated
        if (
            len(digits) == _PASSPORT_DIGITS
            and validate_polish_passport(series + digits)
            and not is_amount_or_time(text, end)
        ):
            hits.append(_hit("POLISH_PASSPORT", match.start(), end))
    return hits


def _loose_forms(text: str) -> list[Hit]:
    """Checksum-valid identifiers in forms the pattern rules miss."""
    hits: list[Hit] = []
    for match in _GLUED_DIGITS.finditer(text):
        label = checksum_type(match.group(), text[max(0, match.start() - _BEFORE) : match.start()])
        if label is not None:
            hits.append(_hit(label, match.start(), match.end()))
    for match in _ID_CARD_ANY_SEPARATOR.finditer(text):
        if validate_polish_id_card(match.group(1).upper() + re.sub(r"\D", "", match.group(2))):
            hits.append(_hit("POLISH_ID_CARD", match.start(), match.end()))
    for match in _LOOSE_IBAN.finditer(text):
        label = iban_entity_type((match.group(1) + match.group(2)).upper() + re.sub(r"\D", "", match.group(3)))
        if label is not None:
            hits.append(_hit(label, match.start(), match.end()))
    hits.extend(_passports(text))
    hits.extend(_spelled_series(text))
    for digits, start, end in magnitude_numbers(text):
        if is_amount_or_time(text, end):
            continue  # "2 miliardy 300 milionów 512 tysięcy 186 złotych" is an amount
        label = checksum_type(digits, text[max(0, start - _BEFORE) : start])
        if label is not None:
            hits.append(_hit(label, start, end))
    hits.extend(_dictated_ibans(text))
    hits.extend(_written_ibans(text))
    hits.extend(_spelled_german_documents(text))
    return hits


def find(text: str) -> list[Hit]:
    """Identifiers with a checksum or a document word in forms the other rules miss. Overlapping hits are kept:
    "PESEL 92 05 09 53 704 540 826 875" holds a PESEL and a card-valid stretch that share digits, and `redact` joins
    them, so no digit of either stays readable."""
    if not text.strip():
        return []
    view = analysis_view(text)
    hits: list[Hit] = []
    if view != text:
        for rule in _RULES:
            hits.extend(hit for hit in rule(view) if hit.type in MANDATORY_TYPES)
    hits.extend(_announced_parts(view))
    hits.extend(_loose_forms(view))
    return hits
