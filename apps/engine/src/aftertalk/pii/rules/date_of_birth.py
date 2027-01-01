"""Dates of birth, found in every turn whatever its language.

Dates in general are not masked: QA reports need appointment, payment and delivery dates. A date counts as a date of
birth only when a birth word announces it ("urodzony 12 maja 1985", "date of birth: 12/05/1985", "geboren am
12.05.1985", "народився 12 травня 1985 року"). One birth word announces one date: the first date after it, or, when
none follows, the date right before it ("12 maja 1985 się urodziłem"). Other dates in the sentence stay readable.

Dates are found as speech-to-text writes them, in Polish, English, German, Ukrainian and Russian wording:
- with digits: "12.05.1985", "12/05/85", "12 05 1985", "12,05,1985", "1985-05-12", "1985-05-12T00:00", and
  "12051985" right after a birth word;
- with a month name, with or without a year: "12 maja 1985", "May 12th", "12. Mai";
- with the day as an ordinal or cardinal word before a month name: "dwunastego maja", "dwanaście maja", "am zwölften
  Mai 1985", "the twelfth of May", "May twelve", "дванадцятого травня", and a year said in words after it;
- as a year alone after a birth-year word: "rocznik 85", "rok urodzenia 1985", "Jahrgang 85", "born in 85".

A date right after a word for another dated thing ("wizyta 12.05.2025", "umowa z 12.05.2024", "the delivery is on
...") is not a date of birth. The cloud also took the first date of a turn that answers a question about the date of
birth in the previous turn; `analyze` sees one text, so that is left to a caller that joins turns.

Every pattern is bounded (no nested or unbounded repetition), so a long adversarial turn cannot make the regex engine
backtrack.
"""

import re
from bisect import bisect_left, bisect_right

from aftertalk.pii.rules.base import Hit
from aftertalk.pii.rules.context import ORDER_WORDS
from aftertalk.pii.rules.units import AMOUNT_AFTER

SCORE = 0.9

# Words that say the date is somebody's date of birth, in Polish, English, German, Ukrainian and Russian.
BIRTH_WORDS = (
    r"urodz\w*|rocznik\w*"
    r"|born|birth\w*|d\.?o\.?b\.?(?!\w)"
    r"|gebor\w*|geburt\w*|geb\.|jahrgang\w*"
    r"|народи\w*|народж\w*|рожден\w*|родил\w*|родивш\w*"
)
_BIRTH = re.compile(rf"(?<!\w)(?:{BIRTH_WORDS})", re.IGNORECASE)
# A birthday of a company, a shop or a sale is not a person's: "Na urodziny firmy 15 maja robimy promocję", "Birthday
# sale ends on May 12", "Geburtstagsaktion".
_EVENT_AFTER = re.compile(
    r"\w{0,12}\s{1,3}(?:[^\W\d_]{1,12}\s{1,3})?(?:firm\w*|sklep\w*|marki|salon\w*|sale|promo\w*|shop\w*|stores?"
    r"|compan\w*|brand\w*|aktion\w*|rabat\w*|discount\w*|deals?|offers?|магазин\w*|компанії|акці\w*)(?!\w)",
    re.IGNORECASE,
)

_MONTH = (
    r"(?:stycz\w{2,5}|lut(?:y|ego|ym)|mar(?:zec|ca|cu)|kwie\w{3,6}|maj(?:a|u)?|czerw\w{2,5}|lip(?:iec|ca|cu)"
    r"|sierp\w{2,5}|wrze\w{3,6}|październik\w{0,2}|pazdziernik\w{0,2}|listopad\w{0,2}|grud\w{2,5}"
    r"|january|february|march|april|may|june|july|august|september|october|november|december"
    r"|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec"
    r"|januar|februar|märz|maerz|mai|juni|juli|oktober|dezember"
    r"|січ\w{2,4}|лют\w{2,4}|берез\w{2,4}|квіт\w{2,4}|трав\w{2,4}|черв\w{2,4}|лип\w{2,4}|серп\w{2,4}"
    r"|верес\w{2,4}|жовт\w{2,4}|листопад\w{0,2}|груд\w{2,4}"
    r"|январ\w|феврал\w|март\w?|апрел\w|ма[йя]|июн\w|июл\w|август\w?|сентябр\w|октябр\w|ноябр\w|декабр\w)"
)
_YEAR = r"(?:19|20)\d{2}"
# "roku", "r.", "року", "р.", "года", "г." after a year.
_YEAR_WORD = r"(?:\s?(?:roku|r\.|року|р\.|года|г\.))?"
_DAY = r"\d{1,2}(?:\.|-?(?:go|ego|st|nd|rd|th|го|ого|е))?"

