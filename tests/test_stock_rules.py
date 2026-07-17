import unittest

from core.inventory.stock_rules import calculate_seller_quantity


class StockRuleTests(unittest.TestCase):
    def test_divides_by_multiplier_then_halves(self):
        self.assertEqual(
            calculate_seller_quantity(808, 6),
            {"total_stock": 808, "multiplier": 6, "source_units": 134, "seller_quantity": 67},
        )

    def test_sets_zero_below_fifty_source_units(self):
        self.assertEqual(calculate_seller_quantity(294, 6)["seller_quantity"], 0)

    def test_fifty_source_units_is_allowed_then_halved(self):
        self.assertEqual(calculate_seller_quantity(300, 6)["seller_quantity"], 25)

    def test_rejects_invalid_inputs(self):
        with self.assertRaises(ValueError):
            calculate_seller_quantity(-1, 1)
        with self.assertRaises(ValueError):
            calculate_seller_quantity(100, 0)


if __name__ == "__main__":
    unittest.main()
