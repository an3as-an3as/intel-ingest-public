// Collection plan: requirements → a reviewed, paused stream (plus an optional free GDELT lane).
import { coverageReportHtml } from './coverage.js';
import { S, setupSteps, setupStepsHtml } from './setup.js';
const INTERVALS = [[60, 'Every hour'], [180, 'Every 3 hours'], [360, 'Every 6 hours'], [720, 'Every 12 hours'], [1440, 'Daily']];
const lines = (text) => text.split('\n').map((s) => s.trim()).filter(Boolean);
const codes = (text) => text.split(/[\s,]+/).map((s) => s.trim()).filter(Boolean);

export function estimateHtml(plan, esc) {
  const e = plan.estimate || {};
  const fmt = (n) => (n === null || n === undefined ? 'unknown' : Number(n).toLocaleString('en'));
  return `<div class="row small plan-estimate">
      <span><b>${fmt(e.request_count)}</b> request${e.request_count === 1 ? '' : 's'} per poll</span>
      <span><b>${fmt(e.estimated_credits_per_poll)}</b> credits per poll (up to ${fmt(e.max_credits_per_poll_with_paging)} when truncated)</span>
      <span><b>${fmt(e.estimated_credits_per_30_days)}</b> credits per 30 days at ${fmt(e.estimated_polls_per_30_days)} polls</span>
    </div><p class="small muted">${esc(plan.note || '')}</p>${aiEstimateHtml(plan.ai_estimate, esc)}`;
}

export function aiEstimateHtml(ai, esc) {
  if (!ai) return '';
  const fmt = (n) => Number(n).toLocaleString('en');
  const mtok = (n) => `${(n / 1e6).toFixed(n < 1e6 ? 2 : 1)}M`;
  const cost = ai.usd_per_30_days === null || ai.usd_per_30_days === undefined
    ? `<span>no list price known for ${esc(ai.model)}</span>`
    : `<span><b>≈ $${ai.usd_per_30_days < 1 ? ai.usd_per_30_days.toFixed(2) : Math.round(ai.usd_per_30_days)}</b> AI cost per 30 days (${esc(ai.model)}, list prices ${esc(ai.prices_as_of)})</span>`;
  return `<div class="row small plan-estimate ai-estimate">${cost}
      <span><b>${fmt(ai.articles_per_30_days)}</b> new articles → ${fmt(ai.triage_calls)} headline checks → <b>${fmt(ai.full_classifications)}</b> full classifications</span>
      <span>${mtok(ai.input_tokens)} input, ${mtok(ai.cached_tokens)} cached, ${mtok(ai.output_tokens)} output tokens</span></div>
    <p class="small muted">Based on ${esc(ai.basis.new_articles_per_request)} new articles per request (${esc(ai.basis.per_request_from)});
      headline check drops ${Math.round(ai.triage_drop_share * 100)}% (${esc(ai.basis.triage_drop_from)})${ai.basis.batch_api ? '; Batch API pricing' : ''}. ${esc(ai.note)}</p>`;
}

export function readTags(form) {
  const tags = {};
  for (const box of form.querySelectorAll ? form.querySelectorAll('input[data-tag-term]') : []) {
    if (!box.checked) continue;
    (tags[box.dataset.tagTerm] ||= []).push(box.dataset.tagCode);
  }
  return tags;
}

export function readDraft(form, rationale = '') {
  return {
    keywords: lines(form.elements.keywords.value),
    exclude_keywords: lines(form.elements.exclude_keywords.value),
    languages: codes(form.elements.languages.value),
    coverage_countries: codes(form.elements.coverage_countries.value),
    keyword_pirs: readTags(form),
    rationale,
  };
}

