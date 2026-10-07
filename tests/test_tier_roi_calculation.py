import sys
import unittest

from core.pricing.roi_calculator import calculate_quantity_tier_roi, update_sheet_formulas
from core.sheets.column_map import (
    load_column_mappings_from_headers,
    ACTIVE_COL_POSITIONS,
    get_col_idx,
    get_col_letter,
)

class TestTierRoiCalculation(unittest.TestCase):
    def setUp(self):
        self.sample_headers = [
            "", "", "ASIN", "Link", "Item #", "Multiplier", "Restriction", "", "Stock", "Title",
            "Status", "", "Weight (LB)", "Target Base Price", "Price", "Amazon Fee", "Net Payout",
            "Shipping", "Cost", "Total Cost", "Profit", "Base ROI", "Margin %", "Disc",
            "QTY", "Dis Unit Price", "Shipping", "LB", "Total Price", "Dis Price", "Cost",
            "Total Cost", "Profit", "%age OFF", "ROI %",
            "Tier 1 Desc", "Tier 1 Qty", "Tier 1 Price", "Tier 1 ROI",
            "Tier 2 Desc", "Tier 2 Qty", "Tier 2 Price", "Tier 2 ROI",
            "Tier 3 Desc", "Tier 3 Qty", "Tier 3 Price", "Tier 3 ROI",
            "Tier 4 Desc", "Tier 4 Qty", "Tier 4 Price", "Tier 4 ROI",
            "Tier 5 Desc", "Tier 5 Qty", "Tier 5 Price", "Tier 5 ROI",
            "Run Date", "Run Time", "Reason", "Result"
        ]
        load_column_mappings_from_headers(self.sample_headers)

        self.sample_formulas = {
            'AA': '=IF(AND(AB1283>0,AB1283<=20),10.99,IF(AND(AB1283>20,AB1283<=50),AB1283*0.55,AB1283*0.6))+IF(AND(AE1283>0,AE1283<=20),1.5,0)',
            'AB': '=Y1283*N1283',
            'AC': '=Y1283*O1283',
            'AD': '=Z1283*Y1283',
            'AE': '=Y1283*S1283',
            'AF': '=AA1283+AE1283',
            'AG': '=(AD1283*0.85)-AF1283',
            'AH': '=(AC1283-AD1283)/AC1283',
            'AI': '=AG1283/AF1283',
            'BC': '=AG1283/AF1283',
            'tier_roi_formula': '=AG1283/AF1283',
        }
        update_sheet_formulas(self.sample_formulas)

    def test_row_1283_tier_roi_accuracy(self):
        # Row 1283: Qty 2, Price $16.89, Cost $8.31, Weight 3.5 lb
        # True: Landed cost = 29.11, Revenue = 33.78, Profit = -0.40, ROI = -1.36%
        # Must NOT be 37.91% (%age OFF)!
        m2 = calculate_quantity_tier_roi(unit_selling_price=16.89, unit_buy_cost=8.31, weight_lbs=3.5, quantity=2)
        self.assertAlmostEqual(m2["computed_roi_pct"], -1.36, places=1)
        self.assertLess(m2["computed_roi_pct"], 2.0, "Qty 2 must be unprofitable at -1.36%")

        # Qty 4: Price $14.60, Cost $8.31, Weight 3.5 lb
        # True: Landed cost = 44.23, Revenue = 58.40, Profit = 5.41, ROI = 12.23%
        m4 = calculate_quantity_tier_roi(unit_selling_price=14.60, unit_buy_cost=8.31, weight_lbs=3.5, quantity=4)
        self.assertAlmostEqual(m4["computed_roi_pct"], 12.23, places=1)
        self.assertGreaterEqual(m4["computed_roi_pct"], 2.0, "Qty 4 must be profitable at 12.23%")

    def test_row_1288_tier_roi_accuracy(self):
        # Row 1288: Qty 2, Price $21.99, Cost $8.62, Weight 4.11 lb
        # True: Landed cost = 29.73, Revenue = 43.98, Profit = 7.65, ROI = 25.74%
        # Must NOT be 68.60%!
        m2 = calculate_quantity_tier_roi(unit_selling_price=21.99, unit_buy_cost=8.62, weight_lbs=4.11, quantity=2)
        self.assertAlmostEqual(m2["computed_roi_pct"], 25.74, places=1)

    def test_row_1286_tier_roi_accuracy(self):
        # Row 1286: Qty 2, Price $10.19, Cost $5.25, Weight 2.59 lb
        # True: Landed cost = 22.99, Revenue = 20.38, Profit = -5.67, ROI = -24.65%
        # Must NOT be 29.77%!
        m2 = calculate_quantity_tier_roi(unit_selling_price=10.19, unit_buy_cost=5.25, weight_lbs=2.59, quantity=2)
        self.assertAlmostEqual(m2["computed_roi_pct"], -24.65, places=1)
        self.assertLess(m2["computed_roi_pct"], 0.0, "Qty 2 is heavily negative")

    def test_pct_off_never_pollutes_tier_roi(self):
        # Even if tier_roi_col points to AH (%age OFF), bot guards and uses baseline profit/cost
        ACTIVE_COL_POSITIONS["roi"] = 34  # Force Col AH
        m = calculate_quantity_tier_roi(unit_selling_price=16.89, unit_buy_cost=8.31, weight_lbs=3.5, quantity=2)
        self.assertAlmostEqual(m["computed_roi_pct"], -1.36, places=1)
        self.assertNotEqual(m["computed_roi_pct"], m["tier_pct_off"])

if __name__ == "__main__":
    unittest.main()
