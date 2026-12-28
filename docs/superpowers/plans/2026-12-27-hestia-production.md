# Hestia production integration plan

> Execute inline with `executing-plans`. Every code change follows `test-driven-development`; finish with one independent whole-branch review.

**Goal:** Complete Hestia's real provider integrations, install a recoverable passive production build, and allow the single reviewed launch only when every launch gate passes.

**Baseline:** `main` at `a055f66`; the Hestia implementation and public-research amendment are complete offline. No production Hestia binding, provider service, watch rules or messages exist.

**Specifications:** [Hestia design](../specs/2026-12-26-hestia-design.md), [public research amendment](../specs/2026-12-27-hestia-zeus-search-design.md), [runtime compatibility](../../../docs/hestia-runtime.md), [recovery](../../openclaw-recovery.md).

## Global gates

- One Telegram consumer; no test or staging bot consumer.
- No live-workspace edits as a side effect of repository work.
- Public research receives only validated public criteria. Observation, calendar and media adapters receive only their typed operation data.
- A successful HTTP call is not a delivered Telegram message.
- Do not enable Hestia, publish, stop household writers or activate the reviewed switch until the corresponding explicit launch gate is reached.
- Missing provider credentials or a failed real source check is a launch blocker, not a reason to substitute snippets for comparable observations.

## Task 1 — Real Groq public-research transport

- [ ] Add a failing native-runtime fixture for Groq Responses `browser_search`: one bounded POST, `tool_choice:auto`, no global web setting, no session/hand-off, direct HTTPS citations, completion required, malicious evidence treated as data.
- [ ] Implement the Groq single-send adapter in `deploy/zeus-research.mjs` while preserving the reviewed request-time forum/admission checks and disconnected replay.
- [ ] Record the provider and separate personal-Zeus routing decision in ADR 0014 and amend the provider contract in `docs/hestia.md`.
- [ ] Verify offline, then replay against the disconnected exact OpenClaw `2026.12.20` candidate.
- [ ] Run one fresh public real query using the existing server Groq credential; require `completed`, a direct HTTPS source and a non-empty excerpt. Do not send the result to Telegram.
- [ ] Tests: `bun test plugins/pantheon-hestia`; `node tests/hestia-runtime.mjs` through the native fixture build; complete `bin/check-fixtures`.
- [ ] Commit: `feat: use Groq browser search for isolated public research`.

## Task 2 — Private provider service and typed adapters

- [ ] Add failing Python tests for bounded HTTPS requests, constant-time bearer authentication, fixed methods/paths, invalid JSON/types/UTF-8, upstream bounds/timeouts and no ambient environment credentials.
- [ ] Implement `bin/pantheon_ops/hestia_service.py` and `bin/pantheon-hestia-service` using Python's standard library and explicit private configuration.
- [ ] Add failing adapter fixtures and implement `/v1/capabilities`, `/v1/rate`, `/v1/observe`, `/v1/transcribe` and `/v1/speech` for CBR XML, TVmaze, configured specialized flight/hotel/concert sources, Groq Whisper and Yandex SpeechKit `jane/good`.
- [ ] Require typed RUB amounts, whole-RUB party totals, matching subject/unit/host, fresh timestamps, direct HTTPS evidence URLs and strict series release monotonicity. Return structured failure rather than advertising unconfigured sources.
- [ ] Add installer manifests and passive service-unit installation coverage; no `enable`, `daemon-reload`, restart or messages from installers.
- [ ] Tests: focused `python3 -m unittest bin.pantheon_ops.hestia_service_test`; `bash bin/install-pantheon-helpers.test.sh`; full reliability lane.
- [ ] Commit: `feat: add private Hestia provider service`.

## Task 3 — Pinned loopback TLS client

- [ ] Add failing plugin tests for exact loopback HTTPS origin, pinned CA, bounded responses, authentication, certificate/hostname errors and rejection of redirects, proxies, alternate hosts and unbounded payloads.
- [ ] Implement the service-only Node TLS transport in `plugins/pantheon-hestia/providers.ts`; leave Telegram transport and all public origins unchanged.
- [ ] Document private CA/certificate rotation and the reason loopback HTTPS does not require a public DNS name in ADR 0014 and `docs/hestia.md`.
- [ ] Tests: `bun test plugins/pantheon-hestia` and full `bin/check-fixtures`.
- [ ] Commit: `feat: pin Hestia provider TLS on loopback`.

