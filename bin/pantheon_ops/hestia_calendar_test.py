from contextlib import closing
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs

import hestia_access as access
import hestia_memory as memory
from hestia_state import open_store
from hestia_calendar import calendar, event
import hestia_calendar
import hestia_availability as availability
import hestia_state as state
import hestia_jobs as jobs
import time
from hermes_calendar import execute
import hermes_calendar


class Provider:
    def __init__(self):
        self.events = {'private':dict(id='private',start=100,end=200,title='PRIVATE',etag='secret')}
        self.writes = []
        self.timeout = False
        self.observed = lambda: None

    def occupied(self, start, end):
        self.observed()
        return [e for e in self.events.values() if e['start'] < end and start < e['end'] and not e.get('cancelled')]

    def read(self, key):
        return self.events.get(key)

    def write(self, op, key, etag, marker, fields):
        old = self.events.get(key,{})
        if old.get('etag') != etag:
            raise RuntimeError('private conflict')
        self.writes.append(op)
        self.events[key] = dict(old,**fields,id=key,etag=str(len(self.writes)),marker=marker,cancelled=op=='cancel')
        if self.timeout:
            raise TimeoutError('PRIVATE')


class HermesCredentialTest(unittest.TestCase):
    def setUp(self):
        self.home=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(Path,'home',return_value=self.home))
        self.calls=[]
        self.reply={}
        test=self
        class Connection:
            def __init__(self,host,timeout): self.host=host
            def request(self,method,path,body=None,headers=None):
                test.calls.append((self.host,method,path,body,headers))
                self.status,self.data=test.reply[self.host].pop(0)
            def getresponse(self): return self
            def read(self,n): return json.dumps(self.data).encode()[:n]
            def close(self): pass
        self.enterContext(patch.object(hermes_calendar,'HTTPSConnection',Connection))
        self.mode=self.home/'.config/pantheon/hermes-calendar.token'
        self.auth=self.home/'.openclaw/credentials.google.token.json'
        self.client=self.home/'.openclaw/credentials.google.json'
        self.expired=dict(expiry_date=1,token_type='Bearer',access_token='expired',refresh_token='refresh')
        self.install(self.mode,'google-mcp:normal')
        self.install(self.auth,{'normal':self.expired})
        self.install(self.client,{'installed':dict(client_id='id',client_secret='private',token_uri='https://oauth2.googleapis.com/token')})
        self.google='www.googleapis.com'
        self.oauth='oauth2.googleapis.com'
        self.meta={'primary':True,'accessRole':'owner','id':'owner@example.org'}
        self.fresh={'access_token':'fresh','expires_in':3600,'token_type':'Bearer'}

    def install(self,path,value):
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(value if isinstance(value,str) else json.dumps(value))
        path.chmod(0o600)

    def test_expired_mcp_access_renews_once_before_reads_without_touching_mcp_files(self):
        saved=self.auth.read_bytes()
        self.reply={self.oauth:[(200,self.fresh)],self.google:[(200,self.meta),(200,{'items':[]}),(401,{}),(200,{})]}
        provider=hermes_calendar.google_provider(self.meta['id'])
        self.assertEqual(self.calls,[])
        self.assertEqual(list(provider.occupied(300,400)),[])
        with self.assertRaises(ValueError):provider.write('cancel','abcd','etag','marker',{})
        self.assertEqual([c[:3] for c in self.calls[:2]],[(self.oauth,'POST','/token'),(self.google,'GET',
            '/calendar/v3/users/me/calendarList/owner%40example.org?fields=id,primary,accessRole')])
        self.assertEqual(parse_qs(self.calls[0][3].decode()),{'refresh_token':['refresh'],'client_id':['id'],
            'client_secret':['private'],'grant_type':['refresh_token']})
        self.assertEqual([c[1] for c in self.calls],['POST','GET','GET','DELETE'])
        self.assertEqual(self.calls[-1][4]['If-Match'],'etag')
        self.assertTrue(all(c[4]['Authorization']=='Bearer fresh' for c in self.calls[1:]))
        self.assertEqual(self.auth.read_bytes(),saved)
        self.assertEqual(self.mode.read_text(),'google-mcp:normal')

    def test_account_replacement_or_refresh_failure_prevents_event_requests(self):
        for meta in [dict(self.meta,id='other'),dict(self.meta,accessRole='reader'),dict(self.meta,primary=False)]:
            self.calls.clear()
            self.install(self.auth,{'normal':dict(self.expired,expiry_date=int(time.time()+600)*1000,access_token='valid')})
            self.reply={self.google:[(200,meta)]}
            with self.assertRaises(ValueError):hermes_calendar.google_provider(self.meta['id']).read('abcd')
            self.assertEqual(len(self.calls),1)
            self.assertEqual(self.calls[0][4]['Authorization'],'Bearer valid')
        self.install(self.auth,{'normal':self.expired})
        for response in [(302,self.fresh),(400,{}),(200,dict(self.fresh,expires_in=1)),(200,dict(self.fresh,token_type='other'))]:
            self.calls.clear()
            self.reply={self.oauth:[response]}
            with self.assertRaises(ValueError):hermes_calendar.google_provider(self.meta['id']).read('abcd')
            self.assertEqual([c[0] for c in self.calls],[self.oauth])
        self.calls.clear()
        self.client.chmod(0o644)
        with self.assertRaises(ValueError):hermes_calendar.google_provider(self.meta['id']).read('abcd')
        self.assertFalse(self.calls)

    def test_external_bearer_is_still_supported(self):
        self.install(self.mode,'standalone')
        self.reply={self.google:[(200,{'items':[]})]}
        self.assertEqual(list(hermes_calendar.google_provider('fixed').occupied(300,400)),[])
        self.assertEqual(self.calls[0][4]['Authorization'],'Bearer standalone')


