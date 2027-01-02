"""Local owner calendar intent receipts. This module never executes a calendar call."""
import argparse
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


def project_key(value):
    return unicodedata.normalize('NFC', ' '.join(identifier(value).casefold().split()))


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


def pending_change(db, scope, plan, item, *, granting):
    """An uncertain provider write must be reconciled before another grant."""
    target = plan['fields'].get('eventId')
    if not target:
        return None
    event = item.get('event')
    if schedules.protected(db, scope, target, plan.get('series'), plan_marker(plan)):
        return {'ask': 'scope'}
    rows = db.execute(f"""SELECT plan, {RECEIPT_ACCOUNT} FROM {WITH_QUESTIONS}
                          WHERE owner=? AND calendar=? AND status='unknown' AND {ORDINARY}""", scope)
    for encoded, previous in rows:
        other = json.loads(encoded)
        if other['operation'] == 'create':
            # A lost create result may leave only its private marker to match.
            event_id = other['fields'].get('eventId', other.get('readbackId'))
            if other.get('series') != plan.get('series'):
                continue
            if event_id != target and not (event_id is None and event and matches_marker(other, event)):
                continue
        elif not same_target(plan, other):
            continue
        elif not granting or ('telegram' not in item and previous is None):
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
    return None


def without_categories(title, *prefixes):
    # A bracketed part of the title may be meaningful. Strip only known categories.
    prefixes = ('[work]', '[personal]', *prefixes)
    while title.startswith(prefixes):
        title = title.partition(']')[2].lstrip()
    return title


def create_titles(plan):
    """Older receipts may only have a rendered summary and its classification."""
    rendered = plan['fields']['summary'].strip()
    prefixes = (plan['classification']['prefix'],) if 'classification' in plan else ()
    clean = without_categories(rendered, *prefixes)
    return {rendered, plan.get('sourceTitle', rendered), clean or rendered}


def same_target(plan, other):
    fields, previous = plan['fields'], other['fields']
    if plan['operation'] == 'create' or other['operation'] == 'create':
        # Each prepare generates a new private marker. Compare the proposed
        # title and canonical interval, never the marker or conflict list.
        return (plan['operation'] == other['operation']
                and all(fields[k] == previous[k] for k in ('start', 'end'))
                and not create_titles(plan).isdisjoint(create_titles(other)))
    # A missing occurrence detail cannot establish that the target is distinct.
    return fields['eventId'] == previous['eventId'] and all(
        not plan.get(k) or not other.get(k) or plan[k] == other[k] for k in ('series', 'originalStartTime'))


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
    return False


