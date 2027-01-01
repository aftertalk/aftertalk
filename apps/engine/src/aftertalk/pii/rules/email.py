"""Written e-mail addresses ("jan.kowalski@firma.pl"), by shape.

Nothing else in a call has an "@" between two words and a dot after it, so no list of top-level domains is needed and
a domain that speech-to-text garbled is still masked. The scan is linear in the length of the text.
"""

import re
import unicodedata

from aftertalk.pii.rules.base import Hit

_LOCAL_CHARS = frozenset("!#$%&'*+-/=?^_`{|}~.")
# Accents written as separate marks (NFD) belong to the word.
_WORD = r"[\w\u0300-\u036f]"
# Labels with inner hyphens, at least one dot; every part is bounded.
_DOMAIN = re.compile(rf"{_WORD}[\-\w\u0300-\u036f]{{0,253}}(?:\.{_WORD}[\-\w\u0300-\u036f]{{0,253}}){{1,30}}")
_IPV4 = re.compile(r"\d{1,3}(?:\.\d{1,3}){3}")
SCORE = 1.0


def _is_local(char: str) -> bool:
    return char.isalnum() or char in _LOCAL_CHARS or unicodedata.combining(char) != 0


def _is_domain(domain: str) -> bool:
    """Not "5@2.50": the last label has two characters, one of them a letter; or an IP address."""
    ending = domain.rsplit(".", 1)[-1]
    return len(ending) >= 2 and any(char.isalpha() for char in ending) or _IPV4.fullmatch(domain) is not None


# "jan.kowalski(at)gmail.com", "jan [at] gmail [dot] com", "jan @ gmail . com": an address written to dodge filters or
# spaced out by speech-to-text. Every part is bounded and no part can contain the separators around it, so the scan
# stays linear.
_SEP_AT = r"(?:\s{0,3}@\s{0,3}|\s{0,3}[(\[{]\s{0,2}at\s{0,2}[)\]}]\s{0,3})"
_SEP_DOT = r"(?:\s{0,3}\.\s{0,3}|\s{0,3}[(\[{]\s{0,2}dot\s{0,2}[)\]}]\s{0,3})"
_OBFUSCATED = re.compile(
    rf"(?<![\w.\-+])[\w+\-]{{1,64}}(?:\.[\w+\-]{{1,64}}){{0,4}}{_SEP_AT}[\w\-]{{1,63}}(?:{_SEP_DOT}[\w\-]{{1,63}}){{1,4}}",
    re.IGNORECASE,
)


def _obfuscated(text: str) -> list[Hit]:
    hits: list[Hit] = []
    for match in _OBFUSCATED.finditer(text):
        ending = re.split(r"\W+", match.group(0).rstrip())[-1]
        if len(ending) >= 2 and ending.isalpha():
            hits.append(Hit(match.start(), match.end(), "EMAIL", SCORE))
    return hits


def find(text: str) -> list[Hit]:
    hits: list[Hit] = _obfuscated(text)
    at = text.find("@")
    while at != -1:
        domain = _DOMAIN.match(text, at + 1)
        start = at
        # Cannot cross the "@" before, so the scan is linear.
        while start > 0 and _is_local(text[start - 1]):
            start -= 1
        while start < at and not (text[start].isalnum() or text[start] == "_"):  # "(jan@...", "/jan@..."
            start += 1
        written = domain.group(0).rstrip("-_") if domain else ""
        if start < at and _is_domain(written):
            hits.append(Hit(start, at + 1 + len(written), "EMAIL", SCORE))
        at = text.find("@", at + 1)
    return hits
