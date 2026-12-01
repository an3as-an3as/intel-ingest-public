"""Static, offline BLUF maps for portable HTML exports (no model or tile calls)."""
import html
import json
import math
import re
from functools import lru_cache
from pathlib import Path


def bluf_content(content):
    lines = str(content or '').splitlines()
    start, level, fenced = None, 0, False
    for index, line in enumerate(lines):
        if re.match(r'^\s*(```|~~~)', line):
            fenced = not fenced
            continue
        if fenced:
            continue
        heading = re.match(r'^ {0,3}(#{1,6})[\t ]+(.+?)[\t ]*#*[\t ]*$', line)
        if not heading:
            continue
        if start is not None and len(heading[1]) <= level:
            return '\n'.join(lines[start:index])
        title = re.sub(r'\*\*|__', '', heading[2]).strip()
        if start is None and re.match(r'^BLUF(?:\s|:|—|–|-|$)', title, re.I):
            start, level = index + 1, len(heading[1])
    return '' if start is None else '\n'.join(lines[start:])


def bluf_events(content, references):
    events = []
    for key in dict.fromkeys(re.findall(r'\[(A\d+)\]', bluf_content(content))):
        reference = references.get(key)
        if not isinstance(reference, dict):
            continue
        lat, lon = reference.get('lat'), reference.get('lon')
        if (isinstance(lat, bool) or isinstance(lon, bool)
                or not isinstance(lat, (int, float)) or not isinstance(lon, (int, float))
                or not math.isfinite(lat) or not math.isfinite(lon)
                or abs(lat) > 90 or abs(lon) > 180):
            continue
        events.append({**reference, 'id': key, 'number': len(events) + 1})
    return events


def mercator(lat):
    return math.log(math.tan(math.pi / 4 + max(-80, min(80, lat)) * math.pi / 360)) * 180 / math.pi


def map_projection(events):
    longitudes = sorted((event['lon'] + 360) % 360 for event in events)
    gap, start = -1, longitudes[0]
    for index, value in enumerate(longitudes):
        following = longitudes[(index + 1) % len(longitudes)] + (360 if index == len(longitudes) - 1 else 0)
        if following - value > gap:
            gap, start = following - value, following % 360
    xs = [(event['lon'] - start) % 360 + start for event in events]
    ys = [mercator(event['lat']) for event in events]
    centre_x, centre_y = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    scale = min(670 / max(8, max(xs) - min(xs)), 250 / max(6, max(ys) - min(ys)))

    def project(lon, lat):
        # Match the browser's nearest world copy, including date-line regions.
        x = lon + 360 * math.floor((centre_x - lon) / 360 + .5)
        return 400 + (x - centre_x) * scale, 175 - (mercator(lat) - centre_y) * scale
    return project


@lru_cache(maxsize=1)
def local_countries():
    for parent in Path(__file__).resolve().parents:
        asset = parent / 'frontend' / 'globe-geography.json'
        if asset.is_file():
            return json.loads(asset.read_text())['countries']
    raise FileNotFoundError('Local map geography unavailable')


def map_html(events, countries=None):
    if not events:
        return ''
    try:
        countries = local_countries() if countries is None else countries
    except (OSError, ValueError, KeyError):
        return '<p class="export-map-note">Map unavailable. Source references remain in the report.</p>'
    project = map_projection(events)
    paths = []
    for country in countries:
        geometry = country['geometry']
        polygons = ([geometry['coordinates']] if geometry['type'] == 'Polygon'
                    else geometry['coordinates'] if geometry['type'] == 'MultiPolygon' else [])
        for polygon in polygons:
            rings = []
            for ring in polygon:
                points = [project(lon, lat) for lon, lat in ring]
                if any(abs(point[0] - points[index - 1][0]) > 2000 for index, point in enumerate(points) if index):
                    continue
                rings.append(' '.join(f'{"M" if index == 0 else "L"}{x:.1f},{y:.1f}'
                                      for index, (x, y) in enumerate(points)) + ' Z')
            if rings:
                paths.append(f'<path d="{" ".join(rings)}"/>')
    markers, placed = [], []
    for event in events:
        x, y = project(event['lon'], event['lat'])
        px, py = x, y
        attempt = 0
        while attempt < 24 and any(math.hypot(point[0] - px, point[1] - py) < 30 for point in placed):
            angle, radius = attempt * 2.4, 30 + attempt * 3
            px, py = x + math.cos(angle) * radius, y + math.sin(angle) * radius
            attempt += 1
        placed.append((px, py))
        label = html.escape(f'{event["number"]}. {event.get("title") or event["id"]}')
        markers.append(f'<a href="#source-{event["id"]}" aria-label="{label}"><title>{label}</title>'
                       f'<line x1="{x:.1f}" y1="{y:.1f}" x2="{px:.1f}" y2="{py:.1f}"/>'
                       f'<circle cx="{px:.1f}" cy="{py:.1f}" r="13"/>'
                       f'<text x="{px:.1f}" y="{py:.1f}" dy=".35em" text-anchor="middle">{event["number"]}</text></a>')
    return ('<section class="export-summary-map" aria-label="BLUF event map"><h3>BLUF events</h3>'
            '<p>Only geolocated reports cited in the BLUF are shown. Numbers match their report references; locations are approximate.</p>'
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 350" role="img" aria-label="Numbered BLUF event locations">'
            '<g class="export-map-land">' + ''.join(paths) + '</g><g class="export-map-markers">' + ''.join(markers)
            + '</g><text class="export-map-north" x="775" y="25">N ↑</text></svg>'
            f'<p class="export-map-note">{len(events)} BLUF-cited reports mapped · Stored coordinates · Local basemap · No additional AI tokens</p></section>')


def insert_after_bluf(rendered, map_markup):
    level = None
    for heading in re.finditer(r'<h([1-6])>(.*?)</h\1>', rendered, re.S):
        if level is not None and int(heading[1]) <= level:
            return rendered[:heading.start()] + map_markup + rendered[heading.start():]
        title = html.unescape(re.sub(r'<[^>]+>', '', heading[2])).strip()
        if level is None and re.match(r'^BLUF(?:\s|:|—|–|-|$)', title, re.I):
            level = int(heading[1])
    return rendered + map_markup if level is not None else rendered
