"""Source labels, per-dashboard/everywhere hiding, overview and ingestion blocking."""
import unittest
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db
from app.main import app
from app.models import Article, ArticlePir, Pir, PirSet, Summary, utcnow
from app import source_policy as sp


class SourcePolicyTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://', poolclass=StaticPool, connect_args={'check_same_thread': False})
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine, expire_on_commit=False)()
        app.dependency_overrides[get_db] = lambda: self.db
        self.client = TestClient(app)
        self.a = PirSet(name='A'); self.b = PirSet(name='B'); self.db.add_all([self.a, self.b]); self.db.flush()
        self.pa = Pir(set_id=self.a.id, code='A-1', title='A', question='?'); self.pb = Pir(set_id=self.b.id, code='B-1', title='B', question='?')
        self.db.add_all([self.pa, self.pb]); self.db.flush()
        self.n = 0
        for domain in ['news-pravda.com', 'it.news-pravda.com', 'www.tass.com', 'err.ee', 'err.ee', 'reuters.com', 'europesays.com']:
            self.article(domain)
        self.db.commit()

    def tearDown(self):
        app.dependency_overrides.clear(); self.client.close(); self.db.close(); self.engine.dispose()

    def article(self, domain, status='enriched'):
        self.n += 1
        a = Article(url=f'https://{domain}/{self.n}', title=f'T{self.n}', title_hash=str(self.n), source_domain=domain,
                    published_at=utcnow() - timedelta(hours=self.n), status=status, lat=59, lon=24)
        self.db.add(a); self.db.flush()
        for pir in (self.pa, self.pb):
            self.db.add(ArticlePir(article_id=a.id, pir_id=pir.id, score=.9))
        return a

    def domains(self, set_id=None):
        params = {'set_id': set_id} if set_id else {}
        return sorted(i['source_domain'] for i in self.client.get('/api/articles', params=params).json()['items'])

    def rule(self, domain, scope='dashboard', set_id=None, enabled=True):
        r = self.client.put('/api/source-policy/rules', json={'domain': domain, 'scope': scope, 'set_id': set_id, 'enabled': enabled})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_labels_cover_subdomains_and_unlabelled_sources(self):
        self.assertEqual(sp.label_for('it.news-pravda.com')['category'], 'disinformation_network')
        self.assertEqual(sp.label_for('www.tass.com')['country'], 'RU')
        self.assertIsNone(sp.label_for('err.ee'))
        self.assertIsNone(sp.label_for('notrt.com'))  # suffix must be a whole domain label
        item = next(i for i in self.client.get('/api/articles').json()['items'] if i['source_domain'] == 'www.tass.com')
        self.assertEqual(item['source_label']['name'], 'TASS')

    def test_domain_validation(self):
        self.assertEqual(sp.normalize_domain('https://www.Example.com/path?q=1'), 'example.com')
        for bad in ('', 'not a domain', 'javascript:alert(1)', '%.com'):
            with self.assertRaises(ValueError):
                sp.normalize_domain(bad)
        r = self.client.put('/api/source-policy/rules', json={'domain': 'bad domain', 'scope': 'everywhere'})
        self.assertEqual(r.status_code, 400)

    def test_dashboard_hide_only_affects_that_dashboard_and_is_reversible(self):
        self.rule('news-pravda.com', set_id=self.a.id)
        self.assertNotIn('news-pravda.com', self.domains(self.a.id))
        self.assertNotIn('it.news-pravda.com', self.domains(self.a.id))
        self.assertIn('news-pravda.com', self.domains(self.b.id))
        self.assertIn('news-pravda.com', self.domains())
        overview = self.client.get(f'/api/dashboards/{self.a.id}/sources').json()
        hidden = {i['domain']: i['hidden'] for i in overview['items']}
        self.assertEqual(hidden['news-pravda.com'], 'hidden_here')
        self.assertEqual(overview['total'], 7)
        dash = self.client.get('/api/overview?window=7d').json()['dashboards']
        self.assertEqual([d['count'] for d in dash], [5, 7])
        self.rule('news-pravda.com', set_id=self.a.id, enabled=False)
        self.assertIn('news-pravda.com', self.domains(self.a.id))

    def test_state_affiliated_toggle_per_dashboard_and_everywhere(self):
        self.rule('state_affiliated', set_id=self.b.id)
        self.assertEqual(self.domains(self.b.id), ['err.ee', 'err.ee', 'europesays.com', 'reuters.com'])
        self.assertIn('www.tass.com', self.domains(self.a.id))
        self.rule('state_affiliated', scope='everywhere')
        self.assertNotIn('www.tass.com', self.domains())
        self.assertTrue(self.client.get('/api/source-policy').json()['everywhere']['hide_state_affiliated'])

    def test_everywhere_block_stops_classification_and_unblock_requeues(self):
        pending = self.article('europesays.com', status='pending'); self.db.commit()
        self.rule('europesays.com', scope='everywhere')
        self.db.refresh(pending)
        self.assertEqual(pending.status, 'blocked')
        self.assertNotIn('europesays.com', self.domains(self.a.id))
        self.assertTrue(sp.blocked_everywhere(self.db, 'europesays.com'))
        self.assertTrue(sp.blocked_everywhere(self.db, 'www.europesays.com'))
        self.assertFalse(sp.blocked_everywhere(self.db, 'err.ee'))
        self.rule('europesays.com', scope='everywhere', enabled=False)
        self.db.refresh(pending)
        self.assertEqual(pending.status, 'pending')

    def test_ingestion_marks_blocked_sources_without_classifying(self):
        from types import SimpleNamespace
        from app.pipeline.ingest import _store_articles
        from app.models import IngestRun, SourceProfile
        from app.sources.base import RawArticle
        self.rule('state_affiliated', scope='everywhere')
        profile = SourceProfile(name='S', source='newscatcher', params={}); self.db.add(profile); self.db.flush()
        run = IngestRun(profile_id=profile.id, source='newscatcher', started_at=utcnow(), window_since=utcnow(), window_until=utcnow(),
                        config_hash='x', new_articles=0, duplicate_urls=0, duplicate_titles=0, excluded_articles=0, invalid_articles=0)
        self.db.add(run); self.db.flush()
        raws = [RawArticle(url='https://ria.ru/new', title='Kremlin story about something', published_at=utcnow(), source_domain='ria.ru'),
                RawArticle(url='https://err.ee/new', title='Estonian public broadcaster report', published_at=utcnow(), source_domain='err.ee')]
        _store_articles(self.db, profile, raws, run, utcnow()); self.db.commit()
        statuses = {a.source_domain: a.status for a in self.db.scalars(select(Article).where(Article.url.like('%/new')))}
        self.assertEqual(statuses, {'ria.ru': 'blocked', 'err.ee': 'pending'})

    def test_summaries_and_trends_exclude_hidden_sources(self):
        from app.pipeline.analytics import set_activity
        self.rule('news-pravda.com', set_id=self.a.id)
        self.assertEqual(set_activity(self.db, self.a.id, '7d')['count'], 5)
        self.assertEqual(set_activity(self.db, self.b.id, '7d')['count'], 7)

    def test_deleting_a_dashboard_removes_its_rules(self):
        self.rule('news-pravda.com', set_id=self.a.id)
        self.client.delete(f'/api/pir-sets/{self.a.id}')
        self.assertNotIn(str(self.a.id), self.client.get('/api/source-policy').json()['dashboards'])
