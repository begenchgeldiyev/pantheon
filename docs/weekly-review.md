# Personal weekly review

The [Python helper](../bin/pantheon_ops/weekly_review.py) is staged for Zeus.
Seneca's work standup and ordinary [owner-DM routing](dialogue.md) stay unchanged.
This repository supplies no live adapter, providers, approved private settings
or installed review job. Nothing here starts a job or sends a message.

## Reproduce offline after each upgrade

Seven reviews reported clipped Hermes replies. The next launch lacked
confirmation. Test those conditions separately. These checks cannot establish
the production cause or verify the private job.

From the repository root, use Python 3.12 with Tomsk zone data, Node and
`tar`. Set `ARCHIVE` to a separately prepared pristine OpenClaw npm archive
matching [the release pin](../deploy/releases.json). No installation, gateway,
credentials or network access is needed.

```bash
export TMPDIR=/tmp/opencode PYTHONDONTWRITEBYTECODE=1
python3 -m unittest discover -s bin/pantheon_ops -p 'weekly_review_test.py' -v
ARCHIVE=/path/to/openclaw-2026.12.20.tgz
node tests/weekly-review-runtime.mjs "$ARCHIVE"
```

Check the [synthetic cases](../bin/pantheon_ops/weekly_review_test.py) independently.

| Case | Expected result |
| --- | --- |
| Normal | Both readers get 21 Dec 2026 00:00 through 28 Dec 00:00 exclusive in Asia/Tomsk. One walk is a fact. Swimming remains a plan. |
| Large week | All 250 distinct records survive paging. Reordering, repeated parts and overlapping identical records add nothing to the count. |
| Lost or damaged data | Drop the first, middle or final part. Keep usable records and report gaps. Conflicting copies cannot establish a fact. |
| Source unavailable | Keep the other source and any valid parts already received. Only a complete, verified empty snapshot means zero. |
| Unconfirmed launch | Missing, mismatched, manual, stale or replayed evidence yields one short reason and zero calls to either reader. |

The [probe](../tests/weekly-review-runtime.mjs) verifies the archive SHA-256,
exercises the pinned terminal reply and `sessions_send` resolution functions
with synthetic inputs and checks the cron source. In 2026.12.20, 4,096 UTF-16
code units fit. At 4,097 clipping reserves space for `…` and avoids splitting
a surrogate pair. The single 250-record JSON reply shrinks from 18,391 to
4,096 units including the marker. A matching full fallback restores the JSON.
An absent or mismatched fallback leaves invalid JSON with `replyTruncated=true`.
Never give Zeus session access to recover a reply.

On a pin change, inspect the new chunks, function boundaries, reply budget,
fallback and cron fields before updating the probe. Stop on any mismatch.
Rerun both checks against the new pin before considering integration.

## Handover for a separately approved integration

### Trusted host

Privately compare the actual job with the independent approval below. Repeat
the boundary cases with synthetic data on the intended transport, including
any framing. Check that every page fits without fallback. Keep private IDs,
schedules and records out of fixtures. Leave the review inactive on any
mismatch or missing evidence.

1. Build `Approval(job_id, schedule, due)` independently of the incoming run.
   Match the enabled isolated Zeus job, canonical schedule including time zone
   and currently due, timezone-aware occurrence. Require positive scheduler
   evidence of automatic execution and native `trigger=cron`. Reject any
   `manualRun` value except boolean false or an absent field. Only then set
   `active.trigger='scheduled'`. Neither prompt text nor cron provenance
   alone establishes authority.
2. Match native `inputProvenance` (`kind=internal_system`, `sourceTool=cron`,
   `jobId`) to that job. Its `runId` must equal the active `runSessionId`,
   distinct from the execution UUID. Both `sourceSessionKey` and the active
   `runSessionKey` must equal `agent:zeus:cron:<jobId>:run:<runSessionId>`.
3. Call `review(approved, active, input_provenance, claim=…, activity=…, calendar=…)`
   with lazy readers. The host's `claim(job, due, run)` must atomically recheck
   eligibility and reserve the job occurrence once, even across different run
   IDs. Return `True` only on success. No prefetch. On denial the entire result
   is «Обзор пропущен: запуск по расписанию не подтверждён.»

### Activity and Hermes

Hermes (`main`) has no repository persona. At approved integration, reconcile
these instructions by hand with his private calendar procedure. Never use
`workspace-template/` for Hermes or copy templates over live workspaces.

- Read only the requested source and interval. Activity supplies observations.
  Hermes supplies read-only calendar plans to the host. Use one stable snapshot
  per source for the previous Monday 00:00 to Monday 00:00 in Asia/Tomsk,
  `[start,end)`, based on the due occurrence. Exhaust provider pagination
  before asserting full coverage.
- Supply a stable per-source occurrence ID, timestamp and text as `{id, at, text}`.
  For `at`, use `YYYY-MM-DDTHH:MM:SS` with optional fractional seconds
  (a dot or comma followed by one or more digits). Append `Z` or a signed
  offset in the form `±HH`, `±HH:MM` or `±HHMM`. Offsets with seconds are
  invalid. Use ASCII digits throughout.
- Call `pages(request, records, complete=…)` **before
  transport**. Send each JSON string separately to the host, strictly below
  4,096 UTF-16 units. Preserve `reply`, `replyTruncated` and `status`. Use
  `complete=False` for partial coverage. Surface reader failures. Never turn silence or
  an exception into a complete empty snapshot.
- Require matching run, source and interval, affirmative coverage, every
  part from 1 through the declared total and the declared unique record count.
  Count identical IDs once per source. Keep gaps visible for missing parts,
  conflicting data, oversize records, clipping or incomplete coverage.

Give Zeus only the resulting Russian review or denial. Keep facts first and
calendar plans separate even when activity is unavailable. The ordinary
`timeoutSeconds: 0` hand-off supplies no response channel for this review.
Never ask Hermes to message Zeus or read another agent's session. Zeus still
answers inter-session hand-offs with `REPLY_SKIP`.
