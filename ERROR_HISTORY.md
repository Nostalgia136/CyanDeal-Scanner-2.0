# CyanDeal Scanner — Error History

## 2026-12-14 — Deal routing, final markers, and explicit error-price alert gate
- **Status:** Implemented on isolated test branch; awaiting CI and manual Telegram/Windows validation.
- **Protected baseline:** Build #468, branch `baseline/build-468`, commit `e6a4a0e14392e4397d98280f8b53ee2de2d86ce4`. Do not modify, overwrite, merge into, or replace this baseline without the user's explicit approval.
- **User-approved deal filters:** 35% to below 50% routes to normal deals; 50% or higher routes to error-price group; explicit savings of at least 500,000 VND routes to normal deals unless the >=50% rule takes priority. Existing other explicit error signals remain error-group classification only where already supported.
- **User-approved display:** product image first when present; original source-post text next, preserving its wording; link to the exact original Telegram post; source attribution; final marker at the bottom. Never prepend or inject a new “LỖI GIÁ” label into the original deal.
- **Final markers:** voucher-only post = 🎁; product normal = 🍀; product error group = 💥; product + voucher = 🍀🎁 or 💥🎁. No 🎁 unless the source actually contains a voucher/coupon/code cue.
- **Explicit phrase gate:** Only a non-negated “lỗi giá” phrase in the original source text can start the separate warning chain. Discount percentage, popularity, or other error-group classification alone must not start it. The first phrase-bearing post starts a quiet-minute gate; a later phrase-bearing post after at least 60 seconds starts the alert.
- **Independent reminder timer:** the 12-second repeat schedule runs on a dedicated daemon worker, not the 30-second channel-poll loop; pending state is resumed after app restart.
- **Separate warning body:** exact HTML bold line `LỖI GIÁ, LỖI GIÁ, LỖI GIÁ, LỖI GIÁ, LỖI GIÁ`, followed by three lines of five 💥 icons. The chain is five messages at offsets 0, 12, 24, 36, and 48 seconds, in the error group with fallback to the normal group if sending fails. Telegram 429 retry_after is parsed and the reminder is deferred instead of rapidly retried.
- **Manual test:** the GUI test button sends the exact production alert body five times inside one minute; the normal sample-deal button uses the production deal renderer. These tests send to the configured Telegram destination and must be clearly confirmed before use.
- **Regression coverage added:** threshold matrix; icon combinations; exact alert text; first-post quiet gate and second post after 60 seconds; percentage-only and question-form text must not trigger the special chain.
- **Not yet verified:** GitHub Actions results, actual Telegram HTML rendering on user's device, Windows EXE runtime, and live delivery fallback behavior. No production baseline or installed EXE has been replaced.

## 2026-12-15 — Documentation formatting correction
- **Status:** Fixed on isolated feature branch.
- **Issue:** The independent-reminder and warning-body entries were accidentally joined by a literal `\\n` sequence, making the history difficult to read.
- **Correction:** Restored a proper Markdown line break and made explicit that the manual test buttons send to the configured Telegram destination.
- **Prevention:** Check rendered Markdown and review the complete history file after each update.

## 2026-12-18 — Build #543 repeated Tkinter startup crash (`unknown option "-active"`)
- **Observed failure:** The user launched Build #543 and the GUI stopped during `CyanDealApp._build()` with `_tkinter.TclError: unknown option "-active"`. The failing widget was a Tkinter button constructed with the unsupported keyword argument `active="!disabled"`.
- **Root cause:** The correction had been made on the separate PR #24 branch (`fix/build524-tk-button-active`) but PR #24 remained Draft/unmerged. Build #543 was built from `feature/deal-filter-thresholds-build507`, which did not contain that correction. The fix therefore existed in GitHub but was not inherited by the branch used for Build #543.
- **Correction:** Removed the unsupported `active=` keyword from the button constructor on `feature/telegram-deal-schedule` in commit `094b7e6bd62b9b8c4aa759dd4e2a9896b877b352`. Keep supported options such as `activeforeground` and `activebackground`.
- **Verification:** GitHub Actions Build #545 for commit `094b7e6bd62b9b8c4aa759dd4e2a9896b877b352` completed successfully, including the repository unit-test step, Python compile step, and Windows EXE packaging step. This does **not** prove the GUI was manually launched on the user's PC; that runtime check remains outstanding.
- **Process failure:** The existing history did not yet contain this Tkinter regression, and the build workflow had no dedicated guard against reintroducing the invalid button option. The isolated PR #24 fix was also not checked/integrated before creating Build #543.
- **Prevention added:** Add an automated source-level regression test that rejects the unsupported `active=` keyword on `tk.Button(...)`; before every release build, check that all earlier required bug fixes are present on the exact head commit being packaged. Never treat a fix on a separate unmerged PR as inherited by another branch. Record the build number, exact traceback, root cause, fix commit, CI result, and remaining manual checks here whenever a new failure occurs.

