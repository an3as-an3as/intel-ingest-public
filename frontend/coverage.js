// Per-PIR coverage of tagged streams (GET /api/pir-sets/{id}/coverage). Pure render helpers.

const pct = (part, whole) => (whole ? `${Math.round((100 * part) / whole)}%` : '–');

export function coverageLineHtml(cov, esc, days = 30) {
  if (!cov) return '';
  if (!cov.terms.length) {
    return `<p class="small coverage-line coverage-warn">No stream keyword is tagged for ${esc(cov.code)}; its reporting comes only from other requirements' keywords.</p>`;
  }
  const terms = `${cov.terms.length} ${cov.terms.length === 1 ? 'term' : 'terms'}`;
  return `<p class="small muted coverage-line" title="${esc(cov.terms.join(', '))}">Last ${days} days: its ${terms} collected
    <b>${cov.collected}</b>, ${cov.collected_matched} of them answered it · ${cov.matched_elsewhere} answers came from other keywords</p>`;
}

export function coverageReportHtml(report, esc) {
  if (!report) return '';
  if (report.message) return `<p class="muted small">${esc(report.message)}</p>`;
  const t = report.totals;
  const pirRows = report.pirs.map((p) => `<tr${p.terms.length ? '' : ' class="coverage-warn"'}>
      <td><span class="code">${esc(p.code)}</span> ${esc(p.title)}</td>
      <td class="num-cell">${p.terms.length}</td><td class="num-cell">${p.collected}</td>
      <td class="num-cell">${p.collected_matched} <span class="muted">(${pct(p.collected_matched, p.collected)})</span></td>
      <td class="num-cell">${p.matched}</td><td class="num-cell">${p.matched_elsewhere}</td><td class="num-cell">${p.noise}</td></tr>`).join('');
  const termRows = report.terms.map((k) => `<tr${k.hits && k.match_rate === 0 ? ' class="coverage-warn"' : ''}>
      <td>${esc(k.term)}</td><td>${k.pirs.map(esc).join(', ')}</td><td class="num-cell">${k.hits}</td>
      <td class="num-cell">${k.matched}</td><td class="num-cell">${k.match_rate === null ? '–' : pct(k.matched, k.hits)}</td></tr>`).join('');
  return `<div class="coverage-report">
    <p class="small">Streams: ${report.streams.map((s) => esc(s.name)).join(', ')} · ${t.articles} articles in the last ${report.days} days,
      ${t.scanned} checked for keywords, ${t.waiting} still waiting for classification.
      <b>${t.unattributed}</b> contained none of the keywords (${t.unattributed_matched} of those still answered a requirement).</p>
    <div class="table-wrap"><table class="coverage-table"><thead><tr><th>Requirement</th><th>Terms</th><th>Collected by its terms</th>
      <th>…that answered it</th><th>Answers in total</th><th>Answers from other keywords</th><th>Noise</th></tr></thead>
      <tbody>${pirRows}</tbody></table></div>
    <details class="small"><summary>Keyword yield (${report.terms.length})</summary>
      <div class="table-wrap"><table class="coverage-table"><thead><tr><th>Keyword</th><th>Serves</th><th>Articles</th>
        <th>Answered its requirement</th><th>Yield</th></tr></thead><tbody>${termRows}</tbody></table></div></details>
    <p class="small muted">${esc(report.note)}</p></div>`;
}
