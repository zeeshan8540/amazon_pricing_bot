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

    def update_listing(
        self,
        sku,
        price,
        qty=None,
        driver=None,
        tiers_to_apply=None,
        update_price=True,
        eligible_tiers=None,
        preserve_existing_discounts=False,
        unit_cost=None,
        weight_lbs=None,
        target_roi=None,
        can_get_buybox=False,
        undercut_price=None,
        floor_price=None,
        competitor_price=None,
    ):
        del driver
        sku = str(sku).strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{10}", sku):
            return self._failed("Invalid Seller Central ASIN/SKU format", qty)
        if not isinstance(price, (int, float)) or not math.isfinite(price) or price <= 0:
            return self._failed("Invalid Seller Central price", qty)

        tiers_to_apply = tiers_to_apply or eligible_tiers or []
        if preserve_existing_discounts and not any(isinstance(t, dict) and t.get("preserve_existing_discounts") for t in tiers_to_apply):
            tiers_to_apply = list(tiers_to_apply) + [{"preserve_existing_discounts": True}]

        preserve_existing_discounts = any(
            bool(tier.get("preserve_existing_discounts"))
            for tier in (tiers_to_apply or [])
            if isinstance(tier, dict)
        )
        remove_business_price = any(
            bool(tier.get("remove_business_price"))
            for tier in (tiers_to_apply or [])
            if isinstance(tier, dict)
        )
        eligible_tiers = []
        previous_tier_price = float(price)
        previous_tier_qty = 1
        sortable_tiers = [
            tier for tier in (tiers_to_apply or []) if isinstance(tier, dict)
        ]
        sortable_tiers.sort(key=lambda tier: int(tier.get("qty", 0) or 0))
        for tier in sortable_tiers:
            if not isinstance(tier, dict):
                continue
            reapply_exact = bool(tier.get("reapply_exact"))
            try:
                tier_qty = int(tier["qty"])
                tier_price = float(tier["price"])
            except (KeyError, TypeError, ValueError):
                continue
            exact_is_valid = (
                reapply_exact
                and tier_qty > 1
                and math.isfinite(tier_price)
                and tier_price > 0
                and tier_price < price
            )
            raw_roi = tier.get("roi_pct") if tier.get("roi_pct") is not None else tier.get("roi")
            effective_target_roi = float(target_roi) if target_roi is not None else getattr(settings, "TARGET_ROI", 2.0)
            try:
                roi_val = float(raw_roi) if raw_roi is not None else effective_target_roi
            except (TypeError, ValueError):
                roi_val = effective_target_roi

            tier_is_profitable = roi_val >= effective_target_roi
            if (
                tier_qty <= previous_tier_qty
                or tier_price >= previous_tier_price
                or (
                    not exact_is_valid
                    and not tier_is_profitable
                )
            ):
                if (
                    tier_qty <= previous_tier_qty
                    or tier_price >= previous_tier_price
                ):
                    logger.info(
                        "Skipping Qty %s discount at $%.2f because it is not "
                        "a higher quantity with a lower price than the previous "
                        "accepted tier (Qty %s @ $%.2f)",
                        tier_qty, tier_price, previous_tier_qty, previous_tier_price,
                    )
                continue
            eligible_tiers.append({
                "qty": tier_qty,
                "price": round(tier_price, 2),
                "roi_pct": round(roi_val, 2),
            })
            previous_tier_qty = tier_qty
            previous_tier_price = tier_price
            if len(eligible_tiers) >= 5:
                break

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

        max_attempts = 2
        raw = None
        for attempt in range(1, max_attempts + 1):
            try:
                raw = self.bridge.submit_update(
                    sku,
                    round(float(price), 2),
                    qty,
                    eligible_tiers,
                    preserve_existing_discounts=preserve_existing_discounts,
                    update_price=update_price,
                    remove_business_price=remove_business_price,
                    unit_cost=unit_cost,
                    weight_lbs=weight_lbs,
                    target_roi=target_roi,
                    can_get_buybox=can_get_buybox,
                    undercut_price=undercut_price,
                    floor_price=floor_price,
                    competitor_price=competitor_price,
                )
                status = str(raw.get("status") or "FAILED")
                error_msg = str(raw.get("error_msg") or "")
                is_transient_error = any(
                    err_term in error_msg.lower() for err_term in [
                        "seconds", "timed out", "error page", "did not finish",
                        "did not open", "did not appear", "did not confirm",
                        "did not finish loading", "frame with id", "navigation failed"
                    ]
                )
                if status == "FAILED" and is_transient_error:
                    if attempt < max_attempts:
                        logger.warning(
                            "Seller Central update failed on attempt %s for SKU %s: %s. "
                            "Refreshing Seller Central page and retrying...",
                            attempt, sku, error_msg,
                        )
                        import time
                        time.sleep(3.0)
                        continue
                break
            except Exception as exc:
                logger.error("Seller Central extension update attempt %s failed: %s", attempt, exc)
                if attempt < max_attempts:
                    logger.warning(
                        "Seller Central update error for SKU %s. Reloading extension and retrying (Attempt 2/2)...",
                        sku,
                    )
                    try:
                        if hasattr(self.bridge, "reload_extension"):
                            self.bridge.reload_extension()
                    except Exception:
                        pass
                    import time
                    time.sleep(3.0)
                else:
                    return self._failed(str(exc), qty)

        if not raw:
            return self._failed("Seller Central update produced no response", qty)

        status = str(raw.get("status") or "FAILED")
        result = {
            "status": status,
            "price_before": raw.get("price_before"),
            "price_after": raw.get("price_after"),
            "qty_after": raw.get("qty_after", qty),
            "error_msg": str(raw.get("error_msg") or ""),
        }
        if status == "SUCCESS" and update_price:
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
