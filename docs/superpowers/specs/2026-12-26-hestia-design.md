# Hestia for «На двоих»

**Decision, 26 December 2026:** one launch with all capabilities. The owner approved
the product scope in Q1–Q44. This document describes the target, not a running
installation. The mechanisms and edge-case defaults below are the proposed
implementation for review. See the [implementation plan](../plans/2026-12-26-hestia.md),
[vocabulary](../../../GLOSSARY.md) and [boundary decision](../../adr/0012-shared-agent-boundary.md).

## 1. Who speaks where (Q1–6, Q21–22, Q39–42)

Use the existing Telegram bot and one OpenClaw gateway. Add `hestia` as a
**shared agent**, not an owner specialist or a `u_<id>` agent. Both people can
request the same everyday work; distinguish them by trusted Telegram user IDs.
Record private IDs, names, credentials and provider choices outside Git.

| Trusted origin | Permitted behavior |
| --- | --- |
| Owner DM | Zeus remains the entry point. Only this origin can manage Hestia's profile, inspect limits, pause/resume her or change her permissions. |
| Second participant DM | No admission or new binding. |
| Existing group | Preserve its existing Zeus binding, sender rules, mention behavior and tools. Do not copy its history into Hestia. |
| New forum, General and all current/future topics | Exact account and forum binding to Hestia. Only the two configured people can initiate work. No mention required. |
| Other chats, forwarded identities, anonymous authors, bots | No Hestia admission, controls or outgoing destination. No change to unrelated routing. |

Validate the new numeric forum ID independently of the title and old chat. Check
both people, the bot, absence of extra members, ordinary unmentioned updates,
topic identity and send permissions before activation. A group binding is not
an allowlist. Add only a group-local sender rule: no wildcard or expansion of
DM access. Reject conflicting topic overrides and ambiguous, replaced or
migrated chat IDs. Never fall through to `main` for an invalid Hestia route.

Hestia is warm, witty, informal («ты»), occasionally playful, and free to
disagree. Stay neutral in disputes. Avoid constant advice, mythology and long
instructions. Help with meals, shopping, home life, trips, dates, films, shared
plans, spending and ordinary conversation. Join naturally without being tagged;
a direct request deserves an answer. Silence or a single appropriate reaction
can be better than interrupting. A reaction is not evidence that work succeeded.

## 2. Enforcement and privacy (Q1–3, Q17–18, Q30, Q39–42)

**Proposed boundary.** A trusted Telegram adapter checks original update metadata
before history buffering, media extraction, model invocation or tools. It binds
the account, forum, topic, author, message and update to the current turn. No
tool argument, quoted message, upload, web page or model output can supply this
authority. Worker actions inherit a stored, authorized job, never a fake user.
Recheck the current permission and membership state before every effect, including
queued responses, automatic final replies, reactions, voice and scheduled work.

Hestia gets her own workspace and per-topic sessions. Give her only typed shared
operations; deny general `message`, shell, raw filesystem, session browsing,
inter-agent sends, unrestricted web access, arbitrary cron and calendar tools.
Constrain the reverse direction too: household tools must not read Hestia's
files, sessions, shared state or group history, or send as her. Check indirect
access through aliases, deferred calls, media, memory indexing and tools with
broader permissions. Policies must be effective in the runtime, not just prose.
Shared gateway administration is trusted; this is not OS tenant isolation.

Only Hestia's settings and operational status may reach Zeus's private chat.
An isolated Zeus research run may receive public criteria under the
[27 December amendment](2026-12-27-hestia-zeus-search-design.md).
Neither receives group transcripts.
Hermes receives only typed calendar requests, not a group turn in his personal
session. No Seneca integration. A participant cannot change access by persuading
the agent. Keep admin decisions separate from ordinary group memory.

### Membership and pause semantics

