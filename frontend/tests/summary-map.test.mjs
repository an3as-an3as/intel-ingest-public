import test from 'node:test';
import assert from 'node:assert/strict';
import {summaryEvents,mapProjection,basemapPaths,renderSummaryMap,blufContent,summaryEventDetailsHtml,summaryMapEnabled,storeSummaryMapEnabled} from '../summary-map.js';

test('map visibility defaults on and remembers the browser preference',()=>{
  const values=new Map();const storage={getItem:key=>values.get(key)??null,setItem:(key,value)=>values.set(key,value)};
  assert.equal(summaryMapEnabled(storage),true);
  storeSummaryMapEnabled(false,storage);
  assert.equal(summaryMapEnabled(storage),false);
  storeSummaryMapEnabled(true,storage);
  assert.equal(summaryMapEnabled(storage),true);
});
test('map preference tolerates unavailable browser storage',()=>{
  const blocked={getItem(){throw Error('Blocked');},setItem(){throw Error('Blocked');}};
  assert.equal(summaryMapEnabled(blocked),true);
  assert.doesNotThrow(()=>storeSummaryMapEnabled(false,blocked));
});
test('number only cited reports in first-mention order, without duplicates or model inference',()=>{
  const events=summaryEvents({content:'## BLUF\nFirst [A2][A1]. Again [A2]. Unknown [A99]. Missing location [A3].\n## Developments\nOther [A4].',references:{A1:{lat:0,lon:0},A2:{lat:50,lon:10},A3:{lat:null,lon:null},A4:{lat:60,lon:20}}});
  assert.deepEqual(events.map(e=>[e.id,e.number,e.located]),[['A2',1,true],['A1',2,true],['A3',null,false]]);
});
test('missing or invalid coordinates are never invented',()=>{
  const events=summaryEvents({content:'## BLUF\n[A1][A2][A3]',references:{A1:{lat:91,lon:0},A2:{lat:0,lon:181},A3:{lat:'50',lon:10}}});
  assert.ok(events.every(e=>!e.located));
  assert.equal(mapProjection(events),null);
  assert.deepEqual(summaryEvents({}),[]);
});
test('only geolocated events receive consecutive map numbers',()=>{
  const events=summaryEvents({content:'## BLUF\n[A1][A2][A3][A4]',references:{A1:{},A2:{lat:50,lon:10},A3:{lat:null,lon:null},A4:{lat:40,lon:20}}});
  assert.deepEqual(events.map(e=>e.number),[null,1,null,2]);
});
test('reports without geolocated events do not render an empty map',async()=>{
  let removed=false;
  await renderSummaryMap({remove(){removed=true;}},{content:'## BLUF\n[A1]',references:{A1:{title:'Unlocated'}}},{});
  assert.equal(removed,true);
});
test('BLUF scope ends at the next peer heading but retains subheadings',()=>{
  assert.equal(blufContent('# Report\n## BLUF\n[A1]\n### Detail\n[A2]\n## Developments\n[A3]'),'[A1]\n### Detail\n[A2]');
  assert.equal(blufContent('## **bluf** — overview\r\n[A1]\r\n## Gaps\r\n[A2]'),'[A1]');
});
test('no BLUF or an uncited BLUF never falls back to the full report',()=>{
  assert.equal(blufContent('## Developments\n[A1]'),'');
  assert.deepEqual(summaryEvents({content:'## BLUF\nNo citations.\n## Details\n[A1]',references:{A1:{lat:50,lon:10}}}),[]);
});
test('headings in fenced examples are not interpreted as BLUF sections',()=>{
  assert.equal(blufContent('```md\n## BLUF\nExample\n```\n## Developments\n[A1]'),'');
});
const esc=value=>String(value).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const helpers={esc,safeUrl:url=>/^https?:\/\//i.test(url||'')?url:'#'};
test('marker details retain the original headline and add the stored English description',()=>{
  const html=summaryEventDetailsHtml({number:1,id:'A1',title:'Manifestation à Paris',english_description:'Demonstrators gathered in central Paris.',url:'https://example.com'},helpers);
  assert.ok(html.includes('Manifestation à Paris'));
  assert.ok(html.includes('Demonstrators gathered in central Paris.'));
  assert.ok(html.includes('lang="en"'));
});
test('missing English descriptions are explicit, not replaced with untranslated content',()=>{
  const html=summaryEventDetailsHtml({number:1,id:'A1',description:'Untranslated description'},helpers);
  assert.ok(html.includes('English description unavailable'));
  assert.ok(!html.includes('Untranslated description'));
});
test('English descriptions stay short and report data is escaped',()=>{
  const html=summaryEventDetailsHtml({number:1,id:'A1',title:'<script>',english_description:'<img onerror="bad()">',url:'javascript:bad()'},helpers);
  assert.ok(!html.includes('<script>')&&!html.includes('<img'));
  assert.ok(html.includes('href="#"'));
  const long=summaryEventDetailsHtml({number:1,id:'A1',english_description:'x'.repeat(1000)},helpers);
  assert.ok(long.includes('x'.repeat(397)+'…'));
  assert.ok(!long.includes('x'.repeat(401)));
});
test('regional framing includes all numbered points with padding',()=>{
  const events=[{lat:48.86,lon:2.35,located:true},{lat:51.51,lon:-.13,located:true},{lat:40.42,lon:-3.7,located:true}];
  const {project}=mapProjection(events);
  for(const e of events) {const [x,y]=project(e.lon,e.lat);assert.ok(x>=65&&x<=735);assert.ok(y>=49&&y<=301);}
});
test('date-line locations stay together and polar coordinates remain finite',()=>{
  const events=[{lat:10,lon:179,located:true},{lat:11,lon:-179,located:true}];
  const {project}=mapProjection(events);
  assert.ok(Math.abs(project(179,10)[0]-project(-179,11)[0])<250);
  for(const lat of [-90,90]) assert.ok(mapProjection([{lat,lon:0,located:true}]).project(0,lat).every(Number.isFinite));
});
test('local polygon and multipolygon geography produces static SVG paths',()=>{
  const ring=[[0,0],[1,0],[0,1],[0,0]];
  const paths=basemapPaths([{geometry:{type:'Polygon',coordinates:[ring]}},{geometry:{type:'MultiPolygon',coordinates:[[ring]]}}],(x,y)=>[x,y]);
  assert.equal(paths.length,2);
  assert.ok(paths.every(path=>path.startsWith('M0.0,0.0')&&path.endsWith(' Z')));
});
