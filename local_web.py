"""Loopback-only transport for the shared booking controller."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socket
import threading
import time


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False
    allow_reuse_address = False

    def __init__(self, *args):
        self._workers = threading.BoundedSemaphore(16)
        super().__init__(*args)

    def process_request(self, request, client_address):
        if not self._workers.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._workers.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._workers.release()

    def handle_error(self, _request, _client_address):
        # Transport failures carry no application diagnostics to stderr.
        pass

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(5)
        return connection, address


class LocalWeb:
    """Serve built assets and dispatch JSON requests on a random loopback port.

    ``submit`` runs on HTTP worker threads and must marshal controller work to
    its owning thread. It should impose its own controller response deadline.
    ``close`` stops accepting requests and can safely be called repeatedly.
    """

    MAX_BODY = 65536
    CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
           "img-src 'self' data:; font-src 'self'; connect-src 'self'; "
           "base-uri 'none'; form-action 'none'; frame-ancestors 'none'; object-src 'none'")

    def __init__(self, assets: Path, submit):
        root = Path(assets).resolve(strict=True)
        self._files = {}
        index = root / 'index.html'
        if not index.is_file() or index.is_symlink():
            raise ValueError('网页资源缺少 index.html')
        self._files['/'] = (index.read_bytes(), 'text/html; charset=utf-8')
        self._files['/index.html'] = self._files['/']
        asset_dir = root / 'assets'
        content_types = {'.js': 'text/javascript; charset=utf-8',
                         '.css': 'text/css; charset=utf-8', '.png': 'image/png',
                         '.svg': 'image/svg+xml', '.webp': 'image/webp',
                         '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.ico': 'image/x-icon'}
        if asset_dir.is_dir() and not asset_dir.is_symlink():
            for file in asset_dir.iterdir():
                if (file.is_file() and not file.is_symlink() and
                        file.suffix in content_types and file.resolve().parent == asset_dir):
                    self._files['/assets/' + file.name] = (
                        file.read_bytes(), content_types[file.suffix])
        self._submit = submit
        self._closed = False
        self._close_lock = threading.Lock()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'
            server_version = 'Fitness'
            sys_version = ''

            def log_message(self, *_args):
                pass

            def send_error(self, code, message=None, explain=None):
                # Never reflect request paths or header contents in errors.
                self.reply(code)

            def reply(self, code, body=b'', content_type='text/plain; charset=utf-8'):
                self.close_connection = True
                self.send_response(code)
                for key, value in {
                    'Content-Type': content_type, 'Content-Length': str(len(body)),
                    'Connection': 'close', 'Cache-Control': 'no-store',
                    'X-Content-Type-Options': 'nosniff', 'X-Frame-Options': 'DENY',
                    'Content-Security-Policy': owner.CSP,
                    'Referrer-Policy': 'no-referrer',
                    'Cross-Origin-Resource-Policy': 'same-origin',
                    'Cross-Origin-Opener-Policy': 'same-origin',
                    'Permissions-Policy': 'camera=(), microphone=(), geolocation=()',
                }.items():
                    self.send_header(key, value)
                self.end_headers()
                if self.command != 'HEAD':
                    try:
                        self.wfile.write(body)
                    except (BrokenPipeError, ConnectionResetError, TimeoutError):
                        pass
                if self.command == 'POST' and code >= 400:
                    self.discard_rejected_body()

            def single(self, header):
                values = self.headers.get_all(header, [])
                return values[0] if len(values) == 1 else None

            def discard_rejected_body(self):
                # Closing a Windows socket with an unread request body can
                # discard the response with a reset. Send the response and FIN
                # first, then consume only a bounded amount for a short period.
                # No discarded bytes are parsed or dispatched to the controller.
                try:
                    self.wfile.flush()
                    self.connection.shutdown(socket.SHUT_WR)
                    headers = getattr(self, 'headers', None)
                    lengths = (headers.get_all('Content-Length', [])
                               if headers and not headers.get_all('Transfer-Encoding') else [])
                    length = lengths[0] if len(lengths) == 1 else ''
                    # Ambiguous framing is rejected already. Bound its cleanup
                    # without trusting either duplicate lengths or chunked data.
                    size = (int(length) if length.isascii() and length.isdigit()
                            and len(length) < 9 else 256 * 1024)
                    remaining = max(0, min(size - getattr(self, '_body_read', 0), 256 * 1024))
                    deadline = time.monotonic() + 0.25
                    while remaining:
                        timeout = deadline - time.monotonic()
                        if timeout <= 0:
                            break
                        self.connection.settimeout(timeout)
                        chunk = self.rfile.read1(min(8192, remaining))
                        if not chunk:
                            break
                        remaining -= len(chunk)
                except OSError:
                    pass

            def allowed(self):
                if (self.client_address[0] != '127.0.0.1' or
                        self.single('Host') != owner._host):
                    self.reply(403)
                    return False
                site = self.single('Sec-Fetch-Site')
                dest = self.single('Sec-Fetch-Dest')
                if (any(len(self.headers.get_all(key, [])) > 1
                        for key in ('Sec-Fetch-Site', 'Sec-Fetch-Dest')) or
                        site not in (None, 'none', 'same-origin') or
                        dest in ('iframe', 'frame', 'embed', 'object') or
                        (self.headers.get_all('Origin') and self.single('Origin') != owner.origin)):
                    self.reply(403)
                    return False
                return True

            def do_GET(self):
                if not self.allowed():
                    return
                # BaseHTTPRequestHandler normalizes a leading // for browser
                # redirect safety. It is outside this server's exact asset map.
                target = self.requestline.split(' ')[1]
                resource = owner._files.get(target)
                if resource is None:
                    self.reply(404)
                else:
                    self.reply(200, *resource)

            def do_HEAD(self):
                self.do_GET()

            def do_POST(self):
                if not self.allowed():
                    return
                if self.path != '/api/request':
                    self.reply(404)
                    return
                if (self.single('Origin') != owner.origin or
                        self.single('X-Fitness-Client') != 'browser'):
                    self.reply(403)
                    return
                content_type = self.single('Content-Type') or ''
                if content_type.lower().replace(' ', '') not in (
                        'application/json', 'application/json;charset=utf-8'):
                    self.reply(415)
                    return
                length = self.single('Content-Length')
                if (self.headers.get_all('Transfer-Encoding') or not length or
                        not length.isascii() or not length.isdigit()):
                    self.reply(400)
                    return
                size = int(length) if len(length) < 9 else owner.MAX_BODY + 1
                if not 0 < size <= owner.MAX_BODY:
                    self.reply(413)
                    return
                try:
                    raw = self.rfile.read(size)
                    self._body_read = len(raw)
                    if len(raw) != size:
                        self.reply(400)
                        return
                    def invalid_constant(_value):
                        raise ValueError('invalid JSON constant')
                    def unique_object(pairs):
                        result = {}
                        for key, value in pairs:
                            if key in result:
                                raise ValueError('duplicate JSON key')
                            result[key] = value
                        return result
                    payload = json.loads(raw.decode('utf-8'), parse_constant=invalid_constant,
                                         object_pairs_hook=unique_object)
                except (UnicodeError, ValueError, TimeoutError, RecursionError):
                    self.reply(400)
                    return
                if not isinstance(payload, dict):
                    self.reply(400)
                    return
                try:
                    result = owner._submit(payload)
                    if not isinstance(result, dict):
                        raise ValueError('invalid response')
                    encoded = json.dumps(result, ensure_ascii=False, allow_nan=False).encode('utf-8')
                except Exception:
                    self.reply(503, b'{"error":"Local service unavailable"}', 'application/json; charset=utf-8')
                    return
                self.reply(200, encoded, 'application/json; charset=utf-8')

            def do_OPTIONS(self):
                self.reply(405)

        self._server = _Server(('127.0.0.1', 0), Handler)
        self._host = '127.0.0.1:' + str(self._server.server_port)
        self.origin = 'http://' + self._host
        self.url = self.origin + '/'
        self._thread = threading.Thread(target=self._server.serve_forever,
                                        name='Fitness-local-web', daemon=True)
        self._thread.start()

    def close(self):
        with self._close_lock:
            if self._closed:
                return
            self._closed = True
            self._server.shutdown()
            self._server.server_close()
        if threading.current_thread() is not self._thread:
            self._thread.join(timeout=2)
