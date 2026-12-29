# Telegram processing reactions

Show progress on the original Telegram message. For admitted owner DMs routed
to Zeus, Hermes or Seneca and participant messages admitted by Hestia, set 👀
on admission, 🤔 during generation and ⚡ while using tools. Replace the same
reaction, clearing it after a reply. Leave 😢 on confirmed processing failure.
Silence, cancellation, timeout and missing output alone are not failure. Leave
👀 when Hestia chooses silence; preserve an explicit social reaction instead.

Use the gateway's Telegram lifecycle, not model instructions. Track an owner
hand-off by native run IDs so Zeus finishing silently cannot erase a specialist's
progress. Never guess from the last active chat or from generated text. Keep
correlation in memory and bounded. Recheck Hestia's original turn before effects;
status updates must not consume reply receipts. Serialize changes per turn and
contain Telegram errors. No extra messages, retries or activation.

Verify with disposable OpenClaw dispatch and installed Hestia plugin replays,
synthetic Telegram sinks, and the repository fixtures.
