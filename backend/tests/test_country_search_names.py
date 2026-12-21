import unittest

from app.sources.keyword_translation import _sources
from app.sources.legacy_query_planner import build_q as legacy_build_q
from app.sources.newscatcher import build_q
from app.sources.options import COUNTRIES, SEARCH_COUNTRY_NAMES

BOUNDED = {'event_presets': ['military_activity'], 'endpoint': 'articles', 'query_planner_version': 'bounded-v1',
           'event_vocabulary_version': 'optimized-v1', 'event_vocabulary_tiers': ['core']}


class CountrySearchNameTests(unittest.TestCase):
    def test_search_uses_names_news_text_uses(self):
        q = build_q({**BOUNDED, 'coverage_countries': ['RU', 'KR', 'IR', 'UA']})
        for name in ('Russia', '"South Korea"', 'Iran', 'Ukraine'):
            self.assertIn(name, q)
        for iso in ('Russian Federation', 'Korea, Republic of', 'Islamic Republic'):
            self.assertNotIn(iso, q)

    def test_legacy_planner_stays_frozen(self):
        # legacy-v1 payloads are pinned by golden hashes; only bounded-v1 gets the new names.
        q = legacy_build_q({'event_presets': ['military_activity'], 'coverage_countries': ['RU']})
        self.assertIn('Russian Federation', q)

    def test_display_names_unchanged(self):
        self.assertEqual(COUNTRIES['RU'], 'Russian Federation')

    def test_every_country_has_a_plain_search_name(self):
        self.assertEqual(set(SEARCH_COUNTRY_NAMES), set(COUNTRIES))
        awkward = {c: n for c, n in SEARCH_COUNTRY_NAMES.items() if ',' in n or '(' in n}
        self.assertEqual(awkward, {})

    def test_translation_sources_use_search_names(self):
        rows = [r for r in _sources({**BOUNDED, 'coverage_countries': ['RU']}) if r['kind'] == 'places']
        self.assertEqual([r['source'] for r in rows], ['Russia'])


if __name__ == '__main__':
    unittest.main()
