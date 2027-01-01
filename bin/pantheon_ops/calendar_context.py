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
from zoneinfo import ZoneInfo

ZONE = ZoneInfo('Asia/Tomsk')
TTL = 15 * 60
UNKNOWN = {'status': 'unknown'}
KEY = 'owner=? AND calendar=? AND request=? AND item=?'
TIMESTAMP = re.compile(
    r'\d{4}-\d{2}-\d{2}T(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:[.,]\d+)?)?'
    r'(?:Z|[+-](?:[01]\d|2[0-3])(?::?[0-5]\d)?)', re.ASCII)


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
    rows = db.execute("""SELECT plan FROM operations WHERE owner=? AND calendar=? AND status='verified'
                         AND json_extract(plan, '$.fields.eventId')=?
                         AND json_extract(plan, '$.series') IS ? ORDER BY rowid DESC""",
                      (*scope, plan['fields']['eventId'], plan['series']))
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


def pending_change(db, scope, plan, event=None, *, linked=False):
    """Reconcile linked moves and pending identity or category evidence first."""
    target = plan['fields'].get('eventId')
    if not target:
        return None
    rows = db.execute("""SELECT plan, group_id FROM operations
                         LEFT JOIN calendar_links USING(owner,calendar,request,item)
                         WHERE owner=? AND calendar=? AND status='unknown'""", scope)
    for encoded, group_id in rows:
        other = json.loads(encoded)
        event_id = other['fields'].get('eventId', other.get('readbackId'))
        if other.get('series') != plan.get('series'):
            continue
        # A lost create result may leave only its private marker to match.
        if event_id is None and event and other['operation'] == 'create' and matches_marker(other, event):
            return {'status': 'unknown', 'lookup': {'eventId': target}}
        if event_id != target:
            continue
        bound_move = other['operation'] == 'update' and (
            linked or group_id is not None or plan_marker(other) is not None
            or other.get('originalStartTime') or verified_identity(db, scope, other))
        if bound_move or 'classification' in other or 'readbackId' in other or 'evidence' in other:
            return {'status': 'unknown', 'lookup': {'eventId': target}}
    return None


def confirmation_error(db, scope, plan, event=None):
    """Recheck a proposal under the same lock that issues the write."""
    blocked = pending_change(db, scope, plan, event, linked=event is not None)
    if blocked:
        return blocked
    if ('originalChoice' in plan or event is not None) and event_choice(db, scope, plan) != plan.get('originalChoice'):
        return {'ask': 'target'}
    if not bind_identity(db, scope, plan, confirming=True):
        return {'ask': 'target'}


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

    # Strip only category prefixes. The rest of a renamed title may itself start with brackets.
    prefixes = ('[work]', '[personal]', choice['prefix'])
    if saved:
        prefixes += (saved['prefix'],)
    title = source.get('summary', '').strip()
    if creating and 'project' in item and title.startswith('['):
        name, _, rest = title[1:].partition(']')
        if rest and name.strip() and project_key(name) == project_key(item['project']):
            title = rest.lstrip()
    while title.startswith(prefixes):
        title = title.partition(']')[2].lstrip()
    if not title:
        return {'ask': 'target'}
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
    # Compare pre-write snapshots with the source, even when an override
    # changes the title and color expected on readback.
    plan['observed'] = {k: event[k] for k in ('summary', 'colorId')
                        if isinstance(event.get(k), str) and event[k].strip()}
    if event.get('etag'):
        plan['etag'] = event['etag']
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


def reserve_intent(db, key, relation, target):
    """Keep a refused change bound to its original target across retries."""
    operation = db.execute(f"SELECT json_extract(plan, '$.operation') FROM operations WHERE {KEY}",
                           target).fetchone()
    if operation:
        if relation == 'dependsOn' and operation[0] != 'update':
            return
    elif not db.execute(f'SELECT 1 FROM calendar_intents WHERE {KEY}', target).fetchone():
        # A refused predecessor has only an intent. A missing reference has neither.
        return
    db.execute('INSERT OR IGNORE INTO calendar_intents VALUES (?,?,?,?,?,?,?)',
               (*key, relation, *target[2:]))


