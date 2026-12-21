"""Per-PIR coverage for tagged streams (design: docs/internal/pir-coverage-design.md, Layer 1).

Attribution is local and costs no provider calls: once an article of a tagged stream has its final
status, its title, description, body and English AI summary are searched for the stream's keywords.
The report then joins those hits with the keyword -> PIR tags and the classification (article_pirs).

Local matching is an approximation of why the provider returned an article (no stemming, and the
provider also matches English translations), so the report shows unattributed articles separately.
"""
import re
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import (Article, ArticleKeywordHit, ArticlePir, ArticleProfile, ArticleTermScan, KeywordPirTag, Pir,
                     ProfileDashboard, SourceProfile)

FINAL = ('enriched', 'irrelevant')
NOTE = ('Keywords are matched locally in the title, description, body and English AI summary, without stemming. '
        'Unattributed articles were returned by the provider for a reason we cannot see here, usually its '
        'English translation of a foreign-language article.')


@lru_cache(maxsize=4096)
def term_pattern(term: str) -> re.Pattern:
    """Whole word or phrase, any case, any run of whitespace between the words."""
    words = [re.escape(w) for w in term.split()]
    return re.compile(r'(?<!\w)' + r'\s+'.join(words) + r'(?!\w)', re.IGNORECASE)


def match_terms(text: str, terms) -> list[str]:
    return [t for t in terms if t.strip() and term_pattern(t.strip()).search(text)]


def _article_text(a: Article) -> str:
    return '\n'.join(x for x in (a.title, a.description, a.body, a.ai_summary) if x)


def tagged_profile_ids(s: Session) -> list[int]:
    return list(s.scalars(select(KeywordPirTag.profile_id).distinct()))


def attribute_pending(s: Session, limit: int = 2000) -> int:
    """Scan classified articles of tagged streams that have not been scanned yet. Untagged streams are skipped."""
    profiles = {p.id: p for p in s.scalars(select(SourceProfile).where(SourceProfile.id.in_(tagged_profile_ids(s))))}
    if not profiles:
        return 0
    rows = s.execute(
        select(Article, ArticleProfile.profile_id)
        .join(ArticleProfile, ArticleProfile.article_id == Article.id)
        .outerjoin(ArticleTermScan, (ArticleTermScan.article_id == Article.id)
                   & (ArticleTermScan.profile_id == ArticleProfile.profile_id))
        .where(ArticleProfile.profile_id.in_(list(profiles)), Article.status.in_(FINAL),
               ArticleTermScan.article_id.is_(None))
        .order_by(Article.id).limit(limit)).all()
    for article, pid in rows:
        terms = list(dict.fromkeys(t.strip() for t in (profiles[pid].params or {}).get('keywords') or [] if t.strip()))
        hits = match_terms(_article_text(article), terms)
        s.add(ArticleTermScan(article_id=article.id, profile_id=pid, hits=len(hits)))
        for term in hits:
            s.add(ArticleKeywordHit(article_id=article.id, profile_id=pid, term=term[:60]))
    s.flush()
    return len(rows)


def coverage_report(db: Session, set_id: int, days: int = 30, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(days=days)
    pirs = db.scalars(select(Pir).where(Pir.set_id == set_id, Pir.active.is_(True)).order_by(Pir.code)).all()
    linked = set(db.scalars(select(ProfileDashboard.profile_id).where(ProfileDashboard.set_id == set_id)))
    tag_rows = db.execute(select(KeywordPirTag.profile_id, KeywordPirTag.term, KeywordPirTag.pir_id)
                          .where(KeywordPirTag.profile_id.in_(linked))).all() if linked else []
    profile_ids = sorted({pid for pid, _, _ in tag_rows})
    base = {'days': days, 'note': NOTE, 'streams': [], 'pirs': [], 'terms': [],
            'totals': {'articles': 0, 'scanned': 0, 'waiting': 0, 'unattributed': 0, 'unattributed_matched': 0}}
    if not profile_ids:
        base['message'] = 'No stream linked to this dashboard has keywords tagged with requirements yet.'
        return base

    names = dict(db.execute(select(SourceProfile.id, SourceProfile.name).where(SourceProfile.id.in_(profile_ids))).all())
    base['streams'] = [{'id': pid, 'name': names.get(pid)} for pid in profile_ids]
    pir_ids = {p.id for p in pirs}
    term_pirs: dict[str, set[int]] = {}  # casefolded term -> PIR ids (union over the tagged streams)
    term_label: dict[str, str] = {}
    for _, term, pid in tag_rows:
        if pid in pir_ids:
            term_pirs.setdefault(term.casefold(), set()).add(pid)
            term_label.setdefault(term.casefold(), term)

    articles = {aid: status for aid, status in db.execute(
        select(Article.id, Article.status).join(ArticleProfile, ArticleProfile.article_id == Article.id)
        .where(ArticleProfile.profile_id.in_(profile_ids), Article.ingested_at >= since)).all()}
    ids = list(articles)
    scanned, hits, matches = set(), {}, {}
    for chunk in (ids[i:i + 5000] for i in range(0, len(ids), 5000)):
        scanned.update(db.scalars(select(ArticleTermScan.article_id).where(
            ArticleTermScan.article_id.in_(chunk), ArticleTermScan.profile_id.in_(profile_ids))))
        for aid, term in db.execute(select(ArticleKeywordHit.article_id, ArticleKeywordHit.term).where(
                ArticleKeywordHit.article_id.in_(chunk), ArticleKeywordHit.profile_id.in_(profile_ids))):
            hits.setdefault(aid, set()).add(term.casefold())
        for aid, pid in db.execute(select(ArticlePir.article_id, ArticlePir.pir_id).where(
                ArticlePir.article_id.in_(chunk), ArticlePir.pir_id.in_(pir_ids))):
            matches.setdefault(aid, set()).add(pid)

    unattributed = scanned - set(hits)
    base['totals'] = {'articles': len(ids), 'scanned': len(scanned),
                      'waiting': sum(1 for a in ids if a not in scanned and articles[a] not in FINAL),
                      'unattributed': len(unattributed),
                      'unattributed_matched': sum(1 for a in unattributed if matches.get(a))}

    for p in pirs:
        own = {t for t, ps in term_pirs.items() if p.id in ps}
        collected = {a for a, ts in hits.items() if ts & own}
        matched = {a for a, ps in matches.items() if p.id in ps}
        base['pirs'].append({
            'id': p.id, 'code': p.code, 'title': p.title, 'terms': sorted(term_label[t] for t in own),
            'collected': len(collected),
            'collected_matched': len(collected & matched),
            'matched': len(matched),
            'matched_elsewhere': len((matched & scanned) - collected),
            'noise': sum(1 for a in collected if not matches.get(a)),
        })

    for term, ps in sorted(term_pirs.items()):
        found = [a for a, ts in hits.items() if term in ts]
        useful = sum(1 for a in found if matches.get(a, set()) & ps)
        base['terms'].append({'term': term_label[term], 'pirs': sorted(p.code for p in pirs if p.id in ps),
                              'hits': len(found), 'matched': useful,
                              'match_rate': round(useful / len(found), 2) if found else None})
    base['terms'].sort(key=lambda t: (-t['hits'], t['term'].casefold()))
    return base
