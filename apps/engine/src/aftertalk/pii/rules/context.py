"""Words around a number that decide what it is, shared by the number rules.

A bare run of digits is an order number as often as a phone number. The word said before it decides: "numer
zamówienia 123456789" is not personal data, "numer klienta 123456789" is. Every list covers Polish, English, German
and Ukrainian (with the Russian forms heard on Ukrainian calls) and is applied to every turn, whatever its language.
"""

import re

# Words that make the number after them an order, invoice, complaint, ticket or case number.
ORDER_WORDS = (
    r"bestell\w*|rechnung\w*|auftrag\w*|artikel\w*|vertrag\w*|reklamation\w*|vorgang\w*|sendung\w*"
    r"|замовлен\w*|заказ\w*|накладн\w*|договор\w*|договір\w*|артикул\w*|заявк\w*|звернен\w*|скарг\w*"
    r"|zamówien\w*|zamowien\w*|faktur\w*|umow\w*|produkt\w*|reklamacj\w*|zgłoszen\w*|zgloszen\w*|przesyłk\w*"
    r"|orders?|invoices?|contracts?|tickets?|items?|complaints?|shipments?|tracking"
    # Case numbers ("numer sprawy 2024 0512 3344", "Aktenzeichen ..."): a file of the company, not of the caller.
    r"|spraw[ay]|sygnatur\w*|aktenzeichen\w*|справ[аи]|case(?=\s+(?:number|no|id))"
)
# The order word, then at most two short words ("Numer zamówienia to ...", "order number is ..."). Which words those
# are decides (see `order_announcement`): "Umowę proszę na 602 340 567" is not an order's number.
_ORDER_BEFORE = re.compile(
    rf"(?<!\w)(?P<order>{ORDER_WORDS})(?!\w)(?P<between>(?:[\s.:,]{{1,3}}[^\W\d_]{{1,12}}){{0,2}})"
    r"(?P<tail>[\s.:,№#]{0,4})$",
    re.IGNORECASE,
)
# A word that names the number ("numer", "nr", "number", "Nummer", "номер", "№"), as a word or as the end of a
# compound order word ("Rechnungsnummer", "Bestellnr").
_NUMBER_WORD = re.compile(r"numer\w*|nr|number|nummer|no|номер\w*", re.IGNORECASE)
_NUMBER_WORD_BEFORE = re.compile(r"(?<!\w)(?:numer\w*|nr\.?|number|nummer|no\.?|номер\w*|№)\s{0,3}$", re.IGNORECASE)
_COMPOUND_NUMBER = re.compile(r"(?:nummer|nr|number)$", re.IGNORECASE)
# Words between the number word and the number that change nothing ("numer zamówienia to ...", "order number is ...",
# "Numer zamówienia?\nTak, ...").
_FILLERS = frozenset("to jest is ist lautet wynosi brzmi was war це є это tak yes ja так да".split())
_WORD = re.compile(r"[^\W\d_]+")
# "Proszę podać numer zamówienia.\nTak, 123456789": the order word is one of the last words of the line before.
_ANSWER_START = 25
_ORDER_QUESTION = re.compile(
    rf"(?<!\w)(?:{ORDER_WORDS})(?!\w)[^\n]{{0,25}}\n[^\n]{{0,{_ANSWER_START}}}$", re.IGNORECASE
)

