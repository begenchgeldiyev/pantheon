# Alfa Travel Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Handle the mixed trip and ticket question without a spurious refusal.

**Architecture:** Reuse the direct Hestia tool, current-turn public names and isolated Zeus retrieval. Bind trip settings to trusted topics in the existing store.

**Tech Stack:** Python 3.12, SQLite, TypeScript, Bun, Node 24.

**Spec:** docs/superpowers/specs/2026-12-30-alfa-travel-design.md

## Global Constraints

No live workspace writes or messages. Research uses canonical terms only. No account login or booking.

## Review Focus

Quoted seller names, missing destination, failed or revoked lookup, stale trip defaults, corrections made in another topic.

### Task 1: Trip accounting

- [ ] Test explicit grouping, overrides, replay, stop and corrections in `bin/pantheon_ops/hestia_budget_test.py`. Run `python3 -m unittest discover -s bin/pantheon_ops -p hestia_budget_test.py` and observe missing grouping.
- [ ] Implement `budget.trip {trip:string|null}` and topic-aware defaults via `hestia_budget.py`, `hestia_bridge.py`, `plugins/pantheon-hestia/{bridge,index}.ts`. Preserve per-payer totals, revisions and recovery. Verify those tests pass and commit.

### Task 2: Seller search

- [ ] In `tests/public_names_test.py` and `tests/hestia-flow.mjs` reproduce missing alias, missed tool call, incomplete route, quoted criteria and failed lookup. Run the pinned offline replay and observe missing searches.
- [ ] Extend `deploy/public_names.py`, verify the output pin in `plugins/pantheon-hestia/research.ts`, resolve the seller and route in `bridge.ts`, and ensure one search and truthful response in `index.ts`.
- [ ] Run `bin/check-fixtures` and the disconnected Hestia flow and runtime suites. Expect green, review the range and commit.
