import unittest

from core.scraper.parsers import clean_price


class TestPriceParser(unittest.TestCase):
    def test_selects_one_price_from_mixed_text(self):
        self.assertEqual(clean_price("Now $12.99, was $15.99"), 12.99)

    def test_handles_thousands_separator(self):
        self.assertEqual(clean_price("$1,234.56"), 1234.56)

    def test_rejects_missing_price(self):
        self.assertEqual(clean_price("Unavailable"), 0.0)


if __name__ == "__main__":
    unittest.main()
