from contextlib import closing
from pathlib import Path
import tempfile
import unittest

import hestia_access as access
from hestia_state import open_store


class AccessTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = self.enterContext(closing(open_store(self.root)))
        self.scope = {'account':'fixture','forum':'-1001234567'}
        self.roster = dict(pair=['123','456'],bot='789')
        self.good = dict(kind='snapshot',count=3,members=['456','789','123'])
        access.configure(self.db,self.scope,**self.roster)

    def check(self, **change):
        ticket = access.begin_check(self.db,self.scope)
        return access.observe(self.db,self.scope,dict(self.good,**change,ticket=ticket))

    def test_member_substitution(self):
        initial = access.current(self.db,self.scope)
        self.assertFalse(initial['verified'])
        self.assertTrue(initial['membershipPaused'])
        active = self.check()
        self.assertTrue(active['verified'])
        self.assertFalse(active['membershipPaused'])
        self.assertEqual(active,self.check())
        for change in [dict(members=['123','999','789']),dict(count=4),dict(members=['123','456','456']),
                       dict(count=2,members=['123','456'])]:
            paused = self.check(**change)
            self.assertTrue(paused['membershipPaused'])
            self.assertGreater(paused['epoch'],active['epoch'])
            active = self.check()
            self.assertFalse(active['membershipPaused'])
            self.assertGreater(active['epoch'],paused['epoch'])

    def test_pause_survives_outage_and_restart(self):
        def timeout():
            return access.observe(self.db,self.scope,dict(kind='unavailable',ticket=access.begin_check(self.db,self.scope)))
        self.assertTrue(timeout()['membershipPaused'])
        active = self.check()
        self.assertEqual(active,timeout())
        paused = access.observe(self.db,self.scope,dict(kind='change',update='88'))
        self.db.close()
        self.db = self.enterContext(closing(open_store(self.root)))
        access.configure(self.db,self.scope,**self.roster)
        self.assertTrue(paused['membershipPaused'])
        self.assertEqual(paused,timeout())
        with self.assertRaises(ValueError):
            access.configure(self.db,self.scope,pair=['123','999'],bot='789')
        owner = access.controls(self.db,self.scope,owner_paused=True,calendar_enabled=False)
        self.assertGreater(owner['epoch'],paused['epoch'])
        reopened = self.check()
        self.assertFalse(reopened['membershipPaused'])
        self.assertTrue(reopened['ownerPaused'])
        self.assertFalse(reopened['calendarEnabled'])

    def test_out_of_order_checks_and_events(self):
        self.check()
        old = access.begin_check(self.db,self.scope)
        paused = access.observe(self.db,self.scope,dict(kind='change',update='100',date=1000))
        self.assertTrue(paused['membershipPaused'])
        self.assertEqual(access.observe(self.db,self.scope,dict(self.good,ticket=old)),paused)
        stale = access.begin_check(self.db,self.scope)
        next_check = self.check(count=4)
        self.assertEqual(access.observe(self.db,self.scope,dict(self.good,ticket=stale)),next_check)
        active = self.check()
        for update in ('99','100'):
            self.assertEqual(access.observe(self.db,self.scope,dict(kind='change',update=update,date=1000)),active)
        with self.assertRaises(ValueError):
            access.current(self.db,dict(self.scope,account='foreign'))

    def test_only_new_checks_can_reopen(self):
        ticket = access.begin_check(self.db,self.scope)
        paused = access.observe(self.db,self.scope,dict(self.good,count=4,ticket=ticket))
        self.assertEqual(access.observe(self.db,self.scope,dict(self.good,ticket=ticket)),paused)
        with self.assertRaises(ValueError):
            access.observe(self.db,self.scope,dict(self.good,ticket=ticket+10))

    def test_outage_cannot_discard_concurrent_proof_of_extra_member(self):
        self.check()
        older = access.begin_check(self.db,self.scope)
        newer = access.begin_check(self.db,self.scope)
        access.observe(self.db,self.scope,dict(kind='unavailable',ticket=newer))
        fenced = access.observe(self.db,self.scope,dict(self.good,count=4,ticket=older))
        self.assertTrue(fenced['membershipPaused'])
        self.assertEqual(access.observe(self.db,self.scope,dict(self.good,ticket=newer)),fenced)

    def test_new_join_after_telegram_update_id_reset(self):
        old = dict(kind='change',update='100',date=1000)
        access.observe(self.db,self.scope,old)
        active = self.check()
        before_join = access.begin_check(self.db,self.scope)
        join = dict(kind='change',update='50',date=1000+8*86400)
        fenced = access.observe(self.db,self.scope,join)
        self.assertTrue(fenced['membershipPaused'])
        self.assertGreater(fenced['epoch'],active['epoch'])
        self.assertEqual(access.observe(self.db,self.scope,dict(self.good,ticket=before_join)),fenced)
        active = self.check()
        for delayed in (join,dict(old,update='101')):
            self.assertEqual(access.observe(self.db,self.scope,delayed),active)
        self.assertTrue(access.observe(self.db,self.scope,dict(join,update='51'))['membershipPaused'])
