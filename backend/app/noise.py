"""Turn classifier rejections into collection exclusions.

An outlet whose articles a stream keeps collecting but the classifier (or triage) always rejects
costs twice: provider result slots and model calls. This finds those outlets per stream so the
analyst can exclude them at the provider (frees result slots, reducing truncation) or block them
everywhere (stops classification spend).
"""
from datetime import datetime, timedelta, timezone

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from .models import Article, ArticlePir, ArticleProfile


def noise_sources(db: Session, profile_id: int, days: int = 30, min_articles: int = 15, min_share: float = 0.95) -> list[dict]:
    since = datetime.now(timezone.utc) - timedelta(days=days)
    matched = select(ArticlePir.article_id)
    rows = db.execute(
        select(Article.source_domain, func.count(),
               func.sum(case((Article.status == 'irrelevant', 1), else_=0)),
               func.sum(case((Article.id.in_(matched), 1), else_=0)))
        .join(ArticleProfile, ArticleProfile.article_id == Article.id)
        .where(ArticleProfile.profile_id == profile_id, Article.ingested_at >= since,
               Article.source_domain.is_not(None), Article.status.in_(('irrelevant', 'enriched')))
        .group_by(Article.source_domain)).all()
    out = []
    for domain, total, irrelevant, with_match in rows:
        share = (irrelevant or 0) / total if total else 0
        if total >= min_articles and share >= min_share and not with_match:
            out.append({'domain': domain, 'articles': total, 'irrelevant_share': round(share, 3)})
    return sorted(out, key=lambda r: -r['articles'])


def add_provider_exclusions(params: dict, domains: list[str]) -> dict:
    """Merge domains into the stream's native not_sources filter (NewsCatcher, at most 100)."""
    native = dict(params.get('native_filters') or {})
    current = native.get('not_sources') or []
    if isinstance(current, str):
        current = [d.strip() for d in current.split(',') if d.strip()]
    merged = list(dict.fromkeys([*current, *[d.strip().lower() for d in domains if d and d.strip()]]))
    if len(merged) > 100:
        raise ValueError('NewsCatcher accepts at most 100 excluded sources per stream')
    native['not_sources'] = merged
    return {**params, 'native_filters': native}
