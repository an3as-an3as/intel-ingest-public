"""Per-PIR coverage report (design: docs/internal/pir-coverage-design.md, Layer 1 steps 2-4)."""
import os
os.environ['DATABASE_URL'] = 'sqlite://'
os.environ['APP_PASSWORD'] = ''

import unittest
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db
from app.main import app
from app.models import (Article, ArticleKeywordHit, ArticlePir, ArticleProfile, ArticleTermScan, KeywordPirTag, Pir,
                        PirSet, ProfileDashboard, SourceProfile)
from app.pir_coverage import attribute_pending, coverage_report, match_terms

NOW = datetime.now(timezone.utc)


class MatcherTests(unittest.TestCase):
    def test_whole_words_and_phrases_any_case(self):
        text = 'Suspected SABOTAGE of an undersea\ncable near Gotland; cables-repair ship sent.'
        self.assertEqual(match_terms(text, ['sabotage', 'undersea cable', 'cable', 'Gotland', 'sabot', 'drone']),
                         ['sabotage', 'undersea cable', 'cable', 'Gotland'])

    def test_no_partial_words_and_regex_characters_are_literal(self):
        self.assertEqual(match_terms('The cables were cut. Cost: $5 (est.)', ['cable', '$5', '(est.)', 'a.b']), ['$5', '(est.)'])


class CoverageTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://', poolclass=StaticPool, connect_args={'check_same_thread': False})
        event.listens_for(self.engine, 'connect')(lambda c, _: c.execute('PRAGMA foreign_keys=ON'))
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine, expire_on_commit=False)()
        db = self.db
        self.ps = PirSet(name='Baltic', description='objective')
        for code in ('B-1', 'B-2', 'B-3'):
            self.ps.pirs.append(Pir(code=code, title=f'{code} title', question=f'{code}?', priority=1, active=True))
        db.add(self.ps)
        self.tagged = SourceProfile(name='Tagged', source='newscatcher', enabled=False, interval_minutes=360,
                                    params={'keywords': ['sabotage', 'undersea cable', 'drone', 'untagged term']})
        self.plain = SourceProfile(name='Plain', source='newscatcher', enabled=False, interval_minutes=360,
                                   params={'keywords': ['sabotage']})
        db.add_all([self.tagged, self.plain]); db.flush()
        db.add_all([ProfileDashboard(profile_id=self.tagged.id, set_id=self.ps.id),
                    ProfileDashboard(profile_id=self.plain.id, set_id=self.ps.id)])
        b1, b2, b3 = self.ps.pirs
        self.b1, self.b2, self.b3 = b1, b2, b3
        db.add_all([KeywordPirTag(profile_id=self.tagged.id, term='sabotage', pir_id=b1.id),
                    KeywordPirTag(profile_id=self.tagged.id, term='undersea cable', pir_id=b1.id),
                    KeywordPirTag(profile_id=self.tagged.id, term='undersea cable', pir_id=b2.id),
                    KeywordPirTag(profile_id=self.tagged.id, term='drone', pir_id=b2.id)])
        db.commit()

    def tearDown(self):
        app.dependency_overrides.clear()
        self.db.close()
        self.engine.dispose()

    def _article(self, n, title, status='enriched', pirs=(), profile=None, summary=None, age_days=1):
        a = Article(url=f'https://example.test/{n}', title=title, title_hash=f'h{n}', published_at=NOW, ingested_at=NOW - timedelta(days=age_days),
                    status=status, ai_summary=summary)
        self.db.add(a); self.db.flush()
        self.db.add(ArticleProfile(article_id=a.id, profile_id=(profile or self.tagged).id))
        for pir in pirs:
            self.db.add(ArticlePir(article_id=a.id, pir_id=pir.id, score=0.9, rationale='r'))
        return a

    def test_only_classified_articles_of_tagged_streams_are_scanned_once(self):
        self._article(1, 'Sabotage suspected')
        self._article(2, 'Sabotage suspected', status='pending')
        self._article(3, 'Sabotage elsewhere', profile=self.plain)
        self.db.commit()
        self.assertEqual(attribute_pending(self.db), 1)
        self.assertEqual(attribute_pending(self.db), 0)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ArticleTermScan)), 1)
        self.assertEqual([h.term for h in self.db.scalars(select(ArticleKeywordHit))], ['sabotage'])

    def test_english_summary_attributes_a_foreign_language_article(self):
        self._article(1, 'Sabotage mistænkt ved Bornholm', summary='Undersea cable damaged near Bornholm.')
        self._article(2, 'Kabel beschädigt', summary='A ship was detained.')
        self.db.commit()
        attribute_pending(self.db)
        hits = {(h.article_id, h.term) for h in self.db.scalars(select(ArticleKeywordHit))}
        self.assertIn('undersea cable', {t for _, t in hits})
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ArticleTermScan).where(ArticleTermScan.hits == 0)), 1)

    def test_report_counts_per_requirement_and_reconciles_with_classification(self):
        self._article(1, 'Sabotage at port', pirs=[self.b1])                # B-1 term, matched B-1
        self._article(2, 'Undersea cable cut', pirs=[self.b2])               # B-1+B-2 term, matched B-2 only
        self._article(3, 'Drone sighting', status='irrelevant')              # B-2 term, noise
        self._article(4, 'Election news', pirs=[self.b1])                    # matched B-1, no B-1 term
        self._article(5, 'Lufthavn lukket', status='irrelevant')             # unattributed, no match
        self._article(6, 'Sabotage', status='pending')                       # waiting
        self._article(7, 'Sabotage long ago', pirs=[self.b1], age_days=60)   # outside the period
        self.db.commit()
        attribute_pending(self.db)
        report = coverage_report(self.db, self.ps.id, days=30)
        by = {p['code']: p for p in report['pirs']}
        self.assertEqual(report['totals'], {'articles': 6, 'scanned': 5, 'waiting': 1, 'unattributed': 2, 'unattributed_matched': 1})
        self.assertEqual({k: by['B-1'][k] for k in ('collected', 'collected_matched', 'matched', 'matched_elsewhere', 'noise')},
                         {'collected': 2, 'collected_matched': 1, 'matched': 2, 'matched_elsewhere': 1, 'noise': 0})
        self.assertEqual({k: by['B-2'][k] for k in ('collected', 'collected_matched', 'matched', 'matched_elsewhere', 'noise')},
                         {'collected': 2, 'collected_matched': 1, 'matched': 1, 'matched_elsewhere': 0, 'noise': 1})
        self.assertEqual(by['B-3']['terms'], [])
        self.assertEqual(by['B-3']['collected'], 0)
        # Criterion 4: "matched" equals article_pirs rows for the tagged streams' articles in the period.
        since = datetime.now(timezone.utc) - timedelta(days=30)
        for pir in (self.b1, self.b2, self.b3):
            expected = self.db.scalar(select(func.count(func.distinct(ArticlePir.article_id)))
                                      .join(Article, Article.id == ArticlePir.article_id)
                                      .join(ArticleProfile, ArticleProfile.article_id == Article.id)
                                      .where(ArticlePir.pir_id == pir.id, ArticleProfile.profile_id == self.tagged.id,
                                             Article.ingested_at >= since))
            self.assertEqual(by[pir.code]['matched'], expected)
        terms = {t['term']: t for t in report['terms']}
        self.assertEqual(terms['undersea cable'], {'term': 'undersea cable', 'pirs': ['B-1', 'B-2'], 'hits': 1, 'matched': 1, 'match_rate': 1.0})
        self.assertEqual(terms['drone']['match_rate'], 0.0)
        self.assertNotIn('untagged term', terms)

    def test_untagged_dashboard_explains_itself(self):
        other = PirSet(name='Other', description='o'); self.db.add(other); self.db.commit()
        report = coverage_report(self.db, other.id)
        self.assertEqual(report['pirs'], [])
        self.assertIn('No stream', report['message'])

    def test_api_route(self):
        self._article(1, 'Sabotage at port', pirs=[self.b1]); self.db.commit()
        attribute_pending(self.db); self.db.commit()
        app.dependency_overrides[get_db] = lambda: self.db
        client = TestClient(app)
        body = client.get(f'/api/pir-sets/{self.ps.id}/coverage?days=7').json()
        self.assertEqual(body['days'], 7)
        self.assertEqual([s['name'] for s in body['streams']], ['Tagged'])
        self.assertEqual(client.get('/api/pir-sets/9999/coverage').status_code, 404)


if __name__ == '__main__':
    unittest.main()
