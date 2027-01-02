"""Managed calendar receipts. All decisions run inside calendar_context's immediate transaction."""
import json
import uuid

if __package__:
    from .calendar_series import DAYS, instance_matches, next_window, normalized_fields, plan_schedule, series_matches
else:
    from calendar_series import DAYS, instance_matches, next_window, normalized_fields, plan_schedule, series_matches

TTL = 15 * 60
UNKNOWN = {'status': 'unknown'}
QUESTION_TOO_LONG = {'status': 'confirm', 'questionStatus': 'not_submitted', 'reason': 'question_too_long'}
SOURCE = 'owner=? AND calendar=? AND request=?'
KEY = SOURCE + ' AND item=?'
WEEKDAYS = dict(zip(DAYS, ('пн', 'вт', 'ср', 'чт', 'пт', 'сб', 'вс')))


def valid_instruction(value, account):
    # SQLite reserves IDs as text. Numeric ordering must use the same identity.
    try:
        number = int(value)
    except ValueError:
        return account is None  # Local instructions may have opaque names.
    return number > 0 and value == str(number)


def later(current, previous, account):
    if not valid_instruction(current, account) or not valid_instruction(previous, account):
        return False
    if current.isdecimal() and previous.isdecimal():
        return int(current) > int(previous)
    return current != previous


def reserved(db, source):
    return db.execute(f"""SELECT 1 FROM operations WHERE {SOURCE}
                         AND json_extract(plan,'$.receiptRef') IS NOT NULL""", source).fetchone()


def telegram_reserved(db, source, account, *, managed_only=False):
    # A weekday cancellation can select a standalone question or a managed
    # occurrence. Both spend the same instruction across all calendars.
    return account is not None and db.execute(
        """SELECT 1 FROM operations LEFT JOIN questions USING (owner, calendar, request, item)
           WHERE owner=? AND request=? AND coalesce(account,json_extract(plan,'$.telegramAccount'))=?
           AND (NOT ? OR json_extract(plan,'$.receiptRef') IS NOT NULL)""",
        (source[0], source[2], account, managed_only)).fetchone()


def protected(db, scope, target, parent=None, marker=None):
    """No ordinary grant may target a managed master, instance or unresolved marker."""
    if not all(value is None or isinstance(value, str) for value in (target, parent, marker)):
        return True
    return db.execute("""SELECT 1 FROM operations WHERE owner=? AND calendar=?
                         AND json_extract(plan,'$.receiptRef') IS NOT NULL AND (
                             json_extract(plan,'$.eventId') IN (?,?) OR
                             json_extract(plan,'$.fields.eventId')=? OR
                             json_extract(plan,'$.readbackId') IN (?,?) OR
                             json_extract(plan,'$.marker.pantheonRequest')=?) LIMIT 1""",
                      (*scope, target, parent, target, target, parent, marker)).fetchone()


def matches_parent(db, scope, parent, private):
    row = db.execute("""SELECT json_extract(plan,'$.marker.pantheonRequest') FROM operations
                        WHERE owner=? AND calendar=? AND status='verified'
                          AND json_extract(plan,'$.operation')='series' AND json_extract(plan,'$.eventId')=?""",
                     (*scope, parent)).fetchone()
    return row and private.get('pantheonRequest', row[0]) == row[0]


def series_fields(plan):
    return dict(plan['rule']['fields'], extendedProperties={'private': plan['marker']})


def receipt(status, plan, touched, now):
    """Only a fresh confirmation can release fields. Readbacks never renew it."""
    if status == 'confirm' and not 0 <= now - touched < TTL:
        status = 'expired'
    answer = dict(status=status, receiptRef=plan['receiptRef'])
    if status == 'unknown':
        answer['lookup'] = plan['marker'] if plan['operation'] == 'series' else plan['fields']
    if status == 'verified':
        answer['eventId'] = plan['eventId']
    return answer


def saved_rules(db, source):
    rows = db.execute(f'SELECT status, plan, touched FROM operations WHERE {SOURCE} ORDER BY rowid', source)
    return [(status, json.loads(encoded), touched) for status, encoded, touched in rows]


