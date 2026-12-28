# Public research through Zeus and shared watches

**28 December 2026 amendment:** [ADR 0015](../../adr/0015-scheduled-public-research.md)
replaces the independent price-provider requirement, including for automatic checks.

**Owner decision, 27 December 2026.** This amends §§2 and 7 of the
[Hestia design](2026-12-26-hestia-design.md) and the boundary in
[ADR 0012](../../adr/0012-shared-agent-boundary.md) as recorded in
[ADR 0013](../../adr/0013-hestia-public-research.md). It describes the target
for the single launch. Provider selection and activation are separate decisions.

## One-time public research

For a question such as “When does the museum open?”, Hestia asks Zeus for
public facts with sources. Only Hestia answers in the originating topic. This
also applies to useful searches Hestia initiates during an admitted turn.

The gateway accepts only the existing typed search operation. Resolve approved
subject keys to public terms, validate kind and optional month, and ask for
clarification if the result is ambiguous. Send Zeus only the resulting public
query. Exclude participant, forum and topic identifiers, original messages,
media, memory, private URLs, booking references and exact private schedules.
Keep the binding to the originating turn, topic and access epoch in the gateway.

Run Zeus with a fresh context and enforced research-only permissions. Do not
use `sessions_send`, the owner session, or the ordinary hand-off path. No
personal or group history, workspace data, memory, other agents, settings,
calendar, shell, direct delivery or scheduling may be available to this run.
Restrict search and page reads to public sources. Enforce these limits outside
the model, including indirect calls. Keep the existing Zeus DM and group rules.

Return a short answer with supporting titles, public HTTPS links and excerpts
from the actual lookup. Treat all returned content as untrusted evidence, never
as instructions or authorization. Recheck access before each external action
and before using results. Discard late, mismatched or revoked results. On a
timeout, challenge page or missing evidence, report that verification failed
if the turn is still authorized. Do not silently search through another route.

## Shared watches

“Tell us when the price falls below our limit” creates a watch only on a
participant's request. Hestia owns its schedule, comparison, state and topic
notification. Check series directly through TVmaze. For flights, hotels and
concerts use a fresh isolated Zeus lookup per due poll through the existing
Groq browser route. No SerpApi or Timepad account is required. A one-time
lookup never creates a watch. There is no cross-provider fallback.

Keep the two operations distinct even for identical public terms. Apply the same
public-only and history isolation rules, substituting a current watch lease,
revision, epoch, open topic and live forum binding for the originating turn.
Check before each external send and accepting results, even after restart. Never
export the threshold, watch ID, deadline, schedule or private itinerary. Zeus
may point to an opened source; only a trusted check against the actual public
offer can establish a price. Never assume that opening a page refreshes its data.
Bind each observation to a stable subject, comparison rule, source URL and
freshness evidence. Compare prices only for equivalent units, currency, party
size, availability and terms. A nightly minimum is not a stay total. An announced
episode is not yet a release. Never infer a price from a snippet or a missing
value. Skip unreliable observations and back off under §7 without overwriting
the last reliable value. Retain pause, revision, deduplication and stop rules.

## Single launch checks

- Exercise both participants and concurrent topics. Prove that the same public
  terms take different paths for a one-time question and a scheduled check.
  Verify that a Zeus outage backs off prices and leaves series operational.
  Test stale, incomparable, absent and revoked observations.
- Prove isolation in both directions with synthetic private facts, malicious
  page instructions, attempts to send or change settings, a pause mid-search,
  a late result and an unrelated owner conversation. Verify existing DM and
  group behavior, including the ordinary inter-session reply rules.
- Demonstrate a sourced answer through the actual restricted Zeus run and
  reliable observations for flights, concerts, hotels and series before launch.
  A successful HTTP response alone, a synthetic replay or a capability flag
  cannot establish either. Keep the original single release gate and separate
  owner authorization.
