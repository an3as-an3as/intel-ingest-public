import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {S, setupSteps, setupStepsHtml} from '../setup.js';
import {planHeaderHtml} from '../plan.js';

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const read = (f) => readFileSync(new URL(`../${f}`, import.meta.url), 'utf8');

test('setup asks for requirements before collection, and drafting adds a final stream step', () => {
  assert.deepEqual(setupSteps(false), ['Define the objective', 'Set the scope', 'Ask specific questions', 'Choose collection', 'Review & create']);
  assert.equal(setupSteps(true).at(-1), 'Draft the stream');
  assert.ok(S.objective < S.scope && S.scope < S.questions && S.questions < S.collection && S.collection < S.review && S.review < S.stream);
  assert.equal(setupSteps(true)[S.stream], 'Draft the stream');
  assert.equal(setupSteps(false)[S.questions], 'Ask specific questions');
});

test('stepper marks earlier steps done and the current step', () => {
  const html = setupStepsHtml(['A', 'B', 'C'], 1);
  assert.match(html, /<li  class="done">1\. A<\/li>/);
  assert.match(html, /<li aria-current="step" class="on">2\. B<\/li>/);
  assert.match(html, /<li  class="">3\. C<\/li>/);
});

test('plan as the last setup step shows the stepper and a skip link; from a dashboard it does not', () => {
  const set = {id: 7, name: 'Baltic <Financial>'};
  const setup = planHeaderHtml(set, esc, true);
  assert.match(setup, /aria-current="step" class="on">6\. Draft the stream/);
  assert.match(setup, /href="#\/dash\/7" id="plan-skip">Skip for now/);
  assert.ok(!setup.includes('<Financial>'));
  const plain = planHeaderHtml(set, esc, false);
  assert.match(plain, /Collection plan · Baltic &lt;Financial&gt;/);
  assert.ok(!plain.includes('setup-steps'));
});

test('setup hands off to the plan in setup mode, which drafts without a second click', () => {
  assert.match(read('setup.js'), /`#\/plan\/\$\{result\.set\.id\}\/setup`/);
  assert.match(read('plan.js'), /if \(fromSetup\) draftButton\.click\(\);/);
  assert.match(read('app.js'), /renderCollectionPlan\(\{api, state, view, esc, toast\}, h\.split\("\/"\)\[2\], h\.split\("\/"\)\[3\] \|\| ''\)/);
});

test('navigation and streams page lead with requirements; the hand-built stream is advanced', () => {
  const app = read('app.js');
  assert.ok(app.indexOf('["#/setup", "Set up dashboard"]') < app.indexOf('["#/ingestion", "Pre-ingestion"]'));
  assert.match(app, /requirementsFirstHtml\(state\.sets\)/);
  assert.match(app, /<details class="card pad advanced-stream"/);
  assert.match(app, /Advanced: build a stream by hand/);
  assert.match(read('overview.js'), /set up your first dashboard<\/a>\. You write the questions/);
  assert.ok(!read('overview.js').includes('Configure a stream</a>, then'));
});
