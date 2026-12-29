from contextlib import closing
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'bin'))
from pantheon_ops import hestia_access as access, hestia_memory as memory, hestia_state as state


class AccessProcessTest(unittest.TestCase):
    def test_fresh_checks_do_not_load_unrelated_tools_or_reuse_access(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        key = home / '.config/pantheon/hestia.key'
        key.parent.mkdir(parents=True)
        key.write_text('a' * 64)
        key.chmod(0o600)
        store = home / '.local/state/pantheon/hestia'
        store.mkdir(parents=True, mode=0o700)
        scope = dict(account='test', forum='-100111')
        with closing(state.open_store(store)) as db:
            access.configure(db, scope, pair=['11', '22'], bot='33')
            grant = access.observe(db, scope, dict(kind='snapshot', count=3, members=['11', '22', '33'],
                                                   ticket=access.begin_check(db, scope)))
            memory.topic(db, scope, '34', 1, name='Food', opened=True)
        source = dict(scope, actor='11', topic='34', message='2', update='42', epoch=grant['epoch'])

        def call(action, **params):
            # Measure cold-start work rather than elapsed time on a busy runner.
            proc = subprocess.run([sys.executable, '-I', '-X', 'importtime', ROOT / 'bin/pantheon-hestia'],
                                  env={'HOME': str(home), 'PATH': '/usr/bin:/bin'}, check=True,
                                  input='a' * 64 + '\n' + json.dumps(dict(scope=scope, action=action, **params)),
                                  text=True, capture_output=True)
            tools = [line.split()[-1] for line in proc.stderr.splitlines() if 'pantheon_ops.hestia_' in line]
            self.assertIn('pantheon_ops.hestia_bridge', tools)
            self.assertFalse(set(tools) & {'pantheon_ops.hestia_media', 'pantheon_ops.hestia_budget',
                                          'pantheon_ops.hestia_watches', 'pantheon_ops.hestia_calendar',
                                          'pantheon_ops.hestia_jobs'})
            return json.loads(proc.stdout)

        self.assertEqual(call('grant'), grant)
        self.assertTrue(call('admit', source=source))
        self.assertEqual(call('resolve', source=source)['topic'], '34')
        call('controls', paused=True, calendarEnabled=False)
        self.assertIsNone(call('resolve', source=source))
