import logging
import math
import re

from config.settings import settings
from core.seller_central.update_listing import SellerCentralUpdater


logger = logging.getLogger("bot.seller_extension_updater")


class SellerCentralExtensionUpdater:
    """Seller Central updater backed by the dedicated GoLogin extension."""

    def __init__(self, bridge=None, dry_run=True):
        self.bridge = bridge
        self.dry_run = dry_run

    @staticmethod
    def _failed(message, qty=None):
        return {
            "status": "FAILED",
            "price_before": None,
            "price_after": None,
            "qty_after": qty,
            "error_msg": message,
        }

    def update_listing(self, sku, price, qty=None, driver=None, tiers_to_apply=None):
        del driver
        sku = str(sku).strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{10}", sku):
            return self._failed("Invalid Seller Central ASIN/SKU format", qty)
        if not isinstance(price, (int, float)) or not math.isfinite(price) or price <= 0:
            return self._failed("Invalid Seller Central price", qty)

        preserve_existing_discounts = any(
            bool(tier.get("preserve_existing_discounts"))
            for tier in (tiers_to_apply or [])
            if isinstance(tier, dict)
        )
        eligible_tiers = [
            {
                "qty": int(tier["qty"]),
                "price": round(float(tier["price"]), 2),
                "roi_pct": float(tier["roi_pct"]),
            }
            for tier in (tiers_to_apply or [])
            if SellerCentralUpdater._tier_is_eligible(tier)
        ][:5]

        if self.dry_run:
            logger.info(
                "[DRY RUN] Would send extension update for %s -> $%.2f with %s tiers",
                sku,
                price,
                len(eligible_tiers),
            )
            return {
                "status": "DRY_RUN_SKIPPED",
                "price_before": None,
                "price_after": price,
                "qty_after": qty,
                "error_msg": "",
            }
        if not self.bridge:
            return self._failed("Seller Central extension bridge is not running", qty)

        try:
            raw = self.bridge.submit_update(
                sku,
                round(float(price), 2),
                qty,
                eligible_tiers,
                preserve_existing_discounts=preserve_existing_discounts,
            )
        except Exception as exc:
            logger.error("Seller Central extension update failed: %s", exc)
            return self._failed(str(exc), qty)

        status = str(raw.get("status") or "FAILED")
        result = {
            "status": status,
            "price_before": raw.get("price_before"),
            "price_after": raw.get("price_after"),
            "qty_after": raw.get("qty_after", qty),
            "error_msg": str(raw.get("error_msg") or ""),
        }
        if status == "SUCCESS":
            try:
                verified = float(result["price_after"])
            except (TypeError, ValueError):
                return self._failed("Extension returned no verified price", qty)
            if abs(verified - price) >= 0.01:
                return self._failed(
                    f"Price verification failed: expected {price:.2f}, found {verified:.2f}",
                    qty,
                )
        return result
