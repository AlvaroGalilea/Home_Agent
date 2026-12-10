"""Endpoint HTTP mínimo en $PORT: Homedroid enlaza el despliegue a ese puerto."""

import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import __version__
from .storage import STATUS_AVAILABLE, STATUS_ERROR, Storage

log = logging.getLogger(__name__)


def status_payload(storage: Storage, started_at: float) -> dict:
    events = storage.list_events()
    active = [e for e in events if e.enabled]
    return {
        "status": "ok",
        "version": __version__,
        "uptime_seconds": int(time.time() - started_at),
        "events": len(events),
        "active": len(active),
        "available": sum(1 for e in active if e.status == STATUS_AVAILABLE),
        "errors": sum(1 for e in active if e.status == STATUS_ERROR),
    }


def start_status_server(storage: Storage, host: str, port: int) -> ThreadingHTTPServer:
    started_at = time.time()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.split("?")[0] not in ("/", "/health"):
                self.send_error(404)
                return
            body = json.dumps(status_payload(storage, started_at)).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):
            log.debug("http: " + fmt, *args)

    server = ThreadingHTTPServer((host, port), Handler)
    threading.Thread(target=server.serve_forever, name="status-http", daemon=True).start()
    log.info("Estado disponible en http://%s:%s/health", host, server.server_port)
    return server
