import unittest

from core.pricing.quantity_limits import business_quantity_limit


class BusinessQuantityLimitTests(unittest.TestCase):
    def test_divides_fifty_by_row_weight_and_rounds_down(self):
        self.assertEqual(business_quantity_limit(12.78), 3)

    def test_caps_light_products_at_thirty(self):
        self.assertEqual(business_quantity_limit(1.25), 30)

    def test_heavy_products_still_check_quantity_one(self):
        self.assertEqual(business_quantity_limit(75), 1)

    def test_missing_weight_uses_safe_existing_limit(self):
        self.assertEqual(business_quantity_limit(0), 30)


if __name__ == "__main__":
    unittest.main()
