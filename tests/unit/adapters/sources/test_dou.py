from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from apply_pipeline.adapters.sources.dou import (
    DouSource,
    parse_dou_feed,
    parse_dou_vacancy_page,
    split_dou_title,
)
from apply_pipeline.domain.transitions import Source

from .conftest import fixture_text, polite_http

FEED = "https://jobs.dou.ua/vacancies/feeds/?category=Python&exp=0-1"
LINK = "https://jobs.dou.ua/companies/acme/vacancies/{id}/?utm_source=jobsrss"


def _feed(*items: str) -> str:
    header = '<?xml version="1.0" encoding="utf-8"?><rss version="2.0">'
    return f"{header}<channel>{''.join(items)}</channel></rss>"


def _item(
    external_id: int = 1,
    *,
    title: str = "Junior Python Developer в Acme, Київ",
    link: str | None = None,
    pub_date: str = "Wed, 02 Dec 2026 11:11:26 +0200",
    description: str = "&lt;p&gt;Python&lt;/p&gt;",
) -> str:
    return (
        f"<item><title>{title}</title><link>{link or LINK.format(id=external_id)}</link>"
        f"<description>{description}</description><pubDate>{pub_date}</pubDate></item>"
    )


def test_real_feed_is_parsed() -> None:
    vacancies, skipped = parse_dou_feed(fixture_text("dou_feed.xml"))

    assert skipped == 0
    by_key = {vacancy.key: vacancy for vacancy in vacancies}
    assert set(by_key) == {"dou:381652", "dou:365611", "dou:307101"}

    trainee = by_key["dou:381652"]
    assert trainee.title == "Trainee Software Engineer (Node.js/React, .NET/React, or Python/React)"
    assert trainee.company == "Honeycomb Software"
    assert trainee.location == "Львів, Рівне"
    assert trainee.salary_text is None
    assert trainee.url == "https://jobs.dou.ua/companies/honeycomb-software/vacancies/381652/"
    assert trainee.published_at == datetime(2026, 12, 2, 9, 11, 26, tzinfo=UTC)
    assert "- Node.js / React" in trainee.description
    assert not trainee.description.endswith("Відгукнутись на вакансію")

    darkcore = by_key["dou:365611"]
    assert (darkcore.company, darkcore.salary_text, darkcore.location) == (
        "DarkCore",
        "від $600",
        "Київ",
    )
    assert by_key["dou:307101"].location is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Python Developer в Acme, Київ", ("Python Developer", "Acme", None, "Київ")),
        (
            "Python Developer в Acme, Київ, віддалено",
            ("Python Developer", "Acme", None, "Київ, віддалено"),
        ),
        ("Інженер в Хартія, $560–2800", ("Інженер", "Хартія", "$560–2800", None)),
        ("Dev в Acme, від&amp;nbsp;$600, Київ", ("Dev", "Acme", "від $600", "Київ")),
        ("Менеджер в IT в Acme, Львів", ("Менеджер в IT", "Acme", None, "Львів")),
        ("Dev в Acme, до 30000 грн, Одеса", ("Dev", "Acme", "до 30000 грн", "Одеса")),
        ("Dev в Acme", ("Dev", "Acme", None, None)),
        ("Без компанії", ("Без компанії", None, None, None)),
    ],
    ids=[
        "city",
        "city-and-remote",
        "salary-only",
        "double-escaped-nbsp",
        "в-inside-title",
        "hryvnia",
        "company-only",
        "no-separator",
    ],
)
def test_split_title(raw: str, expected: tuple[str, str | None, str | None, str | None]) -> None:
    from html import unescape

    # In the feed the title arrives XML-decoded once; this mimics that step.
    assert split_dou_title(unescape(raw)) == expected


def test_company_falls_back_to_the_url() -> None:
    link = "https://jobs.dou.ua/companies/honeycomb-software/vacancies/5/"

    [vacancy], _ = parse_dou_feed(_feed(_item(title="Junior Python Developer", link=link)))

    assert vacancy.company == "Honeycomb Software"


@pytest.mark.parametrize(
    "item",
    [
        _item(link="https://jobs.dou.ua/vacancies/feeds/"),
        _item(link="https://example.com/companies/acme/vacancies/1/"),
        _item(pub_date="вчора"),
        _item(pub_date="Wed, 02 Dec 2026 11:11:26"),
        _item(title=""),
    ],
    ids=["not-a-vacancy-link", "other-host", "bad-date", "date-without-offset", "no-title"],
)
def test_broken_item_is_skipped(item: str) -> None:
    vacancies, skipped = parse_dou_feed(_feed(_item(1), item))

    assert [vacancy.external_id for vacancy in vacancies] == ["1"]
    assert skipped == 1


