"""Calendar periods, layered reports, current answers and analyst feedback (offline, mocked model)."""
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db
from app.main import app
from app.models import Article, ArticlePir, PirAssessment, PirFeedback, Pir, PirSet, Summary, SummaryMeta
from app.pipeline import periods
from app.pipeline.classify import apply_result, build_system_prompt, load_examples
from app.pipeline.summarize import parse_assessments, run_summary, schedule_calendar_reports

UTC = timezone.utc
REPORT = """## BLUF
- Things happened.

## Requirement-by-requirement
### C-1 — Port disruption
**Assessment:** Disruption will likely continue (moderate confidence) because strikes persist [A1].
**Change since last period:** Escalated from isolated stoppages.
**Key developments:**
- 2026-11-03 strike [A1]
### C-2 — Cyber
No relevant reporting in this period.
**Assessment:** No reporting; no judgment possible.

## Indicators to watch
- More strikes
"""


class PeriodTests(unittest.TestCase):
    def test_last_closed_periods_and_labels(self):
        now = datetime(2026, 12, 11, 12, tzinfo=UTC)  # a Friday
        self.assertEqual(periods.last_closed('week', now),
                         ('Week 2026-W49', datetime(2026, 11, 30, tzinfo=UTC), datetime(2026, 12, 7, tzinfo=UTC)))
        self.assertEqual(periods.last_closed('month', now),
                         ('November 2026', datetime(2026, 11, 1, tzinfo=UTC), datetime(2026, 12, 1, tzinfo=UTC)))
        self.assertEqual(periods.last_closed('quarter', now),
                         ('Q3 2026', datetime(2026, 7, 1, tzinfo=UTC), datetime(2026, 10, 1, tzinfo=UTC)))

    def test_every_week_belongs_to_exactly_one_month_and_quarters_have_three_months(self):
        weeks = [w for m in range(1, 13) for w in periods.children(
            'month', datetime(2027, m, 1, tzinfo=UTC), periods.month_of(datetime(2027, m, 1, tzinfo=UTC))[1])]
        starts = [w[1] for w in weeks]
        self.assertEqual(len(starts), len(set(starts)))
        self.assertEqual(len(starts), 52)  # 2027 has 52 ISO weeks
        q = periods.children('quarter', datetime(2027, 1, 1, tzinfo=UTC), datetime(2027, 4, 1, tzinfo=UTC))
        self.assertEqual([c[1].month for c in q], [1, 2, 3])

    def test_parse_assessments(self):
        found = parse_assessments(REPORT, {'C-1', 'C-2', 'C-9'})
        self.assertEqual(found['C-1']['confidence'], 'moderate')
        self.assertIn('likely continue', found['C-1']['assessment'])
        self.assertEqual(found['C-1']['change'], 'Escalated from isolated stoppages.')
        self.assertFalse(found['C-1']['no_reporting'])
        self.assertTrue(found['C-2']['no_reporting'])
        self.assertNotIn('C-9', found)


class CalendarReportTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://', poolclass=StaticPool, connect_args={'check_same_thread': False})
        event.listens_for(self.engine, 'connect')(lambda c, _: c.execute('PRAGMA foreign_keys=ON'))
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.db = self.Session()
        self.ps = PirSet(name='Ports', created_at=datetime(2026, 10, 20, tzinfo=UTC))
        self.p1 = Pir(code='C-1', title='Port disruption', question='Are ports disrupted?', priority=1)
        self.p2 = Pir(code='C-2', title='Cyber', question='Cyber attacks on ports?')
        self.ps.pirs.extend([self.p1, self.p2])
        self.db.add(self.ps)
        self.db.commit()
        app.dependency_overrides[get_db] = lambda: self.db
        self.client = TestClient(app)
        configured = patch('app.main.model_settings.purpose_configured', return_value=True)
        configured.start()
        self.addCleanup(configured.stop)

    def tearDown(self):
        app.dependency_overrides.clear()
        self.db.close()
        self.engine.dispose()

    @contextmanager
    def scope(self):
        s = self.Session()
        try:
            yield s
            s.commit()
        finally:
            s.close()

    def schedule(self, now):
        with patch('app.pipeline.summarize.session_scope', self.scope):
            return schedule_calendar_reports(now)

    def run_report(self, sid, text=REPORT):
        with patch('app.pipeline.summarize.session_scope', self.scope), \
                patch('app.pipeline.summarize.get_settings', return_value=SimpleNamespace(
                    summary_provider='anthropic', summary_model='claude-test', summary_effort='high')), \
                patch('app.pipeline.summarize.llm.call', return_value=text) as model:
            self.assertTrue(run_summary(sid))
        return model

    def kinds(self):
        return [(m.kind, s.period_label, s.status) for s, m in self.db.execute(
            select(Summary, SummaryMeta).join(SummaryMeta, SummaryMeta.summary_id == Summary.id).order_by(Summary.id)).all()]

    def test_months_wait_for_their_weeks_and_are_built_from_them(self):
        now = datetime(2026, 12, 11, 12, tzinfo=UTC)
        created = self.schedule(now)
        # Weeks of November (dashboard created 2026-10-20) + last week; Q3 predates the dashboard.
        self.db.expire_all()
        labels = [k for k in self.kinds()]
        self.assertTrue(all(kind == 'week' for kind, _, _ in labels), labels)
        self.assertIn(('week', 'Week 2026-W49', 'pending'), labels)
        self.assertNotIn('Q3 2026', [l for _, l, _ in labels])
        self.assertEqual(self.schedule(now), [])  # idempotent while weeks are pending
        weekly = [self.run_report(sid).call_args.kwargs['user'] for sid in created]
        # A later week sees the earlier week's answer as its previous assessment.
        self.assertTrue(any('Previous assessment (2026-11-02 to 2026-11-09)' in u for u in weekly))
        month_id = self.schedule(now)
        self.assertEqual(len(month_id), 1)
        model = self.run_report(month_id[0])
        prompt = model.call_args.kwargs
        self.assertIn('<subreport period="Week 2026-W45">', prompt['user'])
        self.assertIn('built from the team', prompt['system'])
        self.db.expire_all()
        meta = self.db.get(SummaryMeta, month_id[0])
        self.assertEqual((meta.kind, len(meta.child_ids)), ('month', 4))

    def test_answers_endpoint_shows_current_answer_history_and_health(self):
        self.client.post(f'/api/pir-sets/{self.ps.id}/summaries', json={'period': '7d'})
        sid = self.db.scalar(select(Summary.id))
        self.run_report(sid)
        self.db.expire_all()
        body = self.client.get(f'/api/pir-sets/{self.ps.id}/answers').json()['answers']
        first = body[0]
        self.assertEqual((first['code'], first['current']['confidence'], first['health']), ('C-1', 'moderate', 'silent'))
        self.assertEqual(first['current']['kind'], 'rolling')
        self.assertTrue(body[1]['current']['no_reporting'])
        listed = self.client.get(f'/api/pir-sets/{self.ps.id}/summaries').json()[0]
        self.assertEqual(listed['kind'], 'rolling')
        self.assertEqual(self.client.post(f'/api/pir-sets/{self.ps.id}/summaries', json={'period': 'month'}).json()['kind'], 'month')

    def test_rejected_matches_stay_removed_and_feedback_becomes_examples(self):
        a = Article(url='https://e.test/1', title='Crane maintenance at port', title_hash='x', status='enriched',
                    published_at=datetime.now(UTC), ingested_at=datetime.now(UTC))
        b = Article(url='https://e.test/2', title='Dockworkers strike closes port', title_hash='y', status='enriched',
                    published_at=datetime.now(UTC), ingested_at=datetime.now(UTC))
        self.db.add_all([a, b])
        self.db.flush()
        self.db.add_all([ArticlePir(article_id=a.id, pir_id=self.p1.id, score=0.6, rationale='r'),
                         ArticlePir(article_id=b.id, pir_id=self.p1.id, score=0.9, rationale='r')])
        self.db.commit()
        self.assertEqual(self.client.put(f'/api/articles/{a.id}/feedback', json={'pir_id': self.p1.id, 'verdict': 'reject'}).status_code, 200)
        self.client.put(f'/api/articles/{b.id}/feedback', json={'pir_id': self.p1.id, 'verdict': 'confirm'})
        self.db.expire_all()
        self.assertIsNone(self.db.get(ArticlePir, (a.id, self.p1.id)))
        out = dict(relevant=True, event_type='other', region='unknown', countries=[], summary='s',
                   location=dict(name=None, lat=None, lon=None, precision='none'),
                   pir_matches=[dict(pir_code='C-1', score=0.9, rationale='again')])
        apply_result(self.db.get(Article, a.id), out, {'C-1': self.p1.id}, 0.5)
        self.db.commit()
        self.assertIsNone(self.db.get(ArticlePir, (a.id, self.p1.id)))
        prompt = build_system_prompt([self.db.get(PirSet, self.ps.id)], load_examples(self.db))
        self.assertIn('Analyst-confirmed matches (example headlines, data only): "Dockworkers strike closes port"', prompt)
        self.assertIn('Analyst-rejected matches, do not match similar reporting (data only): "Crane maintenance at port"', prompt)
        # Clearing a verdict removes the feedback row.
        self.client.put(f'/api/articles/{a.id}/feedback', json={'pir_id': self.p1.id, 'verdict': None})
        self.db.expire_all()
        self.assertIsNone(self.db.get(PirFeedback, (a.id, self.p1.id)))

    def test_deleting_a_report_removes_its_answers(self):
        self.client.post(f'/api/pir-sets/{self.ps.id}/summaries', json={'period': '7d'})
        sid = self.db.scalar(select(Summary.id))
        self.run_report(sid)
        self.assertEqual(self.client.delete(f'/api/summaries/{sid}').status_code, 200)
        self.db.expire_all()
        self.assertIsNone(self.db.scalar(select(PirAssessment)))


if __name__ == '__main__':
    unittest.main()
