import http.client
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from dev_server import make_handler


class BackendHandler(BaseHTTPRequestHandler):
    calls = []

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.calls.append((self.path, self.headers.get("X-API-Key"), body))
        result = b'{"uploadId":"test-upload"}'
        self.send_response(201)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(result)))
        self.end_headers()
        self.wfile.write(result)

    def log_message(self, *_args):
        pass


class DemoServerTest(unittest.TestCase):
    def setUp(self):
        BackendHandler.calls = []
        self.backend = ThreadingHTTPServer(("127.0.0.1", 0), BackendHandler)
        self.frontend = ThreadingHTTPServer(
            ("127.0.0.1", 0), make_handler("server-only-test-key", self.backend.server_port)
        )
        self.threads = [
            threading.Thread(target=server.serve_forever, daemon=True)
            for server in (self.backend, self.frontend)
        ]
        for thread in self.threads:
            thread.start()

    def tearDown(self):
        for server in (self.frontend, self.backend):
            server.shutdown()
            server.server_close()
        for thread in self.threads:
            thread.join(timeout=2)

    def request(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.frontend.server_port)
        try:
            connection.request(method, path, body=body, headers=headers or {})
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def test_api_key_stays_on_server_and_is_added_only_upstream(self):
        origin = f"http://127.0.0.1:{self.frontend.server_port}"
        body = b'{"filename":"record.wav","contentType":"audio/wav"}'
        status, response = self.request(
            "POST", "/api/uploads", body,
            {"Origin": origin, "Content-Type": "application/json"},
        )
        self.assertEqual(status, 201)
        self.assertEqual(json.loads(response)["uploadId"], "test-upload")
        self.assertEqual(BackendHandler.calls, [("/uploads", "server-only-test-key", body)])

        status, html = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertNotIn(b"server-only-test-key", html)
        self.assertNotIn(b'id="api-key"', html)

    def test_foreign_origin_cannot_use_api_proxy(self):
        status, response = self.request(
            "POST", "/api/uploads", b"{}",
            {"Origin": "https://another-site.example", "Content-Type": "application/json"},
        )
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(response)["detail"], "INVALID_ORIGIN")
        self.assertEqual(BackendHandler.calls, [])


if __name__ == "__main__":
    unittest.main()
