# Device-level authorization decision for multi-device sync

## Status

Blocked pending an authorization design that can be enforced by Firebase, not merely by the desktop client.

## Verified current behavior

- Every Windows installation signs in through Google and exchanges that identity for a Firebase Authentication session.
- The session stores the Firebase UID and ID/refresh tokens locally.
- Realtime Database rules authorize reads and writes by `auth.uid === $uid`.
- All installations signed in to the same Google account therefore enter the same UID namespace.
- The lease client reads `/users/{uid}/devices/{device_id}` and checks the mutable `revoked` field before acquiring or renewing a lease.

## Security consequence

The current rules do not distinguish one registered device from another. A client authenticated as the same UID can read and write the device registry, including its own or another device's `revoked` field. The check in `acquire_lease` / `renew_lease` is therefore a client-side convention, not an authorization boundary. A modified or compromised client can bypass it.

Do not describe device revocation as secure, do not enable production sync, and do not connect the lease to the live Telegram watcher while this remains unresolved.

## Designs that could enforce device identity

1. **Trusted token issuer:** a trusted service validates the Google account, device enrollment and revocation state, then issues a Firebase custom token carrying a device identifier/authorization claim. Database Rules can require that claim to match the path device. The issuer must be the only authority that can mint these claims. This needs a securely operated server-side component and must be cost-reviewed; never ship a service-account key in the EXE.
2. **Separate device identities:** each installation receives a distinct Firebase Auth identity and a trusted enrollment process binds it to the owner. The binding and revocation authority must not be writable by ordinary device clients. Google sign-in alone does not establish this binding.
3. **Explicitly weaker owner-account model:** retain UID-wide access and remove any claim that revocation isolates a device. This is not acceptable for the planned device manager and exclusive scanner safety requirements without an explicit product/security decision.

## Required validation before production

- Firebase Emulator Suite tests must prove unauthenticated denial, cross-owner denial, allowed enrolled-device access, denied unregistered-device access, and denied revoked-device access.
- Tests must prove a client cannot register, un-revoke, or grant privileges to another device by writing directly to Realtime Database.
- Lease acquisition and renewal must fail closed when device authorization cannot be proven.
- Keep the existing standalone scanner path unchanged while this work is blocked.
- Do not publish the rules or enable cloud sync until the above tests pass and the trusted enrollment/revocation authority is documented.

## Cost constraint

The project targets Firebase Spark/free-tier operation. Any proposal requiring Cloud Functions, Cloud Run, a paid Firebase plan, or another hosted service must be evaluated for actual cost and presented as a trade-off before adoption. Never silently enable billing.
