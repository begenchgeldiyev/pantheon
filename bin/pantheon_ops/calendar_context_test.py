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

    def test_cli_cancel_then_late_yes(self):
        pending = self.run_cli('prepare', operation='update', event=self.event,
                               change='move', minutes=-30, ask=True)
        self.assertEqual(pending['status'], 'confirm')
        self.assertEqual(self.run_cli('cancel'), {'status': 'cancelled'})
        self.assertEqual(self.run_cli('confirm'), {'status': 'cancelled'})
