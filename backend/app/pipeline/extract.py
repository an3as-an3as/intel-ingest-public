"""Fetch and extract readable article text (GDELT gives only headlines).

Article URLs come from news providers and are untrusted. Fetching them must never reach
internal services (cloud metadata at 169.254.169.254, localhost, the Docker network, a home
router), so every request and every redirect hop is checked:

- only http/https on the default ports 80/443;
- the host must resolve exclusively to public (globally routable) addresses;
- the connection goes to the checked IP itself, so DNS cannot change between check and use
  (TLS still verifies the certificate against the real hostname);
- redirects are followed manually (at most MAX_REDIRECTS), each hop checked again;
- the body is capped at MAX_BYTES.
"""

import ipaddress
import logging
import socket
from urllib.parse import urljoin, urlsplit

import certifi
import trafilatura
import urllib3

log = logging.getLogger(__name__)
_UA = "Mozilla/5.0 (compatible; intel-ingest/0.1; +https://github.com/)"
MAX_REDIRECTS = 5
MAX_BYTES = 5 * 1024 * 1024
TIMEOUT = urllib3.Timeout(connect=10, read=15)
PORTS = {'http': 80, 'https': 443}


class BlockedURL(ValueError):
    """The URL points somewhere the fetcher must not go."""


def _public(ip: str) -> bool:
    addr = ipaddress.ip_address(ip.split('%', 1)[0])
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return addr.is_global and not addr.is_multicast


def resolve_public(url: str) -> tuple[str, str, int, str]:
    """Return (scheme, host, port, ip) for a fetchable URL, or raise BlockedURL."""
    parts = urlsplit(url)
    scheme = (parts.scheme or '').lower()
    if scheme not in PORTS:
        raise BlockedURL(f'scheme not allowed: {scheme or "none"}')
    host = parts.hostname
    if not host:
        raise BlockedURL('no host')
    try:
        port = parts.port or PORTS[scheme]
    except ValueError as error:
        raise BlockedURL('invalid port') from error
    if port != PORTS[scheme]:
        raise BlockedURL(f'port not allowed: {port}')
    try:
        ipaddress.ip_address(host.split('%', 1)[0])
        literal = True
    except ValueError:
        literal = False
    if literal:  # IP literals are checked as written, never via the resolver
        if not _public(host):
            raise BlockedURL(f'{host} is not a public address')
        return scheme, host, port, host
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as error:
        raise BlockedURL(f'cannot resolve {host}') from error
    ips = list(dict.fromkeys(info[4][0] for info in infos))
    if not ips or not all(_public(ip) for ip in ips):
        raise BlockedURL(f'{host} resolves to a non-public address')
    return scheme, host, port, ips[0]


def _get(url: str):
    """One request to a checked, pinned IP. Returns the urllib3 response (not preloaded)."""
    scheme, host, port, ip = resolve_public(url)
    parts = urlsplit(url)
    path = (parts.path or '/') + (f'?{parts.query}' if parts.query else '')
    headers = {'User-Agent': _UA, 'Host': host if port == PORTS[scheme] else f'{host}:{port}',
               'Accept': 'text/html,application/xhtml+xml'}
    if scheme == 'https':
        pool = urllib3.HTTPSConnectionPool(ip, port, timeout=TIMEOUT, retries=False, cert_reqs='CERT_REQUIRED',
                                           ca_certs=certifi.where(), server_hostname=host, assert_hostname=host)
    else:
        pool = urllib3.HTTPConnectionPool(ip, port, timeout=TIMEOUT, retries=False)
    return pool.urlopen('GET', path, headers=headers, redirect=False, preload_content=False)


def fetch_html(url: str) -> str | bytes | None:
    """Follow up to MAX_REDIRECTS checked redirects and return the HTML (None if not HTML)."""
    for _ in range(MAX_REDIRECTS + 1):
        r = _get(url)
        try:
            if r.status in (301, 302, 303, 307, 308) and r.headers.get('location'):
                url = urljoin(url, r.headers['location'])
                continue
            if r.status != 200 or 'html' not in r.headers.get('content-type', ''):
                return None
            body = r.read(MAX_BYTES + 1, decode_content=True)
            if len(body) > MAX_BYTES:
                body = body[:MAX_BYTES]
            charset = r.headers.get('content-type', '').lower().partition('charset=')[2].split(';')[0].strip()
            if charset:
                try:
                    return body.decode(charset, errors='replace')
                except LookupError:
                    pass
            return body  # trafilatura detects the encoding itself
        finally:
            r.release_conn()
    raise BlockedURL('too many redirects')


def fetch_text(url: str, max_chars: int) -> tuple[str | None, str | None]:
    """Return (body_text, description). Either may be None on failure."""
    try:
        html = fetch_html(url)
    except BlockedURL as e:
        log.info("fetch blocked %s: %s", url, e)
        return None, None
    except (urllib3.exceptions.HTTPError, OSError) as e:
        log.debug("fetch failed %s: %s", url, e)
        return None, None
    if not html:
        return None, None
    body = trafilatura.extract(html, include_comments=False, include_tables=False)
    meta = trafilatura.extract_metadata(html)
    desc = getattr(meta, "description", None) if meta else None
    if body and len(body) > max_chars:
        body = body[:max_chars]
    return body, desc
