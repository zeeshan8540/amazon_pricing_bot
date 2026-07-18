import unittest

from core.scraper.business_prime_extension import BusinessPrimeExtensionScraper


class FakeBridge:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def submit_scrape(self, asin, url, max_quantity=30):
        self.calls.append((asin, url, max_quantity))
        return self.result


class ExtensionScraperTests(unittest.TestCase):
    def test_success_result_is_normalized(self):
        bridge = FakeBridge({
            "status": "SUCCESS",
            "price": 12.99,
            "seller": "Example Seller",
            "observations": [
                {"qty": 1, "price": 12.99, "seller": "Example Seller"},
                {"qty": 2, "price": 12.49, "seller": "Second Seller"},
            ],
            "scan_complete": True,
            "b2b_tiers": [
                {"qty": 5, "price": 11.99, "desc": "QTY 5+ | $11.99 | Example Seller"}
            ],
        })
        scraper = BusinessPrimeExtensionScraper(bridge)
        result = scraper.scrape_asin_details("B012345678", max_quantity=7)

        self.assertEqual(result["status"], "SUCCESS")
        self.assertEqual(result["price"], 12.99)
        self.assertEqual(result["b2b_tiers"][0]["qty"], 5)
        self.assertEqual(result["observations"][1]["seller"], "Second Seller")
        self.assertTrue(result["scan_complete"])
        self.assertEqual(
            bridge.calls[0][1], "https://www.amazon.com/dp/B012345678"
        )
        self.assertEqual(bridge.calls[0][2], 7)

    def test_non_amazon_link_is_rejected_before_bridge(self):
        bridge = FakeBridge({})
        scraper = BusinessPrimeExtensionScraper(bridge)
        result = scraper.scrape_asin_details(
            "B012345678", "https://example.com/dp/B012345678"
        )

        self.assertEqual(result["status"], "FAILED")
        self.assertFalse(bridge.calls)

    def test_invalid_extension_price_is_rejected(self):
        bridge = FakeBridge({"status": "SUCCESS", "price": 0})
        result = BusinessPrimeExtensionScraper(bridge).scrape_asin_details("B012345678")
        self.assertEqual(result["status"], "FAILED")


if __name__ == "__main__":
    unittest.main()