## Task 4 — Passive production inventory and real checks

28 December scope change, [ADR 0015](../../adr/0015-scheduled-public-research.md).
Review focus: cached prices, mixed offers, leaked private context, revoked leases,
and a scheduler blocked by slow research. Continue inline in this worktree.

- [ ] In `plugins/pantheon-hestia/bridge.test.ts` assert `ready()` with only `series`,
  `poll` uses only verified opened evidence for prices, stale or mixed evidence → `{}`,
  direct TVmaze stays independent. Run `bun test plugins/pantheon-hestia` → red.
- [ ] Add `offers.ts` to passive package. Bind the approved public query and seller
  layout to the saved comparison rule. Derive integer totals and timestamps from
  one matching opened block; never use the model's answer as proof. Verify green.
- [ ] In `tests/hestia-flow.mjs` and `bin/pantheon_ops/hestia_watches_test.py` prove
  a restart needs no Telegram update, only public terms leave, `stop`/revocation
  before dispatch prevents a send, and later polls do not lose their leases.
  Run `node --experimental-transform-types --test tests/hestia-flow.mjs` and
  `python3 -m unittest discover -s bin/pantheon_ops -p 'hestia_watches_test.py'` → red.
- [ ] Connect `Bridge.poll` to a fresh `scheduledResearch(scope,admit)` factory in
  `deploy/telegram-boundary.mjs`; restrict price extraction in `deploy/zeus-research.mjs`
  to Groq opens, require the pinned profile, recheck `pollCurrent` at transport and
  settlement. Bound scheduled work independently of reminders in `index.ts`.
- [ ] Replay on pinned build → green; run `bash bin/check-fixtures` → all lanes pass.
  Commit `feat: verify scheduled price checks through isolated Zeus research`.

- [ ] Install the exact reviewed helpers/plugins/runtime patch to explicit server destinations without enabling Hestia.
- [ ] Create protected Hestia/agent/service configuration outside Git, the private CA and service token, the Hestia profile and Hermes calendar adapter files. Preserve Zeus DM, existing group, Seneca and all personal routes.
- [ ] Start only the new private provider service after its isolated fixture and real-source checks pass. Do not add a Hestia Telegram binding yet.
- [ ] Verify real CBR, TVmaze, Groq transcription and Yandex `jane/good`; verify scheduled Zeus flight, hotel and concert observations with fresh public samples. Record only non-secret results.
- [ ] Verify Astra Responses/high/images/tools, Kimi `high`, Luna Personal, Hermes OAuth and conditional writes against a dedicated synthetic calendar event, reconciling and deleting only that event.
- [ ] If a required provider needs owner account creation or a new key, stop at that gate and request exactly that action; do not claim readiness.
- [ ] Commit only repository-safe deployment fixes and documentation: `chore: verify Hestia production prerequisites`.

## Task 5 — Recovery, final review and publication

- [ ] Install `restic` if absent; capture a consistent encrypted server snapshot with the runtime, configuration and state in one repository, and keep separate credentials outside it.
- [ ] Rehearse restoration of the exact bundle on a disposable isolated target, including OpenClaw `2026.12.20`, Node `24.24.0`, CLIProxyAPI `8.1.23`, helpers, plugin and media tools. Keep all production channels disabled.
- [ ] Measure scheduler and media load on the production-sized fixtures; confirm the gateway/CLIProxyAPI envelope.
- [ ] Run all fixture lanes and one fresh-context independent review of the complete branch. Resolve every actionable finding and re-run affected lanes.
- [ ] Merge the reviewed branch into local `main` only after verification. Publish as a code backup only after checking and, if necessary, disabling remote deployment workflows; publication is not activation.

## Task 6 — Single reviewed launch

- [ ] Require all real provider checks, off-host restore rehearsal, exact final tree hash, approved private configuration and a clean rollback checkpoint.
- [ ] Obtain the owner's final activation decision if not already explicit for this verified build.
- [ ] During one maintenance window, stop Telegram consumers/reminders/calendars, make the final consistent capture, apply only the reviewed Hestia switch, start one gateway and run the roster/inventory assertions.
- [ ] Verify isolated smoke delivery without adding the second participant as an administrator of Hestia. Confirm ordinary Zeus routing remains unchanged.
- [ ] Re-enable only the approved writers and scheduler; record observed Telegram update IDs separately from delivery receipts. Roll back on any isolation, roster, provider or duplicate-consumer failure.
