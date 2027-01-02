# Trusted device-token issuer: implementation plan

## Current decision

The desktop client must not mint its own device authorization claim. The candidate Realtime Database rules require a signed Firebase custom-token claim named `device_id`. A trusted server must authenticate the owner, approve enrollment, maintain revocation state, and mint the custom token.

## Free-tier candidate reviewed on 2026-12-29

Cloudflare Workers Free is a plausible deployment target for a small issuer:
- Workers Free currently includes 100,000 requests/day and a 10 ms CPU budget per invocation.
- D1 Free currently includes 5 million rows read/day, 100,000 rows written/day, and 5 GB total storage.
- Cloudflare Worker secrets are encrypted bindings and are the appropriate place for server credentials; do not put credentials in `vars`, source control, or the Windows EXE.
- Exceeding Free limits can cause requests/queries to fail; do not enable a paid plan or billing upgrade as an automatic fallback.

Official references:
- https://developers.cloudflare.com/workers/platform/limits/
- https://developers.cloudflare.com/d1/platform/pricing/
- https://developers.cloudflare.com/workers/configuration/secrets/
- https://firebase.google.com/docs/auth/admin/create-custom-tokens

This is a feasibility candidate, not a deployed or approved service. The Firebase service-account signing credential is highly privileged: Firebase documents that a service-account key can mint tokens for any UID and supply custom claims. It must be stored only as a Cloudflare secret, tightly restricted, never exposed to the desktop, and never committed.

## Required request flow

1. Desktop completes the existing Google-to-Firebase sign-in and obtains a Firebase ID token.
2. Desktop calls the issuer over HTTPS with that ID token, a device ID/label, and a random 256-bit installation proof secret stored locally with Windows DPAPI.
3. Issuer verifies the Firebase ID token and obtains the canonical Firebase UID; it never trusts a UID supplied by the client.
4. First device enrollment is owner-authorized. Additional devices require a short-lived, one-time pairing approval created by an already enrolled active device.
5. Issuer stores device IDs, role, approval state, revocation state, and only a peppered hash of each installation proof secret in D1. The desktop cannot write this database or read the stored proof hash.
6. Issuer mints a Firebase custom token for the owner UID with signed `device_id` claim only when the device is approved and active.
7. Desktop exchanges that custom token using Firebase Auth `signInWithCustomToken`, then uses the resulting ID token for Realtime Database access.
8. Revocation is enforced at the issuer on every refresh/custom-token request. Existing Firebase ID tokens may remain valid until expiry; the client must force-refresh promptly after a revoke event and the rules must check the authoritative revoked record on each DB request.
9. Device registration/revocation endpoints must require owner authentication and enforce role/capacity limits server-side.

## Security requirements before deployment

- Never accept `uid`, `device_id`, role, or approval state as authoritative merely because the client supplied them.
- Pairing codes must be cryptographically random, short-lived, one-time, rate-limited, and bound to the owner UID and target device.
- Protect against replay, brute force, duplicate enrollment, and concurrent first-device registration.
- Store only hashes of one-time pairing codes and installation proof secrets. Require proof possession on session issuance, pairing creation, device listing, and revocation.
- Use D1 transactions/conditional updates to prevent two concurrent clients claiming the same pairing approval or preferred role.
- Restrict CORS to the desktop's actual callback needs; do not rely on CORS as authentication.
- Add issuer unit tests for invalid/expired Firebase tokens, wrong UID, copied device IDs with incorrect proof secrets, replayed pairing codes, revoked devices, role limits, and race conditions.
- DPAPI protects the proof secret at rest and against casual cross-machine file copying; it is not hardware attestation and cannot protect against malicious code running as the same Windows user.
- Add an explicit spending/billing guard in the Cloudflare account. Do not switch to Workers Paid without the owner's approval.
- Keep production rules unpublished until Emulator Suite tests pass and the issuer is deployed and reviewed.

## Desktop integration work remaining

- Add a token-exchange client with short timeouts, safe retry behavior, and clear errors.
- Replace direct client calls to `register_device` and `revoke_device`; the current calls are incompatible with the candidate rules.
- Keep the refresh-token session protected by Windows DPAPI; never persist the custom token or signing material.
- Recreate the Firebase REST client using the custom-token-derived ID token and refresh that session safely.
- Add explicit first-device bootstrap and secondary-device pairing UI.
- Connect the account/device panel, shared-config sync, watcher checkpoint sync, and scanner lease controller to desktop startup/shutdown.
- Fail closed for cloud-controlled scanner startup: if the lease cannot be acquired or renewed, stop the watcher before another device can take over.
- Preserve standalone local scanning when cloud sync is not configured; do not block Build #609.

## Release gate

No merge into the app branch, production rules publication, or EXE replacement until:
1. Firebase Emulator authorization tests pass.
2. Issuer tests pass.
3. Two real devices can pair, sync, hand off, revoke, and recover from network loss without duplicate Telegram sends.
4. Build #609 standalone behavior remains unchanged when sync is disabled.
