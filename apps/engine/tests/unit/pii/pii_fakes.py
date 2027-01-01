"""Invented identifiers with valid checksums, made here for the rule tests: never real people's or companies' numbers."""


def pesel(birth: str = "920715", serial: str = "0987") -> str:
    """A PESEL with a valid check digit for a birth date YYMMDD (month already offset for the century)."""
    digits = [int(c) for c in birth + serial]
    weights = (1, 3, 7, 9, 1, 3, 7, 9, 1, 3)
    check = (10 - sum(w * d for w, d in zip(weights, digits, strict=True)) % 10) % 10
    return birth + serial + str(check)


def nip(prefix: str = "123456") -> str:
    """A NIP with a valid check digit; the 9-digit body is prefix plus a counter that avoids check digit 10."""
    for tail in range(1000):
        body = f"{prefix}{tail:03d}"
        check = sum(w * int(d) for w, d in zip((6, 5, 7, 2, 3, 4, 5, 6, 7), body, strict=True)) % 11
        if check != 10:
            return body + str(check)
    raise AssertionError("no valid NIP found")


def regon9(body: str = "73914562") -> str:
    check = sum(w * int(d) for w, d in zip((8, 9, 2, 3, 4, 5, 6, 7), body, strict=True)) % 11 % 10
    return body + str(check)


def regon14(base: str, unit: str = "0001") -> str:
    body = base + unit
    check = sum(w * int(d) for w, d in zip((2, 4, 8, 5, 0, 9, 7, 3, 6, 1, 2, 4, 8), body, strict=True)) % 11 % 10
    return body + str(check)


def luhn_card(prefix: str = "4", length: int = 16, body: str = "0123456789012345") -> str:
    """A card number of the given length starting with prefix and ending in a valid Luhn digit."""
    digits = (prefix + body * 2)[: length - 1]
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 0:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return digits + str((10 - total % 10) % 10)


def iban(country: str, bban: str) -> str:
    """An IBAN with valid ISO 7064 check digits for the country and BBAN."""
    numeric = "".join(str(int(c, 36)) for c in bban + country + "00")
    return f"{country}{98 - int(numeric) % 97:02d}{bban}"


def id_card(series: str = "ART", number: str = "40715") -> str:
    """A Polish ID card number (three letters, check digit, five digits) whose check digit is valid."""
    total = sum(int(c, 36) * w for c, w in zip(series, (7, 3, 1), strict=True))
    total += sum(int(d) * w for d, w in zip(number, (7, 3, 1, 7, 3), strict=True))
    return f"{series}{total % 10}{number}"


def german_tax_id(body: str = "8609574271") -> str:
    """A German Steuer-ID (body: ten digits, one digit twice) with its ISO 7064 mod 11,10 check digit."""
    product = 10
    for char in body:
        total = (int(char) + product) % 10 or 10
        product = (total * 2) % 11
    return body + str((11 - product) % 10)


def spaced(number: str, *sizes: int) -> str:
    """The number split into groups of the given sizes, joined by spaces."""
    parts, at = [], 0
    for size in sizes:
        parts.append(number[at : at + size])
        at += size
    return " ".join(parts)


def passport(series: str = "KZ", number: str = "407152") -> str:
    """A Polish passport number: two letters, a check digit, then six digits; the weighted sum is divisible by 10."""
    weights = (7, 3, 9, 1, 7, 3, 1, 7, 3)
    values = [int(c, 36) for c in series] + [0] + [int(d) for d in number]
    total = sum(v * w for v, w in zip(values, weights, strict=True))
    check = next(d for d in range(10) if (total + d * 9) % 10 == 0)
    return f"{series}{check}{number}"