// Which requirement each keyword serves. Tags never change the search sent to NewsCatcher.
export function tagGridHtml(plan, esc) {
  const pirs = plan.coverage?.pirs || [];
  const tags = plan.keyword_pirs || {};
  if (!pirs.length) return '';
  const head = pirs.map((p) => `<th title="${esc(p.title)}">${esc(p.code)}<br><span class="muted">${p.terms} term${p.terms === 1 ? '' : 's'}</span></th>`).join('');
  const rows = plan.params.keywords.map((term) => `<tr><td>${esc(term)}</td>${pirs.map((p) =>
    `<td><input type="checkbox" aria-label="${esc(term)} serves ${esc(p.code)}" data-tag-term="${esc(term)}" data-tag-code="${esc(p.code)}"${
      (tags[term] || []).includes(p.code) ? ' checked' : ''}></td>`).join('')}</tr>`).join('');
  const warnings = (plan.coverage?.warnings || []).map((w) => `<li>${esc(w)}</li>`).join('');
  const untagged = plan.coverage?.untagged?.length
    ? `<p class="small muted">Not tied to a requirement: ${plan.coverage.untagged.map(esc).join(', ')}</p>` : '';
  return `<details class="small plan-tags" open><summary>Keywords per requirement</summary>
    <p class="small muted">Tick the requirement(s) each keyword is meant to serve. This only labels the keywords for coverage
      reporting; the search itself stays the same and costs nothing extra. Use “Update estimate” after adding or removing keywords.</p>
    ${warnings ? `<ul class="setup-error">${warnings}</ul>` : ''}
    <div class="table-wrap"><table class="plan-tag-grid"><thead><tr><th>Keyword</th>${head}</tr></thead><tbody>${rows}</tbody></table></div>
    ${untagged}</details>`;
}

// Shown when the plan is the last step of guided setup (#/plan/<id>/setup) rather than opened from a dashboard.
export function planHeaderHtml(set, esc, fromSetup) {
  if (!fromSetup) return `<div class="row"><h1>Collection plan · ${esc(set.name)}</h1><span class="spacer"></span><a href="#/dash/${set.id}">Back to dashboard</a></div>`;
  return `<div class="row"><h1>Guided dashboard setup</h1><span class="spacer"></span><a href="#/dash/${set.id}" id="plan-skip">Skip for now — open the dashboard</a></div>
    ${setupStepsHtml(setupSteps(true), S.stream)}
    <p class="small muted">Dashboard <b>${esc(set.name)}</b> is saved. Its requirements are drafted into keywords below; you can skip this and
      draft a stream later via <i>Collection plan</i> on the dashboard.</p>`;
}

