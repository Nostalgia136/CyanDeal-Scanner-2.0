import tempfile
import unittest
from pathlib import Path

from category_scanner import (
    CATEGORIES,
    CategoryScanner,
    PriorityKeywordScanner,
    parse_priority_keywords,
)


class CategoryScannerTests(unittest.TestCase):
    def test_advances_and_persists_between_instances(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "category.json"
            scanner = CategoryScanner(path)
            first = scanner.current()
            self.assertEqual(scanner.advance(), first)
            second = CategoryScanner(path)
            self.assertEqual(second.current(), CATEGORIES[1])

    def test_parses_comma_separated_keywords_and_removes_duplicates(self):
        self.assertEqual(
            parse_priority_keywords(" loa bluetooth, loa jbl, loa bose, loa JBL ,, "),
            ["loa bluetooth", "loa jbl", "loa bose"],
        )

    def test_priority_keywords_rotate_and_persist(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "priority.json"
            scanner = PriorityKeywordScanner(path)
            keywords = ["loa bluetooth", "loa jbl", "loa bose"]
            self.assertEqual(scanner.take_next(keywords), "loa bluetooth")
            self.assertEqual(scanner.take_next(keywords), "loa jbl")
            restored = PriorityKeywordScanner(path)
            self.assertEqual(restored.take_next(keywords), "loa bose")
            self.assertEqual(restored.take_next(keywords), "loa bluetooth")

    def test_empty_priority_keywords_do_not_advance(self):
        with tempfile.TemporaryDirectory() as folder:
            scanner = PriorityKeywordScanner(Path(folder) / "priority.json")
            self.assertIsNone(scanner.take_next([]))
            self.assertFalse(scanner.path.exists())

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
