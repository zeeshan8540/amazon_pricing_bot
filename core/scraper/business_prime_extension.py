import logging
import re
from typing import Any, Dict
from urllib.parse import urlparse


logger = logging.getLogger("bot.extension_scraper")


class BusinessPrimeExtensionScraper:
    """Business Prime scraper adapter backed by the Profile 1 extension."""

    def __init__(self, bridge):
        self.bridge = bridge
        self.base_url = "https://www.amazon.com"

    @staticmethod
    def _product_url(asin: str, link: str = "") -> str:
        asin = str(asin).strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{10}", asin):
            raise ValueError(f"Invalid ASIN format: {asin!r}")

        url = str(link).strip() if link else f"https://www.amazon.com/dp/{asin}"
        parsed = urlparse(url)
        hostname = (parsed.hostname or "").lower()
        if parsed.scheme != "https" or not (
            hostname == "amazon.com" or hostname.endswith(".amazon.com")
        ):
            raise ValueError("Only HTTPS Amazon product links are allowed")
        return url

    @staticmethod
    def _failed(asin: str, message: str, status: str = "FAILED") -> Dict[str, Any]:
        return {
            "asin": asin,
            "status": status,
            "price": 0.0,
            "b2b_tiers": [],
            "screenshot_path": "",
            "error_msg": message,
        }

    def scrape_asin_details(
        self, asin: str, link: str = "", max_quantity: int = 30
    ) -> Dict[str, Any]:
        asin = str(asin).strip().upper()
        max_quantity = max(1, min(30, int(max_quantity)))
        try:
            url = self._product_url(asin, link)
            result = self.bridge.submit_scrape(
                asin, url, max_quantity=max_quantity
            )
        except Exception as exc:
            logger.error("Extension scrape failed for %s: %s", asin, exc)
            return self._failed(asin, str(exc))

        if result.get("status") != "SUCCESS":
            return self._failed(
                asin,
                str(result.get("error_msg") or "Extension returned no scrape result"),
                str(result.get("status") or "FAILED"),
            )

        try:
            price = float(result["price"])
            if price <= 0:
                raise ValueError("invalid base price")
            seller = str(result.get("seller") or "Amazon").strip()[:200]
            if not seller or seller.lower() in ("details", "see details", "unknown", "unknown seller"):
                seller = "Amazon" 
            tiers = []
            for tier in result.get("b2b_tiers", [])[:5]:
                qty = int(tier["qty"])
                tier_price = float(tier["price"])
                if qty <= 1 or tier_price <= 0:
                    continue
                tiers.append(
                    {
                        "qty": qty,
                        "price": tier_price,
                        "desc": str(tier.get("desc") or "")[:300],
                    }
                )
            observations = []
            for item in result.get("observations", []):
                obs_qty = int(item["qty"])
                obs_price = float(item["price"])
                obs_seller = str(item.get("seller") or "Amazon").strip()[:200]
                if not obs_seller or obs_seller.lower() in ("details", "see details", "unknown", "unknown seller"):
                    obs_seller = "Amazon" 
                if 1 <= obs_qty <= max_quantity and obs_price > 0:
                    observations.append({
                        "qty": obs_qty,
                        "price": obs_price,
                        "seller": obs_seller,
                    })
        except (KeyError, TypeError, ValueError) as exc:
            return self._failed(asin, f"Invalid extension result: {exc}")

        return {
            "asin": asin,
            "status": "SUCCESS",
            "price": price,
            "seller": seller,
            "b2b_tiers": tiers,
            "observations": observations,
            "scan_complete": bool(result.get("scan_complete")),
            "screenshot_path": "",
            "error_msg": "",
        }
