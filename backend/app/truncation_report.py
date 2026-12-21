"""Truncation report: per stream, how much of what the provider matched did we actually fetch?

Reads the `total_hits` / `missed_estimate` that each NewsCatcher request records in
IngestRun.request_metrics. Read-only; makes no provider calls and costs no credits.

    python -m app.truncation_report            # last 7 days
    python -m app.truncation_report --days 30

A stream with low coverage is losing matches to the one-page-per-part limit and is the
first candidate to split (by category, language or a shorter polling window).
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone

from sqlalchemy import select


def summarize(runs) -> dict:
    """Aggregate (profile_id, request_metrics) pairs into per-profile truncation stats."""
    out: dict = {}
    for profile_id, metrics in runs:
        s = out.setdefault(profile_id, {'requests': 0, 'measured': 0, 'returned': 0, 'total_hits': 0,
                                        'missed': 0, 'deferred': 0, 'extra_pages': 0,
                                        'truncated_requests': 0, 'unmeasured': 0})
        for m in metrics or []:
            if m.get('status') != 'success':
                continue
            s['requests'] += 1
            if m.get('continuation_of') is not None:
                s['extra_pages'] += 1  # counted in its first page's returned_total
                continue
            total = m.get('total_hits')
            if not isinstance(total, int) or isinstance(total, bool):
                s['unmeasured'] += 1  # e.g. /search, or runs from before the truncation log
                continue
            s['measured'] += 1
            s['returned'] += int(m.get('returned_total', m.get('returned')) or 0)
            s['deferred'] += (int(m.get('missed_estimate') or 0) if m.get('resume_from') else 0)
            s['total_hits'] += total
            missed = int(m.get('missed_estimate') or 0)
            s['missed'] += missed
            s['truncated_requests'] += missed > 0
    for s in out.values():
        s['coverage'] = round(s['returned'] / s['total_hits'], 3) if s['total_hits'] else None
    return out


def main(argv=None) -> int:
    from app.db import SessionLocal
    from app.models import IngestRun, SourceProfile

    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--days', type=int, default=7)
    args = ap.parse_args(argv)
    since = datetime.now(timezone.utc) - timedelta(days=args.days)
    with SessionLocal() as db:
        rows = db.execute(select(IngestRun.profile_id, IngestRun.request_metrics)
                          .where(IngestRun.started_at >= since)).all()
        names = dict(db.execute(select(SourceProfile.id, SourceProfile.name)).all())
    stats = summarize(rows)
    print(f'Truncation report, last {args.days} days (coverage = returned / provider total_hits)')
    print(f'{"stream":40} {"req":>5} {"meas":>5} {"returned":>9} {"matches":>9} {"missed":>8} {"deferred":>9} {"pages+":>6} {"cover":>6}')
    order = sorted(stats.items(), key=lambda kv: (kv[1]['coverage'] is None, kv[1]['coverage'] or 0))
    for pid, s in order:
        name = (names.get(pid) or f'#{pid}')[:40]
        cover = f'{s["coverage"]:.0%}' if s['coverage'] is not None else 'n/a'
        print(f'{name:40} {s["requests"]:>5} {s["measured"]:>5} {s["returned"]:>9} {s["total_hits"]:>9} {s["missed"]:>8} {s["deferred"]:>9} {s["extra_pages"]:>6} {cover:>6}')
    if not stats:
        print('(no runs in window)')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
