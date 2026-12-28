# Firebase Realtime Database Rules

The app uses these user-owned namespaces: `config`, `devices`,
`runtime`, `scanner`, and `audit`. The database is deny-by-default.
Read and write grants are attached to `/users/{uid}/{namespace}`, not to
`/users/{uid}`. Each namespace grant checks that the Firebase ID token is
authenticated, that `auth.uid` matches `{uid}`, and that the namespace is
one of the five documented values. Unknown namespace paths therefore do not
inherit a broad user-level read/write grant.

These rules provide **account-level isolation only**. Every device signed in
to the same Firebase account has the same `auth.uid`; a client-generated
device ID is not an authorization credential. Consequently, these rules do
not enforce per-device revocation or prevent another signed-in device from
accessing the account's allowed namespaces. Do not describe device revocation
as a security boundary until a trusted issuer/backend supplies verifiable
device-specific token claims (or an equivalent server-enforced mechanism)
and the rules validate those claims. The desktop client must fail closed if
that authorization mechanism is not configured.

## Publish

1. Keep the Firebase Realtime Database in locked mode.
2. Run Firebase Emulator Suite authorization tests against these exact rules.
3. Verify unauthenticated access, cross-UID access, allowed owner access,
   and unknown namespace read/write denial.
4. Separately verify device-level authorization with the trusted issuer
   before enabling multi-device cloud sync.
5. Only then review and publish the complete `firebase.database.rules.json`.

Do not use public read/write rules and do not put Bot Tokens, OAuth refresh
tokens, passphrases, service-account credentials, or DPAPI blobs in the
database. Bot Tokens must remain inside the authenticated-encryption envelope
defined by `shared_secret.py`.

## Validation status

`tests/test_firebase_rules.py` checks the structure of the checked-in rules
document, including namespace-level read/write conditions. It does not execute
the Firebase Rules Engine and is not a substitute for emulator authorization
tests. Production cloud sync remains blocked until emulator tests and a
trusted per-device authorization design are implemented and verified.
