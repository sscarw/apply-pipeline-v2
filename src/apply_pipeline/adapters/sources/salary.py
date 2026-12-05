"""Turn a salary as a site shows it into the short form all sources share.

"25 000–50 000 грн / міс" becomes "25000-50000 UAH/month", the same shape the Djinni
adapter builds from structured data, so later filters parse one format. Text that
cannot be read safely is kept as shown rather than guessed at.
"""

import re

NUMBER = re.compile(r"\d[\d\s]*")
CURRENCIES = {"грн": "UAH", "₴": "UAH", "$": "USD", "€": "EUR"}
PERIODS = {"год": "hour", "рік": "year", "міс": "month"}
MAX_AMOUNTS = 2  # "from" or "from-to"


def format_salary(shown: str, *, default_period: str = "month") -> str:
    currency = next((code for sign, code in CURRENCIES.items() if sign in shown), None)
    amounts = ["".join(number.split()) for number in NUMBER.findall(shown)]
    if currency is None or not 1 <= len(amounts) <= MAX_AMOUNTS:
        return shown

    period = next((name for word, name in PERIODS.items() if word in shown), default_period)
    return f"{'-'.join(amounts)} {currency}/{period}"