## 2026-12-19 — Simplified Telegram deal schedule creation
- **User request:** Replace the long year-first command with a short day/month and 24-hour time format; allow /taolich followed by the schedule text in the next Telegram message.
- **New format:** Send /taolich, then send `19/12 12:00 Săn deal 100%, 5p`. The year is inferred from the Windows machine's current local year. Hours may be `9:00` or `21:00`. A trailing `, 1p` / `, 5p` selects the advance reminder; if omitted, the default is 5 minutes.
- **Implementation:** Added a parser with date/time validation and a 10-minute pending-input window keyed by Telegram user and chat. The existing schedule store, local timezone behavior, ownership, and delivery mechanism are retained.
- **Verification status:** Existing parser regression tests were added; flexible clock parsing was subsequently added for `9`, `9h`, `9:1`, `9:01`, `9h30` and corresponding `/sualich` input. GitHub Actions and actual Telegram/Windows runtime checks are tracked separately.

## 2026-12-19 — Flexible 24-hour schedule input
- **User-approved behavior:** Accept one-digit hours/minutes and optional `h` or `:` separators: `9:1`, `9:01`, `9h1`, `9h01`, `9h`, `9`, `21h`, `21:30`. Missing minutes mean `:00`.
- **Validation:** Hours must be 0–23 and minutes 0–59. Invalid dates/times are rejected with a clear Vietnamese error instead of being guessed. The same flexible clock parser is used when editing a schedule with `/sualich`.
- **Regression tests:** Added cases for all supported forms, invalid hour/minute values, malformed separators, and flexible edit-time parsing.
- **Safety:** Changes are confined to `feature/telegram-deal-schedule`; Build #468 and the multi-device-sync branch remain untouched. Telegram live interaction and Windows EXE runtime still require separate verification.


## 2026-12-19 — Automatic Telegram schedule reminder milestones
- **Confirmed behavior:** Automatically notify at 15, 10, and 5 minutes before the scheduled time, then at the exact scheduled time. No reminder interval needs to be entered when creating or editing a schedule.
- **Missed milestones:** Each pre-alert is eligible only during the first minute after its target milestone. If a schedule is created after a milestone has passed, that notification is skipped; missed alerts are never sent immediately in a burst.
- **Destination:** All notifications continue to go to the Telegram chat/group in which the schedule was created.
- **Compatibility:** Existing schedule records and the legacy before marker are migrated without discarding saved schedules.
- **Tests:** Cover the three reminder milestones, exact-time delivery, duplicate prevention, and skipping all pre-alerts for a schedule created two minutes before its due time.

- Additional time-input compatibility: accept the compact 9h1p form as 09:01, alongside 9h1 and 9:01.


## 2026-12-29 — Trusted sync integration validation findings

- **Firebase rules test was accidentally pointed at the legacy account-wide policy.** The integration branch already contained an older permissive `$namespace` rules file, so copying the candidate file with create-only semantics did not replace it. Emulator testing correctly exposed that a user token without a device claim could still read account data. Replaced the branch rules with the fail-closed per-device policy and updated structural tests. Keep the emulator test as a mandatory release gate.
- **Worker URL normalization had an invalid regular expression.** The first Node syntax check caught the malformed trailing-slash expression. Replaced it with a valid slash-only regex and added `node --check` to CI.
- **Firebase Emulator test dependency resolution failed on Windows.** Dependencies were installed under `services/device-issuer/node_modules`, while the test ran from `tests/`. Updated the test to resolve dependencies from the issuer workspace.
- **Legacy structural tests asserted the old wildcard namespace policy.** Replaced them with tests for root-deny, device claims, read-only device registry, scoped runtime paths, lease ownership, handoff ownership and monotonic control generation.
- **Issuer client error-path test omitted the newly required installation proof secret.** Updated the test contract and all client calls.
- **Device ID alone was not sufficient proof of installation.** Added a random 256-bit per-installation secret protected by Windows DPAPI; D1 stores only a peppered SHA-256 hash. Issuer session, pairing and device-management endpoints require proof possession. The hash is stripped from API responses. This is at-rest/copy protection, not hardware attestation.
- **Validation status:** Firebase Emulator authorization tests passed in run #714 before the latest Python-test fixes. Run #720 is re-running the full pipeline. Do not treat the draft as releasable until unit tests, EXE build and two-device runtime tests all pass.


- **2026-12-29 follow-up:** Run #720 completed successfully: Worker syntax, Firebase Emulator rules, 238 Python unit tests, Python compilation, Windows EXE build and artifact verification all passed. Added a further isolated Node test suite for per-installation proof hashing, owner/device/secret binding, invalid-secret rejection, constant-time comparison and proof-hash response redaction. Run #726 completed successfully: Node syntax, five proof-helper tests, Firebase Emulator, all 238 Python unit tests, Python compilation, Windows EXE build, verification and artifact upload all passed.

