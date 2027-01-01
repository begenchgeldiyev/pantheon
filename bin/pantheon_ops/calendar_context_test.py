from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
from threading import Barrier
import unittest


class CalendarTest(unittest.TestCase):
    work = dict(label='work', prefix='[work]', colorId='9')
    personal = dict(label='personal', prefix='[personal]', colorId='2')
    lighthouse = dict(operation='create', project='Маяк', summary='Работа над Маяком',
                      start='2026-12-24T11:00:00+07:00', end='2026-12-24T12:00:00+07:00')

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = self.root / 'events.sqlite'
        self.ref = dict(owner='123', calendar='primary', request='msg1', item='a')
        self.event = dict(id='one', start={'dateTime': '2026-12-19T23:30:00+07:00'},
                          end={'dateTime': '2026-12-20T01:00:00+07:00'})
        self.reading = dict(id='one', summary='Чтение', start='2026-12-19T15:00:00+07:00',
                            end='2026-12-19T16:00:00+07:00')
        self.peer = dict(account='main', chat='123')

    def run_item(self, action, at=100, **values):
        from calendar_context import request
        db = sqlite3.connect(self.db)
        try:
            return request(db, {**self.ref, 'action': action, **values}, at)
        finally:
            db.close()

    def prepare(self, **overrides):
        return self.run_item('prepare', **{**dict(operation='update', event=self.event,
                            change='move', minutes=-30), **overrides})

    def prepare_mail(self, **overrides):
        mail = dict(item='mail', operation='create', summary='Разбор почты', dependsOn='a',
                    start='2026-12-19T15:00:00+07:00', end='2026-12-19T16:00:00+07:00')
        return self.run_item('prepare', **{**mail, **overrides})

    def verify_move(self, item='a', minutes=60):
        move = self.prepare(item=item, event=self.reading, minutes=minutes)
        event = {**self.reading, **move['fields']}
        self.assertEqual(self.run_item('resolve', item=item, event=event)['status'], 'verified')

    def remember(self, request='save', project='Маяк', classification=None, **values):
        result = self.run_item('remember', request=request, project=project,
                               classification=classification or self.work, **values)
        self.assertEqual(result['status'], 'remembered')
        self.assertNotIn('fields', result)

    def classified_fields(self, ready, choice, title='Работа над Маяком'):
        self.assertEqual(ready['status'], 'ready')
        self.assertEqual(ready['label'], choice['label'])
        fields = ready['fields']
        self.assertEqual(fields['summary'], choice['prefix'] + ' ' + title)
        self.assertEqual(fields['colorId'], choice['colorId'])
        return fields

    def resolve_classified(self, request, event, choice, **values):
        if 'verifiedLabel' in values:
            values['readbackToken'] = 'fixture-check'
            pending = self.run_item('resolve', request=request, event=event, readbackToken=values['readbackToken'])
            self.assertEqual(pending['labelStatus'], 'unknown')
        result = self.run_item('resolve', request=request, event=event, **values)
        self.assertEqual(result['status'], 'verified')
        self.assertEqual(result['label'], choice['label'])

    def test_project_rules_survive_days_and_stay_with_owner_calendar_and_project(self):
        self.remember()
        self.remember(item='b', project='Ветер', classification=self.personal)
        later = 100 + 5 * 86400
        for other in (dict(owner='456'), dict(calendar='other'), dict(project='Парус'),
                      dict(ambiguous=True)):
            with self.subTest(other=other):
                result = self.run_item('prepare', at=later, **{**self.lighthouse, **other})
                self.assertEqual(result, {'ask': 'category'})
        ready = self.run_item('prepare', at=later, **self.lighthouse)
        self.classified_fields(ready, self.work)
        wind = dict(self.lighthouse, project='Ветер', summary='Встреча по Ветру')
        other = self.run_item('prepare', at=later, item='b', **wind)
        self.classified_fields(other, self.personal, 'Встреча по Ветру')

    def test_saved_classification_survives_process_restart_and_repeated_moves(self):
        saved = self.run_cli('remember', request='save', project='Маяк', classification=self.work)
        self.assertEqual(saved['status'], 'remembered')
        create = dict(self.lighthouse, summary='[personal] [work] Работа над Маяком')
        event = dict(self.classified_fields(self.run_cli('prepare', **create), self.work), id='one')
        self.assertEqual(event['start'], self.lighthouse['start'])
        self.assertEqual(event['end'], self.lighthouse['end'])
        self.assertEqual(self.run_cli('resolve', event=event)['status'], 'verified')
        for request, change, end in [('shorter', 'shorten', '11:30'), ('later', 'move', '12:00')]:
            ready = self.run_cli('prepare', operation='update', request=request, event=event,
                                 change=change, minutes=30)
            fields = self.classified_fields(ready, self.work)
            self.assertEqual(fields['eventId'], 'one')
            self.assertEqual(fields['end'], f'2026-12-24T{end}:00+07:00')
            event = {**event, **fields}
            result = self.run_cli('resolve', request=request, event=event)
            self.assertEqual(result['status'], 'verified')
            self.assertEqual(result['label'], 'work')

    def test_create_replaces_project_prefix_and_verifies_clean_title(self):
        self.remember()
        create = dict(self.lighthouse, summary='[Маяк] Работа над Маяком')
        ready = self.run_item('prepare', request='create', **create)
        fields = self.classified_fields(ready, self.work)
        event = dict(fields, id='one', summary='[work] Работа над Маяком')
        self.resolve_classified('create', event, self.work)

    def test_create_only_strips_matching_project_prefix_with_a_remaining_title(self):
        self.remember(project='Северный ветер')
        for summary, title in [('[  СЕВЕРНЫЙ   ветер ] [work] [work] Смета', 'Смета'),
                               ('[Черновик] Смета', '[Черновик] Смета'),
                               ('[Северный ветер]', '[Северный ветер]')]:
            with self.subTest(summary=summary):
                create = dict(self.lighthouse, project='Северный ветер', summary=summary)
                ready = self.run_item('prepare', request=summary, **create)
                self.classified_fields(ready, self.work, title)

    def test_move_and_override_keep_bracketed_title_after_category_prefixes(self):
        self.remember()
        created = self.run_item('prepare', request='create', **self.lighthouse)
        event = dict(self.classified_fields(created, self.work), id='one')
        self.resolve_classified('create', event, self.work)
        title = '[Маяк] Обсудить смету'
        event['summary'] = '[work] ' + title
        move = self.prepare(event=event)
        moved = {**event, **self.classified_fields(move, self.work, title)}
        self.resolve_classified('msg1', moved, self.work)
        moved['summary'] = '[work] [work] ' + title
        custom = dict(self.personal, prefix='[Личное]')
        override = self.prepare(request='once', event=moved, override=custom)
        changed = {**moved, **self.classified_fields(override, custom, title)}
        self.resolve_classified('once', changed, custom)
        self.classified_fields(self.prepare(request='again', event=changed, override=self.work), self.work, title)

    def test_delete_rejects_conflicting_marker_but_accepts_sparse_cancellation(self):
        self.remember()
        created = self.run_item('prepare', request='create', **self.lighthouse)
        event = dict(self.classified_fields(created, self.work), id='one')
        self.resolve_classified('create', event, self.work)
        conflict = dict(event, extendedProperties={'private': {'pantheonRequest': 'other'}})
        self.assertEqual(self.prepare(operation='delete', event=conflict), {'ask': 'target'})
        self.assertEqual(self.prepare(operation='delete', event=event)['fields'], {'eventId': 'one'})
        wrong = self.run_item('resolve', event=dict(conflict, status='cancelled'))
        self.assertEqual(wrong, dict(status='unknown', lookup={'eventId': 'one'}))
        proposal = self.prepare(request='check', event=event, ask=True)['proposal']
        self.assertEqual(proposal['summary'], event['summary'])
        self.assertEqual(self.run_item('resolve', event=dict(id='one', status='cancelled')), {'status': 'verified'})

    def test_single_event_exception_survives_moves_without_changing_project(self):
        self.remember()
        ready = self.run_item('prepare', request='today', override=self.personal, **self.lighthouse)
        event = dict(self.classified_fields(ready, self.personal), id='one')
        self.resolve_classified('today', event, self.personal)
        for other in (dict(owner='456'), dict(calendar='other')):
            with self.subTest(other=other):
                unrelated = self.prepare(request='move', event=self.reading, **other)
                self.assertEqual(set(unrelated['fields']), {'eventId', 'start', 'end'})
        self.classified_fields(self.prepare(request='move', event=event, project='Маяк'), self.personal)
        normal = self.run_item('prepare', request='next', **self.lighthouse)
        self.classified_fields(normal, self.work)

    def test_move_requires_original_marker_before_label_check_or_slot_release(self):
        self.remember()
        created = self.run_item('prepare', request='create', **self.lighthouse)
        event = dict(self.classified_fields(created, self.work), id='one')
        self.resolve_classified('create', event, self.work)
        pending = self.prepare(event=event, minutes=60, ask=True, requireLabel=True)
        self.assertNotIn('extendedProperties', pending['proposal'])
        fields = self.classified_fields(self.run_item('confirm'), self.work)
        self.assertEqual(fields, pending['proposal'])
        moved = {**event, **fields}
        slot = dict(start=event['start'], end=event['end'])
        unknown = dict(status='unknown', lookup={'eventId': 'one'})
        for properties in ({}, {'private': {'pantheonRequest': 'other'}}, {'private': None}):
            with self.subTest(properties=properties):
                wrong = dict(moved, extendedProperties=properties)
                self.assertEqual(self.run_item('resolve', event=wrong), unknown)
                self.assertEqual(self.run_item('status'), unknown)
                self.assertEqual(self.run_item('confirm'), unknown)
                self.assertEqual(self.prepare_mail(**slot)['status'], 'skipped')
        self.assertEqual(self.run_item('resolve', event=moved)['labelStatus'], 'unknown')
        self.assertEqual(self.prepare_mail(**slot)['status'], 'skipped')
        self.resolve_classified('msg1', moved, self.work, verifiedLabel='work')
        self.assertEqual(self.prepare_mail(**slot)['status'], 'ready')
        conflict = dict(moved, extendedProperties={'private': {'pantheonRequest': 'other'}})
        self.assertEqual(self.run_item('resolve', event=conflict), unknown)
        self.assertEqual(self.prepare(request='later', event=conflict), {'ask': 'target'})
        # A partial source cannot erase a previously verified marker.
        partial = dict(moved)
        del partial['extendedProperties']
        again = self.classified_fields(self.prepare(request='later', event=partial), self.work)
        self.assertEqual(self.run_item('resolve', request='later', event={**partial, **again}), unknown)
        self.resolve_classified('later', {**moved, **again}, self.work)

    def test_first_override_requires_verified_plain_create_marker(self):
        create = self.run_item('prepare', request='create', operation='create', **self.reading)
        event = dict(create['fields'], id='one')
        self.assertEqual(self.run_item('resolve', request='create', event=event), {'status': 'verified'})
        changed = {'private': {'pantheonRequest': 'other'}}
        conflict = dict(self.reading, extendedProperties=changed)
        self.assertEqual(self.prepare(event=conflict, override=self.personal), {'ask': 'target'})

        move = self.prepare(event=self.reading, minutes=60, override=self.personal, requireLabel=True)
        fields = self.classified_fields(move, self.personal, 'Чтение')
        self.assertNotIn('extendedProperties', fields)
        unknown = dict(status='unknown', lookup={'eventId': 'one'})
        for source in (self.reading, conflict):
            with self.subTest(source=source):
                self.assertEqual(self.run_item('resolve', event={**source, **fields}), unknown)
                self.assertEqual(self.run_item('status'), unknown)
                self.assertEqual(self.prepare_mail()['reason'], 'unverified_dependency')
        moved = {**event, **fields}
        self.assertEqual(self.run_item('resolve', event=moved)['labelStatus'], 'unknown')
        self.resolve_classified('msg1', moved, self.personal, verifiedLabel='personal')
        self.assertEqual(self.prepare_mail()['status'], 'ready')

    def test_first_readback_marker_binds_partial_override_until_reconciled(self):
        for check in ('color', 'labelStatus', 'time'):
            with self.subTest(check=check):
                source = dict(self.reading, id=check)
                move = self.prepare(request=check, event=source, minutes=60,
                                    override=self.personal, requireLabel=True)
                fields = self.classified_fields(move, self.personal, 'Чтение')
                self.assertNotIn('extendedProperties', fields)
                moved = dict(fields, id=check)
                marked = dict(moved, extendedProperties={'private': {'pantheonRequest': 'original'}})
                partial = dict(marked)
                if check == 'color':
                    partial['colorId'] = '9'
                elif check == 'time':
                    partial.update(start=source['start'], end=source['end'])
                result = self.run_item('resolve', request=check, event=partial)
                self.assertEqual(result['status'], 'unknown')
                if check == 'time':
                    self.assertNotIn('time', result)
                else:
                    self.assertEqual(result['time'], 'verified')
                    self.assertEqual(result[check], 'unknown')
                conflict = dict(moved, extendedProperties={'private': {'pantheonRequest': 'other'}})
                for disputed in (moved, conflict):
                    result = self.run_item('resolve', request=check, event=disputed)
                    self.assertEqual(result, dict(status='unknown', lookup={'eventId': check}))
                    self.assertEqual(self.prepare_mail(request=check)['reason'], 'unverified_dependency')
                self.resolve_classified(check, marked, self.personal, verifiedLabel='personal')
                self.assertEqual(self.prepare_mail(request=check)['status'], 'ready')

    def test_plain_move_learns_marker_only_from_trusted_readback_before_first_override(self):
        fields = self.prepare(request='plain', event=self.reading)['fields']
        self.assertEqual(set(fields), {'eventId', 'start', 'end'})
        moved = {**self.reading, **fields}
        conflict = dict(moved, extendedProperties={'private': {'pantheonRequest': 'other'}})
        for attempt in (dict(event=dict(conflict, id='other')), dict(event=conflict, error='timeout'),
                        dict(event=dict(conflict, status='cancelled')), dict(event=conflict, rejected=True)):
            self.assertEqual(self.run_item('resolve', request='plain', **attempt)['status'], 'unknown')
        marked = dict(moved, extendedProperties={'private': {'pantheonRequest': 'original'}})
        self.assertEqual(self.run_item('resolve', request='plain', event=marked), {'status': 'verified'})
        self.assertEqual(self.prepare(event=conflict, override=self.personal), {'ask': 'target'})
        override = self.prepare(event=moved, override=self.personal)
        fields = self.classified_fields(override, self.personal, 'Чтение')
        self.assertNotIn('extendedProperties', fields)
        for disputed in (moved, conflict):
            self.assertEqual(self.run_item('resolve', event={**disputed, **fields})['status'], 'unknown')
        self.resolve_classified('msg1', {**marked, **fields}, self.personal)

    def test_pending_plain_marker_blocks_override_and_stale_confirmation(self):
        source = dict(self.reading, recurringEventId='series', originalStartTime=self.reading['start'])
        marked = dict(source, extendedProperties={'private': {'pantheonRequest': 'A'}})
        conflict = dict(source, extendedProperties={'private': {'pantheonRequest': 'B'}})
        override = dict(scope='occurrence', override=self.personal, minutes=120)
        self.assertEqual(self.prepare(request='old', event=source, ask=True, **override)['status'], 'confirm')
        plain = self.prepare(request='plain', event=source, scope='occurrence', minutes=60)
        unknown = dict(status='unknown', lookup={'eventId': 'one'})
        self.assertEqual(self.run_item('resolve', request='plain', event=marked), unknown)
        for event in (source, conflict, marked):
            with self.subTest(event=event):
                self.assertEqual(self.prepare(event=event, **override), unknown)
                self.assertEqual(self.prepare_mail()['reason'], 'unverified_dependency')
        self.assertEqual(self.run_item('confirm', request='old'), unknown)
        for i, other in enumerate([dict(owner='456'), dict(calendar='other'),
                                   dict(event=dict(conflict, id='two')),
                                   dict(event=dict(conflict, recurringEventId='other'))]):
            move = self.prepare(request=f'other-{i}', **{'event': conflict, **override, **other})
            self.assertEqual(move['status'], 'ready')
        moved = {**marked, **plain['fields']}
        self.assertEqual(self.run_item('resolve', request='plain', event=moved), {'status': 'verified'})
        self.assertEqual(self.run_item('confirm', request='old'), {'ask': 'target'})
        self.assertEqual(self.prepare(event={**conflict, **plain['fields']}, **override), {'ask': 'target'})
        fields = self.classified_fields(self.prepare(event=moved, **override), self.personal, 'Чтение')
        self.resolve_classified('msg1', {**moved, **fields}, self.personal)

    def test_plain_occurrence_binds_later_preparations_and_stale_confirmations(self):
        source = dict(self.reading, recurringEventId='series')
        marked = dict(source, extendedProperties={'private': {'pantheonRequest': 'A'}})
        override = dict(scope='occurrence', override=self.personal, minutes=60)
        self.assertEqual(self.prepare(request='old', event=marked, ask=True, **override)['status'], 'confirm')
        event = dict(marked, originalStartTime=source['start'])
        plain = self.prepare(request='plain', event=event, scope='occurrence')
        moved = {**event, **plain['fields']}
        self.assertEqual(self.run_item('resolve', request='plain', event=moved), {'status': 'verified'})
        for observed in (source, marked, dict(marked, originalStartTime=source['end']),
                         dict(source, extendedProperties={'private': {'pantheonRequest': 'B'}})):
            with self.subTest(observed=observed):
                self.assertEqual(self.prepare(event=observed, **override), {'ask': 'target'})
        self.assertEqual(self.run_item('confirm', request='old'), {'ask': 'target'})
        fields = self.classified_fields(self.prepare(event=moved, **override), self.personal, 'Чтение')
        self.resolve_classified('msg1', {**moved, **fields}, self.personal)

    def legacy_plain_create(self):
        properties = {'private': {'pantheonRequest': 'original'}}
        fields = dict(eventId='one', summary=self.reading['summary'], extendedProperties=properties,
                      start=self.reading['start'], end=self.reading['end'])
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('''CREATE TABLE operations (
                owner TEXT, calendar TEXT, request TEXT, item TEXT, status TEXT, plan TEXT, touched INTEGER,
                PRIMARY KEY(owner, calendar, request, item))''')
            db.execute('INSERT INTO operations VALUES (?,?,?,?,?,?,?)',
                       ('123', 'primary', 'create', 'a', 'verified',
                        json.dumps(dict(operation='create', fields=fields)), 100))
        return properties

    def test_legacy_unknown_move_requires_verified_create_marker(self):
        properties = self.legacy_plain_create()
        original = dict(start=self.reading['start'], end=self.reading['end'])
        fields = dict(eventId='one', start=self.reading['end'], end='2026-12-19T17:00:00+07:00')
        plan = dict(operation='update', fields=fields, original=original, series=None)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('INSERT INTO operations VALUES (?,?,?,?,?,?,?)',
                       ('123', 'primary', 'msg1', 'a', 'unknown', json.dumps(plan), 100))
        unknown = dict(status='unknown', lookup={'eventId': 'one'})
        self.assertEqual(self.prepare(request='later', event=self.reading, override=self.personal), unknown)
        moved = {**self.reading, **fields}
        for observed in (moved, dict(moved, extendedProperties={'private': {'pantheonRequest': 'B'}})):
            with self.subTest(observed=observed):
                self.assertEqual(self.run_item('resolve', event=observed), unknown)
                self.assertEqual(self.prepare_mail()['reason'], 'unverified_dependency')
        event = dict(moved, extendedProperties=properties)
        self.assertEqual(self.run_item('resolve', event=event), {'status': 'verified'})
        self.assertEqual(self.prepare_mail()['status'], 'ready')

    def test_legacy_plain_create_marker_is_scoped_and_does_not_assign_a_category(self):
        properties = self.legacy_plain_create()
        conflict = dict(self.reading, extendedProperties={'private': {'pantheonRequest': 'other'}})
        others = [dict(owner='456'), dict(calendar='other'), dict(event=dict(conflict, id='two')),
                  dict(event=dict(conflict, recurringEventId='series'), scope='occurrence')]
        for i, other in enumerate(others):
            with self.subTest(other=other):
                move = self.prepare(request=f'other-{i}', **{'event': conflict, **other})
                self.assertEqual(move['status'], 'ready')
        plain = self.prepare(event=self.reading)
        self.assertEqual(set(plain['fields']), {'eventId', 'start', 'end'})
        moved = {**self.reading, **plain['fields']}
        self.assertEqual(self.run_item('resolve', event=moved)['status'], 'unknown')
        moved['extendedProperties'] = properties
        self.assertEqual(self.run_item('resolve', event=moved), {'status': 'verified'})
        move = self.prepare(request='first', event=moved, override=self.personal)
        self.classified_fields(move, self.personal, 'Чтение')
        self.resolve_classified('first', {**moved, **move['fields']}, self.personal)

    def test_update_checks_only_observed_private_properties_without_writing_them(self):
        for item, options in [('plain', {}), ('classified', dict(override=self.personal))]:
            with self.subTest(item=item):
                private = {'source': 'provider', 'note': 'keep'}
                event = dict(self.reading, id=item, extendedProperties={'private': private})
                fields = self.prepare(item=item, event=event, **options)['fields']
                self.assertNotIn('extendedProperties', fields)
                moved = dict(fields, id=item, summary=fields.get('summary', event['summary']))
                for observed in ({}, {'source': 'provider'}, dict(private, note='changed')):
                    wrong = dict(moved, extendedProperties={'private': observed})
                    result = self.run_item('resolve', item=item, event=wrong)
                    self.assertEqual(result['status'], 'unknown')
                    self.assertEqual(result['time'], 'verified')
                    self.assertEqual(result['privateProperties'], 'unknown')
                    self.assertEqual(self.run_item('status', item=item), result)
                matched = dict(moved, extendedProperties={'private': dict(private, extra='new')})
                self.assertEqual(self.run_item('resolve', item=item, event=matched)['status'], 'verified')

    def test_existing_occurrence_marker_binds_first_override_and_later_moves(self):
        source = dict(self.reading, recurringEventId='series', originalStartTime=self.reading['start'])
        for marker in (None, '', 123):
            invalid = dict(source, extendedProperties={'private': {'pantheonRequest': marker}})
            self.assertEqual(self.prepare(event=invalid, scope='occurrence'), {'ask': 'target'})
        event = dict(source, extendedProperties={'private': {'pantheonRequest': 'original'}})
        move = self.prepare(event=event, scope='occurrence', override=self.personal)
        moved = {**event, **self.classified_fields(move, self.personal, 'Чтение')}
        wrong = dict(moved, extendedProperties={'private': {'pantheonRequest': 'other'}})
        self.assertEqual(self.run_item('resolve', event=wrong), dict(status='unknown', lookup={'eventId': 'one'}))
        self.resolve_classified('msg1', moved, self.personal)
        self.assertEqual(self.prepare(request='later', event=wrong, scope='occurrence'), {'ask': 'target'})
        self.classified_fields(self.prepare(request='later', event=moved, scope='occurrence'),
                               self.personal, 'Чтение')

    def test_new_rule_and_replayed_old_instruction_leave_existing_events_alone(self):
        self.remember()
        ready = self.run_item('prepare', request='original', **self.lighthouse)
        event = dict(self.classified_fields(ready, self.work), id='one')
        self.resolve_classified('original', event, self.work)
        self.remember(request='always', classification=self.personal)
        self.remember()
        self.classified_fields(self.run_item('prepare', request='next', **self.lighthouse), self.personal)
        self.classified_fields(self.prepare(request='move', event=event, project='Маяк'), self.work)

    def test_untracked_event_keeps_observed_title_and_color_after_rule_change(self):
        self.remember()
        self.remember(request='always', classification=self.personal)
        event = dict(self.reading, summary='Старый Маяк', colorId='5')
        fields = self.prepare(event=event, project='Маяк')['fields']
        self.assertEqual(fields, dict(eventId='one', start='2026-12-19T14:30:00+07:00',
                                      end='2026-12-19T15:30:00+07:00'))
        moved = {**event, **fields}
        for changes in (dict(summary='[personal] Старый Маяк'), dict(colorId='2')):
            with self.subTest(changes=changes):
                result = self.run_item('resolve', event={**moved, **changes})
                self.assertEqual(result['status'], 'unknown')
                self.assertEqual(result['time'], 'verified')
        self.assertEqual(self.run_item('resolve', event=moved)['status'], 'verified')

    def test_untracked_move_checks_each_observed_field_independently(self):
        for key, value, wrong, evidence in [('summary', 'Чтение', 'Другое', 'summary'),
                                             ('colorId', '5', '9', 'color')]:
            with self.subTest(key=key):
                original = dict(self.event, **{key: value})
                fields = self.prepare(item=key, event=original)['fields']
                self.assertEqual(set(fields), {'start', 'end', 'eventId'})
                moved = {**original, **fields}
                for observed in (dict(fields, id='one'), {**moved, key: wrong}):
                    partial = self.run_item('resolve', item=key, event=observed)
                    self.assertEqual(partial, {'status': 'unknown', 'time': 'verified',
                                               evidence: 'unknown', 'lookup': {'eventId': 'one'}})
                self.assertEqual(self.run_item('resolve', item=key, event=moved), {'status': 'verified'})

    def test_unresolved_override_blocks_stale_moves_only_for_this_occurrence(self):
        original = dict(self.reading, recurringEventId='series')
        first = self.prepare(event=original, scope='occurrence', override=self.work)
        work = {**original, **first['fields']}
        self.resolve_classified('msg1', work, self.work)
        pending = self.prepare(request='old', event=work, scope='occurrence', ask=True)
        self.assertEqual(pending['status'], 'confirm')
        change = self.prepare(request='today', event=work, scope='occurrence', override=self.personal)
        personal = {**work, **change['fields']}
        partial = dict(personal, colorId='9')
        self.assertEqual(self.run_item('resolve', request='today', event=partial)['color'], 'unknown')
        blocked = self.prepare(request='later', event=partial, scope='occurrence', at=5000)
        self.assertEqual(blocked['status'], 'unknown')
        self.assertNotIn('fields', blocked)
        self.assertNotIn('fields', self.run_item('confirm', request='old'))
        for i, other in enumerate([dict(owner='456'), dict(calendar='other'),
                                   dict(event=dict(partial, id='two')),
                                   dict(event=dict(partial, recurringEventId='other'))]):
            with self.subTest(other=other):
                move = self.prepare(request=f'other-{i}', scope='occurrence', **{'event': partial, **other})
                self.assertEqual(move['status'], 'ready')
        self.resolve_classified('today', personal, self.personal)
        self.assertNotIn('fields', self.run_item('confirm', request='old'))
        move = self.prepare(request='later', event=personal, scope='occurrence')
        self.classified_fields(move, self.personal, 'Чтение')

    def test_partial_create_blocks_moves_until_same_event_is_reconciled(self):
        self.remember()
        ready = self.run_item('prepare', **self.lighthouse)
        event = dict(ready['fields'], id='one')
        partial = dict(event, colorId='2')
        self.assertEqual(self.run_item('resolve', event=partial)['status'], 'unknown')
        self.assertEqual(self.run_item('resolve', event=dict(event, id='two'))['status'], 'unknown')
        self.assertNotIn('fields', self.prepare(request='move', event=partial))
        self.resolve_classified('msg1', event, self.work)
        self.classified_fields(self.prepare(request='move', event=event), self.work)

    def test_plain_create_with_wrong_end_blocks_override_until_reconciled(self):
        create = self.run_item('prepare', request='create', operation='create', **self.reading)
        event = dict(create['fields'], id='one')
        partial = dict(event, end='2026-12-19T15:50:00+07:00')
        unknown = dict(status='unknown', lookup=event['extendedProperties']['private'])
        self.assertEqual(self.run_item('resolve', request='create', event=partial), unknown)
        for properties in ({}, {'private': {'pantheonRequest': 'B'}}):
            with self.subTest(properties=properties):
                source = dict(partial, extendedProperties=properties)
                self.assertEqual(self.prepare(event=source, override=self.personal),
                                 dict(status='unknown', lookup={'eventId': 'one'}))
        self.assertEqual(self.run_item('resolve', request='create', rejected=True), unknown)
        self.assertEqual(self.run_item('resolve', request='create', event=event), {'status': 'verified'})
        self.classified_fields(self.prepare(event=event, override=self.personal), self.personal, 'Чтение')

    def test_create_identity_survives_wrong_or_missing_time_until_reconciled(self):
        self.remember()
        for item, end in [('wrong', '2026-12-24T11:50:00+07:00'), ('missing', None)]:
            with self.subTest(item=item):
                ready = self.run_item('prepare', item=item, override=self.personal, **self.lighthouse)
                event = dict(self.classified_fields(ready, self.personal), id=item)
                observed = dict(event, colorId='9', end=end)
                if end is None:
                    del observed['end']
                unknown = dict(status='unknown', lookup=event['extendedProperties']['private'])
                self.assertEqual(self.run_item('resolve', item=item, event=observed), unknown)
                self.assertEqual(self.run_item('status', item=item), unknown)
                self.assertEqual(self.run_item('resolve', item=item, rejected=True), unknown)
                stale = {**event, **observed}
                del stale['extendedProperties']
                move = dict(request='move', item=item)
                self.assertEqual(self.prepare(event=stale, **move),
                                 dict(status='unknown', lookup={'eventId': item}))
                self.assertEqual(self.run_item('resolve', item=item, event=dict(event, id='other')), unknown)
                self.resolve_classified('msg1', event, self.personal, item=item)
                self.classified_fields(self.prepare(event=event, **move), self.personal)

    def test_lost_create_blocks_exact_marker_without_guessing_from_title_or_time(self):
        self.remember()
        event = dict(self.run_item('prepare', **self.lighthouse)['fields'], id='one')
        self.assertEqual(self.prepare(request='move', event=event)['status'], 'unknown')
        other = dict(event, id='other', extendedProperties={'private': {'pantheonRequest': 'wrong'}})
        for observed in (other, dict(other, extendedProperties={}),
                         dict(event, id='other', recurringEventId='s')):
            self.assertEqual(self.run_item('resolve', event=observed)['status'], 'unknown')
        for conflict in (dict(error='timeout'), dict(rejected=True)):
            result = self.run_item('resolve', event=dict(event, id='other'), **conflict)
            self.assertEqual(result['status'], 'unknown')
        self.assertEqual(self.prepare(request='other', event=other)['status'], 'ready')
        self.resolve_classified('msg1', event, self.work)
        self.classified_fields(self.prepare(request='move', event=event), self.work)

    def test_partial_readback_can_be_reconciled_but_never_replayed(self):
        self.remember()
        for field, wrong in [('summary', 'Работа над Маяком'), ('colorId', '2')]:
            for missing in (False, True):
                with self.subTest(field=field, missing=missing):
                    item = f'{field}-{missing}'
                    ready = self.run_item('prepare', item=item, **self.lighthouse)
                    event = dict(self.classified_fields(ready, self.work), id=item)
                    observed = dict(event)
                    if missing:
                        del observed[field]
                    else:
                        observed[field] = wrong
                    result = self.run_item('resolve', item=item, event=observed)
                    self.assertEqual(result['status'], 'unknown')
                    self.assertEqual(result['time'], 'verified')
                    self.assertEqual(result['summary'], 'unknown' if field == 'summary' else 'verified')
                    self.assertEqual(result['color'], 'unknown' if field == 'colorId' else 'verified')
                    marker = event['extendedProperties']['private']
                    self.assertEqual(result['lookup'], marker)
                    retry = self.run_item('prepare', item=item, **self.lighthouse)
                    self.assertEqual(retry['lookup'], marker)
                    self.assertNotIn('fields', retry)
                    self.resolve_classified('msg1', event, self.work, item=item)
                    self.assertNotIn('fields', self.run_item('prepare', item=item, **self.lighthouse))

    def test_classification_never_substitutes_for_identity_series_or_time(self):
        self.remember()
        create = self.run_item('prepare', **self.lighthouse)
        event = dict(self.classified_fields(create, self.work), id='one')
        for mismatch in (dict(id=''), dict(extendedProperties={}),
                         dict(end='2026-12-24T12:30:00+07:00')):
            with self.subTest(mismatch=mismatch):
                result = self.run_item('resolve', event={**event, **mismatch})
                self.assertEqual(result['status'], 'unknown')
                self.assertNotEqual(result.get('time'), 'verified')
        self.resolve_classified('msg1', event, self.work)
        occurrence = dict(self.reading, id='two', recurringEventId='series')
        move = self.prepare(request='exception', event=occurrence, scope='occurrence',
                            project='Маяк', override=self.personal)
        moved = {**occurrence, **self.classified_fields(move, self.personal, 'Чтение')}
        for mismatch in (dict(id='other'), dict(recurringEventId='other'), dict(end=occurrence['end'])):
            with self.subTest(mismatch=mismatch):
                result = self.run_item('resolve', request='exception', event={**moved, **mismatch})
                self.assertEqual(result['status'], 'unknown')
                self.assertNotEqual(result.get('time'), 'verified')
        self.resolve_classified('exception', moved, self.personal)
        again = self.prepare(request='again', event=moved, scope='occurrence')
        self.classified_fields(again, self.personal, 'Чтение')

    def test_original_occurrence_must_match_before_saving_choice_or_releasing_slot(self):
        start, end = self.lighthouse['start'], self.lighthouse['end']
        occurrence = dict(self.reading, start=start, end=end, recurringEventId='series',
                          originalStartTime={'dateTime': start})
        move = self.prepare(event=occurrence, scope='occurrence', minutes=60, override=self.personal)
        fields = self.classified_fields(move, self.personal, 'Чтение')
        self.assertNotIn('originalStartTime', fields)
        moved = dict(fields, id='one', recurringEventId='series')
        unknown = dict(status='unknown', lookup={'eventId': 'one'})
        next_week = {'dateTime': '2026-12-31T11:00:00+07:00'}
        for change in [dict(originalStartTime=next_week), {}, dict(originalStartTime=None),
                       dict(originalStartTime={}), dict(originalStartTime={'dateTime': 'invalid'}),
                       dict(originalStartTime={'dateTime': '2026-12-24T11:00:00'}),
                       dict(originalStartTime={'dateTime': '2026-12-24T11:00:00+06:60'}),
                       dict(originalStartTime={'dateTime': '2026-12-24T11:00:00+06:59:60'}),
                       dict(originalStartTime=start, start={'dateTime': '2026-12-24T12:00:00+06:60'}),
                       dict(originalStartTime=start, end={'dateTime': '2026-12-24T13:00:00+06:60'})]:
            with self.subTest(change=change):
                self.assertEqual(self.run_item('resolve', event={**moved, **change}), unknown)
                self.assertEqual(self.run_item('status'), unknown)
                self.assertEqual(self.prepare_mail(start=start, end=end),
                                 dict(status='skipped', reason='unverified_dependency'))
                with closing(sqlite3.connect(self.db)) as db:
                    self.assertIsNone(db.execute('SELECT choice FROM event_categories').fetchone())
        self.assertEqual(self.prepare(event=occurrence, scope='occurrence'), unknown)
        matched = dict(moved, originalStartTime={'dateTime': '2026-12-24T04:00:00Z'},
                       start='2026-12-24T05:00:00.000Z', end='2026-12-24T11:30:00+05:30')
        self.resolve_classified('msg1', matched, self.personal)
        self.assertEqual(self.prepare_mail(start=start, end=end)['status'], 'ready')

        # A later read of the same ID cannot transfer the choice to another occurrence.
        conflict = dict(moved, originalStartTime=next_week)
        for event in (conflict, moved):
            with self.subTest(event=event):
                self.assertEqual(self.prepare(request='later', event=event, scope='occurrence'),
                                 {'ask': 'target'})
        other = self.prepare(request='next', event=dict(conflict, id='two'), scope='occurrence')
        self.assertEqual(set(other['fields']), {'eventId', 'start', 'end'})
        again = self.prepare(request='later', event={**occurrence, **fields}, scope='occurrence')
        self.classified_fields(again, self.personal, 'Чтение')

    def test_invalid_or_unexpected_original_start_cannot_identify_an_event(self):
        for value in (None, {}, {'dateTime': 'invalid'}, {'dateTime': '2026-12-24T11:00:00'}):
            with self.subTest(value=value):
                event = dict(self.reading, recurringEventId='series', originalStartTime=value)
                self.assertNotIn('fields', self.prepare(event=event, scope='occurrence'))
        for event, scope in [(self.reading, None), (dict(self.reading, recurringEventId='series'), 'occurrence')]:
            with self.subTest(scope=scope):
                item = scope or 'standalone'
                move = self.prepare(item=item, event=event, scope=scope, override=self.work)
                moved = {**event, **self.classified_fields(move, self.work, 'Чтение')}
                spurious = dict(moved, originalStartTime={'dateTime': event['start']})
                self.assertEqual(self.run_item('resolve', item=item, event=spurious),
                                 dict(status='unknown', lookup={'eventId': 'one'}))
                self.resolve_classified('msg1', moved, self.work, item=item)

    def legacy_recurring_plans(self, *statuses):
        # The operations-only schema and revised plan produced by 13dfc9f.
        fields = dict(eventId='one', start=self.reading['end'], end='2026-12-19T17:00:00+07:00')
        original = dict(start=self.reading['start'], end=self.reading['end'])
        plan = dict(operation='update', fields=fields, original=original, series='series', revision=1)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('''CREATE TABLE operations (
                owner TEXT, calendar TEXT, request TEXT, item TEXT, status TEXT, plan TEXT, touched INTEGER,
                PRIMARY KEY(owner, calendar, request, item))''')
            for status in statuses:
                db.execute('INSERT INTO operations VALUES (?,?,?,?,?,?,?)',
                           ('123', 'primary', status, 'a', status, json.dumps(plan), 100))
        return fields

    def test_legacy_recurring_confirm_and_unknown_reconcile_with_provider_original_start(self):
        fields = self.legacy_recurring_plans('confirm', 'unknown')
        moved = dict(id='one', recurringEventId='series', originalStartTime={'dateTime': self.reading['start']},
                     start=fields['start'], end=fields['end'])
        unknown = dict(status='unknown', lookup={'eventId': 'one'})
        for request in ('confirm', 'unknown'):
            with self.subTest(request=request):
                self.assertEqual(self.run_item('status', request=request)['status'], request)
                if request == 'confirm':
                    self.assertEqual(self.run_item('confirm', request=request), {'ask': 'confirmation'})
                    self.assertEqual(self.run_item('confirm', request=request, revision=1),
                                     dict(status='ready', fields=fields))
                else:
                    # The other legacy move has now verified this occurrence, without a marker.
                    missing = dict(moved)
                    del missing['originalStartTime']
                    for event in (missing, dict(moved, originalStartTime=self.reading['end'])):
                        self.assertEqual(self.run_item('resolve', request=request, event=event), unknown)
                self.assertEqual(self.run_item('confirm', request=request, revision=1), unknown)
                for change in (dict(id='other'), dict(recurringEventId='other'), dict(end=fields['start'])):
                    self.assertEqual(self.run_item('resolve', request=request, event={**moved, **change}), unknown)
                    self.assertEqual(self.prepare_mail(request=request)['status'], 'skipped')
                self.assertEqual(self.run_item('resolve', request=request, event=moved), {'status': 'verified'})
                self.assertEqual(self.prepare_mail(request=request)['status'], 'ready')
                self.assertNotIn('fields', self.run_item('confirm', request=request, revision=1))
                self.assertNotIn('fields', self.prepare_mail(request=request))

    def test_legacy_recurring_readback_binds_marker_to_reconciled_occurrence(self):
        fields = self.legacy_recurring_plans('unknown')
        moved = dict(self.reading, recurringEventId='series', originalStartTime=self.reading['start'], **fields)
        marked = dict(moved, originalStartTime={'dateTime': '2026-12-19T08:00:00Z'},
                      extendedProperties={'private': {'pantheonRequest': 'A'}})
        self.assertEqual(self.run_item('resolve', request='unknown', event=marked), {'status': 'verified'})
        with closing(sqlite3.connect(self.db)) as db:
            plan = json.loads(db.execute('SELECT plan FROM operations').fetchone()[0])
            self.assertEqual(plan['originalStartTime'], moved['originalStartTime'])
        conflict = dict(moved, extendedProperties={'private': {'pantheonRequest': 'B'}})
        override = dict(scope='occurrence', override=self.personal, minutes=60)
        self.assertEqual(self.prepare(event=conflict, **override), {'ask': 'target'})
        patch = self.classified_fields(self.prepare(event=moved, **override), self.personal, 'Чтение')
        slot = dict(start=moved['start'], end=moved['end'])
        for event in (moved, conflict):
            self.assertEqual(self.run_item('resolve', event={**event, **patch})['status'], 'unknown')
            self.assertEqual(self.prepare_mail(**slot)['reason'], 'unverified_dependency')
        self.resolve_classified('msg1', {**marked, **patch}, self.personal)
        self.assertEqual(self.prepare_mail(**slot)['status'], 'ready')

    def test_previously_reconciled_legacy_marker_without_original_start(self):
        fields = self.legacy_recurring_plans('verified')
        with closing(sqlite3.connect(self.db)) as db, db:
            # Earlier reconciliation saved the marker but discarded the occurrence timestamp.
            db.execute("UPDATE operations SET plan=json_set(plan, '$.private.pantheonRequest', 'A')")
        event = dict(self.reading, recurringEventId='series', originalStartTime=self.reading['start'],
                     extendedProperties={'private': {'pantheonRequest': 'B'}}, **fields)
        self.assertEqual(self.prepare(event=event, scope='occurrence'), {'ask': 'target'})

    def test_new_unclassified_recurring_plan_distinguishes_omitted_original_start(self):
        event = dict(self.reading, recurringEventId='series')
        self.prepare(event=event, scope='occurrence', ask=True, minutes=60)
        moved = {**event, **self.run_item('confirm')['fields']}
        unexpected = dict(moved, originalStartTime={'dateTime': event['start']})
        self.assertEqual(self.run_item('resolve', event=unexpected)['status'], 'unknown')
        self.assertEqual(self.prepare_mail()['status'], 'skipped')
        self.assertEqual(self.run_item('resolve', event=moved)['status'], 'verified')
        self.assertEqual(self.prepare_mail()['status'], 'ready')

    def test_pending_label_evidence_tracks_latest_same_event_readback(self):
        move = self.prepare(event=self.reading, minutes=60, override=self.personal, requireLabel=True)
        moved = dict(move['fields'], id='one')
        pending = self.run_item('resolve', event=moved)
        self.assertEqual(pending['labelStatus'], 'unknown')
        unknown = dict(status='unknown', lookup={'eventId': 'one'})
        self.assertEqual(self.run_item('resolve', event=dict(moved, id='other')), unknown)
        self.assertEqual(self.run_item('status'), pending)
        wrong = dict(moved, end='2026-12-19T16:50:00+07:00')
        self.assertEqual(self.run_item('resolve', event=wrong), unknown)
        self.assertEqual(self.run_item('status'), unknown)
        self.assertEqual(self.prepare_mail()['reason'], 'unverified_dependency')
        self.resolve_classified('msg1', moved, self.personal, verifiedLabel='personal')
        self.assertEqual(self.prepare_mail()['status'], 'ready')
        self.assertEqual(self.run_item('resolve', event=wrong), unknown)
        self.assertEqual(self.run_item('status')['status'], 'verified')

    def test_only_latest_of_identical_readbacks_can_finalize_pending_label(self):
        move = self.prepare(event=self.reading, minutes=60, override=self.personal, requireLabel=True)
        moved = dict(move['fields'], id='one')
        pending = self.run_item('resolve', event=moved, readbackToken='first')
        self.assertEqual(self.run_item('resolve', event=moved, readbackToken='second'), pending)
        for label in ('personal', None):
            stale = self.run_item('resolve', event=moved, readbackToken='first', verifiedLabel=label)
            self.assertEqual(stale, dict(status='unknown', lookup={'eventId': 'one'}))
            self.assertEqual(self.run_item('status'), pending)
        current = self.run_item('resolve', event=moved, readbackToken='second', verifiedLabel='personal')
        self.assertEqual(current['labelStatus'], 'verified')

    def test_confirmed_move_with_unverified_color_cannot_release_slot(self):
        self.remember()
        pending = self.prepare(event=self.reading, minutes=60, override=self.personal, ask=True)
        self.assertEqual(pending['status'], 'confirm')
        self.assertNotIn('fields', pending)
        fields = self.classified_fields(self.run_item('confirm'), self.personal, 'Чтение')
        self.assertEqual(fields, pending['proposal'])
        moved = dict(fields, id='one')
        partial = self.run_item('resolve', event=dict(moved, colorId='9'))
        self.assertEqual(partial['status'], 'unknown')
        self.assertEqual(partial['lookup'], {'eventId': 'one'})
        self.assertEqual(partial['time'], 'verified')
        self.assertEqual(partial['color'], 'unknown')
        self.assertNotIn('fields', self.run_item('confirm'))
        self.assertEqual(self.prepare_mail(project='Маяк')['status'], 'skipped')
        self.resolve_classified('msg1', moved, self.personal)
        self.classified_fields(self.prepare_mail(project='Маяк'), self.work, 'Разбор почты')

    def test_dependent_create_waits_for_verified_move_and_blocks_replay(self):
        self.prepare(event=self.reading, minutes=60)
        self.assertEqual(self.run_item('resolve', error='timeout')['status'], 'unknown')
        skipped = self.prepare_mail()
        self.assertEqual(skipped, {'status': 'skipped', 'reason': 'unverified_dependency'})
        moved = dict(self.reading, start='2026-12-19T16:00:00+07:00', end='2026-12-19T17:00:00+07:00')
        self.assertEqual(self.run_item('resolve', event=moved)['status'], 'verified')
        ready = self.prepare_mail(start='2026-12-19T08:00:00Z', end='2026-12-19T09:00:00Z')
        self.assertEqual(ready['status'], 'ready')
        self.assertEqual(ready['fields']['summary'], 'Разбор почты')
        self.assertEqual(ready['fields']['start'], self.reading['start'])
        self.assertEqual(ready['fields']['end'], self.reading['end'])
        marker = ready['fields']['extendedProperties']['private']
        self.assertEqual(self.prepare_mail(), {'status': 'unknown', 'lookup': marker})
        created = dict(ready['fields'], id='two')
        self.assertEqual(self.run_item('resolve', item='mail', event=created)['status'], 'verified')
        self.assertEqual(self.prepare_mail(), {'status': 'verified'})

    def test_dependent_create_requires_exact_freed_interval(self):
        for part, minutes, change in [('short', 60, dict(end='2026-12-19T15:30:00+07:00')),
                                      ('early', 60, dict(start='2026-12-19T14:30:00+07:00')),
                                      ('forward', 30, {}), ('backward', -30, {})]:
            with self.subTest(part=part):
                self.verify_move(part, minutes)
                result = self.prepare_mail(item='mail-' + part, dependsOn=part, **change)
                self.assertEqual(result, {'status': 'skipped', 'reason': 'slot_not_freed'})

    def test_dependency_must_name_an_update_in_the_same_request(self):
        self.verify_move()
        self.prepare(item='remove', operation='delete', event=self.reading)
        cancelled = dict(self.reading, status='cancelled')
        self.assertEqual(self.run_item('resolve', item='remove', event=cancelled)['status'], 'verified')
        for mismatch in [dict(owner='456'), dict(calendar='other'), dict(request='msg2'),
                         dict(dependsOn='missing'), dict(dependsOn='remove'), dict(dependsOn='mail'),
                         dict(dependsOn=None), dict(dependsOn=' '), dict(dependsOn=['a'])]:
            with self.subTest(mismatch=mismatch):
                result = self.prepare_mail(**mismatch)
                self.assertEqual(result['status'], 'skipped')
                self.assertNotIn('fields', result)
        self.assertEqual(self.prepare(item='b', dependsOn='a'),
                         {'status': 'skipped', 'reason': 'invalid_dependency'})

    def test_pending_or_rejected_move_never_authorizes_dependent_confirmation(self):
        self.prepare(event=self.reading, minutes=60, ask=True)
        self.assertEqual(self.prepare_mail(ask=True)['status'], 'skipped')
        self.assertNotIn('fields', self.run_item('confirm', item='mail'))
        self.assertEqual(self.run_item('confirm')['status'], 'ready')
        self.assertEqual(self.run_item('resolve', rejected=True)['status'], 'failed')
        for ask in (False, True):
            result = self.prepare_mail(ask=ask)
            self.assertEqual(result['status'], 'skipped')
            self.assertNotIn('proposal', result)
            self.assertNotIn('fields', result)
        self.assertNotIn('fields', self.run_item('confirm', item='mail'))
        independent = self.run_item('prepare', operation='create', item='other', summary='Обед',
                                    start='2026-12-19T13:00:00+07:00', end='2026-12-19T14:00:00+07:00')
        self.assertEqual(independent['status'], 'ready')

    def test_dependent_proposal_can_be_confirmed_only_once(self):
        self.verify_move(minutes=-60)
        proposal = self.prepare_mail(ask=True)
        self.assertEqual(proposal['status'], 'confirm')
        self.assertNotIn('fields', self.prepare_mail())
        self.assertNotIn('fields', self.run_item('confirm', item='mail', revision=1))
        self.assertEqual(self.run_item('confirm', item='mail'), {'status': 'ready', 'fields': proposal['proposal']})
        self.assertNotIn('fields', self.run_item('confirm', item='mail'))

    def test_correction_uses_original(self):
        plan = self.prepare()
        self.assertEqual(plan['fields']['start'], '2026-12-19T23:00:00+07:00')
        shifted = dict(id='one', start={'dateTime': '2026-12-19T16:00:00Z'},
                       end={'dateTime': '2026-12-19T17:30:00Z'})
        self.assertEqual(self.run_item('resolve', event=shifted)['status'], 'verified')
        correction = self.run_item('followup', change='shorten', minutes=30, correction=True)
        self.assertEqual(correction['start'], '2026-12-19T23:30:00+07:00')
        self.assertEqual(correction['end'], '2026-12-20T00:30:00+07:00')
        self.assertEqual(self.run_item('followup', change='after', minutes=20)['end'],
                         '2026-12-20T00:50:00+07:00')

    def test_confirmation_expires(self):
        self.assertEqual(self.prepare(ask=True)['status'], 'confirm')
        self.assertNotIn('fields', self.run_item('confirm', at=1000))
        self.prepare(ask=True, item='b')
        self.assertIn('fields', self.run_item('confirm', item='b', at=101))
        self.assertNotIn('fields', self.run_item('confirm', item='b', at=102))

    def test_cancel_survives_reopen_and_retries(self):
        proposal = self.prepare(ask=True)['proposal']
        cancelled = {'status': 'cancelled'}
        self.assertEqual(self.run_item('cancel'), cancelled)
        self.assertEqual(self.run_item('context'), {'ask': 'target'})
        self.assertEqual(self.run_item('followup', correction=True, change='move', minutes=10),
                         {'ask': 'target'})
        self.assertEqual(self.prepare(ask=True), cancelled)
        self.assertEqual(self.run_item('resolve', event=dict(proposal, id='one')), cancelled)
        for action in ('cancel', 'confirm', 'status'):
            self.assertEqual(self.run_item(action, at=5000), cancelled)

    def test_cancel_requires_original_scope(self):
        self.prepare(ask=True)
        others = (dict(owner='456'), dict(calendar='other'), dict(request='msg2'), dict(item='b'))
        for other in others:
            with self.subTest(other=other):
                self.assertEqual(self.run_item('cancel', **other), {'status': 'unknown'})
                self.prepare(ask=True, **other)
        self.assertEqual(self.run_item('cancel'), {'status': 'cancelled'})
        for other in others:
            with self.subTest(other=other):
                self.assertEqual(self.run_item('status', **other), {'status': 'confirm'})

    def test_cancel_requires_fresh_shown_revision(self):
        self.prepare(ask=True)
        change = dict(correction=True, change='shorten', minutes=30)
        revised = self.run_item('followup', **change)
        self.assertEqual(revised['revision'], 1)
        self.assertEqual(self.run_item('cancel'), {'ask': 'confirmation'})
        for revision in (True, 1.0, '1'):
            for action, values in (('cancel', {}), ('confirm', {}), ('followup', change)):
                with self.subTest(action=action, revision=revision):
                    self.assertEqual(self.run_item(action, revision=revision, **values),
                                     {'ask': 'confirmation'})
        self.assertEqual(self.run_item('context')['target'], revised['proposal'])
        self.assertEqual(self.run_item('cancel', revision=1), {'status': 'cancelled'})
        self.prepare(ask=True, item='b')
        self.assertEqual(self.run_item('cancel', item='b', at=999, revision=1), {'ask': 'confirmation'})
        self.assertEqual(self.run_item('cancel', item='b', at=1000), {'status': 'expired'})

    def test_cancel_does_not_retarget_a_late_confirmation(self):
        other = self.prepare(ask=True, item='b', event=dict(self.event, id='two'))
        self.prepare(ask=True)
        self.assertEqual(self.run_item('context'), {'ask': 'target'})
        self.assertEqual(self.run_item('cancel', revision=0), {'status': 'cancelled'})
        self.assertEqual(self.run_item('context'), dict(request='msg1', item='b', status='confirm',
                                                       target=other['proposal'], revision=0))
        self.assertEqual(self.run_item('confirm'), {'status': 'cancelled'})
        self.assertEqual(self.run_item('confirm', item='b'), dict(status='ready', fields=other['proposal']))
        self.run_item('resolve', item='b', event=dict(other['proposal'], id='two'))
        self.assertEqual(self.run_item('context')['item'], 'b')

    def test_cancel_after_confirm_preserves_lookup_and_reconciliation(self):
        unknown = {'status': 'unknown', 'lookup': {'eventId': 'one'}}
        for item, outcome in (('a', 'verified'), ('b', 'failed')):
            with self.subTest(outcome=outcome):
                proposal = self.prepare(ask=True, item=item)['proposal']
                self.assertEqual(self.run_item('confirm', item=item), dict(status='ready', fields=proposal))
                self.assertEqual(self.run_item('cancel', item=item), unknown)
                self.assertEqual(self.run_item('status', item=item), unknown)
                evidence = dict(event=dict(proposal, id='one')) if outcome == 'verified' else dict(rejected=True)
                self.assertEqual(self.run_item('resolve', item=item, **evidence), {'status': outcome})
                self.assertEqual(self.run_item('cancel', item=item), {'status': outcome})
                self.assertEqual(self.run_item('status', item=item), {'status': outcome})

    def test_concurrent_confirm_and_cancel_have_one_winner(self):
        from calendar_context import request
        proposal = self.prepare(ask=True)['proposal']
        start = Barrier(2, timeout=5)

        def worker(action):
            with closing(sqlite3.connect(self.db)) as db:
                start.wait()
                return request(db, dict(self.ref, action=action), 101)

        with ThreadPoolExecutor(max_workers=2) as pool:
            confirmed, cancelled = pool.map(worker, ('confirm', 'cancel'))
        self.assertIn((confirmed, cancelled), [
            ({'status': 'cancelled'}, {'status': 'cancelled'}),
            (dict(status='ready', fields=proposal), {'status': 'unknown', 'lookup': {'eventId': 'one'}}),
        ])
        for action in ('status', 'confirm', 'cancel'):
            self.assertEqual(self.run_item(action, at=102), cancelled)

    def test_wrong_scope(self):
        recurring = dict(self.event, recurringEventId='series')
        self.assertNotIn('fields', self.prepare(event=recurring))
        self.assertNotIn('fields', self.prepare(event=dict(self.event, recurrence=['RRULE:FREQ=DAILY'])))
        self.assertIn('fields', self.prepare(event=recurring, scope='occurrence'))
        for mismatch in [dict(owner='456'), dict(calendar='other'), dict(item='b')]:
            self.assertEqual(self.run_item('status', **mismatch)['status'], 'unknown')
        self.assertNotIn('start', self.run_item('followup', change='after', minutes=30))

    def test_reopen_uncertain_batch(self):
        self.prepare()
        self.assertEqual(self.run_item('resolve', error='timeout')['status'], 'unknown')
        self.assertNotIn('fields', self.prepare())
        self.prepare(item='b')
        self.run_item('resolve', item='b', rejected=True)
        self.assertEqual(self.run_item('status', at=5000)['status'], 'unknown')
        self.assertEqual(self.run_item('status', item='b')['status'], 'failed')
        self.assertNotIn('fields', self.prepare(item='b'))

    def test_unqualified_reply_needs_one_active_target(self):
        self.prepare(ask=True)
        self.assertEqual(self.run_item('context', item=None, request=None)['item'], 'a')
        self.prepare(ask=True, item='b')
        self.assertEqual(self.run_item('context', item=None, request=None), {'ask': 'target'})
        self.assertEqual(self.run_item('context', item=None, request=None, at=1000), {'ask': 'target'})

    def test_reject_contradictory_evidence(self):
        self.prepare(operation='delete')
        evidence = dict(self.event, status='cancelled')
        self.assertEqual(self.run_item('resolve', event=evidence, rejected=True)['status'], 'unknown')
        self.assertEqual(self.run_item('resolve', event=evidence, error='timeout')['status'], 'unknown')
        self.assertEqual(self.run_item('resolve', event=evidence)['status'], 'verified')

    def test_batch_needs_explicit_target(self):
        for part in ('a', 'b'):
            fields = self.prepare(item=part, event=dict(self.event, id=part))['fields']
            event = dict(fields, id=part)
            self.assertEqual(self.run_item('resolve', item=part, event=event)['status'], 'verified')
        self.assertEqual(self.run_item('context'), {'ask': 'target'})
        self.assertEqual(self.run_item('followup', item='a', change='move', minutes=10)['eventId'], 'a')

    def test_pending_revision_invalidates_previous_confirmation(self):
        self.prepare(ask=True)
        revised = self.run_item('followup', correction=True, change='shorten', minutes=30)
        self.assertEqual(revised['proposal']['start'], '2026-12-19T23:30:00+07:00')
        self.assertEqual(revised['proposal']['end'], '2026-12-20T00:30:00+07:00')
        self.assertNotIn('fields', self.run_item('confirm'))
        self.assertEqual(self.run_item('confirm', revision=revised['revision'])['fields'], revised['proposal'])

    def test_readback_requires_identity(self):
        plan = self.run_item('prepare', operation='create', start='2026-12-19T23:30:00+07:00',
                             end='2026-12-20T01:00:00+07:00', summary='fixture')
        event = dict(self.event, summary='fixture')
        self.assertEqual(self.run_item('resolve', event=event)['status'], 'unknown')
        event['extendedProperties'] = plan['fields']['extendedProperties']
        self.assertEqual(self.run_item('resolve', event=event)['status'], 'verified')
        self.assertNotIn('start', self.run_item('followup', at=1001, change='after', minutes=10))

    def ask(self, **values):
        return self.prepare(**{**dict(telegram=self.peer, event=self.reading, ask=True, conflicts=[]), **values})

    def bind(self, proposal, question_id='20', **values):
        args = dict(telegram=self.peer, question=proposal['question'], revision=proposal['revision'],
                    questionId=question_id)
        return self.run_item('bind', **{**args, **values})

    def linked(self, question_id='20', **values):
        proposal = self.ask(**values)
        key = {name: values[name] for name in ('request', 'item', 'calendar', 'at') if name in values}
        self.assertEqual(self.bind(proposal, question_id, **key), {'status': 'bound'})
        return dict(self.peer, replyTo=question_id, question=proposal['question'])

    def reply(self, telegram, action='confirm', at=103, **values):
        from calendar_context import request
        payload = dict(owner='123', calendar='primary', request='30', telegram=telegram, action=action)
        with closing(sqlite3.connect(self.db)) as db:
            return request(db, {**payload, **values}, at)

    def test_interleaved_replies_in_either_order_reconcile_original_receipts(self):
        for first, second in (('A', 'B'), ('B', 'A')):
            with self.subTest(first=first):
                calendar = 'calendar-' + first
                replies = {}
                for name, title, hour in [('A', 'Плавание', 15), ('B', 'Звонок', 17)]:
                    replies[name] = self.linked(first + name, calendar=calendar, request=name, item='part-' + name,
                                                operation='create', summary=title, at=hour + 80,
                                                start=f'2026-12-19T{hour}:00:00+07:00',
                                                end=f'2026-12-19T{hour + 1}:00:00+07:00')
                for index, name in enumerate((first, second)):
                    def call(action, **values):
                        return self.reply(replies[name], action, request=str(30 + index), calendar=calendar, **values)

                    preview = call('context')
                    self.assertNotIn('fields', preview)
                    self.assertEqual((preview['request'], preview['item'], preview['revision']),
                                     (name, 'part-' + name, 0))
                    ready = call('confirm', conflicts=[])
                    self.assertEqual(ready, dict(status='ready', request=name, item='part-' + name,
                                                 fields=preview['target']))
                    if index == 0:
                        self.assertEqual(self.reply(replies[second], 'status', calendar=calendar)['status'], 'confirm')
                    lookup = ready['fields']['extendedProperties']['private']
                    unknown = dict(status='unknown', lookup=lookup, request=name, item='part-' + name)
                    self.assertEqual(call('confirm', conflicts=[]), unknown)
                    self.assertEqual(call('resolve', error='timeout'), unknown)
                    self.assertEqual(call('status', at=5000), unknown)
                    verified = dict(status='verified', request=name, item='part-' + name)
                    self.assertEqual(call('resolve', at=5001, event=dict(ready['fields'], id=name)), verified)
                    self.assertEqual(call('confirm', at=5002, conflicts=[]), verified)

    def test_question_and_choices_describe_saved_update_delete_and_conflicts(self):
        conflict = dict(self.reading, id='two', summary='Встреча', etag='v1')
        update = self.linked(conflicts=[conflict], question='Ложный текст', summary='Подмена')
        for part in ('Перенести', 'Чтение', '15:00', '14:30', 'Встреча', '16:00'):
            self.assertIn(part, update['question'])
        for part in ('Ложный текст', 'Подмена', 'v1'):
            self.assertNotIn(part, update['question'])
        dinner = dict(self.event, id='dinner', summary='Ужин')
        delete = self.linked('21', item='b', operation='delete', event=dinner)
        choices = self.reply(self.peer, 'context')
        self.assertEqual(choices['ask'], 'target')
        self.assertEqual(self.reply(self.peer, 'confirm'), choices)
        self.assertEqual(len(choices['choices']), 2)
        self.assertRegex(choices['choices'][0], 'Удалить.*Ужин.*23:30.*20.12.2026.*01:00')
        self.assertRegex(choices['choices'][1], 'Перенести.*Чтение.*14:30')
        self.assertNotIn('fields', self.run_item('confirm', telegram=self.peer, revision=0))
        self.assertEqual(self.reply(delete, 'cancel')['status'], 'cancelled')
        self.assertEqual(self.reply(delete, event=dinner, conflicts=[])['status'], 'cancelled')
        self.assertEqual(self.reply(update, event=self.reading, conflicts=[conflict])['status'], 'ready')

    def test_additive_schema_keeps_legacy_unknown_and_pending_revision(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('''CREATE TABLE operations (
                owner TEXT, calendar TEXT, request TEXT, item TEXT, status TEXT, plan TEXT, touched INTEGER,
                PRIMARY KEY(owner, calendar, request, item))''')
            plan = dict(operation='delete', fields={'eventId': 'one'}, revision=2)
            for part, state in [('a', 'confirm'), ('b', 'unknown')]:
                db.execute('INSERT INTO operations VALUES (?,?,?,?,?,?,?)',
                           ('123', 'primary', 'msg1', part, state, json.dumps(plan), 100))
        self.linked(request='new')
        self.assertEqual(self.prepare(item='b'), {'status': 'unknown', 'lookup': {'eventId': 'one'}})
        self.assertNotIn('fields', self.run_item('confirm', telegram=self.peer, revision=2))
        self.assertNotIn('fields', self.run_item('confirm', revision=0))
        self.assertEqual(self.run_item('confirm', revision=2), {'status': 'ready', 'fields': plan['fields']})

    def test_unacknowledged_question_never_repeats_or_accepts_legacy_confirmation(self):
        proposal = self.ask()
        self.assertNotIn('question', self.ask())
        self.assertNotIn('fields', self.prepare())
        self.assertNotIn('fields', self.run_item('confirm', revision=0))
        unbound = dict(self.peer, replyTo='20', question=proposal['question'])
        self.assertEqual(self.reply(unbound, event=self.reading, conflicts=[]), {'ask': 'target'})
        for changes in [dict(revision=True), dict(revision=1), dict(question='Принять?'),
                        dict(telegram=dict(self.peer, account='other')), dict(at=1000)]:
            with self.subTest(changes=changes):
                self.assertNotEqual(self.bind(proposal, **changes).get('status'), 'bound')
        self.assertEqual(self.bind(proposal), {'status': 'bound'})
        self.assertNotIn('fields', self.run_item('confirm', revision=0, event=self.reading, conflicts=[]))
        self.assertNotEqual(self.bind(proposal, '21').get('status'), 'bound')
        other = self.ask(calendar='other')
        self.assertNotEqual(self.bind(other, calendar='other').get('status'), 'bound')
        self.assertEqual(self.reply(unbound, at=1000, event=self.reading, conflicts=[])['status'], 'expired')

    def test_only_bound_current_questions_are_offered_but_unavailable_ones_still_block_writes(self):
        for state in ('unbound', 'revised'):
            with self.subTest(state=state):
                key = dict(calendar=state, request='unavailable', at=102)
                if state == 'unbound':
                    self.assertIn('question', self.ask(**key))
                else:
                    self.linked('old', **key)
                    revised = self.run_item('followup', **key, change='move', minutes=30, correction=True)
                    self.assertEqual(revised['revision'], 1)
                for action in ('context', 'confirm'):
                    self.assertEqual(self.reply(self.peer, action, calendar=state), {'ask': 'target'})
                self.assertEqual(self.prepare(telegram=self.peer, request='fresh', calendar=state, at=103,
                                              event=self.reading), {'ask': 'confirmation'})
                for name in ('Обед', 'Ужин'):
                    self.linked(state + name, calendar=state, request=name,
                                event=dict(self.reading, id=name, summary=name))
                    if name == 'Обед':
                        self.assertEqual(self.reply(self.peer, 'context', calendar=state)['request'], name)
                choices = self.reply(self.peer, 'context', calendar=state)
                self.assertEqual(choices, self.reply(self.peer, calendar=state))
                self.assertEqual(len(choices['choices']), 2)
                self.assertIn('Ужин', choices['choices'][0])
                self.assertIn('Обед', choices['choices'][1])

    def test_renamed_item_cannot_replace_or_reopen_a_question(self):
        create = dict(operation='create', summary='Чтение', start=self.reading['start'], end=self.reading['end'])
        for state in ('unbound', 'pending', 'expired', 'cancelled', 'stale', 'unknown', 'verified'):
            with self.subTest(state=state):
                key = dict(calendar=state, **create)
                if state == 'unbound':
                    self.assertIn('question', self.ask(**key))
                else:
                    link = self.linked(state, **key)
                    if state == 'cancelled':
                        self.assertEqual(self.reply(link, 'cancel', calendar=state)['status'], state)
                    elif state == 'stale':
                        changed = self.reply(link, calendar=state, conflicts=[self.reading])
                        self.assertEqual(changed, {'ask': 'confirmation'})
                    elif state in ('unknown', 'verified'):
                        ready = self.reply(link, calendar=state, conflicts=[])
                        evidence = (dict(error='timeout') if state == 'unknown'
                                    else dict(event=dict(ready['fields'], id='one')))
                        result = self.reply(link, 'resolve', calendar=state, **evidence)
                        self.assertEqual(result['status'], state)
                renamed = dict(key, item='renamed', start='2026-12-19T08:00:00Z',
                               at=1000 if state == 'expired' else 105)
                self.assertEqual(self.prepare(telegram=self.peer, **renamed), {'ask': 'confirmation'})
                self.assertEqual(self.ask(**renamed), {'ask': 'confirmation'})
                self.assertEqual(self.prepare(**renamed), {'ask': 'confirmation'})
                if state == 'pending':
                    self.assertEqual(self.reply(link, calendar=state, at=106, conflicts=[])['status'], 'ready')
                    self.assertNotIn('fields', self.reply(link, calendar=state, at=107, conflicts=[]))
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM operations WHERE item='renamed'").fetchone()[0], 0)

    def test_create_replay_survives_rule_changes_and_preserves_the_shown_category(self):
        self.remember()
        reply = self.linked(**self.lighthouse)
        self.remember(request='change', classification=self.personal)
        renamed = dict(self.lighthouse, item='renamed', start='2026-12-24T04:00:00Z')
        for request in ('msg1', 'new'):
            self.assertEqual(self.prepare(telegram=self.peer, request=request, **renamed), {'ask': 'confirmation'})
        self.assertEqual(self.ask(**renamed), {'ask': 'confirmation'})
        ready = self.reply(reply, conflicts=[])
        self.classified_fields(ready, self.work)
        self.assertEqual(self.reply(reply, 'resolve', error='timeout')['status'], 'unknown')
        self.assertEqual(self.prepare(telegram=self.peer, **renamed), {'ask': 'confirmation'})
        for part, change in [('other', dict(summary='[Черновик] Работа над Маяком')),
                             ('later', dict(end='2026-12-24T13:00:00+07:00'))]:
            fresh = self.prepare(telegram=self.peer, **dict(renamed, item=part, **change))
            self.classified_fields(fresh, self.personal, change.get('summary', self.lighthouse['summary']))

    def test_create_replay_checks_source_and_rendered_titles_even_on_old_receipts(self):
        create = dict(self.lighthouse)
        del create['project']
        custom = dict(self.work, prefix='[Проект]')
        for name, first, retry in [
                ('omitted', dict(override=self.work), {}),
                ('added', {}, dict(override=self.personal)),
                ('changed', dict(override=custom), dict(override=self.personal)),
                ('prefixed', dict(override=custom, summary='[Проект] [Проект] План'),
                 dict(override=self.personal, summary='[Проект] [Проект] План')),
                ('rendered', dict(override=custom, summary='План'), dict(summary='[Проект] План')),
                ('legacy', dict(override=custom), dict(override=self.personal)),
                ('plain', dict(override=self.work), dict(override=self.personal))]:
            with self.subTest(name=name):
                initial = dict(create, calendar=name, telegram=self.peer) | first
                ready = self.prepare(**initial)
                self.assertEqual(ready['status'], 'ready')
                if name in ('legacy', 'plain'):
                    with closing(sqlite3.connect(self.db)) as db, db:
                        # Rebuild the old plan without Telegram or source-title metadata.
                        old = dict(operation='create', fields=ready['fields'])
                        if name == 'legacy':
                            old['classification'] = custom
                        db.execute('UPDATE operations SET plan=? WHERE calendar=?', (json.dumps(old), name))
                replay = dict(create, calendar=name, item='new', telegram=self.peer) | retry
                self.assertEqual(self.prepare(**replay), {'ask': 'confirmation'})
                self.assertEqual(self.ask(**replay), {'ask': 'confirmation'})

    def test_renamed_item_cannot_change_the_action_on_a_pending_occurrence(self):
        event = dict(self.reading, recurringEventId='series', originalStartTime=self.reading['start'])
        link = self.linked(event=event, scope='occurrence')
        renamed = dict(item='b', scope='occurrence', event=dict(event, originalStartTime='2026-12-19T08:00:00Z'))
        self.assertEqual(self.prepare(telegram=self.peer, **renamed), {'ask': 'confirmation'})
        self.assertEqual(self.ask(operation='delete', **renamed), {'ask': 'confirmation'})
        self.assertEqual(self.reply(link, event=event, conflicts=[])['status'], 'ready')

    def test_immediate_telegram_operation_cannot_be_retried_under_a_new_item(self):
        for operation in ('create', 'update', 'delete'):
            with self.subTest(operation=operation):
                values = dict(calendar=operation, operation=operation, event=self.reading, summary='Чтение',
                              start=self.reading['start'], end=self.reading['end'])
                ready = self.prepare(telegram=self.peer, **values)
                self.assertEqual(ready['status'], 'ready')
                unknown = self.run_item('resolve', calendar=operation, error='timeout')
                self.assertEqual(unknown['status'], 'unknown')
                self.assertEqual(self.prepare(telegram=self.peer, **values), unknown)
                self.assertEqual(self.prepare(telegram=self.peer, item='b', **values), {'ask': 'confirmation'})
                self.assertEqual(self.ask(item='b', **values), {'ask': 'confirmation'})
                self.assertEqual(self.prepare(item='b', **values), {'ask': 'confirmation'})
                distinct = dict(values, summary='Обед', event=dict(self.reading, id='two'))
                self.assertEqual(self.prepare(telegram=self.peer, item='b', **distinct)['status'], 'ready')

    def test_telegram_replay_checks_older_receipts_without_an_account(self):
        self.assertEqual(self.prepare(event=self.reading)['status'], 'ready')
        self.assertEqual(self.prepare(telegram=self.peer, item='other', event=self.reading), {'ask': 'confirmation'})
        self.assertEqual(self.ask(item='other'), {'ask': 'confirmation'})
        self.assertEqual(self.prepare(item='other', event=self.reading)['status'], 'ready')

    def test_immediate_receipt_hides_marker_and_rejects_foreign_changes(self):
        foreign = dict(self.peer, account='other')
        ready = self.prepare(telegram=self.peer, override=self.work, **self.lighthouse)
        event = dict(ready['fields'], id='one')
        own = dict(status='unknown', lookup=event['extendedProperties']['private'])
        for action, args in [('status', {}), ('prepare', self.lighthouse), ('resolve', dict(rejected=True)),
                             ('resolve', dict(event=event)), ('confirm', {}), ('cancel', {})]:
            with self.subTest(action=action, args=args):
                self.assertEqual(self.run_item(action, telegram=foreign, **args), {'ask': 'target'})
                self.assertEqual(self.run_item('status', telegram=self.peer), own)
        blocked = self.prepare(telegram=foreign, request='new', event=event)
        self.assertEqual(blocked, {'status': 'unknown'})
        self.assertEqual(self.run_item('resolve', telegram=self.peer, event=event)['status'], 'verified')
        self.assertEqual(self.run_item('followup', telegram=foreign, change='move', minutes=60), {'ask': 'target'})

    def test_dependent_create_checks_both_account_sources_and_accepts_legacy_moves(self):
        text, photo = dict(telegram=self.peer), dict(photoReceipt=True)
        foreign = dict(telegram=dict(self.peer, account='other'))
        for mode, caller, denied in [('bound', text, [foreign, photo]), ('immediate', text, [foreign, photo]),
                                     ('photo', photo, [text, foreign]), ('legacy', text, [])]:
            with self.subTest(mode=mode):
                if mode == 'bound':
                    reply = self.linked(calendar=mode, minutes=60)
                    ready = self.reply(reply, calendar=mode, event=self.reading, conflicts=[])
                else:
                    authority = {} if mode == 'legacy' else caller
                    ready = self.prepare(calendar=mode, event=self.reading, minutes=60, **authority)
                moved = {**self.reading, **ready['fields']}
                result = self.run_item('resolve', calendar=mode, event=moved, **caller)
                self.assertEqual(result['status'], 'verified')
                for other in denied:
                    for ask in (False, True):
                        blocked = self.prepare_mail(calendar=mode, ask=ask, conflicts=[], **other)
                        self.assertEqual(blocked, dict(status='skipped', reason='unverified_dependency'))
                self.assertEqual(self.prepare_mail(calendar=mode, **caller)['status'], 'ready')

    def test_adapter_context_and_renamed_items_do_not_expose_or_reopen_other_receipts(self):
        create = dict(operation='create', summary='Чтение', start=self.reading['start'], end=self.reading['end'])
        photo, text = dict(photoReceipt=True), dict(telegram=self.peer)
        for calendar, own, other in [('text', text, photo), ('photo', photo, text)]:
            with self.subTest(calendar=calendar):
                ready = self.prepare(calendar=calendar, **own, **create)
                event = dict(ready['fields'], id='one')
                self.assertEqual(self.prepare(calendar=calendar, item='renamed', **other, **create),
                                 {'ask': 'confirmation'})
                self.assertEqual(self.prepare(calendar=calendar, request='new', event=event, **other),
                                 {'status': 'unknown'})
                self.assertEqual(self.run_item('resolve', calendar=calendar, event=event, **own)['status'], 'verified')
                self.assertEqual(self.run_item('context', calendar=calendar, **other), {'ask': 'target'})

    def test_photo_replay_keeps_untagged_receipts_and_local_cli_can_reconcile_all_origins(self):
        for calendar, origin in [('legacy', {}), ('photo', dict(photoReceipt=True)), ('text', dict(telegram=self.peer))]:
            with self.subTest(calendar=calendar):
                ready = self.run_cli('prepare', calendar=calendar, **origin, operation='delete', event=self.event)
                unknown = dict(status='unknown', lookup=ready['fields'])
                self.assertEqual(self.run_cli('status', calendar=calendar), unknown)
                if calendar == 'legacy':
                    self.assertEqual(self.run_cli('prepare', calendar=calendar, photoReceipt=True,
                                                  operation='delete', event=self.event), unknown)
                self.assertEqual(self.run_cli('resolve', calendar=calendar, event=dict(self.event, status='cancelled')),
                                 {'status': 'verified'})
                self.assertEqual(self.run_cli('status', calendar=calendar, **origin), {'status': 'verified'})

    def test_concurrent_renamed_items_get_one_write_or_question(self):
        for ask in (True, False):
            with self.subTest(ask=ask):
                start = Barrier(2, timeout=5)

                def worker(part):
                    start.wait()
                    return self.ask(item=part, calendar=str(ask), ask=ask)

                with ThreadPoolExecutor(max_workers=2) as pool:
                    outcomes = list(pool.map(worker, ('a', 'b')))
                self.assertIn({'ask': 'confirmation'}, outcomes)
                self.assertEqual(sum(('question' if ask else 'fields') in result for result in outcomes), 1)

    def test_identical_questions_on_separate_requests_allow_one_reply_each(self):
        create = dict(operation='create', summary='Чтение', start=self.reading['start'], end=self.reading['end'])
        first = self.linked('20', request='10', **create)
        second = self.linked('21', request='11', **create)
        self.assertEqual(first['question'], second['question'])
        markers = set()
        for question, original, answer in ((second, '11', '30'), (first, '10', '31')):
            ready = self.reply(question, request=answer, conflicts=[])
            self.assertEqual((ready['status'], ready['request']), ('ready', original))
            markers.add(ready['fields']['extendedProperties']['private']['pantheonRequest'])
            self.assertEqual(self.reply(question, request=answer, conflicts=[])['status'], 'unknown')
        self.assertEqual(len(markers), 2)

    def test_reply_never_falls_back_to_fresh_prepare_or_a_caller_selected_item(self):
        reply = self.linked()
        invalid = [dict(reply, chat='456'), dict(reply, account='other'), dict(reply, replyTo='unknown'),
                   dict(reply, question=reply['question'] + ' '), dict(reply, forwarded=True),
                   dict(reply, quote='Да'), {k: v for k, v in reply.items() if k != 'question'}]
        for telegram in invalid + [reply]:
            with self.subTest(telegram=telegram):
                result = self.prepare(telegram=telegram, request='30', item='new')
                self.assertNotIn('fields', result)
                if telegram != reply:
                    self.assertNotIn('target', self.reply(telegram, 'context'))
                    self.assertNotIn('fields', self.reply(telegram, event=self.reading, conflicts=[]))
        for changes in [dict(calendar='other'), dict(owner='456'), dict(item='a'), dict(revision=1)]:
            self.assertNotIn('fields', self.reply(reply, event=self.reading, conflicts=[], **changes))
        self.assertEqual(self.reply(reply, event=self.reading, conflicts=[])['status'], 'ready')
        self.assertNotIn('fields', self.prepare(telegram=reply, request='30', item='new'))

    def test_fresh_create_checks_only_active_questions_for_this_owner_calendar_and_account(self):
        create = dict(operation='create', summary='Чтение', start=self.reading['start'], end=self.reading['end'])
        reply = self.linked(**create)
        fresh = dict(create, telegram=self.peer, request='new', item='other')
        self.assertEqual(self.prepare(**dict(fresh, at=999)), {'ask': 'confirmation'})
        for index, change in enumerate([
                dict(summary='Обед'), dict(end='2026-12-19T16:30:00+07:00'),
                dict(start='2026-12-19T15:30:00+07:00'), dict(calendar='other'),
                dict(telegram=dict(self.peer, account='other')),
                dict(owner='456', telegram=dict(self.peer, chat='456')), dict(at=1000)]):
            with self.subTest(change=change):
                result = self.prepare(**dict(fresh, request=f'other-{index}', **change))
                self.assertEqual(result['status'], 'ready')
        self.assertEqual(self.reply(reply, 'cancel')['status'], 'cancelled')
        self.assertEqual(self.prepare(**fresh)['status'], 'ready')

    def test_pending_changes_protect_the_provider_target_across_requests(self):
        event = dict(self.reading, recurringEventId='series', originalStartTime=self.reading['start'])
        for operation in ('update', 'delete'):
            with self.subTest(operation=operation):
                self.linked(operation, calendar=operation, operation=operation, event=event, scope='occurrence')
                fresh = dict(telegram=self.peer, calendar=operation, request='new', item='other', scope='occurrence')
                equivalent = dict(event, originalStartTime={'dateTime': '2026-12-19T08:00:00Z'})
                for change in ('update', 'delete'):
                    result = self.prepare(**fresh, operation=change, event=equivalent, minutes=60)
                    self.assertEqual(result, {'ask': 'confirmation'})
                self.assertEqual(self.prepare(**dict(fresh, scope=None), event=self.reading), {'ask': 'confirmation'})
                self.assertEqual(self.prepare(**fresh, event=dict(self.reading, recurringEventId='series')),
                                 {'ask': 'confirmation'})
                # The denied request still has no receipt. A separate question is allowed.
                self.linked('new-' + operation, request='new', item='other', calendar=operation,
                            operation=operation, event=event, scope='occurrence')
                for index, other in enumerate([dict(event, id='two'), dict(event, recurringEventId='other'),
                                               dict(event, originalStartTime=event['end'])]):
                    result = self.prepare(**dict(fresh, item=str(index)), event=other, operation=operation)
                    self.assertEqual(result['status'], 'ready')

    def test_unknown_change_blocks_other_questions_and_immediate_writes_on_the_same_event(self):
        for first in ('update', 'delete'):
            for second in ('update', 'delete'):
                with self.subTest(first=first, second=second):
                    key = dict(calendar=first + second)
                    a = self.linked('a' + key['calendar'], request='1', operation=first, **key)
                    b = self.linked('b' + key['calendar'], request='2', operation=second, **key)
                    self.assertEqual(self.reply(a, event=self.reading, conflicts=[], **key)['status'], 'ready')
                    self.assertEqual(self.reply(a, 'resolve', error='timeout', **key)['status'], 'unknown')
                    blocked = self.reply(b, event=self.reading, conflicts=[], **key)
                    self.assertEqual(blocked, dict(status='unknown', lookup={'eventId': 'one'}, request='2', item='a'))
                    for args in ({}, dict(telegram=self.peer), dict(telegram=dict(self.peer, account='other'))):
                        later = self.prepare(request='3', at=103, event=self.reading, operation=second, **args, **key)
                        self.assertEqual(later.get('status'), 'unknown')
                        self.assertNotIn('fields', later)
                    other = self.prepare(request='4', at=103, telegram=self.peer,
                                         event=dict(self.reading, id='two'), **key)
                    self.assertEqual(other['status'], 'ready')
                    self.assertEqual(self.reply(a, 'resolve', rejected=True, **key)['status'], 'failed')
                    self.assertEqual(self.reply(b, event=self.reading, conflicts=[], **key)['status'], 'ready')

    def test_concurrent_replies_to_different_questions_grant_only_one_change_per_event(self):
        questions = [self.linked('20', request='1'), self.linked('21', request='2', operation='delete')]
        start = Barrier(2, timeout=5)

        def confirm(question):
            start.wait()
            return self.reply(question, request=question['replyTo'] + '0', event=self.reading, conflicts=[])

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(confirm, questions))
        self.assertCountEqual([result['status'] for result in results], ['ready', 'unknown'])
        self.assertEqual(sum('fields' in result for result in results), 1)

    def test_unknown_immediate_change_blocks_only_matching_or_ambiguous_occurrences(self):
        event = dict(self.reading, recurringEventId='series', originalStartTime=self.reading['start'])
        ready = self.prepare(telegram=self.peer, request='move', event=event, scope='occurrence')
        self.assertEqual(ready['status'], 'ready')
        self.assertEqual(self.prepare(telegram=self.peer, request='plain', event=self.reading, at=1001)['status'],
                         'unknown')
        for index, other in enumerate([dict(event, id='two'), dict(event, recurringEventId='other'),
                                       dict(event, originalStartTime=event['end'])]):
            fresh = self.prepare(telegram=self.peer, request=str(index), event=other, scope='occurrence', at=1001)
            self.assertEqual(fresh['status'], 'ready')

    def test_legacy_and_text_changes_share_ambiguity_but_only_text_questions_guard_new_messages(self):
        self.linked()
        self.assertEqual(self.prepare(request='photo', event=self.reading, ask=True)['status'], 'confirm')
        choices = self.reply(self.peer)
        self.assertEqual(choices['ask'], 'target')
        self.assertEqual(len(choices['choices']), 1)
        self.assertRegex(choices['choices'][0], 'Перенести.*Чтение.*14:30')
        self.assertEqual(self.prepare(request='new', event=self.reading, telegram=self.peer), {'ask': 'confirmation'})
        self.assertEqual(self.prepare(request='legacy', event=self.reading)['status'], 'ready')
        other = dict(self.reading, id='two')
        self.assertEqual(self.prepare(request='photo-2', event=other, ask=True)['status'], 'confirm')
        self.assertEqual(self.prepare(request='text-2', event=other, telegram=self.peer)['status'], 'ready')

    def test_followup_stales_binding_even_if_shown_interval_is_unchanged(self):
        reply = self.linked()
        correction = self.run_item('followup', change='move', minutes=-30, correction=True)
        self.assertEqual(correction['revision'], 1)
        self.assertNotIn('target', self.reply(reply, 'context'))
        self.assertNotIn('fields', self.reply(reply, event=self.reading, conflicts=[], revision=1))
        self.assertNotIn('fields', self.run_item('confirm', revision=1))
        self.assertNotEqual(self.bind(dict(correction, question=reply['question']), '21').get('status'), 'bound')

    def test_evidence_required_and_change_permanently_invalidates_reply(self):
        self.assertNotIn('question', self.prepare(telegram=self.peer, ask=True, event=self.reading))
        self.assertNotIn('question', self.ask(event=self.event))
        self.assertNotIn('question', self.ask(conflicts=[{}]))
        target = dict(self.reading, etag='original')
        conflict = dict(self.reading, id='another', summary='Звонок', etag='v1')
        for index, changes in enumerate([
                dict(event=dict(target, id='other')), dict(event=dict(target, etag='new')),
                dict(event=dict(target, summary='Работа')), dict(event=dict(target, status='cancelled')),
                dict(event=dict(target, start='2026-12-19T14:00:00+07:00')), dict(event=None),
                dict(conflicts=[]), dict(conflicts=None), dict(conflicts=[dict(conflict, etag='v2')]),
                dict(conflicts=[dict(conflict, id='new')]), dict(conflicts=[dict(conflict, summary='Другое')]),
                dict(conflicts=[dict(conflict, end='2026-12-19T16:30:00+07:00')])]):
            with self.subTest(changes=changes):
                original = dict(event=target, conflicts=[conflict])
                reply = self.linked(str(index), request=str(index), operation='delete' if index % 2 else 'update',
                                    **original)
                self.assertEqual(self.reply(reply, **{**original, **changes})['ask'], 'confirmation')
                self.assertNotIn('fields', self.reply(reply, **original))
                self.assertNotIn('fields', self.run_item('confirm', request=str(index)))

    def test_reply_rechecks_occurrence_marker_and_color_on_target_and_conflicts(self):
        source = dict(self.reading, recurringEventId='series', originalStartTime=self.reading['start'],
                      colorId='9', extendedProperties={'private': {'pantheonRequest': 'original'}})
        changed = [dict(source, originalStartTime=source['end']), dict(source, colorId='2'),
                   dict(source, extendedProperties={}),
                   dict(source, extendedProperties={'private': {'pantheonRequest': 'original', 'note': 'new'}}),
                   dict(source, extendedProperties={'private': {'pantheonRequest': 'other'}})]
        for index, event in enumerate(changed):
            for kind in ('target', 'conflict'):
                with self.subTest(kind=kind, index=index):
                    key = f'{kind}-{index}'
                    original = dict(event=source, conflicts=[dict(source, id='two')])
                    reply = self.linked(key, request=key, scope='occurrence', **original)
                    changes = dict(event=event) if kind == 'target' else dict(conflicts=[dict(event, id='two')])
                    self.assertEqual(self.reply(reply, **{**original, **changes}), {'ask': 'confirmation'})
                    self.assertNotIn('fields', self.reply(reply, **original))

    def test_linked_classified_move_waits_for_matching_readback_and_label_before_slot_release(self):
        source = dict(self.reading, recurringEventId='series', originalStartTime=self.reading['start'],
                      extendedProperties={'private': {'pantheonRequest': 'original'}})
        reply = self.linked(event=source, scope='occurrence', override=self.work, minutes=60, requireLabel=True)
        self.assertIn('[work] Чтение', reply['question'])
        equivalent = dict(source, originalStartTime={'dateTime': '2026-12-19T08:00:00Z'})
        ready = self.reply(reply, event=equivalent, conflicts=[])
        fields = self.classified_fields(ready, self.work, 'Чтение')
        moved = {**source, **fields}
        partial = self.reply(reply, 'resolve', event=dict(moved, colorId='2'))
        self.assertEqual(partial['color'], 'unknown')
        self.assertEqual(self.reply(reply, 'status'), partial)
        self.assertEqual(self.prepare_mail()['reason'], 'unverified_dependency')
        pending = self.reply(reply, 'resolve', event=moved, readbackToken='check')
        self.assertEqual(pending['labelStatus'], 'unknown')
        self.assertEqual(self.prepare_mail()['reason'], 'unverified_dependency')
        verified = self.reply(reply, 'resolve', event=moved, readbackToken='check', verifiedLabel='work')
        self.assertEqual(verified['labelStatus'], 'verified')
        self.assertEqual(self.prepare_mail()['status'], 'ready')
        self.assertNotIn('fields', self.reply(reply, event=source, conflicts=[]))

    def test_reply_respects_pending_and_newly_verified_category_changes(self):
        reply = self.linked()
        other = self.prepare(request='other', event=self.reading, override=self.personal)
        blocked = self.reply(reply, event=self.reading, conflicts=[])
        self.assertEqual(blocked, dict(status='unknown', lookup={'eventId': 'one'}, request='msg1', item='a'))
        self.resolve_classified('other', {**self.reading, **other['fields']}, self.personal)
        self.assertEqual(self.reply(reply, event=self.reading, conflicts=[]), {'ask': 'target'})
        self.assertNotIn('target', self.reply(reply, 'context'))

    def test_canonical_evidence_accepts_reordered_conflicts_and_equivalent_offsets_once(self):
        conflicts = [dict(self.reading, id='x'), dict(self.reading, id='y')]
        reply = self.linked(operation='delete', conflicts=conflicts)
        original = dict(self.reading, start={'dateTime': '2026-12-19T08:00:00Z'})
        start = Barrier(2, timeout=5)

        def confirm(_):
            start.wait()
            return self.reply(reply, event=original, conflicts=conflicts[::-1])

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(confirm, range(2)))
        self.assertCountEqual([result['status'] for result in outcomes], ['ready', 'unknown'])
        self.assertEqual(self.reply(reply, 'resolve', event=dict(original, status='cancelled'))['status'], 'verified')

    def run_cli(self, action, **values):
        cli = Path(__file__).resolve().parents[1] / 'pantheon-calendar'
        self.assertTrue(cli.is_file(), 'calendar helper missing')
        payload = dict(self.ref, action=action, **values)
        result = subprocess.run([cli, '--state-dir', self.root], input=json.dumps(payload),
                                capture_output=True, text=True, check=True, timeout=10)
        return json.loads(result.stdout)

    def test_cli_round_trip(self):
        data = self.run_cli('prepare', operation='delete', event=self.event)
        self.assertEqual(data['fields'], {'eventId': 'one'})
        self.assertEqual(self.run_cli('status')['status'], 'unknown')

    def test_cli_duplicate_needs_its_own_question_and_leaves_no_receipt(self):
        create = dict(operation='create', summary='Чтение', start=self.reading['start'], end=self.reading['end'])
        for request, question_id in [('10', '20'), ('11', '21')]:
            key = dict(request=request, telegram=self.peer)
            if request == '11':
                duplicate = dict(create, start='2026-12-19T08:00:00Z', end='2026-12-19T09:00:00Z')
                self.assertEqual(self.run_cli('prepare', **key, **duplicate), {'ask': 'confirmation'})
                with closing(sqlite3.connect(self.root / 'calendar.sqlite')) as db:
                    self.assertEqual(db.execute('SELECT count(*) FROM operations').fetchone()[0], 1)
            pending = self.run_cli('prepare', **key, **create, ask=True, conflicts=[])
            self.assertEqual(self.run_cli('bind', **key, questionId=question_id, question=pending['question'],
                                          revision=pending['revision']), {'status': 'bound'})
        self.assertEqual(self.run_cli('context', telegram=self.peer),
                         {'ask': 'target', 'choices': ['Добавить «Чтение» 19.12.2026 15:00–16:00'] * 2})

    def test_cli_legacy_changes_without_titles_keep_named_and_timed_choices(self):
        for request, event in [('10', self.reading), ('11', dict(self.event, id='two', summary='Ужин'))]:
            key = dict(request=request, telegram=self.peer)
            pending = self.run_cli('prepare', **key, operation='delete', event=event, ask=True, conflicts=[])
            self.assertEqual(self.run_cli('bind', **key, questionId='q' + request, question=pending['question'],
                                          revision=pending['revision']), {'status': 'bound'})
        choices = self.run_cli('context', telegram=self.peer)
        self.assertEqual(choices['ask'], 'target')
        self.assertEqual(len(choices['choices']), 2)
        self.assertRegex(choices['choices'][0], 'Ужин.*23:30')
        self.assertRegex(choices['choices'][1], 'Чтение.*15:00')
        for operation in ('update', 'delete'):
            pending = self.run_cli('prepare', request=operation, operation=operation, event=dict(self.event, id='three'),
                                   change='move', minutes=30, ask=True)
            self.assertEqual(pending['status'], 'confirm')
            self.assertEqual(self.run_cli('context', telegram=self.peer), choices)

    def test_cli_cancel_then_late_yes(self):
        pending = self.run_cli('prepare', operation='update', event=self.event,
                               change='move', minutes=-30, ask=True)
        self.assertEqual(pending['status'], 'confirm')
        self.assertEqual(self.run_cli('cancel'), {'status': 'cancelled'})
        self.assertEqual(self.run_cli('confirm'), {'status': 'cancelled'})
