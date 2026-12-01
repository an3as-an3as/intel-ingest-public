// Source overview per dashboard, state-affiliated labels and hide/block rules.
const HIDDEN_TEXT = {
  hidden_here: 'Hidden on this dashboard',
  blocked_everywhere: 'Blocked everywhere',
  state_affiliated_here: 'Hidden: state-affiliated (this dashboard)',
  state_affiliated_everywhere: 'Hidden: state-affiliated (everywhere)',
};

export function sourceBadge(label, esc) {
  if (!label) return '';
  return `<span class="chip source-flag source-${esc(label.category)}" title="${esc(label.name)} · ${esc(label.label)} (${esc(label.country)}). Curated label; check claims against independent sources.">${esc(label.label)} · ${esc(label.country)}</span>`;
}

export function sourceRowsHtml(data, esc) {
  return data.items.map(item => {
    const pct = (item.share * 100).toFixed(item.share < .01 ? 1 : 0);
    const domain = item.domain === '(unknown)' ? '' : item.domain;
    const action = !domain ? '' : item.hidden === 'hidden_here'
      ? `<button data-source-action="show-here" data-domain="${esc(item.rule_domain)}">Show again</button>`
      : item.hidden === 'blocked_everywhere'
        ? `<button data-source-action="unblock" data-domain="${esc(item.rule_domain)}">Unblock everywhere</button>`
        : item.hidden ? '' : `<button data-source-action="hide-here" data-domain="${esc(domain)}">Hide here</button>
           <button data-source-action="block" data-domain="${esc(domain)}" class="danger">Block everywhere</button>`;
    return `<tr class="${item.hidden ? 'source-hidden' : ''}">
      <td><b>${esc(item.domain)}</b> ${sourceBadge(item.label, esc)}${item.hidden ? `<div class="small faint">${esc(HIDDEN_TEXT[item.hidden] || 'Hidden')}</div>` : ''}</td>
      <td class="tabnum">${item.count}</td>
      <td><div class="share-bar" aria-hidden="true"><span style="width:${Math.max(1, item.share * 100)}%"></span></div><span class="small muted tabnum">${pct}%</span></td>
      <td class="source-actions">${action}</td></tr>`;
  }).join('');
}

export async function renderSourcesPanel({api, esc, toast, set, windowSize, onChange}, panel) {
  const windows = {'7d': 'Last week', '30d': 'Last month', '90d': 'Last quarter'};
  let w = windowSize in windows ? windowSize : '30d';
  const draw = async () => {
    const data = await api(`/api/dashboards/${set.id}/sources?window=${w}`);
    if (!panel.isConnected) return;
    const labelled = data.items.filter(i => i.label).reduce((n, i) => n + i.count, 0);
    panel.innerHTML = `<details ${panel.dataset.open ? 'open' : ''}><summary><h2 style="display:inline">Sources</h2>
        <span class="small muted"> ${data.distinct_sources} sources · ${data.total} matched articles${labelled ? ` · <b>${labelled}</b> from state-affiliated outlets` : ''}</span></summary>
      <div class="row" style="margin:10px 0">
        <div class="seg">${Object.entries(windows).map(([k, l]) => `<button data-source-window="${k}" class="${k === w ? 'on' : ''}">${l}</button>`).join('')}</div>
        <span class="spacer"></span>
        <label class="inline" style="margin:0"><input type="checkbox" data-hide-state ${data.hide_state_affiliated || data.hide_state_affiliated_everywhere ? 'checked' : ''} ${data.hide_state_affiliated_everywhere ? 'disabled title="Hidden everywhere in Settings → Sources"' : ''}>
          Hide state-affiliated media on this dashboard</label>
      </div>
      <p class="small muted">Counts include hidden sources so you can review them. <b>Hide here</b> removes a source from this dashboard's cards, globe, reporting and future summaries.
        <b>Block everywhere</b> hides it on all dashboards and stops classifying its new articles (saves AI costs). Nothing is deleted; you can undo either.
        Labels come from a curated list (Settings → Sources) and are not a verdict on individual articles.</p>
      <div style="overflow:auto"><table class="source-table"><thead><tr><th>Source</th><th>Articles</th><th>Share</th><th></th></tr></thead>
      <tbody>${sourceRowsHtml(data, esc) || '<tr><td colspan="4" class="muted">No matched articles in this period.</td></tr>'}</tbody></table></div>
      ${data.distinct_sources > data.items.length ? `<p class="small faint">Showing the top ${data.items.length} of ${data.distinct_sources} sources.</p>` : ''}</details>`;
    const details = panel.querySelector('details');
    details.ontoggle = () => { if (details.open) panel.dataset.open = '1'; else delete panel.dataset.open; };
    panel.querySelectorAll('[data-source-window]').forEach(b => b.onclick = () => { w = b.dataset.sourceWindow; draw(); });
    const apply = async (body, message) => {
      try { const r = await api('/api/source-policy/rules', {method: 'PUT', body}); toast(r.articles_updated ? `${message} (${r.articles_updated} queued articles updated)` : message); await draw(); onChange?.(); }
      catch (err) { toast(err.message, 5000); }
    };
    panel.querySelector('[data-hide-state]').onchange = e =>
      apply({domain: 'state_affiliated', scope: 'dashboard', set_id: set.id, enabled: e.target.checked},
        e.target.checked ? 'State-affiliated media hidden on this dashboard' : 'State-affiliated media shown again');
    panel.querySelectorAll('[data-source-action]').forEach(b => b.onclick = () => {
      const domain = b.dataset.domain, action = b.dataset.sourceAction;
      if (action === 'hide-here') apply({domain, scope: 'dashboard', set_id: set.id, enabled: true}, `${domain} hidden on this dashboard`);
      if (action === 'show-here') apply({domain, scope: 'dashboard', set_id: set.id, enabled: false}, `${domain} shown again`);
      if (action === 'block' && confirm(`Block ${domain} everywhere?\n\nIt is hidden on all dashboards and new articles from it are no longer classified. Existing articles are kept and you can unblock it later.`))
        apply({domain, scope: 'everywhere', enabled: true}, `${domain} blocked everywhere`);
      if (action === 'unblock' && confirm(`Unblock ${domain} everywhere?\n\nIts held-back articles are queued for classification (AI costs).`))
        apply({domain, scope: 'everywhere', enabled: false}, `${domain} unblocked`);
    });
  };
  await draw();
}

