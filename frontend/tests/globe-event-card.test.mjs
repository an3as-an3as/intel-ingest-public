import test from 'node:test';
import assert from 'node:assert/strict';
import {eventCardHtml,eventCardPosition} from '../wireframe-globe.js';

const esc=value=>String(value).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const safeUrl=url=>/^https?:\/\//i.test(url)?url:'#';
const point={dashboard_name:'Security',count:2,clustered:true,reports:[
  {title:'Older report',published_at:'2026-01-01'},
  {title:'Latest report',event_type:'civil_unrest',summary:'A short description.',location_name:'Paris',source_domain:'example.com',geo_precision:'city',published_at:'2026-01-02T10:00:00Z',url:'https://example.com/report'}
]};

test('card shows the latest report, category, description and source context',()=>{
  const html=eventCardHtml(point,esc,safeUrl);
  for(const text of ['Latest report','civil unrest','A short description.','Paris','2026-01-02','example.com','Security','2 articles here (latest shown)','Nearby locations grouped','city','Read source']) assert.ok(html.includes(text),text);
  assert.ok(!html.includes('Older report'));
  assert.match(html,/rel="noopener noreferrer"/);
});

test('card safely escapes report data and rejects non-web source links',()=>{
  const html=eventCardHtml({...point,dashboard_name:'<script>',reports:[{title:'<img onerror="bad()">',summary:'<script>alert(1)</script>',event_type:'<svg>',url:'javascript:alert(1)'}]},esc,safeUrl);
  assert.ok(!html.includes('<script>'));
  assert.ok(!html.includes('<img'));
  assert.ok(!html.includes('<svg>'));
  assert.match(html,/href="#"/);
  assert.match(html,/&lt;img/);
});

test('missing metadata is explicit and long descriptions stay compact',()=>{
  const html=eventCardHtml({...point,count:1,clustered:false,reports:[]},esc,safeUrl);
  for(const text of ['Mapped event','Uncategorized','No description available.','Date unavailable','Location approximate']) assert.ok(html.includes(text));
  assert.ok(!html.includes('Read source'));
  const long=eventCardHtml({...point,reports:[{summary:'x'.repeat(1000)}]},esc,safeUrl);
  assert.ok(long.includes('x'.repeat(237)+'…'));
  assert.ok(!long.includes('x'.repeat(241)));
});

test('card remains inside desktop and mobile bounds, with the leader terminating at its edge',()=>{
  for(const [width,height,cardWidth,cardHeight] of [[1000,700,300,260],[320,420,296,300]]) {
    for(const [x,y] of [[0,0],[width/2,height/2],[width,height],[width,0],[0,height]]) {
      const p=eventCardPosition(x,y,width,height,cardWidth,cardHeight);
      assert.ok(p.left>=12&&p.left+cardWidth<=width-12);
      assert.ok(p.top>=12&&p.top+cardHeight<=height-12);
      assert.ok(p.endX>=p.left&&p.endX<=p.left+cardWidth);
      assert.ok(p.endY>=p.top&&p.endY<=p.top+cardHeight);
    }
  }
  assert.equal(eventCardPosition(100,300,1000,700,300,260).left,132);
  assert.equal(eventCardPosition(900,300,1000,700,300,260).left,568);
});
