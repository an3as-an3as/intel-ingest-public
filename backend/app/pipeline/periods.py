"""Calendar reporting periods (UTC): ISO weeks, months and quarters.

Reports cover closed periods only. Layering: a week belongs to the month containing its Thursday
(the ISO rule), so every week sits in exactly one month; a quarter is exactly three months.
"""
from datetime import datetime, timedelta, timezone

KINDS = ('week', 'month', 'quarter')


def _midnight(d: datetime) -> datetime:
    return d.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)


def week_of(d: datetime) -> tuple[datetime, datetime]:
    start = _midnight(d) - timedelta(days=d.astimezone(timezone.utc).weekday())
    return start, start + timedelta(days=7)


def month_of(d: datetime) -> tuple[datetime, datetime]:
    start = _midnight(d).replace(day=1)
    end = (start + timedelta(days=32)).replace(day=1)
    return start, end


def quarter_of(d: datetime) -> tuple[datetime, datetime]:
    d = d.astimezone(timezone.utc)
    start = _midnight(d).replace(month=3 * ((d.month - 1) // 3) + 1, day=1)
    end = start
    for _ in range(3):
        end = month_of(end)[1]
    return start, end


def bounds(kind: str, d: datetime) -> tuple[datetime, datetime]:
    return {'week': week_of, 'month': month_of, 'quarter': quarter_of}[kind](d)


def label(kind: str, start: datetime) -> str:
    if kind == 'week':
        year, week, _ = start.isocalendar()
        return f'Week {year}-W{week:02d}'
    if kind == 'month':
        return start.strftime('%B %Y')
    return f'Q{(start.month - 1) // 3 + 1} {start.year}'


def last_closed(kind: str, now: datetime) -> tuple[str, datetime, datetime]:
    start, _ = bounds(kind, now)
    start, end = bounds(kind, start - timedelta(seconds=1))
    return label(kind, start), start, end


def children(kind: str, start: datetime, end: datetime) -> list[tuple[str, datetime, datetime]]:
    """The child periods a layered report is built from: weeks of a month, months of a quarter."""
    out = []
    if kind == 'month':
        week_start, _ = week_of(start)
        while week_start < end:
            thursday = week_start + timedelta(days=3)
            if start <= thursday < end:
                out.append(('week', week_start, week_start + timedelta(days=7)))
            week_start += timedelta(days=7)
    elif kind == 'quarter':
        cursor = start
        while cursor < end:
            m_start, m_end = month_of(cursor)
            out.append(('month', m_start, m_end))
            cursor = m_end
    return out
