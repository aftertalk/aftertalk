# pii

Personal-data redaction (items 37e, 70-72).

- `rules/`: pattern rules without Presidio, ported from the cloud service: PESEL, NIP, REGON, IBAN, payment card,
  phone, email, URL, IP address, postal code, ID documents (Polish, German, Ukrainian), date of birth, streets, and
  numbers dictated digit by digit or in words. **Every rule runs in every call language**: a Ukrainian speaker can
  dictate a Polish PESEL. Checksums and context words keep them from over-masking. `rules.analyze(text)`.
  - Any other run of nine or more digits, and a shorter number or card code after a card or customer-number word
    ("Kundennummer 4471 2290", "VP-4471-2290"), is an `ID_NUMBER`. Amounts, dates, years, counting lists, parts of
    product or invoice codes ("SKU-1234567890", "FV/2024/05/00123") and numbers after an order, invoice or case word
    stay readable.
  - `rules/mandatory.py`, the cloud's mandatory stage: checksum-valid identifiers in forms the other rules miss
    (odd separators, digits glued to words, magnitude words, IBANs spelled or dictated character by character,
    spelled document series, a valid stretch inside a longer announced run).
- `names.py`: GLiNER (`urchade/gliner_multi_pii-v1`, pinned revision) for people's names and places, in every
  language. A match needs a capitalised word that is not a pronoun or role noun. The engine image bakes the model in
  and reads it offline.
- `redact.py`: the step that merges both into word ranges with numbered tokens such as `[OSOBA_1]`, and the redacted
  text of each turn for the analysis and quote steps.
- `tokens.json`: the token labels, Polish for Polish calls and the type name for every other language.
- `spans.py`: the span type both detectors return.

Not covered yet: number plates read out character by character, and a postal code said in words after a place name
("w Warszawie zero cztery, dwieście"), which the cloud found with its language model's place names.
