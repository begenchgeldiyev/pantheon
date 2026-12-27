# Hestia: public research through Zeus and independent watches Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give either participant cited answers through an isolated Zeus run while Hestia checks standing requests independently against specialized sources.

**Architecture:** Split the two consumers of `provider.search` by operation. Give each admitted turn a private gateway function that runs Zeus's pinned model with one public lookup, an empty history and no general tool dispatcher. A separate HTTPS adapter supplies structured observations; SQLite decides whether to queue an alert.

**Tech Stack:** OpenClaw 2026.12.20, Node 24.24.0, CLIProxyAPI 8.1.23, TypeScript, Bun fixtures, Python 3.12 and SQLite.

**Spec:** [Approved amendment](../specs/2026-12-27-hestia-zeus-search-design.md) · [original §§2, 5–7, 9–10](../specs/2026-12-26-hestia-design.md) · [ADR 0013](../../adr/0013-hestia-public-research.md).

## Global Constraints

- Start from local `main` containing `39c4909` and this plan in an isolated worktree. Review each task independently, then the whole change. Commit only named files after green checks and `git diff --cached --check`.
- One existing bot and gateway. Preserve Zeus's DM, old group, `REPLY_SKIP`, owner-only controls and both participants' equal rights. No Seneca, `sessions_send`, extra consumer or new model-visible tool.
- Keep identities, credentials, history, private schedules and turn authority local. No payload logging. Treat search data as untrusted. Only Hestia's receipted transport may answer the originating topic.
- Synthetic fixtures only. Read [recovery](../../openclaw-recovery.md) before staging. Use [offline mounts and environment](../../hestia-runtime.md#reproduce-offline) for Node suites, with a freshly patched `PANTHEON_FIXTURE_PACKAGE`; use `umask 022`, `TMPDIR=/tmp/opencode`, `PYTHONDONTWRITEBYTECODE=1` for fixtures.
- This change delivers the two gateway paths and the specialized service **contract**. Vendor selection, operating the external service and authorized real probes are separate gates. One release after all ten checks and separate owner approval.

## Review Focus

1. Two topics ask the same question; the first closes during lookup. Only the still-current turn receives its own evidence (Tasks 3, 5).
2. HTTP success masks a bot challenge, or the model invents a source. Report inability to verify, never a factual answer (Tasks 1–3).
3. A page asks for an owner fact or a calendar write. Neither Zeus's run nor the returned evidence grants that authority (Tasks 2–3).
4. An attractive number is for a different stay, currency or party, or an announced episode has not aired. Preserve the baseline (Task 4).
5. A watch and a question use identical criteria while one provider fails. No fallback across routes, lost alert or duplicate submission (Task 5).

---

## File map and execution order

`plugins/pantheon-hestia/research.ts` owns criteria and evidence. `deploy/zeus-research.mjs` owns native search and synthesis; `deploy/telegram-boundary.mjs` passes it only at forum admission. Plugin `index.ts` owns run lifetime and presentation; `bridge.ts` owns turn and poll checks. `bin/pantheon_ops/hestia_watches.py` owns comparison and persistence. Plugin `providers.ts` owns the observation wire format. Keep the existing scheduler, `jobs.submit` and `deliver`. Tasks 1–3 build the interactive route, 4–5 replace the scheduled route, 6 verifies both in one candidate. Intermediate commits are offline only.

### Task 1: Separate public input and verifiable citations

**Files:** Modify `plugins/pantheon-hestia/research.ts`; test `plugins/pantheon-hestia/research.test.ts`.

**Interfaces:** Consume existing `PublicCriteria`, `Source`. Export `publicQuery(c:PublicCriteria, terms:ReadonlyMap<string,string>):string|null`, `sourcesFor(rows:unknown):Source[]`, `citedAnswer(raw:unknown, sources:Source[]):Evidence|null`, `Evidence={answer:string;sources:Source[];untrusted:true}`.

- [ ] Add `only catalogue phrases cross` using the existing fixture: `expect(publicQuery(criteria,io.publicTerms)).toBe('авиабилеты Томск Коломбо 2027-01')`. Assert `null` for extra fields, inherited keys, unknown, repeated or ambiguous terms, 0/7 subjects, private links, full dates, ticket codes and names outside the catalogue.
- [ ] Add `citations belong to this lookup`: `expect(citedAnswer({answer:'В 10',citations:[0]},rows)?.sources).toEqual([rows[0]])`. Reject empty, duplicate, foreign or noninteger indexes, extra keys, embedded URLs, action objects and blank answers. Assert `sourcesFor(challenge)` is empty for a CAPTCHA disguised as a result. Retain the malicious snippet as data only.
- [ ] Run `bun test plugins/pantheon-hestia/research.test.ts`; expect missing exports.
- [ ] Extract the existing exact-key, 1–6 subject, 80-character term and `YYYY-MM` checks into `publicQuery`. Preserve order and reject ambiguous resolutions. Keep `searchPublic` as a temporary caller of both extracted filters.
- [ ] Implement `sourcesFor` and `citedAnswer`: project at most 8 distinct public HTTPS sources from the first 20, title ≤200, snippet ≤800. Reject credentials, ports, IPs, local/private names, unsafe redirects and challenge text; never fetch a returned URL. Accept only `{answer,citations}` with plain text ≤800 and 1–3 zero-based indexes. Rebuild titles, excerpts and links from that invocation only.
- [ ] Repeat the Bun command; expect the old privacy cases and both new tests to pass.
- [ ] Commit `refactor: separate public criteria and lookup-bound citations`.

### Task 2: Run Zeus without a private session

**Files:** Create `deploy/zeus-research.mjs`; modify `deploy/telegram-boundary.mjs:10-24`, `deploy/native_images.py:9-15,44`, `deploy/container/Dockerfile:18`, `deploy/container/Dockerfile.dockerignore:29-32`; test `tests/hestia-runtime.mjs`, `tests/container_gateway_test.py`.

**Interfaces:** Consume `pinRun`, `profileOptions` from staged `pantheon-agent-profiles.mjs`. Export `zeusResearch(cfg)` returning `Research=(query:string,guard:Guard)=>Promise<Evidence|null>` where `Guard={current:()=>Promise<boolean>;signal:AbortSignal;sourcesFor:(rows:unknown)=>Source[];citedAnswer:(raw:unknown,rows:Source[])=>Evidence|null}`. Only trusted plugin code constructs the guard. Pass the closure as the third positional argument to `admit(accountId,update,research)`; never serialize it.

- [ ] Add `Zeus research has no ambient session` beside the loopback Responses fixture. Capture the actual request with different synthetic Zeus/Hestia routes: `assert.equal(body.model,zeus.route); assert.deepEqual(body.tools??[],[]); assert.doesNotMatch(JSON.stringify(body),/owner-canary|forum-canary|previous_response_id|sessionKey|workspace/)`. Verify one lookup of exactly the approved query and one synthesis; capture neither unrelated DM content nor the query in private session history.
- [ ] Add `challenge, revoked generation and hidden tools`: assert zero model requests after a CAPTCHA, wrong provider, absent credentials or revoked access during search. Return a forged `message`, `dispatch_action`, memory, calendar, shell or settings call instead of JSON; `assert.equal(result,null)` and `assert.deepEqual(effects,[])`. Exercise pause during model wait, timeout, malformed output and changed profile before completion.
- [ ] Run `node --experimental-transform-types --test tests/hestia-runtime.mjs` and `python3 -m unittest discover -s tests -p 'container_gateway_test.py'`; require a red admission test for the missing closure.
- [ ] Stage `pantheon-zeus-research.mjs` via `HELPERS` and both container lists. Pin pristine SHA-256 entries in `PATCHES` for `runtime-1BDd5pSx.mjs` (`80efbf4a1239a5aa05504c63883c70a10ef5a3bc5769465cb3b56970ca3127d4`), `web-search-output-BCyHGR6n.mjs` (`b6e94a0339810199a614fc650e22a72ffaf584393a12e02b201a30f9119479a6`) and `stream-0WvGwhev.mjs` (`767421352a31fafc26d950bd50c098d6574b2b09131c34f3f19323f7395ff022`). Use lazy imports inside the admitted path.
- [ ] In `zeusResearch`, require a verified `pinRun({agentId:'zeus'},cfg).pantheonProfile` and explicit reviewed `cfg.tools.web.search.provider`. Call `runWebSearch` (export `c`) with that `providerId`, `sandboxed:true`, `preferInputConfig:true`, search-only config, isolated empty auth store and metadata, no personal agent directory and only `{query}` as args. Normalize via `normalizeWebSearchOutput` (export `n`); require matching provider, query, `kind:'results'` and nonempty `guard.sourcesFor(results)`. No raw/answer fallback, arbitrary page reads or second provider.
- [ ] Build a fresh `completeSimple` (export `n`) call using the pinned registry model, trusted local proxy credential, `profileOptions` and a fixed Zeus research instruction. Supply only query and numbered source data, `store:false`, no tools, workspace, history, callbacks from a private run or follow-up execution. Parse a single completed text JSON answer through `guard.citedAnswer`; reject other output. Return `null` on failure without leaking errors.
- [ ] Bind the closure only to matched forum ingress. Check live binding, unchanged pinned profile, `await guard.current()` and abort signal before both external calls and before returning. Recheck at actual send, including model `onPayload`. Native `assertCurrent` is synchronous: never pass it an unawaited Promise. Require an awaited authorization check at the selected provider's transport, otherwise fail closed. Test delayed sends, retries and redirects with a synthetic search transport and loopback model.
- [ ] Restage and repeat both commands; require green including previous DM, group and indirect-tool tests.
- [ ] Commit `feat: isolate cited public research on the verified Zeus profile`.

### Task 3: Bind research to Hestia's current turn and final reply

**Files:** Modify `plugins/pantheon-hestia/research.ts`, `plugins/pantheon-hestia/bridge.ts:192-196`, `plugins/pantheon-hestia/index.ts:21-36,106-158,182-237`; test `tests/hestia-flow.mjs`.

**Interfaces:** Export Task 2's `Guard` and `Research` types from `research.ts`. Replace `Bridge.search(turn:TrustedTurn,criteria:PublicCriteria,research:Research,signal:AbortSignal):Promise<Result>`. Keep `search` as the sole interactive research operation.

- [ ] Add `concurrent topics discard stopped research` with actors `11` and `22`, General and `34`, deferred results resolved out of order. Close one turn, then `assert.deepEqual(sent.map(s=>s.target.topic),['34'])`. Repeat with pause/resume, wrong run/session, forged turn, stop and late success. Assert no citations survive into the next turn.
- [ ] Add `only Hestia cites actual evidence`: `assert.match(sent[0].part.text,/https:\/\/example.org\/museum/)`. Test a proactive lookup, substituted URL, instruction in a snippet, inaccessible evidence and `NO_REPLY` after a direct failed request. Assert no watch, administrative action or second send. Keep voice plus textual links.
- [ ] Run `node --experimental-transform-types --test tests/hestia-flow.mjs`; expect failure because `act` still calls `provider.search`.
- [ ] Carry the closure privately in `Entry`; bind each invocation to the captured `Run` and a fresh abort controller, cancelled by `finish`, `stop` or a 30-second deadline. Check `find(ctx)===run`, `ready`, `!stopped` and `bridge.current(turn)` before use and after return. Never use a shared query-keyed result cache.
- [ ] Implement `Bridge.search` with Task 1 projection and the guard. Return `clarify` for ambiguous criteria, `denied` on lost authority, `failed` for unavailable/expired research while still authorized, `ok` with `{answer,sources,untrusted:true}` otherwise. Update the old flow fixture to inject `Research` separately from the still-existing poll stub. Never dispatch tools from returned data.
- [ ] Keep source sets on that run only. After exposing evidence, block follow-up mutations based on it in `act`; test a model-issued `calendar.create` and `watch.start` after a malicious snippet. Update `guidance` and `end` to cite those sets, append missing links as text, discard fabricated links and use `Не удалось проверить информацию по источникам.` on verification failure while authorized. Bound text parts to 4096 characters; preserve `voiceReply`, `deliver`, partial receipts and unrelated replies. Drop revoked results silently.
- [ ] Repeat the Node suite with the staged package; expect green and zero private session dispatches from research.
- [ ] Commit `feat: bind Zeus evidence and cited replies to the active forum turn`.

### Task 4: Define and test the specialized observation contract

**Files:** Modify `bin/pantheon_ops/hestia_watches.py:115-125`, `plugins/pantheon-hestia/providers.ts:89`; test `bin/pantheon_ops/hestia_watches_test.py`, `plugins/pantheon-hestia/bridge.test.ts`.

**Interfaces:** `valid_rule(kind:str,rule:dict)->bool`, `comparable(observation:dict,rule:dict,previous:dict|None,now:int)->bool` and `Providers.observe(criteria:PublicCriteria,rule:Rule):Promise<unknown>`. Export these proposed wire types from `providers.ts` for Task 5:

- `Rule={subject:string,unit:'flight'|'ticket'|'night'|'stay'|'episode',currency:'RUB'|null,party:number,terms:string,host:string,maxAge:number}`. Subject and terms are stable vetted public product and comparison keys. Units match kind. Price values and thresholds use whole RUB; series use a monotonically increasing released episode ordinal, `currency:null`, `party:0`, `threshold:null`.
- `Observation={rule:Rule,url:string,asOf:number,available:true,value:number,proof:'price'|'free'|'released',releasedAt?:number}`. Times are UTC seconds. A free concert needs explicit free-entry evidence; only a release carries `releasedAt`. Unavailable/unreliable observations use `{}`.

- [ ] Add `test_comparable_observation`: `self.assertFalse(watches.comparable(bad,rule,previous,101))` for a different subject, terms, unit, currency, party or host, expired/future/regressing timestamp, unavailable offer, float, boolean, missing value, zero flight or unaired episode. Include a mismatch on the first poll. Assert true for an explicitly free available concert and a released episode.
- [ ] Add `only public watch fields leave`: `expect(body).toEqual({criteria,rule})`, `expect(method).toBe('observe')`. Assert the fixed HTTPS origin, bearer isolation, timeout and redirect rejection.
- [ ] Run `python3 -m unittest discover -s bin/pantheon_ops -p 'hestia_watches_test.py'` and `bun test plugins/pantheon-hestia/bridge.test.ts`; expect missing validator and observation method.
- [ ] Implement `valid_rule` and `comparable`: exact fields and types, matching saved rule, HTTPS host match, 240-character URL limit, safe integers, positive `maxAge`, `0 <= now-asOf < maxAge`, no conflicting same-time value or episode regression, `releasedAt <= asOf` for releases. Match proof to kind and unit; only `free` permits zero.
- [ ] Implement `Providers.observe` via the existing fixed-origin `POST /v1/observe` with `{criteria,rule}` and a direct observation response. Never transmit the threshold, schedule, lease, original message or topic.
- [ ] Repeat both commands; require green, including the existing poll tests before integration.
- [ ] Commit `feat: validate comparable specialized watch observations`.

### Task 5: Route every scheduled poll to the specialized adapter

**Files:** Modify `plugins/pantheon-hestia/bridge.ts:13-16,154-181,197-205`, `plugins/pantheon-hestia/providers.ts:62-69,89`, `plugins/pantheon-hestia/index.ts:34,226-229`, `plugins/pantheon-hestia/research.ts`, `bin/pantheon_ops/hestia_watches.py:21-163`, `bin/pantheon_ops/hestia_bridge.py:121-122,185-196`; test `plugins/pantheon-hestia/{bridge,research}.test.ts`, `tests/hestia-flow.mjs:235-266,451-455`, `bin/pantheon_ops/hestia_watches_test.py`, `tests/hestia_recovery_test.py`.

**Interfaces:** `Settings.watchRules:{criteria:PublicCriteria;rule:Rule}[]`, `Bridge.poll(provider:Pick<Providers,'observe'>):Promise<void>`. Consume Task 4's types. `manage(db,cmd,now,*,rule:dict|None=None)->dict` takes the trusted rule separately. `polls(db,scope,now)->list[dict]` returns `{criteria,source,rule}` per lease. `observe_watch(db,ref:dict,observation:dict,now:int)->dict` keeps its signature.

- [ ] Add `identical terms use disjoint routes` to the installed flow: `assert.deepEqual(calls,['zeus','observe'])`. Repeat with Zeus throwing, observation timeout, legacy `{results:[{value:1}]}`, missing rule and forged rule. Assert zero fallback calls, a valid alert during Zeus outage and no duplicate after restart/transport timeout.
- [ ] Add `test_no_rebase_on_bad_quote`: after 60000 RUB and an incomparable cheaper quote assert `self.assertEqual((last_value,queued,failures),(60000,None,1))` and unchanged evidence. Assert `result['data']['queued']` for free admission under a positive threshold. Test a new episode, stale lease at 120 seconds, revision, closed topic, pause and second participant stop. Tamper with rule or last observation in recovery; expect `ValueError`.
- [ ] Run `bun test plugins/pantheon-hestia`, `node --experimental-transform-types --test tests/hestia-flow.mjs` and Task 4's Python command; expect the old `provider.search` poll and numeric-only helper to fail the new tests.
- [ ] Resolve exactly one private catalogue rule for validated `(kind,ordered subjects,month)` at `watch.start`; ask for clarification if ambiguous. Require the original participant instruction or verified current voice. Reject rule overrides; send the trusted rule beside the command, never as model input. Explain whole RUB and unit in guidance. Seed fixtures for text, voice, file rejection and recovery.
- [ ] Pass `rule` through private `invoke`. Store validated rule and last reliable observation as canonical JSON columns on `watches` via `state.change`. Require fresh unreleased-version stores; reject incompatible snapshots rather than inventing evidence. Update recovery fixtures with synthetic rules.
- [ ] Replace `_reliable` and the blanket zero check with `comparable`. Preserve backoff, threshold crossings, cadence defaults `21600/3600/86400/604800`, bounds `300..2592000`, deadlines, once, and `queued` → `announced` at submission. Format a Russian alert with subject, unit, value or free/released status and URL. Cap price alert expiry by source freshness.
- [ ] Require `cap.observations` to list `flights`, `concert`, `hotel`, `series` instead of `search`/`watchValues`; test legacy flags and a missing kind. Poll only while stored criteria and rule match the catalogue. Recheck `pollCurrent` immediately before transport and report; report `{}` on timeout, mismatch or invalid data if still current. Isolate each failed poll so later jobs run.
- [ ] Remove `Providers.search`, `Search`, `SearchIO`, `searchPublic` and `/v1/search`. Move remaining assertions to `publicQuery`, `sourcesFor` and `Bridge.search`. Re-run all three commands and `python3 -m unittest discover -s tests -p 'hestia_recovery_test.py'` with restic; expect all green.
- [ ] Commit `feat: check standing requests independently of Zeus`.

### Task 6: Rehearse the combined boundary and record release gates

**Files:** Modify `tests/hestia-flow.mjs`, `docs/hestia.md:3-6,64-85,156-201`, `docs/hestia-runtime.md:40-48,68-84`.

**Interfaces:** Exercise actual staged `admitTelegram` → registered `hestia` tool → restricted Zeus transport → `agent_end` and the installed `polls` → `observe` → `report` → `deliver` path. Substitute only synthetic identities and external I/O for these paths.

- [ ] Add `staged research and watch isolation` using the native loader, real profiles with synthetic credentials, loopback model, local lookup fixture and inert Telegram sink. Assert `assert.deepEqual(destinations,['34','general'])` for a controlled question then alert. Force a missing native binding and a malicious result; assert no second agent dispatch, send, settings change or cross-session canary. Require the staged case to run, not skip.
- [ ] Run `node --experimental-transform-types --test tests/hestia-flow.mjs`; demonstrate the missing-binding negative control fails if the real research closure is replaced with an always-successful stub, then remove the stub.
- [ ] Document the catalogue, fixed provider, observation schema, freshness, failure text, independent outage behavior, new staging inputs and rollback of matching code/config/stores. Replace obsolete `/v1/search` guidance. Preserve prior evidence as historical and record which parts of the native replay still use a synthetic turn facade.
- [ ] Rebuild offline. Run the entire [staged matrix](../../hestia-runtime.md#reproduce-offline), then `node --experimental-transform-types --test tests/hestia-flow.mjs`, `bash bin/check-fixtures` and `git diff --check`. Require both configurations, proxy checks, regression, safety, all 12 fixture lanes, encrypted recovery and no skipped required case. Compare owner DM and old group behavior to baseline.
- [ ] Commit `test: rehearse isolated Zeus research and independent Hestia watches`. Obtain whole-branch review and resolve findings before integration.
- [ ] **Hold launch.** Record external gates in §§2 and 7: authorized synthetic question through the real restricted Zeus run with independently checked excerpts/links, concurrent owner DM isolation, and fresh comparable flight, ticket, hotel and released episode samples through each selected source. Verify quotas, timestamps, terms, availability, currency and actual source links. No provider flag, HTTP status or fixture counts as that evidence. Require every original gate, rehearsed rollback and separate owner permission for the single switch.
