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
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = self.root / 'events.sqlite'
        self.ref = dict(owner='123', calendar='primary', request='msg1', item='a')
        self.event = dict(id='one', start={'dateTime': '2026-12-19T23:30:00+07:00'},
                          end={'dateTime': '2026-12-20T01:00:00+07:00'})
        self.reading = dict(id='one', summary='Чтение', start='2026-12-19T15:00:00+07:00',
                            end='2026-12-19T16:00:00+07:00')

        self.book = dict(id='one', summary='Чтение', **self.window('12:00', '13:00'))
        self.call = dict(id='two', summary='Звонок', **self.window('13:00', '14:00'))
        self.first = dict(request='msg1', item='a')
        self.lunch = dict(request='msg2', item='b')
        self.latest = dict(request='msg3', item='c')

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
        event = dict(move['fields'], id='one')
        self.assertEqual(self.run_item('resolve', item=item, event=event)['status'], 'verified')

    @staticmethod
    def window(start, end):
        return {key: f'2026-12-19T{hour}:00+07:00' for key, hour in [('start', start), ('end', end)]}

    def stage_pair(self, *others):
        self.events = [self.book, *others]
        reading = self.run_item('stage', operation='update', event=self.book, events=self.events,
                                **self.window('12:00', '12:30'))
        self.assertNotIn('fields', reading)
        lunch = self.run_item('stage', **self.lunch, related=self.first, revision=reading['revision'],
                              operation='create', summary='Обед', events=self.events, **self.window('12:30', '13:00'))
        self.assertNotIn('fields', lunch)
        self.assertEqual(lunch['conflicts'], [])
        return lunch

    def correct_lunch(self, revision, **kwargs):
        return self.run_item('stage', **self.latest, replaces=self.lunch, revision=revision,
                             operation='create', summary='Обед', events=self.events,
                             **self.window('12:30', '13:10'), **kwargs)

    def test_separate_turns_compare_only_final_intervals(self):
        for others in ([], [self.call]):
            with self.subTest(call=bool(others)):
                self.db = self.root / f'group-{len(others)}.sqlite'
                lunch = self.stage_pair(*others)
                result = self.correct_lunch(lunch['revision'])
                self.assertEqual(result['conflicts'], [self.window('13:00', '13:10')] if others else [])
                self.assertNotIn('fields', result)
                self.assertIn('12:00–12:30', result['summary'])
                self.assertIn('12:30–13:10', result['summary'])
                self.assertEqual(result['summary'].count('?'), len(others))

    def advance(self, result, **kwargs):
        args = dict(request='msg4', item='decision', related=self.first, revision=result['revision'],
                    events=self.events)
        return self.run_item('advance', **{**args, **kwargs})

    def settle(self, ready, **kwargs):
        return self.run_item('settle', request='msg5', item='check', related=ready['write'], **kwargs)

    def test_lunch_staged_first_waits_for_shortening_even_with_approved_overlap(self):
        for end, outcome in [('12:30', 'verified'), ('12:30', 'failed'), ('12:30', 'unknown'),
                             ('12:45', 'verified')]:
            with self.subTest(end=end, outcome=outcome):
                self.db = self.root / f'reverse-{end}-{outcome}.sqlite'
                self.events = [self.book]
                lunch = self.run_item('stage', **self.lunch, operation='create', summary='Обед',
                                      events=self.events, **self.window('12:30', '13:00'))
                pair = self.run_item('stage', related=self.lunch, revision=lunch['revision'],
                                     operation='update', event=self.book, events=self.events,
                                     **self.window('12:00', end))
                approval = end == '12:45'
                self.assertEqual(pair['conflicts'], [self.window('12:30', end)] if approval else [])
                first = self.advance(pair, approved=approval)
                self.assertEqual(first['write'], self.first)
                if outcome == 'verified':
                    self.events = [dict(self.book, **first['fields'])]
                    settled = self.settle(first, event=self.events[0])
                    self.assertNotIn('fields', self.advance(settled, events=[self.book]))
                    self.assertEqual(self.advance(settled)['write'], self.lunch)
                else:
                    evidence = dict(rejected=True) if outcome == 'failed' else dict(error='timeout')
                    settled = self.settle(first, **evidence)
                    self.assertEqual(settled['status'], outcome)
                    self.assertNotIn('fields', self.advance(settled, related=self.lunch, approved=True))

    def test_swap_cannot_start_while_each_move_needs_the_other_slot(self):
        self.events = [self.book, self.call]
        move = self.run_item('stage', operation='update', event=self.book, events=self.events,
                             **self.window('13:00', '14:00'))
        swap = self.run_item('stage', **self.latest, related=self.first, revision=move['revision'],
                             operation='update', event=self.call, events=self.events,
                             **self.window('12:00', '13:00'))
        self.assertEqual(swap['conflicts'], [])
        for ref in (self.first, self.latest):
            result = self.advance(swap, related=ref, approved=True)
            self.assertEqual(result['status'], 'blocked')
            self.assertNotIn('fields', result)
        self.assertEqual(self.run_item('inspect', related=self.first), swap)

    def test_approval_applies_only_to_shown_final_pair_and_once(self):
        lunch = self.stage_pair(self.call)
        final = self.correct_lunch(lunch['revision'])
        self.assertEqual(final['status'], 'confirm')
        self.assertEqual(self.advance(final)['status'], 'confirm')
        for rev in (lunch['revision'], True, '3', 3.0, None):
            self.assertNotIn('fields', self.advance(final, revision=rev, approved=True))
        for action in ('prepare', 'followup', 'confirm', 'cancel', 'resolve'):
            self.assertNotIn('fields', self.run_item(action, **self.latest, revision=final['revision']))
        self.assertEqual(self.run_item('stage', **self.lunch)['status'], 'superseded')
        self.assertEqual(self.correct_lunch(lunch['revision']), final)
        self.assertNotIn('fields', self.advance(final, related=self.lunch, approved=True))
        self.assertNotIn('fields', self.run_item('prepare', **self.lunch))
        first = self.advance(final, approved=True)
        self.assertEqual((first['status'], first['write'], first['operation']), ('ready', self.first, 'update'))
        self.assertNotIn('fields', self.advance(final, approved=True))
        self.events[0] = dict(self.book, **first['fields'])
        result = self.settle(first, event=self.events[0])
        self.assertIn('Проверено — Чтение 12:00–12:30', result['summary'])
        self.assertIn('В плане — Обед 12:30–13:10', result['summary'])
        self.assertNotIn('fields', self.advance(final, approved=True))
        second = self.advance(result)
        self.assertEqual((second['status'], second['write'], second['operation']), ('ready', self.latest, 'create'))
        self.assertEqual(second['fields']['end'], self.window('12:30', '13:10')['end'])
        created = dict(second['fields'], id='three')
        self.assertEqual(self.settle(second, event=dict(created, extendedProperties={}))['status'], 'unknown')
        done = self.settle(second, event=created)
        self.assertEqual(done['status'], 'verified')
        self.assertEqual(done['summary'].count('Проверено'), 2)
        self.assertNotIn('fields', self.advance(done))
        self.assertEqual(self.correct_lunch(lunch['revision']), done)

    def test_unrelated_turns_and_scopes_do_not_join(self):
        pair = self.stage_pair()
        for change in (dict(owner='other'), dict(calendar='other'), dict(related=dict(self.first, owner='123')),
                       dict(related=dict(self.first, calendar='primary')), dict(related=dict(self.first, item='x'))):
            self.assertNotIn('fields', self.advance(pair, **change))
            self.assertNotIn('summary', self.run_item('inspect', **{'related': self.first, **change}))
        standalone = self.prepare(item='independent')
        self.assertEqual(standalone['status'], 'ready')
        self.assertEqual(self.run_item('inspect', related=self.lunch), pair)

    def test_stale_snapshots_and_changed_conflicts_need_new_decision(self):
        pair = self.stage_pair()
        moved = dict(self.book, **self.window('12:00', '12:50'))
        for events in ([], [moved], [dict(self.book, status='cancelled')], [dict(self.book, id='other')]):
            self.assertNotIn('fields', self.advance(pair, events=events, approved=True))
        call = dict(self.call, **self.window('12:45', '13:30'))
        result = self.advance(pair, events=[self.book, call], approved=True)
        self.assertEqual(result['status'], 'confirm')
        self.assertEqual(result['conflicts'], [self.window('12:45', '13:00')])
        changed = self.advance(result, events=[self.book, dict(call, id='other')], approved=True)
        self.assertEqual(changed['status'], 'confirm')
        self.assertGreater(changed['revision'], result['revision'])
        self.assertNotIn('fields', self.advance(result, approved=True))

    def test_internal_overlap_and_replacing_another_item_invalidate_approval(self):
        pair = self.stage_pair()
        extended = self.run_item('stage', **self.latest, replaces=self.first, revision=pair['revision'],
                                 operation='update', event=self.book, events=self.events,
                                 **self.window('12:00', '12:45'))
        self.assertEqual(extended['conflicts'], [self.window('12:30', '12:45')])
        self.assertNotIn('fields', self.advance(pair, related=self.lunch, approved=True))
        self.assertNotIn('fields', self.run_item('confirm', **self.lunch, revision=extended['revision']))
        self.assertEqual(self.advance(extended, related=self.lunch, approved=True)['write'], self.latest)

    def test_pending_expiry_and_concurrent_advance_after_reopen(self):
        pair = self.stage_pair()
        self.assertEqual(self.advance(pair, at=1000)['status'], 'expired')
        self.assertEqual(self.correct_lunch(pair['revision'], at=1000)['status'], 'expired')
        start = Barrier(2, timeout=5)

        def worker(i):
            start.wait()
            return self.advance(pair, request=f'decision{i}')

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(worker, range(2)))
        self.assertEqual(sum('fields' in r for r in results), 1)
        current = self.run_item('inspect', related=self.lunch)
        self.assertEqual(current['status'], 'unknown')
        self.assertEqual(current['lookup'], {'eventId': 'one'})
        self.assertNotIn('fields', self.advance(current))
        self.assertEqual(self.settle(current, error='timeout'), current)
        self.assertEqual(self.settle(current, event=self.book), current)
        self.assertNotIn('fields', self.run_item('confirm', **self.lunch))
        failed = self.settle(current, rejected=True)
        self.assertEqual(failed['status'], 'failed')
        self.assertNotIn('fields', self.advance(failed, related=self.lunch, approved=True))
        self.assertNotIn('fields', self.run_item('confirm', **self.lunch))
        self.assertNotIn('Проверено', failed['summary'])

    def test_link_to_immediate_single_and_partial_failure(self):
        first = self.prepare(event=self.book, change='shorten', minutes=30)
        self.events = [self.book]
        group = self.run_item('stage', **self.lunch, related=self.first, revision=0,
                              operation='create', summary='Обед', events=self.events, **self.window('12:30', '13:00'))
        self.assertEqual(group['status'], 'unknown')
        self.assertNotIn('fields', self.advance(group))
        self.events[0] = dict(self.book, **first['fields'])
        settled = self.settle(group, event=self.events[0])
        self.assertNotIn('fields', self.advance(settled, events=[self.book]))
        write = self.advance(settled)
        self.assertEqual(write['write'], self.lunch)
        result = self.settle(write, rejected=True)
        self.assertEqual(result['status'], 'failed')
        self.assertIn('Проверено', result['summary'])
        self.assertIn('Отклонено', result['summary'])
        self.assertNotIn('fields', self.advance(result))

    def test_issued_create_must_be_read_back_before_targeted_correction(self):
        self.events = []
        write = self.run_item('prepare', **self.lunch, operation='create', summary='Обед',
                              **self.window('12:30', '13:00'))
        wait = self.correct_lunch(0)
        self.assertEqual(wait['status'], 'unknown')
        self.assertEqual(wait['lookup'], write['fields']['extendedProperties']['private'])
        current = dict(write['fields'], id='existing')
        verified = self.settle(wait, event=current)
        self.assertEqual(verified['status'], 'verified')
        self.events = [current]
        self.assertEqual(self.correct_lunch(0)['status'], 'stale')

        def update(event, **ref):
            return self.run_item('stage', **ref, operation='update', replaces=self.lunch, revision=0,
                                 event=event, events=[event], **self.window('12:30', '13:10'))

        self.assertEqual(update(dict(current, id='wrong'), **self.latest)['status'], 'stale')
        corrected = update(current, **self.latest)
        self.assertNotIn('fields', corrected)
        self.assertNotEqual(update(current, request='msg6', item='again')['status'], 'staged')
        ready = self.advance(corrected, related=self.latest)
        self.assertEqual(ready['operation'], 'update')
        self.assertEqual(ready['fields']['eventId'], 'existing')
        self.assertEqual(ready['write'], self.latest)

    def test_verified_source_cannot_spawn_two_outstanding_corrections(self):
        self.prepare(event=self.book, change='shorten', minutes=30)
        current = dict(self.book, **self.window('12:00', '12:30'))
        self.run_item('resolve', event=current)
        self.events = [current]

        def correct(ref, revision, **turn):
            return self.run_item('stage', **turn, operation='update', event=current, events=self.events,
                                 replaces=ref, revision=revision, **self.window('12:00', '12:20'))

        staged = correct(self.first, 0, **self.lunch)
        write = self.advance(staged, related=self.lunch)
        self.assertEqual(write['status'], 'ready')
        self.assertNotIn('revision', correct(self.first, 0, **self.latest))
        self.assertNotIn('fields', self.advance(staged, related=self.latest))
        self.assertEqual(self.run_item('status', **self.first)['status'], 'verified')
        old = self.run_item('inspect', related=self.first)
        self.assertEqual(old['status'], 'verified')
        self.assertIn('12:00–12:30', old['summary'])

        current = dict(current, **write['fields'])
        self.events = [current]
        done = self.settle(write, event=current)
        self.assertEqual(correct(self.lunch, done['revision'], **self.latest)['status'], 'staged')
        self.assertEqual(self.run_item('inspect', related=self.lunch)['status'], 'verified')
        self.assertNotIn('fields', self.advance(done, related=self.lunch))

    def test_legacy_proposal_replacement_and_linked_dependency_cannot_bypass_group(self):
        self.prepare(event=self.book, change='shorten', minutes=30, ask=True)
        self.events = [self.book]
        result = self.run_item('stage', **self.lunch, replaces=self.first, revision=0, ask=True,
                               operation='update', event=self.book, events=self.events, **self.window('12:00', '12:20'))
        self.assertEqual(result['status'], 'confirm')
        self.assertEqual(self.run_item('confirm')['status'], 'superseded')
        self.assertNotIn('fields', self.advance(result, related=self.lunch))
        self.assertNotIn('fields', self.run_item('confirm', **self.lunch, revision=result['revision']))

        self.verify_move(item='move')
        self.assertEqual(self.prepare_mail(dependsOn='move', ask=True)['status'], 'confirm')
        moved = dict(self.reading, **self.window('16:00', '17:00'))
        group = self.run_item('stage', **self.latest, replaces=dict(request='msg1', item='move'),
                              revision=0, operation='update', event=moved, events=[moved], **self.window('15:00', '16:00'))
        self.assertEqual(group['status'], 'staged')
        self.assertNotIn('fields', self.run_item('confirm', item='mail'))
        self.assertNotIn('fields', self.prepare_mail(item='other', dependsOn='move'))

    def test_lost_create_holds_correction_until_marker_readback(self):
        pair = self.stage_pair()
        first = self.advance(pair)
        self.events = [dict(self.book, **first['fields'])]
        result = self.settle(first, event=self.events[0])
        second = self.advance(result)
        self.settle(second, error='timeout')
        waiting = self.correct_lunch(pair['revision'])
        self.assertEqual(waiting['status'], 'unknown')
        self.assertEqual(waiting['lookup'], second['fields']['extendedProperties']['private'])
        self.assertNotIn('fields', self.advance(waiting, approved=True))
        self.assertEqual(self.settle(second, event=dict(second['fields'], id='active'))['status'], 'verified')

    def test_preexisting_unknown_receipt_survives_additive_schema_change(self):
        plan = dict(operation='update', original=self.window('12:00', '13:00'), series=None,
                    fields=dict(eventId='one', **self.window('12:00', '12:30')))
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("""CREATE TABLE operations (
                owner TEXT, calendar TEXT, request TEXT, item TEXT, status TEXT, plan TEXT, touched INTEGER,
                PRIMARY KEY(owner, calendar, request, item))""")
            db.execute('INSERT INTO operations VALUES (?,?,?,?,?,?,?)',
                       ('123', 'primary', 'msg1', 'a', 'unknown', json.dumps(plan), 99))
        self.assertEqual(self.run_item('status'), dict(status='unknown', lookup=dict(eventId='one')))
        group = self.run_item('stage', **self.lunch, related=self.first, revision=0, operation='create',
                              summary='Обед', events=[self.book], **self.window('12:30', '13:00'))
        self.events = [dict(self.book, **plan['fields'])]
        self.assertNotIn('fields', self.advance(group))
        self.assertEqual(self.run_item('resolve', event=self.events[0]), {'status': 'verified'})
        self.assertNotIn('fields', self.advance(group))
        current = self.run_item('inspect', related=self.lunch)
        self.assertEqual(self.advance(current)['write'], self.lunch)

    def test_changed_event_version_blocks_approval(self):
        self.book['etag'] = 'before'
        pair = self.stage_pair()
        result = self.advance(pair, events=[dict(self.book, etag='after')], approved=True)
        self.assertEqual(result['status'], 'stale')
        self.assertNotIn('fields', result)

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