## 2026-12-30 — D1 proof-secret schema and concurrent enrollment hardening
- **Issue found during review:** Worker queries and inserts device_secret_hash, but the original D1 schema did not define that column. Added it to the fresh schema and added migration services/device-issuer/migrations/0002_add_device_secret_hash.sql for an existing database created from the earlier schema.
- **Concurrency risk found:** First-device bootstrap and pairing previously relied on read-then-write checks. Concurrent requests could race between the count/availability query and insert, potentially creating duplicate active roles or exceeding the intended three-device limit.
- **Correction:** Added partial unique D1 indexes allowing at most one active device in each of the three roles (preferred, standby, temporary). Pairing now selects the first missing role; D1 constraints make concurrent attempts for the same slot fail closed. The same preferred-role constraint protects simultaneous first-device bootstrap.
- **Deployment caution:** Before applying migration 0002 to a database containing data, run its documented duplicate-role query and resolve any duplicates before creating the unique indexes. The migration is for the earlier schema; do not apply it to a fresh database created from the updated schema.sql.
- **Validation added:** CI now applies the fresh D1 schema to Wrangler's local SQLite/D1 emulator before the remaining issuer and Firebase tests. Push path filters now include issuer and Firebase rules/test files so changes to those files trigger the workflow.
- **Still outstanding:** Live D1 concurrent-request behavior, Firebase custom-token/IAM verification, RTDB mirror failure recovery, and two-physical-device end-to-end tests. No Cloudflare deployment, Firebase production rules publication, PR merge, or Build #609 replacement has occurred.

## 2026-12-30 — CI schedule restart test crossed calendar year

- CI run #737 passed D1 schema application, Worker syntax/security-helper checks, and Firebase Rules Emulator tests, but the Python suite had one failure: `test_pending_taolich_survives_bot_restart_and_creates_schedule`.
- Root cause: the test built its sample date as `now + 2 days` and then formatted it as `DD/MM HH:MM`, while the production parser intentionally defaults a missing year to the current year. On a December 30 runner, that generated a January 1 date interpreted as January 1 of the current year (already in the past).
- Corrected the test fixture to use `now + 2 hours`, preserving the intended restart/persistence test without changing the agreed user-facing year-default behavior.
- Re-run required; no green CI claim until the new run completes.

## 2026-12-30 — D1 schema regression coverage added

- CI run #741 passed all 16 workflow steps, including local D1 schema application, issuer proof-helper tests, Firebase Rules Emulator, Python unit tests, compilation, Windows EXE build and artifact upload.
- Added `tests/test_device_issuer_schema.py` to exercise the D1 schema with Python SQLite: all three active roles coexist, duplicate active roles are rejected, revoked role slots can be reused, proof hashes are required, and the existing-database migration installs the hash column and uniqueness guards.
- The new tests have been committed but still require a fresh CI run; do not treat the added regression coverage as passed until that run completes.
- Expanded the role uniqueness regression test to check all three partial unique indexes (`preferred`, `standby`, and `temporary`), not only the preferred slot. The expanded test also awaits the next CI result.

## 2026-12-30 — Legacy device migration fail-closed warning and latest CI

- **Risk clarified:** migration `0002_add_device_secret_hash.sql` adds the proof-hash column with an empty default for legacy rows. Since the old installation never enrolled a matching random proof secret, those rows cannot authenticate under the new Worker proof check. Schema migration success must not be represented as legacy-device continuity.
- **Correction:** issuer README now explicitly directs first deployment to a fresh D1 database using the current `schema.sql`. A populated legacy database must not be migrated until a secure, explicit recovery/re-enrollment workflow is designed and tested.
- **Regression coverage:** `tests/test_device_issuer_schema.py` now asserts that a legacy row receives an empty proof hash, documenting the fail-closed outcome. This test verifies the schema behavior, not a working recovery path.
- **CI:** Runs #747/#748 and #749 passed earlier schema regression changes. Latest-head push run #752 and PR run #753 both passed all 16 workflow steps on commit `6cb7fedfaf47d06969426092f9a057f0391c6246`, including D1 schema application, Worker syntax, proof-helper tests, Firebase Rules Emulator, Python tests, compilation, Windows EXE packaging and artifact upload.
- **Release status:** PR #29 remains Draft and unmerged. The 94-commit feature branch is ahead of `integration/cyandeal-sync-build609` with no base-only commits, and GitHub currently reports it mergeable. This is not release approval. Build #609 remains untouched.
- **Next hardening gates:** add Worker endpoint-level tests for token verification and pairing/replay/expiry/rate-limit flows; test D1 race behavior and RTDB mirror recovery; then perform live Firebase custom-token/IAM validation and physical two-device tests. Cloudflare deployment and Firebase production-rule publication remain owner-approved steps.


## 2026-12-31 — Issuer CORS origin must be explicitly configured

- **Issue found during security review:** the Worker checked request origins only when ALLOWED_ORIGIN was present. If deployment omitted that variable, browser requests were not restricted to an approved origin and the response could reflect the request origin.
- **Correction:** ALLOWED_ORIGIN is now a required Worker setting and must be one exact HTTPS origin with no path, query or fragment. Native Windows requests without an Origin header remain supported; browser requests are checked against the configured exact origin.
- **Regression coverage:** added tests for missing origin, insecure HTTP, path-bearing URLs and a valid HTTPS origin. The tests are committed; the next CI run must pass before this change is considered verified.
- **Release status:** no deployment or production configuration was changed. PR #29 remains Draft; Build #609 remains untouched.
