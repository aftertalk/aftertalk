"""Identifiers dictated as words: "PESEL dziewięćdziesiąt dwa, zero siedem, piętnaście, ...".

Speech-to-text sometimes writes a dictated number as words instead of digits. This rule turns a run of number words
into the digits the speaker meant, group by group ("osiemset siedemdziesiąt sześć" is 876, "zero dziewięć" is 0 and
9), and classifies them like a number written in digits: the same checksums and the same phone and IBAN rules.

Number words of Polish, English, German, Ukrainian and Russian are read in every turn. Ukrainian is read with or
without its apostrophe ("п'ять", "пять", "п ять"), German compounds are split ("zweiundneunzig",
"achthundertsechsundsiebzig", "vier und dreißig") and umlauts may be spelled out ("fuenf"). Amounts ("... złotych",
"... Euro") and counting lists stay readable; "tysiąc"/"thousand" and similar words end a run, so spoken amounts never
add up to nine digits.

A speaker rarely dictates a number in one breath. Hesitations inside it are skipped, and one or two ordinary words
("tak", "potem", "und dann", "and then") are bridged when a number word was said before the number ("PESEL", "numer",
"Telefon", ...) or the joined digits pass a checksum or a phone number plan. The whole span is masked.

Two readers serve the mandatory stage (`mandatory.py`), which decides on a checksum alone: `magnitude_numbers` reads
a long number speech-to-text wrote with Polish magnitude words ("92 miliardy 71 milionów 509 tysięcy 876") by place
value, and `dictated_number` reads the number dictated right at a position, bridging nothing.

The tokenizer and every loop are linear in the length of the text.
"""

import re
import unicodedata
from collections.abc import Iterator

from aftertalk.pii.rules.base import Hit
from aftertalk.pii.rules.classify import CHECKSUM_TYPES, GENERIC, TYPES, classify
from aftertalk.pii.rules.context import has_identifier_word, is_identifier_word, is_order_word, lead
from aftertalk.pii.rules.units import is_amount_or_time

MIN_DIGITS = 9
SCORE = 0.85

_APOSTROPHES = "'’‘ʼ`\""
# A word (letters, with Ukrainian apostrophes inside) or a run of digits.
_TOKEN = re.compile(rf"[^\W\d_]+(?:[{_APOSTROPHES}][^\W\d_]+)*|\d+")
# What may stand between two number words of one dictated number.
_GAP = re.compile(r"[\s,.;:\-–—…]{1,4}")
# A pause written as punctuation ends one spoken group: "six hundred, one two three" is 600 1 2 3, not 601 2 3.
_PAUSE = re.compile(r"[,.;:…]")
# Two capitals right before the run, together or spelled apart: an IBAN country prefix ("PL dwadzieścia siedem, ...",
# "P L dwa zero ...").
_COUNTRY_LEAD = re.compile(r"(?<![\w])([A-Z]) ?([A-Z])\s{0,2}$")
_LEAD_WINDOW = 40
# Two capitals that label a number rather than name a country.
_LABELS = frozenset({"ID", "NR", "IP"})
_MAX_TOKENS = 60
# Ordinary words that may interrupt a dictated number, and how many interruptions one number may have.
_MAX_BRIDGE_WORDS = 2
_MAX_BRIDGES = 4
# The longest numbers dictated: once one passes its checksum, nothing longer continues it.
_WHOLE_TYPES = frozenset({"POLISH_IBAN", "IBAN_CODE"})


def fold(word: str) -> str:
    """Lowercase without diacritics, so "piec"/"pięć" and "funf"/"fünf" match; Ukrainian apostrophes dropped."""
    for apostrophe in _APOSTROPHES:
        word = word.replace(apostrophe, "")
    word = word.lower().replace("ł", "l").replace("ß", "ss")
    decomposed = unicodedata.normalize("NFD", word)
    # Keep the Cyrillic short i and yi intact: only strip marks from Latin letters.
    kept: list[str] = []
    for char in decomposed:
        if unicodedata.combining(char) and kept and "a" <= kept[-1] <= "z":
            continue
        kept.append(char)
    return unicodedata.normalize("NFC", "".join(kept))


