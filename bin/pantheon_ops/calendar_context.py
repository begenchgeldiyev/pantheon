"""Local owner calendar intent receipts. This module never executes a calendar call."""
import argparse
from dataclasses import dataclass
import datetime as dt
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
import time
import uuid
from zoneinfo import ZoneInfo

ZONE = ZoneInfo('Asia/Tomsk')
TTL = 15 * 60
UNKNOWN = {'status': 'unknown'}
KEY = 'owner=? AND calendar=? AND request=? AND item=?'


def identifier(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise ValueError('invalid identifier')
    return value


def instant(value):
    if isinstance(value, dict):
        value = value['dateTime']
    parsed = dt.datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError('offset required')
    return parsed.astimezone(ZONE)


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


def prepare(item):
    operation = item['operation']
    if operation == 'create':
        fields = {**interval(item), 'summary': identifier(item['summary']),
                  'extendedProperties': {'private': {'pantheonRequest': uuid.uuid4().hex}}}
        return {'operation': operation, 'fields': fields}
    if operation not in ('update', 'delete'):
        raise ValueError('unsupported operation')
    event = item.get('event')
    if not isinstance(event, dict) or not event.get('id') or event.get('status') == 'cancelled':
        return {'ask': 'target'}
    target = identifier(event['id'])
    series = event.get('recurringEventId')
    if (event.get('recurrence') or series == target or (event.get('originalStartTime') and not series)
            or item.get('scope') != ('occurrence' if series else None)):
        return {'ask': 'scope'}
    fields = {'eventId': target}
    original = interval(event)
    if operation == 'update':
        if item.get('change') == 'after':
            raise ValueError('use followup then create')
        fields.update(change_window(original, item) if 'change' in item else interval(item))
    return {'operation': operation, 'fields': fields, 'original': original, 'series': series,
            'title': event.get('summary'), 'etag': event.get('etag')}


def matches(plan, event):
    """A title or times alone never identify a recovered calendar write."""
    fields = plan['fields']
    if not isinstance(event, dict) or not event.get('id') or event.get('recurrence'):
        return False
    if plan['operation'] == 'create':
        private = event.get('extendedProperties', {}).get('private', {})
        if not fields['extendedProperties']['private'].items() <= private.items() or event.get('summary') != fields['summary']:
            return False
    elif event['id'] != fields['eventId']:
        return False
    if event.get('recurringEventId') != plan.get('series'):
        return False
    if plan['operation'] == 'delete':
        return event.get('status') == 'cancelled'
    return event.get('status') != 'cancelled' and interval(event).items() <= fields.items()


def dependency_error(db, key, item):
    """Check the vacated slot under the same write lock as the new receipt."""
    if item['operation'] != 'create':
        return 'invalid_dependency'
    try:
        dependency = (*key[:-1], identifier(item['dependsOn']))
    except ValueError:
        return 'invalid_dependency'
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


def lookup(fields):
    return ({'eventId': fields['eventId']} if 'eventId' in fields else
            fields['extendedProperties']['private'])


def resolve(db, key, plan, item, now):
    if item.get('rejected') is True and not item.get('event') and not item.get('error'):
        status = 'failed'
    elif not item.get('error') and not item.get('rejected') and matches(plan, item.get('event')):
        status = 'verified'
        plan['fields']['eventId'] = identifier(item['event']['id'])
    else:
        return 'unknown'
    db.execute(f'UPDATE operations SET status=?, plan=?, touched=? WHERE {KEY}',
               (status, json.dumps(plan), now, *key))
    return status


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

    def response(self, now, status=None):
        windows = [window for _, _, window in json.loads(self.conflicts)]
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
            title = m.fields.get('summary') or m.plan.get('title') or 'Событие'
            parts.append(f'{labels[m.status]} — {title} {times(m.fields)}')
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
                result['lookup'] = lookup(unknown.fields)
        return result


def times(window):
    start, end = instant(window['start']), instant(window['end'])
    fmt = '%H:%M' if start.date() == end.date() else '%d.%m %H:%M'
    return f'{start:{fmt}}–{end:{fmt}}'


def overlap(a, b):
    start, end = max(a['start'], b['start']), min(a['end'], b['end'])
    if start < end:
        return dict(start=start, end=end)


def snapshot_conflicts(members, events):
    """Bind consent to the exact overlapping pairs, even for equal overlap windows."""
    if not isinstance(events, list):
        raise ValueError('calendar snapshot required')
    busy = {}
    for event in events:
        key = identifier(event['id'])
        if key in busy:
            raise ValueError('duplicate event')
        if event.get('status') != 'cancelled':
            busy[key] = event, interval(event)

    final = []
    for m in members:
        target = m.fields.get('eventId')
        if target:
            current, window = busy.pop(target, (None, None))
            expected = interval(m.fields) if m.status == 'verified' else m.plan['original']
            # An issued write may have taken effect. Readback gates all further writes.
            if m.status != 'unknown':
                if (window != expected or current.get('recurrence')
                        or current.get('recurringEventId') != m.plan.get('series')):
                    return None
                if m.status == 'staged' and m.plan.get('etag') and current.get('etag') != m.plan['etag']:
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
        if 'dependsOn' in plan:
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
        group, pos = find_group(db, target, inspect=action == 'inspect')
        if not group:
            return UNKNOWN
        member = group.members[pos]
        if action == 'inspect' or (replacing and member.status == 'unknown'):
            return group.response(now)
        if action == 'settle':
            if member.status == 'unknown':
                member.status = resolve(db, member.key, member.plan, item, now)
                if member.status != 'unknown':
                    member.touched = now
                    if group.id is not None:
                        group.save(db)
            return group.response(now)
        if type(item.get('revision')) is not int or item['revision'] != group.revision:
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
    if item.get('operation') not in ('create', 'update'):
        return UNKNOWN
    plan = prepare(item)
    if 'ask' in plan:
        return plan
    if item.get('ask'):
        plan['ask'] = True
    new = Member(key, 'staged', plan, now)
    if replacing:
        original = interval(member.fields) if member.status == 'verified' else member.plan.get('original')
        if (new.fields.get('eventId') != member.fields.get('eventId')
                or plan.get('series') != member.plan.get('series') or plan.get('original') != original):
            return group.response(now, 'stale')
        pos = group.members.index(member)
        group.members[pos] = new
    else:
        pos = len(group.members)
        group.members.append(new)
    conflicts = snapshot_conflicts(group.members, item.get('events'))
    if conflicts is None:
        return {'status': 'stale'}

    single = member and group.id is None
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
    conflicts = snapshot_conflicts(group.members, item.get('events'))
    if conflicts is None:
        return group.response(now, 'stale')
    if conflicts != group.conflicts:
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
    return dict(group.response(now, 'ready'), operation=write.plan['operation'], fields=write.fields)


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
        if action in ('stage', 'advance', 'inspect', 'settle'):
            return linked_request(db, key, item, now, row)
        if any(k in item for k in ('related', 'replaces', 'events', 'approved')):
            return UNKNOWN
        if row and action == 'followup' and db.execute(
                f'SELECT 1 FROM calendar_links WHERE {KEY}', key).fetchone():
            return {'ask': 'target'}
        if row is None:
            if action != 'prepare':
                return UNKNOWN
            if 'dependsOn' in item:
                reason = dependency_error(db, key, item)
                if reason:
                    return {'status': 'skipped', 'reason': reason}
            plan = prepare(item)
            if 'ask' in plan:
                return plan
            if 'dependsOn' in item:
                plan['dependsOn'] = item['dependsOn']
            state = 'confirm' if item.get('ask') else 'unknown'
            db.execute('INSERT INTO operations VALUES (?,?,?,?,?,?,?)', (*key, state, json.dumps(plan), now))
            if state == 'confirm':
                return {'status': state, 'proposal': plan['fields']}
            return {'status': 'ready', 'fields': plan['fields']}

        status, encoded, touched = row
        plan = json.loads(encoded)
        fields = plan['fields']
        fresh = 0 <= now - touched < TTL
        revision = item.get('revision', 0)
        revision_matches = type(revision) is int and revision == plan.get('revision', 0)
        if action in ('confirm', 'cancel') and status == 'confirm' and fresh:
            if not revision_matches:
                return {'ask': 'confirmation'}
            if action == 'confirm' and 'dependsOn' in plan:
                reason = dependency_error(db, key, {**plan, **fields})
                if reason:
                    return {'status': 'skipped', 'reason': reason}
            status = 'cancelled' if action == 'cancel' else 'unknown'
            db.execute(f'UPDATE operations SET status=?, touched=? WHERE {KEY}', (status, now, *key))
            if status == 'cancelled':
                return {'status': status}
            return {'status': 'ready', 'fields': fields}
        if action == 'resolve' and status == 'unknown':
            status = resolve(db, key, plan, item, now)
            if status != 'unknown':
                group, _ = find_group(db, key)
                if group and group.id is not None:
                    group.save(db)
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
        answer = {'status': status}
        if status == 'unknown':
            answer['lookup'] = lookup(fields)
        return answer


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