def preview(rows, now):
    shown = []
    for status, plan, touched in rows:
        metadata = {k: v for k, v in plan['rule'].items() if k != 'fields'}
        shown.append({**metadata, **receipt(status, plan, touched, now)})
    states = {rule['status'] for rule in shown}
    return dict(status=states.pop() if len(states) == 1 else 'partial',
                preview=dict(rows[0][1]['preview'], rules=shown))


def question(summary, rules, snapshot, times):
    lines = [f"«{summary['summary']}», {summary['startDate']} — {summary['through']} ({summary['timeZone']})."]
    for rule in rules:
        days = ', '.join(WEEKDAYS[day] for day in rule['days'])
        skips = ', '.join(rule['skipped']) or 'нет'
        lines.append(f"{days} {rule['start']}–{rule['end']}. Первая встреча {rule['first']}, "
                     f"последняя {rule['last']}. Пропуски — {skips}.")
    sources = ', '.join(f'{year} — {source}' for year, source in summary['sources'].items())
    conflicts = ', '.join(f"«{event['summary']}» {times(event)}" for event in snapshot['conflicts'])
    lines.extend([f'Производственный календарь РФ — {sources}.', f'Пересечения — {conflicts or "нет"}.',
                  'Добавить все серии?'])
    return '\n'.join(lines)


def propose(db, source, item, now, account, snapshot, times):
    summary = plan_schedule(item)
    if 'ask' in summary:
        return summary
    if not valid_instruction(source[2], account):
        return {'ask': 'schedule'}
    if account is not None and snapshot is None:
        return {'ask': 'confirmation'}
    rules = summary.pop('rules')
    if db.execute(f'SELECT 1 FROM project_rules WHERE {SOURCE}', source).fetchone():
        return {'ask': 'schedule'}
    saved = saved_rules(db, source)
    if saved:
        if (len(saved) != len(rules) or any(
                plan['operation'] != 'series' or plan.get('telegramAccount') != account
                or plan['preview'] != summary or plan['rule'] != rule
                for (_, plan, _), rule in zip(saved, rules))):
            return {'ask': 'schedule'}
        if saved[0][1].get('questionTooLong'):
            return QUESTION_TOO_LONG
        return preview(saved, now)

    if telegram_reserved(db, source, account, managed_only=True):
        return {'ask': 'schedule'}
    prompt = question(summary, rules, snapshot, times) if account is not None else None
    # Match JavaScript string.length. Even the preview can exceed the CLI buffer.
    too_long = prompt is not None and len(prompt.encode('utf-16-le')) > 4096 * 2
    for rule in rules:
        plan = dict(operation='series', preview=summary, rule=rule, receiptRef=uuid.uuid4().hex,
                    marker={'pantheonRequest': uuid.uuid4().hex}, telegramAccount=account)
        if too_long:
            # Freeze the decision with the instruction, even if replay supplies fewer conflicts.
            plan['questionTooLong'] = True
        db.execute('INSERT INTO operations VALUES (?,?,?,?,?,?,?)',
                   (*source, rule['item'], 'confirm', json.dumps(plan), now))
        saved.append(('confirm', plan, now))
    if too_long:
        return QUESTION_TOO_LONG
    result = preview(saved, now)
    if prompt is not None:
        # One question covers the entire frozen set. Share the unique Telegram
        # message namespace with ordinary questions, anchored on the first rule.
        result['question'] = prompt
        evidence = dict(question=prompt, snapshot=snapshot)
        db.execute('INSERT INTO questions VALUES (?,?,?,?,?,0,?,NULL)',
                   (*source, rules[0]['item'], account, json.dumps(evidence)))
    return result


def bind(db, source, item, now, account, question_id):
    if account is None or not later(question_id, source[2], account):
        return {'ask': 'confirmation'}
    bound = db.execute(f"""UPDATE OR IGNORE questions SET question_id=?
                           WHERE {SOURCE} AND account=? AND question_id IS NULL
                             AND json_extract(evidence,'$.question')=?
                             AND EXISTS (SELECT 1 FROM operations WHERE {SOURCE}
                                 AND json_extract(plan,'$.operation')='series'
                                 AND status='confirm' AND touched>? AND touched<=?)""",
                       (question_id, *source, account, item.get('question'), *source, now - TTL, now))
    return {'status': 'bound'} if bound.rowcount else {'ask': 'confirmation'}


