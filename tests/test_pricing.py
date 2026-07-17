import unittest
import math
from core.pricing.rules_engine import evaluate_pricing_decision
from config.settings import settings

class TestPricingEngine(unittest.TestCase):
    def setUp(self):
        # Configure standard settings for tests
        settings.TARGET_ROI = 2.0
        settings.MIN_MARGIN = 1.6

    def test_pricing_decisions(self):
        # 1. Unprofitable target price (ROI = 1.5% which is < 2.0%) -> FLAG_FOR_REVIEW
        decision, reason, price = evaluate_pricing_decision(
            scraped_competitor_price=100.0,
            current_sc_price=95.0,
            sheet_roi=1.5,      # 1.5%
            sheet_margin=1.2,   # 1.2%
            target_price=99.90  # 100.0 - 0.10
        )
        self.assertEqual(decision, "FLAG_FOR_REVIEW")
        self.assertEqual(price, 95.0)
        self.assertIn("Unprofitable", reason)

        # 2. Profitable target price (ROI = 2.5% which is >= 2.0%) -> UPDATE
        decision, reason, price = evaluate_pricing_decision(
            scraped_competitor_price=100.0,
            current_sc_price=95.0,
            sheet_roi=2.5,      # 2.5%
            sheet_margin=2.0,   # 2.0%
            target_price=99.90  # 100.0 - 0.10
        )
        self.assertEqual(decision, "UPDATE")
        self.assertEqual(price, 99.90)
        self.assertIn("undercutting competitor", reason.lower())

        # 3. Already optimized (current price = target price) -> SKIP
        decision, reason, price = evaluate_pricing_decision(
            scraped_competitor_price=100.0,
            current_sc_price=99.90,
            sheet_roi=2.5,
            sheet_margin=2.0,
            target_price=99.90
        )
        self.assertEqual(decision, "SKIP")
        self.assertEqual(price, 99.90)
        self.assertIn("already matches", reason)

        # 4. Invalid competitor price -> FLAG_FOR_REVIEW
        decision, reason, price = evaluate_pricing_decision(
            scraped_competitor_price=0.0,
            current_sc_price=95.0,
            sheet_roi=2.5,
            sheet_margin=2.0,
            target_price=94.90
        )
        self.assertEqual(decision, "FLAG_FOR_REVIEW")
        self.assertEqual(price, 95.0)
        self.assertIn("invalid or zero", reason)

    def test_invalid_numeric_inputs_are_rejected(self):
        decision, _, _ = evaluate_pricing_decision(
            100.0, 95.0, math.nan, 2.0, 99.90
        )
        self.assertEqual(decision, "FLAG_FOR_REVIEW")

        decision, reason, _ = evaluate_pricing_decision(
            100.0, 0.0, 2.5, 2.0, 99.90
        )
        self.assertEqual(decision, "FLAG_FOR_REVIEW")
        self.assertIn("Current Seller Central price", reason)

if __name__ == "__main__":
    unittest.main()
