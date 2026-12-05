"""Quick filters: rules in code that drop a vacancy before it reaches the paid judge.

Each rule fires only when the vacancy says so plainly; anything unclear passes, because
losing a good vacancy costs more than one extra judge call. The rules assume the user
lives in Ukraine, as every user of the service does for now.

- region: remote, but only for people in a region without Ukraine ("Remote, US Only");
- office: office or hybrid only, in cities the user does not work in, or the user
  wants remote only;
- salary: the most the vacancy pays is below the user's minimum, in the same currency;
- level: a senior or lead title for someone with less than three years of experience.
"""

import re
from enum import StrEnum
from typing import Final

from apply_pipeline.domain.models import Vacancy
from apply_pipeline.domain.profile import CandidateProfile, Currency, WorkFormat


class QuickFilter(StrEnum):
    """Why a vacancy was dropped; stored in the match's `blocked_by`, next to criteria ids."""

    REGION = "filter:region"
    OFFICE = "filter:office"
    SALARY = "filter:salary"
    LEVEL = "filter:level"


SENIOR_YEARS: Final[int] = 3

# Parts of a location that say the job can be done from anywhere or from Ukraine.
OPEN_REGIONS: Final[frozenset[str]] = frozenset(
    {
        "worldwide",
        "anywhere",
        "global",
        "europe",
        "eu",
        "emea",
        "cet",
        "eastern europe",
        "ukraine",
        "ua",
        "ukr",
        "україна",
        "за кордоном",
    }
)
# Regions that clearly leave Ukraine out (as Remote OK and Djinni write them).
CLOSED_REGIONS: Final[frozenset[str]] = frozenset(
    {
        "us",
        "usa",
        "us only",
        "united states",
        "uk",
        "uk only",
        "united kingdom",
        "canada",
        "canada only",
        "north america",
        "latin america",
        "latam",
        "south america",
        "americas",
        "asia",
        "apac",
        "oceania",
        "australia",
        "new zealand",
        "india",
        "africa",
        "toronto",
    }
)
REMOTE_MARKERS: Final[tuple[str, ...]] = ("remote", "віддален", "дистанційн")
HYBRID_MARKERS: Final[tuple[str, ...]] = ("hybrid", "гібрид")
# Parts that name a country or an area, not a city where the office is.
NOT_CITY_MARKERS: Final[tuple[str, ...]] = ("область", "oblast", "region")

# One spelling per city; a user may type any of them.
CITY_ALIASES: Final[dict[str, str]] = {
    alias: city
    for city, aliases in {
        "київ": ("kyiv", "kiev", "київ", "киев"),
        "львів": ("lviv", "lvov", "львів", "львов"),
        "харків": ("kharkiv", "kharkov", "харків", "харьков"),
        "одеса": ("odesa", "odessa", "одеса", "одесса"),
        "дніпро": ("dnipro", "dnepr", "дніпро", "днепр"),
        "запоріжжя": ("zaporizhzhia", "zaporozhye", "запоріжжя", "запорожье"),
        "вінниця": ("vinnytsia", "vinnitsa", "вінниця", "винница"),
        "івано-франківськ": ("ivano-frankivsk", "івано-франківськ", "ивано-франковск"),
        "тернопіль": ("ternopil", "тернопіль", "тернополь"),
        "ужгород": ("uzhhorod", "ужгород"),
        "чернівці": ("chernivtsi", "чернівці", "черновцы"),
        "рівне": ("rivne", "рівне", "ровно"),
        "луцьк": ("lutsk", "луцьк", "луцк"),
        "житомир": ("zhytomyr", "житомир"),
        "полтава": ("poltava", "полтава"),
        "черкаси": ("cherkasy", "черкаси", "черкассы"),
        "миколаїв": ("mykolaiv", "миколаїв", "николаев"),
        "суми": ("sumy", "суми", "сумы"),
        "чернігів": ("chernihiv", "чернігів", "чернигов"),
        "хмельницький": ("khmelnytskyi", "хмельницький", "хмельницкий"),
        "біла церква": ("bila tserkva", "біла церква"),
    }.items()
    for alias in aliases
}

