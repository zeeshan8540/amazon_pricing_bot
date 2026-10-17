import json
import logging
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional

from config.settings import settings


logger = logging.getLogger("bot.seller_extension_bridge")
CONTENT_BRIDGE_TOKEN = "seller-local-bridge-9d731f1c"


class _State:
    def __init__(self) -> None:
        self.condition = threading.Condition()
        self.job: Optional[Dict[str, Any]] = None
        self.result: Optional[Dict[str, Any]] = None
        self.delivered_at = 0.0
        self.last_seen = 0.0


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, handler, state):
        super().__init__(address, handler)
        self.state = state


class _Handler(BaseHTTPRequestHandler):
    server_version = "SellerCentralBridge/1.0"

    def log_message(self, _format, *_args):
        return

    def _origin_allowed(self):
        origin = self.headers.get("Origin", "")
        return (
            not origin
            or origin.startswith("chrome-extension://")
            or (
                origin == "https://sellercentral.amazon.com"
                and self.headers.get("X-Seller-Bridge-Token") == CONTENT_BRIDGE_TOKEN
            )
        )

    def _cors(self):
        origin = self.headers.get("Origin", "")
        if origin.startswith("chrome-extension://") or (
            origin == "https://sellercentral.amazon.com"
            and self.headers.get("X-Seller-Bridge-Token") == CONTENT_BRIDGE_TOKEN
        ):
            self.send_header("Access-Control-Allow-Origin", origin)
            # Chromium can preflight extension requests to the loopback network.
            # Explicitly approve that request or the browser blocks /job before
            # it ever reaches this server.
            if self.headers.get("Access-Control-Request-Private-Network") == "true":
                self.send_header("Access-Control-Allow-Private-Network", "true")

    def _json(self, status, value):
        body = json.dumps(value).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self._cors()
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        if not self._origin_allowed():
            self._json(403, {"error": "Extension origin required"})
            return
        self.send_response(204)
        self._cors()
        self.send_header(
            "Access-Control-Allow-Headers",
            "Content-Type, X-Seller-Bridge-Token",
        )
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Max-Age", "600")
        self.end_headers()

    def do_GET(self):
        if not self._origin_allowed():
            self._json(403, {"error": "Extension origin required"})
            return
        state = self.server.state
        if self.path == "/health":
            with state.condition:
                state.last_seen = time.monotonic()
                waiting = state.job is not None
            self._json(200, {"status": "ready", "job_waiting": waiting})
            return
        if self.path == "/job":
            with state.condition:
                state.last_seen = time.monotonic()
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
                self._cors()
                self.end_headers()
            else:
                self._json(200, job)
            return
        self._json(404, {"error": "Not found"})

    def do_POST(self):
        if not self._origin_allowed() or self.path != "/result":
            self._json(403, {"error": "Extension origin required"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > 1_000_000:
            self._json(400, {"error": "Invalid result size"})
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._json(400, {"error": "Invalid JSON"})
            return

        state = self.server.state
        with state.condition:
            expected = state.job.get("id") if state.job else None
            if not expected or payload.get("id") != expected:
                self._json(409, {"error": "No matching active job"})
                return
            result = payload.get("result")
            if not isinstance(result, dict):
                self._json(400, {"error": "Result must be an object"})
                return
            state.result = result
            state.job = None
            state.delivered_at = 0.0
            state.last_seen = time.monotonic()
            state.condition.notify_all()
        self._json(200, {"status": "accepted"})


class SellerCentralExtensionBridgeSession:
    """Dedicated loopback bridge for the extension inside the GoLogin profile."""

    def __init__(self, host=None, port=None, timeout=None):
        self.host = host if host is not None else settings.SELLER_EXTENSION_HOST
        self.port = port if port is not None else settings.SELLER_EXTENSION_PORT
        self.timeout = timeout if timeout is not None else settings.SELLER_EXTENSION_TIMEOUT
        self.state = _State()
        self.server = None
        self.thread = None

    def start(self):
        if self.host not in ("127.0.0.1", "localhost"):
            raise ValueError("The Seller Central extension bridge must use localhost")
        self.server = _Server((self.host, self.port), _Handler, self.state)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(
            target=self.server.serve_forever,
            name="seller-central-extension-bridge",
            daemon=True,
        )
        self.thread.start()
        logger.info(
            "Seller Central extension bridge listening on http://%s:%s",
            self.host,
            self.port,
        )
        return self

    def submit_update(
        self,
        sku,
        price,
        qty=None,
        tiers=None,
        preserve_existing_discounts=False,
        update_price=True,
        remove_business_price=False,
        unit_cost=None,
        weight_lbs=None,
        target_roi=None,
        can_get_buybox=False,
        undercut_price=None,
        floor_price=None,
        competitor_price=None,
    ):
        if not self.server:
            raise RuntimeError("Seller Central extension bridge is not running")
        job = {
            "id": uuid.uuid4().hex,
            "type": "UPDATE_SELLER_CENTRAL",
            "sku": str(sku),
            "price": float(price),
            "qty": qty,
            "tiers": list(tiers or []),
            "preserve_existing_discounts": bool(preserve_existing_discounts),
            "update_price": bool(update_price),
            "remove_business_price": bool(remove_business_price),
            "unit_cost": float(unit_cost) if unit_cost is not None else None,
            "weight_lbs": float(weight_lbs) if weight_lbs is not None else None,
            "target_roi": float(target_roi) if target_roi is not None else getattr(settings, "TARGET_ROI", 2.0),
            "can_get_buybox": bool(can_get_buybox),
            "undercut_price": float(undercut_price) if undercut_price is not None else None,
            "floor_price": float(floor_price) if floor_price is not None else None,
            "competitor_price": float(competitor_price) if competitor_price is not None else None,
            "url": (
                "https://sellercentral.amazon.com/myinventory/inventory"
                "?fulfilledBy=all&page=1&pageSize=50&searchField=all"
                f"&searchTerm={sku}&sort=sales_desc&status=all&ref_=xx_invmgr_favb_xx"
            ),
        }
        deadline = time.monotonic() + self.timeout
        with self.state.condition:
            if self.state.job is not None:
                raise RuntimeError("Another Seller Central update is already active")
            self.state.job = job
            self.state.result = None
            self.state.delivered_at = 0.0
            logger.info("Waiting for GoLogin extension to update SKU %s...", sku)
            next_status_log = time.monotonic() + 10.0
            while self.state.result is None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    seen = self.state.last_seen > 0
                    self.state.job = None
                    self.state.delivered_at = 0.0
                    if not seen:
                        raise TimeoutError(
                            "Seller Central extension did not connect. Manually launch the "
                            "GoLogin Seller Central profile and enable its bridge extension."
                        )
                    raise TimeoutError(
                        f"Seller Central extension did not finish SKU {sku} within "
                        f"{self.timeout} seconds"
                    )
                now = time.monotonic()
                if now >= next_status_log:
                    if self.state.last_seen <= 0:
                        logger.warning(
                            "Still waiting: the GoLogin Seller Central extension has "
                            "not connected to port %s. Keep the GoLogin profile and a "
                            "Seller Central tab open.",
                            self.port,
                        )
                    elif self.state.delivered_at <= 0:
                        logger.info(
                            "Seller Central extension is connected; waiting for it to "
                            "collect the update job..."
                        )
                    else:
                        logger.info(
                            "Seller Central extension received the job; waiting for the "
                            "Seller Central page update to finish..."
                        )
                    next_status_log = now + 10.0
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
        logger.info("Seller Central extension bridge stopped.")
