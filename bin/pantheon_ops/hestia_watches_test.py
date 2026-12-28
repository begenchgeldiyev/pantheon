from contextlib import closing
from pathlib import Path
import tempfile
import unittest

import hestia_access as access
import hestia_memory as memory
import hestia_jobs as jobs
import hestia_watches as watches
from hestia_state import open_store


class WatchTest(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root=root
        self.db=self.enterContext(closing(open_store(root)))
        self.scope=dict(account='fixture',forum='-100111')
        access.configure(self.db,self.scope,pair=['123','456'],bot='789')
        access.observe(self.db,self.scope,dict(kind='snapshot',count=3,members=['123','456','789'],
                                               ticket=access.begin_check(self.db,self.scope)))
        self.src=dict(self.scope,actor='123',message='12',update='21',topic='34',epoch=1)
        memory.topic(self.db,self.scope,'34',21,name='Еда',opened=True)
        self.criteria=dict(kind='flights',subjects=['tomsk','colombo'],month='2027-01')
        self.cmd=dict(v=1,op='watch.start',source=self.src,revision=0,item='watch',
                      args=dict(criteria=self.criteria,threshold=50000,deadline=900000,cadence=3600,once=False))
        self.obs=dict(value=49000,url='https://example.org/flights')
        self.rule=dict(subject='tomsk-colombo',unit='flight',currency='RUB',party=2,terms='economy',host='example.org',maxAge=7200)
        self.obs.update(rule=self.rule,available=True,proof='price',asOf=100)

    def test_comparable_observation(self):
        rule=self.rule
        good=dict(self.obs,rule=rule,asOf=100,available=True,proof='price')
        self.assertTrue(watches.valid_rule('flights',rule))
        self.assertFalse(watches.valid_rule('flights',dict(rule,unit=[])))
        self.assertTrue(watches.comparable(good,rule,None,101))
        for field,value in dict(subject='other',terms='business',unit='stay',currency='USD',party=1,host='evil.org',maxAge=5).items():
            self.assertFalse(watches.comparable(dict(good,rule=dict(rule,**{field:value})),rule,None,101))
        for patch in [dict(asOf=99),dict(asOf=102),dict(asOf=True),dict(value=1.5),dict(available=1),dict(available=False),
                      dict(value=True),dict(value=0),dict(proof='free'),dict(value=1),dict(url='https://evil.org/'),
                      dict(url='https://example.org:443/'),dict(url='https://example.org/?url=https://evil.org'),dict(releasedAt=100)]:
            self.assertFalse(watches.comparable(dict(good,**patch),rule,good,101),patch)
        self.assertFalse(watches.comparable({k:v for k,v in good.items() if k!='value'},rule,None,101))
        self.assertFalse(watches.comparable(good,rule,None,7300))
        ticket=dict(rule,unit='ticket')
        self.assertTrue(watches.comparable(dict(good,rule=ticket,value=0,proof='free'),ticket,None,101))
        episode=dict(rule,unit='episode',currency=None,party=0)
        released=dict(good,rule=episode,value=4,proof='released',releasedAt=100)
        self.assertTrue(watches.comparable(released,episode,None,101))
        for patch in [dict(releasedAt=101),dict(proof='announced'),dict(asOf=101,value=3)]:
            self.assertFalse(watches.comparable(dict(released,**patch),episode,released,101))

    def start(self):
        return watches.manage(self.db,self.cmd,100,rule=self.rule)['data']

    def poll(self,now):
        rows=watches.polls(self.db,self.scope,now)
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['criteria'],self.criteria)
        self.assertEqual(rows[0]['rule'],self.rule)
        return rows[0]['source']

    def test_no_rebase_on_bad_quote(self):
        self.start()
        watches.observe_watch(self.db,self.poll(100),dict(self.obs,value=60000),101)
        before=self.db.execute('SELECT observation FROM watches').fetchone()
        wrong=dict(self.obs,rule=dict(self.rule,party=1),asOf=3701)
        watches.observe_watch(self.db,self.poll(3701),wrong,3702)
        self.assertEqual(self.db.execute('SELECT last_value,queued,failures FROM watches').fetchone(),(60000,None,1))
        self.assertEqual(self.db.execute('SELECT observation FROM watches').fetchone(),before)
        old=self.poll(11000)
        self.assertEqual(watches.observe_watch(self.db,old,dict(self.obs,asOf=11000),11120)['status'],'denied')
        fresh=self.poll(11120)
        memory.topic(self.db,self.scope,'34',22,name='Еда',opened=False)
        self.assertEqual(watches.observe_watch(self.db,fresh,dict(self.obs,asOf=11120),11121)['status'],'denied')

    def test_seller_layout_revision_is_bound_to_prices_only(self):
        self.rule['offerDigest']='a'*64
        self.assertIn('ref',self.start())
        ref=self.poll(100)
        other=dict(self.obs,rule=dict(self.rule,offerDigest='b'*64))
        self.assertEqual(watches.observe_watch(self.db,ref,other,101)['status'],'failed')
        self.assertFalse(watches.valid_rule('flights',dict(self.rule,offerDigest='')))
        self.assertFalse(watches.valid_rule('series',dict(self.rule,unit='episode',currency=None,party=0)))

    def test_slow_polls_lease_only_the_next_watch(self):
        first=self.start()['ref']
        self.cmd['source']=dict(self.src,message='13')
        second=watches.manage(self.db,self.cmd,101,rule=self.rule)['data']['ref']
        self.assertEqual(self.poll(102)['job'],first)
        self.assertEqual(self.poll(210)['job'],second)

    def test_free_concert_and_price_expiry(self):
        self.criteria.update(kind='concert')
        self.rule.update(unit='ticket',maxAge=60)
        self.start()
        result=watches.observe_watch(self.db,self.poll(100),dict(self.obs,value=0,proof='free'),101)
        self.assertTrue(result['data']['queued'])
        self.assertIn('бесплатно',jobs.due(self.db,self.scope,102)[0]['text'])
        self.assertEqual(jobs.due(self.db,self.scope,160),[])

    def test_released_series(self):
        self.criteria.update(kind='series')
        self.rule.update(unit='episode',currency=None,party=0)
        self.cmd['args']['threshold']=None
        self.start()
        for at,value,queued in [(100,3,False),(3701,4,True)]:
            obs=dict(self.obs,proof='released',releasedAt=at,asOf=at,value=value)
            self.assertEqual(watches.observe_watch(self.db,self.poll(at),obs,at+1)['data']['queued'],queued)
        self.assertIn('серия 4',jobs.due(self.db,self.scope,3703)[0]['text'])

    def test_first_threshold_once(self):
        ref=self.start()
        self.assertEqual(self.start(),ref)
        src=self.poll(100)
        for _ in range(2):
            watches.observe_watch(self.db,src,self.obs,101)
        ready,=jobs.due(self.db,self.scope,102)
        self.assertIn(self.obs['url'],ready['text'])
        self.assertEqual(jobs.resolve(self.db,ready['source'],102)['topic'],'34')
        watches.observe_watch(self.db,self.poll(3701),self.obs,3702)
        self.assertEqual(len(jobs.due(self.db,self.scope,3702)),1)
        stop=dict(self.cmd,op='watch.stop',revision=1,args=dict(ref=ref['ref']),
                  source=dict(self.src,actor='456',message='15'))
        self.assertEqual(watches.manage(self.db,stop,3703)['status'],'ok')
        self.assertIsNone(jobs.resolve(self.db,ready['source'],3704))
        self.assertEqual(watches.polls(self.db,self.scope,7400),[])

    def test_denied_commit_preserves_baseline_and_leaves_no_visible_alert(self):
        self.start()
        watches.observe_watch(self.db,self.poll(100),dict(self.obs,value=60000),101)
        source=self.poll(3701)
        observation=dict(self.obs,asOf=3701)
        with closing(open_store(self.root)) as reader:
            def refuse():
                self.assertEqual(reader.execute('SELECT last_value FROM watches').fetchone(),(60000,))
                self.assertEqual(reader.execute('SELECT count(*) FROM reminders').fetchone(),(0,))
                return False
            with self.assertRaises(PermissionError):
                watches.observe_watch(self.db,source,observation,3702,confirm=refuse,authority='a'*64)
        self.assertEqual(self.db.execute('SELECT last_value,lease FROM watches').fetchone(),(60000,3701))
        self.assertEqual(jobs.due(self.db,self.scope,3703),[])

    def test_price_generation_survives_restart_without_blocking_ordinary_reminders(self):
        self.start()
        reminder=dict(self.cmd,op='reminder.create',item='other',args=dict(at=101,text='чай'))
        self.assertEqual(jobs.manual(self.db,reminder,100)['status'],'ok')
        watches.observe_watch(self.db,self.poll(100),self.obs,101,authority='a'*64,confirm=lambda:True)
        listing=jobs.manual(self.db,dict(self.cmd,op='reminder.list',args={}),102)
        self.assertEqual([r['text'] for r in listing['data']['items']],['чай'])
        with closing(open_store(self.root)) as restarted:
            rows=jobs.due(restarted,self.scope,102)
            self.assertEqual(len(rows),2)
            self.assertEqual({r.get('authority'):'чай' in r['text'] for r in rows},{None:True,'a'*64:False})

    def test_resume_rechecks_prices_instead_of_sending_an_old_epoch_alongside_the_digest(self):
        self.start()
        reminder=dict(self.cmd,op='reminder.create',item='other',args=dict(at=101,text='чай'))
        self.assertEqual(jobs.manual(self.db,reminder,100)['status'],'ok')
        watches.observe_watch(self.db,self.poll(100),self.obs,101,authority='a'*64,confirm=lambda:True)
        self.assertEqual(len(jobs.due(self.db,self.scope,102)),2)
        for paused in (True,False):
            access.controls(self.db,self.scope,owner_paused=paused,calendar_enabled=True)
        self.assertEqual([r['text'] for r in jobs.due(self.db,self.scope,103)],['Напоминаю: чай'])
        watches.observe_watch(self.db,self.poll(3701),dict(self.obs,asOf=3701),3702,authority='b'*64,confirm=lambda:True)
        self.assertEqual([r.get('authority') for r in jobs.due(self.db,self.scope,3703) if '₽' in r['text']],['b'*64])

    def test_watch_backoff_and_expiry(self):
        self.start()
        watches.observe_watch(self.db,self.poll(100),{},101)
        self.assertEqual(jobs.due(self.db,self.scope,101),[])
        self.assertEqual(watches.polls(self.db,self.scope,3701),[])
        src=self.poll(800000)
        self.assertEqual(watches.polls(self.db,self.scope,800001),[])
        watches.observe_watch(self.db,src,dict(self.obs,value=60000),800002)
        self.assertEqual(watches.polls(self.db,self.scope,800003),[])
        self.assertEqual(watches.polls(self.db,self.scope,900000),[])
        self.assertEqual(jobs.due(self.db,self.scope,900001),[])

    def test_sent_price_not_repeated_and_outdated_offer_withdrawn(self):
        from hestia_state import write
        self.start()
        watches.observe_watch(self.db,self.poll(100),self.obs,101)
        ready,=jobs.due(self.db,self.scope,102)
        with write(self.db):
            self.assertTrue(jobs.submit(self.db,ready['source'],102))
        watches.observe_watch(self.db,self.poll(3701),self.obs,3702)
        self.assertEqual(jobs.due(self.db,self.scope,3703),[])
        for at,price in [(7400,55000),(11100,49000),(14800,48000)]:
            watches.observe_watch(self.db,self.poll(at),dict(self.obs,value=price,asOf=at),at+1)
        updated,=jobs.due(self.db,self.scope,14802)
        self.assertIn('48000',updated['text'])
        self.assertNotIn('49000',updated['text'])

    def test_zero_placeholder_is_not_a_free_flight(self):
        self.start()
        watches.observe_watch(self.db,self.poll(100),dict(self.obs,value=0),101)
        self.assertEqual(jobs.due(self.db,self.scope,102),[])

    def test_expiry_before_poll_restores_only_unsubmitted_alerts(self):
        from hestia_state import write
        self.start()
        watches.observe_watch(self.db,self.poll(100),self.obs,101)
        self.assertEqual(jobs.due(self.db,self.scope,3701),[])
        watches.observe_watch(self.db,self.poll(3701),self.obs,3702)
        ready=jobs.due(self.db,self.scope,3703)
        self.assertEqual(len(ready),1)
        with write(self.db):
            self.assertTrue(jobs.submit(self.db,ready[0]['source'],3703))
        self.assertEqual(jobs.due(self.db,self.scope,7302),[])
        watches.observe_watch(self.db,self.poll(7302),self.obs,7303)
        self.assertEqual(jobs.due(self.db,self.scope,7304),[])

    def test_unsubmitted_once_refreshes_after_expiry_and_restart(self):
        from hestia_state import write
        self.cmd['args']['once']=True
        self.rule.update(maxAge=60)
        self.start()
        watches.observe_watch(self.db,self.poll(100),self.obs,101)
        self.db.close()
        self.db=self.enterContext(closing(open_store(self.root)))
        self.assertEqual(jobs.due(self.db,self.scope,161),[])
        watches.observe_watch(self.db,self.poll(3701),dict(self.obs,asOf=3701),3702)
        ready,=jobs.due(self.db,self.scope,3703)
        with write(self.db):
            self.assertTrue(jobs.submit(self.db,ready['source'],3703))
        self.assertEqual(watches.polls(self.db,self.scope,7400),[])
        self.assertEqual(self.db.execute('SELECT stopped,announced,queued FROM watches').fetchone(),(1,'threshold',None))

    def test_terminal_goal_can_be_stopped_before_transport(self):
        self.cmd['args']['once']=True
        ref=self.start()
        watches.observe_watch(self.db,self.poll(100),self.obs,101)
        ready,=jobs.due(self.db,self.scope,102)
        self.assertEqual(watches.polls(self.db,self.scope,102),[])
        stop=dict(self.cmd,op='watch.stop',revision=1,args=dict(ref=ref['ref']),source=dict(self.src,message='13'))
        self.assertEqual(watches.manage(self.db,stop,103)['status'],'ok')
        self.assertIsNone(jobs.resolve(self.db,ready['source'],104))

    def test_edited_cadence_invalidates_previous_poll(self):
        ref=self.start()
        old=self.poll(100)
        change=dict(self.cmd,op='watch.change',args=dict(ref=ref['ref'],cadence=7200),revision=1,
                    source=dict(self.src,actor='456',message='13'))
        self.assertEqual(watches.manage(self.db,change,103)['status'],'ok')
        self.assertNotEqual(watches.observe_watch(self.db,old,self.obs,104)['status'],'ok')
        self.assertEqual(jobs.due(self.db,self.scope,105),[])
        self.assertEqual(watches.polls(self.db,self.scope,3700),[])
        self.assertEqual(self.poll(7400)['revision'],2)

    def test_edit_invalidates_already_batched_alert_before_submission(self):
        ref=self.start()
        watches.observe_watch(self.db,self.poll(100),self.obs,101)
        ready,=jobs.due(self.db,self.scope,102)
        change=dict(self.cmd,op='watch.change',args=dict(ref=ref['ref'],cadence=7200),revision=1,
                    source=dict(self.src,actor='456',message='13'))
        self.assertEqual(watches.manage(self.db,change,103)['status'],'ok')
        self.assertIsNone(jobs.resolve(self.db,ready['source'],104))
        self.assertEqual(jobs.due(self.db,self.scope,105),[])

    def test_initiative_at_night(self):
        now=18*3600  # 01:00 in Tomsk
        idea=dict(topic='34',subject='cinema',occasion='premiere',reason='release',text='Вышел фильм',expires=now+3600)
        for invalid in [dict(idea,reason='timer'),dict(idea,topic='98'),dict(idea,expires=now)]:
            self.assertFalse(watches.suggest(self.db,self.scope,invalid,now))
        self.assertTrue(watches.suggest(self.db,self.scope,idea,now))
        self.assertFalse(watches.suggest(self.db,self.scope,dict(idea,text='Новый фильм'),now+1))
        self.assertEqual(len(jobs.due(self.db,self.scope,now+1)),1)
        self.assertEqual(jobs.due(self.db,self.scope,now+3601),[])
