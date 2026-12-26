from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

import hestia_state as state


EXAMPLES = Path(__file__).resolve().parents[2] / 'tests/fixtures/hestia/contracts.json'


class StateTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.examples = json.loads(EXAMPLES.read_text())
        self.cmd = self.examples['turn']

    def connect(self):
        return self.enterContext(closing(state.open_store(self.root)))

    def test_replay_fence(self):
        first, second = self.connect(), self.connect()
        retry = dict(self.cmd, source=dict(self.cmd['source'], update='701'))
        self.assertEqual([state.claim(first, self.cmd), state.claim(second, retry)], ['claimed', 'pending'])
        self.assertFalse(first.in_transaction)
        with self.assertRaises(ValueError):
            state.submit(second, self.cmd)
        with self.assertRaises(ValueError):
            state.submit(second, retry)
        state.submit(first, self.cmd)
        self.assertFalse(first.in_transaction)
        first.close()
        reopened = self.connect()
        self.assertEqual(state.claim(reopened, retry), 'unknown')
        self.assertEqual(state.receipt(reopened, retry), self.examples['uncertain'])
        with self.assertRaises(ValueError):
            state.submit(reopened, retry)
        state.settle(reopened, retry, self.examples['created'])
        self.assertEqual(state.claim(second, self.cmd), 'ok')
        self.assertEqual(state.receipt(second, self.cmd), self.examples['created'])
        with self.assertRaises(ValueError):
            state.settle(second, self.cmd, {'status':'failed', 'data':{}})

    def test_incomplete_claim_does_not_authorize_another_worker(self):
        first = self.connect()
        self.assertEqual(state.claim(first, self.cmd), 'claimed')
        first.close()
        second = self.connect()
        self.assertEqual(state.claim(second, self.cmd), 'pending')
        with self.assertRaises(ValueError):
            state.settle(second, self.cmd, self.examples['created'])

    def test_two_workers_can_only_submit_once(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        ready = Barrier(2, timeout=5)

        def worker():
            with closing(state.open_store(self.root)) as db:
                ready.wait()
                status = state.claim(db, self.cmd)
                if status == 'claimed':
                    state.submit(db, self.cmd)
                return status

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(worker) for _ in range(2)]
            statuses = [future.result() for future in results]
        self.assertEqual(statuses.count('claimed'), 1)
        self.assertTrue({'unknown', 'pending'}.intersection(statuses))
        self.assertEqual(state.claim(self.connect(), self.cmd), 'unknown')

    def test_same_item_cannot_change_payload_revision_or_epoch(self):
        db = self.connect()
        self.assertEqual(state.claim(db, self.cmd), 'claimed')
        ordered = dict(reversed(self.cmd['args'].items()))
        self.assertEqual(state.claim(db, dict(self.cmd, args=ordered)), 'pending')
        for change in (dict(revision=1), dict(args=dict(ordered, title='Another')),
                       dict(source=dict(self.cmd['source'], epoch=3))):
            other = dict(self.cmd, **change)
            self.assertEqual(state.claim(db, other), 'conflict')
            with self.assertRaises(ValueError):
                state.submit(db, other)
            with self.assertRaises(ValueError):
                state.settle(db, other, self.examples['created'])
        state.submit(db, self.cmd)
        with self.assertRaises(ValueError):
            state.submit(db, self.cmd)
        state.settle(db, self.cmd, self.examples['uncertain'])
        self.assertEqual(state.claim(self.connect(), self.cmd), 'unknown')
        self.assertNotIn('Ужин', '\n'.join(db.iterdump()))

    def test_scope_and_occurrence(self):
        db = self.connect()
        origin = self.cmd['source']
        for change in ({}, {'actor':'124'}, {'topic':'general'}, {'message':'42'},
                       {'forum':'-1001111111'}, {'account':'second'}):
            self.assertEqual(state.claim(db, dict(self.cmd, source=dict(origin, **change))), 'claimed')
        self.assertEqual(state.claim(db, dict(self.cmd, item='event-2')), 'claimed')
        work = self.examples['scheduled']
        self.assertEqual(state.claim(db, work), 'claimed')
        self.assertEqual(state.claim(self.connect(), work), 'pending')
        self.assertEqual(state.claim(db, dict(work, source=dict(work['source'], occurrence=1800000000))), 'claimed')
        self.assertEqual(state.claim(db, dict(work, source=dict(work['source'], revision=4), revision=4)), 'claimed')

    def test_rejects_malformed_authority_before_claim(self):
        db = self.connect()
        for change in ({'actor':'01'}, {'message':22}, {'topic':'0'}, {'topic':'1'}, {'update':'1\n'},
                       {'epoch':True}, {'forum':'10001'}, {'job':'forged'}, {'actor':'９'}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                state.claim(db, dict(self.cmd, source=dict(self.cmd['source'], **change)))
        for change in ({'v':2}, {'v':True}, {'revision':-1}, {'agent':'zeus'}, {'args':[]}, {'args':{'x':float('nan')}}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                state.claim(db, dict(self.cmd, **change))
        self.assertEqual(state.claim(db, self.cmd), 'claimed')
        for result in ({'status':'delivered','data':{}}, {'status':'ok','data':{},'transport':{}},
                       {'status':'unknown','data':{'error':'private'}}):
            with self.assertRaises(ValueError):
                state.settle(db, self.cmd, result)
        state.settle(db, self.cmd, {'status':'denied','data':{}})
        self.assertEqual(state.claim(self.connect(), self.cmd), 'denied')

    def test_migration_rollback_and_newer_database(self):
        db = self.connect()
        self.assertEqual(db.execute('PRAGMA foreign_keys').fetchone(), (1,))
        version = db.execute('PRAGMA user_version').fetchone()[0]
        self.assertGreater(version, 0)
        with self.assertRaises(sqlite3.Error):
            state.migrate(db, [*state.MIGRATIONS, ('CREATE TABLE partial(x)', 'INVALID SQL')])
        self.assertFalse(db.in_transaction)
        self.assertEqual(db.execute('PRAGMA user_version').fetchone(), (version,))
        self.assertIsNone(db.execute("SELECT 1 FROM sqlite_schema WHERE name='partial'").fetchone())
        db.execute('PRAGMA user_version=9999')
        with self.assertRaises(ValueError):
            self.connect()

    def test_domain_result_and_receipt_roll_back_together(self):
        db = self.connect()
        cmd = self.cmd
        state.claim(db, cmd)
        state.submit(db, cmd)
        db.execute('CREATE TABLE events(ref TEXT)')
        with self.assertRaisesRegex(RuntimeError, 'interrupted'):
            with state.write(db):
                db.execute("INSERT INTO events VALUES('shared-1')")
                state.settle_in_transaction(db, cmd, self.examples['created'])
                raise RuntimeError('interrupted')
        self.assertEqual(db.execute('SELECT * FROM events').fetchall(), [])
        self.assertEqual(state.claim(self.connect(), cmd), 'unknown')

    def test_separate_processes_observe_the_same_fence(self):
        import subprocess
        import sys
        calls = [subprocess.Popen([sys.executable, '-c', '''
import hestia_state as state, json, sys
from pathlib import Path
db = state.open_store(Path(sys.argv[1]))
cmd = json.loads(sys.argv[2])
status = state.claim(db, cmd)
if status == 'claimed':
    state.submit(db, cmd)
print(status)
db.close()
''', str(self.root), json.dumps(self.cmd)], cwd=Path(__file__).parent,
                stdout=subprocess.PIPE, text=True) for _ in range(2)]
        results = [call.communicate(timeout=10)[0].strip() for call in calls]
        self.assertEqual([call.returncode for call in calls], [0, 0])
        self.assertEqual(results.count('claimed'), 1)
        self.assertTrue({'unknown', 'pending'}.intersection(results))

    def test_refuses_unsafe_storage_without_repair(self):
        with self.assertRaises(ValueError):
            state.open_store(Path('relative'))
        private = self.root / 'private'
        private.mkdir(mode=0o700)
        link = self.root / 'alias'
        link.symlink_to(private)
        with self.assertRaises(ValueError):
            state.open_store(link)
        private.chmod(0o750)
        with self.assertRaises(ValueError):
            state.open_store(private)
        private.chmod(0o700)
        state.open_store(private).close()
        path, = private.iterdir()
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        path.chmod(0o640)
        with self.assertRaises(ValueError):
            state.open_store(private)
        self.assertEqual(path.stat().st_mode & 0o777, 0o640)
        path.chmod(0o600)
        outside = self.root / 'other'
        outside.hardlink_to(path)
        with self.assertRaises(ValueError):
            state.open_store(private)
        path.unlink()
        path.symlink_to(outside)
        with self.assertRaises(ValueError):
            state.open_store(private)
        path.unlink()
        path.with_name(path.name + '-journal').symlink_to(outside)
        with self.assertRaises(ValueError):
            state.open_store(private)