@pytest.mark.parametrize(
    "document",
    [
        "<html><body>Помилка 404</body>",
        "<rss></rss>",
        '<?xml version="1.0"?><!DOCTYPE lol [<!ENTITY a "aaaa">]><rss><channel>&a;</channel></rss>',
    ],
    ids=["html-page", "no-channel", "entity-declaration"],
)
def test_unreadable_feed_raises(document: str) -> None:
    with pytest.raises(ValueError, match="RSS"):
        parse_dou_feed(document)


async def test_source_merges_feeds_without_duplicates() -> None:
    other = "https://jobs.dou.ua/vacancies/feeds/?category=AI%2FML&exp=0-1"
    feeds = {FEED: _feed(_item(1), _item(2)), other: _feed(_item(2), _item(3))}

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=feeds[str(request.url)])

    batch = await DouSource(polite_http(handler), feed_urls=[FEED, other]).fetch()

    assert batch.source is Source.DOU
    assert [vacancy.external_id for vacancy in batch.vacancies] == ["1", "2", "3"]
    assert batch.is_healthy


async def test_broken_feed_is_reported_and_others_still_read() -> None:
    other = "https://jobs.dou.ua/vacancies/feeds/?category=AI%2FML&exp=0-1"
    missing = "https://jobs.dou.ua/first-job/feeds/"
    answers = {
        FEED: httpx.Response(200, text="<html>не RSS</html>"),
        missing: httpx.Response(404),
        other: httpx.Response(200, text=_feed(_item(3))),
    }

    batch = await DouSource(
        polite_http(lambda request: answers[str(request.url)]), feed_urls=[FEED, missing, other]
    ).fetch()

    assert [vacancy.external_id for vacancy in batch.vacancies] == ["3"]
    assert len(batch.errors) == 2
    assert not batch.blocked
    assert not batch.is_healthy


async def test_refusal_stops_the_source() -> None:
    other = "https://jobs.dou.ua/vacancies/feeds/?category=AI%2FML&exp=0-1"
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return httpx.Response(403)

    batch = await DouSource(polite_http(handler), feed_urls=[FEED, other]).fetch()

    assert batch.blocked
    assert requested == [FEED]


async def test_redirect_is_reported() -> None:
    redirect = httpx.Response(301, headers={"location": "https://jobs.dou.ua/"})

    batch = await DouSource(polite_http(lambda request: redirect), feed_urls=[FEED]).fetch()

    assert batch.vacancies == ()
    assert "redirect" in batch.errors[0]


HONEYCOMB = "https://jobs.dou.ua/companies/honeycomb-software/vacancies/381652/"
HARTIA = (
    "https://jobs.dou.ua/companies/13-brigada-operativnogo-priznachennya-hartiya/vacancies/307101/"
)


def test_real_vacancy_page_is_parsed() -> None:
    vacancy = parse_dou_vacancy_page(fixture_text("dou_vacancy.html"), HONEYCOMB)

    assert vacancy is not None
    assert vacancy.key == "dou:381652"
    assert vacancy.url == HONEYCOMB
    assert vacancy.title == "Trainee Software Engineer (Node.js/React, .NET/React, or Python/React)"
    assert vacancy.company == "Honeycomb Software"
    assert vacancy.location == "Львів, Рівне"
    assert vacancy.salary_text is None
    assert vacancy.published_at == datetime(2026, 12, 2, tzinfo=ZoneInfo("Europe/Kyiv"))
    assert vacancy.description.startswith("Office-based — Rivne or Lviv, Ukraine")
    assert not vacancy.description.endswith("Відгукнутись на вакансію")


def test_real_vacancy_page_with_salary_is_parsed() -> None:
    vacancy = parse_dou_vacancy_page(fixture_text("dou_vacancy_salary.html"), HARTIA)

    assert vacancy is not None
    assert vacancy.key == "dou:307101"
    assert vacancy.company == "13 бригада оперативного призначення НГУ «Хартія»"
    assert vacancy.salary_text == "$560–2800"
    assert vacancy.published_at == datetime(2026, 11, 16, tzinfo=ZoneInfo("Europe/Kyiv"))


def test_vacancy_page_url_keeps_only_the_canonical_part() -> None:
    vacancy = parse_dou_vacancy_page(fixture_text("dou_vacancy.html"), HONEYCOMB + "?from=list")

    assert vacancy is not None
    assert vacancy.url == HONEYCOMB


@pytest.mark.parametrize(
    ("page", "url"),
    [
        ("<html>new layout</html>", HONEYCOMB),
        (fixture_text("dou_vacancy.html"), "https://jobs.dou.ua/vacancies/?category=Python"),
        (
            fixture_text("dou_vacancy.html").replace('<div class="date">', '<div class="day">'),
            HONEYCOMB,
        ),
        (
            fixture_text("dou_vacancy.html").replace("b-typo vacancy-section", "b-typo"),
            HONEYCOMB,
        ),
    ],
    ids=["new-layout", "not-a-vacancy-link", "no-date", "no-description"],
)
def test_broken_vacancy_page_gives_none(page: str, url: str) -> None:
    assert parse_dou_vacancy_page(page, url) is None
