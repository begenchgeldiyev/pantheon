# Response Latency Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Reduce waits in shared conversations, public searches and owner commands.

**Architecture:** Keep the existing process and authorization boundaries. Avoid unused imports and duplicate verification, and overlap independent reads within a request.

**Tech Stack:** Python 3.12, SQLite, TypeScript, Bun, Node 24.24.0.

**Spec:** `docs/superpowers/specs/2026-12-30-response-latency-design.md`

## Global Constraints

Disposable fixtures only. No cached permissions, provider changes, retries or activation.

## Review Focus

- Owner pause after an admitted turn invalidates the next check.
- A late high-ranked page retains its citation index.
- Revocation stops in-flight lookup and further sends.
- Distinct effort levels and post-publication verification survive deduplication.
- A project follow-up does not request another period.

### Task 1: Shared access checks

- [ ] In `tests/hestia_flow_test.py` exercise a fresh helper process against a disposable store, assert access checks avoid loading media, budget and watch code, then revoke access. Run `python3 -B -m unittest discover -s tests -p hestia_flow_test.py`; expect failure on unrelated imports.
- [ ] Defer imports in `bin/pantheon_ops/hestia_bridge.py`, keeping setup eager. Repeat the test, expect pass; time grant and resolve; commit.

### Task 2: Ranked search

- [ ] In `tests/hestia-runtime.mjs` hold one page while another finishes; assert overlap, ordered citations and cancellation. Run the offline DuckDuckGo replay; expect failure on serial reads.
- [ ] Group by host in `deploy/zeus-research.mjs`, cancel siblings on denial, retain ranked slots. Run the disconnected `tests/hestia-runtime.mjs` suite; expect pass; commit.

### Task 3: Profile switches

- [ ] In `plugins/pantheon-dialogue/controls.test.ts` assert one verification per distinct profile per phase, including different efforts. Run `bun test plugins/pantheon-dialogue`; expect excess calls.
- [ ] Deduplicate exact candidates in `plugins/pantheon-dialogue/controls.ts`. Repeat the suite; expect pass; commit.

### Task 4: Owner comparisons

- [ ] In `plugins/pantheon-portfolio/index.test.ts` hold the current summary and verify the prior one starts, preserving display order and single-read follow-ups. Run `bun test plugins/pantheon-portfolio`; expect serial reads.
- [ ] Overlap comparison reads in `plugins/pantheon-portfolio/queries.ts`. Repeat the suite; expect pass; commit. Run `bin/check-fixtures` and the disconnected Hestia flow; expect pass.
