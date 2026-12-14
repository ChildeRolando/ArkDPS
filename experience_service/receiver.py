"""Small loopback receiver for use behind a TLS reverse proxy. No query API."""
import sqlite3
from http.server import BaseHTTPRequestHandler, HTTPServer

from .store import FORGET, REPORTS, RULES, Rejected, database, expire, ingest, today


class Receiver(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass  # No IP, request line, identifiers, bodies or diagnostics in access logs.

    def setup(self):
        self.request.settimeout(4)
        super().setup()

    def do_POST(self):
        try:
            if self.path not in (REPORTS, FORGET):
                raise Rejected(404)
            if (self.headers.get_content_type() != 'application/json'
                    or self.headers.get('Content-Encoding') or self.headers.get('Transfer-Encoding')):
                raise Rejected(415)
            sizes = self.headers.get_all('Content-Length', [])
            if len(sizes) != 1 or len(sizes[0]) > 9 or not sizes[0].isascii() or not sizes[0].isdigit():
                raise Rejected(411)
            size = int(sizes[0])
            if size > RULES['max_bytes']:
                raise Rejected(413)
            body = self.rfile.read(size)
            if len(body) != size:
                raise Rejected()
            ingest(self.server.db, self.path, body)
            code = 204
        except Rejected as error:
            code = error.status
        except (OSError, sqlite3.Error):
            code = 503
        self.send_response_only(code)
        self.send_header('Content-Length', '0')
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()


class LocalServer(HTTPServer):
    def service_actions(self):
        if self.cleaned != today():
            with self.db:
                expire(self.db, today())
            self.cleaned = today()

    def handle_error(self, request, client_address):
        # Handler errors can contain network identifiers.
        pass


def serve(path, port):
    with database(path) as db, LocalServer(('127.0.0.1', port), Receiver) as server:
        server.db = db
        server.cleaned = None
        server.service_actions()
        print(f'Listening on loopback port {server.server_port}', flush=True)
        server.serve_forever()
