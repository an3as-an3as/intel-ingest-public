// A local SVG basemap, built from existing citations and stored coordinates. No model or tile API.
export function summaryMapEnabled(storage) {
  try {return (storage??globalThis.localStorage).getItem('summary-map-enabled')!=='false';} catch {return true;}
}
export function storeSummaryMapEnabled(enabled,storage) {
  try {(storage??globalThis.localStorage).setItem('summary-map-enabled',String(enabled));} catch {}
}

export function blufContent(content) {
  const lines=String(content||'').split(/\r?\n/);
  let level=0,start=-1,fenced=false;
  for(let i=0;i<lines.length;i++) {
    if(/^\s*(```|~~~)/.test(lines[i])) {fenced=!fenced;continue;}
    if(fenced) continue;
    const heading=lines[i].match(/^ {0,3}(#{1,6})[\t ]+(.+?)[\t ]*#*[\t ]*$/);
    if(!heading) continue;
    if(start>=0&&heading[1].length<=level) return lines.slice(start,i).join('\n');
    const title=heading[2].replace(/\*\*|__/g,'').trim();
    if(start<0&&/^BLUF(?:\s|:|—|–|-|$)/i.test(title)) {level=heading[1].length;start=i+1;}
  }
  return start<0?'':lines.slice(start).join('\n');
}

export function summaryEvents(summary) {
  const ids=[...blufContent(summary.content).matchAll(/\[(A\d+)\]/g)].map(m=>m[1]);
  let number=0;
  return [...new Set(ids)].filter(id=>summary.references?.[id]).map(id=>{
    const reference=summary.references[id];
    const located=Number.isFinite(reference.lat)&&Number.isFinite(reference.lon)
      &&Math.abs(reference.lat)<=90&&Math.abs(reference.lon)<=180;
    return {...reference,id,number:located?++number:null,located};
  });
}
const mercator=lat=>Math.log(Math.tan(Math.PI/4+Math.max(-80,Math.min(80,lat))*Math.PI/360))*180/Math.PI;
export function mapProjection(events,width=800,height=350) {
  const located=events.filter(e=>e.located);
  if(!located.length) return null;
  const longitudes=located.map(e=>(e.lon+360)%360).sort((a,b)=>a-b);
  let gap=-1,start=longitudes[0];
  longitudes.forEach((value,i)=>{const next=longitudes[(i+1)%longitudes.length]+(i===longitudes.length-1?360:0);if(next-value>gap) {gap=next-value;start=next%360;}});
  const unwrap=lon=>((lon-start)%360+360)%360+start;
  const xs=located.map(e=>unwrap(e.lon)),ys=located.map(e=>mercator(e.lat));
  const centreX=(Math.min(...xs)+Math.max(...xs))/2,centreY=(Math.min(...ys)+Math.max(...ys))/2;
  const spanX=Math.max(8,Math.max(...xs)-Math.min(...xs)),spanY=Math.max(6,Math.max(...ys)-Math.min(...ys));
  const scale=Math.min((width-130)/spanX,(height-100)/spanY);
  // Use the nearest world copy for land and markers (including date-line regions).
  const project=(lon,lat)=>{const x=lon+360*Math.round((centreX-lon)/360);return [width/2+(x-centreX)*scale,height/2-(mercator(lat)-centreY)*scale];};
  return {project,scale};
}
export function basemapPaths(countries,project) {
  return countries.flatMap(country=>{
    const geometry=country.geometry;
    const polygons=geometry.type==='Polygon'?[geometry.coordinates]:geometry.type==='MultiPolygon'?geometry.coordinates:[];
    return polygons.flatMap(polygon=>polygon.map(ring=>{
      const points=ring.map(([lon,lat])=>project(lon,lat));
      // Omit rings crossing the opposite world seam rather than drawing a stripe across the map.
      if(points.some((p,i)=>i&&Math.abs(p[0]-points[i-1][0])>2000)) return '';
      return points.map(([x,y],i)=>`${i?'L':'M'}${x.toFixed(1)},${y.toFixed(1)}`).join(' ')+' Z';
    }).join(' '));
  }).filter(Boolean);
}
let geography;
async function loadGeography() {
  if(!geography) geography=fetch('/static/globe-geography.json').then(r=>{if(!r.ok) throw Error('Map unavailable');return r.json();}).catch(error=>{geography=null;throw error;});
  return geography;
}
export function summaryEventDetailsHtml(event,{esc,safeUrl}) {
  const description=String(event.english_description||'').trim();
  const excerpt=description.length>400?`${description.slice(0,397).trimEnd()}…`:description;
  return `<b>${event.number}. ${esc(event.title||event.id)}</b>
    <p class="summary-map-description" lang="en">${esc(excerpt||'English description unavailable for this report.')}</p>
    <span class="summary-map-detail-meta">${esc(event.location_name||'Location unavailable')} · ${esc(String(event.date||'').slice(0,10))} · ${esc(event.event_type?.replace(/_/g,' ')||'Uncategorized')} · ${esc(event.source||'Source report')} · ${esc(event.geo_precision||'Location approximate')} · <a href="${esc(safeUrl(event.url))}" target="_blank" rel="noopener noreferrer">Read source [${event.id}] ↗</a></span>`;
}

export async function renderSummaryMap(host,summary,{esc,safeUrl}) {
  const events=summaryEvents(summary),located=events.filter(e=>e.located);
  if(!located.length) {host.remove();return;}
  host.className='summary-event-map';
  host.innerHTML=`<div class="row"><h3>BLUF events</h3><span class="spacer"></span><span class="summary-map-chip">No AI generation</span></div>
    <p class="small muted">Only geolocated reports cited in the BLUF are shown. Numbers match their report references; locations are approximate.</p>
    <div class="summary-map-canvas" aria-label="Regional map of cited reports"><p class="muted small">Drawing regional map…</p></div>
    <div class="summary-map-detail small" aria-live="polite" hidden></div>
    <p class="summary-map-footnote">${located.length} of ${events.length} BLUF-cited reports mapped · Stored coordinates · Local basemap · No additional AI tokens</p>`;
  const select=number=>{
    const event=events.find(e=>e.number===number);if(!event) return;
    host.querySelectorAll('[data-map-event]').forEach(el=>{const on=Number(el.dataset.mapEvent)===number;el.classList.toggle('is-active',on);el.setAttribute('aria-pressed',String(on));});
    const detail=host.querySelector('.summary-map-detail');detail.hidden=false;
    detail.innerHTML=summaryEventDetailsHtml(event,{esc,safeUrl});
  };
  host.addEventListener('click',e=>{const button=e.target.closest('[data-map-event]');if(button) select(Number(button.dataset.mapEvent));});
  try {
    const asset=await loadGeography();if(!host.isConnected) return;
    const {project}=mapProjection(events);
    const placed=[];
    const markers=located.map(e=>{
      const [x,y]=project(e.lon,e.lat);let px=x,py=y;
      for(let attempt=0;attempt<24&&placed.some(p=>Math.hypot(p[0]-px,p[1]-py)<30);attempt++) {const angle=attempt*2.4,radius=30+attempt*3;px=x+Math.cos(angle)*radius;py=y+Math.sin(angle)*radius;}
      placed.push([px,py]);
      return `<g class="summary-map-marker" role="button" tabindex="0" data-map-event="${e.number}" aria-pressed="false" aria-label="${e.number}. ${esc(e.title||e.id)}"><title>${esc(e.location_name||e.title)}</title><line x1="${x}" y1="${y}" x2="${px}" y2="${py}"/><circle cx="${px}" cy="${py}" r="13"/><text x="${px}" y="${py}" dy=".35em" text-anchor="middle">${e.number}</text></g>`;
    });
    host.querySelector('.summary-map-canvas').innerHTML=`<svg viewBox="0 0 800 350" aria-label="Regional map with numbered cited reports"><g class="summary-map-land">${basemapPaths(asset.countries,project).map(d=>`<path d="${d}"/>`).join('')}</g>${markers.join('')}<text class="summary-map-north" x="775" y="25">N ↑</text></svg>`;
    host.querySelectorAll('g[data-map-event]').forEach(el=>{el.onkeydown=e=>{if(e.key==='Enter'||e.key===' ') {e.preventDefault();select(Number(el.dataset.mapEvent));}};});
  } catch {if(host.isConnected) host.querySelector('.summary-map-canvas').innerHTML='<p class="muted small">Map unavailable. Source references remain available in the report.</p>';}
}
