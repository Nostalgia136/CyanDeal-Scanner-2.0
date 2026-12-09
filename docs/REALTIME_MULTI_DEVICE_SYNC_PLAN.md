# CyanDeal multi-device realtime sync — implementation plan

## Goals

- One personal CyanDeal installation can be opened on multiple Windows PCs.
- Every connected window shows the same authoritative run state, channel configuration, recent alerts, and diagnostics with near-realtime updates.
- A command issued from any connected PC (start, stop, configuration changes) is applied to the single active scanner.
- At most one PC owns the scanner lease and sends deal alerts at a time.
- If the active PC exits or loses connectivity, another connected PC may take over after the lease expires.
- Existing single-PC operation remains usable when cloud sync is not configured or temporarily unavailable.
- Do not synchronize Telegram Bot Tokens or other secrets in plaintext. Each Windows installation keeps its own DPAPI-protected token.

## Current architecture findings (baseline commit a2041a2)

- `desktop_app.py` starts a local watcher thread from `start()`; `_poll_loop()` calls `TelegramChannelWatcher.poll()` every ~30 seconds.
- `TelegramChannelWatcher` stores channel cursors, diagnostics, sent-deal fingerprints, recent alerts, and expanded-alert payloads in a local JSON file.
- `AdminUserStore` stores Owner/Admin state locally.
- `TelegramAdminBot.run()` long-polls Telegram `getUpdates` and persists its update offset locally. Starting this bot on two PCs with the same token can cause Telegram 409 polling conflicts and split update consumption.
- Telegram Bot Token is stored with Windows DPAPI, which is machine/user-context specific and must not be copied as an encrypted file to another PC.
- The scanner and Telegram command bot currently start independently on each PC. They must be placed behind a single distributed leader/lease before multi-PC operation is safe.

## Proposed free-tier backend

Use Firebase Realtime Database on the no-cost Spark plan as the first backend candidate:
- Firebase documents 1 GB stored and 10 GB/month downloaded at no cost for Realtime Database on Spark.
- Spark currently limits Realtime Database to 100 simultaneous connections; this is ample for a personal two- or few-PC setup.
- Firebase Authentication email/password is available on the no-cost plan.
- The app must stay within free quotas. If a quota is exceeded on Spark, that Firebase product is disabled until the quota resets; do not silently switch the user to a paid plan.
- Do not enable Cloud Functions, paid Google Cloud services, or require a billing account.

References:
- https://firebase.google.com/docs/database/usage/billing
- https://firebase.google.com/docs/database/faq-and-troubleshooting
- https://firebase.google.com/docs/auth/
- https://firebase.google.com/docs/projects/billing/firebase-pricing-plans

The backend is a design choice, not yet configured. A Firebase project, Realtime Database URL, web API key, and one shared CyanDeal account will be required before end-to-end cloud testing. The user must create/own the Firebase project; never embed service-account credentials in the EXE.

## Data model (one private owner namespace)

```text
/users/{uid}/
  config/                 # non-secret app config, enabled channels, filters
  runtime/
    desired_state         # stopped | running
    generation            # incremented for each start/stop command
    updated_at
    updated_by_device
    active_lease/
      device_id
      lease_id
      expires_at
      heartbeat_at
  devices/{device_id}/
    presence/
      online
      app_version
      last_seen_at
      local_state
  scanner/
    checkpoint/           # per-channel last_seen_id and sent signatures
    diagnostics/           # current status and last poll summary
    recent_alerts/         # bounded rolling history
    expanded_alerts/       # bounded records needed by Telegram Xem thêm
  audit/                   # bounded recent control events, no secrets
```

Never write Bot Tokens, Firebase passwords, refresh tokens, or DPAPI blobs into shared config/checkpoints. Local credentials remain in DPAPI storage. The shared account is authenticated separately on each PC.

## Control and leadership rules