def pending_question(db, key, account, plan, now):
    """A new message cannot replace a pending Reply with a direct write."""
    rows = db.execute(f'''SELECT plan FROM operations JOIN questions USING (owner, calendar, request, item)
                         WHERE owner=? AND calendar=? AND request<>? AND account=?
                           AND {ORDINARY} AND status='confirm' AND touched>? AND touched<=?''',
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
            # Verify preservation without sending these values in a time-only patch.
            plan['observed'] = {k: source[k] for k in ('summary', 'colorId')
                                if isinstance(source.get(k), str) and source[k].strip()}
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
        return classify(db, scope, item, {'operation': operation, 'fields': fields})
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
    fields.update(change_window(original, item) if 'change' in item else interval(item))
    return classify(db, scope, item, plan, event_choice(db, scope, plan))


def ready(plan):
    result = {'status': 'ready', 'fields': plan['fields']}
    if 'classification' in plan:
        result['label'] = plan['classification']['label']
    return result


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


def record_event(db, scope, plan, event):
    event_id = event['id']
    plan['fields']['eventId'] = event_id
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
            record_event(db, key[:2], plan, event)
            status = 'verified'
    db.execute(f'UPDATE operations SET status=?, plan=?, touched=? WHERE {KEY}',
               (status, json.dumps(plan), now, *key))
    return receipt(status, plan)


def dependency_error(db, key, item):
    """Check the vacated slot under the same write lock as the new receipt."""
    if item['operation'] != 'create':
        return 'invalid_dependency'
    try:
        dependency = (*key[:-1], identifier(item['dependsOn']))
    except ValueError:
        return 'invalid_dependency'
    verified = db.execute(f"""SELECT plan, {RECEIPT_ACCOUNT} FROM {WITH_QUESTIONS}
                             WHERE {KEY} AND {ORDINARY} AND status='verified'""",
                          dependency).fetchone()
    if not verified:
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
    return None


def event_evidence(event):
    if event.get('status') == 'cancelled' or event.get('recurrence'):
        raise ValueError('inactive or ambiguous event')
    snapshot = {'id': identifier(event['id']), 'summary': identifier(event['summary']), **interval(event)}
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


def schedule_conflict(event, calendar):
    if (not schedules.valid_event(event, calendar)
            or event.get('status', 'confirmed') not in ('confirmed', 'tentative')
            or event.get('endTimeUnspecified') or 'recurrence' in event):
        raise ValueError('invalid schedule conflict')
    snapshot = event_evidence(event)
    # A fresh read cannot silently drop a previously supplied calendar identifier.
    for field in ('calendar', 'calendarId'):
        if field in event:
            snapshot[field] = event[field]
    return snapshot


def evidence(operation, item):
    try:
        if not isinstance(item.get('conflicts'), list) or item.get('error') or item.get('rejected'):
            return None
        if operation == 'series':
            conflicts = [schedule_conflict(event, item['calendar']) for event in item['conflicts']]
        else:
            conflicts = [event_evidence(event) for event in item['conflicts']]
        snapshot = {'conflicts': sorted(conflicts, key=lambda event: event['id'])}
        if operation not in ('create', 'series'):
            snapshot['event'] = event_evidence(item['event'])
        return snapshot
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return None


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
    if state == 'verified' and any(row[0] == source for row in rows[1:]):
        return {'ask': 'target'}
    plan = json.loads(encoded)
    if state not in ('confirm', 'verified') or (state == 'verified' and plan['operation'] == 'delete'):
        return {'ask': 'target'}
    return {'request': source, 'item': part, 'status': state, 'target': plan['fields'],
            'revision': plan.get('revision', 0)}


def request(db, item, now=None):
    scope = identifier(item['owner']), identifier(item['calendar'])
    action = item['action']
    telegram = item.get('telegram')
    account = None
    if 'photoReceipt' in item and (item['photoReceipt'] is not True or 'telegram' in item
                                   or action not in ('prepare', 'status', 'resolve')):
        return {'ask': 'target'}
    if 'telegram' in item:
        if (not isinstance(telegram, dict) or telegram.get('chat') != scope[0]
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
        # In the private DM the chat is exactly the owner. An explicit Reply
        # never falls back to recency, a caller-selected item or a new operation.
        managed = action in ('schedule', 'bind_schedule', 'prepare_occurrence', 'confirm_rule') or 'receiptRef' in item
        if not managed and any(field in item for field in (
                'seriesRef', 'asOf', 'weekday', 'events', 'rules', 'years', 'timeZone', 'startDate', 'through')):
            return {'ask': 'target'}
        if item.get('photoReceipt') and managed:
            return {'ask': 'target'}
        if telegram and 'replyTo' in telegram:
            bound = db.execute('''SELECT request, item, json_extract(plan, '$.operation'), evidence
                                  FROM questions JOIN operations USING (owner, calendar, request, item)
                                  WHERE owner=? AND calendar=? AND account=? AND question_id=?''',
                               (*scope, account, identifier(telegram['replyTo']))).fetchone()
            if not bound:
                return {'ask': 'target'}
            if bound[2] == 'series':
                result = schedules.reply(db, (*scope, bound[0]), item, now, json.loads(bound[3]),
                                         evidence('series', item))
                return result if 'ask' in result else {**result, 'request': bound[0]}
            if managed or 'item' in item or action not in ('context', 'confirm', 'cancel', 'status', 'resolve'):
                return {'ask': 'target'}
            result = handle_operation(db, (*scope, *bound[:2]), item, now)
            return result if 'ask' in result else {**result, 'request': bound[0], 'item': bound[1]}
        if managed:
            source = (*scope, identifier(item['request']))
            if action in ('schedule', 'bind_schedule'):
                if 'item' in item or 'receiptRef' in item:
                    return {'ask': 'target'}
                if action == 'bind_schedule':
                    return schedules.bind(db, source, item, now, account, identifier(item['questionId']))
                return schedules.propose(db, source, item, now, account, evidence('series', item), times)
            key = (*source, identifier(item['item']))
            if action == 'prepare_occurrence' and 'receiptRef' not in item:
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
                         FROM {WITH_QUESTIONS} WHERE {KEY}''', key).fetchone()
    if row is None:
        if schedules.reserved(db, key[:3]):
            return {'ask': 'target'}
        if db.execute(f'SELECT 1 FROM project_rules WHERE {KEY}', key).fetchone():
            return {'status': 'remembered'}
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
            reason = dependency_error(db, key, item)
            if reason:
                return {'status': 'skipped', 'reason': reason}
        plan = prepare(db, scope, item)
        if 'ask' in plan:
            return plan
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
        if state == 'confirm' and plan['operation'] == 'update':
            plan['originalChoice'] = event_choice(db, scope, plan)
        if state == 'confirm' and telegram:
            snapshot = evidence(plan['operation'], item)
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
    if 'receiptRef' in plan or foreign_receipt(item, stored_account, plan):
        return {'ask': 'target'}
    fields = plan['fields']
    fresh = 0 <= now - touched < TTL
    revision = item.get('revision', 0)
    revision_matches = type(revision) is int and revision == plan.get('revision', 0)
    linked = shown_revision is not None
    if action == 'bind' or reply:
        if not linked or not telegram or shown_revision != plan.get('revision', 0):
            return {'ask': 'confirmation'}
        snapshot = json.loads(snapshot_json)
        shown = question(plan, snapshot)
        if action == 'bind':
            if (status != 'confirm' or not fresh or question_id is not None or 'revision' not in item
                    or not revision_matches or item.get('question') != shown):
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
            if reply and snapshot != evidence(plan['operation'], item):
                # A later replay with the old evidence must not revive this question.
                db.execute(f"UPDATE operations SET status='stale' WHERE {KEY}", key)
                return {'ask': 'confirmation'}
            blocked = pending_change(db, scope, plan, item, granting=True)
            if blocked:
                return blocked
            if (('originalChoice' in plan and event_choice(db, scope, plan) != plan['originalChoice'])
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
        return resolve(db, key, item, now, status, plan)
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
    if status == 'confirm' and not fresh:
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
