# Device-level authorization decision for multi-device sync

## Status

**Blocked pending a trusted token issuer and Firebase Emulator authorization tests.** The companion rules file on this security branch is a fail-closed candidate, not production-ready rules.

## Verified current behavior

- Every Windows installation signs in through Google and exchanges that identity for a Firebase Authentication session.
- All installations signed in to the same Google account have the same Firebase UID.
- The earlier account-only rules authorized every device under that UID and allowed clients to edit the device registry.
- A client-generated device ID is not proof of device identity. A local check of a mutable `revoked` field is not an authorization boundary.

## Candidate enforcement model

The candidate rules in `firebase.database.rules.json` require all of the following for account data access:

1. A Firebase-authenticated session for the matching owner UID.
2. A signed Firebase custom-token claim `device_id`.
3. A matching device record at `/users/{uid}/devices/{device_id}`.
4. A device record that is not marked revoked.
5. Device-registry writes are denied to ordinary desktop clients.
6. Lease writes are restricted to the claimed device, except that a different active device may replace an expired lease using the server's `now` value.
7. Handoff requests must identify the requesting device from the signed claim.

Because Firebase validates the custom token signature before exposing `auth.token.device_id` to Rules, a modified desktop client cannot simply invent this claim. The device registry must be writable only by a trusted issuer/admin component.

## Required trusted issuer

The current Google-to-Firebase sign-in flow does not mint a device-specific claim. A trusted issuer must:

- Verify the Google/Firebase owner identity.
- Enroll a device only after an explicit pairing approval from an already trusted device (or a similarly strong owner approval).
- Store enrollment and revocation state outside client-writable Realtime Database paths.
- Mint Firebase custom tokens containing the exact enrolled `device_id` claim.
- Refuse to mint new tokens for revoked devices.
- Keep all Admin SDK/service-account credentials server-side; never include them in the EXE or repository.

The desktop client's current `register_device` and `revoke_device` direct writes are incompatible with the candidate rules and must be replaced by issuer-mediated operations before the rules can be used.

## Free-tier constraint and options

Firebase Spark does not provide a trusted server-side custom-token issuer. Do not pretend that a desktop-only implementation can securely enforce device revocation.

Possible next designs:
- A small server-side token issuer on a service with a genuinely usable free tier, with explicit quota, billing and secret-management review.
- A weaker owner-trust model that openly drops the security guarantee of per-device revocation. This does not meet the current device-manager safety requirement and must not be silently selected.

No paid plan, billing account, hosted service, or external provider is to be enabled without the owner's explicit approval.

## Mandatory validation before production

- Run Firebase Emulator Suite authorization tests against the exact candidate rules.
- Prove unauthenticated and cross-UID access is denied.
- Prove a missing or mismatched device claim is denied.
- Prove an enrolled active device can access only its owner's data.
- Prove a revoked device is denied even when its old Firebase token remains unexpired.
- Prove a desktop client cannot register, un-revoke, or grant privileges to another device.
- Prove a device cannot overwrite another live lease, forge another device's lease, or clear another device's handoff request.
- Keep standalone scanning unchanged until all tests pass and the owner approves the issuer/cost model.
