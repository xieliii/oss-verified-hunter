from datetime import datetime

from dateparser.search import search_dates


def test_search_dates_after_non_date_prefix_keeps_dates_intact() -> None:
    result = search_dates(
        "Opening day, 5 May 2020, 6 June 2021, 7 July 2022",
        languages=["en"],
        settings={"RELATIVE_BASE": datetime(2020, 6, 15, 12)},
    )
    assert result == [
        ("5 May 2020", datetime(2020, 5, 5)),
        ("6 June 2021", datetime(2021, 6, 6)),
        ("7 July 2022", datetime(2022, 7, 7)),
    ]


def test_search_dates_with_short_dates_after_prefix() -> None:
    result = search_dates(
        "Race day, 5 May, 6 May, 7 May",
        languages=["en"],
        settings={"RELATIVE_BASE": datetime(2020, 6, 15, 12)},
    )
    assert result == [
        ("5 May", datetime(2020, 5, 5)),
        ("6 May", datetime(2020, 5, 6)),
        ("7 May", datetime(2020, 5, 7)),
    ]
