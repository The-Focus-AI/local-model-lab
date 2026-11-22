#!/usr/bin/env python3
"""Lightweight HTTP server and loopback proxy for scripts/chat-harness.html.

Serves the single-file HTML/JS test harness over http://127.0.0.1:<port>/ and
proxies /proxy/<target-port>/<path> to 127.0.0.1:<target-port>/<path> so browser
requests stay same-origin (avoiding CORS rejections from MTPLX, Ollama, etc.).
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import re
import sys
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HARNESS_PATH = Path(__file__).resolve().parent / "chat-harness.html"
HTML_PATHS = {"/", "/ui", "/chat-harness.html"}
PROXY_RE = re.compile(r"^/proxy/([0-9]{1,5})(/.*)?$")
HOP_BY_HOP = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
    }
)


class HarnessServer(ThreadingHTTPServer):
    """Threaded HTTP server configured for fast local restarts."""

    allow_reuse_address = True
    daemon_threads = True


class HarnessHandler(BaseHTTPRequestHandler):
    """Serve scripts/chat-harness.html and proxy /proxy/<port>/... to 127.0.0.1."""

    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        if PROXY_RE.match(parsed.path):
            self._handle_proxy("GET", parsed)
            return
        if parsed.path not in HTML_PATHS:
            self._send_text(HTTPStatus.NOT_FOUND, "Not Found\n")
            return
        if not HARNESS_PATH.is_file():
            self._send_text(
                HTTPStatus.NOT_FOUND, f"Harness not found: {HARNESS_PATH}\n"
            )
            return

        html = HARNESS_PATH.read_text(encoding="utf-8")
        marker = "<script>window.__LAB_PROXY__ = true;</script>"
        if "</head>" in html:
            html = html.replace("</head>", f"  {marker}\n</head>", 1)
        payload = html.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        if PROXY_RE.match(parsed.path):
            self._handle_proxy("POST", parsed)
            return
        self._send_text(HTTPStatus.NOT_FOUND, "Not Found\n")

    def _handle_proxy(self, method: str, parsed: urllib.parse.SplitResult) -> None:
        match = PROXY_RE.match(parsed.path)
        assert match is not None
        port = int(match.group(1))
        if not 1 <= port <= 65535:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": {"message": "Invalid port"}})
            return

        target_path = match.group(2) or "/"
        if parsed.query:
            target_path = f"{target_path}?{parsed.query}"

        req_body = b""
        content_len = self.headers.get("Content-Length")
        if content_len:
            try:
                req_body = self.rfile.read(int(content_len))
            except ValueError:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": {"message": "Invalid Content-Length"}},
                )
                return

        fwd_headers = {}
        for name in ("Content-Type", "Accept", "Authorization"):
            val = self.headers.get(name)
            if val:
                fwd_headers[name] = val

        timeout_s = 10 if method == "GET" else 1800
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout_s)
        try:
            conn.request(method, target_path, body=req_body or None, headers=fwd_headers)
            resp = conn.getresponse()
        except Exception as exc:
            conn.close()
            self._send_json(
                HTTPStatus.BAD_GATEWAY,
                {"error": {"message": f"127.0.0.1:{port} unreachable: {exc}"}},
            )
            return

        try:
            self.send_response(resp.status, resp.reason)
            for k, v in resp.getheaders():
                kl = k.lower()
                if kl in HOP_BY_HOP or kl == "content-length":
                    continue
                self.send_header(k, v)
            if resp.length is not None:
                self.send_header("Content-Length", str(resp.length))
            else:
                self.send_header("Connection", "close")
                self.close_connection = True
            self.send_header("Cache-Control", "no-store")
            self.end_headers()

            read_fn = getattr(resp, "read1", resp.read)
            while True:
                chunk = read_fn(4096)
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        finally:
            conn.close()

    def _send_json(self, status: HTTPStatus, data: dict) -> None:
        payload = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def _send_text(self, status: HTTPStatus, text: str) -> None:
        payload = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Start the local HTML/JS chat client."
    )
    parser.add_argument(
        "positional_port",
        nargs="?",
        type=int,
        help="Optional port (defaults to 8088 or CHAT_PORT)",
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("CHAT_HOST", "127.0.0.1"),
        help="Host interface to bind (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="Port to listen on (default: 8088 or CHAT_PORT)",
    )
    parser.add_argument(
        "--open",
        action="store_true",
        help="Open the chat client URL in the default browser",
    )
    return parser.parse_args(argv)


def main() -> int:
    args = parse_args()
    default_port = int(os.environ.get("CHAT_PORT", "8088"))
    port = (
        args.port
        if args.port is not None
        else (args.positional_port if args.positional_port is not None else default_port)
    )

    server = HarnessServer((args.host, port), HarnessHandler)
    url = f"http://{args.host}:{port}/"
    print(f"Chat client listening at {url} (Ctrl+C to stop)", flush=True)
    if args.open:
        webbrowser.open(url)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.", flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
