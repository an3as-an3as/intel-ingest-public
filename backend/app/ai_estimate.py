"""Rough monthly AI cost of a stream, from this install's own history.

Every number is an estimate: article volume, triage drop rate and text length come from the last
30 days when available; token counts are characters / 4; output sizes are fixed assumptions.
Prices are list prices (USD per million tokens) kept in MODEL_PRICES; unknown models get no
dollar figure, only call and token counts.
"""
from datetime import datetime, timedelta, timezone

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from .config import get_settings
from .model_settings import model_for
from .models import Article, ArticleTriage, IngestRun, PirSet, SourceProfile
from .pipeline import triage
from .pipeline.classify import build_system_prompt

PRICES_AS_OF = '2026-11'
# input, output, cache read (USD per million tokens); batch halves input and output.
MODEL_PRICES = {
    'claude-haiku-5-5': (0.10, 0.50, 0.01),
    'claude-sonnet-5-5': (2.00, 10.00, 0.10),
    'claude-opus-5-5': (4.00, 20.00, 0.20),
}
CLASSIFY_OUTPUT_TOKENS = 450   # JSON result incl. short rationales (assumption)
TRIAGE_OUTPUT_TOKENS = 12      # per item: {id, keep, urgent}
HEADLINE_TOKENS = 40
DEFAULT_NEW_PER_REQUEST = 40   # no history: assume 40 new articles per request (of max 100)
DEFAULT_IRRELEVANT = 0.75


def tokens(text: str | int | float) -> int:
    return int(text if isinstance(text, (int, float)) else len(text)) // 4


def _history(db: Session) -> dict:
    since = datetime.now(timezone.utc) - timedelta(days=30)
    nc = select(SourceProfile.id).where(SourceProfile.source == 'newscatcher')
    new, requests = db.execute(select(func.sum(IngestRun.new_articles), func.sum(IngestRun.planned_requests))
                               .where(IngestRun.started_at >= since, IngestRun.profile_id.in_(nc),
                                      IngestRun.status.in_(('success', 'partial')))).one()
    per_request = (new / requests) if new and requests else None
    triaged = db.execute(select(ArticleTriage.decision, func.count()).where(ArticleTriage.created_at >= since)
                         .group_by(ArticleTriage.decision)).all()
    counts = dict(triaged)
    total_triaged = sum(counts.values())
    drop = counts.get('drop', 0) / total_triaged if total_triaged >= 50 else None
    recent = select(Article).where(Article.ingested_at >= since).subquery()
    total, irrelevant, body = db.execute(select(func.count(), func.sum(case((recent.c.status == 'irrelevant', 1), else_=0)),
                                                func.avg(func.length(func.coalesce(recent.c.body, ''))))).one()
    return {'new_per_request': per_request, 'triage_drop': drop,
            'irrelevant_share': (irrelevant or 0) / total if total else None,
            'avg_body_chars': float(body) if body else None}


def _usd(model: str, fresh_in: int, cached_in: int, out: int, batch: bool = False) -> float | None:
    price = MODEL_PRICES.get(model)
    if not price:
        return None
    factor = 0.5 if batch else 1.0
    return (fresh_in * price[0] * factor + out * price[1] * factor + cached_in * price[2]) / 1_000_000


def estimate(db: Session, requests_per_poll: int, polls_per_30_days: float, extra_set: PirSet | None = None) -> dict:
    st = get_settings()
    h = _history(db)
    sets = list(db.scalars(select(PirSet)))
    if extra_set is not None and extra_set not in sets:
        sets.append(extra_set)
    per_request = h['new_per_request'] or DEFAULT_NEW_PER_REQUEST
    articles = round(per_request * requests_per_poll * polls_per_30_days)
    irrelevant = h['irrelevant_share'] if h['irrelevant_share'] is not None else DEFAULT_IRRELEVANT
    # Triage drops at most the irrelevant share; until measured, assume it catches two thirds of it.
    drop = h['triage_drop'] if h['triage_drop'] is not None else irrelevant * 2 / 3
    if not st.triage_enabled:
        drop = 0.0
    full = round(articles * (1 - drop))
    body_chars = min(h['avg_body_chars'] or st.article_text_max_chars, st.article_text_max_chars) if st.fetch_article_text else 0
    catalogue = tokens(build_system_prompt(sets))
    compact = tokens(triage.system_prompt(*triage.compact_catalogue(sets)))
    model = model_for(db, 'classify')['model']
    # Full classification: catalogue cached, article fresh. Triage: compact catalogue cached per batch.
    full_in, full_cached, full_out = full * (tokens(body_chars) + HEADLINE_TOKENS), full * catalogue, full * CLASSIFY_OUTPUT_TOKENS
    triage_calls = -(-articles // st.triage_batch_size) if st.triage_enabled else 0
    tri_in, tri_cached, tri_out = articles * HEADLINE_TOKENS, triage_calls * compact, articles * TRIAGE_OUTPUT_TOKENS
    usd_full = _usd(model, full_in, full_cached, full_out, batch=st.classify_batch_api)
    usd_triage = _usd(model, tri_in, tri_cached, tri_out)
    usd = None if usd_full is None or usd_triage is None else round(usd_full + usd_triage, 2)
    return {
        'model': model, 'articles_per_30_days': articles, 'triage_calls': triage_calls,
        'full_classifications': full, 'triage_drop_share': round(drop, 2),
        'input_tokens': full_in + tri_in, 'cached_tokens': full_cached + tri_cached, 'output_tokens': full_out + tri_out,
        'usd_per_30_days': usd, 'prices_as_of': PRICES_AS_OF if usd is not None else None,
        'basis': {
            'new_articles_per_request': round(per_request, 1),
            'per_request_from': 'last 30 days' if h['new_per_request'] else 'assumption (no history)',
            'triage_drop_from': 'measured' if h['triage_drop'] is not None else 'assumed: two thirds of the irrelevant share',
            'batch_api': st.classify_batch_api,
        },
        'note': 'Rough estimate from this install\'s last 30 days; actual volume depends on the news. '
                'Excludes reports (one summary-model call per dashboard per week, month and quarter) and the '
                'one-off plan draft. Tokens are approximated as characters / 4.',
    }
