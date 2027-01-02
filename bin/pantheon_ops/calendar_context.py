"""Local owner calendar intent receipts. This module never executes a calendar call."""
import argparse
from dataclasses import dataclass
import datetime as dt
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
import time
import unicodedata
import uuid

if __package__:
    from . import calendar_schedule as schedules
    from .calendar_series import TIMESTAMP, ZONE
else:
    import calendar_schedule as schedules
    from calendar_series import TIMESTAMP, ZONE

TTL = schedules.TTL
UNKNOWN = schedules.UNKNOWN
KEY = schedules.KEY
ORDINARY = "json_extract(plan, '$.receiptRef') IS NULL"
WITH_QUESTIONS = 'operations LEFT JOIN questions USING (owner, calendar, request, item)'
RECEIPT_ACCOUNT = "coalesce(account, json_extract(plan, '$.telegramAccount'))"


def identifier(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise ValueError('invalid identifier')
    return value


def instant(value):
    if isinstance(value, dict):
        value = value['dateTime']
    # fromisoformat normalizes invalid offsets such as +06:60 to +07:00.
    if not TIMESTAMP.fullmatch(value):
        raise ValueError('invalid calendar timestamp')
    return dt.datetime.fromisoformat(value).astimezone(ZONE)


def original_start(event):
    """The provider's occurrence identity stays fixed when its interval moves."""
    if 'originalStartTime' in event:
        return instant(event['originalStartTime']).isoformat()
    return None


def interval(event):
    start, end = instant(event['start']), instant(event['end'])
    if end <= start:
        raise ValueError('empty interval')
    return {'start': start.isoformat(), 'end': end.isoformat()}


def change_window(window, item):
    minutes = item['minutes']
    if type(minutes) is not int or not minutes or abs(minutes) > 10080:
        raise ValueError('invalid duration')
    delta = dt.timedelta(minutes=minutes)
    start, end = instant(window['start']), instant(window['end'])
    match item['change']:
        case 'move':
            start, end = start + delta, end + delta
        case 'shorten' if minutes > 0:
            end -= delta
        case 'after' if minutes > 0:
            start, end = end, end + delta
        case _:
            raise ValueError('unsupported change')
    return interval({'start': start.isoformat(), 'end': end.isoformat()})


def normalized_name(value):
    return unicodedata.normalize('NFC', ' '.join(value.casefold().split()))


def project_key(value):
    return normalized_name(identifier(value))


def classification(value):
    choice = {key: identifier(value[key]).strip() for key in ('label', 'prefix', 'colorId')}
    prefix = choice['prefix']
    if not re.fullmatch(r'\[[^\[\]\r\n]+\]', prefix) or not prefix[1:-1].strip():
        raise ValueError('expected one category prefix')
    return choice


def event_choice(db, scope, plan):
    row = db.execute('''SELECT choice FROM event_categories WHERE owner=? AND calendar=?
                        AND event=? AND series=?''',
                     (*scope, plan['fields']['eventId'], plan.get('series') or '')).fetchone()
    return json.loads(row[0]) if row else None


def private_properties(event):
    properties = event.get('extendedProperties')
    private = properties.get('private') if isinstance(properties, dict) else None
    return private if isinstance(private, dict) else {}


def plan_marker(plan):
    if plan['operation'] == 'create':
        return plan['fields']['extendedProperties']['private']['pantheonRequest']
    return plan.get('private', {}).get('pantheonRequest')


def verified_identity(db, scope, plan):
    """Recover identity independently of whether the event has a category."""
    rows = db.execute(f"""SELECT plan FROM operations WHERE owner=? AND calendar=? AND status='verified' AND {ORDINARY}
                         AND json_extract(plan, '$.fields.eventId')=?
                         AND json_extract(plan, '$.series') IS ? ORDER BY rowid DESC""",
                      (*scope, plan['fields']['eventId'], plan.get('series')))
    known = {}
    for encoded, in rows:
        prior = json.loads(encoded)
        if prior['operation'] == 'delete':
            break
        # Older plans omitted the occurrence key. A move cannot replace an
        # earlier known occurrence or the marker from the original create.
        if prior.get('originalStartTime') is not None:
            known['originalStartTime'] = prior['originalStartTime']
        marker = plan_marker(prior)
        if marker is not None:
            known['pantheonRequest'] = marker
        if prior['operation'] == 'create':
            break
    return known


def bind_identity(db, scope, plan, *, confirming=False):
    """Fill gaps in pending plans, but never silently retarget a shown proposal."""
    if plan['operation'] == 'create':
        return True
    for known in (event_choice(db, scope, plan) or {}, verified_identity(db, scope, plan)):
        if 'originalStartTime' in known:
            occurrence = known['originalStartTime']
            if ('originalStartTime' in plan or confirming) and plan.get('originalStartTime') != occurrence:
                return False
            plan['originalStartTime'] = occurrence
        if 'pantheonRequest' in known:
            marker = plan_marker(plan)
            if (marker is not None or confirming) and marker != known['pantheonRequest']:
                return False
            plan.setdefault('private', {})['pantheonRequest'] = known['pantheonRequest']
    return True


def matches_marker(plan, event):
    expected = plan_marker(plan)
    private = private_properties(event)
    if plan['operation'] == 'delete' and 'pantheonRequest' not in private:
        return True  # Cancellation tombstones may omit private properties.
    return expected is None or private.get('pantheonRequest') == expected


def retain_update_identity(plan, event):
    """Keep evidence from a matching readback, even before the move verifies."""
    if plan['operation'] != 'update' or event.get('status') == 'cancelled':
        return
    if plan.get('series') and 'originalStartTime' not in plan and 'originalStartTime' in event:
        plan['originalStartTime'] = original_start(event)
    marker = private_properties(event).get('pantheonRequest')
    if plan_marker(plan) is None and isinstance(marker, str) and marker.strip():
        plan.setdefault('private', {})['pantheonRequest'] = marker


def foreign_account(account, stored):
    # Local reconciliation and older receipts may have no Telegram metadata.
    return account is not None and stored is not None and account != stored


def foreign_receipt(item, stored_account, plan):
    # Only the local operator can reconcile both kinds of receipt. Untagged
    # historical plans keep their existing keys and reconciliation rules.
    if item.get('photoReceipt'):
        return stored_account is not None
    if 'telegram' in item:
        return plan.get('photoReceipt') or foreign_account(item['telegram']['account'], stored_account)
    return False


def pending_change(db, scope, plan, item, *, granting, linked=False, vacated=None):
    """An uncertain provider write must be reconciled before another grant."""
    target = plan['fields'].get('eventId')
    # Delayed grants check the snapshot through external_evidence_error.
    # Immediate text writes have no snapshot to reconcile pending moves.
    immediate = (granting and not linked and 'telegram' in item and item['action'] == 'prepare'
                 and plan['operation'] != 'delete')
    if not target and not immediate:
        return None
    event = item.get('event')
    if schedules.protected(db, scope, target, plan.get('series'), plan_marker(plan)):
        return {'ask': 'scope'}
    blocked = None
    rows = db.execute(f"""SELECT plan, {RECEIPT_ACCOUNT}, group_id FROM {WITH_QUESTIONS}
                          LEFT JOIN calendar_links USING(owner,calendar,request,item)
                          WHERE owner=? AND calendar=? AND status='unknown' AND {ORDINARY}""", scope)
    for encoded, previous, group_id in rows:
        other = json.loads(encoded)
        if other['operation'] == 'update' and other['fields']['eventId'] != target:
            if vacated and overlap(vacated, other['fields']):
                return UNKNOWN
            if (immediate and previous == item['telegram']['account']
                    and any(overlap(plan['fields'], other[k]) for k in ('original', 'fields'))):
                blocked = UNKNOWN  # Keep searching for a more specific target lookup.
            continue
        if not target:
            continue
        if other['operation'] == 'create':
            # A lost create result may leave only its private marker to match.
            event_id = other['fields'].get('eventId', other.get('readbackId'))
            if other.get('series') != plan.get('series'):
                continue
            if event_id != target and not (event_id is None and event and matches_marker(other, event)):
                continue
        elif not same_occurrence(plan, other):
            continue
        elif not linked and group_id is None and (not granting or ('telegram' not in item and previous is None)):
            # Preserve the older rules for previews and legacy-only batches.
            if other.get('series') != plan.get('series'):
                continue
            bound_move = other['operation'] == 'update' and (
                plan_marker(other) is not None or other.get('originalStartTime') or verified_identity(db, scope, other))
            if not bound_move and not any(k in other for k in ('classification', 'readbackId', 'evidence')):
                continue
        if foreign_receipt(item, previous, other):
            return UNKNOWN
        return {'status': 'unknown', 'lookup': {'eventId': target}}
    return blocked


def without_categories(title, *prefixes):
    # A bracketed part of the title may be meaningful. Strip only known categories.
    prefixes = ('[work]', '[personal]', *prefixes)
    while title.startswith(prefixes):
        title = title.partition(']')[2].lstrip()
    return title


def create_titles(plan):
    """Compare aliases only on replay. A rendered title can exceed the input limit."""
    rendered = normalized_name(plan['fields']['summary'])
    prefixes = (normalized_name(plan['classification']['prefix']),) if 'classification' in plan else ()
    clean = without_categories(rendered, *prefixes)
    return {rendered, normalized_name(plan.get('sourceTitle', rendered)), clean or rendered}


def same_target(plan, other):
    fields, previous = plan['fields'], other['fields']
    if plan['operation'] == 'create' or other['operation'] == 'create':
        # Each prepare generates a new private marker. Compare the proposed
        # title and canonical interval, never the marker or conflict list.
        return (plan['operation'] == other['operation']
                and interval(fields) == interval(previous)
                and not create_titles(plan).isdisjoint(create_titles(other)))
    return same_occurrence(plan, other)


def same_occurrence(plan, other):
    # Once a create has an ID, later moves can also refer to its occurrence.
    return (plan['fields']['eventId'] == other['fields']['eventId']
            and compatible_occurrence(plan, other.get('series'), other.get('originalStartTime')))


def compatible_occurrence(plan, series, original):
    # A missing occurrence detail cannot establish that the target is distinct.
    return ((not series or not plan.get('series') or plan['series'] == series)
            and (not original or not plan.get('originalStartTime') or plan['originalStartTime'] == original))


def repeated_target(db, key, account, plan):
    """Changing the item cannot reopen a Telegram request, even after expiry."""
    rows = db.execute(f'''SELECT plan, {RECEIPT_ACCOUNT} FROM {WITH_QUESTIONS}
                          WHERE owner=? AND calendar=? AND request=? AND {ORDINARY}''', key[:3])
    for encoded, previous in rows:
        # Older immediate receipts have no account. Check them on Telegram
        # replay, but keep the historical item rules for legacy-only batches.
        if account is None and previous is None:
            continue
        if foreign_account(account, previous):
            continue
        if same_target(plan, json.loads(encoded)):
            return True
    return reserved_target(db, key, account, plan)


def reserved_target(db, key, account, plan):
    """A refused dependency can have an identity before it has an operation."""
    rows = db.execute('''SELECT account, target FROM calendar_intent_targets
                         WHERE owner=? AND calendar=? AND request=? AND item<>?''', key)
    return any(not foreign_account(account, previous) and same_target(plan, json.loads(encoded))
               for previous, encoded in rows)


def pending_question(db, key, account, plan, now):
    """A new message cannot replace a pending Reply with a direct write."""
    rows = db.execute(f'''SELECT plan FROM {WITH_QUESTIONS}
                         WHERE owner=? AND calendar=? AND request<>? AND {RECEIPT_ACCOUNT}=?
                           AND {ORDINARY} AND status IN ('confirm','staged') AND touched>? AND touched<=?''',
                      (*key[:3], account, now - TTL, now))
    return any(same_target(plan, json.loads(encoded)) for encoded, in rows)


def classify(db, scope, item, plan, saved=None):
    """Use project defaults only on creation. Moves follow the event's own choice."""
    fields = plan['fields']
    creating = plan['operation'] == 'create'
    source = fields if creating else item['event']
    if 'override' in item:
        choice = classification(item['override'])
    elif creating:
        if 'project' not in item:
            return plan
        row = db.execute('''SELECT choice FROM project_rules WHERE owner=? AND calendar=?
                            AND project=? ORDER BY sequence DESC LIMIT 1''',
                         (*scope, project_key(item['project']))).fetchone()
        if not row:
            return {'ask': 'category'}
        choice = json.loads(row[0])
    else:
        if not saved:
            return plan
        choice = classification(saved)

    title = source.get('summary', '').strip()
    if creating and 'project' in item and title.startswith('['):
        name, _, rest = title[1:].partition(']')
        if rest and name.strip() and project_key(name) == project_key(item['project']):
            title = rest.lstrip()
    prefixes = (saved['prefix'],) if saved else ()
    title = without_categories(title, choice['prefix'], *prefixes)
    if not title:
        return {'ask': 'target'}
    if creating:
        plan['sourceTitle'] = fields['summary'].strip()
    fields.update(summary=choice['prefix'] + ' ' + title, colorId=choice['colorId'])
    plan['classification'] = choice
    if item.get('requireLabel') is True:
        plan['requireLabel'] = True
    return plan


def prepare(db, scope, item):
    operation = item['operation']
    if item.get('ambiguous'):
        return {'ask': 'category'}
    if operation == 'create':
        fields = {**interval(item), 'summary': identifier(item['summary']),
                  'extendedProperties': {'private': {'pantheonRequest': uuid.uuid4().hex}}}
        plan = dict(operation=operation, fields=fields)
        if item.get('action') == 'stage' or item.get('ask'):
            plan['sourceOrder'] = verification_count(db, scope)
        return classify(db, scope, item, plan)
    if operation not in ('update', 'delete'):
        raise ValueError('unsupported operation')
    event = item.get('event')
    if not isinstance(event, dict) or not event.get('id') or event.get('status') == 'cancelled':
        return {'ask': 'target'}
    target = identifier(event['id'])
    series = event.get('recurringEventId')
    if series is not None:
        series = identifier(series)
    if (event.get('recurrence') or series == target or ('originalStartTime' in event and not series)
            or item.get('scope') != ('occurrence' if series else None)):
        return {'ask': 'scope'}
    fields = {'eventId': target}
    original = interval(event)
    plan = {'operation': operation, 'fields': fields, 'original': original, 'series': series}
    try:
        occurrence = original_start(event)
    except (KeyError, TypeError, ValueError, OverflowError):
        return {'ask': 'target'}
    if series:
        # A missing key belongs to older plans that never captured this field.
        plan['originalStartTime'] = occurrence
    if operation == 'update' and item.get('change') == 'after':
        raise ValueError('use followup then create')
    # Private properties are readback evidence, never part of the patch.
    private = private_properties(event)
    marker = private.get('pantheonRequest')
    if 'pantheonRequest' in private and (not isinstance(marker, str) or not marker.strip()):
        return {'ask': 'target'}
    if operation == 'update' and private:
        plan['private'] = private.copy()
    elif marker:
        plan['private'] = {'pantheonRequest': marker}
    if not bind_identity(db, scope, plan):
        return {'ask': 'target'}
    if operation == 'delete':
        return plan
    # Compare pre-write snapshots with the source, even when an override
    # changes the title and color expected on readback.
    plan['observed'] = {k: event[k] for k in ('summary', 'colorId')
                        if isinstance(event.get(k), str) and event[k].strip()}
    if event.get('etag'):
        plan['etag'] = event['etag']
    saved = event_choice(db, scope, plan)
    if item.get('action') == 'stage' or item.get('ask'):
        # A new proposal may start from an external edit. Only later
        # verifications can supersede the source observed for this proposal.
        plan['sourceOrder'] = verification_count(db, scope)
        plan['originalChoice'] = saved
    fields.update(change_window(original, item) if 'change' in item else interval(item))
    return classify(db, scope, item, plan, saved)


def ready(plan):
    result = {'status': 'ready', 'fields': plan['fields']}
    if 'classification' in plan:
        result['label'] = plan['classification']['label']
    return result


def matches_schedule(item, plan, replaced=None):
    """A trusted shorthand authorizes only the named interval in Tomsk time."""
    if 'scheduleHint' not in item:
        return True
    hint = item['scheduleHint']
    if (not isinstance(hint, dict) or not item.get('telegram') or 'override' in item
            or 'dependsOn' in item or plan['operation'] == 'delete'):
        return False
    fields = plan['fields']
    start, end = instant(fields['start']), instant(fields['end'])
    if start.date() != end.date() or end.time().isoformat() != f"{hint.get('end')}:00":
        return False
    title = project_key(hint['title'])

    def named(candidate):
        if candidate['operation'] == 'create':
            return project_key(candidate.get('sourceTitle', candidate['fields']['summary'])) == title
        source = candidate.get('observed', {}).get('summary') or candidate['fields'].get('summary')
        prefixes = (candidate['classification']['prefix'],) if 'classification' in candidate else ()
        clean = without_categories(source, *prefixes) if source else None
        return clean and project_key(clean) == title

    if not named(plan):
        return False
    if hint.get('correction') is True:
        return (replaced is not None and named(replaced.plan)
                and fields['start'] == replaced.fields['start']
                and plan.get('classification') == replaced.plan.get('classification'))
    if replaced is not None:
        return False
    if 'start' in hint:
        return plan['operation'] == 'create' and start.time().isoformat() == f"{hint['start']}:00"
    return plan['operation'] == 'update' and fields['start'] == plan['original']['start']


def matches_identity(plan, event):
    """A title or times alone never identify a recovered calendar write."""
    fields = plan['fields']
    if not isinstance(event, dict) or not event.get('id') or event.get('recurrence'):
        return False
    expected_id = fields.get('eventId', plan.get('readbackId'))
    if expected_id is not None and event['id'] != expected_id:
        return False
    if event.get('recurringEventId') != plan.get('series'):
        return False
    try:
        occurrence = original_start(event)
        if (not plan.get('series') or 'originalStartTime' in plan) and occurrence != plan.get('originalStartTime'):
            return False
    except (KeyError, TypeError, ValueError, OverflowError):
        return False
    if plan['operation'] == 'create' and event.get('status') == 'cancelled':
        return False
    return matches_marker(plan, event)


def matches_result(plan, event):
    fields = plan['fields']
    if plan['operation'] == 'delete':
        return event.get('status') == 'cancelled'
    if plan['operation'] == 'create' and 'classification' not in plan:
        if event.get('summary') != fields['summary']:
            return False
    try:
        return event.get('status') != 'cancelled' and interval(event).items() <= fields.items()
    except (KeyError, TypeError, ValueError, OverflowError):
        return False


def partial_evidence(plan, event):
    """Identity and time matched. Check all remaining fields on one readback."""
    expected = plan['fields'] if 'classification' in plan else plan.get('observed', {})
    evidence = {'time': 'verified'}
    if 'private' in plan and not plan['private'].items() <= private_properties(event).items():
        evidence['privateProperties'] = 'unknown'
    for name, key in [('summary', 'summary'), ('color', 'colorId')]:
        if key in expected:
            evidence[name] = 'verified' if event.get(key) == expected[key] else 'unknown'
    return evidence if 'unknown' in evidence.values() else {}


def verification_count(db, scope):
    # Verified receipts are permanent. Their order can differ from staging
    # order, and several writes can settle in the same second.
    return db.execute(f"""SELECT count(*) FROM operations
                          WHERE owner=? AND calendar=? AND status='verified' AND {ORDINARY}""", scope).fetchone()[0]


def latest_verified(db, scope, plan):
    rows = db.execute(f"""SELECT plan FROM operations WHERE owner=? AND calendar=? AND status='verified' AND {ORDINARY}
                         AND json_extract(plan, '$.fields.eventId')=?
                         ORDER BY json_extract(plan, '$.verifiedOrder') DESC, rowid DESC""",
                      (*scope, plan['fields']['eventId']))
    for encoded, in rows:
        latest = json.loads(encoded)
        if same_occurrence(plan, latest):
            return latest
    return None


def observation_order(plan):
    return plan.get('verifiedOrder', plan.get('sourceOrder', -1))


def matches_latest(db, scope, plan, event):
    # A delayed read may still match the old proposal perfectly. Require
    # agreement with any newer verified write to this same occurrence.
    latest = latest_verified(db, scope, plan)
    if not latest or latest.get('verifiedOrder', 0) <= observation_order(plan):
        return True
    return matches_verified(latest, event)


def matches_verified(latest, event):
    return (matches_identity(latest, event) and matches_result(latest, event)
            and not partial_evidence(latest, event)
            and ('verifiedEtag' not in latest or event.get('etag') == latest['verifiedEtag'])
            and ('verifiedEvidence' not in latest or evidence_for_target(event) == latest['verifiedEvidence']))


def record_event(db, scope, plan, event):
    event_id = event['id']
    plan['fields']['eventId'] = event_id
    plan['verifiedOrder'] = verification_count(db, scope) + 1
    if event.get('etag') and 'verifiedEvidence' not in plan:
        plan['verifiedEtag'] = event['etag']
    plan.pop('readbackId', None)
    plan.pop('evidence', None)
    identity = (*scope, event_id, plan.get('series') or '')
    if 'classification' in plan:
        choice = plan['classification'].copy()
        if 'originalStartTime' in plan:
            choice['originalStartTime'] = plan['originalStartTime']
        marker = private_properties(event).get('pantheonRequest')
        if isinstance(marker, str) and marker.strip():
            choice['pantheonRequest'] = marker
        db.execute('INSERT OR REPLACE INTO event_categories VALUES (?,?,?,?,?)',
                   (*identity, json.dumps(choice)))
    elif plan['operation'] == 'delete':
        db.execute('DELETE FROM event_categories WHERE owner=? AND calendar=? AND event=? AND series=?',
                   identity)


def receipt(status, plan):
    answer = {'status': status}
    if status == 'verified' and 'classification' in plan:
        answer['label'] = plan['classification']['label']
        if plan.get('requireLabel'):
            answer.update(time='verified', summary='verified', color='verified', labelStatus='verified')
    if status == 'unknown':
        fields = plan['fields']
        answer.update(plan.get('evidence', {}))
        if 'labelStatus' in answer:
            answer['label'] = plan['classification']['label']
            answer['lookup'] = {'eventId': plan['readbackId']}
        else:
            answer['lookup'] = ({'eventId': fields['eventId']} if 'eventId' in fields else
                                fields['extendedProperties']['private'])
    return answer


def resolve(db, key, item, now, status, plan):
    event = item.get('event')
    if isinstance(event, dict) and schedules.protected(
            db, key[:2], event.get('id'), event.get('recurringEventId'),
            private_properties(event).get('pantheonRequest')):
        # A parent can become known after an ordinary occurrence write was
        # granted. Reconcile only the identity frozen at that grant.
        if not (plan.get('originalStartTime') and matches_identity(plan, event)
                and schedules.valid_event(event, key[1])
                and schedules.matches_parent(db, key[:2], plan['series'], private_properties(event))):
            return UNKNOWN
    # A newer matching readback replaces the token under the same lock as its evidence.
    # A late verifier must neither overwrite that readback nor repeat its own stale checks.
    pending_token = plan.pop('readbackToken', None)
    if 'verifiedLabel' in item:
        if status != 'unknown' or not pending_token or pending_token != item.get('readbackToken'):
            plan.pop('evidence', None)
            return receipt('unknown', plan)
        if item['verifiedLabel'] != plan['classification']['label']:
            return receipt('unknown', plan)
    if (status == 'unknown' and item.get('rejected') is True and not event
            and not item.get('error') and 'evidence' not in plan and 'readbackId' not in plan):
        status = 'failed'
    elif (item.get('error') or item.get('rejected')
          or (status == 'unknown' and not bind_identity(db, key[:2], plan))
          or not matches_identity(plan, event)):
        # Do not attribute a previous readback's evidence to a different event.
        if event:
            plan.pop('evidence', None)
        return receipt('unknown', plan)
    elif not matches_result(plan, event):
        plan.pop('evidence', None)
        if status != 'unknown':
            return receipt('unknown', plan)
        if plan['operation'] == 'create':
            # The marker identifies this event even when its times cannot be verified.
            plan['readbackId'] = identifier(event['id'])
        else:
            retain_update_identity(plan, event)
    else:
        event_id = identifier(event['id'])
        evidence = {} if plan['operation'] == 'delete' else partial_evidence(plan, event)
        if status == 'verified':
            # Recheck the event going to the independent label verifier.
            # A later lookup must never reinstate an older event choice.
            return receipt('unknown' if evidence else 'verified', dict(plan, evidence=evidence))
        retain_update_identity(plan, event)
        if 'classification' in plan and item.get('requireLabel') is True:
            plan['requireLabel'] = True
        if not evidence and plan.get('requireLabel') and 'verifiedLabel' not in item:
            # Persist the readback before the runtime checks the operator's mapping.
            evidence = dict(time='verified', summary='verified', color='verified', labelStatus='unknown')
            if 'readbackToken' in item:
                plan['readbackToken'] = identifier(item['readbackToken'])
        if evidence:
            plan.update(evidence=evidence, readbackId=event_id)
        else:
            if plan.get('telegramAccount') and db.execute(f'SELECT 1 FROM calendar_links WHERE {KEY}', key).fetchone():
                snapshot = evidence_for_target(event)
                if snapshot is None:
                    return receipt('unknown', plan)
                plan['verifiedEvidence'] = snapshot
                plan.pop('pendingEvidence', None)
            record_event(db, key[:2], plan, event)
            status = 'verified'
    db.execute(f'UPDATE operations SET status=?, plan=?, touched=? WHERE {KEY}',
               (status, json.dumps(plan), now, *key))
    return receipt(status, plan)


def intent_target(db, scope, item):
    """Capture only the target. No permission, provider marker or readback."""
    if item['operation'] == 'create':
        fields = dict(interval(item), summary=identifier(item['summary']))
        plan = dict(operation='create', fields=fields)
        # Keep the source title even if the category still needs clarification.
        classify(db, scope, item, plan)
        return plan
    event = item['event']
    return dict(operation='update', fields=dict(eventId=identifier(event['id'])),
                series=event.get('recurringEventId'), originalStartTime=original_start(event))


def reserve_intent(db, key, relation, target, item):
    """Keep a refused change bound to its original target across retries."""
    # Refusals may be chained. Use the actual receipt at the end of the
    # chain to check origin before reserving another key.
    cursor = target
    seen = set()
    while cursor not in seen:
        seen.add(cursor)
        row = db.execute(f'''SELECT plan, {RECEIPT_ACCOUNT} FROM {WITH_QUESTIONS}
                             WHERE {KEY} AND {ORDINARY}''', cursor).fetchone()
        if row:
            plan, account = json.loads(row[0]), row[1]
            if relation == 'dependsOn':
                if foreign_receipt(item, account, plan) or (cursor == target and plan['operation'] != 'update'):
                    return
            elif plan.get('photoReceipt') or account != item.get('telegram', {}).get('account'):
                return
            break
        prior = db.execute(f'SELECT target_request, target_item FROM calendar_intents WHERE {KEY}', cursor).fetchone()
        if not prior:
            return
        cursor = (*key[:2], *prior)
    else:
        return
    db.execute('INSERT OR IGNORE INTO calendar_intents VALUES (?,?,?,?,?,?,?)',
               (*key, relation, *target[2:]))
    try:
        identity = intent_target(db, key[:2], item)
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return  # Keep the link even when there is no usable target evidence.
    account = item.get('telegram', {}).get('account')
    # A renamed retry must never reserve the target against its original key.
    if not reserved_target(db, key, account, identity):
        db.execute('INSERT OR IGNORE INTO calendar_intent_targets VALUES (?,?,?,?,?,?)',
                   (*key, account, json.dumps(identity)))


def dependency_error(db, key, item, *, reserve=False):
    """Check the vacated slot under the same write lock as the new receipt."""
    if item['operation'] != 'create':
        return 'invalid_dependency'
    try:
        dependency = (*key[:-1], identifier(item['dependsOn']))
    except ValueError:
        return 'invalid_dependency'
    if reserve:
        reserve_intent(db, key, 'dependsOn', dependency, item)
    verified = db.execute(f"""SELECT plan, {RECEIPT_ACCOUNT} FROM {WITH_QUESTIONS}
                             WHERE {KEY} AND {ORDINARY} AND status='verified'""",
                          dependency).fetchone()
    if not verified or db.execute(f'SELECT 1 FROM calendar_links WHERE {KEY}', dependency).fetchone():
        return 'unverified_dependency'
    plan = json.loads(verified[0])
    if foreign_receipt(item, verified[1], plan):
        return 'unverified_dependency'
    if plan['operation'] != 'update' or plan['original'] != interval(item):
        return 'slot_not_freed'
    original, moved = plan['original'], plan['fields']
    if (instant(moved['start']) < instant(original['end'])
            and instant(original['start']) < instant(moved['end'])):
        return 'slot_not_freed'
    # A separate request can move the same occurrence back, without ever
    # linking to this receipt. Check the latest readback and any pending write.
    if pending_change(db, key[:2], plan, item, granting=True, linked=True, vacated=original):
        return 'unverified_dependency'
    latest = latest_verified(db, key[:2], plan)
    if latest and latest['operation'] != 'delete' and overlap(original, latest['fields']):
        return 'slot_not_freed'
    return None


def proposal_dependencies(db, key, plan):
    if plan['operation'] != 'create':
        return
    if 'dependsOn' in plan:
        if plan['dependsOn']:
            yield plan['dependsOn']
        return
    # Older proposals omitted dependsOn. Only a verified move in the same
    # request freeing this exact slot could have authorized the create.
    rows = db.execute(f"""SELECT item, plan FROM operations WHERE owner=? AND calendar=? AND request=?
                          AND {ORDINARY} AND status='verified' AND json_extract(plan, '$.operation')='update'""", key[:3])
    slot = interval(plan['fields'])
    for part, encoded in rows:
        move = json.loads(encoded)
        if move['original'] == slot and not overlap(slot, move['fields']):
            yield part


@dataclass
class Member:
    key: tuple
    status: str
    plan: dict
    touched: int

    @property
    def ref(self):
        return dict(request=self.key[2], item=self.key[3])

    @property
    def fields(self):
        return self.plan['fields']

    @property
    def title(self):
        return (self.fields.get('summary') or self.plan.get('observed', {}).get('summary')
                or self.plan.get('title') or 'Событие')

    def identifies(self, event):
        target = (self.fields.get('eventId') or self.plan.get('readbackId')
                  or self.plan.get('pendingEvidence', {}).get('id'))
        if target and target == event.get('id'):
            return True
        return (self.status == 'unknown' and self.plan['operation'] == 'create'
                and private_properties(event).get('pantheonRequest') == plan_marker(self.plan))

    def observe(self, db, event):
        """Check evidence for consent without treating an observation as readback."""
        if self.status == 'verified':
            return matches_verified(self.plan, event)
        source = self.plan.get('sourceEvidence')
        if self.status != 'unknown':
            return matches_identity(self.plan, event) and (source is None or evidence_for_target(event) == source)
        # While an update is in flight a read can show either the original
        # event or the requested result. Neither one releases a dependent.
        observed = evidence_for_target(event)
        if source and observed == source:
            return True
        if not observed or not matches_verified(self.plan, event):
            return False
        if source:
            # The provider assigns the new ETag. Other evidence is frozen.
            patch = {k: v for k, v in self.fields.items() if k != 'eventId'}
            if {**source, **patch, 'etag': None} != {**observed, 'etag': None}:
                return False
        if 'pendingEvidence' not in self.plan:
            # Pin the first result for subsequent reads, including a delayed
            # settlement. Do not change the lookup, receipt status or expiry.
            self.plan['pendingEvidence'] = observed
            db.execute(f'UPDATE operations SET plan=? WHERE {KEY}', (json.dumps(self.plan), *self.key))
        return observed == self.plan['pendingEvidence']


@dataclass
class Group:
    members: list
    revision: int = 0
    conflicts: str = '[]'
    approved: bool = False
    id: int | None = None
    single_conflicts: list | None = None
    dependent_single: bool = False

    def expired(self, now):
        return any(not 0 <= now - m.touched < TTL for m in self.members)

    def save(self, db, *, progress=False):
        self.revision += 1
        data = self.revision, self.conflicts, self.approved
        if self.id is None:
            self.id = db.execute('INSERT INTO calendar_groups VALUES (NULL,?,?,?)', data).lastrowid
        else:
            db.execute('UPDATE calendar_groups SET revision=?, conflicts=?, approved=? WHERE id=?',
                       (*data, self.id))
            # Only issuance and readback advance an existing Reply. Any edit or
            # stale evidence leaves the displayed revision permanently behind.
            if progress:
                db.execute('''UPDATE calendar_group_questions SET progress=?
                              WHERE group_id=? AND progress=?''', (self.revision, self.id, self.revision - 1))

    def stale_target(self, db, now):
        # Only called after checking the supplied revision. A late reply must
        # never revoke consent for a newer plan.
        if self.id is None:
            # A single proposal is only staged in memory until promotion.
            if self.members:
                db.execute(f"UPDATE operations SET status='stale' WHERE {KEY} AND status='confirm'",
                           self.members[0].key)
            return {'status': 'stale'}
        pending = next((m for m in self.members if m.status == 'staged'), None)
        if pending:
            in_flight = any(m.status == 'unknown' for m in self.members)
            if self.approved and (in_flight or not self.pending_conflicts(self.conflicts)):
                # The original consent may have been requested by a now
                # verified member. Reconfirm this interrupted plan once.
                pending.plan['ask'] = True
                db.execute(f'UPDATE operations SET plan=? WHERE {KEY}', (json.dumps(pending.plan), *pending.key))
            self.approved = False
            # Keep the bound Reply usable for lookup and settlement only.
            # Once the outstanding write settles its progress stops here.
            self.save(db, progress=in_flight)
        return self.response(now, 'stale')

    def pending_conflicts(self, encoded):
        pending = [m.ref for m in self.members if m.status in ('staged', 'unknown')]
        return [pair for pair in json.loads(encoded) if pair[0] in pending or pair[1] in pending]

    def has_question(self, db):
        if self.approved:
            return True
        # After revocation, progress can still point to an outstanding write
        # for lookup and reconciliation. It carries no remaining consent.
        if any(m.status == 'unknown' for m in self.members):
            return False
        return db.execute('SELECT 1 FROM calendar_group_questions WHERE group_id=? AND progress=?',
                          (self.id, self.revision)).fetchone()

    def observe_retry(self, db, member, item, now):
        # A retry can revoke permission for remaining writes, never settle
        # an issued write or undo a verified receipt.
        pending = [m for m in self.members if m.status == 'staged']
        if (not pending or not member.plan.get('telegramAccount') or self.expired(now) or not self.has_question(db)
                or ('revision' in item and (type(item['revision']) is not int or item['revision'] != self.revision))):
            return
        event = item.get('event')
        if isinstance(event, dict) and any(m.identifies(event) and not m.observe(db, event) for m in self.members):
            return self.stale_target(db, now)
        if item['action'] == 'prepare' and self.retry_conflicts_changed(db, member, pending, item):
            return self.stale_target(db, now)

    def retry_conflicts_changed(self, db, member, pending, item):
        # Only the retried proposal has a complete list. For other members,
        # check supplied observations without inferring anything from omissions.
        if member.status == 'staged':
            if (item.get('ask') or 'conflicts' in item) and (item.get('error') or item.get('rejected')):
                return True
            if member.plan['operation'] == 'update' and (item.get('ask') or 'event' in item):
                if not isinstance(item.get('event'), dict) or not member.identifies(item['event']):
                    return True
        if 'conflicts' not in item:
            return member.status == 'staged' and item.get('ask')
        conflicts = item['conflicts']
        if not isinstance(conflicts, list):
            return True
        expected = {other[0]: other[1] for ref, other, _ in json.loads(self.conflicts)
                    if isinstance(other, list) and any(m.ref == ref for m in pending)}
        # A conflict still affecting pending work must also appear in a
        # complete read of any issued member whose final interval it overlaps.
        required = {key for key, snapshot in expected.items() if overlap(member.fields, snapshot)}
        seen = set()
        for event in conflicts:
            if not isinstance(event, dict) or not isinstance(event.get('id'), str) or event['id'] in seen:
                return True
            seen.add(event['id'])
            target = next((m for m in self.members if m.identifies(event)), None)
            if target:
                if not target.observe(db, event):
                    return True
            elif event['id'] in expected:
                if evidence_for_target(event) != expected[event['id']]:
                    return True
            elif event.get('status') != 'cancelled':
                observed = evidence_for_target(event)
                if observed is None or any(overlap(m.fields, observed) for m in pending):
                    return True
        return not required <= seen

    def checked_snapshot(self, db, item, now, *, promoting=False):
        """Check consent even when this observation cannot itself grant a write."""
        current = snapshot_conflicts(db, self.members, item, approved=self.approved)
        if current is None:
            return None
        if self.single_conflicts is not None:
            # Only external conflicts, sorted by ID. Successful promotion can
            # still ask about the new grid after retiring the old question.
            if [other[1] for _, other, _ in json.loads(current)] != self.single_conflicts:
                if not promoting:
                    return None
                self.stale_target(db, now)
            return current
        if self.pending_conflicts(current) != self.pending_conflicts(self.conflicts) and self.has_question(db):
            return None
        return current

    def response(self, now, status=None):
        conflicts = self.pending_conflicts(self.conflicts)
        windows = [window for _, _, window in conflicts]
        pending = [m for m in self.members if m.status == 'staged']
        unknown = next((m for m in self.members if m.status == 'unknown'), None)
        if unknown:
            state = 'unknown'
        elif any(m.status == 'failed' for m in self.members):
            state = 'failed'
        elif not pending:
            state = 'verified'
        elif self.expired(now):
            state = 'expired'
        elif not self.approved and (windows or any(m.plan.get('ask') for m in pending)):
            state = 'confirm'
        else:
            state = 'staged'
        labels = {'staged': 'В плане', 'unknown': 'Не проверено', 'failed': 'Отклонено',
                  'verified': 'Проверено'}
        entries = []
        for m in self.members:
            if m.status == 'failed' and 'previousVerifiedTitle' in m.plan:
                entries.append(('Проверено', m.plan['previousVerifiedTitle'], m.plan['original']))
            entries.append((labels[m.status], m.title, m.fields))
        days = {instant(window[k]).date() for _, _, window in entries for k in ('start', 'end')}
        display = times if len(days) > 1 else group_times
        parts = []
        if len(days) == 1 and any(m.plan.get('telegramAccount') for m in self.members):
            parts.append(next(iter(days)).strftime('%d.%m.%Y'))
        parts.extend(f'{label} — {title} {display(window)}' for label, title, window in entries)
        if state == 'confirm':
            for _, other, window in conflicts:
                name = other[1].get('summary') if isinstance(other, list) else None
                label = f'Пересечение с «{name}»' if name else 'Пересечение'
                parts.append(f'{label} {display(window)}')
            parts.append('Подтвердить?')
        elif state == 'expired':
            parts.append('Срок подтверждения истёк')
        result = dict(status=status or state, summary='. '.join(parts),
                      revision=self.revision, conflicts=windows)
        if unknown:
            result['write'] = unknown.ref
            if status != 'ready':
                result['lookup'] = receipt('unknown', unknown.plan)['lookup']
        return result


def group_times(window):
    start, end = instant(window['start']), instant(window['end'])
    fmt = '%H:%M:%S' if start.second or end.second else '%H:%M'
    if start.date() != end.date():
        fmt = '%d.%m ' + fmt
    return f'{start:{fmt}}–{end:{fmt}}'


def overlap(a, b):
    start, end = max(a['start'], b['start']), min(a['end'], b['end'])
    if start < end:
        return dict(start=start, end=end)


def current_target(db, member, event, window):
    """A fresh snapshot must still identify the event and the choice we planned for."""
    plan, scope = member.plan, member.key[:2]
    if not member.observe(db, event):
        return False
    if member.status == 'unknown':
        return True  # Its own pending write cannot be a competing change.
    if not matches_latest(db, scope, plan, event):
        return False
    if member.status == 'verified':
        if plan.get('telegramAccount') and 'verifiedEvidence' not in plan:
            # A pre-existing single has no group snapshot. Promotion persists
            # this first observation alongside its original verified receipt.
            plan['verifiedEvidence'] = event_evidence(event)
        saved = event_choice(db, scope, plan)
        return (not pending_change(db, scope, plan, {'event': event}, granting=True, linked=True)
                and bind_identity(db, scope, plan, confirming=True)
                and (classification(saved) if saved else None) == plan.get('classification'))
    if (pending_change(db, scope, plan, {'event': event}, granting=True, linked=True)
            or event_choice(db, scope, plan) != plan.get('originalChoice')
            or not bind_identity(db, scope, plan, confirming=True)):
        return False
    return (window == plan['original']
            and (not plan.get('etag') or event.get('etag') == plan['etag'])
            and plan.get('observed', {}).items() <= event.items()
            and plan.get('private', {}).items() <= private_properties(event).items()
            and plan_marker(plan) == private_properties(event).get('pantheonRequest'))


def external_evidence_error(db, members, busy):
    """A delayed snapshot must account for later moves into or out of a pending interval."""
    pending = [m for m in members if m.status == 'staged']
    if not pending:
        return None
    oldest = min(observation_order(m.plan) for m in pending)
    rows = db.execute(f"""SELECT status, plan FROM operations WHERE owner=? AND calendar=? AND {ORDINARY}
                         AND (status='unknown' OR (status='verified'
                              AND coalesce(json_extract(plan, '$.verifiedOrder'), 0)>?))
                         ORDER BY json_extract(plan, '$.verifiedOrder') DESC, rowid DESC""",
                      (*pending[0].key[:2], oldest))
    targets = {m.fields.get('eventId', m.plan.get('readbackId')) for m in members}
    seen = {}
    for status, encoded in rows:
        plan = json.loads(encoded)
        target = plan['fields'].get('eventId', plan.get('readbackId'))
        # A pending create without a provider ID is not a known external
        # occurrence. Group targets were already checked by current_target.
        if not target or target in targets:
            continue
        if status == 'verified':
            # Only the last result for an occurrence describes its current slot.
            previous = seen.setdefault(target, [])
            if any(same_occurrence(plan, newer) for newer in previous):
                continue
            previous.append(plan)
        event, observed = busy.get(target, (None, None))
        result = plan['fields'] if plan['operation'] != 'delete' else None
        # Until readback either interval can be occupied, even when neither
        # appears in the supplied calendar evidence.
        original = plan.get('original') if status == 'unknown' else None
        if not any((status == 'unknown' or plan.get('verifiedOrder', 0) > observation_order(m.plan))
                   and any(window and overlap(m.fields, window) for window in (observed, result, original))
                   for m in pending):
            continue
        if event and not compatible_occurrence(plan, event.get('recurringEventId'), original_start(event)):
            continue
        if status == 'unknown':
            return 'unknown'
        if not matches_verified(plan, event):
            return 'stale'
    return None


def snapshot_conflicts(db, members, item, *, approved=False):
    try:
        supplied = item.get('event') if item.get('operation') == 'update' else None
        return compare_snapshot(db, members, item.get('events'), supplied, approved)
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        # An unreadable snapshot must revoke consent in this transaction.
        return None


def compare_snapshot(db, members, events, supplied, approved):
    """Bind consent to the exact overlapping pairs, even for equal overlap windows."""
    if not isinstance(events, list):
        return None
    busy = {}
    seen = set()
    for event in events:
        key = identifier(event['id'])
        if key in seen:
            return None
        seen.add(key)
        if event.get('status') != 'cancelled':
            busy[key] = event, interval(event)

    final = []
    for m in members:
        target = m.fields.get('eventId')
        checking = approved and m.plan.get('telegramAccount')
        if m.status == 'unknown' and m.plan['operation'] == 'create':
            # A create may appear in the snapshot before its readback. Count
            # it once, without changing its lookup or settling the receipt.
            matches = [event for event in events if m.identifies(event)
                       and (checking or event.get('status') != 'cancelled')]
            if checking and (len(matches) > 1 or (not matches and 'pendingEvidence' in m.plan)):
                return None
            if len(matches) == 1 and (checking or matches_identity(m.plan, matches[0])):
                target = matches[0]['id']
        if target:
            current, window = busy.pop(target, (None, None))
            # An issued write may have taken effect. Readback gates all further writes.
            if m.status != 'unknown' or checking:
                if not current_target(db, m, current, window):
                    return None
                # The update's own read may contradict an older list read.
                # Check both before a replay or category question can return.
                if supplied and m.identifies(supplied) and (supplied.get('status') == 'cancelled'
                        or not current_target(db, m, supplied, interval(supplied))):
                    return None
            if supplied and supplied.get('id') == target:
                supplied = None  # This is a member, not an external conflict.
        final.append((m.ref, interval(m.fields)))

    if external_evidence_error(db, members, busy):
        return None
    conflicts = []
    telegram = any(m.plan.get('telegramAccount') for m in members)
    if supplied:
        # Either read can introduce or remove an overlap. Compare only the
        # evidence that still matters to a pending member's consent.
        def relevant(event):
            if event and event.get('status') != 'cancelled':
                window = interval(event)
                if any(m.status in ('staged', 'unknown') and overlap(m.fields, window) for m in members):
                    return event_evidence(event) if telegram else window
            return None

        listed, _ = busy.get(supplied.get('id'), (None, None))
        if relevant(supplied) != relevant(listed):
            return None
    external = [([key, event_evidence(event) if telegram else window], window)
                for key, (event, window) in sorted(busy.items())
                if any(overlap(window, proposed) for _, proposed in final)]
    for i, (ref, a) in enumerate(final):
        for other, b in final[i + 1:] + external:
            if window := overlap(a, b):
                conflicts.append((ref, other, window))
    return json.dumps(conflicts)


def find_group(db, key, *, inspect=False, observing=False):
    link = db.execute(f'SELECT group_id, position FROM calendar_links WHERE {KEY}', key).fetchone()
    if link and link[1] is None and not inspect:
        return None, None
    if link and link[1] is not None:
        group_id, position = link
        revision, conflicts, approved = db.execute(
            'SELECT revision, conflicts, approved FROM calendar_groups WHERE id=?', (group_id,)).fetchone()
        rows = db.execute(f"""SELECT request, item, status, plan, touched FROM operations
                             JOIN calendar_links USING(owner,calendar,request,item)
                             WHERE owner=? AND calendar=? AND group_id=? AND position IS NOT NULL AND {ORDINARY}
                             ORDER BY position""", (*key[:2], group_id))
        members = [Member((*key[:2], req, part), state, json.loads(plan), touched)
                   for req, part, state, plan, touched in rows]
        return Group(members, revision, conflicts, approved, group_id), position

    # An immediate single can already be in flight when the next turn arrives.
    row = db.execute(f'''SELECT status, plan, touched, {RECEIPT_ACCOUNT}, evidence, revision
                         FROM {WITH_QUESTIONS} WHERE {KEY} AND {ORDINARY}''', key).fetchone()
    if not row or row[0] not in ('verified', 'unknown', 'failed', 'confirm'):
        return None, None
    status, encoded, touched, account, snapshot, revision = row
    plan = json.loads(encoded)
    if plan['operation'] == 'delete' or plan.get('photoReceipt'):
        return None, None
    if account:
        plan['telegramAccount'] = account
    single_conflicts = None
    dependent = False
    if status == 'confirm':
        dependent = any(proposal_dependencies(db, key, plan))
        if (dependent and not (observing and snapshot)) or (snapshot and revision != plan.get('revision', 0)):
            return None, None
        if snapshot:
            shown = json.loads(snapshot)
            single_conflicts = shown['conflicts']
            if plan['operation'] == 'update':
                plan['sourceEvidence'] = shown['event']
        status, plan['ask'] = 'staged', True
    return Group([Member(key, status, plan, touched)], plan.get('revision', 0),
                 single_conflicts=single_conflicts, dependent_single=dependent), 0


def linked_request(db, key, item, now, existing):
    action = item['action']
    account = item.get('telegram', {}).get('account')
    if action == 'stage' and existing:
        if existing[3] != account or json.loads(existing[1]).get('photoReceipt'):
            return {'ask': 'target'}
        group, pos = find_group(db, key, observing=True)
        # A replay cannot replace the receipt or issue a write. It can still
        # bring fresh evidence for the current plan, including its first stage.
        if (group and 'events' in item and not group.expired(now)
                and not any(m.status == 'failed' for m in group.members)
                and any(m.status == 'staged' for m in group.members)):
            if 'revision' in item:
                current = type(item['revision']) is int and item['revision'] == group.revision
            else:
                # The original Telegram stage has no revision or link, even
                # after subsequent turns have joined its group.
                current = ((account is not None or len(group.members) == 1)
                           and 'related' not in item and 'replaces' not in item)
            plan = group.members[pos].plan
            same_hint = plan.get('scheduleHint') == item.get('scheduleHint')
            if current and group.single_conflicts is not None and 'scheduleHint' not in plan:
                # Older single questions saved only the proposed title and times.
                same_hint = matches_schedule(item, plan)
            if current and same_hint and group.checked_snapshot(db, item, now) is None:
                return group.stale_target(db, now)
        return group.response(now) if group and not group.dependent_single else {'status': existing[0]}
    if ('related' in item and 'replaces' in item) or 'dependsOn' in item:
        return UNKNOWN
    replacing = 'replaces' in item
    if action == 'stage' and 'related' not in item and not replacing:
        if 'revision' in item:
            return UNKNOWN
        group, member = Group([]), None
    else:
        ref = item.get('replaces' if replacing else 'related')
        if not isinstance(ref, dict) or set(ref) != {'request', 'item'} or replacing and action != 'stage':
            return UNKNOWN
        target = (*key[:2], identifier(ref['request']), identifier(ref['item']))
        group, pos = find_group(db, target, inspect=action == 'inspect', observing=action == 'stage')
        if group and (account or action not in ('inspect', 'settle')) and any(
                m.plan.get('telegramAccount') != account for m in group.members):
            return {'ask': 'target'}
        if (action == 'stage' and item.get('operation') in ('create', 'update')
                and type(item.get('revision')) is int and item['revision'] >= 0):
            reserve_intent(db, key, 'replaces' if replacing else 'related', target, item)
        if not group:
            return UNKNOWN
        member = group.members[pos]
        revision_matches = type(item.get('revision')) is int and item['revision'] == group.revision
        if group.dependent_single:
            # A dependent single keeps its original confirmation path. Even
            # a refused link can expose a change to the displayed conflicts.
            if revision_matches and not group.expired(now) and group.checked_snapshot(db, item, now) is None:
                return group.stale_target(db, now)
            return UNKNOWN
        if action == 'inspect' or (replacing and member.status == 'unknown'
                                   and (not revision_matches or group.expired(now))):
            return group.response(now)
        if action == 'settle':
            # A reference identifies a write, but only its own turn or another
            # active member of this group can reconcile it on Telegram.
            if account and 'replyTo' not in item['telegram'] and not any(m.key == key for m in group.members):
                return {'ask': 'target'}
            group.observe_retry(db, member, item, now)
            if member.status != 'unknown' and not (member.status == 'verified' and 'classification' in member.plan):
                return group.response(now)
            result = resolve(db, member.key, item, now, member.status, member.plan)
            status = result['status']
            if member.status == 'unknown' and status != 'unknown':
                member.status = status
                member.touched = now
                if group.id is not None:
                    group.save(db, progress=group.approved)
            if 'summary' in result:
                result['summaryStatus'] = result.pop('summary')
            # A failed historical check affects only the evidence for this call.
            # The group owns the pending write and its corresponding lookup.
            response = group.response(now, 'unknown' if status == 'unknown' else None)
            return {**result, **response}
        if not revision_matches:
            return group.response(now, 'stale')
        if group.expired(now):
            return group.response(now, 'expired')
        if any(m.status == 'failed' for m in group.members):
            return group.response(now)
        if action == 'bind_group':
            return bind_group(db, group, key, item, now)
        if action == 'advance' and account:
            # Issuance and readback change status and touched, but the latest
            # active edit remains the anchor until another edit is staged.
            latest = db.execute(f'''SELECT request, item FROM operations JOIN calendar_links
                                   USING(owner,calendar,request,item) WHERE group_id=? AND position IS NOT NULL AND {ORDINARY}
                                   ORDER BY operations.rowid DESC LIMIT 1''', (group.id,)).fetchone()
            if (key != target or latest != key[2:]
                    or member.plan.get('scheduleHint') != item.get('scheduleHint')):
                return {'ask': 'target'}

    if action == 'stage':
        return stage(db, group, member, key, item, now)
    return advance(db, group, item, now)


def stage(db, group, member, key, item, now):
    replacing = 'replaces' in item
    account = item.get('telegram', {}).get('account')
    # Check the approved targets before preparation can ask for clarification
    # or refuse a replacement. Only a current revision reaches this point.
    if (group.approved or account or group.id is None) and any(m.status == 'staged' for m in group.members):
        current = group.checked_snapshot(db, item, now, promoting=True)
        if current is None:
            return group.stale_target(db, now)
        if replacing and member.status != 'unknown' and item.get('operation') == 'update':
            event = item.get('event')
            if not isinstance(event, dict) or not event.get('id') or event['id'] != member.fields.get('eventId'):
                # A different event cannot replace or revoke this member.
                return group.response(now, 'stale')
    if replacing and member.status == 'unknown':
        return group.response(now)
    if item.get('operation') not in ('create', 'update'):
        return UNKNOWN
    scope = key[:2]
    plan = prepare(db, scope, item)
    if 'ask' in plan:
        return plan
    if not matches_schedule(item, plan, member if replacing else None):
        return {'ask': 'target'}
    if repeated_target(db, key, account, plan):
        return {'ask': 'confirmation'}
    if account:
        plan['telegramAccount'] = account
        if 'scheduleHint' in item:
            plan['scheduleHint'] = item['scheduleHint']
        if plan['operation'] == 'update':
            snapshot = evidence_for_target(item['event'])
            if snapshot is None:
                return group.stale_target(db, now)
            plan['sourceEvidence'] = snapshot
        if not replacing and pending_question(db, key, account, plan, now):
            plan['ask'] = True
    blocked = pending_change(db, scope, plan, item, granting=True, linked=True)
    if blocked:
        return blocked
    if item.get('ask') or (account and replacing and member.status == 'staged' and member.plan.get('ask')):
        plan['ask'] = True
    new = Member(key, 'staged', plan, now)
    members = group.members.copy()
    if replacing:
        original = interval(member.fields) if member.status == 'verified' else member.plan.get('original')
        if (new.fields.get('eventId') != member.fields.get('eventId')
                or plan.get('series') != member.plan.get('series') or plan.get('original') != original
                or ('originalStartTime' in member.plan
                    and plan.get('originalStartTime') != member.plan['originalStartTime'])
                or (original and plan_marker(member.plan) != plan_marker(plan))):
            return group.stale_target(db, now)
        # The original interval above is fixed across pending corrections.
        if original:
            plan['sourceOrder'] = observation_order(member.plan)
        # Report it as retained only after an authoritative rejection.
        if member.status == 'verified':
            plan['previousVerifiedTitle'] = member.title
        elif 'previousVerifiedTitle' in member.plan:
            plan['previousVerifiedTitle'] = member.plan['previousVerifiedTitle']
        pos = members.index(member)
        members[pos] = new
    else:
        pos = len(members)
        members.append(new)
    conflicts = snapshot_conflicts(db, members, item)
    if conflicts is None:
        return group.stale_target(db, now)

    single = member and group.id is None
    group.members = members
    group.conflicts, group.approved = conflicts, False
    group.save(db)
    if single:
        db.execute('INSERT INTO calendar_links VALUES (?,?,?,?,?,0)', (*member.key, group.id))
        db.execute(f"UPDATE operations SET status=?, plan=? WHERE {KEY}",
                   (member.status, json.dumps(member.plan), *member.key))
    if replacing:
        # Keep the old identity reserved forever, including after a verified
        # single becomes the target of a new, independently receipted update.
        db.execute(f'UPDATE calendar_links SET position=NULL WHERE {KEY}', member.key)
        if member.status == 'staged':
            db.execute(f"UPDATE operations SET status='superseded' WHERE {KEY}", member.key)
    db.execute('INSERT INTO operations VALUES (?,?,?,?,?,?,?)', (*key, 'staged', json.dumps(plan), now))
    db.execute('INSERT INTO calendar_links VALUES (?,?,?,?,?,?)', (*key, group.id, pos))
    return group.response(now)


def next_write(members):
    """A final overlap can be approved. Extra overlap with an unmoved event cannot."""
    pending = [m for m in members if m.status == 'staged']
    updates = [m for m in pending if m.plan['operation'] == 'update']
    for candidate in pending:
        for other in updates:
            if candidate is other:
                continue
            occupied = overlap(candidate.fields, other.plan['original'])
            if occupied and overlap(occupied, other.fields) != occupied:
                break
        else:
            return candidate


def claim_question(db, group, item, answer):
    """Reserve the one submission before the runtime tries to send it."""
    related = item['related']
    claimed = db.execute('''INSERT OR IGNORE INTO calendar_group_questions
                            (group_id, revision, progress, owner, calendar, request, item, account,
                             ref_request, ref_item, question) VALUES (?,?,?,?,?,?,?,?,?,?,?)''',
                         (group.id, group.revision, group.revision, item['owner'], item['calendar'],
                          item['request'], item['item'], item['telegram']['account'],
                          related['request'], related['item'], answer['summary']))
    if claimed.rowcount:
        answer['question'] = answer['summary']
    return answer


def bind_group(db, group, key, item, now):
    telegram = item.get('telegram')
    if not telegram or group.response(now)['status'] != 'confirm':
        return {'ask': 'confirmation'}
    account, question_id = telegram['account'], identifier(item['questionId'])
    if db.execute('SELECT 1 FROM questions WHERE account=? AND owner=? AND question_id=?',
                  (account, key[0], question_id)).fetchone():
        return {'ask': 'confirmation'}
    ref = item['related']
    bound = db.execute(f'''UPDATE OR IGNORE calendar_group_questions SET question_id=?
                           WHERE {KEY} AND group_id=? AND account=? AND revision=? AND progress=revision
                           AND ref_request=? AND ref_item=? AND question=? AND question_id IS NULL''',
                       (question_id, *key, group.id, account, group.revision,
                        ref['request'], ref['item'], item['question']))
    return {'status': 'bound'} if bound.rowcount else {'ask': 'confirmation'}


def group_reply(db, scope, item, now, binding):
    request_id, part, group_id, progress, source, member, shown = binding
    action = item['action']
    allowed = {'context': set(), 'advance': {'events'},
               'settle': {'related', 'event', 'error', 'rejected', 'readbackToken', 'verifiedLabel'}}
    common = {'action', 'owner', 'request', 'calendar', 'telegram', 'requireLabel'}
    if (action not in allowed or set(item) - common - allowed[action]
            or item['telegram']['question'] != shown):
        return {'ask': 'confirmation'}
    group, _ = find_group(db, (*scope, source, member))
    if not group or group.id != group_id or group.revision != progress:
        return {'ask': 'confirmation'}
    answer = group.response(now)
    if action == 'advance' and not group.expired(now):
        answer = advance(db, group, item, now)
    elif action == 'settle':
        if not answer.get('write') or answer['write'] != item.get('related'):
            return {'ask': 'target'}
        answer = linked_request(db, (*scope, request_id, part), item, now, None)
    return {**answer, 'request': request_id, 'item': part}


def advance(db, group, item, now):
    # Consume exactly one permission. A changed conflict invalidates the shown
    # revision, including when approved was supplied on this very call.
    answer = group.response(now)
    observing = answer['status'] == 'unknown' and group.approved and any(m.status == 'staged' for m in group.members)
    if group.id is None or (not observing and answer['status'] not in ('staged', 'confirm')):
        return answer
    conflicts = group.checked_snapshot(db, item, now)
    if conflicts is None:
        stale = group.stale_target(db, now)
        return group.response(now) if observing else stale
    if observing:
        return answer
    telegram = item.get('telegram')
    reply = telegram and 'replyTo' in telegram
    if telegram and not reply:
        claimed = db.execute('''SELECT progress FROM calendar_group_questions
                                WHERE group_id=? AND request=?''', (group.id, item['request'])).fetchone()
        if group.approved or (claimed and claimed[0] != group.revision):
            return group.response(now, 'stale')
    if group.pending_conflicts(conflicts) != group.pending_conflicts(group.conflicts):
        group.conflicts, group.approved = conflicts, False
        group.save(db)
        answer = group.response(now)
        if not telegram or answer['status'] != 'confirm':
            return answer
    if answer['status'] == 'confirm':
        if telegram and not reply:
            return claim_question(db, group, item, answer)
        if not reply and item.get('approved') is not True:
            return answer
        group.approved = True
    write = next_write(group.members)
    if write is None:
        answer = group.response(now, 'blocked')
        answer['summary'] += '. Нет свободного интервала для первого изменения'
        return answer
    write.status, write.touched = 'unknown', now
    db.execute(f"UPDATE operations SET status='unknown', touched=? WHERE {KEY}", (now, *write.key))
    group.save(db, progress=True)
    return dict(group.response(now, 'ready'), operation=write.plan['operation'], **ready(write.plan))


def event_evidence(event):
    if event.get('status') == 'cancelled' or event.get('recurrence'):
        raise ValueError('inactive or ambiguous event')
    # A provider summary includes any category prefix added to the input title.
    summary = event['summary']
    if not isinstance(summary, str) or not summary.strip():
        raise ValueError('missing event summary')
    snapshot = {'id': identifier(event['id']), 'summary': summary, **interval(event)}
    for field in ('etag', 'recurringEventId', 'colorId', 'status'):
        if field in event:
            snapshot[field] = identifier(event[field])
    if 'originalStartTime' in event:
        if 'recurringEventId' not in snapshot:
            raise ValueError('missing series')
        snapshot['originalStartTime'] = original_start(event)
    private = private_properties(event)
    if 'pantheonRequest' in private:
        identifier(private['pantheonRequest'])
    if private:
        snapshot['private'] = private
    return snapshot


def evidence_for_target(event):
    try:
        return event_evidence(event)
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return None


def schedule_conflict(event, calendar):
    if (not schedules.valid_event(event, calendar)
            or event.get('status', 'confirmed') not in ('confirmed', 'tentative')
            or event.get('endTimeUnspecified') or 'recurrence' in event):
        raise ValueError('invalid schedule conflict')
    # Managed questions retain their input limit. Ordinary readbacks can
    # include a category prefix beyond the original 256-character title.
    identifier(event['summary'])
    snapshot = event_evidence(event)
    # A fresh read cannot silently drop a previously supplied calendar identifier.
    for field in ('calendar', 'calendarId'):
        if field in event:
            snapshot[field] = event[field]
    return snapshot


def evidence(item, *, target=False, series=False):
    try:
        if not isinstance(item.get('conflicts'), list) or item.get('error') or item.get('rejected'):
            return None
        if series:
            conflicts = [schedule_conflict(event, item['calendar']) for event in item['conflicts']]
        else:
            conflicts = [event_evidence(event) for event in item['conflicts']]
        snapshot = {'conflicts': sorted(conflicts, key=lambda event: event['id'])}
        if target:
            snapshot['event'] = event_evidence(item['event'])
        return snapshot
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return None


def question_evidence_changed(plan, shown, item):
    if item['action'] == 'confirm' or item.get('ask'):
        return evidence(item, target=plan['operation'] != 'create') != shown
    # An immediate retry may supply only one read. Missing fields are not
    # a new observation, but an explicit empty conflict list is.
    if 'event' in shown and 'event' in item and evidence_for_target(item['event']) != shown['event']:
        return True
    return 'conflicts' in item and evidence(item, target=False) != {'conflicts': shown['conflicts']}


def times(window):
    start, end = instant(window['start']), instant(window['end'])
    clock = '%H:%M:%S' if start.second or end.second else '%H:%M'
    finish = clock if start.date() == end.date() else '%d.%m.%Y ' + clock
    return f"{start:%d.%m.%Y} {start:{clock}}–{end:{finish}}"


def describe(plan, snapshot):
    fields = plan['fields']
    if plan['operation'] == 'create':
        return f"Добавить «{fields['summary']}» {times(fields)}"
    event = snapshot['event']
    original = f"«{event['summary']}» {times(event)}"
    if plan['operation'] == 'delete':
        return f"Удалить {original}"
    prompt = f"Перенести {original} на {times(fields)}"
    if 'classification' in plan:
        prompt += f" (категория «{plan['classification']['label']}», название «{fields['summary']}»)"
    return prompt


def question(plan, snapshot):
    prompt = describe(plan, snapshot)
    if snapshot['conflicts']:
        conflicts = ', '.join(f"«{event['summary']}» {times(event)}" for event in snapshot['conflicts'])
        return f"Пересечение с {conflicts}. {prompt}, оставив пересечение?"
    return prompt + '?'


def context(db, scope, now, account):
    rows = db.execute(f'''SELECT request, item, status, plan, evidence FROM {WITH_QUESTIONS}
                        WHERE owner=? AND calendar=? AND touched>? AND touched<=?
                          AND {ORDINARY} AND status NOT IN ('cancelled', 'stale')
                          AND (account IS NULL OR (question_id IS NOT NULL
                               AND revision=coalesce(json_extract(plan, '$.revision'), 0)))
                          AND coalesce({RECEIPT_ACCOUNT}, ?) IS ?
                          AND (? IS NULL OR json_extract(plan, '$.photoReceipt') IS NULL)
                        ORDER BY touched DESC, operations.rowid DESC''',
                      (*scope, now - TTL, now, account, account, account)).fetchall()
    if not rows:
        return {'ask': 'target'}
    pending = [row for row in rows if row[2] == 'confirm']
    if len(pending) > 1 or (pending and rows[0] != pending[0]):
        result = {'ask': 'target'}
        if len(pending) > 1:
            choices = []
            for _, _, _, encoded, snapshot in pending:
                plan = json.loads(encoded)
                # Legacy changes still count towards ambiguity but may lack a title.
                if snapshot or plan['operation'] == 'create':
                    choices.append(describe(plan, json.loads(snapshot) if snapshot else None))
            if choices:
                result['choices'] = choices
        return result
    source, part, state, encoded, _ = rows[0]
    if db.execute(f'SELECT 1 FROM calendar_links WHERE {KEY}', (*scope, source, part)).fetchone():
        return {'ask': 'target'}
    if state == 'verified' and any(row[0] == source for row in rows[1:]):
        return {'ask': 'target'}
    plan = json.loads(encoded)
    if state not in ('confirm', 'verified') or (state == 'verified' and plan['operation'] == 'delete'):
        return {'ask': 'target'}
    return {'request': source, 'item': part, 'status': state, 'target': plan['fields'],
            'revision': plan.get('revision', 0)}


def group_question_bound(db, owner, account, question_id):
    # Telegram message IDs share one namespace across calendars and question types.
    return db.execute('''SELECT 1 FROM calendar_group_questions
                         WHERE account=? AND owner=? AND question_id=?''', (account, owner, question_id)).fetchone()


def staged_occurrence(db, scope, event, now):
    # A proposal can predate identification of the managed parent. A linked
    # proposal reserves its target until expiry just like a single question.
    try:
        target, parent = identifier(event['id']), identifier(event['recurringEventId'])
        start = original_start(event)
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return False  # The managed occurrence validator handles malformed reads.
    rows = db.execute(f"""SELECT request, item FROM operations WHERE owner=? AND calendar=?
                          AND {ORDINARY} AND status='staged' AND touched>? AND touched<=?
                          AND (json_extract(plan,'$.fields.eventId')=? OR
                               (json_extract(plan,'$.series')=? AND
                                coalesce(json_extract(plan,'$.originalStartTime'),
                                         json_extract(plan,'$.original.start'))=?))""",
                      (*scope, now - TTL, now, target, parent, start))
    for source, part in rows:
        group, _ = find_group(db, (*scope, source, part))
        if group and not group.expired(now) and not any(m.status == 'failed' for m in group.members):
            return True
    return False


def request(db, item, now=None):
    scope = identifier(item['owner']), identifier(item['calendar'])
    action = item['action']
    telegram = item.get('telegram')
    account = None
    if 'photoReceipt' in item and (item['photoReceipt'] is not True or 'telegram' in item
                                   or action not in ('prepare', 'status', 'resolve')):
        return {'ask': 'target'}
    if 'telegram' in item:
        if ('approved' in item or not isinstance(telegram, dict) or telegram.get('chat') != scope[0]
                or set(telegram) not in ({'account', 'chat'}, {'account', 'chat', 'replyTo', 'question'})):
            return {'ask': 'target'}
        account = identifier(telegram['account'])
        identifier(item['request'])
    with db:
        db.execute('BEGIN IMMEDIATE')
        # A proposal can expire while waiting for the write lock.
        if now is None:
            now = int(time.time())
        db.execute('''CREATE TABLE IF NOT EXISTS operations (
            owner TEXT, calendar TEXT, request TEXT, item TEXT, status TEXT, plan TEXT, touched INTEGER,
            PRIMARY KEY(owner, calendar, request, item))''')
        db.execute("""CREATE TABLE IF NOT EXISTS calendar_groups (
            id INTEGER PRIMARY KEY, revision INTEGER, conflicts TEXT, approved INTEGER)""")
        db.execute("""CREATE TABLE IF NOT EXISTS calendar_links (
            owner TEXT, calendar TEXT, request TEXT, item TEXT, group_id INTEGER, position INTEGER,
            PRIMARY KEY(owner, calendar, request, item))""")
        db.execute("""CREATE TABLE IF NOT EXISTS calendar_intents (
            owner TEXT, calendar TEXT, request TEXT, item TEXT, relation TEXT, target_request TEXT, target_item TEXT,
            PRIMARY KEY(owner, calendar, request, item))""")
        db.execute("""CREATE TABLE IF NOT EXISTS calendar_intent_targets (
            owner TEXT, calendar TEXT, request TEXT, item TEXT, account TEXT, target TEXT,
            PRIMARY KEY(owner, calendar, request, item, target))""")
        # Append once per instruction. Replaying an earlier save cannot make it newest.
        db.execute('''CREATE TABLE IF NOT EXISTS project_rules (
            sequence INTEGER PRIMARY KEY, owner TEXT, calendar TEXT, request TEXT, item TEXT,
            project TEXT, choice TEXT, UNIQUE(owner, calendar, request, item))''')
        db.execute('''CREATE INDEX IF NOT EXISTS project_history
                      ON project_rules(owner, calendar, project, sequence)''')
        db.execute('''CREATE TABLE IF NOT EXISTS event_categories (
            owner TEXT, calendar TEXT, event TEXT, series TEXT, choice TEXT,
            PRIMARY KEY(owner, calendar, event, series))''')
        db.execute('''CREATE TABLE IF NOT EXISTS questions (
            owner TEXT, calendar TEXT, request TEXT, item TEXT, account TEXT NOT NULL,
            revision INTEGER NOT NULL, evidence TEXT NOT NULL, question_id TEXT,
            PRIMARY KEY(owner, calendar, request, item), UNIQUE(account, owner, question_id))''')
        db.execute('''CREATE TABLE IF NOT EXISTS calendar_group_questions (
            group_id INTEGER, revision INTEGER, progress INTEGER, owner TEXT, calendar TEXT, request TEXT,
            item TEXT, account TEXT, ref_request TEXT, ref_item TEXT, question TEXT, question_id TEXT,
            PRIMARY KEY(group_id, revision), UNIQUE(group_id, request), UNIQUE(account, owner, question_id))''')
        # In the private DM the chat is exactly the owner. An explicit Reply
        # never falls back to recency, a caller-selected item or a new operation.
        managed = action in ('schedule', 'bind_schedule', 'prepare_occurrence', 'confirm_rule') or 'receiptRef' in item
        if 'events' in item and not (action in ('stage', 'advance') or (action == 'resolve' and 'receiptRef' in item)):
            return {'ask': 'target'}
        if action != 'schedule' and any(field in item for field in ('rules', 'years', 'timeZone', 'startDate', 'through')):
            return {'ask': 'target'}
        if action != 'prepare_occurrence' and any(field in item for field in ('seriesRef', 'asOf', 'weekday')):
            return {'ask': 'target'}
        if action != 'prepare' and 'weekdayCancellation' in item:
            return {'ask': 'target'}
        if managed and any(field in item for field in (
                'photoReceipt', 'related', 'replaces', 'dependsOn', 'approved', 'scheduleHint', 'weekdayCancellation')):
            return {'ask': 'target'}
        if 'receiptRef' in item and action not in ('confirm_rule', 'status', 'resolve'):
            return {'ask': 'target'}
        if telegram and 'replyTo' in telegram:
            question_key = (*scope, account, identifier(telegram['replyTo']))
            group = db.execute('''SELECT request, item, group_id, progress, ref_request, ref_item, question
                                  FROM calendar_group_questions
                                  WHERE owner=? AND calendar=? AND account=? AND question_id=?''',
                               question_key).fetchone()
            if group:
                if managed:
                    return {'ask': 'target'}
                return group_reply(db, scope, item, now, group)
            bound = db.execute('''SELECT request, item, json_extract(plan, '$.operation'), evidence
                                  FROM questions JOIN operations USING (owner, calendar, request, item)
                                  WHERE owner=? AND calendar=? AND account=? AND question_id=?''',
                               question_key).fetchone()
            if not bound or db.execute(f'SELECT 1 FROM calendar_links WHERE {KEY}', (*scope, *bound[:2])).fetchone():
                return {'ask': 'target'}
            if bound[2] == 'series':
                result = schedules.reply(db, (*scope, bound[0]), item, now, json.loads(bound[3]),
                                         evidence(item, series=True))
                return result if 'ask' in result else {**result, 'request': bound[0]}
            if managed or 'item' in item or action not in ('context', 'confirm', 'cancel', 'status', 'resolve'):
                return {'ask': 'target'}
            result = handle_operation(db, (*scope, *bound[:2]), item, now)
            return result if 'ask' in result else {**result, 'request': bound[0], 'item': bound[1]}
        if managed:
            source = (*scope, identifier(item['request']))
            # Even a refused linked edit can already have reserved this instruction.
            if action in ('schedule', 'prepare_occurrence') and db.execute(
                    f'SELECT 1 FROM calendar_intents WHERE {schedules.SOURCE}', source).fetchone():
                return {'ask': 'target'}
            if action in ('schedule', 'bind_schedule'):
                if 'item' in item or 'receiptRef' in item:
                    return {'ask': 'target'}
                if action == 'bind_schedule':
                    question_id = identifier(item['questionId'])
                    if group_question_bound(db, scope[0], account, question_id):
                        return {'ask': 'confirmation'}
                    return schedules.bind(db, source, item, now, account, question_id)
                return schedules.propose(db, source, item, now, account, evidence(item, series=True), times)
            key = (*source, identifier(item['item']))
            if action == 'prepare_occurrence' and 'receiptRef' not in item:
                if not schedules.reserved(db, source) and staged_occurrence(db, scope, item.get('event'), now):
                    return UNKNOWN
                return schedules.prepare_occurrence(db, key, item, now, account)
            if action not in ('confirm_rule', 'status', 'resolve') or (telegram and action == 'confirm_rule'):
                return {'ask': 'confirmation'}
            return schedules.referenced_action(db, key, item, now, account)
        if action == 'context' or (telegram and action == 'confirm' and 'item' not in item):
            return context(db, scope, now, account)
        return handle_operation(db, (*scope, identifier(item['request']), identifier(item['item'])), item, now)


def handle_operation(db, key, item, now):
    scope = key[:2]
    action = item['action']
    telegram = item.get('telegram')
    account = telegram['account'] if telegram else None
    reply = telegram and 'replyTo' in telegram
    row = db.execute(f'''SELECT status, plan, touched, {RECEIPT_ACCOUNT}, revision, evidence, question_id
                         FROM {WITH_QUESTIONS} WHERE {KEY} AND {ORDINARY}''', key).fetchone()
    if row is None and schedules.reserved(db, key[:3]):
        return {'ask': 'target'}
    if row is None and db.execute(f'SELECT 1 FROM project_rules WHERE {KEY}', key).fetchone():
        return {'status': 'remembered'}
    if row is None and action in ('stage', 'prepare', 'remember'):
        intent = db.execute(f'SELECT relation, target_request, target_item FROM calendar_intents WHERE {KEY}',
                            key).fetchone()
        if intent and intent[0] == 'dependsOn':
            if action != 'prepare' or (key[2], item.get('dependsOn')) != intent[1:]:
                return UNKNOWN
        elif intent and (action != 'stage' or item.get(intent[0]) != dict(request=intent[1], item=intent[2])):
            return UNKNOWN
    if row and foreign_receipt(item, row[3], json.loads(row[1])):
        return {'ask': 'target'}
    if action in ('stage', 'advance', 'inspect', 'settle', 'bind_group'):
        return linked_request(db, key, item, now, row)
    if any(k in item for k in ('related', 'replaces', 'events', 'approved')):
        return UNKNOWN
    if row and action == 'followup' and db.execute(
            f'SELECT 1 FROM calendar_links WHERE {KEY}', key).fetchone():
        return {'ask': 'target'}
    if row is None:
        if action == 'remember':
            if item.get('ambiguous'):
                return {'ask': 'category'}
            db.execute('''INSERT INTO project_rules (owner, calendar, request, item, project, choice)
                          VALUES (?,?,?,?,?,?)''',
                       (*key, project_key(item['project']), json.dumps(classification(item['classification']))))
            return {'status': 'remembered'}
        if action != 'prepare':
            return UNKNOWN
        if item.get('weekdayCancellation') is True and schedules.telegram_reserved(db, key[:3], account):
            return {'ask': 'target'}
        if 'dependsOn' in item:
            reason = dependency_error(db, key, item, reserve=True)
            if reason:
                return {'status': 'skipped', 'reason': reason}
        plan = prepare(db, scope, item)
        if 'ask' in plan:
            return plan
        if not matches_schedule(item, plan):
            return {'ask': 'target'}
        if 'scheduleHint' in item:
            plan['scheduleHint'] = item['scheduleHint']
        if 'dependsOn' in item or (plan['operation'] == 'create' and item.get('ask')):
            # An explicit null distinguishes an independent proposal from a legacy one.
            plan['dependsOn'] = item.get('dependsOn')
        state = 'confirm' if item.get('ask') else 'unknown'
        if repeated_target(db, key, account, plan):
            return {'ask': 'confirmation'}
        blocked = pending_change(db, scope, plan, item, granting=state == 'unknown')
        if blocked:
            return blocked
        if state == 'unknown' and telegram:
            if pending_question(db, key, account, plan, now):
                return {'ask': 'confirmation'}
            # Immediate writes have no question row to retain their origin.
            plan['telegramAccount'] = account
        if item.get('photoReceipt'):
            plan['photoReceipt'] = True
        if state == 'confirm' and telegram:
            snapshot = evidence(item, target=plan['operation'] != 'create')
            if snapshot is None or item['ask'] is not True:
                return {'ask': 'confirmation'}
            db.execute('INSERT INTO questions VALUES (?,?,?,?,?,0,?,NULL)',
                       (*key, telegram['account'], json.dumps(snapshot)))
        db.execute('INSERT INTO operations VALUES (?,?,?,?,?,?,?)', (*key, state, json.dumps(plan), now))
        if state == 'confirm':
            if telegram:
                return {'status': state, 'revision': 0, 'question': question(plan, snapshot)}
            return {'status': state, 'proposal': plan['fields']}
        return ready(plan)

    status, encoded, touched, stored_account, shown_revision, snapshot_json, question_id = row
    plan = json.loads(encoded)
    fields = plan['fields']
    fresh = 0 <= now - touched < TTL
    revision = item.get('revision', 0)
    revision_matches = type(revision) is int and revision == plan.get('revision', 0)
    linked = shown_revision is not None
    preparing = action == 'prepare' and item.get('operation') == plan['operation']
    same_hint = plan.get('scheduleHint') == item.get('scheduleHint')
    if fresh and stored_account and (account == stored_account or (not telegram and action == 'resolve')):
        if (preparing and status == 'confirm' and linked and revision_matches and shown_revision == revision
                and question_evidence_changed(plan, json.loads(snapshot_json), item)):
            db.execute(f"UPDATE operations SET status='stale' WHERE {KEY}", key)
            return {'status': 'stale'}
        if ((preparing and same_hint and status in ('staged', 'unknown', 'verified'))
                or (action == 'resolve' and status in ('unknown', 'verified') and 'event' in item)):
            group, pos = find_group(db, key)
            if group and group.id is not None:
                stale = group.observe_retry(db, group.members[pos], item, now)
                plan = group.members[pos].plan
                if stale and preparing and status != 'unknown':
                    return stale
    if action == 'bind' or reply:
        if not linked or not telegram or shown_revision != plan.get('revision', 0):
            return {'ask': 'confirmation'}
        snapshot = json.loads(snapshot_json)
        shown = question(plan, snapshot)
        if action == 'bind':
            if (status != 'confirm' or not fresh or question_id is not None or 'revision' not in item
                    or not revision_matches or item.get('question') != shown):
                return {'ask': 'confirmation'}
            if group_question_bound(db, key[0], account, identifier(item['questionId'])):
                return {'ask': 'confirmation'}
            bound = db.execute(f'UPDATE OR IGNORE questions SET question_id=? WHERE {KEY}',
                               (identifier(item['questionId']), *key))
            return {'status': 'bound'} if bound.rowcount else {'ask': 'confirmation'}
        if telegram['question'] != shown or not revision_matches or status == 'stale':
            return {'ask': 'confirmation'}
        if action == 'context':
            if status == 'confirm' and not fresh:
                return {'status': 'expired'}
            return {'status': status, 'target': fields, 'operation': plan['operation'], 'revision': shown_revision}
    if action in ('confirm', 'cancel') and status == 'confirm' and fresh:
        if not revision_matches or (action == 'confirm' and (linked or telegram) and not reply):
            return {'ask': 'confirmation'}
        if action == 'confirm':
            if reply and question_evidence_changed(plan, snapshot, item):
                # A later replay with the old evidence must not revive this question.
                db.execute(f"UPDATE operations SET status='stale' WHERE {KEY}", key)
                return {'ask': 'confirmation'}
            for dependency in proposal_dependencies(db, key, plan):
                reason = dependency_error(db, key, {**item, **plan, **fields, 'dependsOn': dependency})
                if reason:
                    return {'status': 'skipped', 'reason': reason}
            blocked = pending_change(db, scope, plan, item, granting=True)
            if blocked:
                return blocked
            if reply and plan['operation'] != 'delete':
                busy = {event['id']: (event, interval(event)) for event in item['conflicts']}
                error = external_evidence_error(db, [Member(key, 'staged', plan, touched)], busy)
                if error == 'unknown':
                    return UNKNOWN  # Wait for reconciliation before consuming the question.
                if error:
                    db.execute(f"UPDATE operations SET status='stale' WHERE {KEY}", key)
                    return {'ask': 'confirmation'}
            if (('originalChoice' in plan and event_choice(db, scope, plan) != plan['originalChoice'])
                    or (reply and plan['operation'] == 'update' and not matches_latest(db, scope, plan, item['event']))
                    or not bind_identity(db, scope, plan, confirming=True)):
                if reply:
                    db.execute(f"UPDATE operations SET status='stale' WHERE {KEY}", key)
                return {'ask': 'target'}
        status = 'cancelled' if action == 'cancel' else 'unknown'
        db.execute(f'UPDATE operations SET status=?, touched=? WHERE {KEY}', (status, now, *key))
        if status == 'cancelled':
            return {'status': status}
        return ready(plan)
    if action == 'resolve' and (status == 'unknown' or (status == 'verified' and 'classification' in plan)):
        result = resolve(db, key, item, now, status, plan)
        if status == 'unknown' and result['status'] != 'unknown':
            group, _ = find_group(db, key)
            if group and group.id is not None:
                group.save(db, progress=group.approved)
        return result
    if action == 'followup':
        if fresh and status == 'confirm' and plan['operation'] == 'update' and item.get('correction') is True:
            if item['change'] == 'after' or not revision_matches:
                return {'ask': 'confirmation'}
            fields.update(change_window(plan['original'], item))
            plan['revision'] = plan.get('revision', 0) + 1
            db.execute(f'UPDATE operations SET plan=?, touched=? WHERE {KEY}', (json.dumps(plan), now, *key))
            return {'status': 'confirm', 'revision': plan['revision'], 'proposal': fields}
        if not fresh or status != 'verified' or plan['operation'] == 'delete':
            return {'ask': 'target'}
        window = plan.get('original', fields) if item.get('correction') else fields
        proposed = change_window(window, item)
        db.execute(f'UPDATE operations SET touched=? WHERE {KEY}', (now, *key))
        if item['change'] != 'after':
            proposed['eventId'] = fields['eventId']
        return proposed
    if action not in ('prepare', 'status', 'resolve', 'confirm', 'cancel'):
        raise ValueError('unknown action')
    if status in ('confirm', 'staged') and not fresh:
        return {'status': 'expired'}
    return receipt(status, plan)


def open_database(root, item):
    # Only an original Telegram schedule requires conflicts before it can
    # persist a proposal. Local schedules without conflicts still need state.
    if (item.get('action') == 'schedule' and 'conflicts' not in item
            and isinstance(item.get('telegram'), dict) and set(item['telegram']) == {'account', 'chat'}):
        return sqlite3.connect(':memory:')
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = root / 'calendar.sqlite'
    for entry, kind in [(root, stat.S_ISDIR), (path, stat.S_ISREG)]:
        if entry == path and not os.path.lexists(entry):
            continue
        info = entry.lstat()
        if (not kind(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077
                or (entry == path and info.st_nlink != 1)):
            raise ValueError('private state required')
    return sqlite3.connect(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state-dir', type=Path, required=True)
    root = parser.parse_args().state_dir
    try:
        os.umask(0o077)
        if not root.is_absolute():
            raise ValueError('absolute state directory required')
        item = json.load(sys.stdin)
        db = open_database(root, item)
        try:
            result = request(db, item)
        finally:
            db.close()
    except (OSError, sqlite3.Error, KeyError, TypeError, ValueError, AttributeError, OverflowError):
        print('{"status":"unknown","error":"invalid request or unavailable state"}')
        return 2
    print(json.dumps(result, ensure_ascii=False))
