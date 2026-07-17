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
            total_stock = int(result.get("total_stock"))
            unit_price = float(result.get("unit_price"))
            weight_lbs = float(result.get("weight_lbs"))
        except (TypeError, ValueError):
            return {
                "status": "FAILED", "total_stock": None,
                "error_msg": "SPR returned invalid stock, Unit Price, or Weight",
            }
        if total_stock < 0 or unit_price <= 0 or weight_lbs < 0:
            return {
                "status": "FAILED", "total_stock": None,
                "error_msg": "SPR returned unsafe stock, Unit Price, or Weight",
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
