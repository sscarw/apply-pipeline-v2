"""DOU: vacancies from the category RSS feeds.

A feed item has the full description, but company, salary and cities only inside
the title: "Junior Python Engineer в DarkCore, від $600, Київ". DOU ignores
If-Modified-Since (checked 2026-12-05: 200 with the full body), so every run reads
the whole feed; unchanged vacancies are recognized later by their content hash.
"""

import html
import re
from collections.abc import Sequence
from datetime import datetime
from email.utils import parsedate_to_datetime
from xml.etree.ElementTree import Element, ParseError

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import fromstring

from apply_pipeline.adapters.sources.http import PoliteHttp, SourceBlockedError, SourceFetchError
from apply_pipeline.adapters.sources.text import html_to_text
from apply_pipeline.domain.errors import InvalidVacancyError
from apply_pipeline.domain.models import Vacancy
from apply_pipeline.domain.sources import SourceBatch
from apply_pipeline.domain.transitions import Source

VACANCY_URL = re.compile(r"^(https://jobs\.dou\.ua/companies/([^/]+)/vacancies/(\d+)/)")
TITLE_COMPANY_SEPARATOR = " в "
SALARY_PART = re.compile(r"\d.*(\$|€|₴|грн|usd|eur|uah)|^(від|до)\s|^(\$|€)", re.IGNORECASE)
REPLY_LINK = "Відгукнутись на вакансію"


def parse_dou_feed(xml: str) -> tuple[list[Vacancy], int]:
    """Return the vacancies in one RSS feed and how many items were skipped.

    Raises ValueError when the document is not a readable RSS feed.
    """
    try:
        root = fromstring(xml)
    except (ParseError, DefusedXmlException) as error:
        raise ValueError(f"not a readable RSS feed: {error}") from error

    channel = root.find("channel")
    if channel is None:
        raise ValueError("not an RSS feed: no <channel>")

    vacancies: list[Vacancy] = []
    skipped = 0
    for item in channel.findall("item"):
        vacancy = _to_vacancy(item)
        if vacancy is None:
            skipped += 1
        else:
            vacancies.append(vacancy)
    return vacancies, skipped


def split_dou_title(raw: str) -> tuple[str, str | None, str | None, str | None]:
    """Split a feed title into (title, company, salary, location).

    The title is cut at its last " в ", then "company, [salary], cities" by commas.
    A company with a comma in its name would lose the part after the comma to the
    location; DOU titles were checked and none had one.
    """
    # The feed escapes &nbsp; twice, so one unescape leaves "&nbsp;" in the text.
    text = " ".join(html.unescape(raw).split())
    title, separator, rest = text.rpartition(TITLE_COMPANY_SEPARATOR)
    if not separator or not title:
        return text, None, None, None

    company, *details = (part.strip() for part in rest.split(","))
    salary_parts = [part for part in details if SALARY_PART.search(part)]
    location_parts = [part for part in details if part and part not in salary_parts]
    return (
        title.strip(),
        company or None,
        ", ".join(salary_parts) or None,
        ", ".join(location_parts) or None,
    )


def _to_vacancy(item: Element) -> Vacancy | None:
    link = (item.findtext("link") or "").strip()
    match = VACANCY_URL.match(link)
    published_at = _published_at(item.findtext("pubDate"))
    if match is None or published_at is None:
        return None
    url, company_slug, external_id = match.groups()

    title, company, salary, location = split_dou_title(item.findtext("title") or "")
    description = html_to_text(item.findtext("description") or "")
    description = description.removesuffix(REPLY_LINK).rstrip()

    try:
        return Vacancy(
            source=Source.DOU,
            external_id=external_id,
            url=url,
            title=title,
            company=company or company_slug.replace("-", " ").title(),
            description=description,
            published_at=published_at,
            location=location,
            salary_text=salary,
        )
    except InvalidVacancyError:
        return None


def _published_at(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        moment = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else None


class DouSource:
    """Reads the configured DOU category feeds."""

    def __init__(self, http: PoliteHttp, *, feed_urls: Sequence[str]) -> None:
        self._http = http
        self._feed_urls = tuple(feed_urls)

    @property
    def source(self) -> Source:
        return Source.DOU

    async def fetch(self) -> SourceBatch:
        found: dict[str, Vacancy] = {}
        skipped = 0
        errors: list[str] = []

        for feed_url in self._feed_urls:
            try:
                response = await self._http.get(feed_url)
            except SourceBlockedError as error:
                return SourceBatch(
                    Source.DOU, tuple(found.values()), skipped, (*errors, str(error)), True
                )
            except SourceFetchError as error:
                errors.append(str(error))
                continue

            if response.is_redirect:
                errors.append(
                    f"{feed_url}: unexpected redirect to {response.headers.get('location')}"
                )
                continue

            try:
                vacancies, feed_skipped = parse_dou_feed(response.text)
            except ValueError as error:
                errors.append(f"{feed_url}: {error}")
                continue

            skipped += feed_skipped
            for vacancy in vacancies:
                found.setdefault(vacancy.key, vacancy)

        return SourceBatch(Source.DOU, tuple(found.values()), skipped, tuple(errors))