# The day of the month as an ordinal word (first to thirty-first), as it is said before a month name.
_ORDINAL_PL = (
    r"(?:(?:dwudziestego|trzydziestego|dwudziesty|trzydziesty)\s)?"
    r"(?:pierwsz|drug|trzeci|czwart|pi[ąa]t|sz[óo]st|si[óo]dm|[óo]sm|dziewi[ąa]t|dziesi[ąa]t|jedenast|dwunast"
    r"|trzynast|czternast|pi[ęe]tnast|szesnast|siedemnast|osiemnast|dziewi[ęe]tnast|dwudziest|trzydziest)"
    r"(?:ego|iego|y|i)"
)
_ORDINAL_DE = (
    r"(?:(?:(?:ein|zwei|drei|vier|fünf|sechs|sieben|acht|neun)und)?(?:zwanzig|dreißig|dreissig)ste"
    r"|(?:drei|vier|fünf|sech|sieb|acht|neun)zehnte"
    r"|erste|zweite|dritte|vierte|fünfte|sechste|siebte|achte|neunte|zehnte|elfte|zwölfte)[nr]?"
)
_ORDINAL_EN = (
    r"(?:(?:twenty|thirty)[\s\-])?(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth)"
    r"|tenth|eleventh|twelfth|(?:thir|four|fif|six|seven|eigh|nine)teenth|twentieth|thirtieth"
)
_ORDINAL_UK = (
    r"(?:(?:двадцять|тридцять|двадцать|тридцать)\s)?"
    r"(?:перш|друг|трет[ьі]|четверт|п['’ʼ]?ят|шост|сьом|восьм|дев['’ʼ]?ят|десят|одинадцят|дванадцят|тринадцят"
    r"|чотирнадцят|п['’ʼ]?ятнадцят|шістнадцят|сімнадцят|вісімнадцят|дев['’ʼ]?ятнадцят|двадцят|тридцят"
    r"|перв|втор|четв[её]рт|шест|седьм|девят|одиннадцат|двенадцат|тринадцат|четырнадцат|пятнадцат"
    r"|шестнадцат|семнадцат|восемнадцат|девятнадцат|двадцат|тридцат)"
    r"(?:ого|его|е|ое)"
)
_ORDINAL = rf"(?:{_ORDINAL_PL}|{_ORDINAL_DE}|{_ORDINAL_EN}|{_ORDINAL_UK})"

# The day of the month as a cardinal word (one to thirty-one), as speech-to-text sometimes writes it before a
# month name ("dwanaście maja", "zwölf Mai", "twelve May", "дванадцять травня").
_CARDINAL_PL = (
    r"(?:(?:dwadzie[śs]cia|trzydzie[śs]ci)\s)?(?:jeden|dwa|trzy|cztery|pi[ęe][ćc]|sze[śs][ćc]|siedem|osiem"
    r"|dziewi[ęe][ćc])"
    r"|dziesi[ęe][ćc]|jedena[śs]cie|dwana[śs]cie|trzyna[śs]cie|czterna[śs]cie|pi[ęe]tna[śs]cie|szesna[śs]cie"
    r"|siedemna[śs]cie|osiemna[śs]cie|dziewi[ęe]tna[śs]cie|dwadzie[śs]cia|trzydzie[śs]ci"
)
_CARDINAL_EN = (
    r"(?:(?:twenty|thirty)[\s\-])?(?:one|two|three|four|five|six|seven|eight|nine)"
    r"|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty"
)
_CARDINAL_DE = (
    r"(?:(?:ein|zwei|drei|vier|fünf|sechs|sieben|acht|neun)und)?(?:zwanzig|dreißig|dreissig)"
    r"|eins?|zwei|drei|vier|fünf|sechs|sieben|acht|neun|zehn|elf|zwölf|(?:drei|vier|fünf|sech|sieb|acht|neun)zehn"
)
_CARDINAL_UK = (
    r"(?:(?:двадцять|тридцять|двадцать|тридцать)\s)?(?:один|одна|два|дві|три|чотири|четыре|п['’ʼ]?ять|шість"
    r"|шесть|сім|семь|вісім|восемь|дев['’ʼ]?ять)"
    r"|десять|одинадцять|одиннадцать|дванадцять|двенадцать|тринадцять|тринадцать|чотирнадцять|четырнадцать"
    r"|п['’ʼ]?ятнадцять|шістнадцять|шестнадцать|сімнадцять|семнадцать|вісімнадцять|восемнадцать"
    r"|дев['’ʼ]?ятнадцять|девятнадцать|двадцять|двадцать|тридцять|тридцать"
)
_CARDINAL = rf"(?:{_CARDINAL_PL}|{_CARDINAL_DE}|{_CARDINAL_EN}|{_CARDINAL_UK})"

