import json
import logging
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional

from config.settings import settings


logger = logging.getLogger("bot.extension_bridge")


class _BridgeState:
    def __init__(self) -> None:
        self.condition = threading.Condition()
        self.job: Optional[Dict[str, Any]] = None
        self.result: Optional[Dict[str, Any]] = None
        self.delivered_at = 0.0
        self.last_extension_seen = 0.0


class _BridgeServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, handler, state: _BridgeState):
        super().__init__(address, handler)
        self.state = state


class _BridgeHandler(BaseHTTPRequestHandler):
    server_version = "AmazonBusinessBridge/1.0"

    def log_message(self, _format, *_args):
        return

    def _allowed_origin(self) -> bool:
        origin = self.headers.get("Origin", "")
        return not origin or origin.startswith("chrome-extension://")

    def _send_json(self, status: int, payload: Dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        origin = self.headers.get("Origin", "")
        if origin.startswith("chrome-extension://"):
            self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self._allowed_origin():
            self._send_json(403, {"error": "Extension origin required"})
            return

        state = self.server.state
        if self.path == "/health":
            with state.condition:
                state.last_extension_seen = time.monotonic()
                waiting = state.job is not None
            self._send_json(200, {"status": "ready", "job_waiting": waiting})
            return

        if self.path == "/job":
            with state.condition:
                state.last_extension_seen = time.monotonic()
                # Redeliver after 20 seconds if a service worker accepted a job
                # and was suspended before it could return the result.
                can_deliver = state.job is not None and (
                    not state.delivered_at
                    or time.monotonic() - state.delivered_at >= 20.0
                )
                if can_deliver:
                    state.delivered_at = time.monotonic()
                    job = dict(state.job)
                else:
                    job = None
            if job is None:
                self.send_response(204)
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
            else:
                self._send_json(200, job)
            return

        self._send_json(404, {"error": "Not found"})

    def do_OPTIONS(self):
        if not self._allowed_origin():
            self._send_json(403, {"error": "Extension origin required"})
            return
        origin = self.headers.get("Origin", "")
        self.send_response(204)
        if origin.startswith("chrome-extension://"):
            self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Max-Age", "600")
        self.end_headers()

    def do_POST(self):
        if not self._allowed_origin() or self.path != "/result":
            self._send_json(403, {"error": "Extension origin required"})
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > 1_000_000:
            self._send_json(400, {"error": "Invalid result size"})
            return

        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, {"error": "Invalid JSON"})
            return

        state = self.server.state
        with state.condition:
            expected_id = state.job.get("id") if state.job else None
            if not expected_id or payload.get("id") != expected_id:
                self._send_json(409, {"error": "No matching active job"})
                return
            result = payload.get("result")
            if not isinstance(result, dict):
                self._send_json(400, {"error": "Result must be an object"})
                return
            state.result = result
            state.job = None
            state.delivered_at = 0.0
            state.last_extension_seen = time.monotonic()
            state.condition.notify_all()

        self._send_json(200, {"status": "accepted"})


class ExtensionBridgeSession:
    """Loopback bridge between Python and the unpacked Profile 1 extension."""

    def __init__(self, host: str = None, port: int = None, timeout: int = None):
        self.host = host if host is not None else settings.BUSINESS_EXTENSION_HOST
        self.port = port if port is not None else settings.BUSINESS_EXTENSION_PORT
        self.timeout = timeout if timeout is not None else settings.BUSINESS_EXTENSION_TIMEOUT
        self.state = _BridgeState()
        self.server: Optional[_BridgeServer] = None
        self.thread: Optional[threading.Thread] = None

    def start(self):
        if self.host not in ("127.0.0.1", "localhost"):
            raise ValueError("The extension bridge must bind only to localhost")
        self.server = _BridgeServer((self.host, self.port), _BridgeHandler, self.state)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(
            target=self.server.serve_forever,
            name="amazon-business-extension-bridge",
            daemon=True,
        )
        self.thread.start()
        logger.info(
            "Profile 1 extension bridge listening on http://%s:%s",
            self.host,
            self.port,
        )
        return self

    def submit_scrape(
        self,
        asin: str,
        url: str,
        zip_code: str = "77713",
        max_quantity: int = 30,
    ) -> Dict[str, Any]:
        job = {
            "id": uuid.uuid4().hex,
            "type": "SCRAPE_AMAZON_BUSINESS",
            "asin": asin,
            "url": url,
            "zip_code": zip_code,
            "max_quantity": max(1, min(30, int(max_quantity))),
        }
        return self._submit_job(job, f"ASIN {asin}", "Profile 1 extension")

    def submit_source_stock(self, item_number: str) -> Dict[str, Any]:
        raw_val = str(item_number or "").strip()
        is_url = bool(raw_val.startswith("http://") or raw_val.startswith("https://"))
        base_portal = getattr(settings, "SOURCE_PORTAL_URL", "https://www.spradvantage.com/")
        job = {
            "id": uuid.uuid4().hex,
            "type": "SCRAPE_SPR_STOCK",
            "item_number": raw_val.upper() if not is_url else "",
            "item_url": raw_val if is_url else "",
            "url": raw_val if is_url else base_portal,
            "direct_url": is_url,
        }
        return self._submit_job(
            job, f"source item {raw_val}", "Source Stock Bridge extension"
        )

    def _submit_job(self, job, subject, extension_label) -> Dict[str, Any]:
        if not self.server:
            raise RuntimeError("Extension bridge is not running")

        deadline = time.monotonic() + self.timeout
        with self.state.condition:
            if self.state.job is not None:
                raise RuntimeError("Another extension scrape is already active")
            self.state.job = job
            self.state.result = None
            self.state.delivered_at = 0.0
            self.state.condition.notify_all()
            logger.info("Waiting for %s to process %s...", extension_label, subject)

            while self.state.result is None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    seen = self.state.last_extension_seen > 0
                    self.state.job = None
                    self.state.delivered_at = 0.0
                    if not seen:
                        raise TimeoutError(
                            f"{extension_label} did not connect. Keep its Chrome profile "
                            "open and confirm the unpacked extension is enabled."
                        )
                    raise TimeoutError(
                        f"{extension_label} did not finish {subject} within {self.timeout} seconds"
                    )
                self.state.condition.wait(timeout=min(remaining, 2.0))

            result = self.state.result
            self.state.result = None
            return result

    def stop(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=3)
        self.thread = None
        logger.info("Profile 1 extension bridge stopped.")