def dependency_error(db, key, item, *, reserve=False):
    """Check the vacated slot under the same write lock as the new receipt."""
    if item['operation'] != 'create':
        return 'invalid_dependency'
    try:
        dependency = (*key[:-1], identifier(item['dependsOn']))
    except ValueError:
        return 'invalid_dependency'
    if reserve:
        reserve_intent(db, key, 'dependsOn', dependency)
    verified = db.execute(f"SELECT plan FROM operations WHERE {KEY} AND status='verified'",
                          dependency).fetchone()
    if not verified or db.execute(f'SELECT 1 FROM calendar_links WHERE {KEY}', dependency).fetchone():
        return 'unverified_dependency'
    plan = json.loads(verified[0])
    if plan['operation'] != 'update' or plan['original'] != interval(item):
        return 'slot_not_freed'
    original, moved = plan['original'], plan['fields']
    if (instant(moved['start']) < instant(original['end'])
            and instant(original['start']) < instant(moved['end'])):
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
    rows = db.execute("""SELECT item, plan FROM operations WHERE owner=? AND calendar=? AND request=?
                         AND status='verified' AND json_extract(plan, '$.operation')='update'""", key[:3])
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


@dataclass
class Group:
    members: list
    revision: int = 0
    conflicts: str = '[]'
    approved: bool = False
    id: int | None = None

    def expired(self, now):
        return any(not 0 <= now - m.touched < TTL for m in self.members)

    def save(self, db):
        self.revision += 1
        data = self.revision, self.conflicts, self.approved
        if self.id is None:
            self.id = db.execute('INSERT INTO calendar_groups VALUES (NULL,?,?,?)', data).lastrowid
        else:
            db.execute('UPDATE calendar_groups SET revision=?, conflicts=?, approved=? WHERE id=?',
                       (*data, self.id))

    def stale_target(self, db, now):
        # Only called after checking the supplied revision. A late reply must
        # never revoke consent for a newer plan.
        if self.id is None:
            return {'status': 'stale'}
        pending = next((m for m in self.members if m.status == 'staged'), None)
        if pending:
            if self.approved and not self.pending_conflicts(self.conflicts):
                # The original consent may have been requested by a now
                # verified member. Reconfirm this interrupted plan once.
                pending.plan['ask'] = True
                db.execute(f'UPDATE operations SET plan=? WHERE {KEY}', (json.dumps(pending.plan), *pending.key))
            self.approved = False
            self.save(db)
        return self.response(now, 'stale')

    def pending_conflicts(self, encoded):
        pending = [m.ref for m in self.members if m.status in ('staged', 'unknown')]
        return [pair for pair in json.loads(encoded) if pair[0] in pending or pair[1] in pending]

    def response(self, now, status=None):
        windows = [window for _, _, window in self.pending_conflicts(self.conflicts)]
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
        parts = []
        for m in self.members:
            if m.status == 'failed' and 'previousVerifiedTitle' in m.plan:
                parts.append(f"Проверено — {m.plan['previousVerifiedTitle']} {times(m.plan['original'])}")
            parts.append(f'{labels[m.status]} — {m.title} {times(m.fields)}')
        if state == 'confirm':
            if windows:
                parts.append('Пересечение ' + ', '.join(map(times, windows)))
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


def times(window):
    start, end = instant(window['start']), instant(window['end'])
    fmt = '%H:%M' if start.date() == end.date() else '%d.%m %H:%M'
    return f'{start:{fmt}}–{end:{fmt}}'


def overlap(a, b):
    start, end = max(a['start'], b['start']), min(a['end'], b['end'])
    if start < end:
        return dict(start=start, end=end)


def current_target(db, member, event, window):
    """A fresh snapshot must still identify the event and the choice we planned for."""
    plan, scope = member.plan, member.key[:2]
    if not matches_identity(plan, event):
        return False
    if member.status == 'verified':
        saved = event_choice(db, scope, plan)
        return (not pending_change(db, scope, plan, event, linked=True)
                and bind_identity(db, scope, plan, confirming=True)
                and (classification(saved) if saved else None) == plan.get('classification')
                and matches_result(plan, event) and not partial_evidence(plan, event))
    if confirmation_error(db, scope, plan, event):
        return False
    return (window == plan['original']
            and (not plan.get('etag') or event.get('etag') == plan['etag'])
            and plan.get('observed', {}).items() <= event.items()
            and plan.get('private', {}).items() <= private_properties(event).items()
            and plan_marker(plan) == private_properties(event).get('pantheonRequest'))


