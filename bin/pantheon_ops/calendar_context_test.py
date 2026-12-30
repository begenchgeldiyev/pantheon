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
