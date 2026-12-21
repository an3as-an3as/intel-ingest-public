"""Gap-free /articles paging, resume watermark and adaptive polling (all offline, mocked provider)."""
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import IngestRun, SourceProfile
from app.pipeline.ingest import run_profile
from app.sources.newscatcher import NewsCatcherSource, build_request, page_budget
from app.truncation_report import summarize

NOW = datetime(2026, 1, 10, 12, tzinfo=timezone.utc)
SETTINGS = SimpleNamespace(newscatcher_api='news', newscatcher_api_key='fixture-only-secret', newscatcher_effort='low')


def rows(start, n, minutes_apart=1):
    return [{'url': f'https://example.test/{start + i}', 'title': f'Harbour closure report number {start + i}',
             'published_at': (NOW - timedelta(hours=6) + timedelta(minutes=(start + i) * minutes_apart)).isoformat()}
            for i in range(n)]


def page(items, total):
    return SimpleNamespace(status_code=200, headers={}, json=lambda: {'results': items, 'total_hits': total})


class AdaptivePagingTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://', poolclass=StaticPool, connect_args={'check_same_thread': False})
        event.listens_for(self.engine, 'connect')(lambda c, _: c.execute('PRAGMA foreign_keys=ON'))
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine, expire_on_commit=False)()
        self.profile = SourceProfile(name='Paging', source='newscatcher', enabled=True, interval_minutes=240,
                                     params={'keywords': ['harbour'], 'endpoint': 'articles', 'max_records': 2,
                                             'max_extra_pages_per_poll': 2, 'gapless_paging': True})
        self.db.add(self.profile)
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def poll(self, responses, at=NOW):
        source = NewsCatcherSource()
        with patch('app.pipeline.ingest.SOURCES', {'newscatcher': source}), \
                patch('app.sources.newscatcher.get_settings', return_value=SETTINGS), \
                patch.object(source, '_plan', return_value={}), \
                patch('app.sources.newscatcher._throttle'), \
                patch('app.sources.newscatcher.requests.post', side_effect=responses) as post, \
                patch('app.pipeline.ingest.datetime', wraps=datetime) as clock:
            clock.now.return_value = at
            count = run_profile(self.db, self.profile)
            self.db.commit()
        return count, post

    def latest(self):
        return self.db.scalar(select(IngestRun).order_by(IngestRun.id.desc()))

    def test_oldest_first_is_opt_in(self):
        _, body = build_request(self.profile.params, NOW - timedelta(hours=1), NOW)
        self.assertEqual(body['sort_by'], '-published_at')
        _, body = build_request({k: v for k, v in self.profile.params.items() if k != 'gapless_paging'}, NOW - timedelta(hours=1), NOW)
        self.assertEqual(body['sort_by'], 'published_at')

    def test_truncated_part_fetches_extra_pages_until_complete(self):
        count, post = self.poll([page(rows(0, 2), 5), page(rows(2, 2), 5), page(rows(4, 1), 5)])
        self.assertEqual((count, post.call_count), (5, 3))
        self.assertEqual([c.kwargs['json']['page'] for c in post.call_args_list], [1, 2, 3])
        first, *extra = self.latest().request_metrics
        self.assertEqual((first['returned_total'], first['pages'], first['missed_estimate'], first['cap_hit']), (5, 3, 0, False))
        self.assertTrue(all(m['continuation_of'] == first['part'] and m['total_hits'] is None for m in extra))
        state = self.profile.ingest_state
        self.assertEqual((state.last_success_at, state.retry_at), (NOW, None))
        report = summarize([(self.profile.id, self.latest().request_metrics)])[self.profile.id]
        self.assertEqual((report['returned'], report['total_hits'], report['extra_pages'], report['coverage']), (5, 5, 2, 1.0))

    def test_page_budget_exhausted_resumes_from_newest_fetched_and_polls_sooner(self):
        self.poll([page(rows(0, 2), 50), page(rows(2, 2), 50), page(rows(4, 2), 50)])
        first = self.latest().request_metrics[0]
        newest = datetime.fromisoformat(rows(5, 1)[0]['published_at'])
        self.assertEqual((first['returned_total'], first['missed_estimate'], first['cap_hit']), (6, 44, True))
        state = self.profile.ingest_state
        self.assertEqual(state.last_success_at, newest)          # deferred, not dropped
        self.assertEqual(state.retry_at, NOW + timedelta(minutes=60))  # interval 240 / 4
        self.assertIn('backlog: resuming from', self.profile.last_status)
        self.assertIn('polling again in 60 min', self.profile.last_status)
        # Next poll's window starts at the resume point (minus the usual 15 min overlap).
        self.poll([page(rows(6, 1), 1)], at=NOW + timedelta(minutes=60))
        self.assertEqual(self.latest().window_since, newest - timedelta(minutes=15))
        self.assertEqual(self.profile.ingest_state.retry_at, None)

    def test_credit_ceiling_stops_paging(self):
        self.profile.params = {**self.profile.params, 'max_credits_per_poll': 5}
        self.db.commit()
        _, post = self.poll([page(rows(0, 2), 50)])
        self.assertEqual(post.call_count, 1)

    def test_newest_first_streams_do_not_move_the_watermark(self):
        self.profile.params = {**self.profile.params, 'gapless_paging': False, 'max_extra_pages_per_poll': 0}
        self.db.commit()
        self.poll([page(rows(0, 2), 50)])
        self.assertEqual(self.profile.ingest_state.last_success_at, NOW)
        self.assertIn('~48 provider matches not fetched', self.profile.last_status)

    def test_page_budget_validation(self):
        self.assertEqual(page_budget({}), 4)
        for bad in (-1, 21, True, '2'):
            with self.assertRaises(ValueError):
                page_budget({'max_extra_pages_per_poll': bad})


if __name__ == '__main__':
    unittest.main()
