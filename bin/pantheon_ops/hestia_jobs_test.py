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

    def booking(self):
        args={k:self.plan[k] for k in ('title','kind','start','end','zone')}
        return dict(v=1,source=self.origin,op='calendar.create',revision=0,item='movie',
                    args=dict(args,reminder=dict(offset=2000),originalAt=self.now+5000))

    @staticmethod
    def accepted(request):
        return dict(status='ok',data=dict(ref=request['ref'],revision=request['command']['revision']+1))

    def test_flight_reminders_must_precede_departure_before_calendar_write(self):
        from hestia_calendar import calendar
        start=self.plan['start']
        args=dict(kind='flight',title='Рейс',start=start,end=start+3600,zone='Asia/Tomsk')
        for i,rule in enumerate((dict(offset=0),dict(at=start),dict(at=start+300))):
            with self.subTest(rule=rule):
                cmd=dict(self.booking(),source=dict(self.origin,message=str(20+i)),args=dict(args,reminder=rule))
                self.assertEqual(calendar(self.db,cmd,self.fail)['status'],'clarify')
                self.assertEqual(list(jobs.occurrences(dict(cmd['args'],cancelled=False),None)),[])
        cmd=dict(self.booking(),args=dict(args,reminder=dict(offset=1)))
        self.assertEqual(calendar(self.db,cmd,self.accepted)['status'],'ok')
        ready,=jobs.due(self.db,self.scope,start-1)
        self.assertIsNone(jobs.resolve(self.db,ready['source'],start))
        self.assertEqual(jobs.due(self.db,self.scope,start),[])

    def test_flight_move_checks_active_fixed_time_and_respects_overrides(self):
        from hestia_calendar import calendar
        start=self.plan['start']
        cmd=dict(self.booking(),args=dict(kind='flight',title='Рейс',zone='Asia/Tomsk',
                 start=start,end=start+3600,reminder=dict(at=start-600)))
        ref=calendar(self.db,cmd,self.accepted)['data']['ref']
        args=dict(ref=ref,start=start-900,end=start+2700,zone='Asia/Tomsk')
        move=dict(cmd,source=dict(self.origin,message='13'),op='calendar.move',revision=1,args=args)
        self.assertEqual(calendar(self.db,move,self.fail)['status'],'clarify')
        self.assertEqual([r['at'] for r in self.call('list')['data']['items']],[start-600])
        for revision,offsets in enumerate(([60],[]),1):
            version=self.call('list')['data']['versions'][ref]
            self.assertEqual(self.call('rules',20+revision,version,ref=ref,offsets=offsets)['status'],'ok')
            args=dict(args,start=start-900*revision,end=start-900*revision+3600)
            move.update(source=dict(self.origin,message=str(30+revision)),revision=revision,args=args)
            self.assertEqual(calendar(self.db,move,self.accepted)['status'],'ok')
            self.assertEqual([r['at'] for r in self.call('list')['data']['items']],[args['start']-o for o in offsets])
        move.update(source=dict(self.origin,message='40'),revision=3,args=dict(args,reminder=dict(offset=0)))
        self.assertEqual(calendar(self.db,move,self.fail)['status'],'clarify')

    def test_relative_reminder_adopts_only_the_matching_manual_and_replays_once(self):
        from hestia_calendar import calendar
        original=self.call('create',13,at=self.now+5000,text='Кино')['data']['ref']
        self.call('create',14,topic='72',at=self.now+5000,text='Кино')
        self.call('create',15,at=self.now+5000,text='Кино!')
        self.call('create',16,at=self.now+5001,text='Кино')
        cmd=self.booking()
        saved=calendar(self.db,cmd,self.accepted)
        self.assertEqual(calendar(self.db,cmd,self.fail),saved)
        rows=self.call('list')['data']['items']
        self.assertEqual(len(rows),4)
        linked,=[r for r in rows if r['plan']]
        self.assertEqual((linked['ref'],linked['at'],linked['plan']),(original,self.now+6000,saved['data']['ref']))
        self.assertEqual([r['at']-self.now for r in rows if not r['plan']],[5000,5000,5001])

    def test_ambiguous_manuals_require_clarification_before_write(self):
        from hestia_calendar import calendar
        first=self.call('create',13,at=self.now+5000,text='Кино')['data']
        second=self.call('create',14,at=self.now+6000,text='Кино')['data']
        before=self.call('list')
        cmd=self.booking()
        self.assertEqual(calendar(self.db,cmd,self.fail),dict(status='clarify',data={}))
        self.assertEqual(self.call('list'),before)
        self.call('cancel',15,**first)
        self.assertEqual(calendar(self.db,cmd,self.fail)['status'],'clarify')
        cmd['source']=dict(self.origin,message='16')
        saved=calendar(self.db,cmd,self.accepted)
        row,=self.call('list')['data']['items']
        self.assertEqual((row['ref'],row['at'],row['plan']),(second['ref'],self.now+6000,saved['data']['ref']))

    def test_move_inherits_offset_and_adopts_original_manual_once(self):
        from hestia_calendar import calendar, event
        start=self.now+5*3600
        cmd=dict(self.booking(),args=dict(kind='other',title='Прогулка',zone='Asia/Tomsk',
                 start=start,end=start+3600,reminder=dict(offset=3600)))
        ref=calendar(self.db,cmd,self.accepted)['data']['ref']
        original=self.now+7*3600
        manual=self.call('create',13,at=original,text='Прогулка')['data']['ref']
        move=dict(cmd,source=dict(self.origin,message='14'),op='calendar.move',revision=1,
                  args=dict(ref=ref,start=original+5400,end=original+9000,zone='Asia/Tomsk',originalAt=original))
        saved=calendar(self.db,move,self.accepted)
        self.assertEqual(saved,dict(status='ok',data=dict(ref=ref,revision=2)))
        self.assertEqual(calendar(self.db,move,self.fail),saved)
        self.assertNotIn('originalAt',event(self.db,self.scope,ref))
        row,=self.call('list')['data']['items']
        self.assertEqual((row['ref'],row['plan'],row['at']),(manual,ref,original+1800))
        self.assertEqual(jobs.due(self.db,self.scope,original),[])

    def test_original_time_requires_current_single_relative_rule(self):
        from hestia_calendar import calendar
        cmd=self.booking()
        cmd['args'].pop('originalAt')
        cmd['args']['reminder']=dict(at=self.now+4000)
        ref=calendar(self.db,cmd,self.accepted)['data']['ref']
        self.call('create',13,at=self.now+5000,text='Кино')
        move=dict(cmd,source=dict(self.origin,message='14'),op='calendar.move',revision=1,
                  args=dict(ref=ref,start=self.now+8000,end=self.now+9000,zone='Asia/Tomsk',originalAt=self.now+5000))
        for version,offsets in enumerate((None,[],[60,120],[3100])):
            if offsets is not None:
                self.assertEqual(self.call('rules',20+version,version,ref=ref,offsets=offsets)['status'],'ok')
            before=self.call('list')
            self.assertEqual(calendar(self.db,move,self.fail)['status'],'denied')
            self.assertEqual(self.call('list'),before)
        self.assertEqual(self.call('rules',25,4,ref=ref,offsets=[1200])['status'],'ok')
        self.assertEqual(calendar(self.db,move,self.accepted)['status'],'ok')
        row,=self.call('list')['data']['items']
        self.assertEqual((row['plan'],row['at']),(ref,self.now+6800))

    def test_pending_write_blocks_prepared_manual_batch_until_refusal(self):
        from hestia_calendar import calendar, reconcile
        self.call('create',13,at=self.now+5000,text='Кино')
        old,=jobs.due(self.db,self.scope,self.now+5000)
        self.clock.return_value=self.now+5000
        self.assertEqual(calendar(self.db,self.booking(),lambda _:None)['status'],'unknown')
        with write(self.db):
            self.assertFalse(jobs.submit(self.db,old['source'],self.now+5000))
        self.call('create',14,at=self.now+5000,text='Ключи')
        job,=jobs.due(self.db,self.scope,self.now+5000)
        self.assertIn('Ключи',job['text'])
        self.assertNotIn('Кино',job['text'])
        reconcile(self.db,self.scope,1,lambda _:dict(status='clarify',data={}))
        self.assertTrue(any('Кино' in j['text'] for j in jobs.due(self.db,self.scope,self.now+5000)))

    def test_elapsed_reminder_never_rearms_a_submitted_manual(self):
        from hestia_calendar import calendar, reconcile
        ref=self.call('create',13,at=self.now+5000,text='Кино')['data']['ref']
        job,=jobs.due(self.db,self.scope,self.now+5000)
        with write(self.db):
            self.assertTrue(jobs.submit(self.db,job['source'],self.now+5000))
        self.clock.return_value=self.now+6001
        self.assertEqual(calendar(self.db,self.booking(),lambda _:None)['status'],'unknown')
        self.assertEqual(reconcile(self.db,self.scope,1,self.accepted),1)
        self.assertEqual(self.db.execute('SELECT plan,submitted,batch FROM reminders WHERE ref=?',(ref,)).fetchone(),
                         (None,1,job['source']['job']))
        notice,=jobs.due(self.db,self.scope,self.now+6001)
        self.assertIn('уже прошло',notice['text'])
        self.assertEqual(self.call('list')['data']['items'],[])

    def test_elapsed_confirmation_retires_prepared_manual_and_later_move_has_one_job(self):
        from hestia_calendar import calendar, reconcile
        self.call('create',13,at=self.now+5000,text='Кино')
        prepared,=jobs.due(self.db,self.scope,self.now+5000)
        self.call('create',14,topic='72',at=self.now+5000,text='Кино')
        cmd=self.booking()
        self.assertEqual(calendar(self.db,cmd,lambda _:None)['status'],'unknown')
        self.clock.return_value=self.now+6000
        self.assertEqual(reconcile(self.db,self.scope,1,self.accepted),1)
        with write(self.db):
            self.assertFalse(jobs.submit(self.db,prepared['source'],self.now+6000))
        self.assertEqual([row['topic'] for row in self.call('list')['data']['items']],['72'])
        ref=calendar(self.db,cmd,self.fail)['data']['ref']
        move=dict(cmd,source=dict(self.origin,message='15'),op='calendar.move',revision=1,
                  args=dict(ref=ref,start=self.now+10000,end=self.now+11000,zone='Asia/Tomsk'))
        self.assertEqual(calendar(self.db,move,self.accepted)['status'],'ok')
        self.assertEqual([(r['topic'],r['at']) for r in self.call('list')['data']['items']],
                         [('72',self.now+5000),('34',self.now+8000)])

    def test_elapsed_fixed_manual_retired_only_on_success(self):
        from hestia_calendar import calendar
        cmd=self.booking()
        at=cmd['args'].pop('originalAt')
        cmd['args']['reminder']=dict(at=at)
        self.call('create',13,at=at,text='Кино')
        self.clock.return_value=at+1
        self.assertEqual(calendar(self.db,cmd,lambda _:dict(status='failed',data={}))['status'],'failed')
        self.assertEqual(len(jobs.due(self.db,self.scope,at+1)),1)
        cmd['source']=dict(self.origin,message='14')
        self.assertEqual(calendar(self.db,cmd,self.accepted)['status'],'ok')
        self.assertEqual(jobs.due(self.db,self.scope,at+1),[])

    def test_fixed_relative_and_later_rules_override_in_order(self):
        from hestia_calendar import calendar
        cmd=self.booking()
        saved=calendar(self.db,cmd,self.accepted)
        ref=saved['data']['ref']
        def move(revision,**extra):
            start=self.now+9000+revision*1000
            command=dict(cmd,source=dict(self.origin,message=str(30+revision)),op='calendar.move',revision=revision,
                         args=dict(ref=ref,start=start,end=start+1000,zone='Asia/Tomsk',**extra))
            self.assertEqual(calendar(self.db,command,self.accepted)['status'],'ok')
            return [r['at']-self.now for r in self.call('list')['data']['items']]
        self.assertEqual(move(1),[8000])
        self.assertEqual(move(2,reminder=dict(at=self.now+7500)),[7500])
        self.assertEqual(move(3),[7500])
        self.assertEqual(self.call('rules',20,4,ref=ref,offsets=[1200])['status'],'ok')
        self.assertEqual(move(4),[11800])
        self.assertEqual(move(5,reminder=dict(offset=600)),[13400])
        self.assertEqual(move(6,reminder=dict(at=self.now)),[])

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
