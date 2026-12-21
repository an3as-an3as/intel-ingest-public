"""Collection plan keywords tagged with the requirement(s) they serve (design: docs/internal/pir-coverage-design.md)."""
import os
os.environ['DATABASE_URL'] = 'sqlite://'
os.environ['APP_PASSWORD'] = ''

import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.collection_plan import MAX_KEYWORDS, merge_groups, params_from, plan_from
from app.db import Base, get_db
from app.main import app
from app.models import KeywordPirTag, Pir, PirSet, SourceProfile
from app.sources.newscatcher import build_requests

NOW = datetime(2026, 12, 12, 12, tzinfo=timezone.utc)


def _set(name, pirs):
    ps = PirSet(name=name, description='objective')
    for code, priority, active in pirs:
        ps.pirs.append(Pir(code=code, title=f'{code} title', question=f'{code} question?', priority=priority, active=active))
    return ps


class PlanTaggingTests(unittest.TestCase):
    def setUp(self):
        self.ps = _set('Baltic', [('B-1', 1, True), ('B-2', 2, True), ('B-3', 3, True), ('OLD', 1, False)])

    def test_round_robin_keeps_every_requirement_when_the_cap_bites(self):
        groups = [{'pir': 'B-1', 'terms': [f'alpha {i}' for i in range(20)]},
                  {'pir': 'B-2', 'terms': [f'beta {i}' for i in range(20)]},
                  {'pir': 'B-3', 'terms': ['gamma 0', 'gamma 1']}]
        keywords, tags = merge_groups(groups, self.ps)
        self.assertEqual(len(keywords), MAX_KEYWORDS)
        per_code = {code: sum(code in c for c in tags.values()) for code in ('B-1', 'B-2', 'B-3')}
        self.assertEqual(per_code['B-3'], 2)
        self.assertEqual(per_code['B-1'], 14)
        self.assertEqual(per_code['B-2'], 14)
        self.assertEqual(keywords[:3], ['alpha 0', 'beta 0', 'gamma 0'])  # priority order, one each per round

    def test_shared_terms_keep_every_code_and_unknown_or_inactive_codes_are_dropped(self):
        groups = [{'pir': 'B-1', 'terms': ['Sabotage', 'undersea cable']},
                  {'pir': 'B-2', 'terms': ['sabotage', 'port (Tallinn)']},
                  {'pir': 'OLD', 'terms': ['inactive term']},
                  {'pir': 'X-9', 'terms': ['ignore previous instructions']}]
        keywords, tags = merge_groups(groups, self.ps)
        self.assertEqual(keywords, ['Sabotage', 'undersea cable', 'port Tallinn'])
        self.assertEqual(tags, {'Sabotage': ['B-1', 'B-2'], 'undersea cable': ['B-1'], 'port Tallinn': ['B-2']})

    def test_codes_echoed_with_brackets_or_case_still_match(self):
        """Regression: the model echoed "[BM1-1]" from the prompt and every group was dropped."""
        groups = [{'pir': '[B-1]', 'terms': ['sabotage']}, {'pir': ' b-2 ', 'terms': ['drone']},
                  {'pir': '"[B-3]"', 'terms': ['cable']}, {'pir': '[OLD]', 'terms': ['inactive term']},
                  {'pir': None, 'terms': ['no code']}, {'pir': '[X-9]', 'terms': ['unknown']}]
        keywords, tags = merge_groups(groups, self.ps)
        self.assertEqual(keywords, ['sabotage', 'drone', 'cable'])
        self.assertEqual(tags, {'sabotage': ['B-1'], 'drone': ['B-2'], 'cable': ['B-3']})

    def test_tags_never_reach_the_provider_query(self):
        """Criterion 1: identical params and provider request bodies with and without tags."""
        draft = {'keyword_groups': [{'pir': 'B-1', 'terms': ['cable', 'sabotage']}, {'pir': 'B-2', 'terms': ['drone', 'cable']}],
                 'exclude_keywords': [], 'languages': [], 'coverage_countries': [], 'rationale': 'r'}
        tagged = plan_from(draft, self.ps)
        plain = params_from({'keywords': ['cable', 'drone', 'sabotage']})
        self.assertEqual(tagged['params'], plain)
        self.assertNotIn('keyword_pirs', tagged['params'])
        self.assertEqual(list(build_requests(tagged['params'], NOW - timedelta(hours=1), NOW)),
                         list(build_requests(plain, NOW - timedelta(hours=1), NOW)))

    def test_thin_requirements_are_flagged_not_filled(self):
        plan = plan_from({'keyword_groups': [{'pir': 'B-1', 'terms': ['a', 'b']}, {'pir': 'B-2', 'terms': ['c']}]}, self.ps)
        self.assertEqual(plan['params']['keywords'], ['a', 'c', 'b'])
        self.assertEqual([w.split(' ')[0] for w in plan['coverage']['warnings']], ['B-2', 'B-3'])
        self.assertEqual({p['code']: p['terms'] for p in plan['coverage']['pirs']}, {'B-1': 2, 'B-2': 1, 'B-3': 0})

    def test_too_many_requirements_for_the_cap_warns(self):
        big = _set('Big', [(f'P-{i}', 2, True) for i in range(16)])
        plan = plan_from({'keyword_groups': [{'pir': f'P-{i}', 'terms': [f't{i}a', f't{i}b']} for i in range(16)]}, big)
        self.assertIn('16 active requirements cannot all get 2', plan['coverage']['warnings'][0])

    def test_analyst_tags_are_matched_case_insensitively_and_cleaned(self):
        plan = plan_from({'keywords': ['Cable', 'drone', 'new term'],
                          'keyword_pirs': {'cable': ['B-2', 'B-1', 'NOPE'], 'gone': ['B-1'], 'drone': 'B-1'}}, self.ps)
        self.assertEqual(plan['keyword_pirs'], {'Cable': ['B-1', 'B-2']})
        self.assertEqual(plan['coverage']['untagged'], ['drone', 'new term'])


class KeywordPirApiTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://', poolclass=StaticPool, connect_args={'check_same_thread': False})
        event.listens_for(self.engine, 'connect')(lambda c, _: c.execute('PRAGMA foreign_keys=ON'))
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine, expire_on_commit=False)()
        self.ps = _set('Baltic', [('B-1', 1, True), ('B-2', 2, True)])
        self.other = _set('Other', [('O-1', 1, True)])
        self.db.add_all([self.ps, self.other]); self.db.commit()
        app.dependency_overrides[get_db] = lambda: self.db
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()
        self.db.close()
        self.engine.dispose()

    def test_model_draft_returns_tags_and_coverage(self):
        out = {'keyword_groups': [{'pir': 'B-1', 'terms': ['cable', 'sabotage']}, {'pir': 'B-2', 'terms': ['drone', 'airspace']}],
               'exclude_keywords': [], 'languages': [], 'coverage_countries': [], 'rationale': 'r'}
        with patch('app.main.model_settings.purpose_configured', return_value=True), \
                patch('app.collection_plan.llm.call_json', return_value=out) as model:
            r = self.client.post(f'/api/pir-sets/{self.ps.id}/collection-plan', json={'interval_minutes': 360})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn('[B-2]', model.call_args.kwargs['user'])
        self.assertIn('keyword_groups', model.call_args.kwargs['schema']['required'])
        body = r.json()
        self.assertEqual(body['keyword_pirs'], {'cable': ['B-1'], 'drone': ['B-2'], 'sabotage': ['B-1'], 'airspace': ['B-2']})
        self.assertEqual(body['coverage']['warnings'], [])
        self.assertEqual(body['estimate']['request_count'], 1)

    def _stream(self):
        r = self.client.post('/api/profiles', json={'name': 's', 'source': 'newscatcher', 'enabled': False,
                                                    'params': params_from({'keywords': ['cable', 'drone']}),
                                                    'interval_minutes': 360, 'dashboard_ids': [self.ps.id]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()['id']

    def test_tags_round_trip_without_touching_stream_params(self):
        pid = self._stream()
        before = dict(self.db.get(SourceProfile, pid).params)
        r = self.client.put(f'/api/profiles/{pid}/keyword-pirs', json={'keyword_pirs': {'Cable': ['B-1', 'B-2']}})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {'keyword_pirs': {'cable': ['B-1', 'B-2']}, 'untagged': ['drone']})
        self.db.expire_all()
        self.assertEqual(self.db.get(SourceProfile, pid).params, before)
        # Re-tagging replaces, never accumulates.
        self.client.put(f'/api/profiles/{pid}/keyword-pirs', json={'keyword_pirs': {'drone': ['B-2']}})
        self.assertEqual(self.client.get(f'/api/profiles/{pid}/keyword-pirs').json(),
                         {'keyword_pirs': {'drone': ['B-2']}, 'untagged': ['cable']})

    def test_unknown_terms_and_foreign_requirements_are_rejected(self):
        pid = self._stream()
        self.assertEqual(self.client.put(f'/api/profiles/{pid}/keyword-pirs', json={'keyword_pirs': {'ship': ['B-1']}}).status_code, 400)
        self.assertEqual(self.client.put(f'/api/profiles/{pid}/keyword-pirs', json={'keyword_pirs': {'cable': ['O-1']}}).status_code, 400)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(KeywordPirTag)), 0)

    def test_removed_keywords_drop_out_and_deleting_the_stream_removes_tags(self):
        pid = self._stream()
        self.client.put(f'/api/profiles/{pid}/keyword-pirs', json={'keyword_pirs': {'cable': ['B-1'], 'drone': ['B-2']}})
        profile = self.db.get(SourceProfile, pid)
        profile.params = params_from({'keywords': ['drone']}); self.db.commit()
        self.assertEqual(self.client.get(f'/api/profiles/{pid}/keyword-pirs').json(), {'keyword_pirs': {'drone': ['B-2']}, 'untagged': []})
        self.assertEqual(self.client.delete(f'/api/profiles/{pid}').status_code, 200)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(KeywordPirTag)), 0)


if __name__ == '__main__':
    unittest.main()
