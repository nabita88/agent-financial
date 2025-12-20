"""Deterministic Korean date parsing with calendar validation.

The parser accepts the date forms exposed by the public README and the
historical 50-query benchmark while keeping invalid calendar dates distinct
from a valid date that simply has no database row.
"""
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Optional

from .time_context import get_application_today


@dataclass(frozen=True)
class ParsedDate:
    value: Optional[str] = None
    error: Optional[str] = None
    matched_text: Optional[str] = None


@dataclass(frozen=True)
class ParsedDateRange:
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    error: Optional[str] = None
    matched_text: Optional[str] = None

    @property
    def value(self) -> Optional[tuple[str, str]]:
        if self.start_date and self.end_date and not self.error:
            return self.start_date, self.end_date
        return None


_DATE_TOKEN = (
    r"(?:\d{4}년\s*\d{1,2}월\s*\d{1,2}일|"
    r"\d{2,4}[./-]\d{1,2}[./-]\d{1,2}|"
    r"\d{1,2}월\s*\d{1,2}일|"
    r"\d{1,2}[./-]\d{1,2}(?:일)?)"
)

# Full day ranges are parsed before single dates so a string such as
# 2025.12.11~2025.12.12 cannot be misread as a month range.
_DAY_RANGE_RE = re.compile(
    rf"(?P<start>{_DATE_TOKEN})\s*(?:부터|에서|~|～|–|—)\s*"
    rf"(?P<end>{_DATE_TOKEN})\s*(?:일)?\s*(?:까지)?"
)

_MONTH_RANGE_RE = re.compile(
    r"(?<![\d./-])(?P<sy>\d{2,4})[./-](?P<sm>\d{1,2})\s*"
    r"(?:부터|에서|~|～|–|—)\s*"
    r"(?P<ey>\d{2,4})[./-](?P<em>\d{1,2})(?![\d./-])\s*(?:까지)?"
)

_FULL_DATE_RE = re.compile(
    r"(?<!\d)(?P<year>\d{4})[./-](?P<month>\d{1,2})[./-](?P<day>\d{1,2})(?!\d)"
)
_SHORT_YEAR_DATE_RE = re.compile(
    r"(?<!\d)(?P<year>\d{2})[./-](?P<month>\d{1,2})[./-](?P<day>\d{1,2})(?!\d)"
)
_KOREAN_DATE_RE = re.compile(
    r"(?<!\d)(?P<year>\d{4})년\s*(?P<month>\d{1,2})월\s*(?P<day>\d{1,2})일"
)
_KOREAN_NO_YEAR_RE = re.compile(
    r"(?<!\d)(?P<month>\d{1,2})월\s*(?P<day>\d{1,2})일"
)
_NUMERIC_NO_YEAR_RE = re.compile(
    r"(?<![\d./-])(?P<month>\d{1,2})[./-](?P<day>\d{1,2})(?:일)?(?![\d./-])"
)


def _expand_year(value: str) -> int:
    year = int(value)
    return 2000 + year if year < 100 else year


def _make_date(year: int, month: int, day: int, raw: str) -> ParsedDate:
    try:
        parsed = date(year, month, day)
    except ValueError:
        return ParsedDate(
            error=f"유효하지 않은 날짜입니다: {raw}. 날짜를 다시 확인해 주세요.",
            matched_text=raw,
        )
    return ParsedDate(value=parsed.isoformat(), matched_text=raw)


def _parse_no_year(month: int, day: int, raw: str, today: date) -> ParsedDate:
    # Preserve the existing product rule: a month/day without a year means the
    # most recent occurrence that is not in the future.
    candidate = _make_date(today.year, month, day, raw)
    if candidate.error:
        return candidate
    parsed = date.fromisoformat(candidate.value or "")
    if parsed > today:
        candidate = _make_date(today.year - 1, month, day, raw)
    return candidate


def parse_date_token(token: str, *, today: Optional[date] = None) -> ParsedDate:
    """Parse one date token without scanning surrounding text."""
    today = today or get_application_today()
    raw = token.strip()

    match = _KOREAN_DATE_RE.fullmatch(raw)
    if match:
        return _make_date(
            int(match.group("year")),
            int(match.group("month")),
            int(match.group("day")),
            raw,
        )

    match = _FULL_DATE_RE.fullmatch(raw)
    if match:
        return _make_date(
            int(match.group("year")),
            int(match.group("month")),
            int(match.group("day")),
            raw,
        )

    match = _SHORT_YEAR_DATE_RE.fullmatch(raw)
    if match:
        return _make_date(
            _expand_year(match.group("year")),
            int(match.group("month")),
            int(match.group("day")),
            raw,
        )

    match = _KOREAN_NO_YEAR_RE.fullmatch(raw)
    if match:
        return _parse_no_year(
            int(match.group("month")), int(match.group("day")), raw, today
        )

    match = _NUMERIC_NO_YEAR_RE.fullmatch(raw)
    if match:
        return _parse_no_year(
            int(match.group("month")), int(match.group("day")), raw, today
        )

    return ParsedDate()