# A year said in words after a month name. Polish, Ukrainian and Russian: "tysiąc ... roku" with at most five
# words between; German: one compound word; English: "nineteen eighty-five", "two thousand and five".
_WORD = r"[^\W\d_]+(?:['’ʼ][^\W\d_]+)?"
_EN_NUMBER = (
    r"(?:oh|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen"
    r"|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred)"
)
_SPOKEN_YEAR = (
    rf"(?:(?:tysi[ąa]c|dwa\stysi[ąa]ce|тисяча|дві\sтисячі|тысяча|две\sтысячи)(?:\s{_WORD}){{0,5}}?\s(?:roku|року|года)"
    # The century left out: "osiemdziesiątego piątego roku", "вісімдесят п'ятого року", "восемьдесят пятого года"
    rf"|(?:{_WORD}\s){{0,2}}(?:[^\W\d_]+['’ʼ])?[^\W\d_]+(?:ego|ого)\s(?:roku|року|года)"
    r"|(?:neunzehnhundert|zweitausend)[^\W\d_]{0,30}"
    rf"|(?:nineteen|two\sthousand)(?:[\s\-](?:and\s)?{_EN_NUMBER}){{0,3}})"
)
_YEAR_AFTER_MONTH = rf"(?:,?\s(?:{_YEAR}|'?\d{{2}}(?!\d)){_YEAR_WORD}|,?\s{_SPOKEN_YEAR})?"

_DATE = re.compile(
    r"(?<![\w/\-])(?<!\d[.,])(?:"
    # 1985-05-12, 1985-05-12T00:00:00Z, 1985-05-12 00:00
    r"\d{4}[./\-]\d{1,2}[./\-]\d{1,2}(?:[T\s]\d{2}:\d{2}(?::\d{2})?(?:Z|[+\-]\d{2}:?\d{2})?)?"
    # 12.05.1985, 12/05/85, 12-05-1985, 12. 05. 1985, 12 05 1985, 12,05,1985
    rf"|\d{{1,2}}(?:\s?[./,\-]\s?|\s)\d{{1,2}}(?:\s?[./,\-]\s?|\s)(?:\d{{4}}|\d{{2}})(?!\d){_YEAR_WORD}"
    # 12051985, 19850512 (kept only right after a birth word, and only when it reads as a date)
    r"|(?P<compact>\d{8})"
    # 12 maja 1985, 12th of May 1985, 12. Mai, 12 травня 1985 року, 12 maja tysiąc ... roku
    rf"|{_DAY}\s(?:of\s)?{_MONTH}{_YEAR_AFTER_MONTH}"
    # dwunastego maja, am zwölften Mai 1985, the twelfth of May, дванадцятого травня ... року
    rf"|{_ORDINAL}\s(?:of\s)?{_MONTH}{_YEAR_AFTER_MONTH}"
    # dwanaście maja 1985, zwölf Mai 1985, twelve May 1985, дванадцять травня 1985 року
    rf"|{_CARDINAL}\s(?:of\s)?{_MONTH}{_YEAR_AFTER_MONTH}"
    # May 12th, 1985; May 12; May the twelfth; May twelve
    rf"|{_MONTH}\s(?:{_DAY}|(?:the\s)?(?:{_ORDINAL_EN})|(?:{_CARDINAL_EN})(?![\w\-])){_YEAR_AFTER_MONTH}"
    # maj 1985
    rf"|{_MONTH}\s{_YEAR}{_YEAR_WORD}"
    # 1985
    rf"|{_YEAR}{_YEAR_WORD}"
    r")(?![\w/\-]|[.,]\d)",
    re.IGNORECASE,
)

