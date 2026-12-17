"""Isolated loopback transport checks. No booking controller or school HTTP."""
import http.client
import json
from pathlib import Path
import socket
import tempfile
import unittest
from urllib.parse import urlsplit

from local_web import LocalWeb


class LocalWebTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'assets').mkdir()
        (self.root / 'index.html').write_text('<html>fixture</html>', encoding='utf8')
        (self.root / 'assets' / 'app.js').write_text('/* fixture */', encoding='utf8')
        (self.root / 'assets' / 'app.css').write_text('body{}', encoding='utf8')
        (self.root / 'assets' / 'icon.png').write_bytes(b'fixture png')
        (self.root / 'secret.json').write_text('secret')
        (self.root / 'assets' / 'secret.json').write_text('secret')
        self.calls = []
        def submit(payload):
            self.calls.append(payload)
            return {'status': '合成状态'}
        self.web = LocalWeb(self.root, submit)
        self.addCleanup(self.web.close)
        self.port = urlsplit(self.web.url).port

    def request(self, method='GET', path='/', body=None, headers=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=2)
        try:
            conn.request(method, path, body, headers or {})
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            conn.close()

    def post(self, **changes):
        headers = {'Origin': self.web.origin, 'Content-Type': 'application/json',
                   'X-Fitness-Client': 'browser'}
        headers.update(changes.pop('headers', {}))
        return self.request('POST', changes.pop('path', '/api/request'),
                            changes.pop('body', '{"action":"snapshot"}'), headers)

    def test_assets_and_security_headers(self):
        for path in ('/', '/index.html', '/assets/app.js', '/assets/app.css', '/assets/icon.png'):
            with self.subTest(path=path):
                code, headers, body = self.request(path=path)
                self.assertEqual(code, 200)
                self.assertTrue(body)
                self.assertEqual(headers['Cache-Control'], 'no-store')
                self.assertEqual(headers['X-Frame-Options'], 'DENY')
                self.assertIn("frame-ancestors 'none'", headers['Content-Security-Policy'])
                self.assertNotIn('Access-Control-Allow-Origin', headers)

    def test_no_arbitrary_file_access_or_traversal(self):
        for path in ('/secret.json', '/assets/secret.json', '/assets/', '/assets/../index.html',
                     '/assets/%2e%2e/secret.json', '//index.html', '/?path=secret.json'):
            with self.subTest(path=path):
                self.assertEqual(self.request(path=path)[0], 404)

    def test_json_dispatch(self):
        code, _, body = self.post()
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body), {'status': '合成状态'})
        self.assertEqual(self.calls, [{'action': 'snapshot'}])

    def test_cross_site_and_dns_rebinding_rejected(self):
        for headers in ({'Host': 'attacker.example:' + str(self.port)},
                        {'Host': 'localhost:' + str(self.port)}, {'Origin': 'null'},
                        {'Origin': 'https://attacker.example'}, {'Sec-Fetch-Site': 'cross-site'},
                        {'Sec-Fetch-Site': 'same-site'}, {'Sec-Fetch-Dest': 'iframe'},
                        {'Sec-Fetch-Dest': 'object'}):
            with self.subTest(headers=headers):
                self.assertEqual(self.request(headers=headers)[0], 403)
        self.assertFalse(self.calls)

    def test_post_requires_origin_custom_header_json(self):
        for changes, expected in (({'Origin': ''}, 403), ({'X-Fitness-Client': ''}, 403),
                                  ({'Content-Type': 'text/plain'}, 415),
                                  ({'Origin': 'http://evil.test'}, 403),
                                  ({'Host': 'evil.test'}, 403)):
            with self.subTest(changes=changes):
                self.assertEqual(self.post(headers=changes)[0], expected)
        self.assertFalse(self.calls)

    def test_invalid_payloads_and_size(self):
        for body, expected in (('[]', 400), ('null', 400), ('{bad', 400),
                               ('{"action":NaN}', 400), ('{"action":1,"action":2}', 400),
                               ('[' * 2000 + '0' + ']' * 2000, 400),
                               ('x' * (LocalWeb.MAX_BODY + 1), 413)):
            with self.subTest(body=body[:10]):
                self.assertEqual(self.post(body=body)[0], expected)
        self.assertEqual(self.post(path='/api/other')[0], 404)
        self.assertEqual(self.request('OPTIONS', '/api/request')[0], 405)
        self.assertFalse(self.calls)

    def test_submit_failure_does_not_expose_details(self):
        def failure(_):
            raise RuntimeError('secret token')
        self.web._submit = failure
        code, _, body = self.post()
        self.assertEqual(code, 503)
        self.assertNotIn(b'secret', body)

    def test_duplicate_headers_and_chunked_rejected(self):
        raw = ('POST /api/request HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n'
               'Origin: {origin}\r\nX-Fitness-Client: browser\r\nContent-Type: application/json\r\n'
               '{extra}Content-Length: 2\r\n\r\n{{}}')
        for extra in ('Origin: http://evil.test\r\n', 'Content-Length: 2\r\n',
                      'Transfer-Encoding: chunked\r\n', 'Host: evil.test\r\n'):
            with self.subTest(extra=extra), socket.create_connection(('127.0.0.1', self.port), 2) as conn:
                conn.sendall(raw.format(port=self.port, origin=self.web.origin, extra=extra).encode())
                self.assertIn(conn.recv(2048).split(b' ')[1], (b'400', b'403'))
        self.assertFalse(self.calls)

    def test_close_is_idempotent_and_releases_listener(self):
        self.web.close()
        self.web.close()
        self.assertFalse(self.web._thread.is_alive())
        with self.assertRaises(OSError):
            socket.create_connection(('127.0.0.1', self.port), .3)

    def test_close_during_submit_preserves_accepted_response(self):
        self.web._submit = lambda _payload: (self.web.close() or {'closed': True})
        code, _, body = self.post()
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(body)['closed'])

    def test_unsupported_methods_have_nonreflecting_errors(self):
        code, headers, body = self.request('PUT', '/secret-marker')
        self.assertEqual(code, 501)
        self.assertNotIn(b'secret-marker', body)
        self.assertEqual(headers['X-Frame-Options'], 'DENY')


if __name__ == '__main__':
    unittest.main()
