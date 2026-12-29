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

## 2026-12-29 — Firebase per-device revocation authorization gap
- **Observed risk:** Every Windows installation signed into the same Google account receives the same Firebase UID. The earlier Realtime Database rules authorized the whole UID namespace and allowed desktop clients to write the device registry, so a modified client could change a device's `revoked` field or forge device records.
- **Root cause:** The scanner lease checked a client-readable/client-writable registry entry. A generated device ID and a local `revoked` check are not trusted authorization credentials.
- **Correction staged:** Security PR #26 adds candidate deny-by-default rules requiring a signed Firebase custom-token `device_id` claim, an existing non-revoked registry record, a read-only device registry for desktop clients, device-bound lease writes, lease-ID continuity, server-time expiry checks, and monotonic device-bound Start/Stop generations.
- **Important limitation:** The current Google sign-in flow does not mint the custom device claim, and the desktop service still performs direct registry writes. The candidate rules therefore intentionally deny the current client. They are not published and must not be merged as a working sync release.
- **Verification:** Candidate rules JSON parses; structural Python regression tests were expanded. GitHub Actions Windows unit/compile/EXE workflow is running for the security branch. Firebase Rules Emulator authorization tests and a trusted token issuer remain outstanding.
- **Prevention:** Never treat device revocation as secure until Firebase Rules verify a signed per-device claim against a registry that ordinary desktop clients cannot modify. Keep the standalone scanner and current EXE unchanged; do not enable cloud sync or publish candidate rules before issuer and emulator validation.
