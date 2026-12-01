import test from 'node:test';
import assert from 'node:assert/strict';
import {sourceBadge, sourceRowsHtml} from '../sources.js';

const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const label = {category:'disinformation_network', label:'Documented disinformation network', country:'RU', name:'Pravda network', domain:'news-pravda.com'};

test('state-affiliated badge shows category and country, nothing for unlabelled sources', () => {
  const html = sourceBadge(label, esc);
  assert.match(html, /Documented disinformation network · RU/);
  assert.match(html, /source-disinformation_network/);
  assert.equal(sourceBadge(null, esc), '');
});

test('source rows offer the right actions and escape domains', () => {
  const html = sourceRowsHtml({items:[
    {domain:'news-pravda.com', count:62, share:.2, label, hidden:null, rule_domain:null},
    {domain:'err.ee', count:20, share:.06, label:null, hidden:'hidden_here', rule_domain:'err.ee'},
    {domain:'tass.com', count:5, share:.01, label:null, hidden:'blocked_everywhere', rule_domain:'tass.com'},
    {domain:'<b>x</b>.com', count:1, share:.001, label:null, hidden:'state_affiliated_here', rule_domain:null},
  ]}, esc);
  assert.match(html, /data-source-action="hide-here" data-domain="news-pravda.com"/);
  assert.match(html, /data-source-action="block" data-domain="news-pravda.com"/);
  assert.match(html, /data-source-action="show-here" data-domain="err.ee"/);
  assert.match(html, /data-source-action="unblock" data-domain="tass.com"/);
  assert.ok(!html.includes('<b>x</b>'));
  assert.match(html, /Hidden: state-affiliated \(this dashboard\)/);
});
