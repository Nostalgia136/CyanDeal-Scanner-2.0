import copy
import unittest

from shared_secret import (
    KDF_ITERATIONS,
    SharedSecretError,
    decrypt_shared_bot_token,
    encrypt_shared_bot_token,
)


PASSPHRASE = "CyanDeal-test-passphrase-2026"


class SharedSecretTests(unittest.TestCase):
    def test_round_trip_never_exposes_plaintext_in_cloud_payload(self):
        token = "123456789:TEST-telegram-bot-token"
        payload = encrypt_shared_bot_token(token, PASSPHRASE)
        self.assertEqual(decrypt_shared_bot_token(payload, PASSPHRASE), token)
        self.assertNotIn(token, repr(payload))
        self.assertEqual(payload["iterations"], KDF_ITERATIONS)

    def test_each_encryption_uses_fresh_salt_and_nonce(self):
        first = encrypt_shared_bot_token("token-value", PASSPHRASE)
        second = encrypt_shared_bot_token("token-value", PASSPHRASE)
        self.assertNotEqual(first["salt"], second["salt"])
        self.assertNotEqual(first["nonce"], second["nonce"])

    def test_wrong_passphrase_fails_closed(self):
        payload = encrypt_shared_bot_token("token-value", PASSPHRASE)
        with self.assertRaises(SharedSecretError):
            decrypt_shared_bot_token(payload, "wrong-passphrase-2026")

    def test_tampered_ciphertext_fails_closed(self):
        payload = encrypt_shared_bot_token("token-value", PASSPHRASE)
        tampered = copy.deepcopy(payload)
        tampered["ciphertext"] = tampered["ciphertext"][:-2] + "AA"
        with self.assertRaises(SharedSecretError):
            decrypt_shared_bot_token(tampered, PASSPHRASE)

    def test_unsupported_parameters_are_rejected_before_kdf(self):
        payload = encrypt_shared_bot_token("token-value", PASSPHRASE)
        payload["iterations"] = 1
        with self.assertRaises(SharedSecretError):
            decrypt_shared_bot_token(payload, PASSPHRASE)

    def test_short_passphrase_is_rejected(self):
        with self.assertRaises(SharedSecretError):
            encrypt_shared_bot_token("token-value", "too-short")

    def test_empty_token_is_rejected(self):
        with self.assertRaises(SharedSecretError):
            encrypt_shared_bot_token("", PASSPHRASE)


if __name__ == "__main__":
    unittest.main()