# Words that announce a phone number.
PHONE_WORDS = (
    r"telefon\w*|tel\b|kom[oó]rk\w*|zadzwo\w*|oddzwo\w*|kontakt\w*"
    r"|dzwo(?:ń|ńcie|nić|ni(?=\s+do\s+mnie))\s+(?:do\s+mnie\s+)?(?:na|pod)\s*$"
    r"|phone\w*|mobile|cell|call\b"
    r"|handy\w*|mobil\w*|festnetz\w*|rückruf\w*|rufnummer\w*|erreich\w*|anruf\w*"
    r"|телефон\w*|мобільн\w*|подзвон\w*|передзвон\w*|зателефон\w*|дзвон\w*|вайбер\w*|viber|whatsapp"
)
# Words that announce a card or customer number ("Kartennummer", "numer klienta", "номер картки").
CARD_WORDS = (
    r"kart(?:a|ę|e|y|ą|ie|en|ennummer|ennr)(?!\w)|cards?(?!\w)|картк\w*|карт[аиуі](?!\w)|rfid"
    r"|(?:numer\w*|nr\.?)\s+(?:klienta|abonenta)|kundennummer|kunden[\s\-]?nr|kunden[\s\-]id"
    r"|(?:customer|client|account)\s+(?:number|id|no)|номер\w*\s+(?:клієнта|абонента|клиента)"
)
# Words that announce a personal identifier of any kind.
IDENTIFIER_WORDS = (
    rf"{PHONE_WORDS}|{CARD_WORDS}"
    r"|pesel\w*|nip\w*|regon\w*|numer\w*|nr\b|number\w*|nummer\w*|номер\w*|№"
    r"|kont[aou]\w*|konto\w*|rachun\w*|account\w*|iban\w*|рахун\w*"
    r"|social|ssn|steuer\w*|idnr|рнокпп|іпн|ідентифікац\w*|податков\w*"
    r"|dow[oó]d\w*|paszport\w*|passport\w*|ausweis\w*|reisepass\w*|паспорт\w*|посвідчен\w*"
)
_ORDER_WORD = re.compile(ORDER_WORDS, re.IGNORECASE)
_IDENTIFIER = re.compile(rf"(?<!\w)(?:{IDENTIFIER_WORDS})", re.IGNORECASE)
_CARD = re.compile(rf"(?:{CARD_WORDS})", re.IGNORECASE)
# Between an order word and its number, one of these makes the number personal again ("zamówienie, telefon 600 ...").
_PERSONAL_BETWEEN = re.compile(
    rf"(?<!\w)(?:{PHONE_WORDS}|{CARD_WORDS}|pesel\w*|nip\w*|regon\w*|kont[aou]\w*|iban\w*)", re.IGNORECASE
)

IDENTIFIER_WINDOW = 60


def lead(text: str, start: int, window: int = IDENTIFIER_WINDOW) -> str:
    """The `window` characters of `text` before `start`."""
    return text[max(0, start - window) : start]


def has_identifier_word(text: str, start: int, window: int = IDENTIFIER_WINDOW) -> bool:
    """A phone, card, account, document or plain "number" word stands shortly before `start`."""
    return _IDENTIFIER.search(lead(text, start, window)) is not None


def is_identifier_word(word: str) -> bool:
    return _IDENTIFIER.match(word) is not None


def is_order_word(word: str) -> bool:
    return _ORDER_WORD.fullmatch(word) is not None


def has_card_word(text: str, start: int, window: int = IDENTIFIER_WINDOW) -> bool:
    return _CARD.search(lead(text, start, window)) is not None


ANNOUNCED = "announced"
BARE = "bare"


def order_announcement(text: str, start: int) -> str | None:
    """How the number at `start` is announced as an order, invoice, complaint, ticket or case number.

    ANNOUNCED when a number word names it ("Numer zamówienia to 123456789", "Rechnungsnummer 2024001234", "order number
    is ...", "faktura nr 123456789"), or it answers "Numer zamówienia?" on the line before. BARE when the order word
    stands right before it ("zamówienie 1234567890", "ticket 987654321"). None otherwise: other words between the
    order word and the number ("Umowę proszę na 602 340 567", "Bestellung an 0151 ...") or a phone, card or account
    word between them make it no order's number.
    """
    before = lead(text, start)
    match = _ORDER_BEFORE.search(before)
    if match is None and "\n" in before:
        question = _ORDER_QUESTION.search(before)
        if question is not None and _PERSONAL_BETWEEN.search(before, question.start()) is None:
            return ANNOUNCED
        return None
    if match is None or _PERSONAL_BETWEEN.search(match.group(0)) is not None:
        return None
    words = _WORD.findall(match.group("between"))
    named_before = (
        _NUMBER_WORD_BEFORE.search(before, 0, match.start()) is not None
        or _COMPOUND_NUMBER.search(match.group("order")) is not None
    )
    if not words:
        return ANNOUNCED if named_before or any(mark in match.group("tail") for mark in "№#") else BARE
    numbered = [i for i, word in enumerate(words) if _NUMBER_WORD.fullmatch(word)]
    if numbered:
        return ANNOUNCED if all(w.casefold() in _FILLERS for w in words[numbered[-1] + 1 :]) else BARE
    if named_before and all(word.casefold() in _FILLERS for word in words):
        return ANNOUNCED
    return None


def is_order_number(text: str, start: int) -> bool:
    """The number at `start` is announced as an order, invoice, complaint, ticket or case number (see
    `order_announcement`)."""
    return order_announcement(text, start) is not None
