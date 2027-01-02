from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
import sqlite3
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch

if __package__:
    from . import calendar_context
else:
    import calendar_context

TTL = calendar_context.TTL


class ScheduleTest(unittest.TestCase):
    def setUp(self):
        self.db = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'calendar.sqlite'
        self.schedule = dict(
            action='schedule', request='original', summary='Созвон', timeZone='Asia/Tomsk',
            startDate='2026-12-28', through='2027-03-31',
            rules=[dict(item='mon', days=['MO'], start='11:00', end='11:30'),
                   dict(item='rest', days=['TU', 'WE', 'TH', 'FR'], start='11:15', end='11:30')],
            years={'2026': dict(source='fixture', verified=True, daysOff=['2026-12-31'], workingDays=[]),
                   '2027': dict(source='fixture', verified=True, daysOff=['2027-01-05'], workingDays=['2027-01-02'])})

    def call(self, action, at=100, **values):
        with closing(sqlite3.connect(self.db)) as db:
            item = dict(owner='123', calendar='primary', request='later', action=action)
            return calendar_context.request(db, {**item, **values}, at)

    def race(self, *calls):
        barrier = Barrier(len(calls), timeout=10)

        def worker(call):
            barrier.wait()
            return self.call(**call)

        with ThreadPoolExecutor(max_workers=len(calls)) as pool:
            return list(pool.map(worker, calls))

    def refs(self, **changes):
        preview = self.call(**{**self.schedule, **changes})['preview']
        return {r['item']: dict(item=r['item'], receiptRef=r['receiptRef']) for r in preview['rules']}

    def master(self, ref):
        ready = self.call('confirm_rule', **ref)
        self.assertEqual(ready['status'], 'ready')
        return dict(ready['fields'], id='master-' + ref['item'])

    def test_preview_requires_all_sources_and_expires_without_renewal(self):
        missing = deepcopy(self.schedule)
        missing['years']['2027']['verified'] = False
        self.assertEqual(self.call(**missing)['ask'], 'source')
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM operations').fetchone()[0], 0)
        proposal = self.call(**self.schedule)
        self.assertEqual(proposal['status'], 'confirm')
        rules = proposal['preview']['rules']
        self.assertEqual(rules[1]['skipped'], ['2026-12-31', '2027-01-05'])
        self.assertNotIn('fields', rules[1])
        self.assertNotEqual(rules[0]['receiptRef'], rules[1]['receiptRef'])
        ref = self.refs()['rest']
        self.assertEqual(self.call(**self.schedule, at=99 + TTL), proposal)
        self.assertEqual(self.call('confirm_rule', at=100 + TTL, **ref)['status'], 'expired')
        self.assertEqual(self.call(**self.schedule, at=101 + TTL)['preview']['rules'][1]['status'], 'expired')

    def test_rule_confirmation_requires_a_new_instruction(self):
        ref = self.refs()['mon']
        self.assertEqual(self.call('confirm_rule', request='original', **ref), {'ask': 'confirmation'})
        self.assertEqual(self.call('status', request='original', **ref)['status'], 'confirm')
        event = self.master(ref)
        self.assertEqual(self.call('confirm_rule', **ref)['status'], 'unknown')
        self.assertEqual(self.call('resolve', request='original', events=[event], **ref)['status'], 'verified')

    def test_membership_frozen_in_both_directions(self):
        refs = self.refs()
        a, b = self.schedule['rules']
        for rules in ([a], [a, dict(b, item='new')], [a, dict(b, end='11:45')],
                      [a, b, dict(a, item='extra', days=['SA'])]):
            with self.subTest(rules=rules):
                self.assertNotIn('preview', self.call(**dict(self.schedule, rules=rules)))
        ordinary = dict(action='prepare', operation='create', item='other', summary='Mail',
                        start='2027-01-01T10:00:00+07:00', end='2027-01-01T10:30:00+07:00')
        self.assertNotIn('fields', self.call(**ordinary, request='original'))
        self.assertEqual(self.refs(), refs)
        self.assertEqual(self.call(**ordinary)['status'], 'ready')
        self.assertNotIn('preview', self.call(**dict(self.schedule, request='later')))
        self.assertEqual(self.call('status', item='other')['status'], 'unknown')
        outcomes = self.race(dict(ordinary, request='race'), dict(self.schedule, request='race'))
        self.assertEqual(sum('ask' in result for result in outcomes), 1)
        with closing(sqlite3.connect(self.db)) as db:
            parts = {part for part, in db.execute("SELECT item FROM operations WHERE request='race'")}
        self.assertIn(parts, [{'mon', 'rest'}, {'other'}])

    def test_competing_requests_never_mix_members_or_grant_twice(self):
        other = dict(self.schedule, rules=[dict(rule, item=rule['item'] + '2') for rule in self.schedule['rules']])
        outcomes = self.race(self.schedule, other)
        self.assertEqual(sum('preview' in result for result in outcomes), 1)
        winner = self.schedule if 'preview' in outcomes[0] else other
        refs = self.refs(**winner)
        self.assertEqual(set(refs), {r['item'] for r in winner['rules']})
        ref = next(iter(refs.values()))
        calls = [dict(ref, action='confirm_rule', request=msg) for msg in ('yes', 'again')]
        outcomes = self.race(*calls)
        self.assertCountEqual([result['status'] for result in outcomes], ['ready', 'unknown'])
        ready = next(result for result in outcomes if 'fields' in result)
        lookup = self.call('status', request='after-restart', **ref)['lookup']
        self.assertEqual(lookup, ready['fields']['extendedProperties']['private'])
        self.assertNotEqual(lookup['pantheonRequest'], ref['receiptRef'])

    def test_reference_never_falls_back_to_current_or_most_recent_item(self):
        ref = self.refs()['rest']
        other = self.refs(request='competing', summary='Other')['rest']
        for change in (dict(owner='456'), dict(calendar='secondary'), dict(item='mon'),
                       dict(receiptRef='missing')):
            self.assertNotIn('fields', self.call('confirm_rule', **{**ref, **change}))
        for action in ('confirm', 'followup', 'confirm_rule', 'prepare'):
            self.assertNotIn('fields', self.call(action, request='original', item='rest'))
        self.assertEqual(self.call('context'), {'ask': 'target'})
        self.assertEqual(self.master(ref)['summary'], 'Созвон')
        self.assertEqual(self.call('confirm_rule', request='new', **ref)['status'], 'unknown')
        self.assertEqual(self.call('status', **other)['status'], 'confirm')
        self.assertEqual(self.master(other)['summary'], 'Other')

    def test_partial_replay_and_authoritative_master_readback(self):
        refs = self.refs()
        ref, other = refs['rest'], refs['mon']
        event = self.master(ref)
        for evidence in (dict(event=event), dict(events=[]), dict(events=[event, event]),
                         dict(events=[event], rejected=True), dict(events=[event], error='timeout'),
                         dict(events=[event], event=event), dict(rejected=True, error='timeout'),
                         dict(events=[dict(event, failed=True)]), dict(events=[dict(event, rejected=True)]),
                         dict(events=[dict(event, calendarId='other')]),
                         dict(events=[dict(event, recurrence=event['recurrence'][:1])]),
                         dict(events=[dict(event, recurringEventId='another')])):
            with self.subTest(evidence=evidence):
                self.assertEqual(self.call('resolve', **ref, **evidence)['status'], 'unknown')
        result = self.call('resolve', **ref, events=[event], request='readback')
        self.assertEqual(result['eventId'], event['id'])
        self.assertEqual(result['status'], 'verified')
        self.assertEqual(self.call('resolve', **ref, rejected=True), result)
        self.assertEqual(self.call('followup', request='original', item='rest', change='after', minutes=15),
                         {'ask': 'target'})
        replay = self.call(**self.schedule)['preview']['rules']
        self.assertEqual([r['status'] for r in replay], ['confirm', 'verified'])
        self.assertEqual(self.refs(), refs)
        self.assertNotIn('fields', self.call('confirm_rule', **ref))
        other_event = self.master(other)
        collision = dict(other_event, id=event['id'])
        self.assertEqual(self.call('resolve', **other, events=[collision])['status'], 'unknown')
        self.assertEqual(self.call('resolve', **other, rejected=True)['status'], 'failed')
        self.assertEqual(self.call('resolve', **other, events=[other_event])['status'], 'failed')
        self.assertEqual(self.call('status', **ref), result)

    @staticmethod
    def instance(day='12'):
        start = dict(dateTime=f'2027-01-{day}T11:15:00+07:00', timeZone='Asia/Tomsk')
        end = dict(dateTime=f'2027-01-{day}T11:30:00+07:00', timeZone='Asia/Tomsk')
        return dict(id='jan' + day, recurringEventId='master-rest', originalStartTime=start, start=start, end=end)

    def deletion(self, ref):
        return dict(action='prepare_occurrence', operation='delete', scope='occurrence',
                    request='cancel', item='tuesday', seriesRef=ref['receiptRef'], weekday='TU',
                    asOf='2026-12-30T10:00:00+07:00', event=self.instance())

    def test_only_next_eligible_instance_of_verified_parent(self):
        refs = self.refs()
        cancel = self.deletion(refs['rest'])
        for ref in refs.values():
            event = self.master(ref)
            self.assertNotIn('fields', self.call(**cancel))
            self.call('resolve', **ref, events=[event])
        instance = self.instance()
        for change in (dict(scope='series'), dict(operation='update'), dict(seriesRef=refs['mon']['receiptRef']),
                       dict(calendar='other'), dict(owner='other'), dict(event=event),
                       dict(event=self.instance('05')), dict(event=self.instance('19')),
                       dict(event=dict(instance, id='master-rest')), dict(event=dict(instance, id='master-mon')),
                       dict(event=dict(instance, recurringEventId='master-mon')),
                       dict(event=dict(instance, originalStartTime=self.instance('05')['start'])),
                       dict(event=dict(instance, start=self.instance('19')['start'])),
                       dict(event=dict(instance, failed=True)), dict(event=dict(instance, rejected=True)),
                       dict(event=dict(instance, status='cancelled')), dict(event=dict(instance, recurrence=[])),
                       dict(action='prepare'), dict(asOf='2027-01-12T11:15:00+07:00')):
            with self.subTest(change=change):
                self.assertNotIn('fields', self.call(**{**cancel, **change}))
        self.assertNotIn('fields', self.call('prepare', operation='delete', item='ordinary',
                                             event=instance, scope='occurrence'))
        self.assertEqual(self.call(**cancel)['fields'], {'eventId': 'jan12'})

    def test_lost_delete_requires_cancelled_instance_and_preserves_neighbors(self):
        refs = self.refs()
        for ref in refs.values():
            self.call('resolve', **ref, events=[self.master(ref)])
        before = self.call(**self.schedule)
        cancel = self.deletion(refs['rest'])
        outcomes = self.race(cancel, cancel)
        self.assertCountEqual([r['status'] for r in outcomes], ['ready', 'unknown'])
        ref = dict(item='tuesday', receiptRef=outcomes[0]['receiptRef'])
        self.assertNotEqual(ref['receiptRef'], cancel['seriesRef'])
        self.assertNotIn('fields', self.call(**dict(cancel, request='retry')))
        tombstone = dict(self.instance(), status='cancelled')
        for evidence in (dict(error='timeout'), dict(event=tombstone), dict(events=[self.instance()]),
                         dict(events=[tombstone, tombstone]), dict(events=[tombstone], rejected=True),
                         dict(events=[dict(tombstone, id='jan19')]),
                         dict(events=[dict(tombstone, recurringEventId='master-mon')]),
                         dict(events=[dict(tombstone, originalStartTime=self.instance('19')['start'])])):
            with self.subTest(evidence=evidence):
                self.assertEqual(self.call('resolve', **ref, **evidence)['status'], 'unknown')
        self.assertEqual(self.call('status', **ref, at=5000)['lookup'], {'eventId': 'jan12'})
        del tombstone['start'], tombstone['end']
        for flag in ('failed', 'rejected'):
            with self.subTest(flag=flag):
                bad = dict(tombstone, **{flag: True})
                self.assertEqual(self.call('resolve', **ref, events=[bad])['status'], 'unknown')
        self.assertEqual(self.call('resolve', **ref, at=5001, events=[tombstone])['status'], 'verified')
        self.assertEqual(self.call('resolve', **ref, at=5002, rejected=True)['status'], 'verified')
        self.assertNotIn('fields', self.call(**dict(cancel, event=self.instance('19')), at=5003))
        self.assertEqual(self.call(**self.schedule, at=5004), before)

    def test_only_a_new_instruction_can_retry_a_rejected_cancellation(self):
        ref = self.refs()['rest']
        self.call('resolve', events=[self.master(ref)], **ref)
        cancel = self.deletion(ref)
        first = self.call(**cancel)
        key = dict(item=cancel['item'], receiptRef=first['receiptRef'])
        retry = dict(cancel, request='retry')
        self.assertNotIn('fields', self.call(**retry))
        failed = self.call('resolve', rejected=True, **key)
        self.assertEqual(failed['status'], 'failed')
        self.assertEqual(self.call(**cancel), failed)
        self.assertNotIn('fields', self.call(**dict(cancel, item='renamed')))
        second = self.call(**retry)
        self.assertEqual(second['status'], 'ready')
        self.assertNotEqual(second['receiptRef'], first['receiptRef'])
        self.assertEqual(self.call(**cancel), failed)
        tombstone = dict(self.instance(), status='cancelled')
        result = self.call('resolve', item=retry['item'], receiptRef=second['receiptRef'], events=[tombstone])
        self.assertEqual(result['status'], 'verified')
        self.assertNotIn('fields', self.call(**dict(cancel, request='again')))

    def test_numeric_local_ids_require_a_later_confirmation_and_cancellation(self):
        self.assertEqual(self.call(**dict(self.schedule, request='0101')), {'ask': 'schedule'})
        ref = self.refs(request='101')['rest']
        for msg in ('100', '101', '0101', '0103'):
            self.assertEqual(self.call('confirm_rule', request=msg, **ref), {'ask': 'confirmation'})
        ready = self.call('confirm_rule', request='103', **ref)
        master = dict(ready['fields'], id='master-rest')
        self.assertEqual(self.call('resolve', events=[master], **ref)['status'], 'verified')
        for msg in ('100', '101', '102', '103', '0104'):
            self.assertNotIn('fields', self.call(**dict(self.deletion(ref), request=msg)))
        self.assertEqual(self.call(**dict(self.deletion(ref), request='104'))['status'], 'ready')

    def test_one_delete_per_instruction_even_across_start_and_renamed_item(self):
        ref = self.refs()['rest']
        self.call('resolve', events=[self.master(ref)], **ref)
        early = dict(self.deletion(ref), asOf='2027-01-12T11:14:59+07:00')
        late = dict(early, asOf='2027-01-12T11:15:00+07:00', item='renamed', event=self.instance('19'))
        outcomes = self.race(early, late)
        self.assertEqual(sum('fields' in answer for answer in outcomes), 1)
        for replay in (early, late, dict(early, item='another'), dict(late, item='another')):
            self.assertNotIn('fields', self.call(**replay, at=5000))

    peer = dict(account='main', chat='123')
    other = dict(account='another', chat='123')

    def telegram_schedule(self, request='101', conflicts=None, **changes):
        return dict(self.schedule, request=request, telegram=self.peer,
                    conflicts=[] if conflicts is None else conflicts) | changes

    def linked(self, request='101', question_id='102', conflicts=None, **changes):
        payload = self.telegram_schedule(request, conflicts, **changes)
        proposal = self.call(**payload)
        question = proposal['question']
        self.assertEqual(self.call('bind_schedule', request=request, telegram=payload['telegram'],
                                   calendar=payload.get('calendar', 'primary'),
                                   question=question, questionId=question_id), {'status': 'bound'})
        refs = {r['item']: dict(item=r['item'], receiptRef=r['receiptRef']) for r in proposal['preview']['rules']}
        return dict(payload['telegram'], replyTo=question_id, question=question), refs

    def test_cli_confirmation_expires_while_waiting_for_write_lock(self):
        reply, refs = self.linked()
        confirm = dict(owner='123', calendar='primary', action='confirm_rule', request='103',
                       telegram=reply, conflicts=[], **refs['rest'])
        with closing(sqlite3.connect(self.db)) as db:
            # Simulate crossing the deadline during BEGIN IMMEDIATE without sleeping.
            def clock():
                return 100 + TTL + (1 if db.in_transaction else -2)

            with (patch.object(calendar_context, 'open_database', return_value=db),
                  patch('time.time', clock), patch('os.umask'),
                  patch('sys.argv', ['pantheon-calendar', '--state-dir', str(self.db.parent)]),
                  patch('sys.stdin', StringIO(json.dumps(confirm))),
                  patch('sys.stdout', new_callable=StringIO) as out):
                calendar_context.main()
            result = json.loads(out.getvalue())
        self.assertEqual(result['status'], 'expired')
        self.assertNotIn('fields', result)

    def test_one_telegram_schedule_per_instruction_across_calendars(self):
        calls = [self.telegram_schedule(calendar=name) for name in ('primary', 'personal')]
        outcomes = self.race(*calls)
        self.assertEqual(sum('question' in result for result in outcomes), 1)
        for call, answer in zip(calls, outcomes):
            if 'question' in answer:
                replay = self.call(**call)
                self.assertEqual(replay['preview'], answer['preview'])
                self.assertNotIn('question', replay)
            else:
                self.assertEqual(answer, {'ask': 'schedule'})
                renamed = [dict(rule, item=rule['item'] + '2') for rule in call['rules']]
                self.assertEqual(self.call(**dict(call, rules=renamed, summary='Other'), at=100 + TTL), answer)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM operations').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT count(*) FROM questions').fetchone()[0], 1)

        self.assertIn('question', self.call(**self.telegram_schedule(calendar='other', telegram=self.other)))
        self.assertIn('question', self.call(**self.telegram_schedule(
            calendar='other', owner='456', telegram=dict(self.peer, chat='456'))))
        for calendar in ('local', 'another'):
            self.assertIn('preview', self.call(**dict(self.schedule, request='101', calendar=calendar)))

    def test_one_telegram_delete_per_instruction_across_calendars(self):
        def cancellation(calendar, peer, number):
            reply, refs = self.linked(str(number), str(number + 1), calendar=calendar, telegram=peer)
            ref = refs['rest']
            ready = self.call('confirm_rule', calendar=calendar, request=str(number + 2),
                              telegram=reply, conflicts=[], **ref)
            master = dict(ready['fields'], id='master-rest', calendarId=calendar)
            self.assertEqual(self.call('resolve', calendar=calendar, telegram=peer,
                                       events=[master], **ref)['status'], 'verified')
            return dict(self.deletion(ref), request='31', calendar=calendar, telegram=peer,
                        asOf='2027-01-12T11:14:59+07:00')

        early = cancellation('primary', self.peer, 10)
        late = dict(cancellation('personal', self.peer, 20), item='renamed',
                    asOf='2027-01-12T11:15:00+07:00', event=self.instance('19'))
        outcomes = self.race(early, late)
        self.assertEqual(sum('fields' in answer for answer in outcomes), 1)
        for call, answer in zip((early, late), outcomes):
            replay = self.call(**call, at=5000)
            if 'fields' in answer:
                self.assertEqual(replay, dict(status='unknown', receiptRef=answer['receiptRef'],
                                              lookup=answer['fields']))
            else:
                self.assertEqual(replay, {'ask': 'target'})
                self.assertEqual(self.call(**dict(call, request='32'))['status'], 'ready')
        self.assertEqual(self.call(**cancellation('other', self.other, 10))['status'], 'ready')
        local = self.refs(calendar='local')['rest']
        grant = self.call('confirm_rule', calendar='local', **local)
        self.call('resolve', calendar='local', events=[dict(grant['fields'], id='master-rest')], **local)
        self.assertEqual(self.call(**dict(self.deletion(local), request='31', calendar='local'))['status'], 'ready')

    def test_numeric_alias_cannot_cancel_another_tuesday_after_rollover(self):
        reply, refs = self.linked('10', '11')
        ref = refs['rest']
        grant = self.call('confirm_rule', request='12', telegram=reply, conflicts=[], **ref)
        master = dict(grant['fields'], id='master-rest')
        self.assertEqual(self.call('resolve', telegram=self.peer, events=[master], **ref)['status'], 'verified')
        early = dict(self.deletion(ref), telegram=self.peer, request='31', asOf='2027-01-12T11:14:59+07:00')
        self.assertEqual(self.call(**early)['fields'], {'eventId': 'jan12'})
        late = dict(early, asOf='2027-01-12T11:15:00+07:00', item='renamed', event=self.instance('19'))
        for request in ('31', '031'):
            self.assertEqual(self.call(**dict(late, request=request)), {'ask': 'target'})
        self.assertEqual(self.call(**dict(late, request='32'))['fields'], {'eventId': 'jan19'})

    def test_weekday_cancellation_reserves_one_telegram_instruction_across_both_paths(self):
        reply, refs = self.linked()
        ref = refs['rest']
        grant = self.call('confirm_rule', request='103', telegram=reply, conflicts=[], **ref)
        master = dict(grant['fields'], id='master-rest')
        self.assertEqual(self.call('resolve', telegram=self.peer, events=[master], **ref)['status'], 'verified')
        event = dict(id='standalone', summary='Врач', start=self.instance()['start'], end=self.instance()['end'])
        ordinary = dict(action='prepare', request='104', item='visit', calendar='other', telegram=self.peer,
                        operation='delete', event=event, weekdayCancellation=True, ask=True, conflicts=[])
        cancel = dict(self.deletion(ref), request='104', telegram=self.peer)
        self.assertIn('question', self.call(**ordinary))
        self.assertNotIn('question', self.call(**ordinary))
        self.assertNotIn('question', self.call(**dict(ordinary, item='renamed', calendar='third')))
        self.assertNotIn('fields', self.call(**cancel))
        self.assertEqual(self.call(**dict(cancel, request='105'))['status'], 'ready')
        self.assertNotIn('question', self.call(**dict(ordinary, request='105')))
        self.assertIn('question', self.call(**dict(ordinary, request='105', telegram=self.other)))

    def test_telegram_proposal_requires_canonical_message_ids(self):
        for request in ('0101', '0', 'local'):
            with self.subTest(request=request):
                self.assertEqual(self.call(**self.telegram_schedule(request)), {'ask': 'schedule'})
        proposal = self.call(**self.telegram_schedule())
        self.assertNotIn('question', self.call(**self.telegram_schedule('0101', calendar='personal')))
        self.assertIn('question', proposal)

    def test_question_shows_full_schedule_only_once_and_needs_exact_binding(self):
        conflict = dict(id='one', summary='Врач', start='2027-01-12T11:05:00+07:00',
                        end='2027-01-12T11:20:00+07:00', etag='v1')
        payload = self.telegram_schedule(conflicts=[conflict])
        missing = dict(payload)
        del missing['conflicts'], missing['years']
        self.assertEqual(self.call(**missing), {'ask': 'source', 'years': [2026, 2027]})
        self.assertEqual(self.call(**dict(missing, years=payload['years'])), {'ask': 'confirmation'})
        outcomes = self.race(payload, payload)
        self.assertEqual(sum('question' in result for result in outcomes), 1)
        proposal = next(answer for answer in outcomes if 'question' in answer)
        question = proposal['question']
        for part in ('Созвон', 'пн', 'вт, ср, чт, пт', '11:00', '11:15', '11:30', 'Asia/Tomsk',
                     '2026-12-28', '2027-03-29', '2026-12-29', '2027-03-31', '2026-12-31',
                     '2027-01-05', 'fixture', 'Врач', '11:05', '11:20'):
            self.assertIn(part, question)
        rule = proposal['preview']['rules'][1]
        ref = dict(item=rule['item'], receiptRef=rule['receiptRef'])
        self.assertNotIn('question', self.call(**payload))
        self.assertNotIn('preview', self.call(**dict(payload, telegram=self.other)))
        self.assertNotIn('preview', self.call(**dict(payload, photoReceipt=True)))
        bind = dict(action='bind_schedule', request='101', telegram=self.peer, question=question, questionId='102')
        reply = dict(self.peer, replyTo='102', question=question)
        confirm = dict(action='confirm_rule', request='103', telegram=reply, conflicts=[conflict], **ref)
        self.assertNotIn('fields', self.call(**confirm))
        for change in (dict(question='подмена'), dict(telegram=self.other), dict(questionId='100'),
                       dict(questionId='0102'), dict(request='0101'),
                       dict(calendar='other'), dict(at=100 + TTL)):
            self.assertNotEqual(self.call(**{**bind, **change}), {'status': 'bound'})
        self.assertEqual(self.call(**bind), {'status': 'bound'})
        self.assertNotEqual(self.call(**bind), {'status': 'bound'})
        self.assertEqual(self.call('context', telegram=reply, request='103'),
                         dict(status='confirm', request='101', preview=proposal['preview']))
        for change in (dict(request='100'), dict(request='101'), dict(request='102'), dict(request='local'),
                       dict(request='0103'), dict(telegram=dict(reply, replyTo='0102')),
                       dict(telegram=self.peer), dict(telegram=dict(reply, account='another')),
                       dict(telegram=dict(reply, question='подмена')), dict(telegram=dict(reply, replyTo='103')),
                       dict(telegram=dict(reply, chat='456')), dict(calendar='other'),
                       dict(action='confirm'), dict(action='prepare'), dict(item='mon')):
            self.assertNotIn('fields', self.call(**{**confirm, **change}))
        self.assertNotIn('fields', self.call('confirm_rule', request='103', **ref))
        self.assertNotIn('fields', self.call('confirm', telegram=reply, request='103', conflicts=[conflict]))
        outcomes = self.race(confirm, confirm)
        self.assertCountEqual([result['status'] for result in outcomes], ['ready', 'unknown'])
        master = dict(next(r['fields'] for r in outcomes if 'fields' in r), id='master-rest')
        for result in outcomes:
            self.assertEqual(result['request'], '101')
        for origin in (dict(telegram=self.other), dict(telegram=dict(reply, replyTo='999')),
                       dict(photoReceipt=True), {}):
            self.assertNotIn('lookup', self.call('status', **ref, **origin))
            self.assertNotEqual(self.call('resolve', events=[master], **ref, **origin).get('status'), 'verified')
        self.assertEqual(self.call('resolve', telegram=reply, request='103', error='timeout', **ref)['status'],
                         'unknown')
        self.assertEqual(self.call('resolve', telegram=self.peer, request='104', events=[master], **ref)['status'],
                         'verified')
        cancel = dict(self.deletion(ref), request='105', telegram=self.peer)
        for change in (dict(telegram=reply), dict(telegram=self.other), dict(request='103'),
                       dict(event=dict(self.instance(), extendedProperties={'private': {'pantheonRequest': 'wrong'}}))):
            self.assertNotIn('fields', self.call(**{**cancel, **change}))
        delete = self.call(**cancel)
        self.assertEqual(delete['fields'], {'eventId': 'jan12'})
        tombstone = dict(self.instance(), status='cancelled')
        delete_ref = dict(item=cancel['item'], receiptRef=delete['receiptRef'])
        wrong = dict(tombstone, extendedProperties={'private': {'pantheonRequest': 'wrong'}})
        self.assertEqual(self.call('resolve', telegram=self.peer, events=[wrong], **delete_ref)['status'], 'unknown')
        self.assertEqual(self.call('resolve', telegram=self.peer, events=[tombstone], **delete_ref)['status'], 'verified')

    def test_changed_conflicts_stale_all_pending_rules_and_foreign_reply_cannot_select(self):
        reply, refs = self.linked()
        other, competing = self.linked('103', '104', summary='Other')
        confirm = dict(action='confirm_rule', request='105', telegram=reply, conflicts=[], **refs['rest'])
        self.assertNotIn('fields', self.call(**dict(confirm, telegram=other)))
        self.assertNotIn('fields', self.call(**{**confirm, **competing['rest']}))
        conflict = dict(id='one', summary='Врач', start='2027-01-12T11:05:00+07:00',
                        end='2027-01-12T11:20:00+07:00')
        self.assertEqual(self.call(**dict(confirm, conflicts=[conflict])), {'ask': 'confirmation'})
        for ref in refs.values():
            self.assertNotIn('fields', self.call(**{**confirm, **ref}))
        self.assertEqual(self.call(**{**confirm, **competing['rest'], 'telegram': other}, at=100 + TTL)['status'],
                         'expired')

    def test_ordinary_operations_share_question_ids_but_never_consume_managed_receipts(self):
        reply, refs = self.linked()
        ordinary = dict(action='prepare', request='111', item='rest', operation='update', telegram=self.peer,
                        event=dict(self.instance(), id='independent', recurringEventId='other', summary='Звонок'),
                        change='move', minutes=30, scope='occurrence', ask=True, conflicts=[])
        self.assertNotIn('fields', self.call(**dict(ordinary, request='101', ask=False)))
        proposal = self.call(**ordinary)
        bind = dict(action='bind', request='111', item='rest', telegram=self.peer, revision=0,
                    question=proposal['question'], questionId='102')
        self.assertNotEqual(self.call(**bind), {'status': 'bound'})
        self.assertEqual(self.call(**dict(bind, questionId='112')), {'status': 'bound'})
        ordinary_reply = dict(self.peer, replyTo='112', question=proposal['question'])
        self.assertNotIn('fields', self.call('confirm_rule', telegram=ordinary_reply, request='113',
                                             conflicts=[], **refs['rest']))
        self.assertEqual(self.call('context', telegram=self.peer)['request'], '111')
        grant = self.call('confirm_rule', telegram=reply, request='103', conflicts=[], **refs['rest'])
        marker = grant['fields']['extendedProperties']
        event = dict(self.instance(), extendedProperties=marker)
        for change in (dict(telegram=self.peer), dict(photoReceipt=True), {}):
            self.assertNotIn('fields', self.call('prepare', request='120', item='other', operation='delete',
                                                 event=event, scope='occurrence', **change))
        master = dict(grant['fields'], id='master-rest')
        self.assertEqual(self.call('resolve', **refs['rest'], telegram=reply, request='103',
                                   events=[dict(master, summary='changed')])['status'], 'unknown')
        self.assertNotIn('fields', self.call('prepare', item='other', operation='delete',
                                             event=self.instance(), scope='occurrence'))
        self.assertEqual(self.call('resolve', **refs['rest'], telegram=reply, request='103',
                                   events=[master])['status'], 'verified')
        self.assertNotIn('fields', self.call('prepare', request='101', item='new', operation='create',
                                             dependsOn='rest', telegram=self.peer))
        move = self.call('confirm', request='113', telegram=ordinary_reply, event=ordinary['event'], conflicts=[])
        moved = {**ordinary['event'], **move['fields']}
        self.assertEqual(self.call('resolve', request='113', telegram=ordinary_reply, event=moved)['status'], 'verified')
        create = dict(action='prepare', operation='create', item='mail', request='111', telegram=self.peer,
                      summary='Mail', start=ordinary['event']['start'], end=ordinary['event']['end'], dependsOn='rest')
        self.assertEqual(self.call(**create)['status'], 'ready')
        self.assertNotIn('fields', self.call(**dict(create, item='renamed')))

    def test_unresolved_rule_is_not_granted_again_under_a_different_proposal(self):
        ref = self.refs()['rest']
        competing = self.refs(request='competing')['rest']
        outcomes = self.race(dict(action='confirm_rule', **ref), dict(action='confirm_rule', **competing))
        self.assertEqual(sum('fields' in answer for answer in outcomes), 1)
        self.assertEqual(sum('lookup' in self.call('status', **candidate) for candidate in (ref, competing)), 1)

    def test_timeout_blocks_reordered_weekdays_but_not_a_distinct_rule(self):
        reply, refs = self.linked()
        ref = refs['rest']
        grant = self.call('confirm_rule', request='103', telegram=reply, conflicts=[], **ref)
        unknown = self.call('resolve', telegram=self.peer, error='timeout', **ref)
        self.assertEqual(unknown['lookup'], grant['fields']['extendedProperties']['private'])
        rule = self.schedule['rules'][1]

        def confirm(number, days, **changes):
            reply, refs = self.linked(str(number), str(number + 1), rules=[dict(rule, days=days)], **changes)
            return self.call('confirm_rule', request=str(number + 2), telegram=reply,
                             conflicts=[], **refs['rest'])

        self.assertEqual(confirm(110, ['FR', 'TH', 'WE', 'TU']), {'ask': 'confirmation'})
        self.assertEqual(confirm(120, ['TH', 'WE', 'TU'])['status'], 'ready')
        years = deepcopy(self.schedule['years'])
        years['2027']['daysOff'].append('2027-01-19')
        self.assertEqual(confirm(130, rule['days'], years=years)['status'], 'ready')
        self.assertEqual(self.call('status', telegram=self.peer, **ref), unknown)

    def test_prior_ordinary_confirmation_rechecks_managed_identity_under_lock(self):
        pending = dict(action='prepare', request='before', item='move', operation='delete',
                       event=self.instance(), scope='occurrence', ask=True)
        self.assertEqual(self.call(**pending)['status'], 'confirm')
        ref = self.refs()['rest']
        self.assertEqual(self.call('resolve', events=[self.master(ref)], **ref)['status'], 'verified')
        self.assertNotIn('fields', self.call('confirm', request='before', item='move'))
        self.assertEqual(self.call(**self.deletion(ref), at=99 + TTL), {'status': 'unknown'})

    def test_new_instruction_can_cancel_after_an_ungranted_ordinary_question_lapses(self):
        for state in ('stale', 'cancelled', 'expired'):
            with self.subTest(state=state):
                self.db = self.db.with_name(state + '.sqlite')
                reply, refs = self.linked()
                ref = refs['rest']
                ready = self.call('confirm_rule', request='103', telegram=reply, conflicts=[], **ref)
                master = dict(ready['fields'], id='master-rest')
                event = dict(self.instance(), summary='Созвон')
                key = dict(request='104', item='ordinary', telegram=self.peer)
                proposal = self.call('prepare', **key, operation='delete', scope='occurrence',
                                     event=event, ask=True, conflicts=[])
                question = proposal['question']
                self.assertEqual(self.call('bind', **key, revision=0, question=question, questionId='105'),
                                 {'status': 'bound'})
                answer = dict(request='106', telegram=dict(self.peer, replyTo='105', question=question))
                if state == 'stale':
                    conflict = dict(id='other', summary='Врач', start=event['start'], end=event['end'])
                    self.assertEqual(self.call('confirm', **answer, event=event, conflicts=[conflict]),
                                     {'ask': 'confirmation'})
                elif state == 'cancelled':
                    self.assertEqual(self.call('cancel', **answer)['status'], state)
                at = 100 + TTL if state == 'expired' else 100
                self.assertEqual(self.call('status', **key, at=at)['status'], state)
                self.assertEqual(self.call('resolve', telegram=self.peer, events=[master], **ref, at=at)['status'],
                                 'verified')
                cancel = dict(self.deletion(ref), telegram=self.peer, request='107')
                self.assertEqual(self.call(**dict(cancel, request='104'), at=at), {'ask': 'target'})
                grant = self.call(**cancel, at=at)
                self.assertEqual(grant['status'], 'ready')
                self.assertEqual(grant['fields'], {'eventId': 'jan12'})
                self.assertEqual(self.call(**cancel, at=at)['status'], 'unknown')

    def test_granted_ordinary_delete_reconciles_before_or_after_parent_verification(self):
        for calendar in ('before', 'after'):
            with self.subTest(calendar=calendar):
                ref = self.refs(calendar=calendar)['rest']
                master = dict(self.call('confirm_rule', calendar=calendar, **ref)['fields'], id='master-rest')
                key = dict(calendar=calendar, request='ordinary', item='delete')
                delete = dict(operation='delete', event=self.instance(), scope='occurrence')
                self.assertEqual(self.call('prepare', **key, **delete)['status'], 'ready')
                verify = dict(action='resolve', calendar=calendar, events=[master], **ref)
                cancel = dict(self.deletion(ref), calendar=calendar)
                if calendar == 'after':
                    self.assertEqual(self.call(**verify)['status'], 'verified')
                    self.assertEqual(self.call(**cancel, at=100 + TTL), {'status': 'unknown'})
                tombstone = dict(self.instance(), status='cancelled')
                del tombstone['start'], tombstone['end']
                changes = [dict(id='jan19'), dict(recurringEventId='master-mon'),
                           dict(originalStartTime=self.instance('19')['start'])]
                if calendar == 'after':
                    changes.extend([dict(calendarId='other'), dict(failed=True),
                                    dict(extendedProperties={'private': {'pantheonRequest': 'wrong'}})])
                for change in changes:
                    wrong = dict(tombstone, **change)
                    self.assertEqual(self.call('resolve', **key, event=wrong)['status'], 'unknown')
                self.assertEqual(self.call('resolve', **key, event=tombstone)['status'], 'verified')
                if calendar == 'before':
                    self.assertEqual(self.call(**verify)['status'], 'verified')
                self.assertEqual(self.call(**cancel, at=100 + TTL), {'status': 'unknown'})
                self.assertNotIn('fields', self.call('prepare', **dict(key, request='new'), **delete))
                self.assertNotIn('fields', self.call('prepare', **key, **delete))

    def test_legacy_local_receipts_survive_adding_telegram_questions(self):
        ref = self.refs()['rest']
        master = self.master(ref)
        # Reproduce the original operations-only schema and unknown local plan.
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE operations SET plan=json_remove(plan,'$.telegramAccount','$.confirmedBy')")
            for table in ('questions', 'event_categories', 'project_rules'):
                db.execute(f'DROP TABLE {table}')
        self.linked(summary='Другой созвон')
        self.assertNotIn('lookup', self.call('status', telegram=self.peer, **ref))
        self.assertEqual(self.call('status', **ref)['lookup'], master['extendedProperties']['private'])
        self.assertEqual(self.call('resolve', events=[master], **ref)['status'], 'verified')
        self.assertEqual(self.call(**self.deletion(ref))['fields'], {'eventId': 'jan12'})
