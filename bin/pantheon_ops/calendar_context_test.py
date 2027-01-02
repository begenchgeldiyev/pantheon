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
        event = {**self.reading, **move['fields']}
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
                    stale = self.advance(settled, events=[self.book])
                    self.assertNotIn('fields', stale)
                    self.assertEqual(self.advance(stale, approved=approval)['write'], self.lunch)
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

    def test_stale_target_revokes_approval_only_for_current_revision(self):
        self.book['extendedProperties'] = {'private': {'pantheonRequest': 'original'}}
        marker = dict(extendedProperties={'private': {'pantheonRequest': 'changed'}})
        changes = {'marker': marker, 'event-only': marker, 'cancelled': dict(status='cancelled'),
                   'occurrence': dict(originalStartTime=self.book['start'])}
        for action in ('advance', 'stage', 'replace', 'snapshot-only', *changes):
            with self.subTest(action=action):
                self.db = self.root / f'stale-{action}.sqlite'
                pair = self.stage_pair(self.call)
                final = self.correct_lunch(pair['revision'])
                first = self.advance(final, approved=True)
                self.events[0] = dict(self.book, **first['fields'])
                settled = self.settle(first, event=self.events[0])
                drift = dict(self.events[0], **changes.get(action, self.window('12:00', '12:55')))
                bad = self.events if action == 'event-only' else [drift, self.call]

                def stale(revision):
                    if action == 'advance':
                        return self.advance(settled, revision=revision, events=bad, approved=True)
                    if action in ('stage', 'snapshot-only'):
                        change = dict(related=self.first, operation='create', summary='Почта',
                                      ambiguous=action == 'snapshot-only')
                    else:
                        change = dict(replaces=self.first, operation='update', event=drift)
                    return self.run_item('stage', request='new', revision=revision, events=bad,
                                         **change, **self.window('14:00', '15:00'))

                question = self.run_item('stage', request='category', related=self.first, revision=settled['revision'],
                                         operation='create', summary='Почта', ambiguous=True, events=self.events,
                                         **self.window('14:00', '15:00'))
                self.assertEqual(question, {'ask': 'category'})
                self.assertEqual(stale(final['revision'])['status'], 'stale')
                self.assertEqual(self.run_item('inspect', related=self.first), settled)
                invalid = stale(settled['revision'])
                current = self.run_item('inspect', related=self.latest)
                self.assertGreater(current['revision'], settled['revision'])
                self.assertEqual(invalid['status'], 'stale')
                self.assertEqual(current['status'], 'confirm')
                self.assertNotIn('14:00–15:00', current['summary'])
                self.assertEqual(self.advance(settled, approved=True)['status'], 'stale')
                self.assertEqual(self.advance(current), current)
                self.assertEqual(self.advance(current, approved=True)['write'], self.latest)

    def test_rejected_late_correction_retains_last_verified_interval_after_reopen(self):
        for supersede in (False, True):
            with self.subTest(supersede=supersede):
                self.db = self.root / f'correction-{supersede}.sqlite'
                first = self.advance(self.stage_pair())
                self.events[0] = dict(self.book, **first['fields'])
                lunch = self.advance(self.settle(first, event=self.events[0]))
                actual = dict(lunch['fields'], id='lunch')
                self.events.append(actual)
                done = self.settle(lunch, event=actual)
                self.assertEqual(self.correct_lunch(done['revision'])['status'], 'stale')
                self.assertEqual(self.run_item('inspect', related=self.lunch), done)

                def correct(ref, state, turn, end):
                    return self.run_item('stage', **turn, replaces=ref, revision=state['revision'],
                                         operation='update', event=actual, events=self.events,
                                         **self.window('12:30', end))

                staged = correct(self.lunch, done, self.latest, '13:05' if supersede else '13:10')
                if supersede:
                    staged = correct(self.latest, staged, dict(request='again', item='d'), '13:10')
                write = self.advance(staged)
                unknown = self.settle(write, error='timeout')
                self.assertNotIn('Проверено — Обед', unknown['summary'])
                self.assertIn('Не проверено — Обед 12:30–13:10', unknown['summary'])
                failed = self.settle(write, rejected=True)
                self.assertEqual(failed['status'], 'failed')
                self.assertIn('Проверено — Чтение 12:00–12:30', failed['summary'])
                self.assertIn('Проверено — Обед 12:30–13:00', failed['summary'])
                self.assertIn('Отклонено — Обед 12:30–13:10', failed['summary'])
                self.assertNotIn('13:05', failed['summary'])
                self.assertEqual(self.run_item('inspect', related=write['write']), failed)
                self.assertEqual(self.run_item('inspect', related=self.first), failed)

    def test_stale_snapshot_revokes_explicit_consent_even_without_overlaps(self):
        self.events = [self.book]
        move = self.run_item('stage', operation='update', event=self.book, ask=True,
                             events=self.events, change='shorten', minutes=30)
        pair = self.run_item('stage', **self.lunch, related=self.first, revision=move['revision'],
                             operation='create', summary='Обед', events=self.events, **self.window('12:30', '13:00'))
        write = self.advance(pair, approved=True)
        self.events[0] = dict(self.book, **write['fields'])
        settled = self.settle(write, event=self.events[0])
        stale = self.advance(settled, events=[])
        self.assertEqual(self.advance(stale)['status'], 'confirm')
        self.assertEqual(self.advance(stale, approved=True)['write'], self.lunch)

    def test_new_correction_excludes_settled_conflicts_and_old_consent_requests(self):
        for ask, conflict, second in [(True, False, False), (False, True, False), (False, True, True)]:
            with self.subTest(ask=ask, conflict=conflict, second=second):
                self.db = self.root / f'approved-{ask}-{second}.sqlite'
                self.events = [self.book]
                if conflict:
                    self.events.append(dict(id='early', **self.window('12:10', '12:20')))
                if second:
                    self.events.append(dict(id='late', **self.window('12:40', '12:50')))
                first = self.run_item('stage', operation='update', event=self.book, ask=ask,
                                      events=self.events, change='shorten', minutes=30)
                pair = self.run_item('stage', **self.lunch, related=self.first, revision=first['revision'],
                                     operation='create', summary='Обед', events=self.events, **self.window('12:30', '13:00'))
                self.assertEqual(pair['status'], 'confirm')
                self.assertEqual(len(pair['conflicts']), int(conflict) + int(second))
                move = self.advance(pair, approved=True)
                self.events[0] = dict(self.book, **move['fields'])
                settled = self.settle(move, event=self.events[0])
                write = self.advance(settled)
                self.assertEqual(write['write'], self.lunch)
                meal = dict(write['fields'], id='meal')
                self.events.append(meal)
                done = self.settle(write, event=meal)
                correction = self.run_item('stage', **self.latest, replaces=self.lunch, revision=done['revision'],
                                           operation='update', event=meal, events=self.events,
                                           **self.window('12:30', '13:10'))
                self.assertEqual(correction['conflicts'], [self.window('12:40', '12:50')] if second else [])
                self.assertEqual(correction['status'], 'confirm' if second else 'staged')
                self.assertEqual(correction['summary'].count('?'), int(second))
                self.assertEqual(self.advance(correction, approved=second)['write'], self.latest)

    def test_stale_snapshots_and_changed_conflicts_need_new_decision(self):
        pair = self.stage_pair()
        moved = dict(self.book, **self.window('12:00', '12:50'))
        for events in ([], [moved], [dict(self.book, status='cancelled')], [dict(self.book, id='other')],
                       [dict(self.book, end='invalid')], [self.book, self.book]):
            stale = self.advance(pair, events=events, approved=True)
            self.assertEqual(stale['status'], 'stale')
            self.assertGreater(stale['revision'], pair['revision'])
            self.assertNotIn('fields', stale)
            pair = stale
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
        stale = self.advance(settled, events=[self.book])
        self.assertNotIn('fields', stale)
        write = self.advance(stale)
        self.assertEqual(write['write'], self.lunch)
        result = self.settle(write, rejected=True)
        self.assertEqual(result['status'], 'failed')
        self.assertIn('Проверено', result['summary'])
        self.assertIn('Отклонено', result['summary'])
        self.assertNotIn('fields', self.advance(result))

    def test_linked_pending_create_counts_once_before_and_after_settlement(self):
        for classified in (False, True):
            for call in (False, True):
                with self.subTest(classified=classified, call=call):
                    self.db = self.root / f'pending-create-{classified}-{call}.sqlite'
                    category = dict(override=self.work, requireLabel=True) if classified else {}
                    ready = self.run_item('prepare', operation='create', summary='Чтение',
                                          **self.window('12:00', '12:30'), **category)
                    book = dict(ready['fields'], id='book')
                    if classified:
                        pending = self.run_item('resolve', event=book, readbackToken='check')
                        self.assertEqual(pending['labelStatus'], 'unknown')
                    self.events = [book, self.call] if call else [book]
                    pair = self.run_item('stage', **self.lunch, related=self.first, revision=0,
                                         operation='create', summary='Обед', events=self.events,
                                         **self.window('12:30', '13:10'))
                    expected = [self.window('13:00', '13:10')] if call else []
                    self.assertEqual(pair['conflicts'], expected)
                    self.assertEqual((pair['status'], pair['write']), ('unknown', self.first))
                    lookup = {'eventId': 'book'} if classified else book['extendedProperties']['private']
                    self.assertEqual(pair['lookup'], lookup)
                    self.assertNotIn('fields', self.advance(pair, approved=True))
                    evidence = dict(readbackToken='check', verifiedLabel='work') if classified else {}
                    settled = self.settle(pair, event=book, **evidence)
                    self.assertEqual(self.run_item('inspect', related=self.lunch)['summary'], settled['summary'])
                    self.assertEqual(settled['status'], 'confirm' if call else 'staged')
                    self.assertEqual(settled['conflicts'], expected)
                    self.assertEqual(settled['summary'].count('?'), int(call))
                    write = self.advance(settled, approved=call)
                    self.assertEqual((write['status'], write['write']), ('ready', self.lunch))
                    self.assertNotIn('fields', self.advance(settled, approved=True))

    def test_pending_lunch_snapshot_does_not_conflict_with_itself_during_reading_correction(self):
        first = self.advance(self.stage_pair())
        book = dict(self.book, **first['fields'])
        self.events = [book]
        lunch = self.advance(self.settle(first, event=book))
        meal = dict(lunch['fields'], id='meal')
        self.events.append(meal)
        corrected = self.run_item('stage', **self.latest, replaces=self.first, revision=lunch['revision'],
                                  operation='update', event=book, events=self.events,
                                  **self.window('12:00', '12:20'))
        self.assertEqual(corrected['conflicts'], [])
        self.assertEqual((corrected['status'], corrected['write']), ('unknown', self.lunch))
        self.assertNotIn('fields', self.advance(corrected, related=self.latest))
        settled = self.settle(lunch, event=meal)
        self.assertEqual(settled['status'], 'staged')
        self.assertEqual(self.advance(settled, related=self.latest)['write'], self.latest)

    def test_pending_create_snapshot_does_not_hide_unrelated_or_ambiguous_events(self):
        window = self.window('12:00', '12:30')
        for case in ('absent', 'unmarked', 'different', 'recurring', 'ambiguous', 'other-id', 'external'):
            with self.subTest(case=case):
                self.db = self.root / f'pending-{case}.sqlite'
                ready = self.run_item('prepare', operation='create', summary='Чтение', **window)
                book = dict(ready['fields'], id='book')
                other = dict(book, id='other')
                unmarked = dict(other, extendedProperties={})
                if case == 'other-id':
                    self.run_item('resolve', event=dict(book, end=self.book['end']))
                self.events = {
                    'absent': [],
                    'unmarked': [unmarked],
                    'different': [dict(other, extendedProperties={'private': {'pantheonRequest': 'different'}})],
                    'recurring': [dict(other, recurringEventId='series')],
                    'ambiguous': [book, other],
                    'other-id': [other],
                    'external': [book, unmarked],
                }[case]
                pair = self.run_item('stage', **self.lunch, related=self.first, revision=0,
                                     operation='create', summary='Обед', events=self.events,
                                     **self.window('12:30', '13:00'))
                count = {'absent': 0, 'ambiguous': 2}.get(case, 1)
                self.assertEqual(pair['conflicts'], [window] * count)
                self.assertEqual(pair['status'], 'unknown')
                self.assertNotIn('fields', self.advance(pair, approved=True))
                if case != 'other-id':
                    failed = self.settle(pair, rejected=True)
                    self.assertEqual(failed['status'], 'failed')
                    self.assertNotIn('fields', self.advance(failed, approved=True))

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

    def test_refused_link_reserves_only_the_attempted_relationship(self):
        create = dict(operation='create', summary='Обед', **self.window('12:30', '13:10'))
        for reason in ('unknown', 'verified', 'failed', 'stale', 'superseded'):
            with self.subTest(reason=reason):
                self.db = self.root / f'reserved-{reason}.sqlite'
                self.events = []
                original = self.run_item('prepare', **self.lunch, **dict(create, **self.window('12:30', '13:00')))
                event = dict(original['fields'], id='meal')
                if reason == 'failed':
                    self.run_item('resolve', **self.lunch, rejected=True)
                elif reason != 'unknown':
                    self.run_item('resolve', **self.lunch, event=event)
                    self.events.append(event)
                if reason == 'superseded':
                    self.run_item('stage', request='earlier', replaces=self.lunch, revision=0, operation='update',
                                  event=event, events=self.events, **self.window('12:30', '13:15'))
                link = dict(related=self.lunch) if reason in ('failed', 'stale') else dict(replaces=self.lunch)
                attempt = self.run_item('stage', **self.latest, **link, revision=1 if reason == 'stale' else 0,
                                        events=self.events, **create)
                self.assertNotIn('fields', attempt)
                self.assertNotIn('fields', self.run_item('prepare', **self.latest, **create))
                self.assertNotIn('revision', self.run_item('stage', **self.latest, events=[], **create))
                swapped = dict(related=self.lunch) if 'replaces' in link else dict(replaces=self.lunch)
                self.assertNotIn('revision', self.run_item('stage', **self.latest, revision=0, events=self.events,
                                                           **swapped, **create))
                for scope in (dict(owner='other'), dict(calendar='other')):
                    self.assertEqual(self.run_item('prepare', **self.latest, **scope, **create)['status'], 'ready')
                if reason == 'unknown':
                    self.run_item('resolve', **self.lunch, event=event)
                if reason in ('unknown', 'verified'):
                    correction = self.run_item('stage', **self.latest, **link, revision=0, operation='update',
                                               event=event, events=[event], **self.window('12:30', '13:20'))
                    self.assertEqual(correction['status'], 'staged')
                if reason == 'stale':
                    retry = self.run_item('stage', **self.latest, **link, revision=0, events=self.events,
                                          **dict(create, **self.window('13:10', '13:20')))
                    self.assertEqual(retry['status'], 'staged')

    def test_correction_of_a_refused_link_cannot_become_an_independent_create(self):
        create = dict(operation='create', summary='Обед', **self.window('12:30', '13:00'))
        extension = dict(create, **self.window('12:30', '13:10'))
        for rejected in (False, True):
            for retry in ('prepare', 'stage'):
                with self.subTest(rejected=rejected, retry=retry):
                    self.db = self.root / f'chain-{rejected}-{retry}.sqlite'
                    self.events = []
                    if rejected:
                        self.prepare(event=self.book, change='shorten', minutes=30)
                        self.run_item('resolve', rejected=True)
                        refused = self.run_item('stage', **self.lunch, related=self.first, revision=0,
                                                events=[self.book], **create)
                        self.assertEqual(refused['status'], 'failed')
                        target, correction = self.lunch, self.latest
                    else:
                        write = self.run_item('prepare', **self.lunch, **create)
                        self.run_item('resolve', **self.lunch, error='timeout')
                        self.assertEqual(self.correct_lunch(0)['status'], 'unknown')
                        target, correction = self.latest, dict(request='again', item='d')
                    attempt = self.run_item('stage', **correction, replaces=target, revision=0,
                                            events=self.events, **extension)
                    self.assertEqual(attempt, {'status': 'unknown'})
                    if retry == 'prepare':
                        self.assertNotIn('fields', self.run_item('prepare', **correction, **extension))
                    else:
                        standalone = self.run_item('stage', **correction, events=[], **extension)
                        replay = self.run_item('advance', related=correction, events=[], approved=True,
                                               revision=standalone.get('revision', 1))
                        self.assertNotIn('fields', replay)
                        self.assertNotIn('revision', standalone)
                    if not rejected:
                        meal = dict(write['fields'], id='meal')
                        self.run_item('resolve', **self.lunch, event=meal)
                        self.events = [meal]
                        update = dict(operation='update', event=meal, events=self.events)
                        first = self.run_item('stage', **target, replaces=self.lunch, revision=0,
                                              **update, **self.window('12:30', '13:05'))
                        final = self.run_item('stage', **correction, replaces=target, revision=first['revision'],
                                              **update, **self.window('12:30', '13:10'))
                        ready = self.advance(final, related=correction)
                        self.assertEqual((ready['operation'], ready['fields']['eventId']), ('update', 'meal'))

    def test_legacy_dependency_on_a_refused_change_is_reserved_only_in_its_scope(self):
        self.prepare(event=self.book, change='shorten', minutes=30)
        self.run_item('resolve', rejected=True)
        refused = self.run_item('stage', **self.lunch, related=self.first, revision=0, events=[self.book],
                                operation='update', event=self.call, change='move', minutes=60)
        self.assertEqual(refused['status'], 'failed')
        create = dict(operation='create', summary='Обед', **self.window('13:00', '14:00'))
        dependent = dict(request=self.lunch['request'], item='meal', **create)
        for scope in ({}, dict(owner='other'), dict(calendar='other')):
            with self.subTest(scope=scope):
                result = self.run_item('prepare', **scope, **dependent, dependsOn=self.lunch['item'])
                self.assertEqual(result, {'status': 'skipped', 'reason': 'unverified_dependency'})
                expected = 'ready' if scope else 'unknown'
                self.assertEqual(self.run_item('prepare', **scope, **dependent)['status'], expected)
                self.run_item('stage', **scope, **self.latest, events=[], replaces=self.lunch, revision=0, **create)
                self.assertEqual(self.run_item('prepare', **scope, **self.latest, **create)['status'], expected)

    def test_invalid_or_out_of_scope_reference_does_not_reserve_an_independent_key(self):
        create = dict(operation='create', summary='Обед', **self.window('12:30', '13:10'))
        self.run_item('prepare', owner='other', **self.lunch, **create)
        for ref in (dict(self.lunch, owner='other'), self.lunch):
            self.assertEqual(self.run_item('stage', **self.latest, revision=0, events=[], related=ref, **create),
                             {'status': 'unknown'})
        self.assertEqual(self.run_item('prepare', **self.latest, **create)['status'], 'ready')

    def test_refused_telegram_link_and_its_correction_cannot_be_renamed(self):
        self.prepare(telegram=self.peer, event=self.book, change='shorten', minutes=30,
                     scheduleHint=dict(title='Чтение', end='12:30'))
        self.run_item('resolve', telegram=self.peer, rejected=True)
        create = dict(telegram=self.peer, operation='create', summary='Обед', **self.window('12:30', '13:00'))
        hint = dict(title='обед', start='12:30', end='13:00')
        failed = self.run_item('stage', **self.lunch, related=self.first, revision=0, events=[self.book],
                               **create, scheduleHint=hint)
        self.assertEqual(failed['status'], 'failed')
        extension = dict(create, **self.window('12:30', '13:10'))
        self.assertNotIn('fields', self.run_item('stage', **self.latest, replaces=self.lunch, revision=0,
                                                  events=[self.book], **extension))
        for ref, args in [(self.lunch, dict(create, scheduleHint=hint)), (self.latest, extension)]:
            for action in ('prepare', 'stage'):
                with self.subTest(ref=ref, action=action):
                    renamed = dict(ref, item='renamed-' + action)
                    extra = dict(events=[self.book]) if action == 'stage' else {}
                    result = self.run_item(action, **renamed, **args, **extra)
                    self.assertNotIn('fields', result)
                    self.assertNotIn('revision', result)
                    self.assertNotIn('question', result)
            renamed = dict(ref, item='another')
            equivalent = dict(args, start='2026-12-19T05:30:00Z', summary='обед')
            self.assertNotIn('fields', self.run_item('prepare', **renamed, **equivalent))
            different = dict(create, summary='Почта', **self.window('14:00', '15:00'))
            self.assertEqual(self.run_item('prepare', **renamed, **different)['status'], 'ready')
        other = dict(create, telegram=dict(self.peer, account='foreign'))
        self.assertEqual(self.run_item('prepare', request='msg2', item='other', **other)['status'], 'ready')

    def test_skipped_dependency_rename_cannot_steal_the_original_retry(self):
        move = self.prepare(telegram=self.peer, event=self.reading, minutes=60)
        self.assertEqual(self.prepare_mail(telegram=self.peer)['status'], 'skipped')
        create = dict(telegram=self.peer, operation='create', summary='Разбор почты',
                      **self.window('15:00', '16:00'))
        self.assertNotIn('fields', self.run_item('prepare', item='fresh', **create))
        self.assertNotIn('revision', self.run_item('stage', item='other', events=[], **create))
        self.assertNotIn('fields', self.prepare_mail(item='again', telegram=self.peer))
        moved = dict(self.reading, **move['fields'])
        self.assertEqual(self.run_item('resolve', telegram=self.peer, event=moved)['status'], 'verified')
        self.assertNotIn('fields', self.prepare_mail(item='again', telegram=self.peer))
        self.assertEqual(self.prepare_mail(telegram=self.peer)['status'], 'ready')

    def test_refused_update_reserves_only_the_matching_occurrence(self):
        self.prepare(telegram=self.peer, event=self.book)
        self.run_item('resolve', telegram=self.peer, rejected=True)
        event = dict(self.call, recurringEventId='series', originalStartTime=self.call['start'])
        edit = dict(telegram=self.peer, operation='update', scope='occurrence', event=event,
                    change='shorten', minutes=15)
        refused = self.run_item('stage', **self.lunch, related=self.first, revision=0, events=[event], **edit)
        self.assertEqual(refused['status'], 'failed')
        renamed = dict(self.lunch, item='another')
        equivalent = dict(event, originalStartTime={'dateTime': '2026-12-19T06:00:00Z'})
        self.assertNotIn('fields', self.run_item('prepare', **renamed, **dict(edit, event=equivalent)))
        different = dict(event, originalStartTime=self.call['end'])
        self.assertEqual(self.run_item('prepare', **renamed, **dict(edit, event=different))['status'], 'ready')

    def test_old_dependency_without_target_metadata_still_requires_the_original_move(self):
        move = self.prepare(telegram=self.peer, event=self.reading, minutes=60)
        self.assertEqual(self.prepare_mail(telegram=self.peer)['status'], 'skipped')
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('DROP TABLE calendar_intent_targets')
        self.assertNotIn('fields', self.run_item('prepare', item='mail', operation='create', telegram=self.peer,
                                                 summary='Разбор почты', **self.window('15:00', '16:00')))
        self.assertEqual(self.prepare_mail(telegram=self.peer)['status'], 'skipped')
        self.assertNotIn('fields', self.run_item('prepare', item='renamed', operation='create', telegram=self.peer,
                                                 summary='Разбор почты', **self.window('15:00', '16:00')))
        self.run_item('resolve', telegram=self.peer, event=dict(self.reading, **move['fields']))
        self.assertEqual(self.prepare_mail(telegram=self.peer)['status'], 'ready')

    def test_telegram_settle_needs_a_member_of_the_actual_group(self):
        for rejected in (False, True):
            with self.subTest(rejected=rejected):
                self.db = self.root / f'authority-{rejected}.sqlite'
                source = dict(request='51', item='step51')
                move = self.prepare(**source, telegram=self.peer, event=self.book, change='shorten', minutes=30,
                                    scheduleHint=dict(title='Чтение', end='12:30'))
                current = dict(self.book, **move['fields'])
                evidence = dict(rejected=True) if rejected else dict(event=current)
                correction = dict(title='обед', end='13:10', correction=True)
                for caller in (dict(request='72', item='random', scheduleHint=correction),
                               dict(request='73', item='random'), dict(source, item='other')):
                    refused = self.run_item('settle', **caller, telegram=self.peer, related=source, **evidence)
                    self.assertNotIn('summary', refused)
                    self.assertEqual(self.run_item('status', telegram=self.peer, **source)['status'], 'unknown')
                self.assertNotIn('fields', self.prepare(request='74', telegram=self.peer, event=self.book))
                self.assertEqual(self.run_item('resolve', **source, telegram=self.peer, event=current)['status'],
                                 'verified')

    def test_active_telegram_correction_cannot_settle_another_group(self):
        plan = self.telegram_plan()
        write = self.finalize(plan)
        other = dict(request='other', item='call')
        staged = self.run_item('stage', **other, telegram=self.peer, operation='update', event=self.call,
                               events=[self.call], change='shorten', minutes=15)
        second = self.run_item('advance', **other, telegram=self.peer, related=other,
                               events=[self.call], revision=staged['revision'])
        self.assertEqual(second['status'], 'ready')
        self.run_item('settle', **self.latest, telegram=self.peer, scheduleHint=self.hint, related=other, rejected=True)
        self.run_item('settle', **other, telegram=self.peer, related=write['write'], rejected=True)
        for ref in (self.first, other):
            self.assertEqual(self.run_item('status', telegram=self.peer, **ref)['status'], 'unknown')
        checked = self.run_item('settle', **self.latest, telegram=self.peer, scheduleHint=self.hint,
                                related=write['write'], event=dict(self.book, **write['fields']))
        self.assertEqual(checked['status'], 'staged')
        self.assertEqual(self.run_item('settle', **other, telegram=self.peer, related=other,
                                       rejected=True)['status'], 'failed')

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
        self.assertNotIn('revision', correct(self.lunch, done['revision'], **self.latest))
        self.assertEqual(correct(self.lunch, done['revision'], request='fresh', item='c')['status'], 'staged')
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

    def test_pre_upgrade_dependent_proposal_cannot_bypass_linked_move_correction(self):
        old = self.window('15:00', '16:00')
        moved = dict(self.reading, **self.window('16:00', '17:00'))
        move = dict(operation='update', series=None, original=old,
                    fields=dict(eventId='one', **self.window('16:00', '17:00')))

        # Older helpers stored no dependsOn, even when the owner requested a dependent create.
        def proposal(window):
            return dict(operation='create', fields=dict(summary='Почта', **window,
                        extendedProperties={'private': {'pantheonRequest': 'legacy'}}))

        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("""CREATE TABLE operations (
                owner TEXT, calendar TEXT, request TEXT, item TEXT, status TEXT, plan TEXT, touched INTEGER,
                PRIMARY KEY(owner, calendar, request, item))""")
            for request, item, state, plan in [('msg1', 'a', 'verified', move), ('msg1', 'mail', 'confirm', proposal(old)),
                                               ('msg1', 'other', 'confirm', proposal(self.window('17:00', '18:00'))),
                                               ('other', 'mail', 'confirm', proposal(old))]:
                db.execute('INSERT INTO operations VALUES (?,?,?,?,?,?,?)',
                           ('123', 'primary', request, item, state, json.dumps(plan), 99))
        mail = dict(request='msg1', item='mail')
        self.assertNotIn('revision', self.run_item('stage', **self.lunch, replaces=mail, revision=0,
                                                   operation='create', summary='Почта', events=[moved], **old))
        self.events = [moved]
        back = self.run_item('stage', **self.latest, replaces=self.first, revision=0,
                             operation='update', event=moved, events=self.events, **old)
        write = self.advance(back, related=self.latest)
        self.assertEqual(write['operation'], 'update')
        self.assertEqual(self.settle(write, event=self.reading)['status'], 'verified')
        self.assertEqual(self.run_item('confirm', **mail), {'status': 'skipped', 'reason': 'unverified_dependency'})
        self.assertEqual(self.run_item('confirm', item='other')['status'], 'ready')
        self.assertEqual(self.run_item('confirm', request='other', item='mail')['status'], 'ready')

    def test_separate_return_move_blocks_dependent_create_and_old_confirmation(self):
        for mode in ('telegram', 'operator', 'legacy'):
            with self.subTest(mode=mode):
                self.db = self.root / f'return-{mode}.sqlite'
                origin = dict(telegram=self.peer) if mode == 'telegram' else {}
                move = self.prepare(**origin, event=self.reading, minutes=60)
                moved = dict(self.reading, **move['fields'])
                self.run_item('resolve', **origin, event=moved)
                proposal = self.prepare_mail(**origin, ask=True, conflicts=[])
                if mode == 'telegram':
                    self.assertEqual(self.bind(proposal, item='mail'), {'status': 'bound'})
                    reply = dict(self.peer, replyTo='20', question=proposal['question'])
                if mode == 'legacy':
                    with closing(sqlite3.connect(self.db)) as db, db:
                        db.execute("UPDATE operations SET plan=json_remove(plan,'$.dependsOn') WHERE item='mail'")

                def confirm():
                    if mode == 'telegram':
                        return self.reply(reply, at=100, conflicts=[])
                    return self.run_item('confirm', item='mail')

                back = self.run_item('stage', **origin, **self.latest, events=[moved], operation='update',
                                     event=moved, change='move', minutes=-60)
                write = self.run_item('advance', **origin, **self.latest, related=self.latest,
                                      revision=back['revision'], events=[moved])
                self.assertEqual(write['status'], 'ready')
                self.assertNotIn('fields', confirm())
                self.assertNotIn('fields', self.prepare_mail(**origin, item='new', summary='Сверка'))
                done = self.run_item('settle', **origin, **self.latest, related=self.latest, event=self.reading)
                self.assertEqual(done['status'], 'verified')
                self.assertNotIn('fields', confirm())
                self.assertNotIn('fields', self.prepare_mail(**origin, item='new', summary='Сверка'))
                self.assertEqual(self.run_item('status', **origin)['status'], 'verified')

    def test_dependency_uses_latest_verified_occurrence_and_ignores_rejected_returns(self):
        event = dict(self.reading, recurringEventId='series', originalStartTime=self.reading['start'])
        first = self.prepare(event=event, scope='occurrence', minutes=60)
        moved = dict(event, **first['fields'])
        self.run_item('resolve', event=moved)
        self.assertEqual(self.prepare_mail(ask=True)['status'], 'confirm')
        undo = self.prepare(request='return', event=moved, scope='occurrence', minutes=-60)
        self.assertEqual(undo['status'], 'ready')
        self.assertNotIn('fields', self.run_item('confirm', item='mail'))
        self.run_item('resolve', request='return', rejected=True)
        other = dict(moved, recurringEventId='other')
        self.assertEqual(self.prepare(request='other', event=other, scope='occurrence', minutes=-60)['status'], 'ready')
        self.assertEqual(self.run_item('confirm', item='mail')['status'], 'ready')

    def test_dependency_uses_verification_order_when_staging_order_differs(self):
        returned = self.window('15:00', '16:00')
        moved = dict(self.reading, **self.window('16:00', '17:00'))
        # Stage the return first, then issue and verify it after the freeing
        # move. All timestamps are identical and the pending row is older.
        back = self.run_item('stage', **self.latest, events=[moved], operation='update', event=moved, **returned)
        self.verify_move()
        self.assertEqual(self.prepare_mail(ask=True)['status'], 'confirm')
        write = self.run_item('advance', **self.latest, related=self.latest, revision=back['revision'], events=[moved])
        self.assertEqual(self.settle(write, event=self.reading)['status'], 'verified')
        self.assertNotIn('fields', self.run_item('confirm', item='mail'))
        self.verify_move(item='again', minutes=120)
        self.assertEqual(self.run_item('confirm', item='mail')['status'], 'ready')

    def test_rejected_cross_date_correction_reports_each_date(self):
        for origin in ({}, dict(telegram=self.peer)):
            with self.subTest(origin=origin):
                self.db = self.root / f'dates-{bool(origin)}.sqlite'
                move = self.prepare(**origin, event=self.book, change='shorten', minutes=30)
                moved = dict(self.book, **move['fields'])
                self.run_item('resolve', **origin, event=moved)
                edit = self.run_item('stage', **origin, **self.latest, replaces=self.first, revision=0,
                                     operation='update', event=moved, events=[moved],
                                     start='2026-12-20T15:00:00+07:00', end='2026-12-20T16:00:00+07:00')
                write = self.run_item('advance', **origin, **self.latest, related=self.latest,
                                      revision=edit['revision'], events=[moved])
                failed = self.run_item('settle', **origin, **self.latest, related=write['write'], rejected=True)
                self.assertIn('Проверено — Чтение 19.12.2026 12:00–12:30', failed['summary'])
                self.assertIn('Отклонено — Чтение 20.12.2026 15:00–16:00', failed['summary'])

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

    def test_delayed_snapshot_cannot_undo_a_verified_return_before_lunch(self):
        for consent in (False, True):
            for outcome in ('verified', 'failed', 'unknown'):
                with self.subTest(consent=consent, outcome=outcome):
                    self.db = self.root / f'delayed-{consent}-{outcome}.sqlite'
                    plan = self.telegram_plan(self.call) if consent else self.telegram_plan()
                    if consent:
                        reply = self.plan_reply(plan)
                        move = self.reply(reply, 'advance', events=self.events)
                    else:
                        move = self.finalize(plan)
                    self.events[0] = moved = dict(self.book, **move['fields'], etag='R2')
                    if consent:
                        checked = self.reply(reply, 'settle', related=self.first, event=moved)
                    else:
                        checked = self.run_item('settle', **self.latest, telegram=self.peer,
                                                related=self.first, event=moved)
                    back = dict(request='back', item='reading', telegram=self.peer, at=104)
                    undo = self.run_item('prepare', **back, operation='update', event=moved,
                                         **self.window('12:00', '13:00'))
                    self.assertEqual(undo['status'], 'ready')
                    if outcome != 'unknown':
                        result = dict(rejected=True) if outcome == 'failed' else dict(event=dict(self.book, etag='R3'))
                        self.assertEqual(self.run_item('resolve', **back, **result)['status'], outcome)
                    result = (self.reply(reply, 'advance', at=105, events=self.events) if consent
                              else self.finalize(checked, at=105))
                    self.assertEqual(result['status'], 'ready' if outcome == 'failed' else 'stale')
                    self.assertEqual('fields' in result, outcome == 'failed')
                    self.assertEqual(self.run_item('status', at=105, telegram=self.peer)['status'], 'verified')

    def test_delayed_staged_source_checked_against_newer_verified_occurrence(self):
        source = dict(self.book, recurringEventId='series', originalStartTime=self.book['start'], etag='R1')
        for case in ('moved', 'etag', 'other'):
            with self.subTest(case=case):
                self.db = self.root / f'source-{case}.sqlite'
                self.events = [source]
                staged = self.run_item('stage', operation='update', event=source, scope='occurrence',
                                       change='shorten', minutes=30, events=self.events)
                other = dict(source, recurringEventId='other') if case == 'other' else source
                window = self.window('12:00', '13:00' if case == 'etag' else '14:00')
                self.run_item('prepare', request='later', operation='update', scope='occurrence',
                              event=other, **window)
                readback = dict(other, **window, etag='R2')
                self.assertEqual(self.run_item('resolve', request='later', event=readback)['status'], 'verified')
                self.assertEqual(self.advance(staged)['status'], 'ready' if case == 'other' else 'stale')

    def test_delayed_correction_cannot_reset_the_original_verification_order(self):
        for issued in (False, True):
            with self.subTest(issued=issued):
                self.db = self.root / f'correction-{issued}.sqlite'
                source = self.book
                plan = self.run_item('stage', operation='update', event=source, events=[source],
                                     change='shorten', minutes=30)
                if issued:
                    self.events = [source]
                    move = self.advance(plan)
                    source = dict(source, **move['fields'])
                    plan = self.settle(move, event=source)
                later = self.prepare(request='later', event=source, minutes=60)
                readback = dict(source, **later['fields'])
                self.assertEqual(self.run_item('resolve', request='later', event=readback)['status'], 'verified')
                correction = self.run_item('stage', **self.latest, replaces=self.first, revision=plan['revision'],
                                           operation='update', event=source, events=[source], change='shorten', minutes=10)
                self.assertEqual(correction['status'], 'stale')

    def test_delayed_single_reply_cannot_reuse_source_after_separate_verified_move(self):
        old = self.linked(event=self.book, change='shorten', minutes=30)
        later = self.prepare(request='later', event=self.book, minutes=60)
        moved = dict(self.book, **later['fields'])
        self.assertEqual(self.run_item('resolve', request='later', event=moved)['status'], 'verified')
        self.assertNotIn('fields', self.reply(old, event=self.book, conflicts=[]))
        self.assertEqual(self.run_item('status', telegram=self.peer)['status'], 'stale')

    def test_delayed_verified_create_checks_pending_and_verified_moves_by_provider_id(self):
        write = self.run_item('prepare', operation='create', summary='Чтение', **self.window('12:00', '12:30'))
        book = dict(write['fields'], id='one')
        self.assertEqual(self.run_item('resolve', event=book)['status'], 'verified')
        self.events = [book]
        pair = self.run_item('stage', **self.lunch, related=self.first, revision=0, events=self.events,
                             operation='create', summary='Обед', **self.window('12:30', '13:00'))
        later = self.run_item('prepare', request='later', operation='update', event=book, **self.window('12:00', '13:00'))
        pending = self.advance(pair)
        self.assertEqual(pending['status'], 'stale')
        moved = dict(book, **later['fields'])
        self.assertEqual(self.run_item('resolve', request='later', event=moved)['status'], 'verified')
        self.assertEqual(self.advance(pending)['status'], 'stale')

    def test_partial_historical_recheck_preserves_the_pending_write_and_its_lookup(self):
        for lunch_first in (False, True):
            with self.subTest(lunch_first=lunch_first):
                self.db = self.root / f'historical-{lunch_first}.sqlite'
                self.events = [self.book]
                reading = dict(self.first, operation='update', event=self.book, change='shorten',
                               minutes=30, override=self.work)
                lunch = dict(self.lunch, operation='create', summary='Обед', override=self.personal,
                             **self.window('12:30', '13:00'))
                start, other = (lunch, reading) if lunch_first else (reading, lunch)
                staged = self.run_item('stage', **start, requireLabel=True, events=self.events)
                pair = self.run_item('stage', **other, requireLabel=True, events=self.events,
                                     related=self.lunch if lunch_first else self.first, revision=staged['revision'])
                first = self.advance(pair)
                self.assertEqual(first['write'], self.first)
                moved = {**self.book, **first['fields']}
                self.events = [moved]
                self.settle(first, event=moved, readbackToken='reading')
                checked = self.settle(first, event=moved, readbackToken='reading', verifiedLabel='work')
                saved = self.run_item('status', **self.first)
                self.assertEqual(saved['status'], 'verified')

                def recheck():
                    before = self.run_item('inspect', related=self.lunch)
                    for change in (dict(colorId='7'), dict(id='wrong'), dict(end=self.book['end'])):
                        with self.subTest(change=change):
                            result = self.settle(first, event=dict(moved, **change))
                            self.assertEqual(result['status'], 'unknown')
                            self.assertEqual(result.get('write'), before.get('write'))
                            self.assertEqual(result['lookup'], before.get('lookup', {'eventId': 'one'}))
                            self.assertEqual(result['summary'], before['summary'])
                            self.assertEqual(result['revision'], before['revision'])
                            self.assertNotIn('fields', result)
                            self.assertNotIn('labelStatus', result)
                            if 'colorId' in change:
                                self.assertEqual(result['color'], 'unknown')
                            else:
                                self.assertNotIn('color', result)
                    self.assertEqual(self.run_item('inspect', related=self.lunch), before)
                    self.assertEqual(self.run_item('status', **self.first), saved)

                recheck()
                second = self.advance(checked)
                self.assertEqual(second['write'], self.lunch)
                meal = dict(second['fields'], id='meal')
                marker = meal['extendedProperties']['private']
                self.assertEqual(self.run_item('inspect', related=self.lunch)['lookup'], marker)
                recheck()
                partial = self.settle(second, event=dict(meal, colorId='7'))
                self.assertEqual(partial['lookup'], marker)
                recheck()
                pending = self.settle(second, event=meal, readbackToken='lunch')
                self.assertEqual(pending['lookup'], {'eventId': 'meal'})
                self.assertEqual(pending['labelStatus'], 'unknown')
                recheck()
                self.assertNotIn('fields', self.advance(pending))
                done = self.settle(second, event=meal, readbackToken='lunch', verifiedLabel='personal')
                self.assertEqual(done['status'], 'verified')
                recheck()
                self.assertNotIn('fields', self.advance(done))

    def test_linked_project_create_reserves_rule_key_and_verifies_latest_readback(self):
        self.remember()
        self.events = []
        create = dict(self.lighthouse, events=[], requireLabel=True)
        self.assertEqual(self.run_item('stage', request='save', **create), {'status': 'remembered'})
        self.assertEqual(self.run_item('stage', ambiguous=True, **create), {'ask': 'category'})
        self.assertEqual(self.run_item('stage', **dict(create, project='Другой')), {'ask': 'category'})
        staged = self.run_item('stage', **create)
        write = self.advance(staged)
        event = dict(self.classified_fields(write, self.work), id='created')
        pending = self.settle(write, event=event, readbackToken='old')
        self.assertEqual((pending['status'], pending['label'], pending['labelStatus']),
                         ('unknown', 'work', 'unknown'))
        self.assertEqual(pending['lookup'], {'eventId': 'created'})
        self.assertEqual(pending['summaryStatus'], 'verified')
        self.assertIn('Не проверено — [work] Работа над Маяком', pending['summary'])
        self.assertEqual(self.settle(write, event=event, readbackToken='new'), pending)
        late = self.settle(write, event=event, readbackToken='old', verifiedLabel='work')
        self.assertEqual(late['status'], 'unknown')
        self.assertNotIn('label', late)
        self.assertNotIn('fields', self.prepare(request='move', event=event))
        done = self.settle(write, event=event, readbackToken='new', verifiedLabel='work')
        self.assertEqual((done['status'], done['labelStatus']), ('verified', 'verified'))
        self.assertIn('Проверено — [work] Работа над Маяком', done['summary'])
        self.assertNotIn('fields', self.advance(done))
        self.classified_fields(self.prepare(request='move', event=event), self.work)

    def test_linked_move_checks_source_and_readback_before_freeing_slot(self):
        source = dict(self.book, recurringEventId='series', originalStartTime=self.book['start'],
                      colorId='9', extendedProperties={'private': {'pantheonRequest': 'marker', 'keep': 'yes'}})
        self.events = [source]
        move = dict(operation='update', scope='occurrence', event=source, override=self.personal,
                    requireLabel=True, change='shorten', minutes=30)
        wrong = [dict(originalStartTime=self.book['end']), dict(recurringEventId='other'),
                 dict(extendedProperties={'private': {'pantheonRequest': 'other'}}),
                 dict(extendedProperties={'private': {'pantheonRequest': 'marker'}}),
                 dict(summary='Другое'), dict(colorId='1')]
        for change in wrong:
            with self.subTest(change=change):
                self.assertEqual(self.run_item('stage', **move, events=[dict(source, **change)])['status'], 'stale')
        staged = self.run_item('stage', **move, events=self.events)
        pair = self.run_item('stage', **self.lunch, related=self.first, revision=staged['revision'],
                             operation='create', summary='Обед', events=self.events, **self.window('12:30', '13:00'))
        for change in wrong:
            pair = self.advance(pair, events=[dict(source, **change)])
            self.assertNotIn('fields', pair)
        write = self.advance(pair)
        fields = self.classified_fields(write, self.personal, 'Чтение')
        self.assertNotIn('extendedProperties', fields)
        moved = {**source, **fields}
        self.events = [moved]
        for change in wrong:
            with self.subTest(change=change):
                partial = self.settle(write, event=dict(moved, **change), readbackToken='bad')
                self.assertNotIn('label', partial)
                self.assertEqual(partial['status'], 'unknown')
                self.assertIn('Не проверено', partial['summary'])
                self.assertNotIn('fields', self.advance(partial))
        pending = self.settle(write, event=moved, readbackToken='check')
        self.assertEqual(pending['labelStatus'], 'unknown')
        self.assertNotIn('fields', self.advance(pending))
        self.assertEqual(self.run_item('resolve', event=moved)['status'], 'unknown')
        self.assertEqual(self.settle(write, event=moved, readbackToken='check',
                                     verifiedLabel='personal')['status'], 'unknown')
        self.settle(write, event=moved, readbackToken='fresh')
        done = self.settle(write, event=moved, readbackToken='fresh', verifiedLabel='personal')
        self.assertEqual((done['status'], done['labelStatus']), ('staged', 'verified'))
        self.assertIn('Проверено — [personal] Чтение 12:00–12:30', done['summary'])
        for change in wrong:
            done = self.advance(done, events=[dict(moved, **change)])
            self.assertNotIn('fields', done)
        self.assertEqual(self.advance(done)['write'], self.lunch)

    def test_linked_proposal_cannot_bypass_pending_or_changed_event_choice(self):
        pair = self.stage_pair()
        override = self.prepare(request='override', event=self.book, override=self.work)
        pair = self.advance(pair)
        self.assertNotIn('fields', pair)
        blocked = self.run_item('stage', **self.latest, operation='update', event=self.book,
                                events=self.events, change='shorten', minutes=15)
        self.assertEqual(blocked, {'status': 'unknown', 'lookup': {'eventId': 'one'}})
        self.resolve_classified('override', {**self.book, **override['fields']}, self.work)
        self.assertEqual(self.advance(pair, approved=True)['status'], 'stale')
        self.assertNotIn('fields', self.advance(pair, approved=True))

    def test_unresolved_linked_move_cannot_be_reissued_as_a_single_or_another_group(self):
        pair = self.stage_pair()
        write = self.advance(pair)
        self.assertEqual(self.settle(write, error='timeout')['status'], 'unknown')
        for action in ('prepare', 'stage'):
            with self.subTest(action=action):
                snapshot = {'events': self.events} if action == 'stage' else {}
                result = self.run_item(action, **self.latest, operation='update', event=self.book,
                                       change='shorten', minutes=40, **snapshot)
                self.assertEqual(result, {'status': 'unknown', 'lookup': {'eventId': 'one'}})
        current = dict(self.book, **write['fields'])
        settled = self.settle(write, event=current)
        correction = self.run_item('stage', **self.latest, replaces=self.first, revision=settled['revision'],
                                   operation='update', event=current, events=[current], change='shorten', minutes=10)
        self.assertEqual(correction['status'], 'staged')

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
                if request == 'confirm':
                    # The other legacy receipt for this same occurrence is still uncertain.
                    self.assertEqual(self.prepare_mail(request=request)['status'], 'skipped')
                self.assertNotIn('fields', self.run_item('confirm', request=request, revision=1))
        for request in ('confirm', 'unknown'):
            self.assertEqual(self.prepare_mail(request=request)['status'], 'ready')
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

    def test_skipped_create_keeps_its_dependency_across_prepare_and_stage(self):
        move = dict(request='msg1', item='move')
        lunch = dict(item='lunch', operation='create', summary='Обед', **self.window('12:00', '13:00'))
        skipped = dict(status='skipped', reason='unverified_dependency')
        for linked in (False, True):
            for rejected in (False, True):
                with self.subTest(linked=linked, rejected=rejected):
                    self.db = self.root / f'dependency-{linked}-{rejected}.sqlite'
                    write = self.prepare(**move, event=self.book, minutes=60)
                    if linked:
                        group = self.run_item('stage', **self.latest, related=move, revision=0, events=[self.book],
                                              operation='create', summary='Почта', **self.window('15:00', '16:00'))
                        self.assertEqual(group['write'], move)
                    evidence = dict(rejected=True) if rejected else dict(error='timeout')
                    if linked:
                        self.settle(group, **evidence)
                    else:
                        self.run_item('resolve', **move, **evidence)
                    self.assertEqual(self.run_item('prepare', **lunch, dependsOn='move'), skipped)
                    self.assertNotIn('fields', self.run_item('prepare', **lunch))
                    self.assertNotIn('revision', self.run_item('stage', **lunch, events=[]))
                    self.assertNotIn('fields', self.run_item('advance', related=dict(request='msg1', item='lunch'),
                                                             revision=1, events=[], approved=True))
                    other = dict(self.book, id='other')
                    alternate = self.prepare(item='alternate', event=other, minutes=120)
                    moved = dict(other, **alternate['fields'])
                    self.assertEqual(self.run_item('resolve', item='alternate', event=moved)['status'], 'verified')
                    self.assertNotIn('fields', self.run_item('prepare', **lunch, dependsOn='alternate'))
                    self.assertNotIn('revision', self.run_item('stage', **lunch, related=move, revision=0,
                                                               events=[self.book]))
                    for scope in (dict(owner='other'), dict(calendar='other'), dict(request='other')):
                        self.assertEqual(self.run_item('prepare', **lunch, **scope)['status'], 'ready')
                    if not rejected:
                        event = dict(self.book, **write['fields'])
                        self.assertEqual(self.run_item('resolve', **move, event=event)['status'], 'verified')
                    retry = self.run_item('prepare', **lunch, dependsOn='move')
                    if linked or rejected:
                        self.assertEqual(retry, skipped)
                    else:
                        self.assertEqual(retry['status'], 'ready')
                        self.assertNotIn('fields', self.run_item('prepare', **lunch, dependsOn='move'))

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
        # A missing or malformed reference, or a deletion, never reserves the key.
        self.assertEqual(self.prepare_mail()['status'], 'ready')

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

    def telegram_plan(self, *others, promoted=False):
        self.events = [self.book, *others]
        cut = dict(telegram=self.peer, operation='update', event=self.book,
                   scheduleHint=dict(title='Чтение', end='12:30'), change='shorten', minutes=30)
        if promoted:
            proposal = self.run_item('prepare', **cut, ask=True, conflicts=[])
            self.assertEqual(self.bind(proposal), {'status': 'bound'})
            first = self.run_item('inspect', **self.lunch, telegram=self.peer, related=self.first)
        else:
            first = self.run_item('stage', **cut, events=self.events)
        pair = self.run_item('stage', **self.lunch, telegram=self.peer, operation='create', summary='Обед',
                             scheduleHint=dict(title='обед', start='12:30', end='13:00'), events=self.events,
                             related=self.first, revision=first['revision'], **self.window('12:30', '13:00'))
        self.hint = dict(title='обед', end='13:10', correction=True)
        self.anchor = dict(self.latest, telegram=self.peer, related=self.latest, scheduleHint=self.hint)
        final = self.correct_lunch(pair['revision'], telegram=self.peer, scheduleHint=self.hint)
        for result in (first, pair, final):
            self.assertNotIn('fields', result)
            self.assertNotIn('question', result)
        return final

    def finalize(self, plan, **overrides):
        return self.advance(plan, **{**self.anchor, **overrides})

    def bind_plan(self, proposal, question_id='90', **overrides):
        args = dict(self.anchor, revision=proposal['revision'], question=proposal['question'], questionId=question_id)
        return self.run_item('bind_group', **{**args, **overrides})

    def plan_reply(self, plan):
        proposal = self.finalize(plan)
        self.assertEqual(self.bind_plan(proposal), {'status': 'bound'})
        return dict(self.peer, replyTo='90', question=proposal['question'])

    def series_question(self, request='10'):
        return self.reply(self.peer, 'schedule', request=request, at=100, summary='Планёрка',
                          startDate='2026-12-01', through='2026-12-31', timeZone='Asia/Tomsk', conflicts=[],
                          rules=[dict(item='weekly', days=['MO'], start='11:00', end='11:30')],
                          years={'2026': dict(source='fixture', verified=True, daysOff=[], workingDays=[])})

    def test_group_and_series_cannot_share_question_ids_or_consume_each_others_replies(self):
        for group_first in (True, False):
            with self.subTest(group_first=group_first):
                self.db = self.root / f'questions-{group_first}.sqlite'
                series = self.series_question()
                plan = self.finalize(self.telegram_plan(self.call))

                def bind_series(message):
                    return self.reply(self.peer, 'bind_schedule', request='10', questionId=message,
                                      question=series['question'])

                if group_first:
                    self.assertEqual(self.bind_plan(plan, '11'), {'status': 'bound'})
                    self.assertEqual(bind_series('11'), {'ask': 'confirmation'})
                    self.assertEqual(bind_series('12'), {'status': 'bound'})
                else:
                    self.assertEqual(bind_series('12'), {'status': 'bound'})
                    self.assertEqual(self.bind_plan(plan, '12'), {'ask': 'confirmation'})
                    self.assertEqual(self.bind_plan(plan, '11'), {'status': 'bound'})
                linked = dict(self.peer, replyTo='11', question=plan['question'])
                managed = dict(self.peer, replyTo='12', question=series['question'])
                ref = dict(item='weekly', receiptRef=series['preview']['rules'][0]['receiptRef'])
                self.assertNotIn('fields', self.reply(linked, 'confirm_rule', conflicts=[], **ref))
                self.assertNotIn('fields', self.reply(managed, 'advance', events=self.events))
                self.assertNotIn('fields', self.reply(linked, 'advance', events=self.events, **ref))
                rule = self.reply(managed, 'confirm_rule', conflicts=[], **ref)
                self.assertEqual(rule['status'], 'ready')
                move = self.reply(linked, 'advance', events=self.events)
                self.assertEqual(move['write'], self.first)
                master = dict(rule['fields'], id='master')
                for _ in range(2):
                    wrong = self.reply(linked, 'settle', related=self.first, event=master)
                    self.assertEqual(wrong['lookup'], {'eventId': self.book['id']})
                self.events[0] = dict(self.book, **move['fields'])
                self.reply(linked, 'settle', related=self.first, event=self.events[0])
                self.assertEqual(self.reply(managed, 'resolve', events=[master], **ref)['status'], 'verified')
                self.assertEqual(self.reply(linked, 'advance', events=self.events)['write'], self.latest)

    def test_managed_series_and_linked_edits_reserve_distinct_keys_and_targets(self):
        series = self.series_question()
        self.assertEqual(self.reply(self.peer, 'bind_schedule', request='10', questionId='11',
                                    question=series['question']), {'status': 'bound'})
        reply = dict(self.peer, replyTo='11', question=series['question'])
        ref = dict(item='weekly', receiptRef=series['preview']['rules'][0]['receiptRef'])
        rule = self.reply(reply, 'confirm_rule', conflicts=[], **ref)
        master = dict(rule['fields'], id='master')
        anchor = dict(request='10', item='weekly')
        cut = dict(telegram=self.peer, operation='update', event=self.book, change='shorten', minutes=30,
                   events=[self.book])
        for part in ('weekly', 'renamed'):
            self.assertEqual(self.run_item('stage', request='10', item=part, **cut), {'ask': 'target'})
        self.assertNotIn('summary', self.run_item('inspect', telegram=self.peer, related=anchor))
        self.assertNotIn('revision', self.run_item('stage', related=anchor, revision=0, **cut))
        self.assertNotIn('revision', self.run_item('stage', **cut, **ref))
        occurrence = dict(id='instance', recurringEventId='master', originalStartTime=master['start'],
                          start=master['start'], end=master['end'], summary=master['summary'])
        marked = dict(occurrence, extendedProperties=master['extendedProperties'])
        edit = dict(cut, scope='occurrence', event=marked, events=[marked], minutes=10)
        self.assertEqual(self.run_item('stage', **edit), {'ask': 'scope'})
        edit.update(event=occurrence, events=[occurrence])
        staged = self.run_item('stage', **edit)
        self.assertEqual(staged['status'], 'staged')
        self.assertEqual(self.reply(reply, 'resolve', events=[master], **ref)['status'], 'verified')
        blocked = self.run_item('advance', telegram=self.peer, related=self.first, revision=staged['revision'],
                                events=[occurrence], at=104)
        self.assertEqual(blocked['status'], 'stale')
        self.assertEqual(self.run_item('stage', request='other', **edit), {'ask': 'scope'})
        self.run_item('stage', request='20', related=self.first, revision=0, **cut)
        self.assertNotIn('preview', self.series_question('20'))
        cancel = dict(telegram=self.peer, request='40', item='cancel', operation='delete', scope='occurrence',
                      seriesRef=ref['receiptRef'], weekday='MO', asOf='2026-12-01T10:00:00+07:00', event=occurrence)
        self.assertEqual(self.run_item('prepare_occurrence', at=105, **cancel), {'status': 'unknown'})
        self.assertEqual(self.run_item('prepare_occurrence', at=1000, **cancel)['fields'], {'eventId': 'instance'})

    def test_telegram_advance_requires_latest_item_and_matching_reference_before_claim_or_write(self):
        for others in ([], [self.call]):
            with self.subTest(conflict=bool(others)):
                self.db = self.root / f'anchor-{len(others)}.sqlite'
                plan = self.telegram_plan(*others)
                for change in (dict(item='unrelated'), dict(related=self.first),
                               dict(self.first, related=self.first), dict(related=self.lunch)):
                    refused = self.finalize(plan, **change)
                    self.assertNotIn('fields', refused)
                    self.assertNotIn('question', refused)
                if others:
                    reply = self.plan_reply(plan)
                    self.assertEqual(self.reply(reply, 'context'), dict(plan, **self.latest))
                else:
                    first = self.finalize(plan)
                    self.assertEqual(first['write'], self.first)
                    self.events[0] = dict(self.book, **first['fields'])
                    settled = self.run_item('settle', **self.latest, telegram=self.peer,
                                            related=self.first, event=self.events[0])
                    self.assertNotIn('fields', self.finalize(settled, related=self.first))
                    self.assertEqual(self.finalize(settled)['write'], self.latest)

    def test_latest_telegram_edit_remains_anchor_when_it_is_verified_first(self):
        self.events = [self.book]
        lunch = self.run_item('stage', telegram=self.peer, **self.lunch, events=self.events,
                              operation='create', summary='Обед', **self.window('12:30', '13:00'))
        pair = self.run_item('stage', telegram=self.peer, **self.latest, events=self.events,
                             related=self.lunch, revision=lunch['revision'], operation='update',
                             event=self.book, change='shorten', minutes=30)
        anchor = dict(self.latest, telegram=self.peer, related=self.latest)
        move = self.advance(pair, **anchor)
        self.assertEqual(move['write'], self.latest)
        self.events[0] = dict(self.book, **move['fields'])
        checked = self.run_item('settle', **anchor, event=self.events[0])
        self.assertNotIn('fields', self.advance(checked, telegram=self.peer, **self.lunch, related=self.lunch))
        self.assertEqual(self.advance(checked, **anchor)['write'], self.lunch)

    def test_group_reply_authorizes_only_the_bound_plan_and_its_actual_writes(self):
        plan = self.telegram_plan(self.call)
        self.assertEqual(plan['conflicts'], [self.window('13:00', '13:10')])
        for change in (dict(approved=True), dict(telegram=None), dict(request='msg2'), dict(request='other'),
                       dict(telegram=dict(self.peer, account='foreign'))):
            result = self.finalize(plan, **change)
            self.assertNotIn('question', result)
            self.assertNotIn('fields', result)
        reply = self.plan_reply(plan)
        self.assertEqual(reply['question'].count('?'), 1)
        for window in ('12:00–12:30', '12:30–13:10', '13:00–13:10'):
            self.assertIn(window, reply['question'])
        context = self.reply(reply, 'context')
        self.assertEqual(context, dict(plan, **self.latest))
        for forged in (dict(reply, account='other'), dict(reply, question='?'), dict(reply, replyTo='99')):
            self.assertNotIn('summary', self.reply(forged, 'context'))
        for args in (dict(related=self.first), dict(item='c'), dict(approved=True), dict(revision=plan['revision'])):
            self.assertNotIn('fields', self.reply(reply, 'advance', events=self.events, **args))
        with ThreadPoolExecutor(max_workers=2) as pool:
            attempts = list(pool.map(lambda _: self.reply(reply, 'advance', events=self.events), range(2)))
        self.assertCountEqual([r['status'] for r in attempts], ['ready', 'unknown'])
        move = next(r for r in attempts if r['status'] == 'ready')
        self.assertEqual(move['write'], self.first)
        self.events[0] = dict(self.book, **move['fields'], etag='after')
        self.assertNotIn('summary', self.reply(reply, 'settle', related=self.latest, rejected=True))
        self.assertEqual(self.reply(reply, 'settle', related=self.first, error='timeout')['status'], 'unknown')
        self.assertNotIn('fields', self.reply(reply, 'advance', events=self.events))
        settled = self.reply(reply, 'settle', related=self.first, event=self.events[0])
        self.assertNotIn('fields', self.finalize(settled))
        create = self.reply(reply, 'advance', events=self.events)
        self.assertEqual(create['write'], self.latest)
        done = self.reply(reply, 'settle', related=self.latest, event=dict(create['fields'], id='saved'))
        self.assertEqual(done['status'], 'verified')
        for result in (move, settled, create, done):
            self.assertEqual((result['request'], result['item']), ('msg3', 'c'))
        self.assertNotIn('fields', self.reply(reply, 'advance', events=self.events))

    def test_group_question_claim_and_binding_are_once_only_across_question_types(self):
        self.linked('80', calendar='other')
        plan = self.telegram_plan(self.call)
        with ThreadPoolExecutor(max_workers=2) as pool:
            claims = list(pool.map(lambda _: self.finalize(plan), range(2)))
        self.assertEqual(sum('question' in result for result in claims), 1)
        proposal = next(result for result in claims if 'question' in result)
        self.assertNotIn('question', self.finalize(plan, item='renamed'))
        for change in (dict(questionId='80'), dict(item='other'), dict(related=self.first),
                       dict(question='?'), dict(revision=True), dict(request='other')):
            self.assertNotEqual(self.bind_plan(proposal, **change).get('status'), 'bound')
        self.assertEqual(self.bind_plan(proposal), {'status': 'bound'})
        self.assertNotEqual(self.bind_plan(proposal, '91').get('status'), 'bound')
        single = self.ask(calendar='third')
        self.assertNotEqual(self.bind(single, '90', calendar='third').get('status'), 'bound')

    def test_lost_group_submission_cannot_be_retried_with_an_edited_snapshot(self):
        plan = self.telegram_plan(self.call)
        proposal = self.finalize(plan)
        changed = self.finalize(plan, events=[self.book, dict(self.call, etag='another')])
        self.assertNotIn('question', changed)
        self.assertNotIn('fields', changed)
        self.assertNotIn('question', self.finalize(changed))
        removed = self.finalize(changed, events=[self.book])
        self.assertNotIn('fields', self.finalize(removed, events=[self.book]))
        self.assertNotEqual(self.bind_plan(proposal).get('status'), 'bound')

    def test_group_correction_keeps_pending_consent_and_revokes_older_question(self):
        plan = self.telegram_plan(self.call)
        reply = self.plan_reply(plan)
        edit = dict(request='new', item='late', telegram=self.peer, replaces=self.latest,
                    events=self.events, operation='create', summary='Обед', revision=plan['revision'])
        hint = dict(self.hint, end='13:05')
        for change in (dict(summary='Ужин'), self.window('12:40', '13:05'), self.window('12:30', '13:06')):
            args = {**edit, **self.window('12:30', '13:05'), **change}
            result = self.run_item('stage', **args, scheduleHint=hint)
            self.assertNotIn('revision', result)
        revised = self.run_item('stage', **edit, **self.window('12:30', '13:05'), scheduleHint=hint)
        self.assertEqual(revised['conflicts'], [self.window('13:00', '13:05')])
        self.assertNotIn('fields', self.reply(reply, 'advance', events=self.events))
        latest = dict(request='new', item='late')
        self.assertIn('question', self.finalize(revised, **latest, related=latest, scheduleHint=hint))

    def test_group_promotion_keeps_explicit_single_consent_on_replacement(self):
        old = self.linked(event=self.book, change='shorten', minutes=30)
        edit = dict(self.latest, telegram=self.peer, replaces=self.first, revision=0, operation='update',
                    event=self.book, events=[self.book], change='shorten', minutes=15)
        revised = self.run_item('stage', **edit)
        final = self.run_item('advance', **self.latest, telegram=self.peer, related=self.latest,
                              revision=revised['revision'], events=[self.book])
        self.assertNotIn('fields', final)
        self.assertIn('question', final)
        self.assertNotIn('fields', self.reply(old, event=self.book, conflicts=[]))

    def test_photo_and_foreign_receipts_are_ineligible_for_group_links(self):
        for origin in (dict(photoReceipt=True), dict(telegram=dict(self.peer, account='foreign'))):
            with self.subTest(origin=origin):
                self.db = self.root / ('photo.sqlite' if 'photoReceipt' in origin else 'foreign.sqlite')
                self.prepare(**origin, event=self.book)
                create = dict(self.lunch, telegram=self.peer, operation='create', summary='Обед',
                              **self.window('12:30', '13:00'))
                denied = self.run_item('stage', related=self.first, revision=0, events=[self.book], **create)
                self.assertNotIn('summary', denied)
                self.assertNotIn('lookup', self.run_item('inspect', **self.lunch, telegram=self.peer, related=self.first))
                self.assertEqual(self.run_item('prepare', **create)['status'], 'ready')

    def test_group_reply_invalidates_changed_evidence_even_after_first_readback(self):
        for index, change in enumerate((dict(etag='new'), dict(summary='Другой'), dict(colorId='2'),
                                        dict(status='confirmed'), dict(extendedProperties={'private': {'x': 'y'}}),
                                        dict(originalStartTime=self.call['end']), None)):
            with self.subTest(change=change):
                self.db = self.root / f'group-reply-{index}.sqlite'
                call = dict(self.call, recurringEventId='r', originalStartTime=self.call['start'])
                reply = self.plan_reply(self.telegram_plan(call))
                if index:
                    move = self.reply(reply, 'advance', events=self.events)
                    self.events[0] = dict(self.book, **move['fields'], etag='after')
                    self.reply(reply, 'settle', related=self.first, event=self.events[0])
                changed = ([self.events[0], dict(call, **change)] if change else
                           [dict(self.events[0], etag='changed-again'), call])
                self.assertNotIn('fields', self.reply(reply, 'advance', events=changed))
                self.assertNotIn('fields', self.reply(reply, 'advance', events=self.events))

    def test_schedule_hint_cannot_select_an_unrelated_change(self):
        hint = dict(title='чтение', end='12:30')
        for change in (dict(summary='Другое'), dict(start=self.window('11:00', '12:30')['start']),
                       dict(end=self.window('12:00', '12:31')['end'])):
            args = dict(telegram=self.peer, operation='update', event=self.book, scheduleHint=hint,
                        **self.window('12:00', '12:30'))
            if 'summary' in change:
                args['event'] = dict(self.book, **change)
            else:
                args.update(change)
            self.assertNotIn('fields', self.run_item('prepare', **args))
        plan = self.telegram_plan()
        self.assertNotIn('fields', self.finalize(plan, request='msg1'))
        self.assertEqual(self.finalize(plan)['status'], 'ready')

    def test_promoted_single_cannot_still_authorize_a_write_by_reply(self):
        old = self.linked(event=self.book, change='shorten', minutes=30)
        args = dict(self.lunch, related=self.first, revision=0, operation='create', summary='Обед',
                    events=[self.book], **self.window('12:30', '13:00'))
        self.assertNotIn('summary', self.run_item('stage', telegram=dict(self.peer, account='other'), **args))
        group = self.run_item('stage', telegram=self.peer, **args)
        self.assertEqual(group['status'], 'confirm')
        self.assertNotIn('fields', self.reply(old, event=self.book, conflicts=[]))
        self.assertNotIn('target', self.reply(old, 'context'))
        self.assertNotIn('fields', self.run_item('advance', **self.lunch, related=self.first,
                                                  revision=group['revision'], events=[self.book], approved=True))

    def test_failed_promotion_invalidates_only_current_pending_single(self):
        source = dict(self.book, etag='v1')
        for index, changed in enumerate((dict(etag='v2'), dict(status='cancelled'), dict(summary='Другое'))):
            with self.subTest(changed=changed):
                self.db = self.root / f'promotion-{index}.sqlite'
                reply = self.linked(event=source, change='shorten', minutes=30)
                args = dict(self.lunch, telegram=self.peer, related=self.first, operation='create',
                            summary='Обед', events=[dict(source, **changed)], **self.window('12:30', '13:00'))
                self.run_item('stage', **args, revision=1)
                self.assertEqual(self.reply(reply, 'context')['status'], 'confirm')
                self.assertEqual(self.run_item('stage', **args, revision=0)['status'], 'stale')
                self.assertEqual(self.run_item('status', telegram=self.peer)['status'], 'stale')
                self.assertNotIn('fields', self.reply(reply, event=source, conflicts=[]))

    def test_failed_promotion_invalidates_single_only_on_conflict_drift(self):
        call = dict(self.call, **self.window('12:15', '12:20'), etag='C1')
        for case, before, after, valid in (
                ('appeared', [], [call], False), ('gone', [call], [], False),
                ('changed', [call], [dict(call, etag='C2')], False),
                ('same', [call], [call], True), ('unrelated', [], [self.call], True)):
            with self.subTest(case=case):
                self.db = self.root / f'promotion-{case}.sqlite'
                reply = self.linked(event=self.book, change='shorten', minutes=30, conflicts=before)
                args = dict(self.lunch, telegram=self.peer, related=self.first, operation='create',
                            summary='Обед', events=[self.book, *after], ambiguous=True, **self.window('12:30', '13:00'))
                self.run_item('stage', **args, revision=1)
                self.assertEqual(self.reply(reply, 'context')['status'], 'confirm')
                self.assertNotIn('fields', self.run_item('stage', **args, revision=0))
                self.assertEqual(self.run_item('status', telegram=self.peer)['status'],
                                 'confirm' if valid else 'stale')
                self.assertEqual('fields' in self.reply(reply, event=self.book, conflicts=before), valid)

    def test_promotion_can_ask_about_a_new_conflict_without_reusing_single_consent(self):
        reply = self.linked(event=self.book, change='shorten', minutes=30)
        call = dict(self.call, **self.window('12:15', '12:20'))
        events = [self.book, call]
        pair = self.run_item('stage', **self.lunch, telegram=self.peer, related=self.first, revision=0,
                             operation='create', summary='Обед', events=events, **self.window('12:30', '13:00'))
        self.assertEqual(pair['status'], 'confirm')
        self.assertEqual(pair['conflicts'], [self.window('12:15', '12:20')])
        self.assertNotIn('fields', self.reply(reply, event=self.book, conflicts=[]))
        question = self.run_item('advance', **self.lunch, telegram=self.peer, related=self.lunch,
                                 revision=pair['revision'], events=events)
        self.assertIn('12:15–12:20', question['question'])
        self.assertNotIn('fields', question)

    def test_delayed_conflict_checks_newer_calendar_writes_before_grant(self):
        call = dict(self.call, etag='c1')
        changed = dict(call, **self.window('12:40', '14:00'), etag='c2')
        for case in ('moved', 'etag', 'pending', 'rejected', 'elsewhere', 'moved-in', 'other-calendar'):
            with self.subTest(case=case):
                self.db = self.root / f'conflict-{case}.sqlite'
                visible = case != 'moved-in'
                self.events = [call] if visible else []
                self.anchor = dict(self.lunch, related=self.lunch, telegram=self.peer)
                plan = self.run_item('stage', telegram=self.peer, **self.lunch, operation='create', summary='Обед',
                                     events=self.events, **self.window('12:30', '13:10'))
                reply = self.plan_reply(plan) if visible else None
                source = dict(call, **self.window('15:00', '16:00')) if not visible else call
                if case == 'elsewhere':
                    source = dict(source, id='other', **self.window('15:00', '16:00'))
                moved = dict(source, etag='c2') if case in ('etag', 'elsewhere') else changed
                key = dict(telegram=self.peer, request='change', calendar='other' if case == 'other-calendar' else 'primary')
                self.assertEqual(self.run_item('prepare', **key, operation='update', event=source,
                                               start=moved['start'], end=moved['end'])['status'], 'ready')
                if case != 'pending':
                    outcome = dict(rejected=True) if case == 'rejected' else dict(event=moved)
                    self.assertEqual(self.run_item('resolve', **key, **outcome)['status'],
                                     'failed' if case == 'rejected' else 'verified')
                result = self.reply(reply, 'advance', events=self.events) if reply else self.finalize(plan)
                valid = case in ('rejected', 'elsewhere', 'other-calendar')
                self.assertEqual(result['status'], 'ready' if valid else 'stale')
                replay = self.reply(reply, 'advance', events=self.events) if reply else self.finalize(plan)
                self.assertNotIn('fields', replay)

    def test_single_conflict_cannot_survive_delayed_reply_restage_or_promotion(self):
        call = dict(self.call, etag='c1')
        meal = dict(operation='create', summary='Обед', **self.window('12:30', '13:10'))
        for case in ('reply', 'restage', 'promote'):
            with self.subTest(case=case):
                self.db = self.root / f'conflict-single-{case}.sqlite'
                reply = self.linked(**meal, conflicts=[call])
                with closing(sqlite3.connect(self.db)) as db, db:
                    db.execute("UPDATE operations SET plan=json_remove(plan,'$.sourceOrder')")
                if case == 'restage':
                    self.run_item('stage', telegram=self.peer, **meal, events=[dict(call, etag='c2')])
                else:
                    move = self.prepare(request='later', event=call, minutes=-20)
                    moved = dict(call, **move['fields'], etag='c2')
                    self.assertEqual(self.run_item('resolve', request='later', event=moved)['status'], 'verified')
                if case == 'promote':
                    group = self.run_item('stage', **self.latest, telegram=self.peer, related=self.first, revision=0,
                                          events=[call], operation='create', summary='Почта', **self.window('14:00', '15:00'))
                    self.assertEqual(group['status'], 'stale')
                self.assertNotIn('fields', self.reply(reply, conflicts=[call]))
                self.assertEqual(self.run_item('status', telegram=self.peer)['status'], 'stale')

    def test_only_latest_external_occurrence_affecting_unsettled_work_can_revoke_consent(self):
        call = dict(self.call, recurringEventId='r', originalStartTime=self.call['start'])
        for case in ('different-occurrence', 'moved-back-out', 'settled-only'):
            with self.subTest(case=case):
                self.db = self.root / f'other-{case}.sqlite'
                old = dict(call, id='old', **self.window('12:10', '12:20'))
                plan = self.telegram_plan(call, old)
                reply = self.plan_reply(plan)
                move = self.reply(reply, 'advance', events=self.events)
                self.events[0] = dict(self.book, **move['fields'])
                self.reply(reply, 'settle', related=self.first, event=self.events[0])
                source = dict(call, originalStartTime=self.book['start'])
                if case == 'moved-back-out':
                    source = dict(call, id='other', **self.window('14:00', '15:00'))
                elif case == 'settled-only':
                    source = old
                delta = {'different-occurrence': -20, 'moved-back-out': -80, 'settled-only': -5}[case]
                later = self.prepare(request='later', event=source, scope='occurrence', minutes=delta)
                moved = dict(source, **later['fields'], etag='c2')
                self.assertEqual(self.run_item('resolve', request='later', event=moved)['status'], 'verified')
                if case == 'moved-back-out':
                    self.prepare(request='back', event=moved, scope='occurrence', minutes=-delta)
                    self.assertEqual(self.run_item('resolve', request='back', event=source)['status'], 'verified')
                self.assertEqual(self.reply(reply, 'advance', events=self.events)['write'], self.latest)

    def test_current_non_reply_observation_after_settlement_revokes_only_changed_consent(self):
        for case in ('target', 'conflict', 'same', 'stale-revision'):
            with self.subTest(case=case):
                self.db = self.root / f'observation-{case}.sqlite'
                plan = self.telegram_plan(self.call)
                reply = self.plan_reply(plan)
                move = self.reply(reply, 'advance', events=self.events)
                self.events[0] = dict(self.book, **move['fields'], etag='R2')
                checked = self.reply(reply, 'settle', related=self.first, event=self.events[0])
                fresh = self.events.copy()
                if case == 'target':
                    fresh[0] = self.book
                elif case != 'same':
                    fresh[1] = dict(self.call, etag='C2')
                current = self.finalize(plan if case == 'stale-revision' else checked, events=fresh, at=104)
                self.assertNotIn('fields', current)
                invalid = case in ('target', 'conflict')
                self.assertEqual(current['revision'], checked['revision'] + int(invalid))
                result = self.reply(reply, 'advance', events=self.events, at=105)
                self.assertEqual('fields' in result, not invalid)

    def test_repeated_stage_rechecks_current_consent_without_reissuing(self):
        for case in ('changed', 'same', 'old', 'foreign'):
            with self.subTest(case=case):
                self.db = self.root / f'repeat-{case}.sqlite'
                self.events = [self.call]
                self.anchor = dict(self.lunch, related=self.lunch, telegram=self.peer)
                args = dict(self.lunch, telegram=self.peer, operation='create', summary='Обед',
                            **self.window('12:30', '13:10'))
                plan = self.run_item('stage', **args, events=self.events)
                reply = self.plan_reply(plan)
                if case == 'old':
                    args['revision'] = 0
                if case == 'foreign':
                    args['telegram'] = dict(self.peer, account='foreign')
                fresh = [dict(self.call, **self.window('12:40', '14:00'), etag='c2')]
                repeat = self.run_item('stage', **args, events=self.events if case == 'same' else fresh)
                self.assertNotIn('fields', repeat)
                self.assertNotIn('question', repeat)
                replay = self.reply(reply, 'advance', events=self.events)
                self.assertEqual('fields' in replay, case != 'changed')
                self.assertNotIn('fields', self.reply(reply, 'advance', events=self.events))

    def test_shorthand_single_restage_rechecks_target_and_conflicts(self):
        source = dict(self.book, etag='R1')
        call = dict(self.call, **self.window('12:40', '14:00'), etag='C1')
        for operation in ('update', 'create'):
            for drift, legacy in ((True, False), (False, False), (True, True)):
                with self.subTest(operation=operation, drift=drift, legacy=legacy):
                    self.db = self.root / f'hint-{operation}-{drift}-{legacy}.sqlite'
                    if operation == 'update':
                        args = dict(operation='update', event=source, change='shorten', minutes=30,
                                    scheduleHint=dict(title='Чтение', end='12:30'))
                        original, event = dict(event=source, conflicts=[]), source
                    else:
                        args = dict(operation='create', summary='Обед', **self.window('12:30', '13:00'),
                                    scheduleHint=dict(title='обед', start='12:30', end='13:00'))
                        original, event = dict(conflicts=[call]), call
                    reply = self.linked(**args, conflicts=original['conflicts'])
                    if legacy:
                        with closing(sqlite3.connect(self.db)) as db, db:
                            db.execute("UPDATE operations SET plan=json_remove(plan,'$.scheduleHint')")
                    observed = dict(event, etag='v2') if drift else event
                    repeat = self.run_item('stage', telegram=self.peer, **args, events=[observed])
                    self.assertNotIn('fields', repeat)
                    self.assertEqual(repeat['status'], 'stale' if drift else 'confirm')
                    self.assertEqual('fields' in self.reply(reply, **original), not drift)
                    self.assertNotIn('fields', self.reply(reply, **original))

    def test_pending_external_destination_blocks_dependent_until_reconciled(self):
        for mode in ('telegram', 'operator', 'legacy'):
            with self.subTest(mode=mode):
                self.db = self.root / f'pending-into-{mode}.sqlite'
                origin = dict(telegram=self.peer) if mode != 'operator' else {}
                move = self.prepare(**origin, event=self.reading, minutes=60)
                self.run_item('resolve', **origin, event=dict(self.reading, **move['fields']))
                proposal = self.prepare_mail(**origin, ask=True, conflicts=[])
                if origin:
                    self.assertEqual(self.bind(proposal, item='mail'), {'status': 'bound'})
                    reply = dict(self.peer, replyTo='20', question=proposal['question'])
                if mode == 'legacy':
                    with closing(sqlite3.connect(self.db)) as db, db:
                        db.execute("UPDATE operations SET plan=json_remove(plan,'$.dependsOn') WHERE item='mail'")

                def confirm():
                    if origin:
                        return self.reply(reply, conflicts=[])
                    return self.run_item('confirm', item='mail')

                for start, end in [('15:40', '16:00'), ('16:00', '16:20')]:
                    ref = dict(origin, request=start)
                    change = self.run_item('prepare', **ref, operation='update', event=self.call,
                                           **self.window(start, end))
                    self.assertEqual(change['status'], 'ready')
                    self.assertEqual(self.run_item('resolve', **ref, error='timeout')['status'], 'unknown')
                    if start == '15:40':
                        self.assertNotIn('fields', confirm())
                        self.assertNotIn('fields', self.prepare_mail(**origin, item='next', summary='Сверка'))
                        self.assertEqual(self.run_item('resolve', **ref, rejected=True)['status'], 'failed')
                self.assertEqual(confirm()['status'], 'ready')
                self.assertNotIn('fields', confirm())

    def test_stage_rechecks_separate_target_before_replay_or_clarification(self):
        source = dict(self.book, etag='v1', recurringEventId='r', originalStartTime=self.book['start'],
                      extendedProperties={'private': {'pantheonRequest': 'marker'}})
        for mode in ('repeat', 'replace', 'related'):
            for index, change in enumerate((dict(etag='v2'), dict(status='cancelled'), dict(summary='Другое'),
                                            dict(extendedProperties={}), dict(originalStartTime=self.book['end']),
                                            dict(colorId='4'), {})):
                with self.subTest(mode=mode, change=change):
                    self.db = self.root / f'separate-{mode}-{index}.sqlite'
                    self.events = [source]
                    self.anchor = dict(self.first, telegram=self.peer, related=self.first)
                    args = dict(telegram=self.peer, operation='update', scope='occurrence', event=source,
                                change='shorten', minutes=30, ask=True, events=self.events)
                    plan = self.run_item('stage', **args)
                    reply = self.plan_reply(plan)
                    if mode != 'repeat':
                        args.update(self.latest, revision=plan['revision'], ambiguous=True)
                        args['replaces' if mode == 'replace' else 'related'] = self.first
                    args['event'] = dict(source, **change)
                    obsolete = self.run_item('stage', **dict(args, revision=plan['revision'] + 1))
                    self.assertNotIn('fields', obsolete)
                    self.assertEqual(self.reply(reply, 'context')['status'], 'confirm')
                    observed = self.run_item('stage', **args)
                    self.assertNotIn('fields', observed)
                    result = self.reply(reply, 'advance', events=self.events)
                    self.assertEqual('fields' in result, not change)
                    self.assertNotIn('fields', self.reply(reply, 'advance', events=self.events))

    def test_unrelated_update_does_not_revoke_a_bound_target(self):
        self.events = [self.book]
        self.anchor = dict(self.first, telegram=self.peer, related=self.first)
        plan = self.run_item('stage', telegram=self.peer, operation='update', event=self.book,
                             change='shorten', minutes=30, ask=True, events=self.events)
        reply = self.plan_reply(plan)
        for relation in ('related', 'replaces'):
            unrelated = self.run_item('stage', request=relation, telegram=self.peer, operation='update',
                                      event=self.call, events=self.events, ambiguous=True,
                                      revision=plan['revision'], **{relation: self.first})
            self.assertNotIn('fields', unrelated)
        self.assertEqual(self.reply(reply, 'advance', events=self.events)['write'], self.first)

    def test_external_update_rechecks_both_views_of_pending_conflicts(self):
        call = dict(self.call, etag='c1')
        earlier = dict(call, **self.window('12:35', '14:00'), etag='c2')
        later = dict(call, **self.window('14:00', '15:00'))
        for case, supplied, valid in (
                ('moved', earlier, False), ('gone', later, False), ('etag', dict(call, etag='c2'), False),
                ('cancelled', dict(id=call['id'], status='cancelled'), False),
                ('unlisted', dict(earlier, id='extra'), False), ('same', call, True),
                ('unrelated', dict(later, id='extra'), True), ('obsolete', earlier, True)):
            with self.subTest(case=case):
                self.db = self.root / f'views-{case}.sqlite'
                self.events = [call]
                self.anchor = dict(self.first, related=self.first, telegram=self.peer)
                plan = self.run_item('stage', telegram=self.peer, operation='create', summary='Обед',
                                     events=self.events, **self.window('12:30', '13:10'))
                reply = self.plan_reply(plan)
                observed = self.run_item('stage', telegram=self.peer, **self.latest, related=self.first,
                                         revision=0 if case == 'obsolete' else plan['revision'], operation='update',
                                         event=supplied, events=self.events, ambiguous=case != 'cancelled',
                                         **self.window('16:00', '17:00'))
                self.assertNotIn('fields', observed)
                self.assertEqual('fields' in self.reply(reply, 'advance', events=self.events), valid)
                self.assertNotIn('fields', self.reply(reply, 'advance', events=self.events))

    def test_dependent_single_checks_restage_evidence_without_becoming_a_group(self):
        for case in ('new', 'restored', 'unchanged', 'obsolete', 'link', 'legacy'):
            with self.subTest(case=case):
                self.db = self.root / f'dependent-observation-{case}.sqlite'
                move = self.prepare(telegram=self.peer, event=self.reading, minutes=60)
                moved = dict(self.reading, **move['fields'])
                self.run_item('resolve', telegram=self.peer, event=moved)
                proposal = self.prepare_mail(telegram=self.peer, ask=True, conflicts=[])
                self.assertEqual(self.bind(proposal, item='mail'), {'status': 'bound'})
                reply = dict(self.peer, replyTo='20', question=proposal['question'])
                if case == 'legacy':
                    with closing(sqlite3.connect(self.db)) as db, db:
                        db.execute("UPDATE operations SET plan=json_remove(plan,'$.dependsOn') WHERE item='mail'")
                args = dict(telegram=self.peer, item='mail', operation='create', summary='Разбор почты',
                            **self.window('15:00', '16:00'))
                events = [self.reading] if case == 'restored' else [moved]
                if case not in ('unchanged', 'restored'):
                    events.append(dict(self.call, **self.window('15:45', '16:00')))
                if case == 'obsolete':
                    args['revision'] = 1
                if case == 'link':
                    args.update(self.latest, related=dict(self.first, item='mail'), revision=0)
                observed = self.run_item('stage', **args, events=events)
                self.assertNotIn('fields', observed)
                self.assertNotIn('revision', observed)
                self.assertEqual('fields' in self.reply(reply, conflicts=[]), case in ('unchanged', 'obsolete'))
                self.assertNotIn('fields', self.reply(reply, conflicts=[]))
                self.assertEqual(self.run_item('status', telegram=self.peer)['status'], 'verified')

    def test_unlisted_pending_move_blocks_single_update_only_until_reconciled(self):
        meal = dict(self.book, summary='Обед', **self.window('12:30', '13:00'))
        call = dict(self.call, **self.window('15:00', '15:25'))
        for case in ('rejected', 'verified', 'boundary', 'leaving'):
            with self.subTest(case=case):
                self.db = self.root / f'incoming-{case}.sqlite'
                args = dict(telegram=self.peer, operation='update', event=meal, ask=True, conflicts=[],
                            scheduleHint=dict(title='обед', end='13:10'), **self.window('12:30', '13:10'))
                asked = self.run_item('prepare', **args)
                self.assertEqual(self.bind(asked), {'status': 'bound'})
                reply = dict(self.peer, replyTo='20', question=asked['question'])
                ref = dict(telegram=self.peer, **self.latest)
                start = '13:10' if case == 'boundary' else '13:05'
                source = dict(call, **self.window('13:05', '13:30')) if case == 'leaving' else call
                window = self.window('15:00', '15:25') if case == 'leaving' else self.window(start, '13:30')
                move = self.run_item('prepare', **ref, operation='update', event=source, **window)
                pending = self.run_item('resolve', **ref, error='timeout')
                self.assertEqual(pending['lookup'], {'eventId': call['id']})
                first = self.reply(reply, event=meal, conflicts=[])
                self.assertEqual('fields' in first, case == 'boundary')
                self.assertEqual(self.run_item('status', **ref), pending)
                outcome = (dict(event=dict(call, **move['fields'])) if case in ('verified', 'leaving')
                           else dict(rejected=True))
                self.run_item('resolve', **ref, **outcome)
                second = self.reply(reply, event=meal, conflicts=[])
                self.assertEqual('fields' in second, case in ('rejected', 'leaving'))
                self.assertNotIn('fields', self.reply(reply, event=meal, conflicts=[]))

    def test_immediate_create_waits_for_shortening_from_either_issue_path(self):
        for staged in (False, True):
            with self.subTest(staged=staged):
                self.db = self.root / f'cut-{staged}.sqlite'
                args = dict(telegram=self.peer, operation='update', event=self.book, change='shorten', minutes=30,
                            scheduleHint=dict(title='Чтение', end='12:30'))
                if staged:
                    plan = self.run_item('stage', events=[self.book], **args)
                    move = self.run_item('advance', telegram=self.peer, related=self.first, revision=plan['revision'],
                                         scheduleHint=args['scheduleHint'], events=[self.book])
                else:
                    move = self.run_item('prepare', **args)
                self.assertEqual(move['status'], 'ready')
                pending = self.run_item('resolve', telegram=self.peer, error='timeout')
                meal = dict(self.lunch, telegram=self.peer, operation='create', summary='Обед',
                            scheduleHint=dict(title='обед', start='12:30', end='13:00'), **self.window('12:30', '13:00'))
                self.assertNotIn('fields', self.run_item('prepare', **meal))
                self.assertEqual(self.run_item('status', telegram=self.peer), pending)
                self.assertEqual(self.run_item('prepare', **meal, calendar='other')['status'], 'ready')
                later = dict(meal, **self.latest, **self.window('13:00', '13:30'),
                             scheduleHint=dict(title='обед', start='13:00', end='13:30'))
                self.assertEqual(self.run_item('prepare', **later)['status'], 'ready')
                self.run_item('resolve', telegram=self.peer, event=dict(self.book, **move['fields']))
                self.assertEqual(self.run_item('prepare', **meal)['status'], 'ready')
                self.assertNotIn('fields', self.run_item('prepare', **meal))

    def test_immediate_update_checks_both_intervals_of_an_unresolved_move(self):
        meal = dict(self.book, summary='Обед', **self.window('12:30', '13:00'))
        for case in ('incoming', 'outgoing', 'boundary', 'rejected'):
            with self.subTest(case=case):
                self.db = self.root / f'immediate-{case}.sqlite'
                source = self.window('16:00', '16:25')
                destination = self.window('13:10' if case == 'boundary' else '13:05', '13:30')
                if case == 'outgoing':
                    source, destination = destination, source
                move = self.run_item('prepare', telegram=self.peer, operation='update',
                                     event=dict(self.call, **source), **destination)
                self.assertEqual(move['status'], 'ready')
                outcome = dict(rejected=True) if case == 'rejected' else dict(error='timeout')
                pending = self.run_item('resolve', telegram=self.peer, **outcome)
                args = dict(self.lunch, telegram=self.peer, operation='update', event=meal,
                            scheduleHint=dict(title='обед', end='13:10'), **self.window('12:30', '13:10'))
                first = self.run_item('prepare', **args)
                self.assertEqual('fields' in first, case in ('boundary', 'rejected'))
                self.assertNotIn('fields', self.run_item('prepare', **args))
                self.assertEqual(self.run_item('status', telegram=self.peer), pending)

    def test_repeated_prepare_checks_the_original_question_without_resubmitting(self):
        meal = dict(self.book, summary='Обед', etag='m1', **self.window('12:30', '13:00'))
        call = dict(self.call, etag='c1')
        for operation in ('create', 'update'):
            for case in ('etag', 'cancelled', 'changed', 'removed', 'same', 'old', 'foreign', 'partial'):
                if operation == 'create' and case in ('etag', 'cancelled', 'partial'):
                    continue
                with self.subTest(operation=operation, case=case):
                    self.db = self.root / f'reprepare-{operation}-{case}.sqlite'
                    hint = dict(title='обед', end='13:10')
                    args = dict(telegram=self.peer, operation=operation, ask=True, conflicts=[call],
                                scheduleHint=hint, **self.window('12:30', '13:10'))
                    original = dict(conflicts=[call])
                    if operation == 'update':
                        args['event'] = original['event'] = meal
                    else:
                        hint['start'] = '12:30'
                        args['summary'] = 'Обед'
                    question = self.run_item('prepare', **args)
                    self.assertEqual(self.bind(question), {'status': 'bound'})
                    reply = dict(self.peer, replyTo='20', question=question['question'])
                    if case in ('etag', 'partial'):
                        args['event'] = dict(meal, etag='m2')
                        if case == 'partial':
                            del args['ask'], args['conflicts']
                    elif case == 'cancelled':
                        args['event'] = dict(meal, status='cancelled')
                    elif case != 'same':
                        args['conflicts'] = [] if case == 'removed' else [dict(call, etag='c2')]
                        if case == 'old':
                            args['revision'] = 1
                        elif case == 'foreign':
                            args['telegram'] = dict(self.peer, account='foreign')
                    repeat = self.run_item('prepare', **args)
                    self.assertNotIn('fields', repeat)
                    self.assertNotIn('question', repeat)
                    self.assertEqual('fields' in self.reply(reply, **original), case in ('same', 'old', 'foreign'))
                    self.assertNotIn('fields', self.reply(reply, **original))

    def test_prepare_cannot_preserve_a_staged_question_after_observing_drift(self):
        for case in ('cancelled', 'removed', 'same', 'old'):
            with self.subTest(case=case):
                self.db = self.root / f'prepare-staged-{case}.sqlite'
                call = dict(self.call, **self.window('12:15', '12:45'))
                self.events = [self.book, call]
                self.anchor = dict(self.first, telegram=self.peer, related=self.first)
                args = dict(telegram=self.peer, operation='update', event=self.book, change='shorten', minutes=30,
                            scheduleHint=dict(title='Чтение', end='12:30'), ask=True)
                self.anchor['scheduleHint'] = args['scheduleHint']
                plan = self.run_item('stage', **args, events=self.events)
                reply = self.plan_reply(plan)
                if case == 'cancelled':
                    args['event'] = dict(self.book, status='cancelled')
                if case == 'old':
                    args['revision'] = plan['revision'] - 1
                repeated = self.run_item('prepare', **args, conflicts=[] if case in ('removed', 'old') else [call])
                self.assertNotIn('question', repeated)
                self.assertNotIn('fields', repeated)
                self.assertEqual('fields' in self.reply(reply, 'advance', events=self.events), case in ('same', 'old'))

    def test_verified_reading_retry_rechecks_remaining_lunch_consent(self):
        for path, cases in (
                ('prepare', ('restored', 'etag', 'cancelled', 'same', 'old', 'foreign')),
                ('partial', ('etag', 'same')), ('promoted', ('etag', 'same')),
                ('stage', ('etag', 'target-only', 'list-only', 'same', 'old', 'foreign')),
                ('resolve', ('etag', 'same')), ('settle', ('etag', 'same'))):
            for case in cases:
                with self.subTest(path=path, case=case):
                    self.db = self.root / f'prerequisite-{path}-{case}.sqlite'
                    plan = self.telegram_plan(self.call, promoted=path == 'promoted')
                    reply = self.plan_reply(plan)
                    move = self.reply(reply, 'advance', events=self.events)
                    self.assertEqual(move['write'], self.first)
                    moved = self.events[0] = dict(self.book, **move['fields'], etag='v2')
                    self.reply(reply, 'settle', related=self.first, event=moved)
                    fresh = dict(self.book if case == 'restored' else moved, etag='v3')
                    if case == 'cancelled':
                        fresh = dict(moved, status='cancelled')
                    if case == 'same':
                        fresh = moved
                    args = dict(telegram=self.peer, event=fresh)
                    if case == 'old':
                        args['revision'] = plan['revision']
                    if case == 'foreign':
                        args['telegram'] = dict(self.peer, account='foreign')
                    if path in ('resolve', 'settle'):
                        if path == 'settle':
                            args['related'] = self.first
                        retry = self.run_item(path, at=104, **args)
                    else:
                        args.update(operation='update', change='shorten', minutes=30,
                                    scheduleHint=dict(title='Чтение', end='12:30'))
                        if path == 'stage':
                            args['events'] = self.events if case == 'target-only' else [fresh, self.call]
                            if case == 'list-only':
                                args['event'] = moved
                            if case == 'old':
                                args['related'] = self.first
                        elif path != 'partial':
                            args.update(ask=True, conflicts=[])
                        retry = self.run_item('stage' if path == 'stage' else 'prepare', at=104, **args)
                    self.assertNotIn('fields', retry)
                    self.assertNotIn('question', retry)
                    self.assertEqual(self.run_item('status', telegram=self.peer, at=104)['status'], 'verified')
                    result = self.reply(reply, 'advance', events=self.events, at=105)
                    if case in ('same', 'old', 'foreign'):
                        self.assertEqual(result['write'], self.latest)
                        self.assertEqual(result['status'], 'ready')
                    else:
                        self.assertNotIn('fields', result)
                        self.assertEqual(self.run_item('status', telegram=self.peer, at=105, **self.latest)['status'],
                                         'staged')
                    self.assertNotIn('fields', self.reply(reply, 'advance', events=self.events, at=105))

    def test_member_observations_before_and_after_readback_cannot_restore_revoked_consent(self):
        self.book['etag'] = 'bk-1'
        for verified in (False, True):
            for path in ('advance', 'stage', 'prepare', 'meal-conflicts'):
                for case in ('same', 'original', 'changed-first', 'changed-last', 'cancelled', 'etag'):
                    with self.subTest(verified=verified, path=path, case=case):
                        self.db = self.root / f'member-{verified}-{path}-{case}.sqlite'
                        reply = self.plan_reply(self.telegram_plan(self.call))
                        state = self.reply(reply, 'advance', events=self.events)
                        moved = dict(self.book, **state['fields'], etag='bk-2')
                        if verified:
                            state = self.reply(reply, 'settle', related=self.first, event=moved)
                        before = self.run_item('status', telegram=self.peer, at=104)
                        changed = dict(moved, **self.window('12:00', '13:24'), etag='bk-3')
                        other = {'same': moved, 'original': self.book, 'cancelled': dict(moved, status='cancelled'),
                                 'etag': dict(moved, etag='bk-3')}.get(case, changed)
                        reads = [other, moved] if case == 'changed-first' else [moved, other]
                        for observed in reads:
                            events = [observed, self.call]
                            if path == 'advance':
                                # A current non-Reply can observe but never consume the Reply's grant.
                                retry = self.finalize(state, events=events, at=104)
                            elif path == 'meal-conflicts':
                                retry = self.run_item('prepare', **self.latest, telegram=self.peer, at=104,
                                                      operation='create', summary='Обед', scheduleHint=self.hint,
                                                      ask=True, conflicts=events, **self.window('12:30', '13:10'))
                            else:
                                args = dict(telegram=self.peer, operation='update', event=observed, change='shorten',
                                            minutes=30, scheduleHint=dict(title='Чтение', end='12:30'))
                                if path == 'stage':
                                    # Either read can contradict an otherwise compatible snapshot.
                                    args['events'] = [moved, self.call] if case == 'changed-first' else events
                                    if case == 'changed-last':
                                        args['event'] = moved
                                else:
                                    args.update(ask=True, conflicts=[])
                                retry = self.run_item(path, **args, at=104)
                            self.assertNotIn('fields', retry)
                            self.assertNotIn('question', retry)
                            self.assertEqual(self.run_item('status', telegram=self.peer, at=104), before)
                        if not verified:
                            lookup = self.reply(reply, 'advance', events=[moved, self.call], at=105)
                            self.assertEqual(lookup['lookup'], before['lookup'])
                            self.reply(reply, 'settle', related=self.first, event=moved, at=106)
                        self.assertEqual(self.run_item('status', telegram=self.peer, at=107)['status'], 'verified')
                        result = self.reply(reply, 'advance', events=[moved, self.call], at=108)
                        allowed = case == 'same' or (not verified and case == 'original')
                        self.assertEqual('fields' in result, allowed)
                        self.assertEqual(self.run_item('status', **self.latest, telegram=self.peer, at=108)['status'],
                                         'unknown' if allowed else 'staged')
                        self.assertNotIn('fields', self.reply(reply, 'advance', events=[moved, self.call], at=109))

    def test_contradictory_readback_keeps_lookup_but_revokes_remaining_permission(self):
        telegram = dict(telegram=self.peer)
        for action, origin in (('resolve', {}), ('resolve', telegram), ('settle', telegram)):
            for case in ('original', 'changed', 'cancelled'):
                with self.subTest(action=action, origin=origin, case=case):
                    self.db = self.root / f'readback-{action}-{bool(origin)}-{case}.sqlite'
                    reply = self.plan_reply(self.telegram_plan(self.call))
                    move = self.reply(reply, 'advance', events=self.events)
                    moved = dict(self.book, **move['fields'], etag='bk-2')
                    observed = {'original': self.book, 'changed': dict(moved, **self.window('12:00', '13:24')),
                                'cancelled': dict(moved, status='cancelled')}[case]
                    args = {'related': self.first} if action == 'settle' else {}
                    pending = self.run_item(action, event=observed, at=104, **origin, **args)
                    self.assertEqual(pending['lookup'], {'eventId': self.book['id']})
                    self.assertNotIn('fields', pending)
                    self.reply(reply, 'settle', related=self.first, event=moved, at=105)
                    self.assertEqual(self.run_item('status', telegram=self.peer, at=106)['status'], 'verified')
                    result = self.reply(reply, 'advance', events=[moved, self.call], at=106)
                    self.assertEqual('fields' in result, case == 'original')

    def test_in_flight_create_observations_do_not_change_marker_lookup(self):
        for case in ('same', 'missing-marker', 'cancelled', 'other-id', 'missing-event'):
            with self.subTest(case=case):
                self.db = self.root / f'observed-create-{case}.sqlite'
                self.events = [self.call]
                self.anchor = dict(self.lunch, telegram=self.peer, related=self.lunch)
                first = self.run_item('stage', telegram=self.peer, operation='create', summary='Чтение',
                                      events=self.events, **self.window('12:00', '12:30'))
                plan = self.run_item('stage', **self.lunch, telegram=self.peer, operation='create', summary='Обед',
                                     related=self.first, revision=first['revision'], events=self.events,
                                     **self.window('12:30', '13:10'))
                reply = self.plan_reply(plan)
                write = self.reply(reply, 'advance', events=self.events)
                book = dict(write['fields'], id='book', etag='v1')
                observed = {'same': book, 'missing-marker': dict(book, extendedProperties={}),
                            'cancelled': dict(id='book', status='cancelled'), 'other-id': dict(book, id='other'),
                            'missing-event': None}[case]
                for event in (None, book, observed):
                    events = [event, self.call] if event else [self.call]
                    pending = self.reply(reply, 'advance', events=events)
                    self.assertEqual(pending['lookup'], book['extendedProperties']['private'])
                    self.assertNotIn('fields', pending)
                self.reply(reply, 'settle', related=self.first, event=book)
                self.assertEqual(self.run_item('status', telegram=self.peer, at=104)['status'], 'verified')
                result = self.reply(reply, 'advance', events=[book, self.call], at=104)
                self.assertEqual('fields' in result, case == 'same')

    def test_repeated_lunch_prepare_checks_internal_reading_separately_from_external_call(self):
        self.events = [self.book, self.call]
        cut = dict(self.first, telegram=self.peer, operation='update', event=self.book,
                   scheduleHint=dict(title='Чтение', end='12:30'), **self.window('12:00', '12:30'))
        meal = dict(self.lunch, telegram=self.peer, operation='create', summary='Обед',
                    scheduleHint=dict(title='обед', start='12:30', end='13:10'), **self.window('12:30', '13:10'))
        for order in ('promoted', 'meal-first', 'reading-first'):
            for case, observations, allowed in (
                    ('same', self.events, True), ('external-only', [self.call], True),
                    ('changed', [dict(self.book, etag='new'), self.call], False),
                    ('cancelled', [dict(self.book, status='cancelled'), self.call], False),
                    ('missing-call', [self.book], False)):
                with self.subTest(order=order, case=case):
                    self.db = self.root / f'meal-{order}-{case}.sqlite'
                    first, last, source, anchor = ((cut, meal, self.first, self.lunch) if order == 'reading-first'
                                                   else (meal, cut, self.lunch, self.first))
                    if order == 'promoted':
                        proposal = self.run_item('prepare', **meal, ask=True, conflicts=self.events)
                        self.assertEqual(self.bind(proposal, **self.lunch), {'status': 'bound'})
                        initial = self.run_item('inspect', telegram=self.peer, related=self.lunch)
                    else:
                        initial = self.run_item('stage', **first, events=self.events)
                    plan = self.run_item('stage', **last, related=source, events=self.events,
                                         revision=initial['revision'])
                    self.assertEqual(plan['conflicts'], [self.window('13:00', '13:10')])
                    self.anchor = dict(anchor, telegram=self.peer, related=anchor, scheduleHint=last['scheduleHint'])
                    reply = self.plan_reply(plan)
                    for conflicts in (observations, self.events):
                        retry = self.run_item('prepare', **meal, ask=True, conflicts=conflicts)
                        self.assertNotIn('fields', retry)
                        self.assertNotIn('question', retry)
                    write = self.reply(reply, 'advance', events=self.events)
                    self.assertEqual('fields' in write, allowed)
                    if allowed:
                        self.assertEqual(write['write'], self.first)
                        moved = dict(self.book, **write['fields'])
                        self.reply(reply, 'settle', related=self.first, event=moved)
                        self.assertEqual(self.reply(reply, 'advance', events=[moved, self.call])['write'], self.lunch)

    def test_reading_retry_observes_partial_conflicts_for_remaining_lunch(self):
        call = dict(self.call, etag='c1')
        shared = dict(call, **self.window('12:15', '13:05'))
        changed = dict(call, etag='c2', **self.window('12:10', '13:20'))
        new = dict(changed, id='new', **self.window('12:20', '12:50'))
        for pending in (False, True):
            for case, original, conflicts, allowed in (
                    ('moved', call, [changed], False), ('new', call, [new], False),
                    ('gone', call, [dict(changed, **self.window('12:10', '12:25'))], False),
                    ('etag', call, [dict(call, etag='c2')], False),
                    ('cancelled', call, [dict(call, status='cancelled')], False),
                    ('promoted', call, [changed], False), ('omitted', call, [], True), ('same', call, [call], True),
                    ('boundary', call, [dict(new, **self.window('12:20', '12:30'))], True),
                    ('old', call, [changed], True), ('foreign', call, [changed], True),
                    ('shared-missing', shared, [], False), ('shared-present', shared, [shared], True),
                    ('no-list', shared, None, True),
                    ('lunch-only', dict(call, **self.window('12:30', '13:05')), [], True),
                    ('reading-only', dict(call, **self.window('12:15', '12:30')), [], True)):
                with self.subTest(pending=pending, case=case):
                    self.db = self.root / f'partial-conflict-{pending}-{case}.sqlite'
                    plan = self.telegram_plan(original, promoted=case == 'promoted')
                    reply = self.plan_reply(plan)
                    move = self.reply(reply, 'advance', events=self.events)
                    moved = dict(self.book, **move['fields'], etag='r2')
                    if not pending:
                        self.reply(reply, 'settle', related=self.first, event=moved)
                    before = self.run_item('status', telegram=self.peer, at=104)
                    args = dict(telegram=self.peer, operation='update', event=self.book if pending else moved,
                                change='shorten', minutes=30, scheduleHint=dict(title='Чтение', end='12:30'))
                    if conflicts is not None:
                        args.update(ask=True, conflicts=conflicts)
                    if case == 'old':
                        args['revision'] = plan['revision']
                    if case == 'foreign':
                        args['telegram'] = dict(self.peer, account='foreign')
                    retry = self.run_item('prepare', at=104, **args)
                    self.assertNotIn('fields', retry)
                    self.assertNotIn('question', retry)
                    self.assertEqual(self.run_item('status', telegram=self.peer, at=104), before)
                    if pending:
                        lookup = self.reply(reply, 'advance', events=self.events, at=105)
                        self.assertEqual(lookup['lookup'], before['lookup'])
                        self.assertNotIn('fields', lookup)
                        self.reply(reply, 'settle', related=self.first, event=moved, at=106)
                    self.assertEqual(self.run_item('status', telegram=self.peer, at=107)['status'], 'verified')
                    result = self.reply(reply, 'advance', events=[moved, original], at=108)
                    self.assertEqual('fields' in result, allowed)
                    if allowed:
                        self.assertEqual(result['write'], self.latest)
                    else:
                        self.assertEqual(self.run_item('status', telegram=self.peer, at=109, **self.latest)['status'],
                                         'staged')
                    self.assertNotIn('fields', self.reply(reply, 'advance', events=[moved, original], at=110))

    def test_retry_distinguishes_a_pending_target_from_a_new_external_overlap(self):
        meal = dict(self.call, summary='Обед', etag='m1', **self.window('12:20', '13:00'))
        self.events = [self.book, meal]
        self.anchor = dict(self.lunch, telegram=self.peer, related=self.lunch)
        cut = dict(telegram=self.peer, operation='update', **self.window('12:00', '12:30'))
        for changed in (False, True):
            with self.subTest(changed=changed):
                self.db = self.root / f'pending-target-{changed}.sqlite'
                first = self.run_item('stage', **cut, event=self.book, events=self.events)
                plan = self.run_item('stage', **self.lunch, related=self.first, revision=first['revision'],
                                     telegram=self.peer, operation='update', event=meal, events=self.events,
                                     **self.window('12:20', '13:10'))
                reply = self.plan_reply(plan)
                write = self.reply(reply, 'advance', events=self.events)
                moved = dict(self.book, **write['fields'], etag='r2')
                self.reply(reply, 'settle', related=self.first, event=moved)
                observed = dict(meal, etag='m2') if changed else meal
                self.run_item('prepare', at=104, **cut, event=moved, ask=True, conflicts=[observed])
                self.assertEqual('fields' in self.reply(reply, 'advance', at=105, events=[moved, meal]), not changed)

    def test_verified_retry_preserves_issued_lunch_lookup_and_completed_receipts(self):
        reply = self.plan_reply(self.telegram_plan(self.call))
        move = self.reply(reply, 'advance', events=self.events)
        self.events[0] = dict(self.book, **move['fields'], etag='v2')
        self.reply(reply, 'settle', related=self.first, event=self.events[0])
        lunch = self.reply(reply, 'advance', events=self.events)
        self.assertEqual(lunch['write'], self.latest)
        pending = self.reply(reply, 'settle', related=self.latest, error='timeout')
        self.assertEqual(pending['lookup'], lunch['fields']['extendedProperties']['private'])
        changed = dict(self.book, etag='v3')
        for status in ('unknown', 'verified'):
            before = self.reply(reply, 'context')
            self.assertEqual(before['status'], status)
            for action, reads in [('prepare', dict(ask=True, conflicts=[])), ('stage', dict(events=[changed, self.call]))]:
                retry = self.run_item(action, at=103, telegram=self.peer, operation='update', event=changed,
                                      change='shorten', minutes=30, scheduleHint=dict(title='Чтение', end='12:30'), **reads)
                self.assertNotIn('fields', retry)
                self.assertEqual(self.reply(reply, 'context'), before)
            if status == 'unknown':
                meal = dict(lunch['fields'], id='meal')
                self.assertEqual(self.reply(reply, 'settle', related=self.latest, event=meal)['status'], 'verified')

    def test_conflict_drift_during_unknown_revokes_consent_but_keeps_reply_readback(self):
        call = dict(self.call, etag='v1')
        reply = self.plan_reply(self.telegram_plan(call))
        move = self.reply(reply, 'advance', events=self.events)
        changed = self.reply(reply, 'advance', events=[self.book, dict(call, etag='v2')])
        self.assertEqual(changed['write'], move['write'])
        self.assertEqual(changed['lookup'], {'eventId': self.book['id']})
        self.assertNotIn('fields', self.reply(reply, 'advance', events=self.events))
        timeout = self.reply(reply, 'settle', related=move['write'], error='timeout')
        self.assertEqual(timeout['lookup'], changed['lookup'])
        self.events[0] = dict(self.book, **move['fields'])
        checked = self.reply(reply, 'settle', related=move['write'], event=self.events[0])
        self.assertIn('Проверено — Чтение 12:00–12:30', checked['summary'])
        self.assertEqual(self.run_item('status', telegram=self.peer)['status'], 'verified')
        self.assertNotIn('fields', self.reply(reply, 'advance', events=self.events))
        self.assertNotIn('fields', self.finalize(checked, at=104))

    def test_linked_classified_create_accepts_exact_long_rendered_summary(self):
        title = 'А' * 256
        args = dict(telegram=self.peer, operation='create', events=[], override=self.work, requireLabel=True,
                    **self.window('12:00', '12:30'))
        with self.assertRaises(ValueError):
            self.run_item('stage', **args, summary=title + 'Б')
        first = self.run_item('stage', **args, summary=title)
        anchor = dict(self.lunch, telegram=self.peer)
        pair = self.run_item('stage', **anchor, related=self.first, revision=first['revision'], events=[],
                             operation='create', summary='Обед', **self.window('12:30', '13:00'))
        write = self.run_item('advance', **anchor, related=self.lunch, revision=pair['revision'], events=[])
        actual = dict(write['fields'], id='one')
        self.assertEqual(actual['summary'], '[work] ' + title)
        check = dict(anchor, related=write['write'], requireLabel=True)
        wrong = self.run_item('settle', **check, event=dict(actual, summary=actual['summary'].lower()))
        self.assertEqual(wrong['summaryStatus'], 'unknown')
        pending = self.run_item('settle', **check, event=actual, readbackToken='token')
        self.assertEqual(pending['labelStatus'], 'unknown')
        done = self.run_item('settle', **check, event=actual, readbackToken='token', verifiedLabel='work')
        self.assertEqual(done['labelStatus'], 'verified')
        next_write = self.run_item('advance', **anchor, related=self.lunch, revision=done['revision'], events=[actual])
        self.assertEqual(next_write['write'], self.lunch)

    def test_pre_group_telegram_question_and_issued_write_survive_upgrade(self):
        question = self.linked(event=self.book, change='shorten', minutes=30)
        issued = self.prepare(telegram=self.peer, request='immediate', event=self.call, minutes=60)
        # Reopen the schema used before linked texts. The pending proposal's
        # account lives only in questions, the immediate one only in its plan.
        with closing(sqlite3.connect(self.db)) as db, db:
            for table in ('calendar_group_questions', 'calendar_groups', 'calendar_links', 'calendar_intents'):
                db.execute(f'DROP TABLE {table}')
        self.assertEqual(self.reply(question, 'context')['status'], 'confirm')
        self.assertEqual(self.run_item('status', telegram=self.peer, request='immediate')['lookup'],
                         {'eventId': self.call['id']})
        actual = dict(self.call, **issued['fields'])
        self.assertEqual(self.run_item('resolve', telegram=self.peer, request='immediate', event=actual),
                         {'status': 'verified'})
        self.assertEqual(self.reply(question, event=self.book, conflicts=[])['status'], 'ready')
        current = dict(self.book, **self.window('12:00', '12:30'), etag='after')
        plan = self.run_item('stage', at=104, telegram=self.peer, **self.lunch, related=self.first, revision=0,
                             operation='create', summary='Обед', events=[current], **self.window('12:30', '13:00'))
        self.assertEqual(plan['status'], 'unknown')
        self.assertEqual(plan['write'], self.first)
        self.assertNotIn('fields', self.reply(question, at=105, event=self.book, conflicts=[]))
        checked = self.run_item('settle', at=106, telegram=self.peer, **self.lunch, related=self.first, event=current)
        self.assertEqual(checked['status'], 'staged')
        stale = self.run_item('advance', at=107, telegram=self.peer, **self.lunch, related=self.lunch,
                              revision=checked['revision'], events=[dict(current, etag='changed')])
        self.assertEqual(stale['status'], 'stale')

    def test_group_reply_expiry_preserves_uncertain_write_but_blocks_dependent(self):
        reply = self.plan_reply(self.telegram_plan(self.call))
        move = self.reply(reply, 'advance', events=self.events)
        self.events[0] = dict(self.book, **move['fields'])
        expired = self.reply(reply, 'settle', at=1000, related=self.first, event=self.events[0])
        self.assertEqual(expired['status'], 'expired')
        self.assertIn('Проверено', expired['summary'])
        self.assertNotIn('fields', self.reply(reply, 'advance', at=1000, events=self.events))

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

    def test_renamed_lunch_cannot_escape_rejected_shortening_when_staged_first(self):
        create = dict(telegram=self.peer, operation='create', summary='Обед', **self.window('12:30', '13:00'),
                      scheduleHint=dict(title='обед', start='12:30', end='13:00'))
        for action in ('prepare', 'stage'):
            with self.subTest(action=action):
                self.db = self.root / f'first-lunch-{action}.sqlite'
                lunch = self.run_item('stage', **self.lunch, events=[self.book], **create)
                cut = dict(self.first, telegram=self.peer, scheduleHint=dict(title='Чтение', end='12:30'))
                group = self.run_item('stage', **cut, related=self.lunch, revision=lunch['revision'],
                                      events=[self.book], operation='update', event=self.book,
                                      change='shorten', minutes=30)
                move = self.run_item('advance', **cut, related=self.first, revision=group['revision'],
                                     events=[self.book])
                self.assertEqual(move['write'], self.first)
                failed = self.run_item('settle', **cut, related=self.first, rejected=True)
                self.assertEqual(failed['status'], 'failed')
                renamed = dict(self.lunch, item='other')
                extra = dict(events=[self.book]) if action == 'stage' else {}
                retry = self.run_item(action, **renamed, **dict(create, summary='обед'), **extra)
                self.assertEqual(retry, {'ask': 'confirmation'})

    def test_create_replay_normalizes_titles_but_readback_requires_exact_summary(self):
        for title, renamed in [('Обед', 'обед'), ('Приём врача', '  прие\u0308м\t ВРАЧА  ')]:
            with self.subTest(title=title):
                self.db = self.root / f'{title}.sqlite'
                create = dict(telegram=self.peer, operation='create', **self.window('12:30', '13:00'))
                ready = self.run_item('prepare', **create, summary=title)
                actual = dict(ready['fields'], id='saved')
                for status, event in [('unknown', dict(actual, summary=renamed)), ('verified', actual)]:
                    checked = self.run_item('resolve', telegram=self.peer, event=event)
                    self.assertEqual(checked['status'], status)
                    with self.subTest(status=status):
                        retry = self.run_item('prepare', **create, item=status, summary=renamed)
                        self.assertEqual(retry, {'ask': 'confirmation'})
                other = self.run_item('prepare', **create, item='distinct', summary=title + ' дома')
                self.assertEqual(other['status'], 'ready')
                later = self.run_item('prepare', **dict(create, **self.window('13:00', '13:30')),
                                      item='later', summary=renamed)
                self.assertEqual(later['status'], 'ready')

    def test_refused_create_replay_uses_the_same_unicode_title_as_shorthand(self):
        self.prepare(telegram=self.peer, event=self.book, change='shorten', minutes=30)
        self.run_item('resolve', telegram=self.peer, rejected=True)
        create = dict(telegram=self.peer, operation='create', **self.window('12:30', '13:00'),
                      scheduleHint=dict(title='приём', start='12:30', end='13:00'))
        failed = self.run_item('stage', **self.lunch, related=self.first, revision=0,
                               summary='Приём', events=[self.book], **create)
        self.assertEqual(failed['status'], 'failed')
        renamed = dict(self.lunch, item='other')
        self.assertEqual(self.run_item('prepare', **renamed, summary='прие\u0308м', **create),
                         {'ask': 'confirmation'})

    def test_create_replay_handles_long_rendered_category_titles(self):
        title = 'А' * 256
        create = dict(telegram=self.peer, operation='create', **self.window('12:30', '13:00'))
        ready = self.run_item('prepare', **create, summary=title, override=self.work)
        actual = dict(ready['fields'], id='saved')
        self.assertEqual(actual['summary'], '[work] ' + title)
        self.assertEqual(self.run_item('prepare', **create, item='other', summary=title.lower(),
                                       override=self.personal), {'ask': 'confirmation'})
        changed = dict(actual, summary=actual['summary'].lower())
        self.assertEqual(self.run_item('resolve', telegram=self.peer, event=changed)['summary'], 'unknown')
        self.assertEqual(self.run_item('resolve', telegram=self.peer, event=actual)['status'], 'verified')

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
                separate = dict(self.reading, id='two', **self.window('17:00', '18:00'))
                distinct = dict(values, summary='Обед', event=separate)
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
                separate = dict(event, id='two', **self.window('17:00', '18:00'))
                for index, other in enumerate([separate, dict(event, recurringEventId='other'),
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
                    other = dict(request='4', at=103, telegram=self.peer, event=dict(self.reading, id='two'), **key)
                    self.assertEqual('fields' in self.prepare(**other), first == 'delete')
                    self.assertEqual(self.reply(a, 'resolve', rejected=True, **key)['status'], 'failed')
                    if first == 'update':
                        self.assertEqual(self.prepare(**other)['status'], 'ready')
                    if second == 'update':
                        # The distinct event targets the same destination.
                        self.assertNotIn('fields', self.reply(b, event=self.reading, conflicts=[], **key))
                        self.assertEqual(self.run_item('resolve', request='4', at=103, telegram=self.peer,
                                                       rejected=True, **key)['status'], 'failed')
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
        separate = dict(event, id='two', **self.window('17:00', '18:00'))
        for index, other in enumerate([separate, dict(event, recurringEventId='other'),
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
