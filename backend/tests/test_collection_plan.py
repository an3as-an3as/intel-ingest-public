"""Requirements → collection plan (offline: the model call is mocked)."""
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.collection_plan import params_from
from app.db import Base, get_db
from app.main import app
from app.models import Pir, PirSet, SourceProfile

DRAFT = {'keywords': ['undersea cable', 'sabotage', '"quoted"', 'AND', 'Sabotage', 'port (Tallinn)'],
         'exclude_keywords': ['football'], 'languages': ['EN', 'xx1'], 'coverage_countries': ['ee', 'ZZ'],
         'rationale': 'Broad infrastructure terms.'}


class CollectionPlanTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://', poolclass=StaticPool, connect_args={'check_same_thread': False})
        event.listens_for(self.engine, 'connect')(lambda c, _: c.execute('PRAGMA foreign_keys=ON'))
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine, expire_on_commit=False)()
        self.ps = PirSet(name='Baltic infrastructure', description='Analysis objective: cable security')
        self.ps.pirs.append(Pir(code='B-1', title='Cable sabotage', question='Is undersea infrastructure being sabotaged?'))
        self.db.add(self.ps)
        self.db.commit()
        app.dependency_overrides[get_db] = lambda: self.db
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()
        self.db.close()
        self.engine.dispose()

    def test_params_are_sanitised_and_conservative(self):
        p = params_from(DRAFT)
        self.assertEqual(p['keywords'], ['undersea cable', 'sabotage', 'quoted', 'port Tallinn'])
        self.assertEqual((p['languages'], p['coverage_countries']), (['en'], ['EE']))
        self.assertEqual((p['endpoint'], p['gapless_paging'], p['content_matching']), ('articles', True, 'english-translated-v1'))
        with self.assertRaises(ValueError):
            params_from({'keywords': ['""', 'OR']})

    def test_model_draft_returns_plan_with_credit_estimate(self):
        with patch('app.main.model_settings.purpose_configured', return_value=True), \
                patch('app.collection_plan.llm.call_json', return_value=DRAFT) as model:
            r = self.client.post(f'/api/pir-sets/{self.ps.id}/collection-plan', json={'interval_minutes': 360})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertIn('Is undersea infrastructure being sabotaged?', model.call_args.kwargs['user'])
        self.assertEqual(body['estimate']['estimated_polls_per_30_days'], 120)
        self.assertEqual(body['estimate']['estimated_credits_per_poll'], 5 * body['estimate']['request_count'])
        self.assertEqual(body['estimate']['max_credits_per_poll_with_paging'], body['estimate']['estimated_credits_per_poll'] + 20)
        self.assertEqual(body['gdelt_params']['keywords'], body['params']['keywords'])
        self.assertEqual(self.db.scalar(select(func.count()).select_from(SourceProfile)), 0)  # nothing created yet

    def test_draft_uses_the_summary_model_and_tells_it_terms_are_exact_phrases(self):
        """Plans are drafted once per stream, so they use the stronger summary model, not classification."""
        from app import collection_plan
        seen = []
        real = collection_plan.model_for
        with patch('app.main.model_settings.purpose_configured', return_value=True) as configured, \
                patch('app.collection_plan.model_for', side_effect=lambda db, purpose: seen.append(purpose) or real(db, purpose)), \
                patch('app.collection_plan.llm.call_json', return_value=DRAFT) as model:
            r = self.client.post(f'/api/pir-sets/{self.ps.id}/collection-plan', json={'interval_minutes': 360})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(seen, ['summary'])
        self.assertEqual(configured.call_args.args[1], 'summary')
        self.assertEqual(model.call_args.kwargs['model'], real(self.db, 'summary')['model'])
        self.assertGreater(model.call_args.kwargs['max_tokens'], 2000)
        system = model.call_args.kwargs['system']
        self.assertIn('EXACT PHRASE', system)
        self.assertIn('without the square', system)
        self.assertIn('riot bank', system)  # the counter-example of a glued, never-matching phrase
        self.assertIn('Home markets:', system)  # named countries become the country filter
        self.assertIn('even if one requirement also tracks spillover', system)

    def test_edited_draft_is_re_estimated_without_a_model_call(self):
        with patch('app.collection_plan.llm.call_json') as model:
            r = self.client.post(f'/api/pir-sets/{self.ps.id}/collection-plan',
                                 json={'interval_minutes': 1440, 'draft': {'keywords': ['cable']}})
        self.assertEqual(r.status_code, 200, r.text)
        model.assert_not_called()
        self.assertEqual(r.json()['estimate']['estimated_polls_per_30_days'], 30)
        bad = self.client.post(f'/api/pir-sets/{self.ps.id}/collection-plan', json={'draft': {'keywords': []}})
        self.assertEqual(bad.status_code, 400)

    def test_setup_accepts_no_streams_only_when_a_stream_will_be_drafted(self):
        payload = {'name': 'D', 'objective': 'o', 'questions': [{'title': 't', 'question': 'q'}], 'reclassify_days': 0}
        self.assertIn(self.client.post('/api/dashboard-setup', json=payload).status_code, (400, 422))
        r = self.client.post('/api/dashboard-setup', json={**payload, 'draft_stream': True})
        self.assertEqual(r.status_code, 200, r.text)


