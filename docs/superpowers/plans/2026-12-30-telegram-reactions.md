# Telegram Reactions Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Show Telegram progress for all four agents.

**Architecture:** Stage a shared reaction controller. Adapt native DM dispatch and the authenticated forum plugin to it.

**Tech Stack:** OpenClaw 2026.12.20, Node, Python staging, TypeScript, Bun.

**Spec:** `docs/superpowers/specs/2026-12-30-telegram-reactions-design.md`

## Global Constraints

Fixtures only. No extra messages, retries or activation. Keep targets immutable and effects best effort.

## Review Focus

- Delayed status writes must not replace a final state.
- Owner hand-offs can outlive Zeus.
- Unrelated senders must not gain reactions.
- Shared permissions may change during generation.
- A social reaction must survive silence.

### Task 1: Telegram processing lifecycle

**Files:** `deploy/telegram-reactions.mjs`, `deploy/native_images.py`, `deploy/container/Dockerfile*`, `plugins/pantheon-hestia/{index,providers}.ts`, `docs/dialogue.md`, `tests/{telegram-dispatch,hestia-flow}.mjs`.

**Interfaces:** `processingReaction(write)` accepts an async emoji writer (empty string clears); owner and shared adapters drive it from trusted callbacks.

- [ ] Add offline replay assertions for `['👀','🤔','⚡','']`, silent 👀, explicit social reaction, revoked access, non-owner exclusion and failed 😢.
- [ ] Run the two replays per `docs/hestia-runtime.md`; expect missing reaction assertions.
- [ ] Implement serialized updates and native run correlation in the staged helper, connect dispatch and shared lifecycle, document semantics.
- [ ] Verify both replays and `bin/check-fixtures` pass.
- [ ] Commit the lifecycle, tests and operator notes together.