# A word for the year of birth and the year after it, two or four digits: "rocznik 85", "rok urodzenia 1985",
# "Jahrgang 85", "geboren 85", "born in '85", "рік народження 1985", "года рождения 85".
_BIRTH_YEAR = re.compile(
    r"(?<!\w)(?:rocznik\w{0,3}|rok\w{0,2}\surodzenia|urodzon\w{1,3}\sw(?:\sroku)?"
    r"|jahrgang|geburtsjahr|geboren(?:\s(?:im\sjahr|in))?"
    r"|born\sin|year\sof\sbirth(?:\sis)?|birth\syear(?:\sis)?"
    r"|р[іо]к\w{0,2}\sнародження|народи\w{1,5}\s(?:у|в)|год\w{0,2}\sрождения|родил\w{1,3}\sв)"
    rf"[\s:,]{{1,3}}(?:to\s|is\s|ist\s)?(?P<year>{_YEAR}|'?\d{{2}})(?!\d|[.,/\-]\d){_YEAR_WORD}",
    re.IGNORECASE,
)

# A vehicle, a model or a wine has a year too: "auto rocznik 2019", "Fahrzeug Jahrgang 2019", "model 2019". After
# such a word (and at most two more) a birth-year word is the thing's year, and a bare year is the model's.
_THING = (
    r"auto\w{0,3}|samoch[oó]d\w{0,3}|pojazd\w{0,3}|motocykl\w{0,3}|motor\w{0,3}|wino|wina|model\w{0,3}"
    r"|cars?|vehicles?|bikes?|wines?|wagen|fahrzeug\w{0,3}|modell\w{0,3}|wein\w{0,3}"
    r"|авто\w{0,6}|машин\w{0,3}|модел\w{0,3}|вин[оа]"
)
_THING_BEFORE = re.compile(rf"(?<!\w)(?:{_THING})(?:\s{{1,3}}[^\W\d_]{{1,12}}){{0,2}}[\s:,]{{1,3}}$", re.IGNORECASE)
_MODEL_BEFORE = re.compile(r"(?<!\w)(?:model\w{0,3}|modell\w{0,3}|модел\w{0,3}|version|wersj\w{0,2})\s{1,3}$", re.I)
_THING_WINDOW = 40


def _is_event(text: str, word: re.Match[str]) -> bool:
    """A birthday word ("urodziny", "Birthday", "Geburtstag...") followed by a company, shop or sale word."""
    lowered = word.group().casefold()
    if not lowered.startswith(("urodzin", "birthday", "geburtstag")):
        return False
    return _EVENT_AFTER.match(text, word.end()) is not None or "aktion" in lowered or "sale" in lowered


def _thing_before(text: str, start: int, pattern: re.Pattern[str] = _THING_BEFORE) -> bool:
    return pattern.search(text, max(0, start - _THING_WINDOW), start) is not None


# The birth word and its date stand in one sentence: the date starts this far after the word, or ends this
# far before it.
BIRTH_WINDOW_AFTER_WORD = 120
BIRTH_WINDOW_BEFORE_WORD = 40

# Words for the other dates of a call. A date right after one of them ("wizyta 12.05.2025", "umowa z 12.05.2024",
# "the delivery is on 12/05", "Termin ist am 12. Mai") is that thing's date, not a date of birth.
_OTHER_DATE_WORDS = (
    rf"{ORDER_WORDS}"
    r"|wizyt\w*|termin\w*|dostaw\w*|płatno\w*|platno\w*|spotkani\w*|rezerwacj\w*|zakup\w*|wysył\w*|wysyl\w*"
    r"|appointments?|deliver\w*|payments?|meetings?|bookings?|visits?|purchase\w*"
    r"|lieferung\w*|zahlung\w*|besuch\w*|buchung\w*|kauf\w*"
    r"|візит\w*|доставк\w*|оплат\w*|зустріч\w*|встреч\w*|рахун\w*|сч[её]т\w*|покупк\w*"
    r"|przelew\w*|zwrot\w*|transfer\w*|refund\w*|call\w*|überweisung\w*|ueberweisung\w*|переказ\w*|перевод\w*"
)
# The word, then at most two short words, then the date. A colon after the word keeps the date a date of birth
# ("data urodzenia z umowy: 12.05.1985").
_TIED_TO_OTHER = re.compile(
    rf"(?<!\w)(?:{_OTHER_DATE_WORDS})(?:[\s,]{{1,2}}[^\W\d_]{{1,6}}){{0,2}}[\s,]{{1,2}}$", re.IGNORECASE
)
_TIED_WINDOW = 40