def snapshot_conflicts(db, members, events):
    """Bind consent to the exact overlapping pairs, even for equal overlap windows."""
    if not isinstance(events, list):
        return None
    busy = {}
    for event in events:
        try:
            key = identifier(event['id'])
            if key in busy:
                return None
            if event.get('status') != 'cancelled':
                busy[key] = event, interval(event)
        except (KeyError, TypeError, ValueError, OverflowError):
            # An unreadable snapshot must revoke consent in this transaction.
            return None

    final = []
    for m in members:
        target = m.fields.get('eventId')
        if m.status == 'unknown' and m.plan['operation'] == 'create':
            # A create may appear in the snapshot before its readback. Count
            # it once, without recording an ID or settling the receipt.
            marker = plan_marker(m.plan)
            matches = [event for event in events if event.get('status') != 'cancelled'
                       and private_properties(event).get('pantheonRequest') == marker]
            if marker and len(matches) == 1 and matches_identity(m.plan, matches[0]):
                target = matches[0]['id']
        if target:
            current, window = busy.pop(target, (None, None))
            # An issued write may have taken effect. Readback gates all further writes.
            if m.status != 'unknown' and not current_target(db, m, current, window):
                return None
        final.append((m.ref, interval(m.fields)))

    conflicts = []
    external = [([key, window], window) for key, (_, window) in sorted(busy.items())]
    for i, (ref, a) in enumerate(final):
        for other, b in final[i + 1:] + external:
            if window := overlap(a, b):
                conflicts.append((ref, other, window))
    return json.dumps(conflicts)


def find_group(db, key, *, inspect=False):
    link = db.execute(f'SELECT group_id, position FROM calendar_links WHERE {KEY}', key).fetchone()
    if link and link[1] is None and not inspect:
        return None, None
    if link and link[1] is not None:
        group_id, position = link
        revision, conflicts, approved = db.execute(
            'SELECT revision, conflicts, approved FROM calendar_groups WHERE id=?', (group_id,)).fetchone()
        rows = db.execute("""SELECT request, item, status, plan, touched FROM operations
                             JOIN calendar_links USING(owner,calendar,request,item)
                             WHERE owner=? AND calendar=? AND group_id=? AND position IS NOT NULL
                             ORDER BY position""", (*key[:2], group_id))
        members = [Member((*key[:2], req, part), state, json.loads(plan), touched)
                   for req, part, state, plan, touched in rows]
        return Group(members, revision, conflicts, approved, group_id), position

    # An immediate single can already be in flight when the next turn arrives.
    row = db.execute(f'SELECT status, plan, touched FROM operations WHERE {KEY}', key).fetchone()
    if not row or row[0] not in ('verified', 'unknown', 'failed', 'confirm'):
        return None, None
    status, encoded, touched = row
    plan = json.loads(encoded)
    if plan['operation'] == 'delete':
        return None, None
    if status == 'confirm':
        if any(proposal_dependencies(db, key, plan)):
            return None, None
        status, plan['ask'] = 'staged', True
    return Group([Member(key, status, plan, touched)], plan.get('revision', 0)), 0


def linked_request(db, key, item, now, existing):
    action = item['action']
    if action == 'stage' and existing:
        group, _ = find_group(db, key)
        return group.response(now) if group else {'status': existing[0]}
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
        if (action == 'stage' and item.get('operation') in ('create', 'update')
                and type(item.get('revision')) is int and item['revision'] >= 0):
            reserve_intent(db, key, 'replaces' if replacing else 'related', target)
        group, pos = find_group(db, target, inspect=action == 'inspect')
        if not group:
            return UNKNOWN
        member = group.members[pos]
        revision_matches = type(item.get('revision')) is int and item['revision'] == group.revision
        if action == 'inspect' or (replacing and member.status == 'unknown'
                                   and (not revision_matches or group.expired(now))):
            return group.response(now)
        if action == 'settle':
            if member.status != 'unknown' and not (member.status == 'verified' and 'classification' in member.plan):
                return group.response(now)
            result = resolve(db, member.key, item, now, member.status, member.plan)
            status = result.pop('status')
            if member.status == 'unknown' and status != 'unknown':
                member.status = status
                member.touched = now
                if group.id is not None:
                    group.save(db)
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

    if action == 'stage':
        return stage(db, group, member, key, item, now)
    return advance(db, group, item, now)


