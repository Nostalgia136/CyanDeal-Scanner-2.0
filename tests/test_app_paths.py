import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from app_paths import user_data_dir

class AppPathsTests(unittest.TestCase):
    def test_uses_local_app_data_and_creates_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch.dict(os.environ, {"LOCALAPPDATA": folder}):
                path = user_data_dir()
                self.assertEqual(path, Path(folder) / "CyanDealScanner")
                self.assertTrue(path.is_dir())

if __name__ == "__main__":
    unittest.main()
