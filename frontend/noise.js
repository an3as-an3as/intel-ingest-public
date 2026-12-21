// Noisy outlets per stream: always rejected, never matched a requirement. Offers provider exclusion or a global block.
export function noiseListHtml(data, esc, canExclude) {
  if (!data.sources.length) return '<p class="small muted">No consistently irrelevant outlets in the last 30 days.</p>';
  return `<p class="small muted">${esc(data.note)}</p>
    <table class="noise-table"><thead><tr><th></th><th>Outlet</th><th>Articles</th><th>Irrelevant</th></tr></thead><tbody>
    ${data.sources.map((s) => `<tr><td><input type="checkbox" data-noise-domain="${esc(s.domain)}" aria-label="Select ${esc(s.domain)}"></td>
      <td>${esc(s.domain)}</td><td>${s.articles}</td><td>${Math.round(s.irrelevant_share * 100)}%</td></tr>`).join('')}
    </tbody></table>
    <div class="row" style="margin-top:8px">${canExclude ? '<button type="button" data-noise-exclude>Exclude selected at provider</button>' : ''}
      <button type="button" class="danger" data-noise-block>Block selected everywhere</button></div>`;
}

export function wireNoisePanels(root, { api, esc, toast, onChange }) {
  root.querySelectorAll('[data-noise]').forEach((details) => {
    details.addEventListener('toggle', async () => {
      if (!details.open || details.dataset.loaded) return;
      const host = details.querySelector('[data-noise-body]');
      const id = details.dataset.noise;
      try {
        const data = await api(`/api/profiles/${id}/noise-sources`);
        details.dataset.loaded = '1';
        host.innerHTML = noiseListHtml(data, esc, details.dataset.provider === 'newscatcher');
      } catch (err) { host.textContent = err.message; return; }
      const selected = () => Array.from(host.querySelectorAll('[data-noise-domain]:checked'), (el) => el.dataset.noiseDomain);
      host.querySelector('[data-noise-exclude]')?.addEventListener('click', async () => {
        const domains = selected();
        if (!domains.length) return toast('Select at least one outlet');
        if (!confirm(`Add ${domains.length} outlet(s) to this stream's not_sources filter?\n\nNewsCatcher stops returning them, freeing result slots for other reporting.`)) return;
        try { await api(`/api/profiles/${id}/exclude-sources`, { method: 'POST', body: { domains } }); toast('Excluded at provider'); onChange?.(); }
        catch (err) { toast(err.message, 5000); }
      });
      host.querySelector('[data-noise-block]')?.addEventListener('click', async () => {
        const domains = selected();
        if (!domains.length) return toast('Select at least one outlet');
        if (!confirm(`Block ${domains.length} outlet(s) everywhere?\n\nThey are hidden on all dashboards and new articles are no longer classified. You can unblock later under Settings → Sources.`)) return;
        try {
          for (const domain of domains) await api('/api/source-policy/rules', { method: 'PUT', body: { domain, scope: 'everywhere', enabled: true } });
          toast(`${domains.length} outlet(s) blocked everywhere`); onChange?.();
        } catch (err) { toast(err.message, 5000); }
      });
    });
  });
}
