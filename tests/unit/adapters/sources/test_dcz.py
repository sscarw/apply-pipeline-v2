import io
import json
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from apply_pipeline.adapters.sources.dcz import DczSource, latest_xml_file, parse_dcz_xml
from apply_pipeline.domain.transitions import Source

from .conftest import FIXTURES, fixture_text, polite_http

DATASET = "https://data.gov.ua/api/3/action/package_show?id=a95174b2"
FILE = "https://data.gov.ua/dataset/a/resource/b/download/dczvac.xml"
NOW = datetime(2026, 11, 15, 12, 0, tzinfo=UTC)


def _job(
    identifier: int = 1,
    *,
    name: str = "програміст",
    region: str = "Львівська область, Львівський район, Львівська міська ТГ, Львів",
    pubdate: str = "26.01.2026",
    salary: str = "20000₴ за місяць",
    company: str = "1350, Львівська філія Львівського обласного центру зайнятості",
) -> str:
    return (
        f'<job id="{identifier}">'
        f"<link>![CDATA[https://www.dcz.gov.ua/userSearch/vacancyNum={identifier}]]</link>"
        f"<name>![CDATA[{name}]]</name><region>![CDATA[{region}]]</region>"
        "<description>![CDATA[&lt;p&gt;Посада:&lt;/p&gt;&lt;div&gt;&lt;p&gt;програміст"
        "&lt;/p&gt;&lt;/div&gt;]]</description>"
        f"<pubdate>{pubdate}</pubdate><salary>![CDATA[{salary}]]</salary>"
        f"<company>![CDATA[{company}]]</company><phone>![CDATA[0322000000]]</phone></job>"
    )


def _file(*jobs: str) -> io.BytesIO:
    xml = f'<?xml version="1.0" encoding="utf-8"?><jobs>{"".join(jobs)}</jobs>'
    return io.BytesIO(xml.encode("utf-8"))


def _package(*resources: dict[str, Any]) -> dict[str, Any]:
    return {"success": True, "result": {"resources": list(resources)}}


def _resource(created: str, url: str = FILE, file_format: str = "XML") -> dict[str, Any]:
    return {"format": file_format, "created": created, "url": url}


def test_real_file_is_parsed() -> None:
    with (FIXTURES / "dcz_vacancies.xml").open("rb") as file:
        vacancies, skipped = parse_dcz_xml(file)

    assert skipped == 0
    programmer, civil_servant, cook = vacancies
    assert programmer.key == "dcz:1175220390"
    assert programmer.url == "https://www.dcz.gov.ua/userSearch/vacancyNum=1175220390"
    assert programmer.title == "Інженер-програміст"
    assert programmer.company == 'Філія Київського міського центру зайнятості "Кар\'єрний центр"'
    assert programmer.location == "Київ"
    assert programmer.salary_text == "8647 UAH/month"
    assert programmer.published_at == datetime(2026, 9, 10, 21, 0, tzinfo=UTC)
    assert "Посада/професія: інженер-програміст" in programmer.description
    assert "Режим роботи: 5-денний робочий тиждень" in programmer.description
    assert civil_servant.location == "Суми, Сумська область"
    assert civil_servant.salary_text == "25367 UAH/month"
    assert cook.location == "Муроване, Львівська область"


def test_contacts_are_not_stored() -> None:
    [vacancy], _ = parse_dcz_xml(_file(_job()))

    assert "0322000000" not in repr(vacancy)


def test_keywords_keep_matching_titles_in_any_case() -> None:
    jobs = _file(_job(1, name="Інженер-програміст"), _job(2, name="кухар"))

    vacancies, skipped = parse_dcz_xml(jobs, keywords=["ПРОГРАМІСТ"])

    assert [vacancy.external_id for vacancy in vacancies] == ["1"]
    assert skipped == 0


@pytest.mark.parametrize(
    ("region", "expected"),
    [
        ("М.Київ, Печерський", "Київ"),
        (
            "Сумська область, Сумський район, Сумська міська ТГ, Суми, Зарічний",
            "Суми, Сумська область",
        ),
        ("Одеська область, Одеський район", "Одеська область, Одеський район"),
        ("", None),
    ],
    ids=["capital", "with-district", "short", "empty"],
)
def test_location(region: str, expected: str | None) -> None:
    [vacancy], _ = parse_dcz_xml(_file(_job(region=region)))

    assert vacancy.location == expected


def test_plain_text_without_broken_cdata_is_read_too() -> None:
    xml = _job().replace("<name>![CDATA[програміст]]</name>", "<name>програміст</name>")

    [vacancy], _ = parse_dcz_xml(_file(xml))

    assert vacancy.title == "Програміст"