def _table(*entries: tuple[int, str]) -> dict[str, int]:
    return {fold(word): value for value, words in entries for word in words.split()}


UNITS = _table(
    (0, "zero null nought naught нуль ноль"),
    (1, "jeden jedna jedno one eins ein eine один одна одне одно одну"),
    (2, "dwa dwie two zwei zwo два дві две"),
    (3, "trzy three drei три"),
    (4, "cztery four vier чотири четыре"),
    (5, "pięć five fünf п'ять пять"),
    (6, "sześć six sechs шість шесть"),
    (7, "siedem seven sieben сім семь"),
    (8, "osiem eight acht вісім восемь"),
    (9, "dziewięć nine neun дев'ять девять"),
)
TEENS = _table(
    (10, "dziesięć ten zehn десять"),
    (11, "jedenaście eleven elf одинадцять одиннадцать"),
    (12, "dwanaście twelve zwölf дванадцять двенадцать"),
    (13, "trzynaście thirteen dreizehn тринадцять тринадцать"),
    (14, "czternaście fourteen vierzehn чотирнадцять четырнадцать"),
    (15, "piętnaście fifteen fünfzehn п'ятнадцять пятнадцать"),
    (16, "szesnaście sixteen sechzehn шістнадцять шестнадцать"),
    (17, "siedemnaście seventeen siebzehn сімнадцять семнадцать"),
    (18, "osiemnaście eighteen achtzehn вісімнадцять восемнадцать"),
    (19, "dziewiętnaście nineteen neunzehn дев'ятнадцять девятнадцать"),
)
TENS = _table(
    (20, "dwadzieścia twenty zwanzig двадцять двадцать"),
    (30, "trzydzieści thirty dreißig тридцять тридцать"),
    (40, "czterdzieści forty vierzig сорок"),
    (50, "pięćdziesiąt fifty fünfzig п'ятдесят пятьдесят"),
    (60, "sześćdziesiąt sixty sechzig шістдесят шестьдесят"),
    (70, "siedemdziesiąt seventy siebzig сімдесят семьдесят"),
    (80, "osiemdziesiąt eighty achtzig вісімдесят восемьдесят"),
    (90, "dziewięćdziesiąt ninety neunzig дев'яносто девяносто"),
)
HUNDREDS = _table(
    (100, "sto сто"),
    (200, "dwieście двісті двести"),
    (300, "trzysta триста"),
    (400, "czterysta чотириста четыреста"),
    (500, "pięćset п'ятсот пятьсот"),
    (600, "sześćset шістсот шестьсот"),
    (700, "siedemset сімсот семьсот"),
    (800, "osiemset вісімсот восемьсот"),
    (900, "dziewięćset дев'ятсот девятьсот"),
)
# Ordinals close a dictated group in the Slavic languages ("нуль шістдесят сьомий", "zero sześćdziesiąt siódmy").
# They count only inside a number that has already started, never as its first word.
ORDINALS = _table(
    (1, "pierwszy перший первый"),
    (2, "drugi другий второй"),
    (3, "trzeci третій третий"),
    (4, "czwarty четвертий четвертый четвёртый"),
    (5, "piąty п'ятий пятый"),
    (6, "szósty шостий шестой"),
    (7, "siódmy сьомий седьмой"),
    (8, "ósmy восьмий восьмой"),
    (9, "dziewiąty дев'ятий девятый"),
)
# English "eight hundred" / German "acht hundert": a multiplier after a unit.
_HUNDRED_WORDS = frozenset({"hundred", "hundert"})
# English "oh" / "o" read as zero next to another English digit word ("five oh nine", "o seven seven").
_ZERO_LETTERS = frozenset({"oh", "o"})
_ENGLISH_DIGITS = frozenset(
    {"zero", "nought", "naught", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"}
    | {"oh", "o", "double", "triple"}
)
# "double five" / "triple zero" (English dictation).
_REPEAT = {"double": 2, "triple": 3}
# English "one hundred and five", German "hundertundfünf".
_FILLERS = frozenset({"and", "und"})
# Hesitations inside a dictated number, matched after folding: Polish eee/yyy/eem, English um/uh/erm, German äh/ähm/ehm,
# Ukrainian е/ем/ну. Skipped only once the number has started. Not "u" (Polish "at"), "er" (German "he") or "oh".
_HESITATION = re.compile(r"e{2,}m*|e+m+|e+h+m*|y+m*|m{2,}|h+m+|u+m+|u+h+m*|e+r+m+|a+h+m*|е+м*|ну")
# Words that make the number an amount ("dwa tysiące pięćset"): never bridged.
_MAGNITUDE = re.compile(r"tysi|tys$|thousand|tausend|тисяч|тыс|mili|mln$|млн$|мільйон|миллион")
# A thousand word inside an account number read in groups of four (see `spoken_digits`).
_THOUSAND_WORDS = frozenset(
    fold(word) for word in "tysiąc tysiące tysięcy thousand tausend тисяча тисячі тисяч тысяча тысячи тысяч".split()
)
# Words that announce an account number.
_ACCOUNT_WORD = re.compile(
    r"(?<!\w)(?:kont[aou]\w*|konto\w*|rachun\w*|account\w*|iban\w*|nrb|kontonummer\w*|bankverbindung\w*|рахун\w*)",
    re.IGNORECASE,
)
_DE_UNITS = {word: value for word, value in UNITS.items() if word.isascii() and value > 0} | {"ein": 1}
# German umlauts spelled out ("fuenf", "zwoelf"), tried when the word is not a number as written.
_UMLAUT_DIGRAPHS = (("ue", "u"), ("oe", "o"), ("ae", "a"))
# Ukrainian "п'ять" / "дев'ять" split at the apostrophe by speech-to-text: "п ять", "п-ятдесят".
_SPLIT_HEADS = frozenset({"п", "дев"})
# Words of an expiry date: the number after them is a year or a month, not more of the number ("ABC123458 ważny do
# 2030", "4111 1111 1111 1111 ważna do 12/27"). Matched after folding.
_EXPIRY = re.compile(r"wazn\w*|gultig\w*|gueltig\w*|valid\w*|expir\w*|do|bis|until|till|дійсн\w*|действ\w*|до|по")
# A written date or clock time next to the bridge words is not a part of the number ("... vom 15.03.2026").
_DATE = re.compile(r"\d{1,2}[./]\d{1,2}[./]\d{2,4}|\d{1,2}:\d{2}")

Token = tuple[str, int, int]


def _german_below_hundred(word: str) -> int | None:
    if not word:
        return 0
    for table in (UNITS, TEENS, TENS):
        if word in table and word.isascii():
            return table[word]
    if "und" in word:  # "sechsundsiebzig"
        unit, _, tens = word.partition("und")
        if unit in _DE_UNITS and tens in TENS:
            return _DE_UNITS[unit] + TENS[tens]
    return None


def _german_compound(word: str) -> int | None:
    """ "achthundertsechsundsiebzig" -> 876, "zweiundneunzig" -> 92; None for anything else."""
    if not word.isascii() or len(word) > 40:
        return None
    if "hundert" in word:
        head, _, tail = word.partition("hundert")
        multiplier = 1 if head == "" else _DE_UNITS.get(head)
        rest = _german_below_hundred(tail.removeprefix("und"))
        if multiplier is None or rest is None:
            return None
        return multiplier * 100 + rest
    if "und" in word:
        return _german_below_hundred(word)
    return None


class _Group:
    """One spoken number ("osiemset siedemdziesiąt sześć") being put together."""

    def __init__(self) -> None:
        self.hundreds: int | None = None
        self.tens: int | None = None
        self.unit: int | None = None
        self.closed = False

    @property
    def empty(self) -> bool:
        return self.hundreds is None and self.tens is None and self.unit is None

    def digits(self) -> str:
        return str((self.hundreds or 0) + (self.tens or 0) + (self.unit or 0))

    def take(self, value: int) -> bool:
        """Adds a word's value if it continues this number; False when it starts a new one."""
        if self.closed:
            return False
        if value >= 100:
            if not self.empty:
                return False
            self.hundreds = value
            if value % 100:  # a German compound with its own tens/units: complete
                self.closed = True
            return True
        if value >= 10:
            if self.tens is not None or self.unit is not None:
                return False
            self.tens = value
            if value < 20 or value % 10:  # a teen or "zweiundneunzig" takes no unit after it
                self.closed = True
            return True
        if value == 0:
            if not self.empty:
                return False
            self.unit = 0
            self.closed = True  # "zero" is a digit of its own
            return True
        if self.unit is not None:
            return False
        self.unit = value
        self.closed = True
        return True


def _lookup(word: str) -> int | None:
    for table in (UNITS, TEENS, TENS, HUNDREDS):
        if word in table:
            return table[word]
    return _german_compound(word)


def _word_value(word: str) -> int | None:
    value = _lookup(word)
    if value is None and word.isascii():
        respelled = word
        for digraph, vowel in _UMLAUT_DIGRAPHS:
            respelled = respelled.replace(digraph, vowel)
        if respelled != word:
            value = _lookup(respelled)
    return value


def spoken_number_value(word: str) -> int | None:
    """The value of one cardinal number word in any supported language ("czternaście", "dreißig"), or None."""
    return _word_value(fold(word))


def _is_number_word(word: str) -> bool:
    folded = fold(word)
    return word.isdigit() or folded in _REPEAT or _word_value(folded) is not None


def _zero_letter(tokens: list[Token], i: int) -> bool:
    """ "oh" / "o" standing next to an English digit word."""
    if fold(tokens[i][0]) not in _ZERO_LETTERS:
        return False
    neighbours = [tokens[j][0] for j in (i - 1, i + 1) if 0 <= j < len(tokens)]
    return any(fold(word) in _ENGLISH_DIGITS for word in neighbours)


def _thousands_group(text: str, tokens: list[Token], i: int, multiplier: int) -> tuple[str, int]:
    """ "tysiąc dziewięćdziesiąt" (1090), "dwa tysiące osiemset" (2800): the four digits of a group read with a thousand
    word at `i`, and the index after it. Only words below a thousand follow; digits never do."""
    group = _Group()
    j = i + 1
    while j < len(tokens) and not tokens[j][0].isdigit() and not _PAUSE.search(text, tokens[j - 1][2], tokens[j][1]):
        value = _word_value(fold(tokens[j][0]))
        if value is None or not group.take(value):
            break
        j += 1
    rest = 0 if group.empty else int(group.digits())
    return str(multiplier * 1000 + rest), j


def spoken_digits(text: str, tokens: list[Token], *, thousands: bool = False) -> tuple[str, list[str], int, int] | None:
    """Digits of the number spoken by the leading tokens, its groups, how many tokens it used and how many of the
    groups were set apart by a pause.

    With `thousands` (an account word was said before), a thousand word makes one four-digit group of an account
    number read in fours ("sześćdziesiąt jeden, tysiąc dziewięćdziesiąt, tysiąc czternaście, ..."); otherwise it ends
    the number, as an amount it usually is."""
    groups: list[str] = []
    group = _Group()
    used = 0
    repeat = 0
    pauses = 0
    i = 0

    def close() -> None:
        nonlocal group
        if not group.empty:
            groups.append(group.digits())
            group = _Group()

    while i < len(tokens) and i < _MAX_TOKENS:
        word = tokens[i][0]
        if i > 0 and _PAUSE.search(text, tokens[i - 1][2], tokens[i][1]):
            pauses += 1
            close()
        if word.isdigit():  # digits mixed into the words ("zero 9", "PL 27 jedenaście")
            close()
            groups.append(word)
            used = i + 1
            i += 1
            continue
        folded = fold(word)
        started = bool(groups) or not group.empty
        if folded in _REPEAT and i + 1 < len(tokens):
            repeat = _REPEAT[folded]
            i += 1
            continue
        if started and i + 1 < len(tokens) and _HESITATION.fullmatch(folded):
            i += 1
            continue
        if folded in _FILLERS and group.hundreds is not None and not group.closed:
            i += 1
            continue
        if folded == "und" and group.unit and group.tens is None and i + 1 < len(tokens):
            tens = TENS.get(fold(tokens[i + 1][0]))  # "vier und dreißig"
            if tens is not None and fold(tokens[i + 1][0]).isascii():
                group.tens = tens
                group.closed = True
                used = i + 2
                i += 2
                continue
        if folded in _HUNDRED_WORDS and group.unit is not None and group.hundreds is None and group.tens is None:
            group.hundreds, group.unit = group.unit * 100, None
            group.closed = False
            used = i + 1
            i += 1
            continue
        if thousands and folded in _THOUSAND_WORDS:
            if group.empty:
                multiplier = 1
            elif group.unit and group.hundreds is None and group.tens is None and group.unit > 1:
                multiplier, group = group.unit, _Group()  # "dwa tysiące": the unit belongs to the thousand
            else:
                break
            four, i = _thousands_group(text, tokens, i, multiplier)
            close()
            groups.append(four)
            used = i
            continue
        if _zero_letter(tokens, i):
            value: int | None = 0
        elif started and folded in ORDINALS:
            value = ORDINALS[folded]
        else:
            value = _word_value(folded)
        if value is None:
            break
        if repeat and value < 10:
            close()
            groups.append(str(value) * repeat)
            repeat = 0
        elif not group.take(value):
            close()
            group.take(value)
        used = i + 1
        i += 1
    close()
    if used == 0:
        return None
    return "".join(groups), groups, used, pauses


def tokens(text: str) -> list[Token]:
    """Words and digit runs; a Ukrainian number split at its apostrophe ("п ять") is one word again."""
    found: list[Token] = []
    for match in _TOKEN.finditer(text):
        word, start, end = match.group(0), match.start(), match.end()
        if found and found[-1][0].lower() in _SPLIT_HEADS and word.lower().startswith("ят"):
            head, head_start, head_end = found[-1]
            if text[head_end:start] in (" ", "-", "–"):
                found[-1] = (f"{head}'{word}", head_start, end)
                continue
        found.append((word, start, end))
    return found


def may_start(run: list[Token], i: int) -> bool:
    """Whether a dictated number can begin with this token (cheap check before building a run)."""
    if _is_number_word(run[i][0]):
        return True
    return i + 1 < len(run) and _zero_letter(run, i) and _is_number_word(run[i + 1][0])


def _counting(groups: list[str]) -> bool:
    """ "jeden, dwa, trzy, cztery, ..." and "five, ten, fifteen, twenty" are lists, not numbers."""
    if len(groups) < 3:
        return False
    values = [int(group) for group in groups]
    step = values[1] - values[0]
    return step > 0 and all(b - a == step for a, b in zip(values, values[1:], strict=False))


def _amounts_list(groups: list[str], pauses: int) -> bool:
    """ "pięćset dwadzieścia, sześćset trzydzieści, siedemset czterdzieści": every item two or three digits, each set
    apart by a comma. A phone number dictated in hundreds looks the same, so this is only asked when no number word
    announced it."""
    return len(groups) >= 2 and pauses == len(groups) - 1 and all(2 <= len(group) <= 3 for group in groups)


def _run(text: str, found: list[Token], i: int) -> list[Token]:
    """The tokens from `i` that are joined only by gaps a dictated number can have."""
    run = [found[i]]
    for j in range(i + 1, min(len(found), i + _MAX_TOKENS)):
        if not _GAP.fullmatch(text[found[j - 1][2] : found[j][1]]):
            break
        run.append(found[j])
    return run


def _bridge(text: str, run: list[Token], used: int) -> tuple[str, list[str], int, bool] | None:
    """The number that continues after one or two ordinary words ("..., tak, jeden pięć zero ...").

    Returns its digits, its groups, the number of run tokens used up to its end and whether it was spoken in words.
    None when either part is followed by a currency or unit, the continuation is a date or a whole number of its own
    (nine or more digits), or the words in between are amount words ("tysiące"), expiry words ("ważny do"), announce a
    new number ("a PESEL ...") or name an order ("zamówienie").
    """
    if used >= len(run) or is_amount_or_time(text, run[used - 1][2]):
        return None
    if _DATE.search(text, run[0][1], run[used - 1][2]):
        return None
    for skipped in range(1, _MAX_BRIDGE_WORDS + 1):
        resume = used + skipped
        if resume >= len(run):
            return None
        word = run[resume - 1][0]
        if (
            word.isdigit()
            or _MAGNITUDE.search(fold(word))
            or _EXPIRY.fullmatch(fold(word))
            or is_identifier_word(word)
            or is_order_word(word)
        ):
            return None
        if not may_start(run, resume):
            continue
        spoken = spoken_digits(text, run[resume:])
        if spoken is None:
            return None
        digits, groups, more_used, _ = spoken
        part = run[resume : resume + more_used]
        if is_amount_or_time(text, part[-1][2]) or _DATE.search(text, part[0][1], part[-1][2]):
            return None
        if len(digits) >= MIN_DIGITS:
            return None  # a whole number of its own ("... albo 050 123 45 67"), masked on its own
        return digits, groups, resume + more_used, any(not token[0].isdigit() for token in part)
    return None


def find(text: str) -> list[Hit]:
    """Identifiers dictated as number words, in any supported language."""
    found = tokens(text)
    hits: list[Hit] = []
    i = 0
    while i < len(found):
        if not may_start(found, i):
            i += 1
            continue
        run = _run(text, found, i)
        start = run[0][1]
        account = _ACCOUNT_WORD.search(lead(text, start, 60)) is not None
        spoken = spoken_digits(text, run, thousands=account)
        if spoken is None:
            i += 1
            continue
        digits, groups, used, pauses = spoken
        window_start = max(0, start - _LEAD_WINDOW)
        lead_match = _COUNTRY_LEAD.search(text[window_start:start])
        country = lead_match.group(1) + lead_match.group(2) if lead_match else ""
        if country in _LABELS:
            lead_match, country = None, ""
        before = lead(text, start, 80)
        announced = has_identifier_word(text, start)
        has_word = any(not token[0].isdigit() for token in run[:used])
        bridged = False
        for _ in range(_MAX_BRIDGES):
            more = _bridge(text, run, used)
            if more is None:
                break
            more_digits, more_groups, more_used, more_has_word = more
            # Without a number word before it, the joined digits must be spoken (not two written numbers that happen
            # to stand near each other) and pass a checksum or a number plan.
            proven = (has_word or more_has_word) and classify(digits + more_digits, country, before) != GENERIC
            if not (announced or proven):
                break
            # A whole account number ends there ("konto PL61 ... 2874 w ciągu 5 dni"), unless the joined digits pass a
            # checksum too.
            if (
                classify(digits, country, before) in _WHOLE_TYPES
                and classify(digits + more_digits, country, before) not in CHECKSUM_TYPES
            ):
                break
            digits, groups, used, bridged = digits + more_digits, groups + more_groups, more_used, True
        end = run[used - 1][2]
        if (has_word or bridged) and len(digits) >= MIN_DIGITS and not is_amount_or_time(text, end):
            label = classify(digits, country, before)
            is_list = not announced and not bridged and (_counting(groups) or _amounts_list(groups, pauses))
            kind = TYPES.get(label)
            if kind is not None and not (is_list and label not in CHECKSUM_TYPES):
                span_start = window_start + lead_match.start(1) if lead_match else start
                hits.append(Hit(span_start, end, kind, SCORE))
        i += used
    return hits


# A long number as speech-to-text writes it in Polish: digit groups with magnitude words, "92 miliardy 71 milionów 509
# tysięcy 876". Each magnitude word follows a group of one to three digits (a bare "miliard" is one miliard) and the
# number ends in a group of units, so a round amount ("1 miliard 100 milionów") never matches. The units group must end
# the number: no shorter prefix of "... 124 tysiące 500,00 zł" is taken. At most five magnitude words (a biliard is
# 10^15), so the pattern is bounded.
_MAGNITUDE_WORD = (
    r"tysi[aą]c[e]?|tysi[eę]cy|milion(?:y|[oó]w)?|miliard(?:y|[oó]w)?|bilion(?:y|[oó]w)?|biliard(?:y|[oó]w)?"
)
_MAGNITUDE_NUMBER = re.compile(
    rf"(?<![\w.,])(?<!\d\s)(?:[1-9]\d{{0,2}}\s{{1,3}})?(?:{_MAGNITUDE_WORD})"
    rf"(?:\s{{1,3}}(?:[1-9]\d{{0,2}}\s{{1,3}})?(?:{_MAGNITUDE_WORD})){{0,4}}"
    rf"\s{{1,3}}[1-9]\d{{0,2}}(?![\w]|[.,]\d|\s{{1,3}}\d|\s{{1,3}}(?:{_MAGNITUDE_WORD}))",
    re.IGNORECASE,
)
_MAGNITUDE_PART = re.compile(rf"(?:([1-9]\d{{0,2}})\s{{1,3}})?({_MAGNITUDE_WORD})", re.IGNORECASE)
# Powers of ten by the folded stem: biliard 10^15, bilion 10^12, miliard 10^9, milion 10^6, tysiąc 10^3.
_MAGNITUDE_POWERS = (("biliard", 15), ("bilion", 12), ("miliard", 9), ("milion", 6), ("tysi", 3))


def magnitude_numbers(text: str) -> Iterator[tuple[str, int, int]]:
    """The digits of each number written with Polish magnitude words, with its start and end.

    "92 miliardy 71 milionów 509 tysięcy 876" is 92071509876: the value is positional, a skipped magnitude is a group
    of zeros. The magnitudes must fall strictly; anything else is not one number. Nothing is classified: the caller
    decides what the digits are.
    """
    for match in _MAGNITUDE_NUMBER.finditer(text):
        value = 0
        last_power = 18
        tail_start = 0
        for part in _MAGNITUDE_PART.finditer(match.group()):
            power = next(p for stem, p in _MAGNITUDE_POWERS if fold(part.group(2)).startswith(stem))
            if power >= last_power:
                break
            value += int(part.group(1) or 1) * 10**power
            last_power, tail_start = power, part.end()
        else:
            value += int(match.group()[tail_start:])
            yield str(value), match.start(), match.end()


# How far ahead a dictated number is read: room for _MAX_TOKENS words, so the work stays linear.
_DICTATED_WINDOW = 600


def dictated_number(text: str, start: int, *, hesitation_first: bool = False) -> tuple[str, int] | None:
    """The digits of the number dictated right at `start` (number words, digit runs or both) and where it ends.

    With `hesitation_first` one hesitation word may stand before the number ("ee, 2 4 0 ..."), skipped as one inside
    it is. None when no number starts there. Nothing is bridged and nothing is classified: the caller decides what the
    digits are.
    """
    head = text[start : start + _DICTATED_WINDOW]
    found = tokens(head)
    if (
        hesitation_first
        and len(found) > 1
        and found[0][1] == 0
        and _HESITATION.fullmatch(fold(found[0][0]))
        and _GAP.fullmatch(head[found[0][2] : found[1][1]])
    ):
        return dictated_number(text, start + found[1][1])
    if not found or found[0][1] != 0 or not may_start(found, 0):
        return None
    run = _run(head, found, 0)
    spoken = spoken_digits(head, run)
    if spoken is None:
        return None
    digits, _, used, _ = spoken
    return digits, start + run[used - 1][2]