SENIOR_TITLE: Final[re.Pattern[str]] = re.compile(
    r"\b(senior|sr\.?|principal|architect|director|head of|team ?lead|tech ?lead"
    r"|lead\s+(?:\w+\s+)?(?:engineer|developer|designer|analyst|scientist)"
    r"|сеньйор|старший|провідний)\b",
    re.IGNORECASE,
)

AMOUNT: Final[re.Pattern[str]] = re.compile(r"\d[\d\s]*\d|\d")
CURRENCY_MARKS: Final[tuple[tuple[str, Currency], ...]] = (
    ("$", Currency.USD),
    ("usd", Currency.USD),
    ("€", Currency.EUR),
    ("eur", Currency.EUR),
    ("₴", Currency.UAH),
    ("грн", Currency.UAH),
    ("uah", Currency.UAH),
)
# How many of a period make a month; a month is the unit the user's minimum is in.
PER_MONTH: Final[tuple[tuple[str, float], ...]] = (
    ("/year", 1 / 12),
    ("/hour", 160.0),
    ("/day", 21.0),
    ("/week", 4.33),
)
LOWER_BOUND_WORDS: Final[tuple[str, ...]] = ("від", "from")


def quick_filter(vacancy: Vacancy, profile: CandidateProfile) -> tuple[QuickFilter, ...]:
    """Return the filters the vacancy fails; empty when it should go to the judge."""
    failed: list[QuickFilter] = []
    parts = _location_parts(vacancy.location)

    if _region_excludes_ukraine(parts):
        failed.append(QuickFilter.REGION)
    if _office_out_of_reach(parts, profile):
        failed.append(QuickFilter.OFFICE)
    if _pays_less(vacancy.salary_text, profile):
        failed.append(QuickFilter.SALARY)
    if profile.experience_years < SENIOR_YEARS and SENIOR_TITLE.search(vacancy.title):
        failed.append(QuickFilter.LEVEL)

    return tuple(failed)


def _location_parts(location: str | None) -> list[str]:
    return [part.strip().lower() for part in (location or "").split(",") if part.strip()]


def _has(part: str, markers: tuple[str, ...]) -> bool:
    return any(marker in part for marker in markers)


def _region_excludes_ukraine(parts: list[str]) -> bool:
    regions = [part for part in parts if not _has(part, REMOTE_MARKERS + HYBRID_MARKERS)]
    if not regions or any(region in OPEN_REGIONS for region in regions):
        return False
    return all(region in CLOSED_REGIONS for region in regions)


def _office_out_of_reach(parts: list[str], profile: CandidateProfile) -> bool:
    if any(_has(part, REMOTE_MARKERS) for part in parts):
        return False

    cities = [
        CITY_ALIASES.get(part, part)
        for part in parts
        if not _has(part, HYBRID_MARKERS + NOT_CITY_MARKERS)
        and part not in OPEN_REGIONS
        and part not in CLOSED_REGIONS
    ]
    if not cities:
        return False  # nothing says where the office is

    # Office and hybrid both need the user in that city; someone who accepts one of
    # them is not dropped for the other.
    if not {WorkFormat.OFFICE, WorkFormat.HYBRID} & profile.work_formats or profile.city is None:
        return True

    home = profile.city.strip().lower()
    return CITY_ALIASES.get(home, home) not in cities


def _pays_less(salary_text: str | None, profile: CandidateProfile) -> bool:
    minimum = profile.min_salary
    if not salary_text or minimum is None:
        return False

    text = salary_text.lower()
    currency = next((found for mark, found in CURRENCY_MARKS if mark in text), None)
    amounts = [int(re.sub(r"\s", "", amount)) for amount in AMOUNT.findall(text)]
    if currency is not minimum.currency or not amounts:
        return False
    if len(amounts) == 1 and text.lstrip().startswith(LOWER_BOUND_WORDS):
        return False  # "від $600": no upper limit

    per_month = next((factor for period, factor in PER_MONTH if period in text), 1.0)
    return max(amounts) * per_month < minimum.amount