@pytest.mark.parametrize(
    "job",
    [_job(pubdate="2026-01-26"), _job(company=""), _job(name="")],
    ids=["bad-date", "no-company", "no-title"],
)
def test_broken_vacancy_is_skipped(job: str) -> None:
    vacancies, skipped = parse_dcz_xml(_file(_job(7), job))

    assert [vacancy.external_id for vacancy in vacancies] == ["7"]
    assert skipped == 1


def test_unreadable_file_is_an_error() -> None:
    with pytest.raises(ValueError, match="not readable XML"):
        parse_dcz_xml(io.BytesIO(b"<jobs><job id='1'>"))


def test_newest_xml_file_is_chosen() -> None:
    url, uploaded = latest_xml_file(json.loads(fixture_text("dcz_package.json")))

    assert url.endswith("dczvac20261113100818120.xml")
    assert uploaded == datetime(2026, 11, 13, 8, 22, 32, 869066, tzinfo=UTC)


def test_other_formats_and_broken_resources_are_ignored() -> None:
    package = _package(
        _resource("2026-11-14T08:00:00", url="https://data.gov.ua/x.xlsx", file_format="XLSX"),
        _resource("2026-11-13T08:00:00", url="http://data.gov.ua/insecure.xml"),
        {"format": "XML", "created": None, "url": FILE},
        _resource("2026-11-12T08:00:00"),
    )

    assert latest_xml_file(package) == (FILE, datetime(2026, 11, 12, 8, 0, tzinfo=UTC))


@pytest.mark.parametrize(
    "package",
    [{}, {"result": {}}, _package(_resource("2026-11-12T08:00:00", file_format="CSV"))],
    ids=["empty", "no-resources", "no-xml"],
)
def test_package_without_an_xml_file_is_an_error(package: object) -> None:
    with pytest.raises(ValueError):
        latest_xml_file(package)


def _source(handler: Any, *, now: datetime = NOW, keywords: tuple[str, ...] = ()) -> DczSource:
    return DczSource(
        polite_http(handler),
        dataset_url=DATASET,
        keywords=keywords,
        max_age_days=7,
        max_bytes=1_000_000,
        clock=lambda: now,
    )


def _routes(package: dict[str, Any], body: bytes) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == DATASET:
            return httpx.Response(200, json=package)
        return httpx.Response(200, content=body)

    return handler


async def test_source_reads_the_newest_file() -> None:
    body = _file(_job(1), _job(2, name="кухар")).getvalue()
    handler = _routes(_package(_resource("2026-11-13T08:22:32")), body)

    batch = await _source(handler, keywords=("програміст",)).fetch()

    assert batch.source is Source.DCZ
    assert [vacancy.external_id for vacancy in batch.vacancies] == ["1"]
    assert batch.is_healthy


async def test_stale_dataset_is_read_but_reported() -> None:
    handler = _routes(_package(_resource("2026-11-01T08:00:00")), _file(_job(1)).getvalue())

    batch = await _source(handler).fetch()

    assert [vacancy.external_id for vacancy in batch.vacancies] == ["1"]
    assert batch.errors == ("dataset is stale: the newest file is from 2026-11-01",)
    assert not batch.is_healthy


@pytest.mark.parametrize(
    ("package_response", "file_response", "blocked"),
    [
        (httpx.Response(429), None, True),
        (httpx.Response(200, text="<html>maintenance</html>"), None, False),
        (httpx.Response(200, json=_package()), None, False),
        (None, httpx.Response(404), False),
        (None, httpx.Response(200, text="<jobs><job"), False),
    ],
    ids=["refused", "not-json", "no-file", "file-missing", "file-broken"],
)
async def test_failures_give_an_unhealthy_batch(
    package_response: httpx.Response | None,
    file_response: httpx.Response | None,
    blocked: bool,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == DATASET:
            return package_response or httpx.Response(
                200, json=_package(_resource("2026-11-13T08:22:32"))
            )
        return file_response or httpx.Response(200, content=b"")

    batch = await _source(handler).fetch()

    assert batch.vacancies == ()
    assert batch.blocked is blocked
    assert len(batch.errors) == 1
    assert not batch.is_healthy


@pytest.mark.parametrize(("days", "size"), [(0, 1), (1, 0)])
def test_non_positive_limits_are_rejected(days: int, size: int) -> None:
    with pytest.raises(ValueError, match="positive"):
        DczSource(
            polite_http(lambda request: httpx.Response(200)),
            dataset_url=DATASET,
            keywords=(),
            max_age_days=days,
            max_bytes=size,
            clock=lambda: NOW,
        )
