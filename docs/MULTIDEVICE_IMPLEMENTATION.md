# CyanDeal Multi-Device — implementation scope

## Confirmed product decisions

- The product remains **Telegram-only**. TinyFish, marketplace crawling, and product-link analysis are out of scope.
- Sign-in is **Continue with Google**, backed by Firebase Authentication.
- The first Windows device is marked as the preferred device. A second regular device is paired as its standby.
- A temporary third device may be added when both regular devices are unavailable. The owner can revoke/replace devices from the device manager.
- At most one device may hold the scanner lease and send deal alerts at a time.
- If the active device loses connectivity, it must stop scanning when its cloud lease can no longer be renewed. A connected standby/temporary device may take over only after the previous lease expires and an ETag-conditional acquisition succeeds.
- When a higher-priority device reconnects (preferred before standby, standby before temporary), it may request a handoff from the current lower-priority owner. The owner must stop and release before takeover; otherwise the requester waits for lease expiry. Never run both watchers.
- One-device use remains local and independent. If only one device is registered, CyanDeal keeps its configuration and watcher state local; the cloud stores only the minimum account/device registration needed to notice a second sign-in. Actual configuration/history synchronization starts only when a second device is present. The existing standalone mode does not require an account/backend.
- The existing EXE remains the known-good release until the owner tests and approves a separate multi-device beta.
- Android APK is a later phase, after Windows multi-device behavior is validated.

## Free-tier backend candidate

Use Firebase Authentication (Google provider) and Firebase Realtime Database on the no-cost Spark plan as the first implementation target.

- No billing account or paid Cloud Functions are required for the planned personal device count.
- The user must create and own the Firebase project and configure the Google OAuth desktop client.
- Firebase Web API key, Realtime Database URL, and Google OAuth client ID are public project configuration, not account passwords.
- Never embed a Firebase service-account key or admin credential in the EXE.
- Store each device's Firebase refresh token locally using Windows DPAPI. Never upload Firebase refresh tokens or DPAPI blobs to shared configuration.
- **Approved product requirement:** Telegram Bot Token must be shared across the owner's registered devices. A first encryption primitive is now implemented on the beta branch: AES-256-GCM with PBKDF2-HMAC-SHA256 (600,000 iterations), random per-payload salt and nonce, and authenticated version metadata. Only ciphertext is intended for Realtime Database; the owner supplies a passphrase of at least 16 characters on each device. Wrong passphrases and modified payloads fail closed. This primitive is not yet wired into UI/config synchronization, and must not be described as a completed end-to-end feature until integration, local DPAPI caching, migration, and multi-device tests pass. Never store plaintext token/passphrase in Firebase or copy a DPAPI blob between Windows profiles.
- Until the secure shared-token design is implemented and tested, multi-device scanning must remain a beta-only capability. Do not silently fall back to plaintext token storage or claim the shared-token requirement is complete.
- Do not silently upgrade Firebase to a paid plan. Show a clear quota/offline warning and preserve local configuration.

## Shared data model

/users/{uid}/
  config/                         # non-secret filters and enabled Telegram channels
  runtime/
    desired_state                  # stopped | running
    generation                     # incremented for each global Start/Stop
    updated_at
    updated_by_device
    active_lease/
      device_id
      lease_id
      heartbeat_at
      expires_at
  devices/{device_id}/
    label
    role                            # preferred | standby | temporary
    created_at
    presence/
      online
      app_version
      last_seen_at
  scanner/
    checkpoint/                     # channel cursors and sent-deal fingerprints
    diagnostics/                    # bounded current status
    recent_alerts/                  # bounded history
    expanded_alerts/                # Xem thêm payloads with expiry
  audit/                            # bounded device and control events

No secrets are stored under this namespace.

## Safety rules for scanner leadership

1. Firebase Authentication must succeed before a device can access its own UID namespace.
2. Every device has a stable random device ID stored locally.
3. A scanner may start only after it acquires the active lease using Firebase ETag + If-Match; last-write-wins is forbidden.
4. The lease is short-lived and renewed regularly. The scanner must stop sending if renewal fails or the lease safety margin is reached.
5. Only the lease owner runs the Telegram channel watcher and Telegram Bot getUpdates long-polling. This prevents Telegram 409 conflicts.
6. Start/Stop commands are versioned with a generation number. A stale device cannot undo a newer command.
7. A standby may take over only after lease expiry and a successful conditional write. If two devices race, only one ETag write can win.
8. A higher-priority device returning online requests handoff; the current owner stops and releases first. If handoff cannot complete, it waits for expiry.
9. On cloud partition, the current leader stops before its lease becomes unsafe. Other devices wait for lease expiry; do not risk split-brain.
10. If every device is off, no scanning occurs. Firebase coordinates devices; it is not a hosted 24/7 scanner.
11. Telegram send and Firebase checkpoint cannot form one atomic transaction. A crash in the narrow interval after Telegram accepts a message but before its checkpoint commits can still cause one duplicate after failover. Add idempotency guards and make this limitation visible.

## Phased delivery

### Phase 1 — authentication and device identity
- Google OAuth desktop flow with PKCE and Firebase Authentication.
- Local device ID and DPAPI-protected Firebase refresh token.
- Configuration validation and clear account/offline status.
- Automated tests with mocked HTTP responses.
- No scanner behavior change.

### Phase 2 — cloud sync and device manager
- Realtime listener and reconnect/backoff.
- Sync non-secret channels, filters, preferences, bounded diagnostics and recent alerts.
- Show preferred, standby and temporary device roles.
- Allow revoking/replacing a device.
- Preserve local JSON as cache and offline fallback.
- Resolve concurrent edits by server version; never overwrite newer cloud config with stale local state.

### Phase 3 — exclusive scanner lease
- ETag-based lease acquire, heartbeat, expiry, release and handoff.
- Gate watcher and Telegram admin long-poll behind the same lease.
- Global Start/Stop and status propagation.
- Tests for simultaneous Start, network loss, power loss, delayed heartbeat, stale lease, preferred-device return, temporary-device takeover and Telegram update polling exclusivity.
- Do not enable automatic takeover until all concurrency tests pass.

### Phase 4 — shared scanner checkpoints
- Versioned channel cursors, sent fingerprints, recent alerts and expanded Xem thêm payloads.
- Merge cursors monotonically and fingerprints by unique key/expiry.
- Test failover and restart without replaying old channel posts or losing Xem thêm content.

### Phase 5 — Windows beta
- Run full unit suite, static checks and Windows EXE build.
- Publish a separate beta artifact.
- Test on two real Windows PCs and one temporary device: sign-in, sync, role selection, global Start/Stop, failover, preferred-device return, no dual sender, no Telegram 409 conflict, and no unnecessary duplicate alerts.
- Keep the existing standalone EXE untouched. Promote only after user acceptance.

### Phase 6 — Android APK feasibility/build
- Begin only after Windows multi-device is accepted.
- First APK release should be a remote control/status client.
- Direct Android scanning is a separate optional capability because Android background execution and network restrictions need independent testing.

## Rollback

- Sign out/disconnect cloud without deleting local watcher state.
- If cloud authentication or lease coordination is unavailable, do not silently start another scanner.
- The standalone one-PC mode remains available.
- Keep the previous EXE and all existing branches intact until the owner approves promotion.
