import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {estimateHtml, readDraft} from '../plan.js';

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

test('estimate shows per-poll, paging ceiling and 30-day credits', () => {
  const html = estimateHtml({estimate: {request_count: 2, estimated_credits_per_poll: 10, max_credits_per_poll_with_paging: 30,
    estimated_credits_per_30_days: 1200, estimated_polls_per_30_days: 120}, note: 'Nominal <prices>'}, esc);
  assert.match(html, /<b>2<\/b> requests per poll/);
  assert.match(html, /up to 30 when truncated/);
  assert.match(html, /<b>1,200<\/b> credits per 30 days at 120 polls/);
  assert.match(html, /Nominal &lt;prices&gt;/);
});

test('draft is read from one-per-line keywords and comma/space separated codes', () => {
  const form = {elements: {keywords: {value: ' cable \n\nsabotage '}, exclude_keywords: {value: 'football'},
    languages: {value: 'en, fi'}, coverage_countries: {value: 'EE LV'}}};
  assert.deepEqual(readDraft(form, 'why'), {keywords: ['cable', 'sabotage'], exclude_keywords: ['football'],
    languages: ['en', 'fi'], coverage_countries: ['EE', 'LV'], keyword_pirs: {}, rationale: 'why'});
});

import {readTags, tagGridHtml} from '../plan.js';
test('keyword tags are read from ticked boxes only, one keyword may serve several requirements', () => {
  const box = (term, code, checked) => ({checked, dataset: {tagTerm: term, tagCode: code}});
  const form = {querySelectorAll: () => [box('cable', 'B-1', true), box('cable', 'B-2', true), box('drone', 'B-1', false)]};
  assert.deepEqual(readTags(form), {cable: ['B-1', 'B-2']});
});

test('tag grid escapes text, ticks existing tags and lists warnings and untagged keywords', () => {
  const plan = {params: {keywords: ['cable', '<b>x</b>']}, keyword_pirs: {cable: ['B-2']},
    coverage: {pirs: [{code: 'B-1', title: 'T "1"', terms: 0}, {code: 'B-2', title: 't2', terms: 1}],
      untagged: ['<b>x</b>'], warnings: ['B-1 has 0 keywords; at least 2 are recommended.']}};
  const html = tagGridHtml(plan, esc);
  assert.match(html, /data-tag-term="cable" data-tag-code="B-2" checked>/);
  assert.match(html, /data-tag-term="cable" data-tag-code="B-1">/);
  assert.ok(!html.includes('<b>x</b>'));
  assert.match(html, /Not tied to a requirement: &lt;b&gt;x&lt;\/b&gt;/);
  assert.match(html, /<li>B-1 has 0 keywords/);
  assert.match(html, />B-1<br><span class="muted">0 terms<\/span>/);
  assert.match(html, />B-2<br><span class="muted">1 term<\/span>/);
  assert.match(html, /title="T &quot;1&quot;"/);
  assert.equal(tagGridHtml({params: {keywords: []}}, esc), '');
});

test('created plan streams get their keyword tags saved', () => {
  const source = readFileSync(new URL('../plan.js', import.meta.url), 'utf8');
  assert.match(source, /\/api\/profiles\/\$\{created\.id\}\/keyword-pirs`, \{ method: 'PUT'/);
});

test('streams from a plan are created paused unless the analyst confirms collection', () => {
  const source = readFileSync(new URL('../plan.js', import.meta.url), 'utf8');
  assert.match(source, /name="enable"> Start collecting now/);
  assert.ok(!/name="enable" checked/.test(source));
  assert.match(source, /confirm\('Start collecting now\?/);
});

test('stream form round-trips paging settings so saving never silently drops them', () => {
  const source = readFileSync(new URL('../app.js', import.meta.url), 'utf8');
  for (const name of ['max_extra_pages_per_poll', 'gapless_paging', 'adaptive_polling']) {
    assert.match(source, new RegExp(`name="${name}"`));
    assert.match(source, new RegExp(`${name}: (Number\\()?f\\.elements\\.${name}`));
  }
});

import {aiEstimateHtml} from '../plan.js';
test('AI estimate shows dollars, the funnel and its basis, or says the price is unknown', () => {
  const base = {model: 'claude-haiku-5-5', articles_per_30_days: 9600, triage_calls: 384, full_classifications: 4560,
    triage_drop_share: 0.525, input_tokens: 4_100_000, cached_tokens: 46_000_000, output_tokens: 2_100_000,
    usd_per_30_days: 2.07, prices_as_of: '2026-11', note: 'Rough <estimate>',
    basis: {new_articles_per_request: 40, per_request_from: 'last 30 days', triage_drop_from: 'measured', batch_api: false}};
  const html = aiEstimateHtml(base, esc);
  assert.match(html, /≈ \$2 <\/b>|≈ \$2<\/b>/);
  assert.match(html, /<b>9,600<\/b> new articles → 384 headline checks → <b>4,560<\/b> full classifications/);
  assert.match(html, /drops 53% \(measured\)/);
  assert.match(html, /Rough &lt;estimate&gt;/);
  assert.match(aiEstimateHtml({...base, usd_per_30_days: 0.42}, esc), /≈ \$0\.42/);
  assert.match(aiEstimateHtml({...base, usd_per_30_days: null, model: 'llama'}, esc), /no list price known for llama/);
  assert.equal(aiEstimateHtml(undefined, esc), '');
});
