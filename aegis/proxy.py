"""Telemetry proxy: puts AEGIS in front of any HTTP service without changing its code.

  python -m aegis proxy --porta 8080 --destino 3000 --logs logs/acesso.jsonl

Clients talk to the proxy port; every request is forwarded to the service on the target port and one
JSON line is written per request (ts, method, path, status, latency_ms and, for HTTP 5xx, the start of
the response body as the error message). That log is the input of `learn` and `watch`.
"""
from __future__ import annotations

import http.client
import json
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HOP_BY_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
              "transfer-encoding", "upgrade", "content-length"}
MAX_BODY = 32 * 1024 * 1024


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _forward(self):
        proxy = self.server.proxy
        t0 = time.perf_counter()
        status, error, payload, headers = 502, None, b"", []
        try:
            size = int(self.headers.get("Content-Length") or 0)
            if not 0 <= size <= MAX_BODY:
                raise ValueError("corpo da requisição grande demais")
            body = self.rfile.read(size) if size else None
            conn = http.client.HTTPConnection(proxy.target_host, proxy.target_port, timeout=proxy.timeout)
            try:
                forward = {k: v for k, v in self.headers.items() if k.lower() not in HOP_BY_HOP}
                forward["Host"] = f"{proxy.target_host}:{proxy.target_port}"
                conn.request(self.command, self.path, body=body, headers=forward)
                response = conn.getresponse()
                status, payload = response.status, response.read()
                headers = [(k, v) for k, v in response.getheaders() if k.lower() not in HOP_BY_HOP]
            finally:
                conn.close()
            if status >= 500:
                text = payload[:400].decode("utf-8", "replace").strip()
                error = f"HTTP {status}: {' '.join(text.split())[:200]}" if text else f"HTTP {status}"
        except (OSError, http.client.HTTPException, ValueError) as exc:
            error = f"proxy: serviço indisponível ({type(exc).__name__}: {exc})"[:200]
            payload = json.dumps({"erro": "serviço indisponível no AEGIS proxy"}).encode()
            headers = [("Content-Type", "application/json")]
        latency = (time.perf_counter() - t0) * 1000
        try:
            self.send_response(status)
            for key, value in headers:
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(payload)
        except OSError:
            pass
        proxy.record(self.command, self.path, status, latency, error)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = _forward

    def log_message(self, *args):
        pass


class TelemetryProxy:
    """Reverse proxy that appends one JSON line per request to `log_path`.

    `paused` skips logging (used while the service restarts, so a planned restart is not an incident)."""

    def __init__(self, listen_port: int, target_port: int, log_path, target_host="127.0.0.1", timeout=30.0):
        self.target_host, self.target_port, self.timeout = target_host, target_port, timeout
        self.log_path = Path(log_path)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.paused = False
        self.requests = 0
        self._lock = threading.Lock()
        self.server = ThreadingHTTPServer(("127.0.0.1", listen_port), _Handler)
        self.server.daemon_threads = True
        self.server.proxy = self
        self.port = self.server.server_port
        self._thread = None

    def record(self, method, path, status, latency_ms, error=None):
        if self.paused:
            return
        entry = {"ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), "method": method,
                 "path": path, "status": status, "latency_ms": round(latency_ms, 3)}
        if error:
            entry["error"] = error
        with self._lock, self.log_path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(entry, ensure_ascii=False) + "\n")
            self.requests += 1

    def start(self):
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def serve_forever(self):
        self.server.serve_forever()

    def close(self):
        if self._thread is not None:
            self.server.shutdown()
            self._thread.join()
            self._thread = None
        self.server.server_close()