export async function renderSourceSettings({api, esc, toast, state}, body) {
  const draw = async (message = '') => {
    const policy = await api('/api/source-policy');
    const names = Object.fromEntries((state.sets || []).map(s => [String(s.id), s.name]));
    const list = (domains, scope, setId) => domains.length ? `<ul class="source-rule-list">${domains.map(d =>
      `<li><b>${esc(d.domain)}</b> ${sourceBadge(d.label, esc)} <button data-remove="${esc(d.domain)}" data-scope="${scope}" data-set="${setId || ''}">Remove</button></li>`).join('')}</ul>`
      : '<p class="small muted">None.</p>';
    body.innerHTML = `<div class="stack">
      <div class="card pad"><h2>Blocked everywhere</h2>
        <p class="small muted">Hidden on all dashboards, the Articles page and future summaries. New articles from these sources are stored but not classified, saving AI costs. Unblocking queues their held-back articles for classification. To stop collecting them at all, also add them to a stream's NewsCatcher <code>not_sources</code> filter.</p>
        <label class="inline"><input type="checkbox" data-hide-state-everywhere ${policy.everywhere.hide_state_affiliated ? 'checked' : ''}> Hide all state-affiliated media everywhere (${policy.library.sources.length} curated outlets)</label>
        ${list(policy.everywhere.domains, 'everywhere')}
        <form class="row" data-add><input name="domain" placeholder="e.g. example.com" style="max-width:320px" required><button class="danger">Block everywhere</button></form>
        <p role="status" class="small muted" data-msg>${esc(message)}</p></div>
      <div class="card pad"><h2>Hidden per dashboard</h2>
        <p class="small muted">Manage these from each dashboard's <b>Sources</b> panel.</p>
        ${Object.entries(policy.dashboards).map(([id, rule]) => `<h3 style="margin-top:12px">${esc(names[id] || `Dashboard ${id}`)}</h3>
          ${rule.hide_state_affiliated ? '<p class="small">State-affiliated media hidden.</p>' : ''}${list(rule.domains, 'dashboard', id)}`).join('') || '<p class="small muted">None.</p>'}</div>
      <div class="card pad"><h2>State-affiliated media list</h2>
        <p class="small muted">${esc(policy.library.note)} Version ${esc(policy.library.version)}.</p>
        <div style="overflow:auto"><table><thead><tr><th>Outlet</th><th>Domain</th><th>Category</th><th>Country</th></tr></thead><tbody>
        ${policy.library.sources.map(s => `<tr><td>${esc(s.name)}</td><td><code>${esc(s.domain)}</code></td><td>${esc(policy.library.categories[s.category])}</td><td>${esc(s.country)}</td></tr>`).join('')}
        </tbody></table></div></div></div>`;
    const put = async (payload, msg) => {
      try { const r = await api('/api/source-policy/rules', {method: 'PUT', body: payload}); toast(msg); await draw(r.articles_updated ? `${msg}: ${r.articles_updated} queued articles updated.` : msg); }
      catch (err) { body.querySelector('[data-msg]').textContent = err.message; }
    };
    body.querySelector('[data-hide-state-everywhere]').onchange = e => {
      if (!e.target.checked && !confirm('Show state-affiliated media again everywhere?\n\nHeld-back articles from these outlets are queued for classification (AI costs).')) { e.target.checked = true; return; }
      put({domain: 'state_affiliated', scope: 'everywhere', enabled: e.target.checked}, e.target.checked ? 'State-affiliated media hidden everywhere' : 'State-affiliated media shown again');
    };
    body.querySelector('[data-add]').onsubmit = e => { e.preventDefault(); put({domain: e.target.elements.domain.value, scope: 'everywhere', enabled: true}, 'Source blocked everywhere'); };
    body.querySelectorAll('[data-remove]').forEach(b => b.onclick = () => {
      if (b.dataset.scope === 'everywhere' && !confirm(`Unblock ${b.dataset.remove}? Held-back articles are queued for classification (AI costs).`)) return;
      put({domain: b.dataset.remove, scope: b.dataset.scope, set_id: b.dataset.set ? Number(b.dataset.set) : null, enabled: false}, 'Rule removed');
    });
  };
  await draw();
}
