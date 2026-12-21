import test from 'node:test';
import assert from 'node:assert/strict';
import {answerCardHtml, feedbackButtonsHtml} from '../answers.js';

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

test('answer card shows assessment, confidence, change and an escaped health warning', () => {
  const html = answerCardHtml({pir_id: 3, code: 'C-1', title: 'Ports <b>', priority: 1, health: 'quiet', matches_7d: 1,
    health_note: 'Fewer than 2 matches', history: [{period_label: 'Week 2026-W48', assessment: 'Calm', confidence: 'low'}],
    current: {assessment: 'Likely <script>', confidence: 'moderate', change: 'Escalated', period_label: 'Week 2026-W49'}}, esc);
  assert.match(html, /Likely &lt;script&gt;/);
  assert.match(html, /moderate confidence/);
  assert.match(html, /<b>Change:<\/b> Escalated/);
  assert.match(html, /Quiet · 1 this week/);
  assert.match(html, /Earlier answers/);
  assert.ok(!html.includes('<script>'));
});

test('answer card without a report explains when one will appear', () => {
  const html = answerCardHtml({pir_id: 1, code: 'X', title: 't', priority: 2, health: 'silent', matches_7d: 0, history: [], current: null}, esc);
  assert.match(html, /written automatically after each week, month and quarter/);
  assert.match(html, /Silent/);
});

test('feedback buttons carry article, requirement and verdict', () => {
  const html = feedbackButtonsHtml(12, {pir_id: 4, code: 'C-2'}, esc);
  assert.match(html, /data-fb-article="12" data-fb-pir="4" data-fb-verdict="confirm"/);
  assert.match(html, /data-fb-verdict="reject"/);
});

test('feedback tooltips name the requirement, escaped', () => {
  const html = feedbackButtonsHtml(1, {pir_id: 2, code: 'D1-1', title: 'Cable sabotage', question: 'Is <undersea> infrastructure sabotaged?'}, esc);
  assert.match(html, /title="Confirm: This answers: D1-1 Cable sabotage: Is &lt;undersea&gt; infrastructure sabotaged\?"/);
  assert.match(html, /title="Reject: This does not answer: D1-1 Cable sabotage: Is &lt;undersea&gt;/);
  assert.match(feedbackButtonsHtml(1, {pir_id: 2, code: 'X-1'}, esc), /title="Confirm: This answers: X-1"/);
});

import {noiseListHtml} from '../noise.js';
test('noise list escapes outlets and only offers provider exclusion for NewsCatcher', () => {
  const data = {note: 'n', sources: [{domain: 'spam<x>.com', articles: 20, irrelevant_share: 0.987}]};
  const nc = noiseListHtml(data, esc, true), gd = noiseListHtml(data, esc, false);
  assert.match(nc, /spam&lt;x&gt;\.com/); assert.match(nc, /99%/);
  assert.match(nc, /data-noise-exclude/); assert.ok(!gd.includes('data-noise-exclude'));
  assert.match(noiseListHtml({sources: []}, esc, true), /No consistently irrelevant outlets/);
});
