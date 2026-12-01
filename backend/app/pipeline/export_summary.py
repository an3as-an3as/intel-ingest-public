"""Portable, citation-preserving report exports. HTML contains no remote assets or scripts."""
import html
import json
import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

import bleach
from markdown_it import MarkdownIt

from .summary_map import bluf_events, insert_after_bluf, map_html

NOTICE = 'Machine-generated from open-source reporting. Source reliability is unverified; check cited reports before relying on a judgment.'


def safe_url(value):
    if not isinstance(value, str) or any(ord(c) < 32 for c in value):
        return ''
    try:
        parsed = urlsplit(value)
        return value if parsed.scheme.lower() in {'http', 'https'} and parsed.hostname else ''
    except ValueError:
        return ''


def md_text(value):
    return re.sub(r'([\\`*_{}\[\]()#+!<>])', r'\\\1', str(value or '').replace('\n', ' ').replace('\r', ' '))


class PlainText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag in {'p','li','h1','h2','h3','h4','pre','br','hr'}:
            self.parts.append('\n')

    def handle_endtag(self, tag):
        if tag in {'p','li','h1','h2','h3','h4','pre'}:
            self.parts.append('\n')


class NumberedCitations(HTMLParser):
    """Annotate citation text, never HTML attributes, after report sanitization."""
    def __init__(self, numbers):
        super().__init__(convert_charrefs=False)
        self.numbers, self.parts, self.in_link = numbers, [], False

    def handle_starttag(self, tag, attrs):
        self.parts.append(self.get_starttag_text())
        if tag == 'a':
            self.in_link = True

    def handle_endtag(self, tag):
        self.parts.append(f'</{tag}>')
        if tag == 'a':
            self.in_link = False

    def badge(self, key):
        return f'<span class="export-map-number">{self.numbers[key]}</span>' if key in self.numbers else ''

    def handle_data(self, data):
        if self.in_link and data in self.numbers:
            self.parts.append(data + self.badge(data))
        else:
            self.parts.append(re.sub(r'\[(A\d+)\]', lambda match: match[0] + self.badge(match[1]), data))

    def handle_entityref(self, name):
        self.parts.append(f'&{name};')

    def handle_charref(self, name):
        self.parts.append(f'&#{name};')


def report_export(summary, dashboard_name, format, logo_data_uri=None, *, include_map=True, references=None):
    references = (summary.references or {}) if references is None else references
    events = bluf_events(summary.content, references) if include_map and format == 'html' else []
    mapped = {event['id']: event for event in events}
    title = f'{dashboard_name} — {summary.period_label}'
    meta = {'id': summary.id, 'dashboard': dashboard_name, 'period': summary.period_label,
            'period_start': summary.period_start.isoformat(), 'period_end': summary.period_end.isoformat(),
            'created_at': summary.created_at.isoformat(), 'model': summary.model,
            'article_count': summary.article_count, 'notice': NOTICE}
    markdown = (f'# {md_text(title)}\n\n'
                f'Period: {meta["period_start"]} to {meta["period_end"]}\n\n'
                f'Created: {meta["created_at"]} · Model: {md_text(summary.model or "Unknown")} · Reports reviewed: {summary.article_count}\n\n'
                f'> {NOTICE}\n\n{summary.content}\n\n## Sources\n\n')
    definitions = []
    for key, ref in references.items():
        # Citation IDs are data, never markup; allow only the IDs produced by our pipeline.
        if not re.fullmatch(r'A\d+', key):
            continue
        url = safe_url(ref.get('url'))
        details = ' · '.join(str(ref.get(k) or '') for k in ('source', 'date'))
        markdown += f'- **{key}**: {md_text(ref.get("title"))} — {md_text(details)}'
        if url:
            encoded = url.replace(' ', '%20').replace('<', '%3C').replace('>', '%3E').replace('\n', '').replace('\r', '')
            markdown += f' <{encoded}>'
            definitions.append(f'[{key}]: <{encoded}>')
        if key in mapped and ref.get('english_description'):
            description = str(ref['english_description']).strip()
            if len(description) > 400:
                description = description[:397].rstrip() + '…'
            markdown += f'\n  {md_text(description)}'
        markdown += '\n'
    markdown += '\n' + '\n'.join(definitions) + '\n'
    rendered = MarkdownIt('commonmark', {'html': False}).render(markdown)
    rendered = bleach.clean(rendered, tags={'h1','h2','h3','h4','h5','h6','p','ul','ol','li','blockquote',
                                           'strong','em','code','pre','a','hr','br','table','thead','tbody','tr','th','td'},
                            attributes={'a':['href','title']}, protocols={'http','https'}, strip=True)
    if format == 'md':
        content, media = markdown, 'text/markdown'
    elif format == 'json':
        content, media = json.dumps({**meta, 'content': summary.content, 'references': references},
                                   ensure_ascii=False, indent=2), 'application/json'
    elif format == 'txt':
        parser = PlainText()
        parser.feed(rendered)
        content = re.sub(r'\n{3,}', '\n\n', ''.join(parser.parts)).strip() + '\n'
        media = 'text/plain'
    else:
        if events:
            numbered = NumberedCitations({event['id']: event['number'] for event in events})
            numbered.feed(rendered)
            rendered = ''.join(numbered.parts)
            rendered = re.sub(r'<li>\s*<strong>(A\d+)</strong>',
                              lambda match: f'<li id="source-{match[1]}"><strong>{match[1]}</strong>', rendered)
            rendered = insert_after_bluf(rendered, map_html(events))
        # Logo comes only from validated raster storage; embedded so the file stays self-contained.
        logo = (f'<img class="logo" src="{html.escape(logo_data_uri, quote=True)}" alt="">'
                if isinstance(logo_data_uri, str) and re.fullmatch(r'data:image/(png|jpeg|webp|gif);base64,[A-Za-z0-9+/=]+', logo_data_uri)
                else '')
        header = (f'<header class="report-header">{logo}<div><div class="eyebrow">Intelligence summary</div>'
                  f'<div class="dash">{html.escape(dashboard_name)}</div></div></header>')
        content = f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title><style>
