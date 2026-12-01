"""Offline HTML map exports: BLUF scope, safety, portable assets and opt-out."""
import math
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from app.pipeline.export_summary import report_export
from app.pipeline.summary_map import bluf_content, bluf_events, insert_after_bluf, map_html, map_projection

AT = datetime(2026, 5, 1, tzinfo=timezone.utc)


class SummaryMapExportTests(unittest.TestCase):
    def summary(self):
        return SimpleNamespace(id=1,period_label='Last week',period_start=AT,period_end=AT,created_at=AT,
                               model='test',article_count=3,
                               content='## BLUF\nEvent [A1]. Unlocated [A2].\n\n## Developments\nOther event [A3].',
                               references={'A1':{'title':'Foreign headline <script>','url':'https://example.com/1',
                                                 'lat':50,'lon':10,'english_description':'A short English event description.'},
                                           'A2':{'title':'Unknown location','url':'https://example.com/2'},
                                           'A3':{'title':'Later event','lat':40,'lon':20}})

    def test_bluf_scope_and_numbering_match_the_browser(self):
        content = '## **bluf** — Overview\r\n[A2][A1][A2][A3]\r\n### Detail\r\n[A4]\r\n## Other\r\n[A5]'
        refs = {f'A{i}':{'lat':i,'lon':i} for i in range(1,6)}
        refs['A2']['lat'] = None
        self.assertEqual([(e['id'],e['number']) for e in bluf_events(content,refs)],[('A1',1),('A3',2),('A4',3)])
        self.assertEqual(bluf_content('```md\n## BLUF\n[A1]\n```\n## Other\n[A2]'),'')
        self.assertEqual(bluf_events('## Other\n[A1]',refs),[])
        for value in (True, '50', math.nan, math.inf, 91):
            self.assertEqual(bluf_events('## BLUF\n[A1]',{'A1':{'lat':value,'lon':0}}),[])

    def test_html_embeds_local_map_after_bluf_and_preserves_sources(self):
        content, media, _ = report_export(self.summary(),'Demo','html')
        self.assertEqual(media,'text/html')
        self.assertIn('<svg xmlns=',content)
        self.assertIn('class="export-map-land"',content)
        self.assertLess(content.index('<h2>BLUF</h2>'),content.index('<section class="export-summary-map"'))
        self.assertLess(content.index('<section class="export-summary-map"'),content.index('<h2>Developments</h2>'))
        self.assertIn('href="#source-A1"',content)
        self.assertIn('id="source-A1"',content)
        self.assertIn('class="export-map-number">1</span>',content)
        self.assertNotIn('href="#source-A2"',content)
        self.assertNotIn('href="#source-A3"',content)
        self.assertIn('A short English event description.',content)
        self.assertNotIn('<script>',content)
        self.assertNotIn('<script ',content)
        self.assertNotIn('<image',content)
        self.assertNotIn('<iframe',content)
        self.assertIn('print-color-adjust:exact',content)

    def test_opt_out_and_nonvisual_formats_do_not_get_svg_or_badges(self):
        for format in ('html','md','txt','json'):
            with self.subTest(format=format):
                content, _, _ = report_export(self.summary(),'Demo',format,include_map=False)
                self.assertNotIn('<svg',content)
                self.assertNotIn('<span class="export-map-number"',content)
        for format in ('md','txt','json'):
            content, _, _ = report_export(self.summary(),'Demo',format)
            self.assertNotIn('<svg',content)

    def test_source_data_and_map_labels_are_escaped(self):
        summary = self.summary()
        summary.references['A1']['english_description'] = '<img src=x onerror=alert(1)>'
        content, _, _ = report_export(summary,'<script>','html')
        self.assertNotIn('<script>',content)
        self.assertNotIn('<img src=x',content)
        self.assertIn('Foreign headline &lt;script&gt;',content)

    def test_projection_is_finite_at_poles_and_handles_date_line(self):
        events = [{'lat':10,'lon':179},{'lat':11,'lon':-179}]
        project = map_projection(events)
        self.assertLess(abs(project(179,10)[0]-project(-179,11)[0]),250)
        for lat in (-90,90):
            self.assertTrue(all(math.isfinite(v) for v in map_projection([{'lat':lat,'lon':0}])(0,lat)))

    def test_unavailable_geography_does_not_break_export(self):
        events = bluf_events(self.summary().content,self.summary().references)
        with patch('app.pipeline.summary_map.local_countries',side_effect=FileNotFoundError):
            self.assertIn('Map unavailable',map_html(events))
        self.assertEqual(map_html([]),'')
        self.assertEqual(insert_after_bluf('<h2>Other</h2>','MAP'),'<h2>Other</h2>')


if __name__ == '__main__':
    unittest.main()
