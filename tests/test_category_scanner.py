import tempfile
import unittest
from pathlib import Path

from category_scanner import CATEGORIES, CategoryScanner


class CategoryScannerTests(unittest.TestCase):
    def test_advances_and_persists_between_instances(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "category.json"
            scanner = CategoryScanner(path)
            first = scanner.current()
            self.assertEqual(scanner.advance(), first)
            second = CategoryScanner(path)
            self.assertEqual(second.current(), CATEGORIES[1])

    def test_wraps_after_last_category(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "category.json"
            path.write_text('{"index": 999}', encoding="utf-8")
            scanner = CategoryScanner(path)
            self.assertEqual(scanner.index, 999 % len(CATEGORIES))
            scanner.advance()
            self.assertEqual(scanner.index, (999 + 1) % len(CATEGORIES))


if __name__ == "__main__":
    unittest.main()
