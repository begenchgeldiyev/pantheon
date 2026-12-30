from contextlib import closing
import json
from pathlib import Path
import tempfile
import unittest

import hestia_access as access
import hestia_budget as budget
import hestia_memory as memory
import hestia_state as state
from hestia_state import open_store


class BudgetTest(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db=self.enterContext(closing(open_store(self.root)))
        self.scope=dict(account='fixture',forum='-100111')
        access.configure(self.db,self.scope,pair=['123','456'],bot='789')
        access.observe(self.db,self.scope,dict(kind='snapshot',count=3,members=['123','456','789'],
                                              ticket=access.begin_check(self.db,self.scope)))
        self.src=dict(self.scope,actor='123',message='12',update='21',topic='34',epoch=1)
        memory.topic(self.db,self.scope,'34',21,name='Еда',opened=True)
        self.item=dict(completed=True,date='2026-12-10',currency='RUB',amount='15000',category='еда',
                       purpose='Ресторан',payer='456',trip='Шри-Ланка')

    def call(self,msg,op='add',revision=0,quote=None,actor='123',**args):
        command=dict(v=1,source=dict(self.src,message=str(msg),actor=actor),op='budget.'+op,
                     revision=revision,item='one',args=args)
        return budget.record_purchase(self.db,command,quote)

    def totals(self,**filters):
        return budget.totals(self.db,self.scope,filters)

    def purchase(self,ref):
        return self.db.execute('SELECT revision,details FROM purchases WHERE ref=?',(ref,)).fetchone()

    def test_two_tickets_later_gift_survives_restart_and_retries(self):
        ticket=dict(self.item,amount='1200',purpose='Билет')
        first=self.call(12,**dict(ticket,payer='123'))['data']['ref']
        second=self.call(13,actor='456',distinct=[first],**ticket)['data']['ref']
        paid={'123':120000,'456':120000}
        self.assertEqual(self.totals()['contributions'],paid)
        gift={'from':'123','amount':'1200'}
        result=self.call(14,'correct',1,ref=second,gift=gift)
        self.assertEqual(result['status'],'ok')
        self.db.close()
        self.db=self.enterContext(closing(open_store(self.root)))
        self.src['update']='22'
        self.assertEqual(self.call(14,'correct',1,ref=second,gift=gift),result)
        revision,raw=self.purchase(second)
        self.assertEqual(revision,2)
        self.assertEqual(json.loads(raw)['input']['gift'],gift)
        report=self.totals()
        self.assertEqual(report['kopecks'],240000)
        self.assertEqual(report['payers'],paid)
        self.assertEqual(report['contributions'],{'123':240000,'456':0})
        self.assertEqual(self.totals(payer='456')['contributions'],{'123':120000,'456':0})
        self.assertEqual(self.totals(payer='123')['contributions'],{'123':120000})
        self.assertEqual(self.totals(end='2026-12-09')['contributions'],{})
        self.assertEqual(self.totals(trip=None)['contributions'],{})

    def test_fixed_gift_edits_cancellation_deletion_and_old_replays(self):
        gift={'from':'123','amount':'12.34'}
        saved=self.call(12,**self.item,gift=gift)
        self.assertEqual(self.call(12,**self.item,gift=gift),saved)
        ref=saved['data']['ref']
        self.assertEqual(self.totals()['contributions'],{'123':1234,'456':1498766})
        self.assertEqual(self.call(13,'correct',1,ref=ref,amount='20')['status'],'ok')
        self.assertEqual(self.totals()['contributions'],{'123':1234,'456':766})
        change=dict(ref=ref,gift={'from':'123','amount':'5.01'})
        changed=self.call(14,'correct',2,actor='456',**change)
        self.assertEqual(changed['status'],'ok')
        self.assertEqual(self.totals()['contributions'],{'123':501,'456':1499})
        self.assertEqual(self.call(15,'correct',2,ref=ref,gift=None)['status'],'conflict')
        self.assertEqual(self.call(16,'delete',2,ref=ref)['status'],'conflict')
        self.assertEqual(self.call(17,'correct',3,ref=ref,gift=None)['status'],'ok')
        cancelled=self.purchase(ref)
        self.assertIsNone(json.loads(cancelled[1])['input'].get('gift'))
        self.assertEqual(self.call(14,'correct',2,actor='456',**change),changed)
        self.assertEqual(self.purchase(ref),cancelled)
        self.assertEqual(self.totals()['contributions'],{'456':2000})
        self.assertEqual(self.call(18,'correct',4,ref=ref,gift=gift)['status'],'ok')
        self.assertEqual(self.call(19,'delete',5,ref=ref)['status'],'ok')
        self.assertEqual(self.call(14,'correct',2,actor='456',**change),changed)
        self.assertEqual(self.call(12,**self.item,gift=gift),saved)
        self.assertIsNone(self.purchase(ref))
        self.assertEqual(self.totals()['contributions'],{})
        self.assertEqual(self.totals()['kopecks'],0)

    def test_incompatible_edits_require_explicit_replacement_or_cancellation(self):
        gift={'from':'123','amount':'500'}
        ref=self.call(12,**self.item,gift=gift)['data']['ref']
        before=self.purchase(ref)
        for msg,edit in enumerate([dict(payer=None),dict(payer='123'),dict(currency='USD',rate='80'),
                                   dict(amount='499.99'),dict(gift=dict(gift,amount='15001'))],13):
            with self.subTest(edit=edit):
                self.assertEqual(self.call(msg,'correct',1,ref=ref,**edit)['status'],'clarify')
                self.assertEqual(self.purchase(ref),before)
        replacement={'from':'456','amount':'2'}
        result=self.call(18,'correct',1,ref=ref,payer='123',currency='USD',amount='3',rate='80',gift=replacement)
        self.assertEqual(result['status'],'ok')
        self.assertEqual(self.totals()['payers'],{'123':24000})
        self.assertEqual(self.totals()['contributions'],{'123':8000,'456':16000})
        self.assertEqual(self.call(19,'correct',2,ref=ref,currency='RUB',amount='1',gift=None)['status'],'ok')
        self.assertEqual(self.totals()['contributions'],{'123':100})

    def test_invalid_gifts_do_not_record_a_purchase(self):
        gift={'from':'123','amount':'1'}
        invalid=[None,False,[],{},dict(amount='1'),dict(gift,currency='RUB'),
                 *[{'from':who,'amount':'1'} for who in ('456','789','999',123,None)],
                 *[dict(gift,amount=value) for value in ('0','-1','1.001','15000.01','NaN','1e2',1,None)]]
        for msg,value in enumerate(invalid,20):
            with self.subTest(gift=value):
                self.assertEqual(self.call(msg,**self.item,gift=value)['status'],'clarify')
        self.assertEqual(self.call(50,**dict(self.item,payer=None),gift=gift)['status'],'clarify')
        self.assertEqual(self.call(51,actor='999',**self.item,gift=gift)['status'],'denied')
        self.assertEqual(self.db.execute('SELECT count(*) FROM purchases').fetchone()[0],0)

    def test_pending_gift_uses_purchase_currency_precision_and_later_rate(self):
        item=dict(self.item,currency='JPY',amount='3')
        self.assertEqual(self.call(12,**item,gift={'from':'123','amount':'1.1'})['status'],'clarify')
        saved=self.call(13,**item,gift={'from':'123','amount':'1'})['data']
        self.assertTrue(saved['pending'])
        self.assertEqual(self.totals()['pending'],{'JPY':3})
        self.assertEqual(self.totals()['contributions'],{})
        self.assertEqual(self.call(14,'correct',1,ref=saved['ref'],rate='0.505')['status'],'ok')
        self.assertEqual(self.totals()['pending'],{})
        self.assertEqual(self.totals()['payers'],{'456':152})
        self.assertEqual(self.totals()['contributions'],{'123':51,'456':101})

    def test_provider_source_labels_survive_gift_changes_and_cancellation(self):
        for msg,source in [(12,'manual'),(15,'RUB')]:
            with self.subTest(source=source):
                item=dict(self.item,currency='USD',amount='10',date=f'2026-12-{msg}')
                quote=dict(currency='USD',date=item['date'],nominal=1,amount='90',source=source)
                ref=self.call(msg,quote=dict(quote,extra='ignored'),**item)['data']['ref']
                for revision,gift,expected in [(1,{'from':'123','amount':'5'},{'123':45000,'456':45000}),
                                               (2,None,{'456':90000})]:
                    result=self.call(msg+revision,'correct',revision,ref=ref,gift=gift)
                    self.assertEqual(result['status'],'ok')
                    self.assertFalse(result['data']['pending'])
                    self.assertEqual(json.loads(self.purchase(ref)[1])['quote'],quote)
                    report=self.totals(start=item['date'],end=item['date'])
                    self.assertEqual(report['kopecks'],90000)
                    self.assertEqual(report['payers'],{'456':90000})
                    self.assertEqual(report['contributions'],expected)

    def test_gift_edit_keeps_manual_base_and_pending_purchases_without_quotes(self):
        for msg,currency,rate,expected in [(12,'USD','80',80000),(14,'RUB',None,1000),(16,'EUR',None,None)]:
            with self.subTest(currency=currency):
                item=dict(self.item,currency=currency,amount='10')
                quote=dict(currency=currency,date=item['date'],nominal=1,amount='90',source='fixture')
                if expected is None:
                    quote['amount']='0'
                if rate:
                    item['rate']=rate
                ref=self.call(msg,quote=quote,**item)['data']['ref']
                self.assertNotIn('quote',json.loads(self.purchase(ref)[1]))
                result=self.call(msg+1,'correct',1,ref=ref,gift={'from':'123','amount':'5'})
                self.assertEqual(result['status'],'ok')
                self.assertEqual(result['data']['pending'],expected is None)
                self.assertEqual(json.loads(self.purchase(ref)[1])['kopecks'],expected)

    def test_gift_edit_of_legacy_conversion_without_quote_requests_rate(self):
        quote=dict(currency='USD',date=self.item['date'],nominal=1,amount='90',source='manual')
        ref=self.call(12,quote=quote,**dict(self.item,currency='USD',amount='10'))['data']['ref']
        details=json.loads(self.purchase(ref)[1])
        details.pop('quote',None)
        with state.write(self.db):
            state.change(self.db,'purchases','UPDATE purchases SET details=? WHERE ref=?',(json.dumps(details),ref))
        before=self.purchase(ref)
        gift={'from':'123','amount':'5'}
        self.assertEqual(self.call(13,'correct',1,ref=ref,gift=gift),dict(status='clarify',data=dict(missing='rate')))
        self.assertEqual(self.call(14,'correct',1,ref=ref,gift=gift,payer='456'),
                         dict(status='clarify',data=dict(missing='rate')))
        self.assertEqual(self.purchase(ref),before)
        self.assertEqual(self.call(15,'correct',1,ref=ref,gift=gift,rate='90')['status'],'ok')
        self.assertEqual(self.totals()['contributions'],{'123':45000,'456':45000})

    def test_gift_rounding_across_categories_and_zero_kopeck_lines(self):
        quote=dict(currency='LKR',date=self.item['date'],nominal=48,amount='1',source='fixture')
        lines=[dict(amount=amount,category=c) for c,amount in [('a','0.12'),('b','0.60'),('c','0.01')]]
        item=dict(self.item,currency='LKR',amount='0.73',lines=lines)
        ref=self.call(12,quote=quote,**item)['data']['ref']
        # The gift is half a kopeck. Receipt order breaks the tie between
        # the two lines allocated a kopeck each, before applying any filter.
        gift={'from':'123','amount':'0.24'}
        self.assertEqual(self.call(13,'correct',1,ref=ref,gift=gift)['status'],'ok')
        report=self.totals()
        self.assertEqual(report['categories'],{'a':1,'b':1,'c':0})
        self.assertEqual(report['contributions'],{'123':1,'456':1})
        for category,expected in [('a',{'123':1,'456':0}),('b',{'123':0,'456':1}),('c',{'123':0,'456':0})]:
            part=self.totals(category=category)
            self.assertEqual(part['contributions'],expected)
            self.assertEqual(sum(expected.values()),part['kopecks'])
        tiny=dict(self.item,currency='LKR',amount='0.01',category='tiny')
        self.assertEqual(self.call(14,quote=quote,**tiny,gift=dict(gift,amount='0.01'))['status'],'ok')
        self.assertEqual(self.totals(category='tiny')['contributions'],{'123':0,'456':0})

    def test_topic_trip_groups_both_payers_and_never_retags_corrections(self):
        item={k:v for k,v in self.item.items() if k!='trip'}
        start=self.call(12,'trip',trip='Шри-Ланка')
        self.assertEqual(start['status'],'ok')
        self.assertEqual(self.call(12,'trip',trip='Шри-Ланка'),start)
        self.assertEqual(self.call(12,'trip',trip='Индия')['status'],'conflict')
        saved=self.call(13,**item)['data']
        self.call(14,actor='456',**dict(item,amount='50',payer='123'))
        self.call(15,**dict(item,amount='12',trip=None))
        self.call(16,**dict(item,amount='42',trip='Индия'))
        self.assertEqual(self.call(18,'trip',actor='456',trip=None)['status'],'ok')
        self.assertEqual(self.call(17,'trip',trip='Индия')['status'],'conflict')
        self.call(19,**dict(item,amount='8'))
        memory.topic(self.db,self.scope,'35',22,name='Другое',opened=True)
        self.src['topic']='35'
        self.call(20,**dict(item,amount='7'))
        self.assertEqual(self.call(21,'correct',1,ref=saved['ref'],amount='10')['status'],'ok')
        report=self.totals(trip='Шри-Ланка')
        self.assertEqual(report['payers'],{'123':5000,'456':1000})
        self.assertEqual(report['categories'],{'еда':6000})
        self.assertEqual(self.totals(trip='Индия')['kopecks'],4200)
        self.assertEqual(self.totals(trip=None)['kopecks'],2700)

    def test_trip_is_local_to_topic_and_only_applies_after_setting(self):
        self.assertEqual(self.call(12,'trip',trip='Париж')['status'],'ok')
        self.assertEqual(self.call(13,'trip',trip='   ')['status'],'clarify')
        self.assertEqual(self.call(14,'trip',trip='Москва',topic='35')['status'],'denied')
        item={k:v for k,v in self.item.items() if k!='trip'}
        self.assertEqual(self.call(11,**item)['status'],'conflict')
        memory.topic(self.db,self.scope,'35',22,name='Другое',opened=True)
        self.src['topic']='35'
        self.call(15,**item)
        self.assertEqual(self.totals(trip='Париж')['kopecks'],0)

    def test_personal_counts_quote_does_not(self):
        for i,changes in enumerate([{},dict(amount='5000',payer='123',category='личное',trip=None),
                dict(amount='3500',date='2026-11-30'),dict(amount='80000',completed=False)]):
            self.call(12+i,**dict(self.item,**changes))
        self.assertEqual(self.totals()['kopecks'],2350000)
        self.assertIsNone(self.totals()['remaining'])
        self.assertEqual(self.totals(payer='123')['kopecks'],500000)
        self.assertEqual(self.totals(trip='Шри-Ланка')['kopecks'],1850000)
        self.assertEqual(self.totals(start='2026-12-01',end='2026-12-31',limit=2500000)['remaining'],500000)

    def test_text_then_receipt(self):
        purchase=self.call(12,**self.item)
        self.src['update']='22'
        self.assertEqual(self.call(12,**self.item),purchase)
        lines=[dict(amount='3000',category='напитки'),dict(amount='12000',category='еда')]
        receipt=dict(self.item,purpose='Чек',lines=lines)
        candidate=self.call(13,**receipt)
        self.assertEqual(candidate['status'],'clarify')
        self.assertEqual(candidate['data']['matches'],[purchase['data']['ref']])
        self.assertEqual(self.totals()['kopecks'],1500000)
        self.assertEqual(self.call(14,'correct',1,actor='456',ref=purchase['data']['ref'],**receipt)['status'],'ok')
        self.assertEqual(self.totals()['kopecks'],1500000)
        self.assertEqual(self.totals(category='еда')['kopecks'],1200000)

    def test_identical_distinct_purchases(self):
        ref=self.call(12,**self.item)['data']['ref']
        self.assertEqual(self.call(13,**self.item)['status'],'clarify')
        self.assertEqual(self.call(14,distinct=[ref],**self.item)['status'],'ok')
        self.assertEqual(self.totals()['kopecks'],3000000)
        self.assertEqual(self.call(15,'delete',2,ref=ref)['status'],'conflict')
        self.assertEqual(self.call(16,'delete',1,actor='456',ref=ref)['status'],'ok')
        self.assertEqual(self.totals()['kopecks'],1500000)

    def test_currency_and_rounding(self):
        quote=dict(currency='LKR',date=self.item['date'],nominal=100,amount='25',source='fixture')
        lines=[dict(amount='0.02',category=c) for c in ('a','b','c')]
        item=dict(self.item,currency='LKR',amount='0.06',lines=lines)
        ref=self.call(12,quote=quote,**item)['data']['ref']
        self.assertEqual(self.totals()['kopecks'],2)
        self.assertEqual(self.totals()['categories'],{'a':1,'b':1,'c':0})
        self.call(13,'correct',1,quote=quote,ref=ref,rate='0.5',**item)
        self.assertEqual(self.totals()['kopecks'],3)
        self.assertEqual(self.totals()['categories'],{'a':1,'b':1,'c':1})
        self.call(14,quote=dict(quote,date='2026-12-11'),**dict(self.item,currency='LKR'))
        self.assertEqual(self.totals()['pending'],{'LKR':1500000})
        self.assertEqual(self.totals()['kopecks'],3)

    def test_repeating_rate_preserves_half_kopeck_and_line_ties(self):
        quote=dict(currency='LKR',date=self.item['date'],nominal=48,amount='1',source='fixture')
        item=dict(self.item,currency='LKR',amount='0.24')
        self.assertEqual(self.call(12,quote=quote,**item)['status'],'ok')
        self.assertEqual(self.totals()['kopecks'],1)
        lines=[dict(amount='0.12',category='a'),dict(amount='0.60',category='b')]
        self.call(13,quote=quote,**dict(item,amount='0.72',lines=lines))
        self.assertEqual(self.totals()['categories'],{'еда':1,'a':1,'b':1})

    def test_ambiguous_payer_and_bad_minor_units(self):
        for i,changes in enumerate([dict(amount='1.001'),dict(currency='JPY',amount='1.1'),dict(currency='XXX'),
                dict(amount=None),dict(payer='789'),dict(amount='-50'),dict(rate='NaN'),
                dict(lines=[dict(amount='1',category='еда')]),dict(date='2026-02-29')]):
            self.assertNotEqual(self.call(20+i,**dict(self.item,**changes))['status'],'ok')
        self.assertEqual(self.totals()['kopecks'],0)
        self.assertEqual(self.call(12,**dict(self.item,payer=None))['status'],'clarify')
        self.assertEqual(self.totals(payer='123')['kopecks'],0)
        self.assertEqual(self.totals(payer='unknown')['kopecks'],1500000)
        self.assertEqual(self.totals()['contributions'],{'unknown':1500000})
        access.controls(self.db,self.scope,owner_paused=True,calendar_enabled=True)
        self.assertEqual(self.call(13,**self.item)['status'],'denied')
        self.assertEqual(self.totals(),{})

    def test_payer_correction_keeps_original_manual_rate_and_itemized_amounts(self):
        item=dict(self.item,currency='USD',amount='9.00',rate='100.01',payer=None)
        ref=self.call(12,**item)['data']['ref']
        self.assertEqual(self.call(13,'correct',1,ref=ref,payer='456')['status'],'ok')
        self.assertEqual(self.totals(payer='456')['kopecks'],90009)
        self.assertEqual(self.totals()['pending'],{})

    def test_rounding_uses_fractional_kopecks_before_purchase_rounding(self):
        lines=[dict(amount='0.01',category='a'),dict(amount='0.08',category='b')]
        self.call(12,**dict(self.item,currency='LKR',rate='0.4',lines=lines,amount='0.09'))
        # 0.4 and 3.2 kopecks, rounded total 4. First line has the larger remainder.
        self.assertEqual(self.totals()['categories'],{'a':1,'b':3})

    def test_rounding_unequal_categories(self):
        lines=[dict(amount='0.01',category='a'),dict(amount='0.04',category='b')]
        self.call(12,**dict(self.item,currency='LKR',rate='0.45',lines=lines,amount='0.05'))
        self.assertEqual(self.totals()['categories'],{'a':0,'b':2})
