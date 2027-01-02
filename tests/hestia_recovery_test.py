from contextlib import closing
import json
from datetime import datetime, UTC
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'bin'))
sys.path.insert(0, str(ROOT / 'deploy'))
from pantheon_ops import hestia_state as state, hestia_access as access, hestia_calendar as calendar
from pantheon_ops import hestia_memory as memory, hestia_jobs as jobs, hestia_watches as watches
from pantheon_ops import hestia_budget as budget, hermes_calendar as hermes
from pantheon_ops import hestia_bridge as bridge
from deploy.recovery import inventory, verify


class Recovery(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.snapshot = self.root / 'capture'
        for name, table in [('state/openclaw.sqlite','cron_jobs'),
                            ('agents/hestia/agent/openclaw-agent.sqlite','sessions')]:
            path = self.snapshot / name
            path.parent.mkdir(parents=True)
            with closing(sqlite3.connect(path)) as db:
                db.execute(f'CREATE TABLE {table}(id INTEGER)')
        (self.snapshot / 'workspace-hestia').mkdir()
        self.shared = self.snapshot / 'pantheon/hestia'
        self.private = self.snapshot / 'pantheon/hermes-calendar'
        for directory in (self.shared,self.private):
            directory.mkdir(mode=0o700,parents=True)
        self.scope = dict(account='test',forum='-100111')
        self.origin = dict(self.scope,actor='11',topic='general',message='100',update='200',epoch=1)
        self.output = self.cmd('output',part={'kind':'text','text':'fixture'})
        with closing(state.open_store(self.shared)) as db, closing(state.open_store(self.private)) as private:
            access.configure(db,self.scope,pair=['11','22'],bot='33')
            access.observe(db,self.scope,dict(kind='snapshot',count=3,members=['11','22','33'],
                                              ticket=access.begin_check(db,self.scope)))
            memory.topic(db,self.scope,'general',0,name='General',opened=True)
            self.assertEqual(memory.remember(db,self.cmd('memory.add',kind='place',subject='both',value='Томск'))['status'],'ok')
            purchase = self.cmd('budget.add',completed=True,amount='17',currency='RUB',date='2026-01-01',
                                payer='22',purpose='чай',category='еда')
            self.assertEqual(budget.record_purchase(db,purchase)['status'],'ok')
            watch = self.cmd('watch.start',criteria=dict(kind='concert',subjects=['tomsk']),threshold=None,
                             once=False,deadline=20000)
            self.rule=dict(subject='tomsk',unit='ticket',party=2,currency='RUB',terms='standard',host='example.org',maxAge=300)
            self.assertEqual(watches.manage(db,watch,100,rule=self.rule)['status'],'ok')
            self.assertEqual(jobs.manual(db,self.cmd('reminder.create',at=200,text='чай'),100)['status'],'ok')
            job, = jobs.due(db,self.scope,201)
            source = job['source']
            self.batch = dict(self.cmd('output',topic='general',part=dict(kind='text',text=job['text'])),
                              source=source,item='part:0')
            state.claim(db,self.batch)
            with state.write(db):
                state.submit_in_transaction(db,self.batch)
                self.assertTrue(jobs.submit(db,source,201))
            calendar.init(db)
            hermes.prepare(private,hermes.GoogleCalendar('fixture',self.fail))
            self.empty = self.root/'before-booking'
            shutil.copytree(self.snapshot,self.empty)
            provider = hermes.GoogleCalendar('fixture',self.google)
            create = self.cmd('calendar.create',title='кино',kind='cinema',start=300,end=400,zone='Asia/Tomsk')
            result = calendar.calendar(db,create,lambda r:hermes.execute(private,r,provider,authority=db))
            self.assertEqual(result['status'],'ok')
            self.ref = result['data']['ref']
            state.claim(db,self.output)
            state.submit(db,self.output)
            access.controls(db,self.scope,owner_paused=True,calendar_enabled=False)

    def cmd(self,op,**args):
        return dict(v=1,source=self.origin,op=op,item='one',revision=0,args=args)

    def google(self,method,path,headers,data):
        if '?' in path:
            return {'items':[]}
        if method=='POST':
            self.event = dict(data,etag='private-version')
        if method=='PATCH':
            self.event.update(data,etag='next-version')
        return self.event

    def test_topic_trip_recovery_checks_settings_including_dropped_table(self):
        with closing(state.open_store(self.shared)) as db:
            access.controls(db,self.scope,owner_paused=False,calendar_enabled=True)
            access.observe(db,self.scope,dict(kind='snapshot',count=3,members=['11','22','33'],
                                               ticket=access.begin_check(db,self.scope)))
            self.origin['epoch']=access.current(db,self.scope)['epoch']
            self.assertEqual(budget.record_purchase(db,self.cmd('budget.trip',trip='Море'))['status'],'ok')
            self.assertEqual(inventory(self.snapshot)['tables']['pantheon/hestia/hestia.sqlite']['topic_trips'],1)
            db.execute('DROP TABLE topic_trips')
            with self.assertRaises(ValueError):
                inventory(self.snapshot)

    def test_report_and_private_removal_survive_recovery_without_event_details(self):
        with closing(state.open_store(self.shared)) as db, closing(state.open_store(self.private)) as private:
            self.origin['epoch']=access.controls(db,self.scope,owner_paused=False,calendar_enabled=True)['epoch']
            self.origin['message']='101'
            self.assertTrue(bridge.dispatch(db,self.scope,dict(action='admit',source=self.origin)))
            now=int(datetime.now(UTC).timestamp())
            report=self.cmd('availability.report',date=now,start=now+100,end=now+200,zone='UTC')
            self.assertEqual(bridge.invoke(db,self.scope,dict(command=report),now)['status'],'ok')
            self.origin['message']='102'
            self.assertTrue(bridge.dispatch(db,self.scope,dict(action='admit',source=self.origin)))
            cmd=dict(self.cmd('calendar.remove',date=now,start=now+300,end=None,zone='UTC',allDay=False),item='first')
            provider=hermes.GoogleCalendar('fixture',self.fail)
            provider.targets=lambda args:[dict(id='private-occurrence',etag='private-version')]
            provider.write=lambda *args:None
            provider.read=lambda key:dict(id=key,cancelled=True)
            def interrupted(request):
                self.assertEqual(hermes.execute(private,request,provider,authority=db),state.outcome('ok'))
                raise TimeoutError()
            self.assertEqual(calendar.calendar(db,cmd,interrupted)['status'],'unknown')
            inventory(self.snapshot)
            self.assertEqual(calendar.reconcile(db,self.scope,self.origin['epoch'],
                lambda r:hermes.execute(private,r,provider,authority=db)),1)
            manifest=inventory(self.snapshot)
            self.assertEqual(manifest['tables']['pantheon/hestia/hestia.sqlite']['reported_busy'],1)
            self.assertNotIn('private-occurrence',json.dumps(manifest))
            db.execute('DELETE FROM reported_busy')
            with self.assertRaises(ValueError):
                inventory(self.snapshot)

    def test_recovery_preserves_unknown(self):
        manifest = inventory(self.snapshot)
        self.assertEqual(manifest['tables']['pantheon/hestia/hestia.sqlite']['purchases'],1)
        self.assertNotIn('private-version',json.dumps(manifest))
        restored = self.root / 'restored'
        shutil.copytree(self.snapshot,restored)
        verify(restored,manifest)
        with closing(state.open_store(restored/'pantheon/hestia')) as db:
            self.assertEqual(state.receipt(db,self.output)['status'],'unknown')
            self.assertNotEqual(state.claim(db,self.output),'claimed')
            grant = access.current(db,self.scope)
            self.assertTrue(grant['ownerPaused'])
            self.assertFalse(grant['calendarEnabled'])
            self.assertEqual(jobs.due(db,self.scope,202),[])
            access.controls(db,self.scope,owner_paused=False,calendar_enabled=False)
            self.assertEqual(jobs.due(db,self.scope,202),[])
            self.assertEqual(budget.totals(db,self.scope,{})['kopecks'],1700)
            self.assertEqual(memory.facts(db,self.scope)[0]['value'],'Томск')
            self.assertEqual(len(watches.polls(db,self.scope,202)),1)
            self.assertFalse(calendar.event(db,self.scope,self.ref)['fenced'])
        with closing(state.open_store(restored/'pantheon/hermes-calendar')) as db:
            self.assertEqual(db.execute('SELECT ref,etag FROM owned_events').fetchone(),(self.ref,'private-version'))

    def test_missing_stores_and_mixed_generations_block_sealing(self):
        path = self.private/'hestia.sqlite'
        path.chmod(0o644)
        with self.assertRaises(ValueError):
            inventory(self.snapshot)
        path.chmod(0o600)
        with closing(state.open_store(self.private)) as db:
            db.execute('UPDATE owned_events SET revision=revision+1')
        with self.assertRaises(ValueError):
            inventory(self.snapshot)
        path.unlink()
        with self.assertRaises(ValueError):
            inventory(self.snapshot)
        shutil.rmtree(self.snapshot/'pantheon')
        with self.assertRaises(ValueError):
            inventory(self.snapshot)

    def test_incomplete_reminders_are_not_a_backup(self):
        with closing(state.open_store(self.shared)) as db:
            db.execute('DELETE FROM reminder_plans')
        with self.assertRaises(ValueError):
            inventory(self.snapshot)

    def test_manual_reminder_missing_after_create_or_change_blocks_sealing(self):
        now = int(datetime.now(UTC).timestamp())
        with closing(state.open_store(self.shared)) as db:
            epoch = access.controls(db,self.scope,owner_paused=False,calendar_enabled=True)['epoch']
            def manual(op,message,revision=0,**args):
                cmd = dict(self.cmd('reminder.'+op,**args),revision=revision,
                           source=dict(self.origin,message=str(message),epoch=epoch))
                result = jobs.manual(db,cmd,now)
                self.assertEqual(result['status'],'ok')
                inventory(self.snapshot)
                return result['data']['ref']
            ref = manual('create',101,at=now+3600,text='ключи')
            self.assertEqual(manual('create',102,at=now+3600,text='ключи'),ref)
            for version in (1,2):
                if version==2:
                    manual('change',103,1,ref=ref,at=now+7200,text='зонт')
                for sql in ('DELETE FROM reminders','UPDATE reminders SET at=at+1',
                            'UPDATE reminders SET submitted=1'):
                    with self.subTest(version=version,sql=sql), tempfile.TemporaryDirectory() as temp:
                        copy = Path(temp)/'capture'
                        shutil.copytree(self.snapshot,copy)
                        with closing(state.open_store(copy/'pantheon/hestia')) as damaged:
                            self.assertEqual(damaged.execute(sql+' WHERE ref=?',(ref,)).rowcount,1)
                        with self.assertRaises(ValueError):
                            inventory(copy)
            manual('cancel',104,2,ref=ref)
            manual('create',105,at=now+100,text='истечёт')
            self.assertEqual(jobs.due(db,self.scope,now+86500),[])
            inventory(self.snapshot)

    def test_submitted_manual_job_cannot_return_to_the_queue(self):
        for sql,params in [('UPDATE reminders SET batch=NULL,submitted=0',()),
                           ('UPDATE reminders SET submitted=0',()),
                           ('DELETE FROM receipts WHERE identity=?',(state._keys(self.batch)[0],)),
                           ('DELETE FROM receipts WHERE identity=?',(state._keys(self.output)[0],))]:
            with self.subTest(sql=sql), tempfile.TemporaryDirectory() as temp:
                copy = Path(temp)/'capture'
                shutil.copytree(self.snapshot,copy)
                with closing(state.open_store(copy/'pantheon/hestia')) as db:
                    self.assertEqual(db.execute(sql,params).rowcount,1)
                with self.assertRaises(ValueError):
                    inventory(copy)

    def test_watch_comparison_evidence_is_required(self):
        with closing(state.open_store(self.shared)) as db:
            self.assertEqual(watches.polls(db,self.scope,210),[])
            access.controls(db,self.scope,owner_paused=False,calendar_enabled=False)
            poll,=watches.polls(db,self.scope,210)
            observation=dict(rule=self.rule,value=100,proof='price',available=True,asOf=210,url='https://example.org/ticket')
            self.assertEqual(watches.observe_watch(db,poll['source'],observation,211)['status'],'ok')
        inventory(self.snapshot)
        for sql in ["UPDATE watches SET rule='{}'",'UPDATE watches SET observation=NULL','ALTER TABLE watches DROP COLUMN observation',
                    'ALTER TABLE reminders DROP COLUMN authority']:
            with self.subTest(sql=sql), tempfile.TemporaryDirectory() as temp:
                copy=Path(temp)/'capture'
                shutil.copytree(self.snapshot,copy)
                with closing(state.open_store(copy/'pantheon/hestia')) as db:
                    db.execute(sql)
                with self.assertRaises(ValueError):
                    inventory(copy)

    def test_loss_of_other_acknowledged_records_blocks_sealing(self):
        for table in ('facts','purchases','watches'):
            with self.subTest(table=table), tempfile.TemporaryDirectory() as temp:
                copy = Path(temp)/'capture'
                shutil.copytree(self.snapshot,copy)
                with closing(state.open_store(copy/'pantheon/hestia')) as db:
                    self.assertEqual(db.execute('DELETE FROM '+table).rowcount,1)
                with self.assertRaises(ValueError):
                    inventory(copy)

    def test_snapshot_preserves_permissions_destinations_and_private_mapping(self):
        with closing(state.open_store(self.shared)) as db:
            access.begin_check(db,self.scope)
            epoch = access.controls(db,self.scope,owner_paused=False,calendar_enabled=True)['epoch']
            parent, = db.execute('SELECT ref FROM facts').fetchone()
            summary = self.cmd('memory.add',kind='summary',subject='both',value='Сибирь',
                               parents=[dict(ref=parent,revision=1)])
            summary.update(source=dict(self.origin,message='112',epoch=epoch))
            self.assertEqual(memory.remember(db,summary)['status'],'ok')
            idea = dict(topic='general',subject='cinema',occasion='premiere',reason='release',text='кино',expires=500)
            self.assertTrue(watches.suggest(db,self.scope,idea,400))
            access.controls(db,self.scope,owner_paused=True,calendar_enabled=False)
        inventory(self.snapshot)
        for directory,sql in [(self.shared,'UPDATE forum_access SET paused=0,calendar=1'),
                              (self.shared,'DELETE FROM derived'),
                              (self.shared,'DELETE FROM initiatives'),
                              (self.shared,'DELETE FROM roster_checks'),
                              (self.shared,'UPDATE reminder_plans SET offsets=\'[]\''),
                              (self.shared,"UPDATE reminder_batches SET topic='777'"),
                              (self.shared,'DELETE FROM reminder_batches'),
                              (self.shared,'UPDATE topics SET opened=0'),
                              (self.private,"UPDATE fixed_calendar SET path='other'"),
                              (self.private,"UPDATE owned_events SET provider_id='other'")]:
            with self.subTest(sql=sql), tempfile.TemporaryDirectory() as temp:
                copy = Path(temp)/'capture'
                shutil.copytree(self.snapshot,copy)
                with closing(state.open_store(copy/directory.relative_to(self.snapshot))) as db:
                    self.assertEqual(db.execute(sql).rowcount,1)
                with self.assertRaises(ValueError):
                    inventory(copy)
        with closing(state.open_store(self.shared)) as db:
            epoch = access.controls(db,self.scope,owner_paused=False,calendar_enabled=True)['epoch']
            forget = dict(self.cmd('memory.forget',ref=parent),revision=1,
                          source=dict(self.origin,message='113',epoch=epoch))
            self.assertEqual(memory.remember(db,forget)['status'],'ok')
            self.assertEqual(memory.facts(db,self.scope),[])
            inventory(self.snapshot)

    def test_explicit_forgetting_deletion_and_watch_stop_are_recoverable(self):
        with closing(state.open_store(self.shared)) as db:
            epoch = access.controls(db,self.scope,owner_paused=False,calendar_enabled=True)['epoch']
            for table,op,apply in [('facts','memory.forget',memory.remember),
                                   ('purchases','budget.delete',budget.record_purchase),
                                   ('watches','watch.stop',lambda db,cmd:watches.manage(db,cmd,300))]:
                ref, = db.execute('SELECT ref FROM '+table).fetchone()
                cmd = dict(self.cmd(op,ref=ref),revision=1,source=dict(self.origin,message='111',epoch=epoch))
                self.assertEqual(apply(db,cmd)['status'],'ok')
                inventory(self.snapshot)
            self.assertEqual(db.execute('DELETE FROM forgotten').rowcount,1)
            with self.assertRaises(ValueError):
                inventory(self.snapshot)

    def move(self,db,start):
        epoch = access.controls(db,self.scope,owner_paused=False,calendar_enabled=True)['epoch']
        cmd = self.cmd('calendar.move',ref=self.ref,start=start,end=start+600,zone='Asia/Tomsk')
        return dict(cmd,revision=1,source=dict(self.origin,message='102',epoch=epoch))

    def test_move_lost_before_hermes_must_not_leave_an_orphan_fence(self):
        with closing(state.open_store(self.shared)) as db:
            move = self.move(db,600)
            self.assertEqual(calendar._reserve(db,move,'move')['ref'],self.ref)
            inventory(self.snapshot)
            db.execute('DELETE FROM calendar_requests')
            self.assertEqual(calendar.reconcile(db,self.scope,move['source']['epoch'],self.fail),0)
            self.assertEqual(state.receipt(db,move)['status'],'unknown')
            with self.assertRaises(ValueError):
                inventory(self.snapshot)
            self.assertTrue(calendar.event(db,self.scope,self.ref)['fenced'])

    def test_creation_lost_before_hermes_is_not_an_unknown_telegram_part(self):
        with closing(state.open_store(self.shared)) as db, closing(state.open_store(self.private)) as private:
            epoch = access.controls(db,self.scope,owner_paused=False,calendar_enabled=True)['epoch']
            create = self.cmd('calendar.create',title='ужин',kind='restaurant',start=700,end=800,zone='Asia/Tomsk')
            create['source'] = dict(self.origin,message='103',epoch=epoch)
            request = calendar._reserve(db,create,'create')
            inventory(self.snapshot)
            def readback(request):
                self.assertTrue(request['reconcile'])
                return hermes.execute(private,request,hermes.GoogleCalendar('fixture',self.fail),authority=db)
            self.assertEqual(calendar.reconcile(db,self.scope,epoch,readback),0)
            self.assertEqual(private.execute('SELECT count(*) FROM writes').fetchone(),(0,))
            self.assertEqual(state.receipt(db,create)['status'],'unknown')
            self.assertEqual(state.receipt(db,self.output)['status'],'unknown')
            db.execute('UPDATE calendar_requests SET ref=?',('a'*32,))
            with self.assertRaises(ValueError):
                inventory(self.snapshot)
            db.execute('UPDATE calendar_requests SET ref=?',(request['ref'],))
            self.assertEqual(db.execute('DELETE FROM calendar_requests WHERE identity=?',
                                        (state._keys(create)[0],)).rowcount,1)
            with self.assertRaises(ValueError):
                inventory(self.snapshot)

    def future_cinema(self,db,now):
        move = self.move(db,now+9000)
        provider = hermes.GoogleCalendar('fixture',self.google)
        with closing(state.open_store(self.private)) as private, patch('time.time',return_value=now):
            outcome = calendar.calendar(db,move,lambda r:hermes.execute(private,r,provider,authority=db))
        self.assertEqual(outcome['status'],'ok')
        return move['source']

    def test_future_job_required_even_when_plan_and_event_match(self):
        now = int(datetime.now(UTC).timestamp())
        with closing(state.open_store(self.shared)) as db:
            self.future_cinema(db,now)
            inventory(self.snapshot)
        for mutation in ('DELETE FROM reminders','UPDATE reminders SET submitted=1',
                         'UPDATE reminders SET revision=1','UPDATE reminders SET at=at+1',
                         'UPDATE reminders SET expires=at',"UPDATE reminders SET topic='77'"):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as temp:
                copy = Path(temp)/'capture'
                shutil.copytree(self.snapshot,copy)
                with closing(state.open_store(copy/'pantheon/hestia')) as db:
                    self.assertEqual(db.execute(mutation+' WHERE plan=?',(self.ref,)).rowcount,1)
                with self.assertRaises(ValueError):
                    inventory(copy)

    def test_restored_move_retimes_one_manual_after_original_deadline(self):
        self.restored_move([-1700],explicit=True)

    def test_restored_inherited_move_resolves_manual_at_agreed_deadline(self):
        self.restored_move([-1,0,300],explicit=False)

    def restored_move(self,deltas,*,explicit):
        now=1800000000
        with closing(state.open_store(self.shared)) as db, closing(state.open_store(self.private)) as private:
            move=self.move(db,now+9000)
            move['args']['originalAt']=now+3600
            if explicit:
                move['args']['reminder']=dict(offset=3600)
            src=move['source']
            manual=dict(self.cmd('reminder.create',at=now+3600,text='кино'),source=dict(src,message='103'))
            original=jobs.manual(db,manual,now)['data']['ref']
            outcomes=[]
            def dropped(request):
                outcomes.append(hermes.execute(private,request,hermes.GoogleCalendar('fixture',self.google),authority=db))
                raise TimeoutError()
            with patch('time.time',return_value=now):
                self.assertEqual(calendar.calendar(db,move,dropped)['status'],'unknown')
            self.assertEqual(outcomes,[dict(status='ok',data=dict(ref=self.ref,revision=2))])
        manifest=inventory(self.snapshot)
        for delta in deltas:
            with self.subTest(delta=delta):
                restored=self.root/f'restored-{delta}'
                shutil.copytree(self.snapshot,restored)
                verify(restored,manifest)
                when=now+5400+delta
                with closing(state.open_store(restored/'pantheon/hestia')) as db, \
                     closing(state.open_store(restored/'pantheon/hermes-calendar')) as private, \
                     patch('time.time',return_value=when):
                    self.assertEqual(jobs.due(db,self.scope,when),[])
                    inventory(restored)
                    readback=lambda request:hermes.execute(private,request,hermes.GoogleCalendar('fixture',self.fail),authority=db)
                    self.assertEqual(calendar.reconcile(db,self.scope,src['epoch'],readback),1)
                    self.assertEqual(calendar.reconcile(db,self.scope,src['epoch'],self.fail),0)
                    event=calendar.event(db,self.scope,self.ref)
                    self.assertNotIn('originalAt',event)
                    self.assertEqual('reminder' in event,explicit)
                    notice,=jobs.due(db,self.scope,when)
                    inventory(restored)
                    if delta>=0:
                        self.assertIn('уже прошло',notice['text'])
                        self.assertEqual(db.execute('SELECT ref FROM reminders WHERE ref=? OR plan=?',
                                                    (original,self.ref)).fetchall(),[])
                        continue
                    self.assertEqual(db.execute('SELECT ref,at,revision,submitted FROM reminders WHERE plan=?',(self.ref,)).fetchall(),
                                     [(original,now+5400,2,0)])
                    self.assertIn('Напоминание назначено',notice['text'])
                    db.execute('UPDATE reminders SET at=at-1800 WHERE ref=?',(original,))
                    with self.assertRaises(ValueError):
                        inventory(restored)

    def test_trusted_event_projects_only_the_current_single_rule(self):
        with closing(state.open_store(self.shared)) as db, closing(state.open_store(self.private)) as private:
            move=self.move(db,9000)
            src=move['source']
            self.assertTrue(bridge.dispatch(db,self.scope,dict(action='admit',source=src)))
            def effective():
                request=dict(action='event',source=src,ref=self.ref)
                return bridge.dispatch(db,self.scope,request)['effectiveReminder']
            self.assertEqual(effective(),dict(offset=3600))
            move['args']['reminder']=dict(at=7200)
            provider=hermes.GoogleCalendar('fixture',self.google)
            self.assertEqual(calendar.calendar(db,move,lambda r:hermes.execute(private,r,provider,authority=db))['status'],'ok')
            self.assertEqual(effective(),dict(at=7200))
            for version,(offsets,expected) in enumerate([([],None),([60,120],None),([90,90],dict(offset=90))],2):
                cmd=self.cmd('reminder.rules',ref=self.ref,offsets=offsets)
                cmd.update(source=dict(src,message=str(200+version)),revision=version)
                self.assertEqual(jobs.manual(db,cmd,100)['status'],'ok')
                self.assertEqual(effective(),expected)
            item,=bridge.listing(db,self.scope,src,'calendar.list',{},100)['data']['items']
            self.assertEqual(item['reminder'],dict(at=7200))
            self.assertNotIn('effectiveReminder',item)
            self.assertNotIn('effectiveReminder',calendar.event(db,self.scope,self.ref))
            inventory(self.snapshot)

    def test_missed_unexpired_job_required_but_not_past_offsets_or_disabled_jobs(self):
        now = int(datetime.now(UTC).timestamp())
        with closing(state.open_store(self.shared)) as db:
            source = self.future_cinema(db,now-6000)
            def rules(version,offsets):
                cmd = self.cmd('reminder.rules',ref=self.ref,offsets=offsets)
                cmd.update(source=dict(source,message=str(200+version)),revision=version)
                self.assertEqual(jobs.manual(db,cmd,now)['status'],'ok')
                inventory(self.snapshot)
            inventory(self.snapshot)
            damaged = self.root/'missed'
            shutil.copytree(self.snapshot,damaged)
            with closing(state.open_store(damaged/'pantheon/hestia')) as other:
                self.assertEqual(other.execute('DELETE FROM reminders WHERE plan=?',(self.ref,)).rowcount,1)
            with self.assertRaises(ValueError):
                inventory(damaged)
            rules(2,[3600,1200,1200])
            self.assertEqual(db.execute('SELECT at FROM reminders WHERE plan=?',(self.ref,)).fetchall(),[(now+1800,)])
            rules(3,[])
            self.assertEqual(jobs.due(db,self.scope,now+1800),[])

    def test_submitted_calendar_job_needs_receipt_until_expiry(self):
        now = int(datetime.now(UTC).timestamp())
        with closing(state.open_store(self.shared)) as db:
            self.future_cinema(db,now-6000)
            job, = jobs.due(db,self.scope,now)
            cmd = dict(self.cmd('output',topic='general',part=dict(kind='text',text=job['text'])),
                       source=job['source'],item='part:0')
            state.claim(db,cmd)
            with state.write(db):
                state.submit_in_transaction(db,cmd)
                self.assertTrue(jobs.submit(db,job['source'],now))
            inventory(self.snapshot)
            self.assertEqual(jobs.due(db,self.scope,now),[])
            db.execute('DELETE FROM receipts WHERE identity=?',(state._keys(cmd)[0],))
            with self.assertRaises(ValueError):
                inventory(self.snapshot)

    def test_revocation_after_claim_keeps_unsubmitted_reminder_for_digest(self):
        now = int(datetime.now(UTC).timestamp())
        with closing(state.open_store(self.shared)) as db:
            self.future_cinema(db,now-6000)
            job, = jobs.due(db,self.scope,now)
            cmd = dict(self.cmd('output',topic='general',part=dict(kind='text',text=job['text'])),
                       source=job['source'],item='part:0')
            state.claim(db,cmd)
            access.controls(db,self.scope,owner_paused=True,calendar_enabled=True)
            state.settle(db,cmd,calendar.result('denied'))
            inventory(self.snapshot)
            access.controls(db,self.scope,owner_paused=False,calendar_enabled=True)
            new, = jobs.due(db,self.scope,now)
            self.assertNotEqual(new['source']['job'],job['source']['job'])
            self.assertEqual(new['text'],job['text'])
            with patch('time.time',return_value=now+3000):
                self.assertEqual(jobs.due(db,self.scope,now+3000),[])
                inventory(self.snapshot)

    def test_external_change_keeps_a_settled_conflict_fenced(self):
        with closing(state.open_store(self.shared)) as db, closing(state.open_store(self.private)) as private:
            self.event['etag'] = 'external'
            provider = hermes.GoogleCalendar('fixture',self.google)
            result = calendar.calendar(db,self.move(db,600),lambda r:hermes.execute(private,r,provider,authority=db))
            self.assertEqual(result['status'],'conflict')
            self.assertTrue(calendar.event(db,self.scope,self.ref)['fenced'])
            inventory(self.snapshot)
            private.execute('DELETE FROM receipts WHERE identity=?',db.execute('SELECT fence FROM shared_events').fetchone())
            with self.assertRaises(ValueError):
                inventory(self.snapshot)

    def test_missing_ownership_receipts_and_divergent_cancellation_block_sealing(self):
        with closing(state.open_store(self.private)) as db:
            db.execute('UPDATE owned_events SET cancelled=1')
            with self.assertRaises(ValueError):
                inventory(self.snapshot)
            db.execute('UPDATE owned_events SET cancelled=0')
            db.execute('DELETE FROM receipts')
            with self.assertRaises(ValueError):
                inventory(self.snapshot)

    def test_missing_shared_receipt_blocks_sealing(self):
        with closing(state.open_store(self.shared)) as db:
            db.execute('DELETE FROM receipts WHERE outcome LIKE ?',('%'+self.ref+'%',))
        with self.assertRaises(ValueError):
            inventory(self.snapshot)

    def test_inflight_write_requires_both_receipts_mapping_and_fence(self):
        with closing(state.open_store(self.shared)) as db, closing(state.open_store(self.private)) as private:
            epoch = access.controls(db,self.scope,owner_paused=False,calendar_enabled=True)['epoch']
            move = self.cmd('calendar.move',ref=self.ref,start=600,end=700,zone='Asia/Tomsk')
            move.update(revision=1,source=dict(self.origin,message='102',epoch=epoch))
            def lost_reply(method,*args):
                reply = self.google(method,*args)
                if method=='PATCH':
                    raise TimeoutError
                return reply
            provider = hermes.GoogleCalendar('fixture',lost_reply)
            outcome = calendar.calendar(db,move,lambda r:hermes.execute(private,r,provider,authority=db))
            self.assertEqual(outcome['status'],'unknown')
            inventory(self.snapshot)
        for directory, sql in [(self.shared,'UPDATE shared_events SET fence=NULL'),
                               (self.shared,"UPDATE calendar_requests SET pending=json_set(pending,'$.args.end',800)"),
                               (self.private,'DELETE FROM writes'),
                               (self.private,"UPDATE writes SET marker='other'"),
                               (self.shared,"UPDATE calendar_requests SET capability='other'"),
                               (self.private,"DELETE FROM receipts WHERE phase='submitted'"),
                               (self.private,"UPDATE receipts SET calendar_ref='unrelated' WHERE phase='submitted'"),
                               (self.private,"UPDATE writes SET provider_id='unrelated'")]:
            with self.subTest(sql=sql), tempfile.TemporaryDirectory() as temp:
                copy = Path(temp)/'capture'
                shutil.copytree(self.snapshot,copy)
                with closing(state.open_store(copy/directory.relative_to(self.snapshot))) as damaged:
                    damaged.execute(sql)
                with self.assertRaises(ValueError):
                    inventory(copy)

    def test_before_first_booking_is_recoverable_without_a_provider_call(self):
        with closing(state.open_store(self.empty/'pantheon/hermes-calendar')) as private:
            hermes.prepare(private,hermes.GoogleCalendar('fixture',self.fail))
            with self.assertRaises(ValueError):
                hermes.prepare(private,hermes.GoogleCalendar('other',self.fail))
        self.assertEqual(inventory(self.empty)['tables']['pantheon/hermes-calendar/hestia.sqlite']['owned_events'],0)

    @unittest.skipUnless(shutil.which('restic'), 'restic required')
    def test_encrypted_restore_keeps_both_private_stores(self):
        from backup import backup, snapshots, restore
        capture = self.root/'sealed'
        capture.mkdir(mode=0o700)
        shutil.copytree(self.snapshot,capture/'state')
        manifest = inventory(self.snapshot)
        (capture/'manifest.json').write_text(json.dumps(manifest))
        password = self.root/'secret'
        password.write_text('fixture only')
        password.chmod(0o600)
        env = dict(PATH=os.environ['PATH'],HOME=str(self.root),RESTIC_REPOSITORY=str(self.root/'repo'),
                   RESTIC_PASSWORD_FILE=str(password))
        with patch.dict(os.environ,env,clear=True):
            subprocess.run(['restic','init','--quiet'],check=True)
            backup(capture,'shared-test',datetime.now(UTC))
            restore(snapshots('shared-test')[0]['id'],self.root/'restored')
        verify(self.root/'restored/state',manifest)

    def test_provider_commit_before_publication_is_recoverable(self):
        with closing(state.open_store(self.shared)) as db, closing(state.open_store(self.private)) as private:
            epoch = access.controls(db,self.scope,owner_paused=False,calendar_enabled=True)['epoch']
            move = self.cmd('calendar.move',ref=self.ref,start=600,end=700,zone='Asia/Tomsk')
            move['source'] = dict(self.origin,message='102',epoch=epoch)
            move['revision'] = 1
            def interrupted(request):
                outcome = hermes.execute(private,request,hermes.GoogleCalendar('fixture',self.google),authority=db)
                self.assertEqual(outcome['status'],'ok')
                raise TimeoutError
            self.assertEqual(calendar.calendar(db,move,interrupted)['status'],'unknown')
            self.assertEqual(private.execute('SELECT revision FROM owned_events').fetchone(),(2,))
        restored = self.root/'restored'
        manifest = inventory(self.snapshot)
        shutil.copytree(self.snapshot,restored)
        verify(restored,manifest)
        with closing(state.open_store(restored/'pantheon/hestia')) as db, \
             closing(state.open_store(restored/'pantheon/hermes-calendar')) as private:
            def readback(request):
                self.assertTrue(request['reconcile'])
                return hermes.execute(private,request,hermes.GoogleCalendar('fixture',self.fail),authority=db)
            self.assertEqual(calendar.reconcile(db,self.scope,epoch,readback),1)
            self.assertEqual(calendar.event(db,self.scope,self.ref)['revision'],2)
            self.assertEqual(calendar.reconcile(db,self.scope,epoch,self.fail),0)
        with closing(state.open_store(self.private)) as private:
            private.execute("UPDATE receipts SET calendar_ref='unrelated' WHERE identity=?",(state._keys(move)[0],))
            with self.assertRaises(ValueError):
                inventory(self.snapshot)
            private.execute('UPDATE receipts SET calendar_ref=? WHERE identity=?',(self.ref,state._keys(move)[0]))
            private.execute('DELETE FROM receipts')
        with self.assertRaises(ValueError):
            inventory(self.snapshot)