def stage(db, group, member, key, item, now):
    replacing = 'replaces' in item
    # Check the approved targets before preparation can ask for clarification
    # or refuse a replacement. Only a current revision reaches this point.
    if group.approved and any(m.status == 'staged' for m in group.members):
        if snapshot_conflicts(db, group.members, item.get('events')) is None:
            return group.stale_target(db, now)
        if replacing and member.status != 'unknown' and item.get('operation') == 'update':
            event = item.get('event')
            if not matches_identity(member.plan, event) or event.get('status') == 'cancelled':
                return group.stale_target(db, now)
    if replacing and member.status == 'unknown':
        return group.response(now)
    if item.get('operation') not in ('create', 'update'):
        return UNKNOWN
    scope = key[:2]
    plan = prepare(db, scope, item)
    if 'ask' in plan:
        return plan
    blocked = pending_change(db, scope, plan, item.get('event'), linked=True)
    if blocked:
        return blocked
    if plan['operation'] == 'update':
        plan['originalChoice'] = event_choice(db, scope, plan)
    if item.get('ask'):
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
    conflicts = snapshot_conflicts(db, members, item.get('events'))
    if conflicts is None:
        return group.stale_target(db, now)

    single = member and group.id is None
    group.members = members
    group.conflicts, group.approved = conflicts, False
    group.save(db)
    if single:
        db.execute('INSERT INTO calendar_links VALUES (?,?,?,?,?,0)', (*member.key, group.id))
        if member.status == 'staged':
            db.execute(f"UPDATE operations SET status='staged', plan=? WHERE {KEY}",
                       (json.dumps(member.plan), *member.key))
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


def advance(db, group, item, now):
    # Consume exactly one permission. A changed conflict invalidates the shown
    # revision, including when approved was supplied on this very call.
    answer = group.response(now)
    if group.id is None or answer['status'] not in ('staged', 'confirm'):
        return answer
    conflicts = snapshot_conflicts(db, group.members, item.get('events'))
    if conflicts is None:
        return group.stale_target(db, now)
    if group.pending_conflicts(conflicts) != group.pending_conflicts(group.conflicts):
        group.conflicts, group.approved = conflicts, False
        group.save(db)
        return group.response(now)
    if answer['status'] == 'confirm':
        if item.get('approved') is not True:
            return answer
        group.approved = True
    write = next_write(group.members)
    if write is None:
        answer = group.response(now, 'blocked')
        answer['summary'] += '. Нет свободного интервала для первого изменения'
        return answer
    write.status, write.touched = 'unknown', now
    db.execute(f"UPDATE operations SET status='unknown', touched=? WHERE {KEY}", (now, *write.key))
    group.save(db)
    return dict(group.response(now, 'ready'), operation=write.plan['operation'], **ready(write.plan))


