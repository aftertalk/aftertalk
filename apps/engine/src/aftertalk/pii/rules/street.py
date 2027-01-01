"""Streets by their own words ("ulica Obrońców Westerplatte", "Bahnhofstraße", "42 Hawthorn Crescent").

Only a street word counts: a capitalized name in front of a number is as often a product ("Galaxy 24"). The cloud
also asked its language model whether a lower-case word after "ulica" is a verb or pronoun ("na ulicy stoją trzy");
without a model the house number that must end the phrase is the only guard there.
"""

import re

from aftertalk.pii.rules.base import Hit
from aftertalk.pii.rules.number_words import spoken_number_value

SCORE = 0.7

_UP = "A-ZĄĆĘŁŃÓŚŹŻÄÖÜА-ЩЬЮЯЄІЇҐ"
# "ulica 3 Maja", "ul. Obrońców Westerplatte", "вул. Лесі Українки": the street word, then capitalized words.
_WORD = rf"[{_UP}][\w'’\-]{{1,30}}"
_STREET_NAME = rf"(?:\d{{1,2}}\s+)?{_WORD}(?:\s+{_WORD}){{0,3}}"
_AFTER_STREET_WORD = re.compile(
    r"(?<!\w)(?i:ul\.|ulic[aąęy]|alej[aąęi]|al\.|plac(?:u|em)?|вул\.|вулиц[яіюею]{1,2}|просп\.|проспект\w{0,2})\s+"
    rf"(?P<street>{_STREET_NAME})"
)
# "na osiedlu Orange położył światłowód": an estate needs a house number or the end of the phrase.
_AFTER_ESTATE_WORD = re.compile(
    rf"(?<!\w)(?i:osiedl[eau]|os\.)\s+(?P<street>{_STREET_NAME})(?=\s+\d{{1,4}}[a-z]?(?!\w)|\s*(?:[.,;!?]|$))"
)
# "na ulicy generała maczka osiemnaście": without capitals only up to a house number that ends the phrase.
_LOWERCASE_STREET = re.compile(
    r"(?<!\w)(?:ul\.|ulic[aąęy]|вул\.|вулиц[яіюею])\s+(?P<words>\w{1,30}(?:\s+\w{1,30}){0,3})", re.IGNORECASE
)
_AFTER_HOUSE_NUMBER = re.compile(
    r"\s*(?:[.,;!?/]|$)|\s+(?:m\.|mieszkani\w*|lokal\w*|przez|łamane|proszę|kod\w*|we?|кв\.|квартир\w*|в|у)(?!\w)",
    re.IGNORECASE,
)
_MAX_STREET_WORDS = 3
# "Bahnhofstraße", "Lindenstr. 5" need nothing else.
_GERMAN_STREET = re.compile(
    rf"(?<!\w)(?P<street>(?i:[^\W\d_]{{3,30}}stra(?:ß|ss)en?)|[{_UP}][^\W\d_]{{2,30}}(?<!je)(?<!gi)(?<!ni)(?<!ie)str\.(?=\s*\d))(?!\w)"
)
# "Fliederweg 17": the endings are those of common words too ("Monitoring 24 h", "Steckplatz 2"), so an address must be
# around it: a preposition or address word before it, or a postal code or place after the house number.
_GERMAN_NUMBERED = re.compile(
    r"(?P<before>(?<!\w)(?i:am|im|in\s+der|an\s+der|auf\s+dem|an|nach|adresse|anschrift|wohne|wohnhaft|lautet|ist|zu)\s+)?"
    rf"(?<!\w)(?P<street>[{_UP}][^\W\d_]{{2,30}}(?:weg|gasse|allee|platz|ufer|damm|ring))\s+\d{{1,3}}\s?[a-z]?(?!\w)"
    rf"(?P<after>,?\s+(?:\d{{5}}(?!\w)|in\s+[{_UP}]))?"
)
_COUNTED = re.compile(
    r"\s*(?:tage?n?|wochen?|stunden?|minuten?|mal|personen|uhr|jahren?|monaten?|days?|weeks?|hours?|minutes?|h\b"
    r"|godzin\w*|minut\w*|dni\b|dzie[nń]\w*|os[oó]b\w*|raz\w*|zł\w*)",
    re.IGNORECASE,
)
_NOT_A_STREET = frozenset(
    "bundesstraße bundesstraßen landstraße landstraßen einbahnstraße seitenstraße seitenstraßen einkaufsstraße "
    "schnellstraße nebenstraße hauptverkehrsstraße milchstraße sackgasse arbeitsplatz parkplatz sitzplatz stellplatz "
    "steckplatz tabellenplatz campingplatz spielplatz lagerplatz speicherplatz ausweg umweg rückweg hinweg lieferweg "
    "versandweg ehering monitoring catering".split()
)
# "4 Centre Court tickets" is no address: the phrase ends after the street, or a place follows.
_ENGLISH_STREET = re.compile(
    r"(?<![\w.,])\d{1,4}[A-Za-z]?,?\s+(?P<street>(?:[A-Z][\w'’\-]{1,30}\s+){1,3}"
    r"(?:Street|Road|Avenue|Lane|Crescent|Close|Drive|Court|Yard|Gardens|Terrace|Grove|Mews|Square))"
    r"(?=\s*(?:[.,;!?]|$)|\s+(?:[A-Z]|in\s+[A-Z]))"
)


def _up_to_a_number(text: str, match: re.Match[str]) -> tuple[int, int] | None:
    """The one to three words between the street word and a house number that ends the phrase."""
    offset = match.start("words")
    words = list(re.finditer(r"\w+", match.group("words")))
    for index, word in enumerate(words[: _MAX_STREET_WORDS + 1]):
        written = word.group(0)
        if written.isdigit() or spoken_number_value(written) is not None:
            end = offset + word.end()
            for following in words[index + 1 :]:  # "dwadzieścia pięć"
                if spoken_number_value(following.group(0)) is None:
                    break
                end = offset + following.end()
            if index and _AFTER_HOUSE_NUMBER.match(text, end):
                return offset, offset + words[index - 1].end()
            return None
        if any(char.isdigit() for char in written) or len(written) < 3:
            return None
    return None


def find(text: str) -> list[Hit]:
    """Streets, as LOCATION; every pattern is bounded."""
    spans = {m.span("street") for m in _AFTER_STREET_WORD.finditer(text)}
    spans |= {m.span("street") for m in _AFTER_ESTATE_WORD.finditer(text)}
    spans |= {m.span("street") for m in _ENGLISH_STREET.finditer(text)}
    spans |= {span for match in _LOWERCASE_STREET.finditer(text) if (span := _up_to_a_number(text, match))}
    for match in _GERMAN_STREET.finditer(text):
        if match.group("street").lower() not in _NOT_A_STREET:
            spans.add(match.span("street"))
    for match in _GERMAN_NUMBERED.finditer(text):
        in_address = match.group("before") or match.group("after")
        if in_address and match.group("street").lower() not in _NOT_A_STREET and not _COUNTED.match(text, match.end()):
            spans.add(match.span("street"))
    return [Hit(start, end, "LOCATION", SCORE) for start, end in sorted(spans)]