export async function renderCollectionPlan({ api, state, view, esc, toast }, setId, mode = '') {
  const fromSetup = mode === 'setup';
  const sets = await api('/api/pir-sets');
  const set = sets.find((s) => String(s.id) === String(setId));
  if (!set) { view.innerHTML = '<div class="empty">Dashboard not found.</div>'; return; }
  let plan = null;
  let interval = 360;
  view.innerHTML = `<section class="setup-layout stack">
    ${planHeaderHtml(set, esc, fromSetup)}
    <div class="card pad"><p>Draft a news stream from this dashboard's requirements. The AI proposes broad English keywords; NewsCatcher also
      matches them against English translations of foreign-language articles. You review everything before a stream is created, and it
      is created <b>paused</b>: nothing is collected or charged until you enable it.</p>
      <div class="row"><button class="primary" id="plan-draft">Draft plan from requirements</button>
      <span class="muted small">One call to the summary model (Settings → Models).</span></div></div>
    <form id="plan-form" class="card pad" hidden></form>
    ${fromSetup ? '' : '<div class="card pad"><h2>Coverage of the current streams</h2><div id="plan-coverage" class="muted small">Loading…</div></div>'}</section>`;
  const form = view.querySelector('#plan-form');
  if (!fromSetup) api(`/api/pir-sets/${set.id}/coverage?days=30`)
    .then((report) => { const el = view.querySelector('#plan-coverage'); if (el) { el.className = ''; el.innerHTML = coverageReportHtml(report, esc); } })
    .catch(() => { const el = view.querySelector('#plan-coverage'); if (el) el.textContent = 'Coverage unavailable.'; });
  const draw = () => {
    const p = plan.params;
    form.hidden = false;
    form.innerHTML = `<h2>Review the stream</h2>
      ${plan.rationale ? `<p class="setup-text">${esc(plan.rationale)}</p>` : ''}
      <label for="plan-name">Stream name</label><input id="plan-name" name="name" maxlength="200" value="${esc(plan.name)}">
      <label for="plan-keywords">Keywords (one per line, combined with OR)</label><textarea id="plan-keywords" name="keywords" rows="8">${esc(p.keywords.join('\n'))}</textarea>
      ${tagGridHtml(plan, esc)}
      <label for="plan-exclude">Exclude articles whose title contains (one per line)</label><textarea id="plan-exclude" name="exclude_keywords" rows="2">${esc(p.exclude_keywords.join('\n'))}</textarea>
      <div class="grid-2">
        <div><label for="plan-langs">Languages (ISO codes, empty = all)</label><input id="plan-langs" name="languages" value="${esc(p.languages.join(', '))}"></div>
        <div><label for="plan-countries">Event countries (ISO codes, empty = anywhere)</label><input id="plan-countries" name="coverage_countries" value="${esc(p.coverage_countries.join(', '))}"></div>
      </div>
      <label for="plan-interval">Polling</label><select id="plan-interval" name="interval">${INTERVALS.map(([n, l]) => `<option value="${n}" ${n === interval ? 'selected' : ''}>${l}</option>`).join('')}</select>
      <div id="plan-estimate">${estimateHtml(plan, esc)}</div>
      <div class="row"><button type="button" id="plan-reestimate">Update estimate</button></div>
      <label class="inline"><input type="checkbox" name="gdelt" checked> Also add a free GDELT lane over the main keywords (no credits; noisier)</label>
      <label class="inline"><input type="checkbox" name="enable"> Start collecting now (otherwise the stream is created paused)</label>
      <details class="small"><summary>Exact query</summary><pre class="setup-prompt">${esc(plan.query || '')}</pre></details>
      <p id="plan-error" class="setup-error" role="alert"></p>
      <div class="row"><span class="spacer"></span><button class="primary" id="plan-create">Create stream</button></div>`;
    form.querySelector('#plan-reestimate').onclick = () => reestimate();
    form.querySelector('#plan-interval').onchange = () => reestimate();
  };
  const reestimate = async () => {
    const error = form.querySelector('#plan-error');
    interval = Number(form.elements.interval.value);
    const name = form.elements.name.value;
    try {
      plan = await api(`/api/pir-sets/${set.id}/collection-plan`, { method: 'POST', body: { interval_minutes: interval, draft: readDraft(form, plan.rationale) } });
      plan.name = name;
      draw();
    } catch (err) { error.textContent = err.message; }
  };
  const draftButton = view.querySelector('#plan-draft');
  draftButton.onclick = async (event) => {
    const button = event.currentTarget;
    button.disabled = true; button.textContent = 'Drafting…';
    try {
      plan = await api(`/api/pir-sets/${set.id}/collection-plan`, { method: 'POST', body: { interval_minutes: interval } });
      draw();
    } catch (err) { toast(err.message, 6000); }
    button.disabled = false; button.textContent = 'Draft again';
  };
  if (fromSetup) draftButton.click();
  form.onsubmit = async (event) => {
    event.preventDefault();
    const error = form.querySelector('#plan-error');
    const enabled = form.elements.enable.checked;
    if (enabled && !confirm('Start collecting now? Each poll uses NewsCatcher credits and model calls.')) return;
    try {
      const checked = await api(`/api/pir-sets/${set.id}/collection-plan`, { method: 'POST', body: { interval_minutes: interval, draft: readDraft(form, plan.rationale) } });
      const name = form.elements.name.value.trim() || checked.name;
      const created = await api('/api/profiles', { method: 'POST', body: { name, source: 'newscatcher', params: checked.params, enabled,
        interval_minutes: interval, dashboard_ids: [set.id] } });
      if (Object.keys(checked.keyword_pirs || {}).length) {
        await api(`/api/profiles/${created.id}/keyword-pirs`, { method: 'PUT', body: { keyword_pirs: checked.keyword_pirs } });
      }
      if (form.elements.gdelt.checked) {
        await api('/api/profiles', { method: 'POST', body: { name: `${name} (GDELT)`, source: 'gdelt', params: checked.gdelt_params,
          enabled, interval_minutes: Math.max(interval, 60), dashboard_ids: [set.id] } });
      }
      state.profiles = await api('/api/profiles');
      toast(enabled ? 'Stream created and collecting.' : 'Stream created paused. Enable it under Pre-ingestion when ready.', 6000);
      location.hash = `#/dash/${set.id}`;
    } catch (err) { error.textContent = err.message; }
  };
}