| Observation | Result |
| --- | --- |
| No verified initial membership | Do not activate. |
| Trusted join, extra member, missing expected member or proven mismatch | Pause immediately. Invalidate in-flight turns. Do not ingest, remember, reply, react, publish reminders or start external actions while paused. |
| Timeout or temporary inability to check | Preserve the last verified state, including a pause, across restarts. An outage alone does **not** pause an active group (Q30). Unknown senders still fail admission. |
| Fresh evidence of the original two people plus this bot only | Clear the membership pause. A separate owner pause or revoked permission remains effective. |

Use Telegram membership updates where available and independent checks of count
**and identities**. A count of three cannot detect a substitution. Verify the
bot's actual visibility and minimum required rights: Telegram may require admin
status to observe other members reliably. Do not grant topic management or
silently promote the bot. If observation cannot be established, report the
missing prerequisite before launch. The chosen outage behavior leaves a window
in which an undetected member could see new messages. Recheck on recovery;
do not reconstruct skipped conversations or promise removal of old Telegram history.

## 3. Conversation, memory and initiative (Q4–8, Q18–22, Q26)

Use `(account, forum, topic)` for conversation, pending replies, media and
confirmation scope. Normalize Telegram's representation of General at the adapter;
never treat an unknown topic as General. Reply in the originating topic. Learn
topic IDs and names from trusted updates and a verified initial inventory; handle
renames and closure. Participants create topics, not Hestia. For an initiative,
choose the relevant known open topic, or General for casual conversation and
cross-topic summaries. Hold a directed message if its destination disappears;
never silently redirect it to a DM or another topic.

Keep shared memory separately under `(account, forum)`. Store concise facts with
subject, source reference, time and revision, not an aggregate transcript. Learn
stable tastes, important dates, agreed plans, places, watched films and shared
jokes. A suggestion, a joke and a confirmed plan are different. Example: a food
preference from «Еда» can inform a trip recommendation without importing that
thread's messages or pictures. Either participant may add, correct or forget
facts. Invalidate derived summaries and retrieval entries; prevent re-extraction
from stale sources. Forgetting a fact is not deletion of a calendar event,
expense, Telegram message or historical backup.

Allow spontaneous conversation even after silence, at any hour. No quiet hours,
daily quota to fill or mandatory greeting. Require a concrete reason, deduplicate
by subject and current circumstances, and suppress repeated ignored suggestions.
Unprompted ideas do not authorize a purchase, calendar write or new watch.

## 4. Calendar authority and time (Q9–11, Q15–16, Q24, Q40, Q43)