def reply(db, source, item, now, shown, snapshot):
    telegram = item['telegram']
    account = telegram['account']
    if telegram['question'] != shown['question']:
        return {'ask': 'confirmation'}
    if item['action'] == 'context' and 'item' not in item and 'receiptRef' not in item:
        return preview(saved_rules(db, source), now)
    if item['action'] not in ('confirm_rule', 'status', 'resolve') or 'item' not in item:
        return {'ask': 'target'}
    if item['action'] == 'confirm_rule' and not later(item['request'], telegram['replyTo'], account):
        return {'ask': 'confirmation'}
    key = (*source[:2], item['request'], item['item'])
    return referenced_action(db, key, item, now, account, bound=source[2],
                             unchanged=snapshot == shown['snapshot'])


def by_reference(db, scope, ref, account):
    if not isinstance(ref, str) or not ref:
        return None
    return db.execute("""SELECT request, item, status, plan, touched FROM operations
                         WHERE owner=? AND calendar=? AND json_extract(plan,'$.receiptRef')=?
                           AND json_extract(plan,'$.telegramAccount') IS ?""",
                      (*scope, ref, account)).fetchone()


def valid_event(event, calendar):
    return (isinstance(event, dict) and event.get('calendarId', calendar) == calendar
            and event.get('calendar', calendar) == calendar and 'error' not in event
            and 'rejected' not in event and not event.get('failed'))


def prepare_occurrence(db, key, item, now, account):
    if item.get('scope') != 'occurrence' or item.get('operation') != 'delete':
        return {'ask': 'scope'}
    # Reserve the instruction, not just its item or the slot computed from asOf.
    prior = db.execute(f'SELECT status, plan, touched FROM operations WHERE {KEY}', key).fetchone()
    if prior:
        status, encoded, touched = prior
        plan = json.loads(encoded)
        if (plan['operation'] == 'occurrence' and plan.get('telegramAccount') == account
                and plan.get('seriesRef', item.get('seriesRef')) == item.get('seriesRef')):
            return receipt(status, plan, touched, now)
        return {'ask': 'target'}
    if db.execute(f'''SELECT 1 FROM operations WHERE {SOURCE}
                      UNION ALL SELECT 1 FROM project_rules WHERE {SOURCE}''', key[:3] * 2).fetchone():
        return {'ask': 'target'}
    if telegram_reserved(db, key[:3], account):
        return {'ask': 'target'}
    event = item.get('event')
    parent = by_reference(db, key[:2], item.get('seriesRef'), account)
    if not parent or parent[2] != 'verified' or not valid_event(event, key[1]):
        return {'ask': 'target'}
    series = json.loads(parent[3])
    if (series['operation'] != 'series' or not later(key[2], parent[0], account)
            or not later(key[2], series.get('confirmedBy', parent[0]), account)):
        return {'ask': 'target'}
    try:
        window = next_window(series['rule'], item['weekday'], item['asOf'])
        fields = dict(eventId=event['id'])
        plan = dict(operation='occurrence', series=series['eventId'], original=window,
                    fields=fields, receiptRef=uuid.uuid4().hex, telegramAccount=account,
                    seriesRef=item['seriesRef'], marker=series['marker'])
        if not window or not instance_matches(plan, event, cancelled=False):
            return {'ask': 'target'}
    except (KeyError, TypeError, ValueError, OverflowError):
        return {'ask': 'target'}
    # An ordinary question prepared before the master was known blocks only
    # while fresh. Unknown and verified writes never age out.
    prior = db.execute("""SELECT 1 FROM operations WHERE owner=? AND calendar=?
                        AND (status IN ('unknown','verified') OR
                             (status='confirm' AND touched>? AND touched<=?))
                        AND (json_extract(plan,'$.eventId')=? OR json_extract(plan,'$.readbackId')=? OR
                             json_extract(plan,'$.fields.eventId')=? OR
                             (json_extract(plan,'$.series')=? AND json_extract(plan,'$.original.start')=?))""",
                       (*key[:2], now - TTL, now, event['id'], event['id'], event['id'],
                        plan['series'], window['start'])).fetchone()
    if prior:
        return UNKNOWN
    db.execute('INSERT INTO operations VALUES (?,?,?,?,?,?,?)', (*key, 'unknown', json.dumps(plan), now))
    return dict(status='ready', fields=fields, receiptRef=plan['receiptRef'])


