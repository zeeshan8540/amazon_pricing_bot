import logging
import re


logger = logging.getLogger("bot.spr_stock")


class SprStockExtensionScraper:
    def __init__(self, bridge):
        self.bridge = bridge

    def check_stock(self, item_number):
        item_number = str(item_number or "").strip().upper()
        if not re.fullmatch(r"[A-Z0-9._-]{2,40}", item_number):
            return {"status": "FAILED", "total_stock": None, "error_msg": "Invalid source item number"}
        try:
            result = self.bridge.submit_source_stock(item_number)
        except Exception as exc:
            logger.error("SPR stock lookup failed for %s: %s", item_number, exc)
            return {"status": "FAILED", "total_stock": None, "error_msg": str(exc)}
        if result.get("status") != "SUCCESS":
            return {
                "status": "FAILED",
                "total_stock": None,
                "error_msg": str(result.get("error_msg") or "SPR extension returned no stock result"),
            }
        try:
            raw_stock = result.get("total_stock")
            raw_price = result.get("unit_price")
            raw_weight = result.get("weight_lbs")
            
            total_stock = int(raw_stock) if raw_stock is not None else None
            unit_price = float(raw_price) if (raw_price is not None and str(raw_price).strip() != "") else 0.0
            weight_lbs = float(raw_weight) if (raw_weight is not None and str(raw_weight).strip() != "") else 0.0
        except (TypeError, ValueError):
            return {
                "status": "FAILED", "total_stock": None,
                "error_msg": "SPR returned invalid stock, Unit Price, or Weight",
            }
        if total_stock is None or total_stock < 0:
            return {
                "status": "FAILED", "total_stock": None,
                "error_msg": "SPR returned unsafe stock level",
            }
        return {
            "status": "SUCCESS",
            "item_number": item_number,
            "total_stock": total_stock,
            "unit_price": unit_price,
            "weight_lbs": weight_lbs,
            "exact_match": bool(result.get("exact_match")),
            "error_msg": "",
        }
