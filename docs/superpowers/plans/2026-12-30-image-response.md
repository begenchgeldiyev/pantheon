# Telegram image reply implementation plan

**Goal:** make the dinner follow-up an illustrated reply in the originating conversation.

1. [x] Exercise the miss, generation permission, public source and album cases in `plugins/pantheon-hestia/image-reply.test.ts` with Bun. Implement bounded lookups and caption construction in `deploy/image-reply.mjs`.
2. [x] Exercise the installed `hestia` tool and topic receipts in `tests/hestia-flow.mjs`. Add the photo part and multipart transport to `plugins/pantheon-hestia`.
3. [x] Exercise a real Telegram context and synthetic model in `tests/telegram-dispatch.mjs`. Carry reply authority with the turn and scoped hand-offs in `deploy/native_images.py`; include the helper in both staged builds.
4. [x] Document configuration and boundaries. Run `bin/check-fixtures`, native offline tests and diff checks before review.
