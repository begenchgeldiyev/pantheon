# Hestia: one forum, one release

**Hold activation.** The [specification](superpowers/specs/2026-12-26-hestia-design.md)
and [gateway boundary](adr/0012-shared-agent-boundary.md) require one reviewed
switch and separate owner authorization. An offline pass is evidence about the
code, not about a Telegram account, a provider subscription or delivery.

## Private inventory

Use the existing bot, account and Telegram consumer. Independently identify the
new forum by its numeric ID. Verify two distinct human IDs and the bot, a total
of three members, bot visibility of ordinary unmentioned messages and membership
updates, and send permissions in General and another topic. The current roster
probe expects administrator status for the bot; have the owner decide on that
permission. Do not reuse the existing Zeus group or expand DM access.

On a private **offline copy** call `deploy.hestia.prepare(config, policy)` with
`account`, `forum`, `owner`, `other`, `bot` (canonical string IDs), absolute
`workspace` ending in `workspace-hestia`, separate `agentDir` and `evidence`.
Evidence repeats account, forum, bot and `pair: [owner, other]`, plus `count: 3`,
`isForum`, `unmentioned`, `canSend`, `canObserve` all true. Supply facts from the
independent checks. Compare the candidate diff: one agent, one exact binding,
one local group rule. Confirm the original Zeus DM, existing group mention and
tool policy, and denied other DM. Validate the fully assembled candidate with the
staged CLI. Only after approval, render a new persona by hand from
`shared-agent-template/hestia/`; never overlay a restored or live workspace.

Stage to new paths on an isolated host, using the reviewed checkout:

```bash
bin/install-pantheon-helpers hestia "$stage/hestia"
bin/install-pantheon-helpers hermes-calendar "$stage/hermes-calendar"
bin/install-pantheon-helpers hestia-plugin "$stage/hestia-plugin"
```

The final helper roots are `$HOME/hestia` and `$HOME/hermes-calendar` for the
gateway service user. Keep all packages outside workspaces, protected from
plugin or model modification. Register the absolute plugin directory under
`plugins.load.paths`, include `pantheon-hestia` in the allowlist and enable its
entry with `hooks.allowConversationAccess: true` only in the reviewed release
candidate. Preserve the existing dialogue plugin and owner-only
`commands.ownerAllowFrom` entry `telegram:<owner>`. Do not enable plugins for
the first recovery boot. The scheduler lives in the gateway service; a separate
cron job or second consumer would be incorrect.

Check the effective Zeus group and DM tool inventory. Rehearse permitted
reads, edits and writes under the agent's own resolved workspace and private
memory lookup. The guard rejects file aliases, extra memory roots, custom
indexes and requests for other corpora. Resolve any incompatible tools or
index configuration before cutover.

Before first startup create separate empty `0700` directories under
`$HOME/.local/state/pantheon/` named `hestia` and `hermes-calendar`. For a
restore, use the matching restored stores instead. Startup prepares the empty
schemas and binds the calendar ID locally before the first booking. A changed
ID blocks setup. This step does not contact Google or prove token validity.

Private directories must be real, mode `0700`. Use single-link regular files,
mode `0600`, owned by the service user. Keep credentials outside Git, tool
inputs, prompts, logs and recovery manifests. Under `$HOME/.config/pantheon`:

| File | Required private inputs |
| --- | --- |
| `hestia.json` | `account`, `forum`, `pair` (owner first), `bot`, `topics` (General keyed `general`, numeric strings otherwise), `terms` (vetted public search key → phrase, no personal data). |
| `hestia.providers` | `telegram` (same bot token), `service` (fixed HTTPS origin), `token` (service bearer), `voice` (verified distinct female voice ID). |
| `hestia.key` | Independent, randomly generated 32-byte helper key encoded as 64 lowercase hex characters. |
| `hermes-calendar.id`, `hermes-calendar.token` | Fixed explicit Google Calendar ID, not `primary`, and current bearer for the Hermes endpoint. Arrange private renewal and test rotation before activation. Only Hermes makes provider calls. |
| Profile file and sibling `connections.json` | Explicit absolute `PANTHEON_PROFILE_FILE`. Preserve personal profiles. Set `shared` with `mode: individual`, validated `primary`, ordered `reserves`, `paused` and `calendarEnabled`. Match store controls. Check every route's generation, tools, images, reasoning and Responses support. |

Provide Python 3.12 with Pillow and IANA tzdata, working nested offline `bwrap`,
Poppler tools (`pdfinfo`, `pdftotext`, `pdftoppm`), `ffmpeg` and `ffprobe` in
the helper PATH `/usr/bin:/bin`. Verify actual sample formats and voice separately.
The private provider is an external dependency, **not shipped here**. Its HTTPS
JSON POST contract under `/v1/` is:

