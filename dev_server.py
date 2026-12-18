"""Loopback-only frontend server for the AutoDoctor team demo.

The browser calls /api on this server. Only this process reads the local API_KEY
and forwards it to the backend through the existing SSH tunnel.
"""

import argparse
import http.client
import json
import os
import re
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values


ROOT = Path(__file__).resolve().parent
MAX_BODY_BYTES = 21 * 1024 * 1024
UUID = r"[0-9a-fA-F-]{36}"
VEHICLE = r"[A-Za-z0-9_-]{1,64}"
ROUTES = {
    "GET": (
        re.compile(r"/api/health"),
        re.compile(rf"/api/analyses/{UUID}"),
        re.compile(rf"/api/vehicles/{VEHICLE}/analyses"),
    ),
    "POST": (re.compile(r"/api/uploads"), re.compile(r"/api/analyses"), re.compile(r"/api/triage"),
             re.compile(rf"/api/analyses/{UUID}/baseline")),
    "PUT": (re.compile(rf"/api/uploads/{UUID}/content"),),
}


def make_handler(api_key: str, backend_port: int = 8000):
    class DemoHandler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(ROOT / "dist"), **kwargs)

        def do_GET(self):
            if urlsplit(self.path).path.startswith("/api/"):
                self.proxy("GET")
            else:
                super().do_GET()

        def do_POST(self):
            self.proxy("POST")

        def do_PUT(self):
            self.proxy("PUT")

        def json_error(self, status: int, detail: str):
            body = json.dumps({"detail": detail}).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def proxy(self, method: str):
            parsed = urlsplit(self.path)
            if not any(route.fullmatch(parsed.path) for route in ROUTES.get(method, ())):
                return self.json_error(404, "NOT_FOUND")
            port = self.server.server_port
            allowed_origins = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
            allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
            if self.headers.get("Host") not in allowed_hosts:
                return self.json_error(403, "INVALID_HOST")
            origin = self.headers.get("Origin")
            if origin and origin not in allowed_origins:
                return self.json_error(403, "INVALID_ORIGIN")
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return self.json_error(400, "INVALID_CONTENT_LENGTH")
            if length < 0 or length > MAX_BODY_BYTES:
                return self.json_error(413, "REQUEST_TOO_LARGE")
            if method in {"POST", "PUT"} and not length:
                return self.json_error(411, "CONTENT_LENGTH_REQUIRED")

            body = self.rfile.read(length) if length else None
            path = parsed.path.removeprefix("/api")
            if parsed.query:
                path += "?" + parsed.query
            headers = {"X-API-Key": api_key}
            if self.headers.get("Content-Type"):
                headers["Content-Type"] = self.headers["Content-Type"]
            connection = http.client.HTTPConnection("127.0.0.1", backend_port, timeout=30)
            try:
                connection.request(method, path, body=body, headers=headers)
                response = connection.getresponse()
                content = response.read(MAX_BODY_BYTES + 1)
                if len(content) > MAX_BODY_BYTES:
                    return self.json_error(502, "BACKEND_RESPONSE_TOO_LARGE")
                self.send_response(response.status)
                self.send_header("Content-Type", response.getheader("Content-Type", "application/json"))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)
            except (OSError, http.client.HTTPException):
                self.json_error(502, "BACKEND_UNAVAILABLE")
            finally:
                connection.close()

    return DemoHandler


def main():
    parser = argparse.ArgumentParser(description="Run the loopback-only AutoDoctor demo frontend")
    parser.add_argument("--port", type=int, default=3000)
    parser.add_argument("--backend-port", type=int, default=8000)
    args = parser.parse_args()
    key = os.environ.get("API_KEY") or dotenv_values(ROOT / "backend" / ".env").get("API_KEY")
    if not key:
        parser.error("API_KEY가 필요합니다. PC의 backend/.env에 EC2 백엔드와 같은 값을 설정하세요.")
    with ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(key, args.backend_port)) as server:
        print(f"AutoDoctor demo: http://127.0.0.1:{args.port} (API proxy -> 127.0.0.1:{args.backend_port})")
        server.serve_forever()


if __name__ == "__main__":
    main()
