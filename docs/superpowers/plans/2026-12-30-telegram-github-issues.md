# Telegram GitHub issues implementation plan

> **For agentic workers:** Use superpowers:executing-plans for the linked steps below.

**Goal:** Let the owner ask any active agent to file one Pantheon issue through Zeus.

**Architecture:** Bind the task to the original Telegram instruction. Use the existing isolated Zeus model transport to draft it, then persist an attempt before calling the repository-specific writer.

**Tech stack:** Node.js ESM, TypeScript, Bun fixtures, OpenClaw 2026.12.20.

**Spec:** [Telegram GitHub issues](../specs/2026-12-30-telegram-github-issues-design.md)

## Global constraints

Use only synthetic credentials and offline fixture transports. Keep activation separate.
Only the owner can authorize a write to `begenchgeldiyev/pantheon`. Keep other sessions private.

### 1. Bind one instruction to one attempt

- [ ] In `plugins/pantheon-dialogue/issues.test.ts` exercise duplicate calls, bad receipts,
  rejection, lost responses, and unsafe input with a fake writer. Start with
  `expect((await request()).status).toBe('created')` and verify one POST.
- [ ] Run `bun test plugins/pantheon-dialogue/issues.test.ts` before and after adding
  `deploy/github-issue.mjs`. Bind `issueRequest(message, account, ...)` to the
  Telegram source and let its closure check the live turn. Persist an exclusive
  attempt file and atomically replace it with the validated result.
- [ ] Commit the issue writer and passing cases.

### 2. Route the four agents through the same Zeus operation

- [ ] In `plugins/pantheon-hestia/image-reply.test.ts` check delegated authority
  with `expect(issueTool(turn)).toBeDefined()` and reject mismatched recipients.
  In `tests/hestia-flow.mjs` exercise a forum command with the loopback Zeus fixture.
- [ ] In `deploy/zeus-research.mjs` reuse the pinned, tool-free completion path.
  Wire the request into `deploy/image-reply.mjs`, `deploy/telegram-boundary.mjs`,
  `deploy/hestia-runtime.mjs`, `deploy/native_images.py` and
  `plugins/pantheon-hestia/index.ts`. Use `request_issue {}` for private turns
  and `hestia {op:"issue.request",args:{}}` for the original topic.
- [ ] Stage the helper through `deploy/container/Dockerfile` and its ignore file.
  Document the private token, manual persona updates, failure handling and rollback
  in `docs/dialogue.md` and the Zeus and Seneca tool templates.
- [ ] Run `bin/check-fixtures` and the disconnected Telegram and Hestia replays in
  `docs/hestia-runtime.md`. Check the clean diff and commit the integration.
