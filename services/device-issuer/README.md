# CyanDeal trusted device issuer (Cloudflare Worker)

## Status

Prototype implementation only. It is not deployed. A draft Windows integration exists on a separate branch, but this service must not be used as a production authorization service until the release gates below pass. No secrets or live cloud resources are included in this repository.

## Responsibilities

- Verify Firebase owner ID tokens against the Firebase project's Secure Token signing keys, issuer and audience.
- Bootstrap exactly one first device for an account; all additional devices must redeem a short-lived, one-time pairing code created by an active enrolled device.
- Keep enrollment and revocation state in D1, outside client-writable Firebase paths.
- Bind each enrollment to a random per-installation proof secret stored locally with Windows DPAPI; D1 stores only a peppered SHA-256 hash, and every session/pairing/device-management request proves possession. Copying the public device ID alone is insufficient.
- Sign Firebase custom tokens with a server-held service-account key and a signed `device_id` claim.
- Exchange custom tokens for Firebase ID/refresh tokens.
- Mirror device records into Realtime Database using a server-side OAuth access token so the candidate Rules can check revocation.
- Never return service-account material or Admin access tokens to the desktop client.

## API

All POST requests use JSON.

| Endpoint | Request fields | Purpose |
|---|---|---|
| `POST /v1/session` | `id_token, device_id, label, device_secret` | Bootstrap first device or issue a session for an already enrolled device |
| `POST /v1/pairing/create` | `id_token, device_id, device_secret` | Create a 5-minute one-time code from an active device |
| `POST /v1/pairing/redeem` | `id_token, device_id, label, pairing_code, device_secret` | Enroll a second/third device and issue its claimed session |
| `POST /v1/devices` | `id_token, device_id, device_secret` | List devices for the owner |
| `POST /v1/devices/revoke` | `id_token, device_id, target_device_id, device_secret` | Revoke a different device and mirror the revocation to RTDB |

Device IDs must be 32-character hexadecimal IDs, matching the current desktop UUID-hex format. Each installation also generates a 256-bit random proof secret stored under Windows DPAPI; only a peppered SHA-256 hash is stored in D1. Pairing codes have 80 bits of randomness, are stored only as a peppered SHA-256 digest, expire after five minutes, and are single-use. Pairing attempts are limited per owner account. Three partial unique indexes reserve exactly one active preferred, standby, and temporary slot per owner. The Worker selects the first missing role; concurrent requests that race for the same slot fail closed at the D1 constraint instead of enrolling a fourth device or creating duplicate roles.

## Deployment prerequisites (owner action required)

1. Create a **fresh** Cloudflare D1 database and apply `schema.sql`. Do not use migration `0002_add_device_secret_hash.sql` as a production upgrade for a populated database: its legacy rows receive an empty proof hash and cannot authenticate under the new device-proof requirement. A safe legacy-device re-enrollment/reset workflow is not implemented yet. If a populated earlier database ever exists, stop and design/test an explicit account recovery and device re-enrollment plan before changing it.
2. Configure the Worker D1 binding in `wrangler.toml` with the actual database ID.
3. Set non-secret Firebase project values in Worker configuration: project ID, Realtime Database HTTPS URL, Firebase Web API key, and the exact allowed browser origin. Native Windows HTTP requests have no Origin header and are allowed; browser requests must match the configured origin.
4. Create a dedicated Google service account for this issuer. Grant only the permissions needed to mint Firebase custom tokens and write the Firebase Realtime Database device registry. Confirm the service account belongs to the same Firebase project.
5. Store the complete service-account JSON using `wrangler secret put SERVICE_ACCOUNT_JSON`. Never put it in `vars`, Git, a desktop config file, or the EXE.
6. Generate a high-entropy random value and store it with `wrangler secret put PAIRING_PEPPER`.
7. Confirm Cloudflare account limits and billing controls before deployment. Do not enable a paid plan or automatic upgrade without explicit approval.
8. Deploy only to a test Firebase project first, then run the full Emulator and real-device validation.

## Local checks

From this directory:

```sh
npm install
npm run check
npx wrangler d1 execute cyandeal-device-issuer --local --file=./schema.sql
npx wrangler dev
```

The local worker still needs test Firebase configuration and a test service-account secret to exercise authenticated endpoints. Do not use production credentials for local tests.

## Known limitations / required hardening

- This initial implementation is a prototype. Add automated tests for token verification, first-device races, pairing replay/expiry/rate limits, revocation retries, custom-token claim contents, and RTDB Admin writes before deployment.
- D1 and RTDB updates are not one distributed transaction. The implementation retries a repeated revoke so a failed RTDB mirror can be repaired; add a reconciliation job/health alert before production.
- Add explicit account/device quotas and abuse monitoring. Request bodies are currently capped at 16 KiB; retain regression coverage for this limit.
- Verify the exact Cloudflare Free quotas and Firebase service-account IAM permissions at deployment time.
- Realtime Database Rules Emulator tests must run against the same rules file intended for production.
- Do not expose this issuer URL in a user release until the desktop integration uses it and all tests pass.
- **Legacy migration warning (2026-12-30):** migration `0002_add_device_secret_hash.sql` is schema-only. Existing rows receive `device_secret_hash=''`; the Worker will reject those installations because their locally-held proof secret was never enrolled. The migration test verifies schema/index creation, not continuity of authentication for legacy devices. There is no deployed production D1 database. Use the current fresh `schema.sql` for first deployment; do not apply migration `0002` to a populated database without a separately implemented and tested recovery/re-enrollment path.
