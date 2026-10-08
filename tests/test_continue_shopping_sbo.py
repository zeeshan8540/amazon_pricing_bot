import unittest
from unittest.mock import MagicMock, patch
from core.scraper.business_prime import BusinessPrimeScraper


class TestContinueShoppingSbo(unittest.TestCase):
    def setUp(self):
        self.mock_driver = MagicMock()
        self.scraper = BusinessPrimeScraper(self.mock_driver)

    def test_find_continue_shopping_button_found(self):
        mock_el = MagicMock()
        mock_el.is_displayed.return_value = True
        mock_el.text = "Continue shopping"
        self.mock_driver.find_elements.return_value = [mock_el]

        btn = self.scraper.find_continue_shopping_button()
        self.assertEqual(btn, mock_el)

    def test_find_continue_shopping_button_not_found(self):
        mock_el = MagicMock()
        mock_el.is_displayed.return_value = True
        mock_el.text = "Add to cart"
        self.mock_driver.find_elements.return_value = [mock_el]
        self.mock_driver.execute_script.return_value = None

        btn = self.scraper.find_continue_shopping_button()
        self.assertIsNone(btn)

    def test_scrape_via_sbo_links(self):
        asin = "B002NH01C0"
        max_quantity = 4

        visited_urls = []
        def mock_get(url):
            visited_urls.append(url)
        self.mock_driver.get.side_effect = mock_get

        # Mock extract_offer_data to return varying prices across quantities
        offer_data_by_qty = {
            1: {"price": 29.99, "seller": "BLOOM SKINS LLC"},
            2: {"price": 29.99, "seller": "BLOOM SKINS LLC"},
            3: {"price": 28.50, "seller": "BLOOM SKINS LLC"},
            4: {"price": 27.60, "seller": "BLOOM SKINS LLC"},
        }

        call_count = {"val": 0}
        def mock_extract():
            call_count["val"] += 1
            qty = call_count["val"]
            return offer_data_by_qty.get(qty, {"price": 27.60, "seller": "BLOOM SKINS LLC"})

        with patch.object(self.scraper, "extract_offer_data", side_effect=mock_extract), \
             patch.object(self.scraper, "find_continue_shopping_button", return_value=None), \
             patch.object(self.scraper, "set_us_zip_code", return_value=True), \
             patch("time.sleep"):

            mock_btn = MagicMock()
            result = self.scraper._scrape_via_sbo_links(asin, max_quantity, continue_btn=mock_btn)

            self.assertEqual(result["status"], "SUCCESS")
            self.assertEqual(result["price"], 29.99)
            self.assertEqual(result["seller"], "BLOOM SKINS LLC")
            self.assertEqual(len(result["observations"]), 4)

            # Verify URLs visited
            expected_urls = [
                f"https://www.amazon.com/dp/{asin}?th=1&qty=1&sbo=RZvfv%2F%2FHxDF%2BO5021pAnSA%3D%3D",
                f"https://www.amazon.com/dp/{asin}?th=1&qty=2&sbo=RZvfv%2F%2FHxDF%2BO5021pAnSA%3D%3D",
                f"https://www.amazon.com/dp/{asin}?th=1&qty=3&sbo=RZvfv%2F%2FHxDF%2BO5021pAnSA%3D%3D",
                f"https://www.amazon.com/dp/{asin}?th=1&qty=4&sbo=RZvfv%2F%2FHxDF%2BO5021pAnSA%3D%3D",
            ]
            self.assertEqual(visited_urls, expected_urls)

            # Verify B2B tiers detected
            self.assertEqual(len(result["b2b_tiers"]), 2)
            self.assertEqual(result["b2b_tiers"][0]["qty"], 3)
            self.assertEqual(result["b2b_tiers"][0]["price"], 28.50)
            self.assertEqual(result["b2b_tiers"][1]["qty"], 4)
            self.assertEqual(result["b2b_tiers"][1]["price"], 27.60)


if __name__ == "__main__":
    unittest.main()
