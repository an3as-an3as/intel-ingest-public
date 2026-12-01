"""Source labels (curated state-affiliated list) and hide/block rules.

Rules live in `source_blocks`: scope_id 0 = everywhere, otherwise a dashboard id.
The pseudo-domain `@state_affiliated` hides every labelled outlet in that scope.
Hidden articles are never deleted. Everywhere-blocks also stop new articles from
being classified (status `blocked`); unblocking queues them again.
"""
import json
import re
from pathlib import Path

from sqlalchemy import and_, exists, func, literal, not_, or_, select, update
from sqlalchemy.orm import Session

from .models import Article, SourceBlock, utcnow

STATE = '@state_affiliated'
LIBRARY = json.loads((Path(__file__).parent / 'sources' / 'state_affiliated_media.json').read_text())
LABELS = {s['domain']: s for s in LIBRARY['sources']}
_DOMAIN = re.compile(r'^(?=.{3,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$')


def normalize_domain(value: str) -> str:
    """Accept a domain or URL; return a lowercase host without www."""
    text = str(value or '').strip().lower()
    text = re.sub(r'^[a-z][a-z0-9+.-]*://', '', text).split('/')[0].split('?')[0].split('#')[0].split(':')[0]
    text = text.removeprefix('www.').rstrip('.')
    if not _DOMAIN.match(text):
        raise ValueError('Enter a valid source domain, e.g. example.com')
    return text


def label_for(domain: str | None):
    """Curated label for a domain or any of its parent domains."""
    host = (domain or '').lower().removeprefix('www.')
    parts = host.split('.')
    for i in range(len(parts) - 1):
        found = LABELS.get('.'.join(parts[i:]))
        if found:
            return {'category': found['category'], 'label': LIBRARY['categories'][found['category']],
                    'country': found['country'], 'name': found['name'], 'domain': found['domain']}
    return None


def _matches(column):
    """SQL: article domain equals the rule domain or is a subdomain of it."""
    host = func.lower(func.coalesce(Article.source_domain, ''))
    return or_(host == column, host.like(literal('%.') + column), host == literal('www.') + column)


def _matches_any(domains):
    host = func.lower(func.coalesce(Article.source_domain, ''))
    return or_(*[or_(host == d, host.like(f'%.{d}')) for d in domains]) if domains else literal(False)


def allowed(set_id: int | None = None):
    """SQL condition: article is not hidden for this dashboard (or everywhere)."""
    scopes = [0] if not set_id else [0, set_id]
    explicit = exists(select(SourceBlock.id).where(SourceBlock.scope_id.in_(scopes), SourceBlock.domain != STATE,
                                                   _matches(SourceBlock.domain)))
    hide_state = exists(select(SourceBlock.id).where(SourceBlock.scope_id.in_(scopes), SourceBlock.domain == STATE))
    return and_(not_(explicit), not_(and_(hide_state, _matches_any(list(LABELS)))))


def blocked_everywhere(db: Session, domain: str | None) -> bool:
    """Used at ingestion: should a new article skip classification?"""
    if not domain:
        return False
    rows = {r for r in db.scalars(select(SourceBlock.domain).where(SourceBlock.scope_id == 0))}
    if STATE in rows and label_for(domain):
        return True
    host = domain.lower().removeprefix('www.')
    return any(host == d or host.endswith('.' + d) for d in rows if d != STATE)


def policy(db: Session) -> dict:
    rows = db.scalars(select(SourceBlock).order_by(SourceBlock.scope_id, SourceBlock.domain)).all()
    scopes = {}
    for row in rows:
        entry = scopes.setdefault(row.scope_id, {'domains': [], 'hide_state_affiliated': False})
        if row.domain == STATE:
            entry['hide_state_affiliated'] = True
        else:
            entry['domains'].append({'domain': row.domain, 'label': label_for(row.domain),
                                     'created_at': row.created_at.isoformat()})
    return {'everywhere': scopes.get(0, {'domains': [], 'hide_state_affiliated': False}),
            'dashboards': {str(k): v for k, v in scopes.items() if k},
            'library': {'version': LIBRARY['version'], 'note': LIBRARY['note'], 'categories': LIBRARY['categories'],
                        'sources': LIBRARY['sources']}}


def _requeue_or_block(db: Session, domains_condition, block: bool) -> int:
    """Everywhere rules: stop classifying pending articles, or requeue blocked ones."""
    if block:
        result = db.execute(update(Article).where(Article.status == 'pending', domains_condition)
                            .values(status='blocked').execution_options(synchronize_session=False))
    else:
        result = db.execute(update(Article).where(Article.status == 'blocked', domains_condition)
                            .values(status='pending').execution_options(synchronize_session=False))
    return result.rowcount or 0


def _rule(db, scope_id, domain):
    return db.scalar(select(SourceBlock).where(SourceBlock.scope_id == scope_id, SourceBlock.domain == domain))


def set_rule(db: Session, scope_id: int, domain: str, enabled: bool) -> dict:
    """Add/remove a domain block or the state-affiliated toggle for a scope."""
    domain = domain if domain == STATE else normalize_domain(domain)
    row = _rule(db, scope_id, domain)
    changed = 0
    if enabled and row is None:
        db.add(SourceBlock(scope_id=scope_id, domain=domain, created_at=utcnow()))
        db.flush()
    elif not enabled and row is not None:
        db.delete(row)
        db.flush()
    if scope_id == 0:
        condition = _matches_any(list(LABELS)) if domain == STATE else _matches_any([domain])
        if enabled:
            changed = _requeue_or_block(db, condition, True)
        else:
            # Only requeue articles no remaining everywhere-rule still blocks.
            changed = _requeue_or_block(db, and_(condition, allowed(None)), False)
    db.commit()
    return {**policy(db), 'articles_updated': changed}


def source_overview(db: Session, set_id: int, stmt, limit: int = 50) -> dict:
    """Top sources among a dashboard's matched articles, including hidden ones."""
    sub = stmt.subquery()
    rows = db.execute(select(func.lower(func.coalesce(sub.c.source_domain, '')).label('domain'), func.count())
                      .group_by('domain').order_by(func.count().desc())).all()
    total = sum(n for _, n in rows)
    rules = policy(db)
    dash = rules['dashboards'].get(str(set_id), {'domains': [], 'hide_state_affiliated': False})
    everywhere = {d['domain'] for d in rules['everywhere']['domains']}
    here = {d['domain'] for d in dash['domains']}

    def hit(host, domains):
        host = host.removeprefix('www.')
        return next((d for d in domains if host == d or host.endswith('.' + d)), None)
    items = []
    for domain, count in rows[:limit]:
        label = label_for(domain)
        reason = None
        if hit(domain, everywhere):
            reason = 'blocked_everywhere'
        elif hit(domain, here):
            reason = 'hidden_here'
        elif label and rules['everywhere']['hide_state_affiliated']:
            reason = 'state_affiliated_everywhere'
        elif label and dash['hide_state_affiliated']:
            reason = 'state_affiliated_here'
        items.append({'domain': domain or '(unknown)', 'count': count, 'share': round(count / total, 4) if total else 0,
                      'label': label, 'hidden': reason, 'rule_domain': hit(domain, everywhere) or hit(domain, here)})
    return {'set_id': set_id, 'total': total, 'distinct_sources': len(rows), 'items': items,
            'hide_state_affiliated': dash['hide_state_affiliated'],
            'hide_state_affiliated_everywhere': rules['everywhere']['hide_state_affiliated']}
