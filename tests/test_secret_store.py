import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import secret_store

class SecretStoreTests(unittest.TestCase):
    def test_round_trip_uses_encrypted_bytes_not_plaintext(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "key.dpapi"
            with patch.object(secret_store, "_protect", side_effect=lambda b: b"DPAPI:" + b[::-1]), \
                 patch.object(secret_store, "_unprotect", side_effect=lambda b: b[len(b"DPAPI:"):][::-1]):
                secret_store.save_secret("sample-secret", path)
                self.assertEqual(secret_store.load_secret(path), "sample-secret")
            self.assertNotIn(b"sample-secret", path.read_bytes())

    def test_empty_secret_does_not_overwrite_existing(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "key.dpapi"
            path.write_bytes(b"existing")
            secret_store.save_secret("", path)
            self.assertEqual(path.read_bytes(), b"existing")

    def test_missing_secret_returns_empty(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(secret_store.load_secret(Path(folder) / "missing.dpapi"), "")

if __name__ == "__main__":
    unittest.main()
