import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {attentionFor, buildRows, pirRowHtml, attentionSummaryHtml} from '../pir-cards.js';

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const trendBadge = (s) => `<span class="trend ${s.direction}"></span>`;
const stat = (o = {}) => ({pir_id: 1, code: 'D1-1', title: 'Cable <sabotage>', priority: 1, count: 4, previous_count: 1, direction: 'steady', series: {counts: []}, ...o});
const answer = (o = {}) => ({pir_id: 1, code: 'D1-1', health: 'ok', matches_7d: 3, history: [],
  current: {assessment: 'Likely continuing', confidence: 'moderate', change: 'New incident', period_label: 'Week 2026-W49'}, ...o});

test('attention: silent is critical, rising and quiet are serious, normal is none', () => {
  assert.equal(attentionFor(stat(), answer()).level, null);
  assert.deepEqual(attentionFor(stat({direction: 'rising'}), answer()).reasons.map((r) => r.label), ['Activity rising']);
  assert.equal(attentionFor(stat(), answer({health: 'quiet'})).level, 'serious');
  const both = attentionFor(stat({direction: 'rising'}), answer({health: 'silent'}));
  assert.equal(both.level, 'critical');
  assert.deepEqual(both.reasons.map((r) => r.label), ['No reporting', 'Activity rising']);
  assert.equal(attentionFor(stat(), null).level, null);
});

test('row puts activity left and the current answer right, escaped, with attention styling', () => {
  const [row] = buildRows([stat({direction: 'rising'})], [answer()]);
  const html = pirRowHtml(row, {esc, trendBadge, window: '7d'});
  assert.ok(html.indexOf('pir-activity') < html.indexOf('pir-answer'));
  assert.match(html, /class="card pir-row attn-serious"/);
  assert.match(html, /Cable &lt;sabotage&gt;/);
  assert.match(html, /Activity rising/);
  assert.match(html, /Current answer/);
  assert.match(html, /Likely continuing/);
  assert.match(html, /articles in 7d · previous 1/);
  assert.match(html, /data-pir="1"/);
});

test('summary counts flagged requirements, or says all is normal', () => {
  const rows = buildRows([stat(), stat({pir_id: 2, code: 'D1-2', direction: 'rising'})], [answer(), answer({pir_id: 2, health: 'silent'})]);
  const html = attentionSummaryHtml(rows, esc);
  assert.match(html, /1 of 2 requirements need attention/);
  assert.match(html, /attn-critical" data-attn-jump="2">D1-2 · No reporting, Activity rising/);
  assert.match(attentionSummaryHtml(buildRows([stat()], [answer()]), esc), /The requirement looks normal/);
});

test('dashboard order: globe and reporting, then requirements, then sources, then summaries', () => {
  const src = readFileSync(new URL('../app.js', import.meta.url), 'utf8');
  const order = ['class="dash-body"', 'id="pir-grid"', 'id="sources-panel"', 'id="summaries-panel"'].map((s) => src.indexOf(s));
  assert.ok(order.every((n) => n > 0));
  assert.deepEqual([...order].sort((a, b) => a - b), order);
});

test('Reporting list stretches to the card height instead of a fixed 520px box', () => {
  const css = readFileSync(new URL('../styles.css', import.meta.url), 'utf8');
  assert.match(css, /\.report-card \{ display: flex; flex-direction: column; min-height: 0; \}/);
  assert.match(css, /\.report-card \.dash-list \{ flex: 1 1 0; height: auto;/);
  assert.match(readFileSync(new URL('../app.js', import.meta.url), 'utf8'), /class="card report-card"/);
});