class CalendarTest(unittest.TestCase):
    def store(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        return self.enterContext(closing(open_store(path)))

    def setUp(self):
        self.db,self.private,self.provider = self.store(),self.store(),Provider()
        self.scope = dict(account='fixture',forum='-100111')
        access.configure(self.db,self.scope,pair=['123','456'],bot='789')
        access.observe(self.db,self.scope,dict(kind='snapshot',count=3,members=['123','456','789'],
                                             ticket=access.begin_check(self.db,self.scope)))
        self.origin = dict(self.scope,actor='123',message='12',update='21',topic='34',epoch=1)
        memory.topic(self.db,self.scope,'34',21,name='Еда',opened=True)
        self.create = self.cmd('create',12,0,start=300,end=400,title='Кино',zone='Asia/Tomsk',kind='cinema')

    def cmd(self, op, msg, revision, **args):
        return dict(v=1,source=dict(self.origin,message=str(msg)),op='calendar.'+op,item='plan',revision=revision,args=args)

    def hermes(self, request):
        return execute(self.private,request,self.provider,authority=self.db)

    def call(self, cmd):
        return calendar(self.db,cmd,self.hermes)

    def admitted(self, message, actor='123'):
        source=dict(self.origin,message=str(message),actor=actor)
        admission=dict(v=1,source=source,op='ingress',item='turn',revision=0,args={})
        with state.write(self.db):
            hestia_calendar.init(self.db)
            state.claim_in_transaction(self.db,admission)
            state.change(self.db,'topics','UPDATE topics SET sequence=?',(message,))
            state.settle_in_transaction(self.db,admission,state.outcome('ok'))
        return source

    def removal(self, message, actor='123', start=100):
        return dict(self.cmd('remove',message,0,start=start,end=None,zone='Asia/Tomsk',allDay=False,
                             date=int(time.time())),source=self.admitted(message,actor),item='first')

    def test_reported_time_is_speaker_owned_and_blocks_booking(self):
        now=int(time.time())
        start=now+7200
        args=dict(date=now,start=start,end=start+3600,zone='Asia/Tomsk')
        report=dict(v=1,op='availability.report',item='first',source=self.admitted(40,'456'),revision=0,args=args)
        saved=availability.apply(self.db,report,now)
        self.assertEqual(saved['status'],'ok')
        self.assertEqual(availability.apply(self.db,report,now),saved)
        clear=dict(report,op='availability.clear',source=self.admitted(41),revision=1,
                   args=dict(date=now,ref=saved['data']['ref']))
        self.assertEqual(availability.apply(self.db,clear,now)['status'],'conflict')
        cmd=self.cmd('busy',42,0,start=start-30,end=start+4000)
        data=hestia_calendar.availability_for(self.db,cmd,self.hermes)['data']
        self.assertEqual(data['busy'],[[start,start+3600]])
        self.assertEqual(data['ownerCalendar'],[])
        self.assertEqual(data['reported'],[dict(actor='456',start=start,end=start+3600)])
        create=dict(self.create,args=dict(self.create['args'],start=start,end=start+100))
        self.assertEqual(self.call(create)['status'],'clarify')
        self.assertEqual(self.provider.writes,[])
        self.assertEqual(availability.apply(self.db,dict(clear,source=self.admitted(43,'456')),now)['status'],'ok')
        self.assertEqual(hestia_calendar.availability_for(self.db,cmd,self.hermes)['data']['busy'],[])

    def test_remove_requires_owner_admission_unique_match_and_current_instruction(self):
        target=dict(id='private',etag='secret')
        self.provider.targets=lambda args:[target,target]
        self.assertEqual(self.call(self.removal(40,'456'))['status'],'denied')
        self.assertEqual(self.call(self.removal(41)),state.outcome('clarify',reason='ambiguous'))
        self.provider.targets=lambda args:[target]
        stale=self.removal(42)
        self.admitted(43)
        self.assertEqual(self.call(stale)['status'],'denied')
        self.assertEqual(self.provider.writes,[])

    def test_private_removal_reconciles_timeout_without_another_delete(self):
        cmd=self.removal(40)
        self.provider.targets=lambda args:[dict(id='private',etag='secret')]
        self.provider.timeout=True
        self.assertEqual(self.call(cmd)['status'],'unknown')
        self.provider.targets=self.fail
        self.assertEqual(self.call(cmd),state.outcome('ok'))
        self.assertEqual(self.call(cmd),state.outcome('ok'))
        self.assertEqual(self.provider.writes,['cancel'])
        self.assertNotIn('secret','\n'.join(self.db.iterdump()))
        self.assertNotIn('PRIVATE','\n'.join(self.db.iterdump()))

    def test_owner_removal_of_shared_event_advances_its_revision(self):
        ref=self.call(self.create)['data']['ref']
        key,etag=self.private.execute('SELECT provider_id,etag FROM owned_events').fetchone()
        self.provider.targets=lambda args:[dict(id=key,etag=etag)]
        cmd=self.removal(40,start=300)
        self.assertEqual(self.call(cmd),state.outcome('ok',ref=ref,revision=2))
        self.assertTrue(event(self.db,self.scope,ref)['cancelled'])
        self.assertEqual(self.provider.writes,['create','cancel'])

    def test_expanded_instance_is_selected_without_deleting_its_master(self):
        item=dict(id='one',recurringEventId='master',etag='version',
                  start=dict(dateTime='2027-01-03T13:00:00Z'),end=dict(dateTime='2027-01-03T14:00:00Z'))
        def read(method,path,headers,data):
            self.assertEqual(method,'GET')
            self.assertIn('singleEvents=true',path)
            return dict(items=[item])
        provider=hermes_calendar.GoogleCalendar('fixture',read)
        args=dict(start=hermes_calendar._instant(item['start'],None),end=None,zone='UTC',allDay=False)
        self.assertEqual(provider.targets(args),[dict(id='one',etag='version',marker=None)])
        item['recurrence']=['RRULE:FREQ=DAILY']
        with self.assertRaises(ValueError):
            provider.targets(args)

    def test_no_direct_calendar_authority(self):
        for request in [self.create,dict(command=self.create,reconcile=False)]:
            self.assertEqual(execute(self.private,request,self.provider,authority=self.db)['status'],'denied')
        self.assertEqual(self.provider.writes,[])

    def test_uncertain_move_cannot_be_submitted_again(self):
        ref=self.call(self.create)['data']['ref']
        move=self.cmd('move',13,1,ref=ref,start=310,end=410,zone='Asia/Tomsk')
        def drop(*args):
            self.provider.writes.append('move')
            raise TimeoutError()
        self.provider.write=drop
        for _ in range(2):
            self.assertEqual(self.call(move)['status'],'unknown')
        self.assertTrue(event(self.db,self.scope,ref)['fenced'])
        self.assertEqual(self.provider.writes,['create','move'])

    def test_busy_projection(self):
        result = self.call(self.cmd('busy',11,0,start=50,end=250))
        self.assertEqual(result,{'status':'ok','data':{'busy':[[100,200]]}})
        self.assertNotIn('PRIVATE','\n'.join(self.db.iterdump()))
        self.assertEqual(self.call(self.cmd('busy',13,0,start=120,end=150))['data'],{'busy':[[120,150]]})
        self.assertEqual(self.provider.writes,[])

    def test_checked_conflict_merges_and_clips_private_and_pending_ranges(self):
        with patch.object(self.provider,'write',side_effect=TimeoutError):
            self.assertEqual(self.call(self.create)['status'],'unknown')
        self.provider.events.update(late=dict(id='late',start=86500,end=99999,title='PRIVATE'),
                                    bridge=dict(id='bridge',start=190,end=300,etag='secret'))
        blocked=self.cmd('create',13,0,**dict(self.create['args'],start=150,end=250))
        with patch.object(self.provider,'occupied',wraps=self.provider.occupied) as scan:
            answer=self.call(blocked)
            scan.assert_called_once_with(150,86650)
            self.assertEqual(self.call(blocked),answer)
            self.assertEqual(scan.call_count,1)
        self.assertEqual(answer,dict(status='clarify',data=dict(start=150,end=86650,busy=[[150,400],[86500,86650]])))
        self.assertEqual(self.call(self.cmd('busy',14,0,start=300,end=320))['data'],dict(busy=[[300,320]]))
        self.assertNotIn('PRIVATE','\n'.join(self.db.iterdump()))

    def test_conflict_horizon_is_capped_and_excess_ranges_never_truncated(self):
        end=253402300799
        self.provider.events['private'].update(start=end-90,end=end+40)
        cmd=self.cmd('create',15,0,**dict(self.create['args'],start=end-100,end=end-30))
        self.assertEqual(self.call(cmd)['data'],dict(start=end-100,end=end,busy=[[end-90,end]]))
        self.provider.occupied=lambda start,end: (
            dict(id=str(i),start=start+2*i,end=start+2*i+1) for i in range(hestia_calendar.MAX_BUSY+1))
        self.assertEqual(self.call(self.create),dict(status='clarify',data={}))
        self.assertEqual(self.provider.writes,[])

    def test_move_conflict_excludes_only_its_own_event_and_rechecks(self):
        ref=self.call(self.create)['data']['ref']
        move=self.cmd('move',13,1,ref=ref,start=150,end=350,zone='Asia/Tomsk')
        self.assertEqual(self.call(move),dict(status='clarify',data=dict(start=150,end=86750,busy=[[150,200]])))
        self.assertFalse(event(self.db,self.scope,ref)['fenced'])
        self.provider.events['new']=dict(id='new',start=220,end=240,title='PRIVATE')
        next_move=self.cmd('move',14,1,**dict(move['args'],start=200,end=400))
        self.assertEqual(self.call(next_move)['data']['busy'],[[220,240]])
        self.assertEqual(self.provider.writes,['create'])

    def test_unverified_or_incomplete_conflict_never_offers_a_window(self):
        good=dict(start=300,end=86800,busy=[[300,320]],title='PRIVATE')
        for i,invalid in enumerate([{},dict(good,start=299),dict(good,end=86799),
                *(dict(good,busy=b) for b in ([],[[400,420]],[[300,False]],[[310,320,330]],
                    [[300,330],[330,350]],[[300,350],[310,340]],[[300,86801]],[[299,310]]))]):
            cmd=self.cmd('create',30+i,0,**self.create['args'])
            self.assertEqual(calendar(self.db,cmd,lambda _:dict(status='clarify',data=invalid)),
                             dict(status='clarify',data={}))
        self.assertEqual(calendar(self.db,self.create,lambda _:dict(status='clarify',data=good)),
                         dict(status='clarify',data=dict(start=300,end=86800,busy=[[300,320]])))
        self.assertNotIn('PRIVATE','\n'.join(self.db.iterdump()))
        def incomplete(start,end):
            yield dict(id='private',start=start,end=start+50)
            raise TimeoutError()
        self.provider.occupied=incomplete
        self.assertEqual(self.call(self.cmd('create',50,0,**self.create['args'])),dict(status='failed',data={}))
        self.assertEqual(self.provider.writes,[])

    def test_strict_reminder_envelope_and_private_provider_fields(self):
        for extra in [dict(reminder=v) for v in (None,{},[1],dict(offset=1,at=2),dict(at=True),
                dict(offset=True),dict(offset=-1),dict(offset=366*86400+1),dict(at=253402300800))]+[
                dict(kind='other',originalAt=10),dict(reminder=dict(at=20),originalAt=10),
                dict(reminder=dict(offset=60),originalAt=240),dict(reminder=dict(offset=60),originalAt=True)]:
            self.assertEqual(self.call(self.cmd('create',12,0,**dict(self.create['args'],**extra)))['status'],'denied')
        args=dict(self.create['args'],reminder=dict(offset=60),originalAt=180)
        result=self.call(self.cmd('create',12,0,**args))
        self.assertEqual(set(result['data']),{'ref','revision'})
        saved=event(self.db,self.scope,result['data']['ref'])
        self.assertEqual(saved['reminder'],dict(offset=60))
        self.assertNotIn('originalAt',saved)
        written=next(v for k,v in self.provider.events.items() if k!='private')
        self.assertFalse({'reminder','originalAt'} & written.keys())

    def test_default_alternative_reuses_original_manual_without_explicit_rule(self):
        now=jobs.local('2027-01-01T10:00')
        original=jobs.local('2027-01-01T17:00')
        start=jobs.local('2027-01-01T18:30')
        manual=dict(self.create,op='reminder.create',args=dict(at=original,text='Кино'))
        ref=jobs.manual(self.db,manual,now)['data']['ref']
        args=dict(self.create['args'],start=start,end=start+3600,originalAt=original)
        cmd=self.cmd('create',13,0,**args)
        with patch('hestia_jobs.time.time',return_value=now):
            saved=self.call(cmd)
            self.assertEqual(saved['status'],'ok')
            self.assertEqual(self.call(cmd),saved)
        plan=saved['data']['ref']
        self.assertFalse({'originalAt','reminder'} & event(self.db,self.scope,plan).keys())
        row,=jobs.manual(self.db,dict(manual,op='reminder.list',args={}),now)['data']['items']
        self.assertEqual((row['ref'],row['plan'],row['at']),(ref,plan,original+1800))
        self.assertEqual(self.provider.writes,['create'])

    def test_default_original_time_requires_a_single_offset_and_earlier_instant(self):
        base=dict(self.create['args'],start=10000,end=11000)
        for kind,offset in [('cinema',3600),('restaurant',7200),('task',0)]:
            args=dict(base,kind=kind,originalAt=10000-offset)
            self.assertEqual(calendar(self.db,self.cmd('create',12,0,**args),self.fail)['status'],'denied')
            args['originalAt']-=1
            with patch.object(hestia_calendar,'_jobs',side_effect=AssertionError):
                self.assertEqual(hestia_calendar.validate(self.cmd('create',12,0,**args)),'create')
        for kind in ('other','flight','birthday'):
            with self.assertRaises(ValueError):
                hestia_calendar.validate(self.cmd('create',12,0,**dict(base,kind=kind,originalAt=10)))

    def test_write_timeout_readback(self):
        self.provider.timeout = True
        self.assertEqual(self.call(self.create),{'status':'unknown','data':{}})
        created = self.call(self.create)
        self.assertEqual(created['status'],'ok')
        self.assertEqual(self.call(self.create),created)
        ref = created['data']['ref']
        self.assertEqual(set(created['data']),{'ref','revision'})
        self.assertNotIn(ref,self.provider.events)
        move = self.cmd('move',13,1,ref=ref,start=310,end=410,zone='Asia/Tomsk')
        move['source']['actor']='456'
        self.assertEqual(self.call(move)['status'],'unknown')
        self.assertTrue(event(self.db,self.scope,ref)['fenced'])
        self.assertEqual(self.call(self.cmd('cancel',14,1,ref=ref))['status'],'conflict')
        self.assertEqual(self.call(move)['data'],{'ref':ref,'revision':2})
        saved = event(self.db,self.scope,ref)
        self.assertFalse(saved['fenced'])
        self.assertEqual((saved['start'],saved['title'],saved['kind']),(310,'Кино','cinema'))
        self.assertEqual(self.provider.writes,['create','move'])

    def test_foreign_event_refused(self):
        self.assertEqual(self.call(self.cmd('cancel',13,1,ref='private'))['status'],'denied')
        self.assertEqual(self.call(dict(self.create,args=dict(self.create['args'],calendar='private')))['status'],'denied')
        self.assertEqual(self.call(dict(self.create,args=dict(self.create['args'],start=150)))['status'],'clarify')
        self.assertEqual(self.provider.writes,[])

    def test_cancel_revision(self):
        ref = self.call(self.create)['data']['ref']
        cancel = self.cmd('cancel',13,1,ref=ref)
        self.assertEqual(self.call(dict(cancel,revision=2))['status'],'conflict')
        self.assertEqual(self.call(cancel)['data'],{'ref':ref,'revision':2})
        self.assertEqual(self.call(cancel)['status'],'ok')
        self.assertEqual(self.call(self.cmd('cancel',14,2,ref=ref))['status'],'conflict')
        self.assertEqual(self.provider.writes,['create','cancel'])

    def test_external_change(self):
        ref = self.call(self.create)['data']['ref']
        next(e for k,e in self.provider.events.items() if k!='private')['etag']='external'
        self.assertEqual(self.call(self.cmd('cancel',13,1,ref=ref))['status'],'conflict')
        self.assertTrue(event(self.db,self.scope,ref)['fenced'])
        self.assertEqual(self.provider.writes,['create'])

    def test_revoke_after_conflict_check(self):
        self.provider.observed=lambda: access.controls(self.db,self.scope,owner_paused=False,calendar_enabled=False)
        self.assertEqual(self.call(self.create)['status'],'denied')
        self.assertEqual(self.call(self.cmd('busy',14,0,start=1,end=500))['status'],'denied')
        self.assertEqual(self.provider.writes,[])

    def test_google_adapter_fixed_calendar_pagination_and_conditional_writes(self):
        calls=[]
        def transport(method,path,headers,body):
            calls.append((method,path,headers,body))
            if method=='GET' and 'pageToken=' not in path:
                return {'items':[],'nextPageToken':'second'}
            return {'items':[dict(id='secret',etag='etag',summary='PRIVATE',
                start={'dateTime':'1970-01-01T00:01:40Z'},end={'dateTime':'1970-01-01T00:03:20Z'})]}
        provider=hermes_calendar.GoogleCalendar('owner@example.org',transport)
        self.provider=provider
        self.assertEqual(self.call(self.cmd('busy',11,0,start=50,end=250))['data'],{'busy':[[100,200]]})
        self.assertEqual(len(calls),2)
        fields=dict(start=300,end=400,zone='Asia/Tomsk')
        provider.write('create','abc',None,'marker',dict(fields,title='Кино'))
        provider.write('move','abc','etag','move',fields)
        provider.write('cancel','abc','etag2','cancel',{})
        self.assertTrue(all(path.startswith('/calendar/v3/calendars/owner%40example.org/events') for _,path,_,_ in calls))
        self.assertEqual(calls[2][3]['id'],'abc')
        self.assertEqual(calls[3][0],'PATCH')
        self.assertEqual(calls[3][2]['If-Match'],'etag')
        self.assertNotIn('summary',calls[3][3])
        self.assertEqual(calls[4][2]['If-Match'],'etag2')

    def test_restore_readback_does_not_repeat_a_timed_out_create(self):
        self.provider.timeout=True
        self.assertEqual(self.call(self.create)['status'],'unknown')
        outcome=self.call(dict(self.create,source=dict(self.origin,update='91')))
        self.assertEqual(outcome['status'],'ok')
        self.assertEqual(self.provider.writes,['create'])

    def test_incomplete_page_does_not_claim_a_free_slot(self):
        self.provider=hermes_calendar.GoogleCalendar('owner@example.org',lambda *args:{'error':'PRIVATE'})
        self.assertEqual(self.call(self.cmd('busy',11,0,start=50,end=250)),dict(status='unknown',data={}))

    def test_calendar_binding_cannot_change_between_calls(self):
        calls=[]
        def transport(method,path,headers,body):
            calls.append(path)
            return {'items':[]}
        self.provider=hermes_calendar.GoogleCalendar('owner@example.org',transport)
        self.assertEqual(self.call(self.cmd('busy',11,0,start=50,end=250))['status'],'ok')
        self.provider=hermes_calendar.GoogleCalendar('other@example.org',transport)
        self.assertEqual(self.call(self.cmd('busy',12,0,start=50,end=250))['status'],'denied')
        self.assertEqual(len(calls),1)

    def test_reconcile_after_lost_response_and_pause(self):
        ref=self.call(self.create)['data']['ref']
        move=self.cmd('move',13,1,ref=ref,start=310,end=410,zone='Asia/Tomsk')
        self.provider.timeout=True
        self.assertEqual(self.call(move)['status'],'unknown')
        for paused in [True,False]:
            access.controls(self.db,self.scope,owner_paused=paused,calendar_enabled=True)
            self.assertEqual(self.call(move)['status'],'denied')
        self.assertTrue(event(self.db,self.scope,ref)['fenced'])
        current=access.current(self.db,self.scope)
        self.assertEqual(hestia_calendar.reconcile(self.db,self.scope,current['epoch'],self.hermes),1)
        self.assertEqual(event(self.db,self.scope,ref)['revision'],2)
        self.assertEqual(self.provider.writes,['create','move'])

    def test_reconciled_changes_have_separate_current_topic_notices(self):
        self.provider.timeout=True
        self.create['args']['kind']='other'
        self.assertEqual(self.call(self.create)['status'],'unknown')
        self.assertEqual(hestia_calendar.reconcile(self.db,self.scope,1,self.hermes),1)
        ref=self.call(self.create)['data']['ref']
        def notice(verb):
            now=int(time.time())
            job,=jobs.due(self.db,self.scope,now)
            self.assertIn(verb,job['text'])
            self.assertIn('Кино',job['text'])
            self.assertNotIn(ref,job['text'])
            self.assertEqual(jobs.resolve(self.db,job['source'],now)['topic'],'34')
            return job['source']
        created=notice('добавлено')
        move=self.cmd('move',13,1,ref=ref,start=310,end=410,zone='Asia/Tomsk')
        self.assertEqual(self.call(move)['status'],'unknown')
        self.assertIsNone(jobs.resolve(self.db,created,int(time.time())))
        self.assertEqual(hestia_calendar.reconcile(self.db,self.scope,1,self.hermes),1)
        moved=notice('перенесено')
        self.assertEqual(self.call(self.cmd('cancel',14,2,ref=ref))['status'],'unknown')
        self.assertEqual(hestia_calendar.reconcile(self.db,self.scope,1,self.hermes),1)
        self.assertIsNone(jobs.resolve(self.db,moved,int(time.time())))
        cancelled=notice('отменено')
        access.controls(self.db,self.scope,owner_paused=False,calendar_enabled=False)
        self.assertIsNone(jobs.resolve(self.db,cancelled,int(time.time())))
        self.assertEqual(jobs.due(self.db,self.scope,int(time.time())),[])
        self.assertEqual(self.provider.writes,['create','move','cancel'])

    def test_reconcile_after_crash_before_hermes_must_not_write(self):
        self.assertEqual(calendar(self.db,self.create,lambda _:None)['status'],'unknown')
        self.assertEqual(hestia_calendar.reconcile(self.db,self.scope,1,self.hermes),0)
        self.assertEqual(self.provider.writes,[])

    def test_overlap_between_check_and_write(self):
        nested=[]
        def intercept():
            self.provider.observed=lambda:None
            other=dict(self.create,source=dict(self.origin,message='18',actor='456'))
            nested.append(self.call(other)['status'])
        self.provider.observed=intercept
        self.assertEqual(self.call(self.create)['status'],'ok')
        self.assertEqual(nested,['clarify'])
        self.assertEqual(self.provider.writes,['create'])

    def test_lost_read_before_submission_releases_fence(self):
        ref=self.call(self.create)['data']['ref']
        move=self.cmd('move',13,1,ref=ref,start=310,end=410,zone='Asia/Tomsk')
        def unavailable():
            raise TimeoutError('PRIVATE')
        self.provider.observed=unavailable
        self.assertEqual(self.call(move),dict(status='failed',data={}))
        self.assertFalse(event(self.db,self.scope,ref)['fenced'])
        self.assertEqual(self.provider.writes,['create'])

    def test_denied_reconciliation_does_not_settle_unknown(self):
        ref=self.call(self.create)['data']['ref']
        move=self.cmd('move',13,1,ref=ref,start=310,end=410,zone='Asia/Tomsk')
        self.provider.timeout=True
        self.assertEqual(self.call(move)['status'],'unknown')
        self.assertEqual(calendar(self.db,move,lambda _:dict(status='denied',data={}))['status'],'unknown')
        self.assertTrue(event(self.db,self.scope,ref)['fenced'])
        self.assertEqual(hestia_calendar.reconcile(self.db,self.scope,1,self.hermes),1)
        self.assertEqual(event(self.db,self.scope,ref)['start'],310)
        self.assertEqual(self.provider.writes,['create','move'])

    def test_google_cancel_readback_without_etag(self):
        item={}
        writes=[]
        def transport(method,path,headers,body):
            if method=='GET':
                return {'items':[]} if '?' in path else item.copy()
            writes.append(method)
            if method=='POST':
                item.update(body,etag='created')
            if method=='DELETE':
                key=item['id']
                item.clear()
                item.update(id=key,status='cancelled')
                raise TimeoutError()
        self.provider=hermes_calendar.GoogleCalendar('owner@example.org',transport)
        ref=self.call(self.create)['data']['ref']
        cancel=self.cmd('cancel',13,1,ref=ref)
        self.assertEqual(self.call(cancel)['status'],'unknown')
        self.assertEqual(self.call(cancel)['status'],'ok')
        self.assertTrue(event(self.db,self.scope,ref)['cancelled'])
        self.assertEqual(writes,['POST','DELETE'])
