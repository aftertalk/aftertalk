"""Web and IP addresses, with patterns whose work per character is bounded.

The patterns start only at the beginning of a token and repeat a fixed number of times, so a turn of any shape (also
"a.a.a.a..." or "1.1.1." for 50,000 characters) is scanned in time proportional to its length.

A bare domain counts only with a known ending ("firma.pl", "example.com/kontakt"); with a scheme or "www." any host
does. File names ("umowa.pdf") and dotted abbreviations are not addresses. An IP address is a bounded candidate that
the standard library accepts, unless a version word stands right before it ("Version 10.2.3.4").
"""

import ipaddress
import re

from aftertalk.pii.rules.base import Hit

_TLDS = (
    r"(?:pl|com|eu|de|net|org|ua|info|io|uk|cz|sk|at|ch|fr|it|es|nl|be|lt|lv|ee|ru|us|co|biz|online|app|dev"
    r"|shop|store|tech|site|me|tv|ai|edu|gov|se|no|dk|fi|hu|ro|pt|ie|ca|au)"
)
_HOST_LABEL = r"[^\W_](?:[\w\-]{0,61}[^\W_])?"
_PATH = r"(?:[/?#][^\s<>\"']{0,500})?"
# "https://anything/...", "www.anything..."
_WITH_SCHEME = re.compile(r"(?<![\w@.\-/])(?:https?://|www\.)[^\s<>\"']{2,500}", re.IGNORECASE)
# "firma.pl", "sklep.example.com/koszyk": one to four labels, then a known ending.
_BARE_DOMAIN = re.compile(
    rf"(?<![\w@.\-/])(?:{_HOST_LABEL}\.){{1,4}}{_TLDS}(?![\w\-]|\.\w){_PATH}",
    re.IGNORECASE,
)
_TRAILING = ".,;:!?)]}\"'"
URL_SCORE = 0.6
# Below an e-mail address dictated without its "@" ("jan.kowalski.firma.pl"), which has the same shape.
BARE_DOMAIN_SCORE = 0.55

_IPV4 = re.compile(r"(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?![\w]|\.\d)")
# "Version 10.2.3.4", "firmware 1.0.0.12": a version number has the shape of an IPv4 address.
_VERSION_BEFORE = re.compile(
    r"(?<!\w)(?:versions?|vers\.|ver\.?|v\.|wersj\w*|build|release|firmware|update|software|версі\w*|верси\w*)"
    r"[\s:#]{0,3}$",
    re.IGNORECASE,
)
_IPV6 = re.compile(r"(?<![\w:.])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?![\w:])")
IP_SCORE = 0.6


def find_urls(text: str) -> list[Hit]:
    if "." not in text:
        return []
    hits: list[Hit] = []
    for regex, score in ((_WITH_SCHEME, URL_SCORE), (_BARE_DOMAIN, BARE_DOMAIN_SCORE)):
        for match in regex.finditer(text):
            end = match.start() + len(match.group(0).rstrip(_TRAILING))
            if end - match.start() >= 4:
                hits.append(Hit(match.start(), end, "URL", score))
    return hits


def find_ip_addresses(text: str) -> list[Hit]:
    hits: list[Hit] = []
    for regex in (_IPV4, _IPV6):
        for match in regex.finditer(text):
            try:
                ipaddress.ip_address(match.group(0))
            except ValueError:
                continue
            if _VERSION_BEFORE.search(text, max(0, match.start() - 20), match.start()):
                continue
            hits.append(Hit(match.start(), match.end(), "IP_ADDRESS", IP_SCORE))
    return hits
