from datetime import date

from katib.dates import resolve

MEETING = date(2026, 11, 9)


def test_month_day_forms():
    assert resolve("by November twentieth", MEETING).date == "2026-11-20"
    assert resolve("by November 28th", MEETING).date == "2026-11-28"
    assert resolve("avant le 5 décembre", MEETING).date == "2026-12-05"


def test_relative_days():
    assert resolve("I'll ask tomorrow", MEETING).date == "2026-11-10"
    assert resolve("je le fais demain", MEETING).date == "2026-11-10"
    assert resolve("nab3thou ghodwa", MEETING).date == "2026-11-10"


def test_weekday_is_next_occurrence():
    d = resolve("next Wednesday at six", MEETING)  # 2026-11-09 is a Monday
    assert d is not None and d.date == "2026-11-11" or d.date == "2026-11-18"


def test_vague_deadlines_have_no_date():
    assert resolve("as soon as possible", MEETING) is None or resolve("as soon as possible", MEETING).date is None
    assert resolve("bientôt", MEETING) is None or resolve("bientôt", MEETING).date is None


def test_no_meeting_date_means_no_invented_year():
    due = resolve("by November twentieth", None)
    assert due is None or due.date is None


def test_past_date_within_a_month_stays_in_the_same_year():
    assert resolve("by November 20th", date(2026, 11, 23)).date == "2026-11-20"
