"""Two-step classification: triage, story copies and discounted batches (offline, mocked model)."""
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db
from app.main import app
from app.models import (Article, ArticlePir, ArticleStory, ArticleTriage, ClassifyBatchItem, Pir, PirSet,
                        SourceProfile)
from app.pipeline.classify import enrich_pending
from app.pipeline.ingest import story_id

NOW = datetime.now(timezone.utc)
CLASSIFIED = dict(relevant=True, event_type='maritime', region='northern_europe', countries=['EE'],
                  location=dict(name=None, lat=None, lon=None, precision='none'), summary='Port closed.',
                  pir_matches=[dict(pir_code='T-1', score=0.9, rationale='Port closure.')])


def settings(**overrides):
    base = dict(classify_batch_size=40, fetch_article_text=False, classify_concurrency=1, classify_model='claude-test-model',
                classify_effort='low', pir_match_threshold=0.5, triage_enabled=True, triage_batch_size=25,
                triage_max_per_tick=200, classify_batch_api=False, classify_batch_min_size=2)
    return SimpleNamespace(**{**base, **overrides})


class TriageTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://', poolclass=StaticPool, connect_args={'check_same_thread': False})
        event.listens_for(self.engine, 'connect')(lambda c, _: c.execute('PRAGMA foreign_keys=ON'))
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine, expire_on_commit=False)()
        ps = PirSet(name='Baltic', description='Security of Baltic ports')
        ps.pirs.append(Pir(code='T-1', title='Port disruption', question='Are Baltic ports disrupted?',
                           indicators='very long indicator list ' * 50, priority=1))
        self.db.add_all([ps, SourceProfile(name='s', source='newscatcher', params={})])
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def article(self, title, story=None, **kw):
        a = Article(url=f'https://example.test/{title}', title=title, title_hash=title, published_at=NOW,
                    ingested_at=kw.pop('ingested_at', NOW), status=kw.pop('status', 'pending'), **kw)
        self.db.add(a)
        self.db.flush()
        if story:
            self.db.add(ArticleStory(article_id=a.id, story_id=story))
        self.db.commit()
        return a

    def run_enrich(self, model_side_effect, st=None):
        model = MagicMock(side_effect=model_side_effect)
        with patch('app.pipeline.classify.get_settings', return_value=st or settings()), \
                patch('app.pipeline.classify.llm.call_json', model):
            done = enrich_pending(self.db)
        self.db.commit()
        return done, model

    def test_triage_drops_noise_and_only_keeps_get_full_classification(self):
        port, sport = self.article('Tallinn port closed'), self.article('Football results')

        def fake(**kw):
            if 'pre-screen' in kw['system']:
                self.assertNotIn('very long indicator list', kw['system'])  # compact catalogue only
                return {'items': [{'id': port.id, 'keep': True, 'urgent': True},
                                  {'id': sport.id, 'keep': False, 'urgent': False}]}
            self.assertIn('Tallinn port closed', kw['user'])
            return CLASSIFIED
        done, model = self.run_enrich(fake)
        self.assertEqual((done, model.call_count), (1, 2))  # one triage call for both, one full call
        self.assertEqual((port.status, sport.status), ('enriched', 'irrelevant'))
        self.assertTrue(sport.model.startswith('triage:'))
        self.assertTrue(self.db.get(ArticleTriage, port.id).urgent)

    def test_triage_failure_and_missing_answers_fail_open(self):
        a, b = self.article('Ambiguous one'), self.article('Ambiguous two')
        calls = []

        def fake(**kw):
            calls.append(kw['system'])
            if 'pre-screen' in kw['system']:
                raise RuntimeError('provider down')
            return CLASSIFIED
        self.run_enrich(fake)
        self.assertEqual((a.status, b.status), ('enriched', 'enriched'))
        self.assertEqual({t.decision for t in self.db.scalars(select(ArticleTriage))}, {'keep'})

    def test_truncated_triage_retries_in_halves_instead_of_keeping_everything(self):
        from app.pipeline.llm import LLMError
        arts = [self.article(f'Item {i}') for i in range(4)]
        triage_sizes = []

        def fake(**kw):
            if 'pre-screen' in kw['system']:
                ids = [a.id for a in arts if f'id="{a.id}"' in kw['user']]
                triage_sizes.append(len(ids))
                if len(ids) > 2:
                    raise LLMError('response hit max_tokens')
                return {'items': [{'id': i, 'keep': False, 'urgent': False} for i in ids]}
            return CLASSIFIED
        self.run_enrich(fake)
        self.assertEqual(triage_sizes, [4, 2, 2])
        self.assertEqual({a.status for a in arts}, {'irrelevant'})
        self.assertEqual({t.decision for t in self.db.scalars(select(ArticleTriage))}, {'drop'})

    def test_single_truncated_item_fails_open_without_endless_retry(self):
        from app.pipeline.llm import LLMError
        a = self.article('Lonely item')
        triage_calls = []

        def fake(**kw):
            if 'pre-screen' in kw['system']:
                triage_calls.append(1)
                raise LLMError('response hit max_tokens')
            return CLASSIFIED
        self.run_enrich(fake)
        self.assertEqual(len(triage_calls), 1)
        self.assertEqual(a.status, 'enriched')

    def test_token_budget_has_headroom_and_respects_cap(self):
        from app.pipeline.triage import token_budget
        self.assertGreaterEqual(token_budget(25, 4000), 3 * 20 * 25)  # ~20 tokens per answered item
        self.assertEqual(token_budget(25, 1000), 1000)

    def test_story_copies_reuse_classification_without_a_model_call(self):
        first = self.article('Port closed (wire)', story='s-1')
        self.run_enrich(lambda **kw: {'items': [{'id': first.id, 'keep': True, 'urgent': False}]}
                        if 'pre-screen' in kw['system'] else CLASSIFIED)
        reprint = self.article('Port closed (reprint)', story='s-1')
        done, model = self.run_enrich(lambda **kw: self.fail('no model call expected'))
        self.assertEqual((done, model.call_count, reprint.status), (1, 0, 'enriched'))
        self.assertEqual(reprint.model, f'story:A{first.id}')
        match = self.db.scalar(select(ArticlePir).where(ArticlePir.article_id == reprint.id))
        self.assertIn(f'Same story as [A{first.id}]', match.rationale)

    def test_triage_disabled_classifies_everything_directly(self):
        a = self.article('Port closed')
        done, model = self.run_enrich(lambda **kw: CLASSIFIED, settings(triage_enabled=False))
        self.assertEqual((done, model.call_count, a.status), (1, 1, 'enriched'))
        self.assertIsNone(self.db.get(ArticleTriage, a.id))

    def test_batches_submit_non_urgent_and_apply_results_later(self):
        urgent, calm1, calm2 = self.article('Port attack'), self.article('Port works'), self.article('Port fees')
        keep = {'items': [{'id': urgent.id, 'keep': True, 'urgent': True},
                          {'id': calm1.id, 'keep': True, 'urgent': False}, {'id': calm2.id, 'keep': True, 'urgent': False}]}
        client = MagicMock()
        client.messages.batches.create.return_value = SimpleNamespace(id='batch-1')
        with patch('app.pipeline.batches.llm.client', return_value=client):
            done, model = self.run_enrich(lambda **kw: keep if 'pre-screen' in kw['system'] else CLASSIFIED,
                                          settings(classify_batch_api=True))
            self.assertEqual(urgent.status, 'enriched')  # fast lane
            self.assertEqual((calm1.status, calm2.status), ('pending', 'pending'))
            sent = client.messages.batches.create.call_args.kwargs['requests']
            self.assertEqual({r['custom_id'] for r in sent}, {f'a{calm1.id}', f'a{calm2.id}'})
            # Not finished yet: nothing changes, nothing is re-sent.
            client.messages.batches.retrieve.return_value = SimpleNamespace(processing_status='in_progress')
            self.run_enrich(lambda **kw: self.fail('no model call expected'), settings(classify_batch_api=True))
            self.assertEqual(client.messages.batches.create.call_count, 1)
            # Ended: one success, one expired (released for a normal retry).
            import json
            ok = SimpleNamespace(custom_id=f'a{calm1.id}', result=SimpleNamespace(type='succeeded', message=SimpleNamespace(
                stop_reason='end_turn', content=[SimpleNamespace(type='text', text=json.dumps(CLASSIFIED))])))
            gone = SimpleNamespace(custom_id=f'a{calm2.id}', result=SimpleNamespace(type='expired'))
            client.messages.batches.retrieve.return_value = SimpleNamespace(processing_status='ended')
            client.messages.batches.results.return_value = [ok, gone]
            self.run_enrich(lambda **kw: self.fail('no model call expected'), settings(classify_batch_api=True, classify_batch_min_size=5))
        self.assertEqual((calm1.status, calm2.status), ('enriched', 'pending'), calm1.error)
        self.assertIsNone(self.db.scalar(select(ClassifyBatchItem)))

    def test_reclassify_clears_triage_so_articles_are_screened_again(self):
        a = self.article('Old drop', status='irrelevant')
        self.db.add(ArticleTriage(article_id=a.id, decision='drop'))
        self.db.commit()
        app.dependency_overrides[get_db] = lambda: self.db
        try:
            client = TestClient(app)
            self.assertEqual(client.post("/api/admin/reclassify", json={"days": 7}).json()["queued"], 1)
        finally:
            app.dependency_overrides.clear()
        self.assertIsNone(self.db.get(ArticleTriage, a.id))

    def test_story_id_parsing(self):
        self.assertEqual(story_id({'id': 'abc'}), 'abc')
        self.assertEqual(story_id(42), '42')
        for bad in (None, {}, {'id': ''}, True, ['x']):
            self.assertIsNone(story_id(bad))


if __name__ == '__main__':
    unittest.main()