| Endpoint | Input → output |
| --- | --- |
| `capabilities` | `{}` → `search`, `historicalRates`, `transcription`, `watchValues` true and `voices` containing the configured `id`, `gender: female`, `distinct: true`. |
| `search` | `query` from public catalogue → `results` with `title`, HTTPS `url`, `snippet`, and integer `value` for watches. |
| `rate` | ISO `currency` and purchase `date` → same pair, positive integer `nominal`, decimal string `amount` in RUB and short `source`. Missing quotes stay pending. |
| `transcribe` / `speech` | Base64 WAV `audio` → `text`; `text` and `voice` → base64 Ogg `audio`. |

Check behavior, not just the capability advertisement. Test authorized calendar
availability, conditional move/cancel, readback after a lost response, calendar
revocation and fresh confirmation. Confirm the proxy route for `gpt-6.3-astra`
and each reserve. Only a verified HTTP 429 (5 min), 502 or 504 (30 s) selects a
reserve for a subsequent turn; there is no retry of the failing turn. Cooldowns
are process-local. Inspect status and issue `Пауза Гестии`, `Возобнови Гестию`,
`Отключи календарь Гестии` or `Включи календарь Гестии` only through the owner's
Zeus DM. A roster change independently pauses the forum. A failed membership
probe retains the last confirmed state, so check the roster again on recovery.

## Capture and rollback

