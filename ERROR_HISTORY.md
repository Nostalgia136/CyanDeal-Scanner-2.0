# CyanDeal Scanner — Error History

## 2026-12-14 — Error-price reminder formatting and manual test coverage

- **Status:** Investigating / test tooling added; production reminder behavior not changed.
- **Baseline:** Build #468 (baseline/build-468, commit e6a4a0e14392e4397d98280f8b53ee2de2d86ce4).
- **Symptom:** A real Telegram screenshot showed the older generic reminder text. The user also reported that the expected bold emphasis was not visible.
- **Verified source finding:** Build #468's reminder helper still used the older Markdown-style message. The rich relay code had an HTML bold conversion path, but a screenshot alone did not prove the Telegram API rendered it correctly.
- **User-approved new contract:** Five total error-price pushes at offsets 0, 60, 120, 180, and 240 seconds; same-deal repeats are suppressed for five minutes; a distinct new deal is not delayed. Reminder text is the repeated LỖI GIÁ line and fifteen 💥 symbols.
- **Test tooling added on isolated branch:** Synthetic classifier fixtures; exact alert text contract; a confirmed manual Telegram test button that sends five clearly labeled test alerts one minute apart. It does not invoke the live watcher or mutate watcher state.
- **Not yet verified:** Actual Telegram rendering on the user's device; Windows EXE runtime; CI result for this branch; production scheduler and duplicate suppression implementation.
- **Prevention:** Keep synthetic test sends clearly labeled; require user confirmation; test HTML parse mode; never promote the branch or replace the Build #468 EXE without explicit user approval.
