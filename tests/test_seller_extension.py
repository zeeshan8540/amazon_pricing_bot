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
        self, sku, price, qty, tiers, preserve_existing_discounts=False,
        update_price=True, remove_business_price=False, **kwargs
    ):
        self.calls.append(
            (
                sku, price, qty, tiers, preserve_existing_discounts,
                update_price, remove_business_price,
            )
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
                {"qty": 15, "price": 21.5, "roi_pct": 5.0},
                {"qty": 20, "price": 22.0, "roi_pct": 5.0},
            ],
        )
        self.assertEqual(result["status"], "SUCCESS")
        self.assertEqual(len(bridge.calls[0][3]), 1)

    def test_mismatched_verified_price_fails(self):
        bridge = FakeSellerBridge({"status": "SUCCESS", "price_after": 20.0})
        updater = SellerCentralExtensionUpdater(bridge=bridge, dry_run=False)
        result = updater.update_listing("B012345678", 21.5)
        self.assertEqual(result["status"], "FAILED")

    def test_each_tier_must_be_lower_than_previous_accepted_tier(self):
        bridge = FakeSellerBridge({
            "status": "SUCCESS", "price_before": 21.5,
            "price_after": 21.5, "qty_after": None,
        })
        updater = SellerCentralExtensionUpdater(bridge=bridge, dry_run=False)
        result = updater.update_listing(
            "B012345678",
            21.5,
            tiers_to_apply=[
                {"qty": 3, "price": 20.0, "roi_pct": 5.0},
                {"qty": 5, "price": 20.0, "roi_pct": 5.0},
                {"qty": 7, "price": 19.5, "roi_pct": 5.0},
                {"qty": 10, "price": 19.75, "roi_pct": 5.0},
                {"qty": 12, "price": 18.0, "roi_pct": 5.0},
            ],
        )
        self.assertEqual(result["status"], "SUCCESS")
        self.assertEqual(
            [(tier["qty"], tier["price"]) for tier in bridge.calls[0][3]],
            [(3, 20.0), (7, 19.5), (12, 18.0)],
        )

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

    def test_mega_tier_is_reapplied_exactly_without_preservation_marker(self):
        bridge = FakeSellerBridge({
            "status": "SUCCESS", "price_after": 21.5
        })
        updater = SellerCentralExtensionUpdater(bridge=bridge, dry_run=False)
        result = updater.update_listing(
            "B012345678",
            21.5,
            tiers_to_apply=[{
                "qty": 5,
                "price": 20.0,
                "roi_pct": 0.0,
                "reapply_exact": True,
            }],
        )
        self.assertEqual(result["status"], "SUCCESS")
        self.assertEqual(bridge.calls[0][3][0]["qty"], 5)
        self.assertEqual(bridge.calls[0][3][0]["price"], 20.0)
        self.assertFalse(bridge.calls[0][4])

    def test_inventory_and_price_share_one_combined_bridge_job(self):
        bridge = FakeSellerBridge({
            "status": "SUCCESS",
            "price_before": 20.0,
            "price_after": 21.5,
            "qty_after": 67,
        })
        updater = SellerCentralExtensionUpdater(bridge=bridge, dry_run=False)
        result = updater.update_listing("B012345678", 21.5, qty=67)
        self.assertEqual(result["status"], "SUCCESS")
        self.assertEqual(result["qty_after"], 67)
        self.assertEqual(len(bridge.calls), 1)
        self.assertEqual(bridge.calls[0][2], 67)
        self.assertTrue(bridge.calls[0][5])

    def test_inventory_only_combined_job_does_not_verify_price(self):
        bridge = FakeSellerBridge({
            "status": "SUCCESS", "price_after": None, "qty_after": 12
        })
        updater = SellerCentralExtensionUpdater(bridge=bridge, dry_run=False)
        result = updater.update_listing(
            "B012345678", 21.5, qty=12, update_price=False
        )
        self.assertEqual(result["status"], "SUCCESS")
        self.assertEqual(result["qty_after"], 12)
        self.assertFalse(bridge.calls[0][5])

    def test_remove_business_price_marker_is_forwarded_not_used_as_tier(self):
        bridge = FakeSellerBridge({
            "status": "SUCCESS", "price_after": 21.5, "qty_after": 12
        })
        updater = SellerCentralExtensionUpdater(bridge=bridge, dry_run=False)
        result = updater.update_listing(
            "B012345678",
            21.5,
            qty=12,
            tiers_to_apply=[{"remove_business_price": True}],
        )
        self.assertEqual(result["status"], "SUCCESS")
        self.assertEqual(bridge.calls[0][3], [])
        self.assertTrue(bridge.calls[0][6])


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
