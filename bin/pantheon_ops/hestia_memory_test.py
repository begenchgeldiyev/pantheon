from contextlib import closing
from pathlib import Path
import tempfile
import unittest

import hestia_access as access
import hestia_memory as memory
from hestia_state import open_store


class MemoryTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = self.enterContext(closing(open_store(root)))
        self.scope = dict(account='fixture',forum='-100111')
        access.configure(self.db,self.scope,pair=['123','456'],bot='789')
        access.observe(self.db,self.scope,dict(kind='snapshot',count=3,members=['123','456','789'],
                                             ticket=access.begin_check(self.db,self.scope)))
        self.origin = dict(self.scope,actor='123',message='12',update='21',topic='34',epoch=1)
        memory.topic(self.db,self.scope,'34',21,name='Еда',opened=True)
        self.cmd = dict(v=1,op='memory.add',source=self.origin,item='taste',revision=0,
                        args=dict(kind='preference',subject='123',value='без кинзы'))

    def run_item(self, msg, op='add', revision=0, **args):
        src = dict(self.origin,message=str(msg),update=str(50+msg),actor='456')
        return memory.remember(self.db,dict(self.cmd,source=src,op='memory.'+op,revision=revision,args=args))

    def test_forget_stale_source(self):
        added = memory.remember(self.db,self.cmd)
        self.assertEqual(added['status'],'ok')
        self.assertEqual(memory.remember(self.db,self.cmd),added)
        ref = added['data']['ref']
        derived = self.run_item(13,kind='summary',subject='both',value='убрать зелень',parents=[added['data']])
        self.assertEqual(derived['status'],'ok')
        self.assertEqual(self.run_item(14,kind='summary',subject='both',value='отказ от трав',parents=[derived['data']])['status'],'ok')
        self.assertEqual(self.run_item(15,'forget',1,ref=ref)['status'],'ok')
        self.assertEqual(memory.facts(self.db,self.scope),[])
        for value in ('без кинзы','убрать зелень','отказ от трав'):
            self.assertNotIn(value,'\n'.join(self.db.iterdump()))
        replay = dict(self.cmd,item='alias',source=dict(self.origin,update='901'))
        self.assertEqual(memory.remember(self.db,replay)['status'],'conflict')
        self.assertEqual(self.run_item(16,kind='summary',subject='both',value='old',parents=[added['data']])['status'],'conflict')
        self.assertEqual(self.run_item(17,**self.cmd['args'])['status'],'ok')

    def test_correct_other_speaker_and_invalidate_summary(self):
        added = memory.remember(self.db,self.cmd)['data']
        self.run_item(13,kind='summary',subject='both',value='old',parents=[added])
        self.assertEqual(self.run_item(14,'correct',1,ref=added['ref'],value='с кинзой')['data']['revision'],2)
        self.assertEqual(self.run_item(15,'forget',1,ref=added['ref'])['status'],'conflict')
        self.assertEqual(self.run_item(16,kind='joke',subject='456',value='жить на манго')['status'],'ok')
        rows = memory.facts(self.db,self.scope)
        self.assertEqual({(f['subject'],f['actor'],f['value']) for f in rows},
                         {('123','456','с кинзой'),('456','456','жить на манго')})
        self.assertEqual(memory.facts(self.db,dict(self.scope,forum='-100222')),[])
        self.assertEqual(memory.remember(self.db,dict(self.cmd,item='fresh'))['status'],'conflict')

    def test_registry_rename_close_and_unknown_topic(self):
        def find():
            return memory.lookup(self.db,self.scope,'89')
        self.assertIsNone(find())
        memory.topic(self.db,self.scope,'89',22,name='Планы',opened=True)
        memory.topic(self.db,self.scope,'89',23,name='Шри-Ланка')
        self.assertEqual(find(),{'topic':'89','name':'Шри-Ланка','open':True})
        memory.topic(self.db,self.scope,'89',24,opened=False)
        memory.topic(self.db,self.scope,'89',22,opened=True)
        self.assertFalse(find()['open'])
        for topic in ('general','89','999'):
            cmd = dict(self.cmd,source=dict(self.origin,topic=topic))
            self.assertEqual(memory.remember(self.db,cmd)['status'],'denied')

    def test_interrupted_extraction_leaves_no_stranded_claim(self):
        import sqlite3
        self.db.execute("CREATE TRIGGER stop BEFORE INSERT ON facts BEGIN SELECT RAISE(ABORT,'cut'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            memory.remember(self.db,self.cmd)
        self.db.execute('DROP TRIGGER stop')
        self.assertEqual(memory.remember(self.db,self.cmd)['status'],'ok')
        self.assertEqual(len(memory.facts(self.db,self.scope)),1)

    def test_closure_during_pause_survives_resume_without_ingesting_content(self):
        access.controls(self.db,self.scope,owner_paused=True,calendar_enabled=True)
        memory.topic(self.db,self.scope,'34',30,opened=False,name='private rename')
        memory.topic(self.db,self.scope,'34',31,opened=True)
        memory.topic(self.db,self.scope,'90',32,opened=True,name='private topic')
        active = access.controls(self.db,self.scope,owner_paused=False,calendar_enabled=True)
        memory.topic(self.db,self.scope,'34',29,opened=True)
        self.assertFalse(memory.lookup(self.db,self.scope,'34')['open'])
        self.assertIsNone(memory.lookup(self.db,self.scope,'90'))
        self.assertNotIn('private','\n'.join(self.db.iterdump()))
        latest = dict(self.cmd,source=dict(self.origin,epoch=active['epoch']))
        self.assertEqual(memory.remember(self.db,latest)['status'],'denied')
        memory.topic(self.db,self.scope,'34',33,opened=True,name='Обед')
        self.assertEqual(memory.remember(self.db,latest)['status'],'ok')

    def test_private_or_paused_sources_are_not_memory(self):
        for change in [dict(actor='789'),dict(epoch=0),dict(account='owner')]:
            self.assertEqual(memory.remember(self.db,dict(self.cmd,source=dict(self.origin,**change)))['status'],'denied')
        for change in [dict(kind='owner'),dict(subject='789'),dict(transcript='raw'),dict(value='x'*5000)]:
            self.assertEqual(memory.remember(self.db,dict(self.cmd,args=dict(self.cmd['args'],**change)))['status'],'denied')
        memory.remember(self.db,self.cmd)
        access.observe(self.db,self.scope,dict(kind='change',update='42'))
        self.assertEqual(memory.facts(self.db,self.scope),[])
        self.assertEqual(self.run_item(13,**self.cmd['args'])['status'],'denied')
