// Current answers: each requirement's latest assessment, how it changed, and whether collection reaches it.
const HEALTH = {
  ok: ['ok', 'Collecting'],
  quiet: ['warn', 'Quiet'],
  silent: ['bad', 'Silent'],
};

// The answer itself: assessment, confidence, change and earlier answers (no header).
export function answerBodyHtml(answer, esc) {
  const current = answer.current;
  const body = !current
    ? '<p class="muted small">No report has assessed this requirement yet. Reports are written automatically after each week, month and quarter.</p>'
    : `<p class="answer-text">${esc(current.assessment || (current.no_reporting ? 'No relevant reporting in this period.' : ''))}</p>
       <div class="row small muted answer-meta">
         ${current.confidence ? `<span class="chip confidence-${esc(current.confidence)}">${esc(current.confidence)} confidence</span>` : ''}
         <span>${esc(current.period_label || '')}</span>
       </div>
       ${current.change ? `<p class="small answer-change"><b>Change:</b> ${esc(current.change)}</p>` : ''}`;
  const history = (answer.history || []).map((h) => `<li><b>${esc(h.period_label || '')}</b>${h.confidence ? ` · ${esc(h.confidence)}` : ''}: ${esc(h.assessment || (h.no_reporting ? 'No relevant reporting.' : ''))}</li>`).join('');
  return `${body}
    ${history ? `<details class="small"><summary>Earlier answers</summary><ul class="answer-history">${history}</ul></details>` : ''}`;
}

export function healthChipHtml(answer, esc) {
  const [tone, label] = HEALTH[answer.health] || HEALTH.ok;
  return `<span class="chip health-${tone}" title="${esc(answer.health_note || 'Matches arrive regularly.')}">${label} · ${answer.matches_7d} this week</span>`;
}

export function answerCardHtml(answer, esc) {
  return `<div class="card answer-card" data-answer-pir="${answer.pir_id}">
    <div class="row"><span class="code">${esc(answer.code)}</span><span class="prio">P${answer.priority}</span><span class="spacer"></span>
      ${healthChipHtml(answer, esc)}</div>
    <div class="title">${esc(answer.title)}</div>
    ${answerBodyHtml(answer, esc)}
    ${answer.health_note ? `<p class="small health-note">${esc(answer.health_note)}</p>` : ''}
  </div>`;
}

export async function renderAnswers({ api, esc, set }, host) {
  host.innerHTML = '<div class="muted small">Loading current answers…</div>';
  const data = await api(`/api/pir-sets/${set.id}/answers`);
  if (!host.isConnected) return;
  const quiet = data.answers.filter((a) => a.health !== 'ok').length;
  host.innerHTML = `<div class="row" style="margin-bottom:10px"><h2>Current answers</h2>
      <span class="muted small">${data.answers.length} requirement${data.answers.length === 1 ? '' : 's'}${quiet ? ` · ${quiet} need attention` : ''}</span></div>
    <div class="answer-grid">${data.answers.map((a) => answerCardHtml(a, esc)).join('') || '<div class="muted small">No active requirements.</div>'}</div>`;
}

// Confirm / reject buttons for a requirement match on an article card.
export function pirLabel(match) {
  const name = [match.code, match.title].filter(Boolean).join(' ');
  return match.question ? `${name}: ${match.question}` : name;
}

export function feedbackButtonsHtml(articleId, match, esc) {
  const pir = esc(pirLabel(match));
  return `<span class="fb" role="group" aria-label="Review ${esc(match.code)} match">
    <button class="fb-btn" data-fb-article="${articleId}" data-fb-pir="${match.pir_id}" data-fb-verdict="confirm" title="Confirm: This answers: ${pir}" aria-label="Confirm: This answers: ${pir}">✓</button>
    <button class="fb-btn" data-fb-article="${articleId}" data-fb-pir="${match.pir_id}" data-fb-verdict="reject" title="Reject: This does not answer: ${pir}" aria-label="Reject: This does not answer: ${pir}">✗</button></span>`;
}

export function wireFeedback(host, { api, toast, onChange }) {
  host.addEventListener('click', async (event) => {
    const button = event.target.closest('[data-fb-verdict]');
    if (!button) return;
    const verdict = button.dataset.fbVerdict;
    try {
      await api(`/api/articles/${button.dataset.fbArticle}/feedback`, {
        method: 'PUT', body: JSON.stringify({ pir_id: Number(button.dataset.fbPir), verdict }),
      });
      toast(verdict === 'confirm' ? 'Match confirmed: used as an example for future classification.'
        : 'Match rejected: removed, and used as a counter-example.');
      if (verdict === 'reject') onChange?.();
      else button.closest('.fb')?.classList.add('confirmed');
    } catch (err) { toast(err.message, 5000); }
  });
}
