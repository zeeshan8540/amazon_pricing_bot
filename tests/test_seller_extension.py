import json
import threading
import unittest
from urllib.request import Request, urlopen

from core.browser.seller_extension_bridge import SellerCentralExtensionBridgeSession
from core.seller_central.extension_updater import SellerCentralExtensionUpdater


class FakeSellerBridge:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def submit_update(
        self, sku, price, qty, tiers, preserve_existing_discounts=False
    ):
        self.calls.append(
            (sku, price, qty, tiers, preserve_existing_discounts)
        )
        return self.result


class SellerExtensionUpdaterTests(unittest.TestCase):
    def test_filters_unprofitable_tiers_and_verifies_price(self):
        bridge = FakeSellerBridge({
            "status": "SUCCESS",
            "price_before": 20.0,
            "price_after": 21.5,
            "qty_after": None,
            "error_msg": "",
        })
        updater = SellerCentralExtensionUpdater(bridge=bridge, dry_run=False)
        result = updater.update_listing(
            "B012345678",
            21.5,
            tiers_to_apply=[
                {"qty": 5, "price": 20.0, "roi_pct": 5.0},
                {"qty": 10, "price": 19.0, "roi_pct": -1.0},
            ],
        )
        self.assertEqual(result["status"], "SUCCESS")
        self.assertEqual(len(bridge.calls[0][3]), 1)

    def test_mismatched_verified_price_fails(self):
        bridge = FakeSellerBridge({"status": "SUCCESS", "price_after": 20.0})
        updater = SellerCentralExtensionUpdater(bridge=bridge, dry_run=False)
        result = updater.update_listing("B012345678", 21.5)
        self.assertEqual(result["status"], "FAILED")

    def test_dry_run_does_not_call_bridge(self):
        bridge = FakeSellerBridge({})
        updater = SellerCentralExtensionUpdater(bridge=bridge, dry_run=True)
        result = updater.update_listing("B012345678", 21.5)
        self.assertEqual(result["status"], "DRY_RUN_SKIPPED")
        self.assertFalse(bridge.calls)

    def test_mega_marker_preserves_existing_discounts(self):
        bridge = FakeSellerBridge({
            "status": "SUCCESS", "price_after": 21.5
        })
        updater = SellerCentralExtensionUpdater(bridge=bridge, dry_run=False)
        result = updater.update_listing(
            "B012345678",
            21.5,
            tiers_to_apply=[
                {"preserve_existing_discounts": True},
                {"qty": 5, "price": 20.0, "roi_pct": 5.0},
            ],
        )
        self.assertEqual(result["status"], "SUCCESS")
        self.assertTrue(bridge.calls[0][4])


class SellerExtensionBridgeTests(unittest.TestCase):
    def test_private_network_preflight_is_allowed_for_extension(self):
        bridge = SellerCentralExtensionBridgeSession(port=0, timeout=5).start()
        base = f"http://127.0.0.1:{bridge.port}"
        try:
            request = Request(
                f"{base}/job",
                headers={
                    "Origin": "chrome-extension://abcdefghijklmnop",
                    "Access-Control-Request-Private-Network": "true",
                },
                method="OPTIONS",
            )
            with urlopen(request, timeout=2) as response:
                self.assertEqual(response.status, 204)
                self.assertEqual(
                    response.headers["Access-Control-Allow-Private-Network"],
                    "true",
                )
        finally:
            bridge.stop()

    def test_seller_content_script_origin_requires_bridge_token(self):
        bridge = SellerCentralExtensionBridgeSession(port=0, timeout=5).start()
        base = f"http://127.0.0.1:{bridge.port}"
        try:
            request = Request(
                f"{base}/health",
                headers={
                    "Origin": "https://sellercentral.amazon.com",
                    "X-Seller-Bridge-Token": "seller-local-bridge-9d731f1c",
                },
            )
            with urlopen(request, timeout=2) as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(
                    response.headers["Access-Control-Allow-Origin"],
                    "https://sellercentral.amazon.com",
                )
        finally:
            bridge.stop()

    def test_update_round_trip(self):
        bridge = SellerCentralExtensionBridgeSession(port=0, timeout=5).start()
        base = f"http://127.0.0.1:{bridge.port}"
        output = {}

        try:
            thread = threading.Thread(
                target=lambda: output.update(result=bridge.submit_update(
                    "B012345678",
                    21.5,
                    None,
                    [{"qty": 5, "price": 20.0}],
                    preserve_existing_discounts=True,
                ))
            )
            thread.start()
            with urlopen(f"{base}/job", timeout=2) as response:
                job = json.load(response)
            self.assertEqual(job["type"], "UPDATE_SELLER_CENTRAL")
            self.assertTrue(job["preserve_existing_discounts"])
            payload = json.dumps({
                "id": job["id"],
                "result": {"status": "SUCCESS", "price_after": 21.5},
            }).encode("utf-8")
            request = Request(
                f"{base}/result",
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(request, timeout=2) as response:
                self.assertEqual(response.status, 200)
            thread.join(timeout=2)
            self.assertFalse(thread.is_alive())
            self.assertEqual(output["result"]["price_after"], 21.5)
        finally:
            bridge.stop()


if __name__ == "__main__":
    unittest.main()
