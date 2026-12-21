import unittest
from datetime import datetime, timezone

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db
from app.main import app
from app.models import Article, ArticlePir, ArticleProfile, Pir, PirSet, SourceProfile
from app.noise import add_provider_exclusions

NOW = datetime.now(timezone.utc)


class NoiseSourceTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://', poolclass=StaticPool, connect_args={'check_same_thread': False})
        event.listens_for(self.engine, 'connect')(lambda c, _: c.execute('PRAGMA foreign_keys=ON'))
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine, expire_on_commit=False)()
        self.profile = SourceProfile(name='Wide', source='newscatcher', params={'keywords': ['port'], 'endpoint': 'articles'})
        ps = PirSet(name='Set')
        self.pir = Pir(code='N-1', title='t', question='q')
        ps.pirs.append(self.pir)
        self.db.add_all([self.profile, ps])
        self.db.commit()
        app.dependency_overrides[get_db] = lambda: self.db
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()
        self.db.close()
        self.engine.dispose()

    def add(self, domain, n, status='irrelevant', match=False):
        for i in range(n):
            a = Article(url=f'https://{domain}/{i}-{status}', title=f'{domain} {i}', title_hash=f'{domain}{i}{status}',
                        published_at=NOW, ingested_at=NOW, status=status, source_domain=domain)
            self.db.add(a)
            self.db.flush()
            self.db.add(ArticleProfile(article_id=a.id, profile_id=self.profile.id))
            if match:
                self.db.add(ArticlePir(article_id=a.id, pir_id=self.pir.id, score=0.8, rationale='r'))
        self.db.commit()

    def test_only_always_rejected_outlets_with_enough_volume_are_suggested(self):
        self.add('sport.test', 20)
        self.add('small.test', 3)
        self.add('mixed.test', 15)
        self.add('mixed.test', 5, status='enriched')
        self.add('rare-hit.test', 30)
        self.add('rare-hit.test', 1, status='enriched', match=True)
        sources = self.client.get(f'/api/profiles/{self.profile.id}/noise-sources').json()['sources']
        self.assertEqual([s['domain'] for s in sources], ['sport.test'])

    def test_exclude_sources_merges_into_native_filter_and_validates(self):
        r = self.client.post(f'/api/profiles/{self.profile.id}/exclude-sources', json={'domains': ['Sport.test', 'b.test']})
        self.assertEqual(r.status_code, 200, r.text)
        self.db.refresh(self.profile)
        self.assertEqual(self.profile.params['native_filters']['not_sources'], ['sport.test', 'b.test'])
        self.client.post(f'/api/profiles/{self.profile.id}/exclude-sources', json={'domains': ['b.test', 'c.test']})
        self.db.refresh(self.profile)
        self.assertEqual(self.profile.params['native_filters']['not_sources'], ['sport.test', 'b.test', 'c.test'])

    def test_limit_of_100_exclusions(self):
        with self.assertRaises(ValueError):
            add_provider_exclusions({'native_filters': {'not_sources': [f'{i}.test' for i in range(100)]}}, ['x.test'])


if __name__ == '__main__':
    unittest.main()
