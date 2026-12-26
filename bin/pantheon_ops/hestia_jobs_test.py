from contextlib import closing
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import hestia_access as access
import hestia_memory as memory
import hestia_jobs as jobs
from hestia_state import open_store, write


class JobsTest(unittest.TestCase):
    def setUp(self):
        path=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db=self.enterContext(closing(open_store(path)))
        self.scope=dict(account='fixture',forum='-100111')
        access.configure(self.db,self.scope,pair=['123','456'],bot='789')
        access.observe(self.db,self.scope,dict(kind='snapshot',count=3,members=['123','456','789'],
                                              ticket=access.begin_check(self.db,self.scope)))
        for topic in ['34','general','72']:
            memory.topic(self.db,self.scope,topic,21,name=topic,opened=True)
        self.origin=dict(self.scope,actor='123',message='12',update='21',topic='34',epoch=1)
        self.now=jobs.local('2027-01-01T10:00')
        self.clock=self.enterContext(patch('hestia_jobs.time.time',return_value=self.now))
        self.plan=dict(self.scope,topic='34',kind='cinema',title='Кино',start=self.now+8000,end=self.now+9000,
                       zone='Asia/Tomsk',ref='film',revision=1,cancelled=False)

    def sync(self,previous,current):
        with write(self.db):
            jobs.sync_event(self.db,previous,current)

    def call(self,op,msg=12,revision=0,topic='34',**args):
        cmd=dict(v=1,source=dict(self.origin,message=str(msg),actor='456' if msg%2 else '123',topic=topic),
                 op='reminder.'+op,item='one',revision=revision,args=args)
        return jobs.manual(self.db,cmd,self.now)

    def test_timezone_legs(self):
        self.assertEqual(jobs.local('2027-01-01T10:00','Asia/Colombo')-self.now,5400)
        for when,zone in [('2027-03-14T02:30','America/New_York'),('2027-11-07T01:30','America/New_York'),
                          ('2027-01-01','Asia/Tomsk'),('2027-01-01T10:00','')]:
            with self.assertRaises(ValueError):
                jobs.local(when,zone)
        for kind,offset in [('restaurant',7200),('cinema',3600)]:
            self.assertEqual(jobs.times(dict(self.plan,kind=kind)),[self.plan['start']-offset])
        date=jobs.local('2027-01-12T00:00')
        flight=dict(self.plan,kind='flight',start=date)
        self.assertEqual(jobs.times(flight),[date-7*86400,date-86400])
        self.assertEqual(jobs.times(dict(flight,start=date+1800)),[date+1800-7*86400,date+1800-86400,date])
        self.assertEqual(jobs.times(dict(flight,kind='birthday')),[date-7*86400+32400,date+32400])

    def test_move_replaces_jobs_atomically(self):
        self.sync(None,self.plan)
        original=jobs.due(self.db,self.scope,self.now+4400)[0]['source']
        moved=dict(self.plan,start=self.now+16000,end=self.now+17000,revision=2)
        with self.assertRaises(RuntimeError),write(self.db):
            jobs.sync_event(self.db,self.plan,moved)
            raise RuntimeError('rollback')
        self.assertTrue(jobs.resolve(self.db,original,self.now+4400))
        self.sync(self.plan,moved)
        self.assertIsNone(jobs.resolve(self.db,original,self.now+4400))
        self.assertEqual(jobs.due(self.db,self.scope,self.now+4400),[])
        self.assertEqual(len(jobs.due(self.db,self.scope,self.now+12400)),1)

    def test_calendar_receipt_and_jobs_recover_together(self):
        from hestia_calendar import calendar, event
        def accepted(req):
            return dict(status='ok',data=dict(ref=req['ref'],revision=req['command']['revision']+1))
        args={k:self.plan[k] for k in ('start','end','zone','kind','title')}
        create=dict(v=1,source=self.origin,op='calendar.create',revision=0,item='movie',args=args)
        ref=calendar(self.db,create,accepted)['data']['ref']
        ready,=jobs.due(self.db,self.scope,self.now+4400)
        move=dict(create,source=dict(self.origin,message='13'),op='calendar.move',revision=1,
                  args=dict(ref=ref,start=self.now+10000,end=self.now+11000,zone='Asia/Tomsk'))
        with patch.object(jobs,'sync_event',side_effect=RuntimeError('crash')),self.assertRaises(RuntimeError):
            calendar(self.db,move,accepted)
        self.assertEqual(event(self.db,self.scope,ref)['revision'],1)
        self.assertIsNone(jobs.resolve(self.db,ready['source'],self.now+4400))
        self.assertEqual(jobs.due(self.db,self.scope,self.now+4400),[])
        self.assertEqual(calendar(self.db,move,accepted)['status'],'ok')
        self.assertEqual(len(jobs.due(self.db,self.scope,self.now+6400)),1)
        cancel=dict(move,source=dict(self.origin,message='14'),revision=2,op='calendar.cancel',args=dict(ref=ref))
        self.assertEqual(calendar(self.db,cancel,accepted)['status'],'ok')
        self.assertEqual(jobs.due(self.db,self.scope,self.now+6400),[])

    def test_custom_disabled_and_coincident(self):
        self.sync(None,self.plan)
        self.assertEqual(self.call('rules',13,1,ref='film',offsets=[3600,3600,1200])['status'],'ok')
        moved=dict(self.plan,start=self.now+16000,end=self.now+17000,revision=2)
        self.sync(self.plan,moved)
        rows=self.call('list')['data']['items']
        self.assertEqual([r['at']-self.now for r in rows],[12400,14800])
        self.assertEqual(self.call('list')['data']['versions']['film'],3)
        self.assertEqual(self.call('rules',14,3,ref='film',offsets=[])['status'],'ok')
        self.sync(moved,dict(moved,revision=3))
        self.assertEqual(self.call('list')['data']['items'],[])

    def test_cancel_during_claim(self):
        created=self.call('create',at=self.now+60,text='Ключи')['data']
        self.assertEqual(self.call('create',14,at=self.now+60,text='Ключи')['data'],created)
        changed=self.call('change',13,1,ref=created['ref'],at=self.now+80,text='Ключи')['data']
        self.assertEqual(changed['revision'],2)
        source=jobs.due(self.db,self.scope,self.now+80)[0]['source']
        self.assertEqual(self.call('cancel',15,2,ref=created['ref'])['status'],'ok')
        self.assertIsNone(jobs.resolve(self.db,source,self.now+80))

    def test_submit_then_move_cancel_or_disable_before_transport(self):
        for action in ('cancel','move','disable'):
            plan=dict(self.plan,ref=action,title=action)
            self.sync(None,plan)
            source=jobs.due(self.db,self.scope,self.now+4400)[0]['source']
            with write(self.db):
                self.assertTrue(jobs.submit(self.db,source,self.now+4400))
            self.assertTrue(jobs.resolve(self.db,source,self.now+4400))
            if action=='disable':
                self.assertEqual(self.call('rules',14,1,ref=action,offsets=[])['status'],'ok')
            else:
                self.sync(plan,dict(plan,start=self.now+15000,revision=2,cancelled=action=='cancel'))
            self.assertIsNone(jobs.resolve(self.db,source,self.now+4400))
            self.assertEqual(jobs.due(self.db,self.scope,self.now+4400),[])

    def test_old_batch_never_becomes_current_after_topic_reopens(self):
        self.call('create',at=self.now+10,text='Ключи')
        source=jobs.due(self.db,self.scope,self.now+10)[0]['source']
        memory.topic(self.db,self.scope,'34',22,opened=False)
        self.assertIsNone(jobs.resolve(self.db,source,self.now+10))
        self.assertEqual(jobs.due(self.db,self.scope,self.now+10),[])
        memory.topic(self.db,self.scope,'34',23,opened=True)
        self.assertIsNone(jobs.resolve(self.db,source,self.now+10))
        self.assertEqual(len(jobs.due(self.db,self.scope,self.now+10)),1)

    def test_expired_cinema_reminder_is_not_actionable(self):
        self.sync(None,self.plan)
        self.assertEqual(jobs.due(self.db,self.scope,self.plan['start']),[])

    def test_changed_rules_invalidate_stale_request(self):
        self.sync(None,self.plan)
        self.assertEqual(self.call('rules',12,1,ref='film',offsets=[])['status'],'ok')
        self.assertEqual(self.call('rules',13,1,ref='film',offsets=[60])['status'],'conflict')
        self.assertEqual(self.call('list')['data']['items'],[])

    def test_paused_digest_once(self):
        self.call('create',12,at=self.now+10,text='Ключи')
        self.call('create',13,topic='72',at=self.now+20,text='Билеты')
        access.controls(self.db,self.scope,owner_paused=True,calendar_enabled=True)
        self.assertEqual(jobs.due(self.db,self.scope,self.now+40),[])
        access.controls(self.db,self.scope,owner_paused=False,calendar_enabled=True)
        digest,=jobs.due(self.db,self.scope,self.now+50)
        self.assertEqual(jobs.resolve(self.db,digest['source'],self.now+50)['topic'],'general')
        self.assertIn('Ключи',digest['text'])
        self.assertIn('Билеты',digest['text'])
        self.assertEqual(jobs.due(self.db,self.scope,self.now+60),[digest])
        with write(self.db):
            self.assertTrue(jobs.submit(self.db,digest['source'],self.now+60))
            self.assertFalse(jobs.submit(self.db,digest['source'],self.now+60))
        self.assertEqual(jobs.due(self.db,self.scope,self.now+61),[])

    def test_expired_jobs_and_manual_duplicate(self):
        self.sync(None,self.plan)
        self.call('create',at=self.now+4400,text='Кино')
        self.assertEqual(len(self.call('list')['data']['items']),1)
        self.assertEqual(jobs.due(self.db,self.scope,self.now+100000),[])

    def test_matching_manual_job_adopts_moved_event_revision(self):
        self.sync(None,self.plan)
        self.call('create',at=self.now+10400,text='Кино')
        self.sync(self.plan,dict(self.plan,start=self.now+14000,end=self.now+15000,revision=2))
        item,=self.call('list')['data']['items']
        self.assertEqual((item['plan'],item['revision']),('film',2))

    def test_simultaneous_regular_reminders_keep_their_own_topic(self):
        self.call('create',at=self.now+10,text='Ключи')
        self.call('create',13,topic='72',at=self.now+10,text='Билеты')
        ready=jobs.due(self.db,self.scope,self.now+10)
        self.assertEqual({jobs.resolve(self.db,r['source'],self.now+10)['topic'] for r in ready},{'34','72'})

    def test_missed_digest_does_not_consume_future_work_in_another_topic(self):
        self.call('create',at=self.now+10,text='Ключи')
        self.call('create',13,topic='72',at=self.now+3600,text='Билеты')
        access.controls(self.db,self.scope,owner_paused=True,calendar_enabled=True)
        access.controls(self.db,self.scope,owner_paused=False,calendar_enabled=True)
        missed,=jobs.due(self.db,self.scope,self.now+60)
        self.assertEqual(jobs.resolve(self.db,missed['source'],self.now+60)['topic'],'34')
        with write(self.db):
            self.assertTrue(jobs.submit(self.db,missed['source'],self.now+60))
        upcoming,=jobs.due(self.db,self.scope,self.now+3600)
        self.assertEqual(jobs.resolve(self.db,upcoming['source'],self.now+3600)['topic'],'72')

    def test_single_manual_message_does_not_truncate_large_batch(self):
        for i in range(10):
            self.call('create',12+i,at=self.now+10,text=f'{i}.'+'a'*210)
        ready=jobs.due(self.db,self.scope,self.now+10)
        for i in range(10):
            self.assertIn(f'{i}.'+'a'*210,' '.join(r['text'] for r in ready))
