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

    def test_is_continue_shopping_page_detection(self):
        # 1. Exact phrase from blue info box in screenshot
        mock_body = MagicMock()
        mock_body.text = "Click the button below to continue shopping\nContinue shopping"
        self.mock_driver.find_element.return_value = mock_body
        self.assertTrue(self.scraper.is_continue_shopping_page())

        # 2. Page without continue shopping
        mock_body.text = "Amazon.com: Apple iPhone 15 Pro Max 256GB - Buy now"
        self.assertFalse(self.scraper.is_continue_shopping_page())

        # 3. New challenge: Check the box to continue / I am human
        mock_body.text = "Check the box to continue.\nI am human\nContinue shopping"
        self.assertTrue(self.scraper.is_continue_shopping_page())

    def test_click_continue_shopping_checks_i_am_human_box(self):
        with patch.object(self.scraper, "_check_i_am_human_checkbox", return_value=True) as mock_check, \
             patch("time.sleep"):
            self.mock_driver.execute_script.return_value = "clicked_continue_shopping_btn"
            res = self.scraper._click_continue_shopping_button()
            self.assertTrue(res)
            mock_check.assert_called_once()

    def test_handle_continue_shopping_if_present_and_home_redirect(self):
        # Setup: Page initially shows continue shopping interstitial
        is_interstitial_states = [True, False]
        def mock_is_cs():
            if is_interstitial_states:
                return is_interstitial_states.pop(0)
            return False

        with patch.object(self.scraper, "is_continue_shopping_page", side_effect=mock_is_cs), \
             patch.object(self.scraper, "_click_continue_shopping_button", return_value=True) as mock_click, \
             patch.object(self.scraper, "_wait_for_home_redirect", return_value=True) as mock_wait_home, \
             patch("time.sleep"):

            reopen_url = "https://www.amazon.com/dp/B0030C2DZK?th=1"
            handled = self.scraper.handle_continue_shopping_if_present(reopen_url=reopen_url)

            self.assertTrue(handled)
            # Must NOT lock into persistent SBO mode:
            self.assertTrue(self.scraper.use_sbo_mode)
            mock_click.assert_called_once()
            mock_wait_home.assert_called_once()
            self.mock_driver.get.assert_called_with(reopen_url)

    def test_see_all_buying_options_button_opens_side_panel(self):
        asin = "B0030C2DZK"
        with patch.object(self.scraper, "navigate_to_asin", return_value=True), \
             patch.object(self.scraper, "is_continue_shopping_page", return_value=False), \
             patch.object(self.scraper, "set_us_zip_code", return_value=True), \
             patch.object(self.scraper, "check_auth_or_captcha", return_value="OK"), \
             patch.object(self.scraper, "find_and_click_see_all_buying_options", return_value=True) as mock_see_all, \
             patch.object(self.scraper, "extract_offer_data", return_value={"price": 0.0, "seller": ""}), \
             patch("time.sleep"):

            mock_offer = MagicMock()
            mock_p = MagicMock()
            mock_p.get_attribute.return_value = "$34.50"
            mock_s = MagicMock()
            mock_s.get_attribute.return_value = "Top Quality Seller"
            mock_offer.find_element.side_effect = [mock_p, mock_s]

            self.mock_driver.find_elements.return_value = [mock_offer]
            self.mock_driver.find_element.return_value = MagicMock()

            res = self.scraper.scrape_asin_details(asin, max_quantity=2)

            self.assertEqual(res["status"], "SUCCESS")
            self.assertEqual(res["price"], 34.50)
            mock_see_all.assert_called_once()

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
             patch.object(self.scraper, "handle_continue_shopping_if_present", return_value=False), \
             patch.object(self.scraper, "is_continue_shopping_page", return_value=False), \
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


    def test_no_side_panel_trigger_navigates_to_direct_aod_url(self):
        asin = "B07G1FRVN6"
        with patch.object(self.scraper, "navigate_to_asin", return_value=True), \
             patch.object(self.scraper, "is_continue_shopping_page", return_value=False), \
             patch.object(self.scraper, "set_us_zip_code", return_value=True), \
             patch.object(self.scraper, "check_auth_or_captcha", return_value="OK"), \
             patch.object(self.scraper, "open_direct_offers_panel", return_value=True) as mock_direct_aod, \
             patch.object(self.scraper, "extract_offer_data", return_value={"price": 0.0, "seller": ""}), \
             patch("time.sleep"):

            def mock_find_element(by, value):
                # When checking side_panel_selectors, fail (no trigger button on page)
                if any(x in value for x in ["buyingOptions", "seeAllBuyingOffer", "olp"]):
                    raise Exception("Not found")
                el = MagicMock()
                el.get_attribute.return_value = "$22.27"
                return el

            mock_offer = MagicMock()
            mock_p = MagicMock()
            mock_p.get_attribute.return_value = "$22.27"
            mock_s = MagicMock()
            mock_s.get_attribute.return_value = "The Factory Depot"
            mock_offer.find_element.side_effect = [mock_p, mock_s]

            self.mock_driver.find_element.side_effect = mock_find_element
            self.mock_driver.find_elements.return_value = [mock_offer]

            res = self.scraper.scrape_asin_details(asin, max_quantity=2)
            mock_direct_aod.assert_called_once_with(asin)
            self.assertEqual(res["status"], "SUCCESS")



    def test_sbo_skips_for_suppressed_buybox_and_uses_side_panel(self):
        asin = "B07G1FRVN6"
        with patch.object(self.scraper, "extract_offer_data", return_value={"price": 0.0, "seller": ""}),              patch("core.scraper.business_prime.parse_base_price", return_value=0.0),              patch.object(self.scraper, "find_and_click_see_all_buying_options", return_value=True),              patch.object(self.scraper, "_scrape_side_panel_offers", return_value={"status": "SUCCESS", "price": 45.0, "b2b_tiers": []}) as mock_side_panel,              patch.object(self.scraper, "handle_continue_shopping_if_present", return_value=False),              patch.object(self.scraper, "is_continue_shopping_page", return_value=False),              patch.object(self.scraper, "set_us_zip_code", return_value=True),              patch("time.sleep"):

            res = self.scraper._scrape_via_sbo_links(asin, max_quantity=2)
            mock_side_panel.assert_called_once_with(asin, 2)
            self.assertEqual(res["status"], "SUCCESS")
            self.assertEqual(res["price"], 45.0)

    def test_normal_product_with_buybox_opens_side_panel_before_captcha(self):
        asin = "B01NORMAL1"
        self.scraper.use_sbo_mode = False
        with patch.object(self.scraper, "navigate_to_asin", return_value=True),              patch.object(self.scraper, "is_continue_shopping_page", return_value=False),              patch.object(self.scraper, "set_us_zip_code", return_value=True),              patch.object(self.scraper, "check_auth_or_captcha", return_value="OK"),              patch.object(self.scraper, "find_and_click_see_all_buying_options", return_value=True) as mock_see_all,              patch.object(self.scraper, "extract_offer_data", return_value={"price": 15.60, "seller": "Infinity,LLC"}),              patch.object(self.scraper, "_scrape_side_panel_offers", return_value={"status": "SUCCESS", "price": 15.60, "b2b_tiers": []}) as mock_side_panel,              patch("time.sleep"):

            res = self.scraper.scrape_asin_details(asin, max_quantity=5)
            self.assertEqual(res["status"], "SUCCESS")
            mock_see_all.assert_called_once()
            mock_side_panel.assert_called_once_with(asin, 5, main_seller="Infinity,LLC", main_price=15.60)

    def test_after_seeing_captcha_switches_to_sbo_mode(self):
        asin = "B01CAPTCHA"
        self.scraper.use_sbo_mode = False
        with patch.object(self.scraper, "navigate_to_asin", return_value=True),              patch.object(self.scraper, "is_continue_shopping_page", return_value=False),              patch.object(self.scraper, "set_us_zip_code", return_value=True),              patch.object(self.scraper, "check_auth_or_captcha", return_value="CAPTCHA"),              patch.object(self.scraper, "_scrape_via_sbo_links", return_value={"status": "SUCCESS", "price": 20.0, "b2b_tiers": []}) as mock_sbo,              patch("time.sleep"):

            res = self.scraper.scrape_asin_details(asin, max_quantity=2)
            self.assertEqual(res["status"], "SUCCESS")
            self.assertTrue(self.scraper.use_sbo_mode)
            mock_sbo.assert_called_once_with(asin, 2)

if __name__ == "__main__":
    unittest.main()