def parse_date_range_expression(
    query: str, *, today: Optional[date] = None
) -> ParsedDateRange:
    """Parse a day or month range and validate both boundaries."""
    today = today or get_application_today()

    # Month-only ranges must be checked first.  The surface form ``25.12`` is
    # ambiguous in isolation (December 25 vs. December 2025), but when both
    # sides of a range use the same YY.MM shape it is unambiguously a month
    # range.  The negative look-ahead in ``_MONTH_RANGE_RE`` prevents full
    # dates such as ``2025.12.11`` from matching here.
    match = _MONTH_RANGE_RE.search(query)
    if match:
        sy, sm = _expand_year(match.group("sy")), int(match.group("sm"))
        ey, em = _expand_year(match.group("ey")), int(match.group("em"))
        if not 1 <= sm <= 12:
            raw = f"{match.group('sy')}.{match.group('sm')}"
            return ParsedDateRange(
                error=f"유효하지 않은 연월입니다: {raw}.",
                matched_text=match.group(0),
            )
        if not 1 <= em <= 12:
            raw = f"{match.group('ey')}.{match.group('em')}"
            return ParsedDateRange(
                error=f"유효하지 않은 연월입니다: {raw}.",
                matched_text=match.group(0),
            )
        start = date(sy, sm, 1)
        end = date(ey, em, calendar.monthrange(ey, em)[1])
        if start > end:
            return ParsedDateRange(
                error=(
                    f"기간 시작월 {start:%Y-%m}이 종료월 {end:%Y-%m}보다 늦습니다. "
                    "기간을 다시 확인해 주세요."
                ),
                matched_text=match.group(0),
            )
        return ParsedDateRange(
            start_date=start.isoformat(),
            end_date=end.isoformat(),
            matched_text=match.group(0),
        )

    match = _DAY_RANGE_RE.search(query)
    if match:
        start = parse_date_token(match.group("start"), today=today)
        end = parse_date_token(match.group("end"), today=today)
        if start.error:
            return ParsedDateRange(error=start.error, matched_text=match.group(0))
        if end.error:
            return ParsedDateRange(error=end.error, matched_text=match.group(0))
        if start.value and end.value:
            if start.value > end.value:
                return ParsedDateRange(
                    error=(
                        f"기간 시작일 {start.value}이 종료일 {end.value}보다 늦습니다. "
                        "기간을 다시 확인해 주세요."
                    ),
                    matched_text=match.group(0),
                )
            return ParsedDateRange(
                start_date=start.value,
                end_date=end.value,
                matched_text=match.group(0),
            )

    return ParsedDateRange()


def parse_date_expression(query: str, *, today: Optional[date] = None) -> ParsedDate:
    """Scan a natural-language query for one validated date."""
    today = today or get_application_today()

    # A range is not a single date. The caller should use the range parser.
    range_result = parse_date_range_expression(query, today=today)
    if range_result.error:
        return ParsedDate(error=range_result.error, matched_text=range_result.matched_text)
    if range_result.value:
        return ParsedDate()

    if "오늘" in query:
        return ParsedDate(value=today.isoformat(), matched_text="오늘")
    if "어제" in query:
        return ParsedDate(value=(today - timedelta(days=1)).isoformat(), matched_text="어제")
    if "그제" in query or "그저께" in query:
        raw = "그저께" if "그저께" in query else "그제"
        return ParsedDate(value=(today - timedelta(days=2)).isoformat(), matched_text=raw)

    days_ago = re.search(r"(?<!\d)(\d+)일\s*전", query)
    if days_ago:
        days = int(days_ago.group(1))
        return ParsedDate(
            value=(today - timedelta(days=days)).isoformat(),
            matched_text=days_ago.group(0),
        )

    for pattern in (
        _KOREAN_DATE_RE,
        _FULL_DATE_RE,
        _SHORT_YEAR_DATE_RE,
        _KOREAN_NO_YEAR_RE,
        _NUMERIC_NO_YEAR_RE,
    ):
        match = pattern.search(query)
        if match:
            return parse_date_token(match.group(0), today=today)

    return ParsedDate()