def readback(db, scope, plan, item):
    if 'error' in item or 'event' in item:
        return 'unknown'
    if item.get('rejected') is True and 'events' not in item and 'readbackId' not in plan:
        return 'failed'
    events = item.get('events')
    if 'rejected' in item or not isinstance(events, list) or len(events) != 1:
        return 'unknown'
    event = events[0]
    if not valid_event(event, scope[1]):
        return 'unknown'
    if plan['operation'] == 'series':
        target = event.get('id')
        if not isinstance(target, str) or not target.strip() or len(target) > 256:
            return 'unknown'
        if db.execute("""SELECT 1 FROM operations WHERE owner=? AND calendar=?
                       AND status IN ('unknown','verified') AND json_extract(plan,'$.receiptRef') IS NOT ? AND (
                           json_extract(plan,'$.eventId')=? OR json_extract(plan,'$.fields.eventId')=?
                           OR json_extract(plan,'$.readbackId')=?)""",
                      (*scope, plan['receiptRef'], target, target, target)).fetchone():
            return 'unknown'
        if plan.get('readbackId', target) != target:
            return 'unknown'
        if not series_matches(series_fields(plan), event):
            # A matching marker on a master still identifies a possible write
            # even if its reported times, summary or exclusions are wrong.
            properties = event.get('extendedProperties')
            private = properties.get('private') if isinstance(properties, dict) else None
            if (isinstance(private, dict) and private.get('pantheonRequest') == plan['marker']['pantheonRequest']
                    and 'recurringEventId' not in event and 'originalStartTime' not in event):
                plan['readbackId'] = target
            return 'unknown'
    elif not instance_matches(plan, event, cancelled=True):
        return 'unknown'
    plan['eventId'] = event['id']
    plan.pop('readbackId', None)
    return 'verified'


def referenced_action(db, key, item, now, account, *, bound=None, unchanged=True):
    row = by_reference(db, key[:2], item.get('receiptRef'), account)
    if not row or row[1] != key[3] or (bound is not None and row[0] != bound):
        return UNKNOWN
    source, part, status, encoded, touched = row
    original = (*key[:2], source, part)
    plan = json.loads(encoded)
    answer = receipt(status, plan, touched, now)
    if item['action'] == 'confirm_rule' and plan['operation'] == 'series':
        if not later(key[2], source, account):
            return {'ask': 'confirmation'}
        if not unchanged:
            db.execute(f"""UPDATE operations SET status='stale' WHERE {SOURCE}
                           AND status='confirm' AND touched>? AND touched<=?""",
                       (*original[:3], now - TTL, now))
            return {'ask': 'confirmation'}
        if answer['status'] != 'confirm':
            return answer
        # A second instruction cannot settle an earlier lost write. Reconcile
        # that master by marker before permitting another identical rule.
        pending = db.execute("""SELECT plan FROM operations WHERE owner=? AND calendar=?
                                AND status='unknown' AND json_extract(plan,'$.operation')='series'""", key[:2])
        proposed = normalized_fields(plan['rule']['fields'])
        if any(normalized_fields(json.loads(encoded)['rule']['fields']) == proposed for encoded, in pending):
            return {'ask': 'confirmation'}
        plan['confirmedBy'] = key[2]
        db.execute(f"UPDATE operations SET status='unknown', plan=?, touched=? WHERE {KEY}",
                   (json.dumps(plan), now, *original))
        return dict(status='ready', fields=series_fields(plan), receiptRef=plan['receiptRef'])
    if item['action'] == 'resolve' and status == 'unknown':
        status = readback(db, key[:2], plan, item)
        db.execute(f'UPDATE operations SET status=?, plan=?, touched=? WHERE {KEY}',
                   (status, json.dumps(plan), now, *original))
        return receipt(status, plan, now, now)
    return answer