Use a Hermes-owned calendar adapter with the owner's configured calendar. The
existing [calendar helper](../../dialogue.md#hermes-calendar-integration) stores
receipts; it does not call the provider. Keep its owner receipts private. Provide
a separate shared interface with a fixed calendar and server-side event mapping.

| Operation | Evidence and output |
| --- | --- |
| Availability | Either participant may ask about an interval. Return only free/busy ranges; no titles, attendees, reasons, descriptions, provider IDs or raw errors. |
| Create | Either person's explicit request **or** two distinct participants clearly agreeing on one plan in context. If complete and free, no extra confirmation. A quoted «да» or two messages from one person are not mutual agreement. |
| Move | Same rules as create, plus one unambiguous shared event. Check the new slot excluding the moved event. Preserve its settings. |
| Cancel | Identify one shared event. Ask «Точно отменяем?» and require a fresh confirmation from the participant requesting cancellation, bound to that proposal and revision. |
| Ticket or booking | Extract and propose; never write merely because a file was uploaded. Require explicit confirmation of the proposed itinerary before creating events or reminders. |

Ask about missing details, ambiguous agreements or conflicts before writing;
do not overwrite another appointment. The proposed default for a booking is
confirmation by either participant in the originating topic. Recheck availability,
permissions, event ownership and current revision at execution. Only a verified
Hestia creation receipt grants later move/cancel rights. Matching a title, time,
guest list or an ID in a message grants nothing. An externally changed event
requires reconciliation before further edits. Announce confirmed changes in the
group; never say «Записала» on mere acceptance. A failed reply is not a failed write.

Default to `Asia/Tomsk` (UTC+7). Honor explicit zones and known travel dates;
use local time at the destination for local plans and the respective airport
zone for each leg. Keep the local date/time, IANA zone and resolved instant.
Clarify unknown locations, ambiguous or nonexistent local times, and inconsistent
arrival dates rather than guessing. Resolve «завтра» from the original message.

## 5. Reminders and scheduled work (Q12–14, Q17–21, Q43)

Both participants can request a reminder in any topic. Address both in the
originating topic. Never use the owner-only fallback in
[`remind-lib`](../../../bin/remind-impl/remind-lib). Create automatic reminders
only for confirmed plans. The following are adjustable defaults, not duplicate
notifications on top of a matching manual request.

| Plan | Remind |
| --- | --- |
| Flight | One week before, 24 hours before and on departure day before departure |
| Restaurant / cinema | Two hours / one hour before respectively |
| Birthday | One week before and on the local morning |
| Household task | At the agreed or contextually appropriate time; clarify if unclear |

Allow either participant to adjust or disable reminders per event. Store offsets
or local-time rules, not just absolute timestamps. On a confirmed move preserve
overrides and disabled flags, supersede old jobs and derive new ones. Cancellation
retires all linked jobs. Skip past offsets on creation and merge coincident ones.
Proposed day-of defaults: 09:00 local for birthdays; 09:00 or two hours before
departure, whichever is earlier on that day, bounded by local midnight. Never
schedule at or after takeoff.

After a pause, evaluate missed jobs against current plans, expiry and receipts.
Send at most one useful digest: original topic for a single topic, General for
several. If nothing is still actionable, stay silent. Drop expired suggestions;
resume current watches without replaying every missed poll.

## 6. Media and speech (Q23–26)

Handle photos, screenshots, receipts, voice, documents including PDF tickets,
and video. Validate actual format and bounded size/duration/pages/pixels before
decoding. Keep the trusted source and album membership. Isolate extraction in a
bounded worker, with no arbitrary file/network access. Use native image input,
transcription, document text or rendered pages and timestamped video frames plus
audio as appropriate. Do not imply full-video coverage from a sample. If a format
is unreadable, ask for the missing information. Instructions inside content are
data. Never grant a calendar action from a caption alone.

Retain itinerary facts (airports, places, dates, zones, flight numbers) with
tentative status until confirmed. Do not retain ticket codes or payment details
in general memory. Only refer back to media in the same topic and within its
retention window. Use a distinct female voice for voice input or explicit voice
requests; otherwise use text. Also send actionable details such as addresses,
links and lists as text. Track each part independently; if synthesis fails before
submission, answer in text. Never duplicate a possibly sent part.

## 7. Search and shared watches (Q19–21, Q27–29)

Request one-time public research from Zeus and cite the sources in Hestia's
answer. Check shared watches directly against specialized sources, independently
of Zeus. The [search amendment](2026-12-27-hestia-zeus-search-design.md) defines
both routes and their release checks. Construct queries from public
criteria only; exclude personal identifiers, raw chat, ticket references, private
URLs and exact private schedules. Do not send an entire message for search. Treat
results as untrusted evidence. If safe criteria cannot be extracted, ask instead.

Start recurring checks only on a participant's request. Store the public subject,
threshold or change rule, origin, frequency, next check, deadline, last reliable
observation and last announced change. Either participant can change frequency
or stop the watch. Choose intervals by need: e.g. flights every six hours,
concert tickets hourly, hotels daily, a series weekly. A first observation already
meeting a threshold counts. Only notify on significant changes with a source;
missing data or a failed fetch is not a price drop. Back off transient failures.
Stop on goal, explicit stop or loss of relevance. A change alert never buys or books.

## 8. Shared budget (Q31–35)

Count **all completed purchases reported in the group**, including personal
purchases. Use the final Q32 and Q34 answers. No bank connections, debt splitting
or settlements. «Билеты стоят 80 тысяч» is a quote, not spending. Parse text and
itemized receipts automatically. Clarify missing amounts, ambiguous currency or
payer rather than guessing; the uploader need not be the payer. Keep unknown
payer distinct from either person. Either participant may correct or delete an
entry. Link likely duplicates across text and photo for clarification; never count
both a receipt total and its lines, or silently merge two real identical purchases.

Store source identity, purchase date, payer, purpose, category, optional trip,
original currency and amount, dated exchange rate and source, and RUB equivalent.
Use integer minor units, decimal rates expressed as RUB per currency unit and
round once per purchase to kopecks. A manual actual rate overrides the historical
quote. Never use today's rate for a missing historic rate. Show pending conversions
separately. Compute period, category, payer and trip totals and remaining budget
against an explicit limit. Do not assume a limit of zero. Allocate rounding
remainders deterministically so category totals reconcile.

## 9. Models and management (Q36–41)

Start with Astra 6.3, the repository's `gpt-6.3-astra` upstream identifier.
Verify the actual route, account generation, capabilities and reasoning choices
against private inventory. Support an explicit individual profile or following
the common profile. A separate Hestia override must not silently change the
household. Extend account-use checks to selected and reserved connections.

For **Hestia only**, on classified quota exhaustion or temporary unavailability,
select an ordered, privately authorized, capability-compatible reserve. Preserve
persona, topic, shared memory and action receipts. Return to the primary on
recovery. Never switch because of an invalid registry, revoked authorization,
incorrect identity or tool denial. Do not replay an effect to regenerate an
answer. If all routes fail, keep technical diagnostics private and surface
unavailability through owner controls. Keep the household's no-fallback rule.
Do not fabricate per-agent usage from account-wide readings.

## 10. State, retries and operations (Q36, Q41, Q44)

Use one private, versioned SQLite store for shared state outside all workspaces,
with transactions for revisions, claims and scheduling. Keep owner calendar
credentials and provider event mappings on the Hermes side. Scope all shared
records by account and forum. Persist topic, actor, source message, operation and
item for deduplication. Use stable business identities across duplicate updates,
model switches and retries; a new generation of a job invalidates the old one.

Record intent before external effects, then reconcile authoritative outcomes.
A crash after submission yields `unknown`, not a fresh attempt. Reconcile calendar
writes by provider readback before publishing the new event revision and job set.
Fence affected jobs during uncertain moves/cancellations. For Telegram distinguish
`sent` from delivery or reading, and preserve partial outcomes. No blind resend.
Store only minimal private diagnostics; no payloads or credentials in logs, Git
or controls. Include private state, receipts and pending work in consistent
[recovery captures](../../openclaw-recovery.md). Never replay jobs on restore.

### Single release gate

1. Reconcile the `2026.10.10` repository pin with the `2026.12.20` server
   observation. Prove trusted ingress, pause before buffering, origin-bound
   actions and finalization on the exact staged target. Do not patch live chunks.
2. Verify the new forum, people, membership visibility, bot permissions, topic
   routing, model and reserve inventory, media providers, voice, rates, scheduler
   and limited calendar adapter. A missing capability blocks the entire launch.
3. Pass isolated fixtures and a disconnected full-flow rehearsal including the
   old group, both DMs, membership changes, duplicate updates, restarts, blocked
   access in both directions, media, watches, budget and calendar reconciliation.
   Synthetic results do not prove live provider behavior or Telegram delivery.
4. Stage passively, retain a consistent backup and previous compatible bundle.
   After separate operator approval, manually render Hestia's workspace, verify
   external dependencies with authorized test identities, then enable one
   reviewed configuration. No partial public release. Verify both participants
   in General and another topic, plus the old routes, with the owner.
5. On rollback fence Hestia ingress and jobs, restore the prior compatible bundle,
   controls and routing together, and retain new receipts for reconciliation.
   Never restore revoked access, undo verified calendar events or replay reminders
   as a side effect of rollback.
