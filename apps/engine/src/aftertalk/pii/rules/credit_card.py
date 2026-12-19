"""Payment card numbers as written ("4111 1111 1111 1111"), accepted on the Luhn checksum.

In place of the generic card recognizer the cloud took from Presidio: the same shape (a scheme prefix, then groups of
three to five digits with at most one space or hyphen between them) and the same score, 1.0 for a valid checksum.
Numbers said in other groupings are found by the spoken-number rule.

The card pattern is Presidio's (CreditCardRecognizer, presidio-analyzer), used under the MIT licence:

    Copyright (c) Microsoft Corporation.

    Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
    documentation files (the "Software"), to deal in the Software without restriction, including without limitation
    the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to
    permit persons to whom the Software is furnished to do so, subject to the following conditions:

    The above copyright notice and this permission notice shall be included in all copies or substantial portions of
    the Software.

    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE
    WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS
    OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
    OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
"""

from aftertalk.pii.rules.base import PatternRule, context_words, pattern
from aftertalk.pii.rules.foreign_ids import luhn_valid


def _check(text: str) -> bool:
    digits = text.replace(" ", "").replace("-", "")
    return 12 <= len(digits) <= 19 and luhn_valid(digits)


RULE = PatternRule(
    "CREDIT_CARD",
    (
        pattern(
            r"\b(?!1\d{12}(?!\d))(?:4\d{3}|5[0-5]\d{2}|6\d{3}|1\d{3}|3\d{3})[- ]?\d{3,4}[- ]?\d{3,4}[- ]?\d{3,5}\b", 0.3
        ),
    ),
    _check,
    context_words(
        "credit",
        "card",
        "visa",
        "mastercard",
        "amex",
        "maestro",
        "karta",
        "karty",
        "kartę",
        "karte",
        "kartennummer",
        "kreditkarte",
        "картка",
        "картки",
        "карта",
    ),
    checked_score=1.0,
)
