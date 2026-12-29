# Firebase Realtime Database Rules

## Candidate policy

The security branch replaces the earlier UID-only namespace grant with a fail-closed device-claim policy. Access requires a Firebase custom-token claim named `device_id`, a matching device record under the same owner UID, and a record that is not revoked.

The `devices` registry is readable by an enrolled active device but is not writable by desktop clients. Device enrollment and revocation must be performed by a trusted server-side issuer/admin component. Runtime paths have separate rules; there is no broad `runtime` parent grant. Lease writes are bound to the signed device claim and permit takeover only after the prior lease expires according to Firebase Rules' server-side `now`.

## Important limitation

Google sign-in alone does not provide the custom `device_id` claim. The current desktop client still contains direct device-registry writes and does not yet call a trusted issuer. Therefore these candidate rules will deny the current client and must **not** be published as a working setup. This is intentional fail-closed behavior, not a completed sync feature.

Firebase Spark does not provide a trusted custom-token issuer. Any hosted issuer proposal must be reviewed for actual free-tier limits, secret storage, operational reliability and billing risk before adoption. Never embed an Admin SDK service-account key in the EXE.

## Validation

The Python tests in `tests/test_firebase_rules.py` check the shape of the checked-in policy. They do not execute the Firebase Rules Engine. Before any real Firebase test or production use, add and run Firebase Emulator Suite tests proving:

- Unauthenticated and cross-UID reads/writes are denied.
- Missing, mismatched, unregistered and revoked device claims are denied.
- Device clients cannot write the device registry or restore a revoked record.
- A device can acquire a free/expired lease but cannot overwrite another active device's lease.
- A device cannot clear another device's handoff request.

Do not use Test mode, public read/write rules, or service-account credentials in the desktop application.
