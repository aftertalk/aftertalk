"""Currency, unit and clock words that make the number before them an amount, not an identifier.

They keep "120 000 000 Stück" from being a phone number and "10-150 грн" from being a postal code. Polish, English,
German and Ukrainian.
"""

import re

# "1 250 000 zł", "1.250.000 Euro", "1 250 000 гривень", "120 000 000 Stück", "15 %", "123 456 789 kWh",
# "384 400 000 metrów", "1 500 000 000 rekordów", "12 345 678 901 obserwujących".
AMOUNT_AFTER = re.compile(
    r"\s?(?:(?:zł|zl|złot\w*|zlot\w*|pln|eur|euro|euros|usd|gr|grosz\w*|gbp|chf|uah"
    r"|dollars?|dolar\w*|pounds?|cents?|franken|rappen|stück|prozent|percent|procent"
    r"|грн|гривен\w*|гривн\w*|копійок|коп|євро|долар\w*|злотих|фунтів|рубл\w*|руб"
    r"|штук|шт|відсотків|відсотки|szt|sztuk\w*|kg|km|tys\w*|mln|mio|млн|тис"
    r"|kwh|kw|mwh|wh|litr\w*|liter\w*|l|metr\w*|meter\w*|m2|m|bajt\w*|bytes?|kb|mb|gb|tb"
    r"|rekord\w*|records?|obserwuj\w*|followers?|views?|wyświetle\w*|osób|people)(?!\w)|m²|€|\$|₴|£|%)",
    re.IGNORECASE,
)
# "14 30 Uhr", "о 14 30 годині", "10-15 Minuten", "5-10 хвилин".
TIME_AFTER = re.compile(r"\s?(?:uhr|годин[иіа]?|год|minut\w*|min|хвилин\w*|хв)(?!\w)", re.IGNORECASE)


def is_amount_or_time(text: str, end: int) -> bool:
    """A currency, unit or clock word follows position `end`."""
    return AMOUNT_AFTER.match(text, end) is not None or TIME_AFTER.match(text, end) is not None
