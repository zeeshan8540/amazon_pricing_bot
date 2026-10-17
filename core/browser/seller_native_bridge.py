import json
import logging
import os
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from config.settings import settings


logger = logging.getLogger("bot.seller_native_bridge")


class SellerCentralNativeBridgeSession:
    """File-backed Python side of the Chrome Native Messaging bridge."""

    def __init__(self, state_dir: Optional[Path] = None, timeout=None):
        project_root = Path(__file__).resolve().parents[2]
        self.state_dir = Path(state_dir or os.getenv("MERCATO_SELLER_STATE_DIR") or project_root / "state" / "seller_native")
        self.timeout = timeout if timeout is not None else settings.SELLER_EXTENSION_TIMEOUT
        self.job_path = self.state_dir / "job.json"
        self.result_path = self.state_dir / "result.json"
        self.heartbeat_path = self.state_dir / "heartbeat.json"
        self.started_at = 0.0
        self.active_job_id = None

    @staticmethod
    def _atomic_json(path: Path, value: Dict[str, Any]) -> None:
        temp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
        temp.write_text(json.dumps(value), encoding="utf-8")
        os.replace(temp, path)

    @staticmethod
    def _read_json(path: Path) -> Optional[Dict[str, Any]]:
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else None
        except (FileNotFoundError, OSError, UnicodeDecodeError, json.JSONDecodeError):
            return None

    def start(self):
        self.state_dir.mkdir(parents=True, exist_ok=True)
        for path in (self.job_path, self.result_path):
            try:
                path.unlink()
            except OSError:
                pass
        self.started_at = time.time()
        import atexit
        try:
            atexit.register(self.stop)
        except Exception:
            pass
        logger.info(
            "Seller Central native bridge ready in %s", self.state_dir
        )
        return self

    def _host_connected(self) -> bool:
        try:
            return self.heartbeat_path.stat().st_mtime >= self.started_at - 1.0
        except OSError:
            return False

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
        if qty is not None:
            qty = int(qty)
            if qty < 0:
                raise ValueError("Seller Central inventory quantity cannot be negative")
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
        self.active_job_id = job["id"]
        self._atomic_json(self.job_path, job)
        logger.info("Waiting for native extension to update SKU %s...", sku)

        deadline = time.monotonic() + self.timeout
        next_status = time.monotonic() + 10.0
        try:
            while time.monotonic() < deadline:
                result_envelope = self._read_json(self.result_path)
                if result_envelope and result_envelope.get("id") == job["id"]:
                    result = result_envelope.get("result")
                    if not isinstance(result, dict):
                        raise RuntimeError("Native extension returned an invalid result")
                    return result

                now = time.monotonic()
                if now >= next_status:
                    if self._host_connected():
                        logger.info(
                            "Native helper is connected; waiting for Seller Central "
                            "to finish the update..."
                        )
                    else:
                        logger.warning(
                            "Native helper has not connected. Reload extension version "
                            "2.0.0 and keep a Seller Central tab open."
                        )
                    next_status = now + 10.0
                time.sleep(0.25)

            if not self._host_connected():
                raise TimeoutError(
                    "Seller Central native helper did not connect. Reload the extension "
                    "and verify its Native Messaging host is installed."
                )
            self.reload_extension()
            raise TimeoutError(
                f"Seller Central did not finish SKU {sku} within {self.timeout} seconds"
            )
        finally:
            self.active_job_id = None
            current = self._read_json(self.job_path)
            if current and current.get("id") == job["id"]:
                try:
                    self.job_path.unlink()
                except FileNotFoundError:
                    pass

    def submit_inventory_update(self, sku, quantity):
        quantity = int(quantity)
        if quantity < 0:
            raise ValueError("Seller Central inventory quantity cannot be negative")
        job = {
            "id": uuid.uuid4().hex,
            "type": "UPDATE_SELLER_INVENTORY",
            "sku": str(sku),
            "quantity": quantity,
            "url": (
                "https://sellercentral.amazon.com/myinventory/inventory"
                "?fulfilledBy=all&page=1&pageSize=50&searchField=all"
                f"&searchTerm={sku}&sort=sales_desc&status=all&ref_=xx_invmgr_favb_xx"
            ),
        }
        self.active_job_id = job["id"]
        self._atomic_json(self.job_path, job)
        logger.info(
            "Waiting for native extension to update FBM inventory for %s to %s...",
            sku,
            quantity,
        )
        deadline = time.monotonic() + self.timeout
        try:
            while time.monotonic() < deadline:
                envelope = self._read_json(self.result_path)
                if envelope and envelope.get("id") == job["id"]:
                    result = envelope.get("result")
                    if not isinstance(result, dict):
                        raise RuntimeError("Native extension returned an invalid inventory result")
                    return result
                time.sleep(0.25)
            self.reload_extension()
            raise TimeoutError(
                f"Seller Central did not finish inventory update for {sku} within {self.timeout} seconds"
            )
        finally:
            self.active_job_id = None
            current = self._read_json(self.job_path)
            if current and current.get("id") == job["id"]:
                try:
                    self.job_path.unlink()
                except FileNotFoundError:
                    pass

    def reload_extension(self):
        """Request the Chrome extension to reload itself and reset its tab state."""
        try:
            reload_job = {
                "id": "reload_" + uuid.uuid4().hex,
                "type": "RELOAD_EXTENSION",
            }
            self._atomic_json(self.job_path, reload_job)
            time.sleep(1.5)
            try:
                current = self._read_json(self.job_path)
                if current and current.get("type") == "RELOAD_EXTENSION":
                    self.job_path.unlink()
            except OSError:
                pass
            logger.info("Sent reload command to Seller Central extension.")
        except Exception as exc:
            logger.warning("Failed to send reload command to extension: %s", exc)

    def stop(self):
        try:
            if self.job_path.exists():
                self.job_path.unlink()
        except OSError:
            pass
        self.active_job_id = None
        logger.info("Seller Central native bridge stopped.")







