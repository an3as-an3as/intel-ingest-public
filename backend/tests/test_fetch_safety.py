"""Article fetching must never reach internal addresses (SSRF), including via redirects or DNS."""
import socket
import unittest
from unittest.mock import MagicMock, patch

from app.pipeline import extract
from app.pipeline.extract import BlockedURL, fetch_text, resolve_public

PUBLIC = '93.184.216.34'


def dns(*ips):
    return lambda host, port, **kw: [(socket.AF_INET6 if ':' in ip else socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, port)) for ip in ips]


def response(status=200, headers=None, body=b''):
    r = MagicMock()
    r.status = status
    r.headers = {'content-type': 'text/html; charset=utf-8', **(headers or {})}
    r.read.side_effect = lambda n=None, decode_content=True: body[:n] if n else body
    return r


class ResolveTests(unittest.TestCase):
    def test_internal_targets_are_blocked(self):
        for url in ['http://169.254.169.254/latest/meta-data/', 'http://127.0.0.1/', 'http://10.0.0.5/',
                    'http://192.168.1.1/', 'http://172.17.0.1/', 'http://[::1]/', 'http://[::ffff:127.0.0.1]/',
                    'http://[fe80::1]/', 'http://0.0.0.0/', 'http://100.64.0.1/']:
            with self.subTest(url=url), self.assertRaises(BlockedURL):
                resolve_public(url)

    def test_names_resolving_to_internal_addresses_are_blocked(self):
        with patch('socket.getaddrinfo', dns('127.0.0.1')), self.assertRaises(BlockedURL):
            resolve_public('http://localhost/')
        # One internal address among public ones is enough to refuse (no partial trust).
        with patch('socket.getaddrinfo', dns(PUBLIC, '10.1.2.3')), self.assertRaises(BlockedURL):
            resolve_public('https://news.example/')

    def test_schemes_and_ports(self):
        for url in ['file:///etc/passwd', 'ftp://news.example/', 'gopher://x/', 'https://news.example:8443/',
                    'http://news.example:6379/', 'http:///nohost']:
            with self.subTest(url=url), patch('socket.getaddrinfo', dns(PUBLIC)), self.assertRaises(BlockedURL):
                resolve_public(url)

    def test_public_host_is_allowed(self):
        with patch('socket.getaddrinfo', dns(PUBLIC)):
            self.assertEqual(resolve_public('https://news.example/a'), ('https', 'news.example', 443, PUBLIC))
            self.assertEqual(resolve_public('http://news.example:80/a'), ('http', 'news.example', 80, PUBLIC))


class FetchTests(unittest.TestCase):
    def test_connects_to_checked_ip_and_verifies_tls_for_hostname(self):
        page = b'<html><head><meta name="description" content="d"></head><body><article><p>' + b'Real reporting. ' * 40 + b'</p></article></body></html>'
        pool = MagicMock()
        pool.urlopen.return_value = response(body=page)
        with patch('socket.getaddrinfo', dns(PUBLIC)), \
                patch.object(extract.urllib3, 'HTTPSConnectionPool', return_value=pool) as https:
            body, desc = fetch_text('https://news.example/story?id=1', 1000)
        args, kwargs = https.call_args
        self.assertEqual(args[:2], (PUBLIC, 443))
        self.assertEqual((kwargs['server_hostname'], kwargs['assert_hostname'], kwargs['cert_reqs']),
                         ('news.example', 'news.example', 'CERT_REQUIRED'))
        self.assertEqual(pool.urlopen.call_args.args, ('GET', '/story?id=1'))
        self.assertEqual(pool.urlopen.call_args.kwargs['headers']['Host'], 'news.example')
        self.assertFalse(pool.urlopen.call_args.kwargs['redirect'])
        self.assertIn('Real reporting.', body)

    def test_redirect_into_internal_network_is_blocked(self):
        pool = MagicMock()
        pool.urlopen.return_value = response(302, {'location': 'http://169.254.169.254/latest/meta-data/'})
        with patch('socket.getaddrinfo', dns(PUBLIC)), \
                patch.object(extract.urllib3, 'HTTPSConnectionPool', return_value=pool), \
                patch.object(extract.urllib3, 'HTTPConnectionPool') as plain:
            self.assertEqual(fetch_text('https://news.example/a', 1000), (None, None))
        plain.assert_not_called()

    def test_dns_rebinding_on_redirect_is_blocked(self):
        answers = iter([[(socket.AF_INET, socket.SOCK_STREAM, 6, '', (PUBLIC, 443))],
                        [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('127.0.0.1', 443))]])
        pool = MagicMock()
        pool.urlopen.return_value = response(301, {'location': '/next'})
        with patch('socket.getaddrinfo', lambda *a, **k: next(answers)), \
                patch.object(extract.urllib3, 'HTTPSConnectionPool', return_value=pool) as https:
            self.assertEqual(fetch_text('https://news.example/a', 1000), (None, None))
        self.assertEqual(https.call_count, 1)

    def test_redirect_loop_and_non_html_and_size_cap(self):
        pool = MagicMock()
        pool.urlopen.return_value = response(302, {'location': '/again'})
        with patch('socket.getaddrinfo', dns(PUBLIC)), patch.object(extract.urllib3, 'HTTPSConnectionPool', return_value=pool):
            self.assertEqual(fetch_text('https://news.example/a', 1000), (None, None))
        self.assertEqual(pool.urlopen.call_count, extract.MAX_REDIRECTS + 1)
        pool.urlopen.return_value = response(headers={'content-type': 'application/pdf'})
        with patch('socket.getaddrinfo', dns(PUBLIC)), patch.object(extract.urllib3, 'HTTPSConnectionPool', return_value=pool):
            self.assertEqual(fetch_text('https://news.example/a', 1000), (None, None))
        big = response(body=b'x' * (extract.MAX_BYTES + 100))
        pool.urlopen.return_value = big
        with patch('socket.getaddrinfo', dns(PUBLIC)), patch.object(extract.urllib3, 'HTTPSConnectionPool', return_value=pool):
            html = extract.fetch_html('https://news.example/a')
        self.assertEqual(len(html), extract.MAX_BYTES)
        big.read.assert_called_with(extract.MAX_BYTES + 1, decode_content=True)


if __name__ == '__main__':
    unittest.main()