1. Every PC signs in to the same CyanDeal cloud account and opens a realtime listener scoped to its own UID.
2. A Start/Stop click writes a versioned desired-state command. All connected windows update their UI from the resulting authoritative state, not from optimistic local assumptions.
3. A scanner process must acquire an exclusive lease using an ETag/conditional write (or a server-supported transaction). A simple last-write-wins field is not sufficient.
4. The lease has a short expiry and is renewed by heartbeat while the scanner is healthy. Use a safety margin and monotonic local timer; do not allow a second scanner to start merely because one heartbeat is delayed.
5. The lease owner alone runs the channel watcher, sends deal notifications, and polls Telegram `getUpdates` for admin commands/callbacks. Non-leader PCs must not start `TelegramAdminBot`.
6. A remote Stop changes desired state and generation. The lease owner observes it and stops the worker; all windows show Stopped after acknowledgement.
7. If the lease owner disappears, other open PCs show a clear takeover countdown/state. After lease expiry and successful conditional acquisition, one device takes over and resumes from the shared checkpoints.
8. If the cloud connection is lost, an existing leader must stop sending after a bounded grace period rather than continue as an uncoordinated scanner. Other devices must not take over until lease expiry.
9. If no PC is online, no scanning occurs. Cloud sync is not a hosted scanner and does not provide 24/7 scanning while all PCs are off.
10. A deliberate Exit command should request global Stop before the UI closes. A crash/power loss is handled by lease expiry; it cannot synchronously stop another device.

## Consistency and data safety

- Checkpoints must be committed after successful Telegram delivery, with idempotency keys, so failover does not re-send already delivered alerts.
- A post may be delivered at most once in the normal path; in a crash between Telegram delivery and cloud checkpoint, duplicate delivery is still possible because Telegram send and Firebase write are not one atomic transaction. Add a short bounded duplicate guard and document this unavoidable edge case.
- Keep the existing local JSON state as a durable cache and migration source. Do not remove it in the first cloud-enabled release.
- Merge channel cursors by maximum post ID per channel; merge sent fingerprints by unique key and expiry; never replace a newer checkpoint with an older device snapshot.
- Bound recent alerts, expanded payloads, diagnostics, and audit events to limit Firebase bandwidth/storage.
- Validate schema/version and reject malformed remote data. Keep a last-known-good local cache.
- Secrets remain local and are never logged or uploaded.

## Phased implementation and release gates

### Phase 0 — preserve baseline
- Keep build #162 and the current branch unchanged as the rollback baseline.
- Add this design document and use a dedicated feature branch.

### Phase 1 — cloud-sync core (no scanner behavior change)
- Add Firebase email/password authentication, configuration validation, token refresh, realtime SSE listener, and reconnect/backoff.
- Add a sync status panel and device identity/presence.
- Add unit tests with a fake backend for auth, reconnect, schema validation, and multi-device state propagation.
- Do not start/stop remote scanners yet.

### Phase 2 — shared config and read-only state
- Sync non-secret config and a bounded read-only view of diagnostics/recent alerts.
- Keep local watcher as the only scanner.
- Verify two PCs converge after offline/reconnect and do not overwrite newer settings.

### Phase 3 — exclusive scanner lease and remote control
- Implement ETag/conditional lease acquisition, heartbeat, expiry, generation checks, and stop acknowledgement.
- Gate both watcher and Telegram long-poll admin bot behind the same lease.
- Add tests for simultaneous Start, remote Stop, leader crash, network partition, stale heartbeat, and lease handoff.
- Never enable automatic takeover until these tests pass.

### Phase 4 — shared checkpoints and Xem thêm durability
- Move cursor/fingerprint/recent/expanded-alert state to versioned shared checkpoints with local cache.
- Ensure the Telegram callback handler can retrieve expanded content regardless of which PC is currently leader.
- Test old alert Xem thêm after switching PCs and after restarting either PC.

### Phase 5 — Windows EXE release
- Build and run all unit tests and static checks in CI.
- Produce a separate beta artifact. Do not overwrite the known-good release.
- User acceptance test on two real Windows PCs: open both, observe same state, remote Start/Stop, change config, kill leader, reconnect, verify no dual sender, verify push deal and Xem thêm.
- Promote only after the user confirms the UI and behavior are correct.

## Rollback

- Cloud sync can be disconnected without deleting local state.
- If authentication/backend is unavailable, the app clearly reports Offline. Do not silently start a second scanner.
- Keep the previous standalone build available until the multi-device beta passes user acceptance testing.
