import unittest

from core.pricing.quantity_runs import (
    choose_profitable_candidate,
    choose_roi_candidate,
    group_quantity_observations,
    is_own_seller,
)


class QuantityRunTests(unittest.TestCase):
    def test_terminal_constant_run_uses_double_plus(self):
        observations = [
            {"qty": qty, "price": 10.0, "seller": "Other Seller"}
            for qty in range(1, 31)
        ]
        groups = group_quantity_observations(observations, scan_complete=True)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["desc"], "QTY 1++ | $10.00 | Other Seller")

    def test_row_specific_terminal_limit_uses_double_plus(self):
        observations = [
            {"qty": qty, "price": 10.0, "seller": "Other Seller"}
            for qty in range(1, 4)
        ]
        groups = group_quantity_observations(
            observations, scan_complete=True, max_quantity=3
        )
        self.assertEqual(groups[0]["desc"], "QTY 1++ | $10.00 | Other Seller")

    def test_price_changes_create_ranges_and_keep_sellers(self):
        observations = [
            {"qty": 1, "price": 10.0, "seller": "Seller A"},
            {"qty": 2, "price": 10.0, "seller": "Seller A"},
            {"qty": 3, "price": 9.5, "seller": "Mega Mercato"},
            {"qty": 4, "price": 9.5, "seller": "Mega Mercato"},
            {"qty": 5, "price": 9.0, "seller": "Seller B"},
        ]
        groups = group_quantity_observations(observations)
        self.assertEqual(groups[0]["desc"], "QTY 1-2 | $10.00 | Seller A")
        self.assertEqual(groups[1]["desc"], "QTY 3-4 | $9.50 | Mega Mercato")
        self.assertTrue(is_own_seller(groups[1]["seller"]))

    def test_only_five_price_runs_total_are_kept(self):
        observations = [
            {"qty": qty, "price": 20.0 - qty, "seller": f"Seller {qty}"}
            for qty in range(1, 10)
        ]
        self.assertEqual(len(group_quantity_observations(observations)), 5)

    def test_earliest_profitable_quantity_is_selected(self):
        selected = choose_roi_candidate([
            {"qty": 5, "roi_pct": -1.0},
            {"qty": 6, "roi_pct": 1.5},
            {"qty": 7, "roi_pct": 2.1},
            {"qty": 8, "roi_pct": 3.0},
        ], 2.0)
        self.assertEqual(selected["qty"], 7)

    def test_best_of_five_is_shown_when_none_is_profitable(self):
        selected = choose_roi_candidate([
            {"qty": 5, "roi_pct": -3.0},
            {"qty": 6, "roi_pct": -1.0},
        ], 2.0)
        self.assertEqual(selected["qty"], 6)

    def test_mega_candidate_moves_to_first_profitable_quantity(self):
        selected = choose_profitable_candidate([
            {"qty": 5, "price": 40.0, "roi_pct": -1.0},
            {"qty": 6, "price": 40.0, "roi_pct": 1.5},
            {"qty": 7, "price": 40.0, "roi_pct": 2.1},
            {"qty": 8, "price": 40.0, "roi_pct": 3.0},
        ], 2.0)
        self.assertEqual(selected["qty"], 7)

    def test_unprofitable_mega_candidate_is_not_reapplied(self):
        selected = choose_profitable_candidate([
            {"qty": 5, "price": 40.0, "roi_pct": -1.0},
            {"qty": 6, "price": 40.0, "roi_pct": 1.5},
        ], 2.0)
        self.assertIsNone(selected)


if __name__ == "__main__":
    unittest.main()
