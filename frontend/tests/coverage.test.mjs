import test from 'node:test';
import assert from 'node:assert/strict';
import {coverageLineHtml, coverageReportHtml} from '../coverage.js';
import {buildRows, pirRowHtml} from '../pir-cards.js';

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const cov = (o = {}) => ({id: 1, code: 'B-1', title: 'Cables', terms: ['sabotage', 'undersea cable'], collected: 12,
  collected_matched: 5, matched: 8, matched_elsewhere: 3, noise: 4, ...o});
const report = {days: 30, note: 'Matched <locally>.', streams: [{id: 3, name: 'Baltic <stream>'}],
  totals: {articles: 40, scanned: 35, waiting: 5, unattributed: 9, unattributed_matched: 2},
  pirs: [cov(), cov({id: 2, code: 'B-2', title: 'Untagged', terms: [], collected: 0, collected_matched: 0})],
  terms: [{term: 'sabotage', pirs: ['B-1'], hits: 10, matched: 4, match_rate: 0.4},
          {term: 'drone <x>', pirs: ['B-1'], hits: 3, matched: 0, match_rate: 0}]};

test('coverage line names its terms count, yield and answers found elsewhere', () => {
  const html = coverageLineHtml(cov(), esc);
  assert.match(html, /its 2 terms collected\s+<b>12<\/b>, 5 of them answered it · 3 answers came from other keywords/);
  assert.match(coverageLineHtml(cov({terms: ['x']}), esc), /its 1 term collected/);
  assert.match(coverageLineHtml(cov({terms: []}), esc), /coverage-warn.*No stream keyword is tagged for B-1/);
  assert.equal(coverageLineHtml(null, esc), '');
});

test('report escapes text, flags untagged requirements and zero-yield keywords', () => {
  const html = coverageReportHtml(report, esc);
  assert.match(html, /Baltic &lt;stream&gt;/);
  assert.match(html, /drone &lt;x&gt;/);
  assert.doesNotMatch(html, /<stream>|<x>|<locally>/);
  assert.match(html, /<tr class="coverage-warn">\s*<td><span class="code">B-2/);
  assert.match(html, /<b>9<\/b> contained none of the keywords \(2 of those still answered a requirement\)/);
  assert.match(html, /5 <span class="muted">\(42%\)<\/span>/);
  assert.match(coverageReportHtml({message: 'No stream <tagged>.'}, esc), /No stream &lt;tagged&gt;\./);
});

test('dashboard rows carry coverage only when the report has the requirement', () => {
  const stats = [{pir_id: 1, code: 'B-1', title: 't', priority: 1, count: 1, previous_count: 0, direction: 'steady'},
                 {pir_id: 7, code: 'B-7', title: 't', priority: 1, count: 1, previous_count: 0, direction: 'steady'}];
  const rows = buildRows(stats, [], report);
  assert.equal(rows[0].coverage.code, 'B-1');
  assert.equal(rows[1].coverage, null);
  const opts = {esc, trendBadge: () => '', window: '7d'};
  assert.match(pirRowHtml(rows[0], opts), /coverage-line/);
  assert.doesNotMatch(pirRowHtml(rows[1], opts), /coverage-line/);
  assert.equal(buildRows(stats, [])[0].coverage, null);
});
