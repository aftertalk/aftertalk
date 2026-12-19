"""Currency, unit and clock words that make the number before them an amount, not an identifier.

They keep "120 000 000 Stück" from being a phone number and "10-150 грн" from being a postal code. Polish, English,
German and Ukrainian.
"""

import re

# "1 250 000 zł", "1.250.000 Euro", "1 250 000 гривень", "120 000 000 Stück", "15 %".
AMOUNT_AFTER = re.compile(
    r"\s?(?:(?:zł|złotych|złote|złoty|pln|eur|euro|euros|usd|gr|groszy|gbp|chf|uah"
    r"|dollars?|pounds?|cents?|franken|rappen|stück|prozent|percent|procent"
    r"|грн|гривень|гривні|гривня|гривен|копійок|коп|євро|доларів|долари|долар|злотих|фунтів"
    r"|штук|шт|відсотків|відсотки|szt|sztuk|kg|km|tys|mln|mio|млн|тис)(?!\w)|€|\$|₴|£|%)",
    re.IGNORECASE,
)
# "14 30 Uhr", "о 14 30 годині", "10-15 Minuten", "5-10 хвилин".
TIME_AFTER = re.compile(r"\s?(?:uhr|годин[иіа]?|год|minut\w*|min|хвилин\w*|хв)(?!\w)", re.IGNORECASE)


def is_amount_or_time(text: str, end: int) -> bool:
    """A currency, unit or clock word follows position `end`."""
    return AMOUNT_AFTER.match(text, end) is not None or TIME_AFTER.match(text, end) is not None
