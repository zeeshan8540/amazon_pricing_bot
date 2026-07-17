import unittest

from core.pricing.roi_price_solver import find_minimum_price_for_roi


class RoiPriceSolverTests(unittest.TestCase):
    def test_keeps_price_when_roi_is_already_two_percent(self):
        result = find_minimum_price_for_roi(10.0, 2.0, lambda _price: 99)
        self.assertFalse(result["changed"])
        self.assertEqual(result["price"], 10.0)

    def test_finds_lowest_cent_that_reaches_target(self):
        result = find_minimum_price_for_roi(
            10.0,
            0.0,
            lambda price: (price - 10.0) * 4.0,
        )
        self.assertTrue(result["changed"])
        self.assertEqual(result["price"], 10.5)
        self.assertGreaterEqual(result["roi_pct"], 2.0)

    def test_rejects_unreachable_target(self):
        with self.assertRaises(RuntimeError):
            find_minimum_price_for_roi(10.0, -5.0, lambda _price: -1.0)


if __name__ == "__main__":
    unittest.main()
