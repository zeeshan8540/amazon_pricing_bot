import unittest

from core.inventory.restrictions import (
    restriction_status_from_values,
    stock_status_requires_zero,
)


class ProductRestrictionTests(unittest.TestCase):
    def test_column_g_restriction_is_returned_verbatim(self):
        row = {
            "restriction_status": "Do Not Add Inventory - policy violation",
            "stock_status": "In Stock",
        }
        self.assertEqual(
            restriction_status_from_values(
                row["restriction_status"], row["stock_status"]
            ),
            "Do Not Add Inventory - policy violation",
        )

    def test_column_i_restriction_is_returned_verbatim(self):
        row = {"restriction_status": "", "stock_status": "Listing Removed"}
        self.assertEqual(
            restriction_status_from_values(
                row["restriction_status"], row["stock_status"]
            ),
            "Listing Removed",
        )

    def test_negative_restriction_language_does_not_skip(self):
        row = {
            "restriction_status": "No restrictions / no errors",
            "stock_status": "In Stock",
        }
        self.assertEqual(
            restriction_status_from_values(
                row["restriction_status"], row["stock_status"]
            ),
            "",
        )

    def test_stock_statuses_that_require_zero_inventory(self):
        self.assertTrue(stock_status_requires_zero("Out of Stock"))
        self.assertTrue(stock_status_requires_zero("LOW_STOCK"))
        self.assertFalse(stock_status_requires_zero(""))
        self.assertFalse(stock_status_requires_zero("Not Listed"))


if __name__ == "__main__":
    unittest.main()
