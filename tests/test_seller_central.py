import unittest

from config.settings import settings
from core.seller_central.update_listing import SellerCentralUpdater


class TestSellerCentralSafety(unittest.TestCase):
    def setUp(self):
        self.original_target_roi = settings.TARGET_ROI
        settings.TARGET_ROI = 3.0

    def tearDown(self):
        settings.TARGET_ROI = self.original_target_roi

    def test_tier_eligibility_uses_configuration(self):
        self.assertTrue(
            SellerCentralUpdater._tier_is_eligible(
                {"qty": 5, "price": 20.0, "roi_pct": 3.0}
            )
        )
        self.assertFalse(
            SellerCentralUpdater._tier_is_eligible(
                {"qty": 5, "price": 20.0, "roi_pct": 2.99}
            )
        )

    def test_quantity_one_is_never_a_discount_tier(self):
        self.assertFalse(
            SellerCentralUpdater._tier_is_eligible(
                {"qty": 1, "price": 20.0, "roi_pct": 10.0}
            )
        )

    def test_invalid_price_is_rejected(self):
        self.assertFalse(
            SellerCentralUpdater._tier_is_eligible(
                {"qty": 5, "price": 0.0, "roi_pct": 10.0}
            )
        )



if __name__ == "__main__":
    unittest.main()