# A year alone ("1985") is a date of birth only right after its birth word ("urodziłem się w 1985", "born in
# 1985"): further on, "Urodziłem się w Krakowie, a mam 2000 złotych długu" is an amount, not a year of birth.
_BARE_YEAR = re.compile(rf"{_YEAR}{_YEAR_WORD}", re.IGNORECASE)
_BARE_YEAR_GAP = 16
# A sentence ends between the birth word and the date: "Data urodzenia potwierdzona, dziękuję. Przelew wyślemy 15
# maja." A question mark doesn't end it: "Data urodzenia? 12 maja 1985."
_SENTENCE_END = re.compile(r"[.!]\s")


def _bare_year(date: re.Match[str]) -> bool:
    return _BARE_YEAR.fullmatch(date.group()) is not None


def _amount(text: str, date: re.Match[str]) -> bool:
    return AMOUNT_AFTER.match(text, date.end()) is not None


def _reads_as_date(digits: str) -> bool:
    """Eight digits that are a day, month and year (ddmmyyyy) or a year, month and day (yyyymmdd)."""

    def plausible(day: str, month: str, year: str) -> bool:
        return 1 <= int(day) <= 31 and 1 <= int(month) <= 12 and year[:2] in ("19", "20")

    return plausible(digits[:2], digits[2:4], digits[4:]) or plausible(digits[6:], digits[4:6], digits[:4])


def _tied_to_other(text: str, start: int, floor: int) -> bool:
    """An appointment, delivery, order or other non-birth word stands right before the date at ``start``."""
    return _TIED_TO_OTHER.search(text[max(floor, start - _TIED_WINDOW) : start]) is not None


def find_dates_of_birth(text: str) -> list[tuple[int, int]]:
    """Spans of the dates announced as a date of birth, in order."""
    dates = [
        m
        for m in _DATE.finditer(text)
        if (m.group("compact") is None or _reads_as_date(m.group("compact"))) and not _amount(text, m)
    ]
    # Sorted by start (and, as the matches don't overlap, by end): looked up by bisection, not scanned, so a long
    # turn full of dates and birth words stays linear-ish.
    starts = [d.start() for d in dates]
    ends = [d.end() for d in dates]
    found: set[tuple[int, int]] = set()

    def one_sentence(start: int, end: int) -> bool:
        return _SENTENCE_END.search(text, start, end) is None

    # "rocznik 85": the year is the whole date, unless a longer date starts there ("geboren 12. Mai 1985")
    birth_years = list(_BIRTH_YEAR.finditer(text))
    for phrase in birth_years:
        if _thing_before(text, phrase.start()):
            continue  # "auto rocznik 2019": the car's year
        start, end = phrase.span("year")
        k = bisect_right(starts, start) - 1
        longer = dates[k] if k >= 0 and start < dates[k].end() and dates[k].end() > end else None
        found.add(longer.span() if longer is not None else (start, end))
    phrase_starts = [p.start() for p in birth_years]

    for word in _BIRTH.finditer(text):
        k = bisect_right(phrase_starts, word.start()) - 1
        if (k >= 0 and word.start() < birth_years[k].end()) or _thing_before(text, word.start()):
            continue
        if _is_event(text, word):
            continue  # "urodziny firmy", "birthday sale"
        i = bisect_left(starts, word.end())
        after = dates[i] if i < len(dates) else None
        if (
            after is not None
            and after.start() - word.end() <= BIRTH_WINDOW_AFTER_WORD
            and one_sentence(word.end(), after.start())
            and (not _bare_year(after) or after.start() - word.end() <= _BARE_YEAR_GAP)
            and not (_bare_year(after) and _thing_before(text, after.start(), _MODEL_BEFORE))
        ):
            if not _tied_to_other(text, after.start(), word.end()):
                found.add(after.span())
            continue
        j = bisect_right(ends, word.start()) - 1
        while j >= 0 and dates[j].group("compact") is not None:
            j -= 1
        before = dates[j] if j >= 0 else None
        if (
            before is not None
            and word.start() - before.end() <= BIRTH_WINDOW_BEFORE_WORD
            and one_sentence(before.end(), word.start())
            and not _bare_year(before)
        ):
            found.add(before.span())

    return sorted(found)


def find(text: str) -> list[Hit]:
    """Dates of birth, as DATE_TIME."""
    return [Hit(start, end, "DATE_TIME", SCORE) for start, end in find_dates_of_birth(text)]