body{{font:16px/1.6 system-ui,sans-serif;max-width:900px;margin:40px auto;padding:0 24px;color:#222222;background:white}}
a{{color:#7852ee;overflow-wrap:anywhere}}h1,h2,h3{{line-height:1.25}}pre{{white-space:pre-wrap}}blockquote{{border-left:3px solid #8a5cf5;padding-left:16px;color:#5c5c5c}}
.report-header{{display:flex;align-items:center;gap:16px;padding-bottom:16px;margin-bottom:24px;border-bottom:2px solid #8a5cf5}}
.report-header .logo{{max-height:56px;max-width:200px;object-fit:contain}}.eyebrow{{font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:#7852ee;font-weight:600}}.dash{{font-size:18px;font-weight:600}}
.export-summary-map{{margin:24px 0;padding:16px;border:1px solid #ddd;border-radius:8px;break-inside:avoid}}
.export-summary-map h3{{margin:0}}.export-summary-map p{{font-size:12px;color:#5c5c5c}}
.export-summary-map svg{{display:block;width:100%;background:#f4f1fa;border:1px solid #ddd;border-radius:6px;overflow:hidden}}
.export-map-land path{{fill:#efefef;stroke:#888;stroke-width:.7;stroke-linejoin:round}}
.export-map-markers line{{stroke:#8a5cf5;stroke-width:1.5}}.export-map-markers circle{{fill:#8a5cf5;stroke:white;stroke-width:2}}
.export-map-markers text{{fill:white;font:600 12px system-ui,sans-serif}}.export-map-north{{fill:#555;font:12px system-ui,sans-serif;text-anchor:end}}
.export-map-number{{display:inline-block;background:#8a5cf5;color:white;border-radius:50%;font:600 9px/16px system-ui,sans-serif;min-width:16px;text-align:center;margin-left:3px;vertical-align:super}}
.export-summary-map .export-map-note{{margin-bottom:0;font-size:10px}}
@media print{{body{{margin:0;max-width:none;font-size:11pt}}h1,h2,h3{{break-after:avoid}}a{{color:inherit}}.export-summary-map,.export-map-number{{print-color-adjust:exact;-webkit-print-color-adjust:exact}}}}
</style></head><body>{header}{rendered}</body></html>'''
        media = 'text/html'
    slug = re.sub(r'[^a-z0-9]+', '-', dashboard_name.lower()).strip('-')[:70] or 'intelligence'
    filename = f'{slug}-{summary.period_start:%Y-%m-%d}-summary-{summary.id}.{format}'
    return content, media, filename
