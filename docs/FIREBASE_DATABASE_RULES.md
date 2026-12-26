# Firebase Realtime Database Rules

The app uses the following user-owned namespaces: `config`, `devices`,
`runtime`, `scanner`, and `audit`. The database is deny-by-default.
A signed-in Firebase user can read and write only
`/users/{their-auth.uid}/`; all other UIDs and all unauthenticated access
are denied. Unknown top-level namespaces are rejected by validation.

## Publish

1. Open Firebase Console → Realtime Database → Rules.
2. Review `firebase.database.rules.json` in this repository.
3. Paste the complete rules document and publish only after the emulator
   authorization tests have been run against the Firebase project schema.
4. Keep the database in locked mode until these rules are published.

Do not use public read/write rules and do not put Bot Tokens, OAuth refresh
tokens, passphrases, service-account credentials, or DPAPI blobs in the
database. Bot Tokens must remain inside the authenticated-encryption envelope
defined by `shared_secret.py`.

## Validation status

The Python test `tests/test_firebase_rules.py` checks that the checked-in
rules remain deny-by-default and UID-scoped. It is a document regression
test, not a Firebase Rules Engine test. Firebase Emulator Suite tests for
unauthenticated access, cross-UID access, allowed owner access, and unknown
namespace rejection are still required before enabling cloud sync.
