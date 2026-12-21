// One full-width card per requirement: activity (count, trend, graph) on the left, current answer on the right.
import { answerBodyHtml, healthChipHtml } from './answers.js';
import { coverageLineHtml } from './coverage.js';

// What makes a requirement need the analyst's attention, most severe first.
export function attentionFor(stat, answer) {
  const reasons = [];
  if (answer?.health === 'silent') reasons.push({ level: 'critical', label: 'No reporting', why: answer.health_note || 'No matches in 28 days.' });
  if (stat?.direction === 'rising') reasons.push({ level: 'serious', label: 'Activity rising', why: `More matches than the previous equal period (${stat.previous_count} → ${stat.count}).` });
  if (answer?.health === 'quiet') reasons.push({ level: 'serious', label: 'Little reporting', why: answer.health_note || 'Fewer than 2 matches this week.' });
  const level = reasons.some((r) => r.level === 'critical') ? 'critical' : reasons.length ? 'serious' : null;
  return { level, reasons };
}

export function attentionSummaryHtml(rows, esc) {
  const flagged = rows.filter((r) => r.attention.level);
  if (!rows.length) return '';
  if (!flagged.length) return `<div class="attn-summary ok" role="status"><b>${rows.length === 1 ? "The requirement looks" : `All ${rows.length} requirements look`} normal</b> · no rising activity or collection gaps.</div>`;
  return `<div class="attn-summary" role="status"><b>${flagged.length} of ${rows.length} requirement${rows.length === 1 ? '' : 's'} need attention</b>
    ${flagged.map((r) => `<a href="#pir-row-${r.id}" class="attn-link attn-${r.attention.level}" data-attn-jump="${r.id}">${esc(r.code)} · ${esc(r.attention.reasons.map((x) => x.label).join(', '))}</a>`).join('')}</div>`;
}

export function pirRowHtml({ stat, answer, attention, coverage }, { esc, trendBadge, window }) {
  const id = stat.pir_id;
  const badges = attention.reasons.map((r) => `<span class="attn-badge attn-${r.level}" title="${esc(r.why)}">${esc(r.label)}</span>`).join('');
  const right = answer
    ? `<div class="row small pir-answer-head"><span class="label">Current answer</span><span class="spacer"></span>${healthChipHtml(answer, esc)}</div>
       ${answerBodyHtml(answer, esc)}`
    : '<p class="muted small">Current answer unavailable.</p>';
  return `<article class="card pir-row${attention.level ? ` attn-${attention.level}` : ''}" id="pir-row-${id}" data-pir-row="${id}">
    <div class="pir-activity pir-card" data-pir="${id}" tabindex="0" role="button" aria-pressed="false"
      title="Show only ${esc(stat.code)} on the globe and in Reporting">
      <div class="row"><span class="code">${esc(stat.code)}</span><span class="prio">P${stat.priority}</span><span class="spacer"></span>${trendBadge(stat)}</div>
      <div class="title">${esc(stat.title)}</div>
      ${badges ? `<div class="attn-badges">${badges}</div>` : ''}
      <div class="row" style="align-items:baseline"><span class="num">${stat.count}</span>
        <span class="prev">articles in ${esc(window)} · previous ${stat.previous_count}</span></div>
      <div class="spark"></div>
      ${coverageLineHtml(coverage, esc)}
    </div>
    <div class="pir-answer">${right}</div>
  </article>`;
}

export function buildRows(stats, answers, coverage = null) {
  const byPir = new Map((answers || []).map((a) => [a.pir_id, a]));
  // Coverage lines only appear once a linked stream has tagged keywords (otherwise the report has no pirs).
  const covByPir = new Map((coverage?.pirs || []).map((c) => [c.id, c]));
  return stats.map((stat) => {
    const answer = byPir.get(stat.pir_id) || null;
    return { id: stat.pir_id, code: stat.code, stat, answer, attention: attentionFor(stat, answer),
             coverage: covByPir.get(stat.pir_id) || null };
  });
}
