import pytest

from apply_pipeline.adapters.sources.salary import format_salary


@pytest.mark.parametrize(
    ("shown", "expected"),
    [
        ("25 000–50 000 грн / міс", "25000-50000 UAH/month"),
        ("30\u202f000\u2009–\u200980\u202f000 грн", "30000-80000 UAH/month"),
        ("від 1500 $", "1500 USD/month"),
        ("2000 € / рік", "2000 EUR/year"),
        ("300 грн / год", "300 UAH/hour"),
        ("₴ 40 000", "40000 UAH/month"),
        ("за домовленістю", "за домовленістю"),
        ("1000 - 2000 - 3000 грн", "1000 - 2000 - 3000 грн"),
    ],
    ids=[
        "range",
        "narrow-spaces",
        "from-dollars",
        "euro-year",
        "hour",
        "hryvnia-sign",
        "no-amount",
        "three-amounts",
    ],
)
def test_format_salary(shown: str, expected: str) -> None:
    assert format_salary(shown) == expected


def test_default_period_is_used_when_none_is_shown() -> None:
    assert format_salary("1000 $", default_period="year") == "1000 USD/year"