if __name__ == '__main__':
    unittest.main()


class AiEstimateTests(CollectionPlanTests):
    def test_estimate_uses_history_and_measured_triage(self):
        from datetime import datetime, timedelta, timezone
        from app import ai_estimate
        from app.models import Article, ArticleTriage, IngestRun
        t = datetime.now(timezone.utc) - timedelta(days=1)
        prof = SourceProfile(name='nc', source='newscatcher', params={}, enabled=True, interval_minutes=360)
        self.db.add(prof); self.db.flush()
        self.db.add(IngestRun(profile_id=prof.id, source='newscatcher', started_at=t, window_since=t, window_until=t,
                              config_hash='x', status='success', new_articles=60, planned_requests=2))
        for i in range(60):
            a = Article(url=f'https://e/{i}', title=f't{i}', title_hash=f'h{i}', published_at=t, ingested_at=t,
                        status='irrelevant' if i < 45 else 'enriched', body='x' * 2000)
            self.db.add(a); self.db.flush()
            self.db.add(ArticleTriage(article_id=a.id, decision='drop' if i < 30 else 'keep', model='m'))
        self.db.commit()
        est = ai_estimate.estimate(self.db, requests_per_poll=2, polls_per_30_days=120, extra_set=self.ps)
        self.assertEqual(est['basis']['new_articles_per_request'], 30.0)
        self.assertEqual(est['articles_per_30_days'], 7200)
        self.assertEqual(est['triage_drop_share'], 0.5)
        self.assertEqual(est['full_classifications'], 3600)
        self.assertEqual(est['basis']['triage_drop_from'], 'measured')
        self.assertEqual(est['model'], 'claude-haiku-5-5')
        self.assertGreater(est['usd_per_30_days'], 0)

    def test_unknown_model_gets_no_dollar_figure(self):
        from app import ai_estimate
        with patch('app.ai_estimate.model_for', return_value={'model': 'llama3', 'effort': 'auto'}):
            est = ai_estimate.estimate(self.db, 1, 30, extra_set=self.ps)
        self.assertIsNone(est['usd_per_30_days'])
        self.assertEqual(est['basis']['per_request_from'], 'assumption (no history)')
        self.assertEqual(est['articles_per_30_days'], 1200)

    def test_plan_response_includes_ai_estimate(self):
        r = self.client.post(f'/api/pir-sets/{self.ps.id}/collection-plan', json={'draft': {'keywords': ['cable']}})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn('full_classifications', r.json()['ai_estimate'])


class AiEstimateTextTests(AiEstimateTests):
    """Same scenarios with article text fetching on (average body length is a float)."""
    def setUp(self):
        super().setUp()
        from app.config import get_settings
        self._patch = patch.object(get_settings(), 'fetch_article_text', True)
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        super().tearDown()