Follow the [offline capture procedure](openclaw-recovery.md#2-prepare-a-consistent-recovery-capture).
Use one verified point in time for **all** writers, including helper processes.
Retain the previous compatible bundle and its matched private policy inventory.
Inside `capture/state/` preserve the native scheduler, sessions including
`agents/hestia/agent/openclaw-agent.sqlite`, `workspace-hestia/` and:

| Capture path | Source under `$HOME/.local/state/pantheon/` |
| --- | --- |
| `pantheon/hestia/hestia.sqlite` | `hestia/hestia.sqlite` — grants, facts, jobs, purchases, watches, pending requests and receipts. |
| `pantheon/hermes-calendar/hestia.sqlite` | `hermes-calendar/hestia.sqlite` — fixed calendar, provider mapping, in-flight writes and receipts. |

Keep the two parent directories separate (`0700`), databases and WAL/journal
sidecars `0600`. Include the matching credential-free profile, route generations,
permissions, roster, topic and catalogue inventories privately. Restore secrets
separately. Verify the source inventory against the capture before sealing. A
pre-Hestia capture or one missing both the agent and all its indicators cannot
establish shared recovery. Verify the encrypted restore in a fresh directory.
Never use the capture as a running state directory. Map the two restored trees
back to their separate private roots on an offline copy, outside all workspaces.
Run the verifier from a complete checkout including `bin/pantheon_ops`: it
reuses the command validator and receipt keys to check incomplete operations.
Each store maintains `recovery_records` in the same transaction as its domain
writes. The verifier compares row fingerprints in both directions, including
manual reminders, batches, permissions, memory dependencies, purchases, watches
and private mappings. Cancellation, expiry and forgetting retire the affected
records without retaining another copy of their contents. A mismatch blocks
sealing; never regenerate the index from a suspect database. This detects
missing or altered rows, not a simultaneous rollback of data and index. Check
the capture against the independent source inventory and latest permissions.
For example, a pending move must retain the original event fence and the
matching provider mapping until the private write is reconciled. A newer
Hermes revision requires the corresponding pending request and success receipt.
Each submitted calendar receipt retains the shared reference independently
of the command. Even before Hermes sees a creation, a missing or misbound
request blocks sealing. An unresolved fence requires a matching request; an
external conflict remains fenced with matching final receipts on both sides.
For each event the verifier derives the required reminder times from its last
scheduling time and rules. Only a recorded expiry cleanup retires a due row;
verification long after capture cannot excuse missing work. The verifier also
checks batch submission evidence. Use the same tzdata as the scheduler.
When background readback confirms an uncertain calendar change, its source
topic gets a separate queued notice with local time and zone. It expires after
24 hours. Revoked access blocks dispatch; a new revision supersedes the notice.

1. Before rollback, pause through Zeus and independently fence forum ingress,
   outgoing transports and scheduler. Drain writers and capture current state.
2. With the consumer stopped, switch the matched bundle, plugins, routes and
   controls together. Preserve the latest receipts, pending work and revocations.
   Never start an older worker against an incompatible schema. A pre-Hestia
   rollback removes the forum route together with the agent and keeps its state
   sealed; verify the forum cannot fall through to a personal agent.
3. Check `forum_access` against the newest owner permissions, including changes
   made after the backup. Resolve mismatches while fenced, using the stricter
   state. Keep uncertain calendar writes fenced until authoritative readback;
   never undo a confirmed event or repeat a submitted Telegram part. Inspect
   stranded claims manually. Restore alone never runs a job.
4. Recheck both personal routes, membership, destinations, credentials and
   dependencies before a separately authorized resume. Review any catch-up
   digest. Keep the old consumer fenced. Observe both participants and topics
   with the owner after cutover, distinguishing Telegram acceptance from delivery.

## Disconnected rehearsal and release decision

Use the [disposable namespace and package mounts](hestia-runtime.md#reproduce-offline)
with a verified Node 24.24.0 archive, OpenClaw 2026.12.20, CLIProxyAPI 8.1.23,
the media dependencies above, `restic`, Bun and the normal fixture prerequisites.
Run the staged suites there, then the following with a fresh writable temporary
directory. Set `PANTHEON_FIXTURE_PACKAGE` to the **patched disposable package**
for the native path; omitting it only exercises the adapter with a synthetic agent.

```bash
node --experimental-transform-types --test tests/hestia-flow.mjs
python3 -m unittest discover -s tests -p 'hestia_recovery_test.py'
bash bin/check-fixtures
git diff --check
```

The flow uses the installed helpers, synthetic forum updates and a local Google
transport substitute. The native case exercises OpenClaw subagent dispatch,
loss of gateway binding, preflight, the registered tool, policy wrapper and end
hook. It substitutes the turn facade and model execution. Recovery includes a
local encrypted restic round trip; a skipped restic case is not a pass.
Rehearse rollback privately against the exact retained bundle and off-host
snapshot before switching.

Recorded disconnected run (Node 24.24.0, OpenClaw 2026.12.20, CLIProxyAPI
8.1.23): both rehearsal configurations validated, 71 staged tests passed
including 15 forum flows, the isolated proxy authority check passed, and the
patched image suites passed 62 regression and 12 safety cases. All 12 fixture
lanes passed, including 21 recovery tests with the encrypted restore enabled.
The recorded run used synthetic identities, temporary homes and no external
network. Repeat it against the release candidate after any relevant change.

| Spec | Candidate / offline evidence | Independent external evidence and remaining gate |
| --- | --- | --- |
| §1 Routing | `deploy/hestia.py`, `hestia_config_test.py`, `hestia-runtime.mjs`: General, future topics and original routes | Existing bot and old group previously observed; new numeric forum, pair, bot membership, unmentioned updates and actual topic permissions unverified. |
| §2 Privacy | OpenClaw 2026.12.20 guard, `hestia-flow.mjs`, `household-flow.mjs`: stale grants, both directions, denied administration | Confirm membership visibility, configured effective permissions and private paths on final host. |
| §3 Conversation | Persona source, `context.test.ts`, memory tests, shared lookup, isolated topic sessions | Review manually rendered persona, topic names and real model behavior with authorized synthetic prompts. |
| §4 Calendar | Hermes Google v3 adapter, `hestia_calendar_test.py`, delayed confirmation and conditional move/readback | Verify separate identity, token renewal, fixed calendar, busy projection, ETags, cancellation readback and time zones. |
| §5 Reminders | `hestia_jobs_test.py`, pause/digest, restart between move and reminder | Verify single active timer, correct destinations and actual send permissions. |
| §6 Media | `hestia_media_test.py`, `bridge.test.ts`, staged projection and multipart voice | Verify sandbox, native codecs, sample quality, transcription and distinct female voice. |
| §7 Research | `research.test.ts`, `hestia_watches_test.py`, poll and timeout receipts | Verify vetted catalogue, live sources and reliable watch values. |
| §8 Budget | `hestia_budget_test.py`, cross-topic purchase query; historical and manual rates | Verify dated quote coverage and real receipt recognition with non-sensitive samples. |
| §9 Models | CLIProxyAPI 8.1.23, `agent-profiles.mjs`, loopback Responses and dialogue controls | Confirm authorized Astra and reserve generations, capabilities, quota behavior and owner control path. |
| §10 Operations | Node 24.24.0, `hestia_recovery_test.py`, two stores, rejected drift and no replay | Retain exact build and matching inventory; verify off-host backup, restore, rollback, final reviews and explicit operator approval. |

**Decision: blocked until every row has independent evidence.** Do not enable a
subset of capabilities, promote the bot or make a trial send to fill a gap.