def request(db, item, now):
    scope = identifier(item['owner']), identifier(item['calendar'])
    action = item['action']
    with db:
        db.execute('BEGIN IMMEDIATE')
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
        # Append once per instruction. Replaying an earlier save cannot make it newest.
        db.execute('''CREATE TABLE IF NOT EXISTS project_rules (
            sequence INTEGER PRIMARY KEY, owner TEXT, calendar TEXT, request TEXT, item TEXT,
            project TEXT, choice TEXT, UNIQUE(owner, calendar, request, item))''')
        db.execute('''CREATE INDEX IF NOT EXISTS project_history
                      ON project_rules(owner, calendar, project, sequence)''')
        db.execute('''CREATE TABLE IF NOT EXISTS event_categories (
            owner TEXT, calendar TEXT, event TEXT, series TEXT, choice TEXT,
            PRIMARY KEY(owner, calendar, event, series))''')
        if action == 'context':
            rows = db.execute('''SELECT request, item, status, plan FROM operations
                                WHERE owner=? AND calendar=? AND touched>? AND touched<=?
                                  AND status != 'cancelled'
                                ORDER BY touched DESC, rowid DESC''', (*scope, now - TTL, now)).fetchall()
            if not rows:
                return {'ask': 'target'}
            pending = [row for row in rows if row[2] == 'confirm']
            if len(pending) > 1 or (pending and rows[0] != pending[0]):
                return {'ask': 'target'}
            source, part, state, encoded = rows[0]
            if db.execute(f'SELECT 1 FROM calendar_links WHERE {KEY}', (*scope, source, part)).fetchone():
                return {'ask': 'target'}
            if state == 'verified' and any(row[0] == source for row in rows[1:]):
                return {'ask': 'target'}
            plan = json.loads(encoded)
            if state not in ('confirm', 'verified') or (state == 'verified' and plan['operation'] == 'delete'):
                return {'ask': 'target'}
            return {'request': source, 'item': part, 'status': state, 'target': plan['fields'],
                    'revision': plan.get('revision', 0)}
        key = (*scope, identifier(item['request']), identifier(item['item']))
        row = db.execute(f'SELECT status, plan, touched FROM operations WHERE {KEY}', key).fetchone()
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
        if action in ('stage', 'advance', 'inspect', 'settle'):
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
            if 'dependsOn' in item:
                reason = dependency_error(db, key, item, reserve=True)
                if reason:
                    return {'status': 'skipped', 'reason': reason}
            plan = prepare(db, scope, item)
            if 'ask' in plan:
                return plan
            if 'dependsOn' in item or (plan['operation'] == 'create' and item.get('ask')):
                # An explicit null distinguishes an independent proposal from a legacy one.
                plan['dependsOn'] = item.get('dependsOn')
            blocked = pending_change(db, scope, plan, item.get('event'))
            if blocked:
                return blocked
            state = 'confirm' if item.get('ask') else 'unknown'
            if state == 'confirm' and plan['operation'] == 'update':
                plan['originalChoice'] = event_choice(db, scope, plan)
            db.execute('INSERT INTO operations VALUES (?,?,?,?,?,?,?)', (*key, state, json.dumps(plan), now))
            if state == 'confirm':
                return {'status': state, 'proposal': plan['fields']}
            return ready(plan)

        status, encoded, touched = row
        plan = json.loads(encoded)
        fields = plan['fields']
        fresh = 0 <= now - touched < TTL
        revision = item.get('revision', 0)
        revision_matches = type(revision) is int and revision == plan.get('revision', 0)
        if action in ('confirm', 'cancel') and status == 'confirm' and fresh:
            if not revision_matches:
                return {'ask': 'confirmation'}
            if action == 'confirm':
                for dependency in proposal_dependencies(db, key, plan):
                    reason = dependency_error(db, key, {**plan, **fields, 'dependsOn': dependency})
                    if reason:
                        return {'status': 'skipped', 'reason': reason}
                blocked = confirmation_error(db, scope, plan)
                if blocked:
                    return blocked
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
                    group.save(db)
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state-dir', type=Path, required=True)
    root = parser.parse_args().state_dir
    try:
        os.umask(0o077)
        if not root.is_absolute():
            raise ValueError('absolute state directory required')
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = root / 'calendar.sqlite'
        for entry, kind in [(root, stat.S_ISDIR), (path, stat.S_ISREG)]:
            if entry == path and not os.path.lexists(entry):
                continue
            info = entry.lstat()
            if (not kind(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077
                    or (entry == path and info.st_nlink != 1)):
                raise ValueError('private state required')
        db = sqlite3.connect(path)
        try:
            result = request(db, json.load(sys.stdin), int(time.time()))
        finally:
            db.close()
    except (OSError, sqlite3.Error, KeyError, TypeError, ValueError, AttributeError, OverflowError):
        print('{"status":"unknown","error":"invalid request or unavailable state"}')
        return 2
    print(json.dumps(result, ensure_ascii=False))
