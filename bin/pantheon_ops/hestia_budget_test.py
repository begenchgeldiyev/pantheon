from contextlib import closing
from pathlib import Path
import tempfile
import unittest

import hestia_access as access
import hestia_budget as budget
import hestia_memory as memory
from hestia_state import open_store


class BudgetTest(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db=self.enterContext(closing(open_store(root)))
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
