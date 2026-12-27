import base64
from contextlib import closing
import http.client
import io
import json
import os
from pathlib import Path
import ssl
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch
import wave
from urllib.parse import parse_qs,urlsplit

import hestia_service as service


TOKEN='a'*64
NOW=1735819200  # 2025-01-02T12:00Z


def wav():
    raw=io.BytesIO()
    with wave.open(raw,'wb') as f:
        f.setparams((1,2,16000,0,'NONE',''))
        f.writeframes(bytes(3200))
    return raw.getvalue()


def encode(raw):
    return base64.b64encode(raw).decode()


class ObservationTest(unittest.TestCase):
    def setUp(self):
        self.calls=[]
        self.stamp=NOW
        self.episode=dict(type='regular',season=1,number=1,airstamp='2025-01-01T10:00:00Z',
                          url='https://www.tvmaze.com/episodes/42/sample',id=42,
                          _links={'show':{'href':'https://api.tvmaze.com/shows/5'}})
        self.reply=[self.episode,dict(self.episode,number=2,airstamp='2025-01-02T13:00:00Z')]
        self.catalog=[]
        def add(kind,unit,terms,host,**source):
            series=kind=='series'
            rule=dict(subject='sample',unit=unit,terms=terms,currency=None if series else 'RUB',
                      party=0 if series else 2,host=host,maxAge=3600)
            query=dict(criteria=dict(kind=kind,subjects=['sample']),rule=rule)
            self.catalog.append(dict(query,source=source))
            return query
        self.series=add('series','episode','regular','www.tvmaze.com',show=5)
        self.ticket=add('concert','ticket','general','club.timepad.ru',event=7,ticket=3,currency='RUB')
        self.flight=add('flights','flight','direct-economy','www.google.com',departure='OVB',arrival='LED',date='2025-02-01')
        self.hotel=add('hotel','stay','lowest','www.google.com',name='Hotel A',property='token',checkin='2025-02-01',checkout='2025-02-03')
        def upstream(host,path,**options):
            self.calls.append((host,path,options))
            return json.dumps(self.reply).encode(),self.stamp
        self.fetch=upstream
        self.api=service.Service(dict(catalog=self.catalog,serpapi='s',timepad='t'),upstream,lambda:NOW)

    def test_only_exact_catalog_matches_are_polled(self):
        partial=service.Service(dict(catalog=self.catalog),self.fetch)
        self.assertEqual(partial.call('capabilities',{})['observations'],['series'])
        self.assertEqual(partial.call('observe',self.hotel),{})
        for bad in [dict(self.series,rule=dict(self.series['rule'],party=False)),
                    dict(self.series,criteria=dict(self.series['criteria'],month='2025-01')),
                    dict(self.series,rule=dict(self.series['rule'],host='other.org'))]:
            self.assertEqual(self.api.call('observe',bad),{})
        with self.assertRaises(ValueError):service.Service(dict(catalog=self.catalog*2))
        self.assertFalse(self.calls)

    def test_series_uses_only_aired_regular_episodes_from_the_selected_show(self):
        self.assertEqual(self.api.call('observe',self.series),dict(rule=self.series['rule'],url=self.episode['url'],
                         available=True,value=1,proof='released',asOf=NOW,releasedAt=1735725600))
        self.assertEqual(self.calls[0][:2],('api.tvmaze.com','/shows/5/episodes'))
        self.episode['_links']['show']['href']='https://api.tvmaze.com/shows/50'
        self.assertEqual(self.api.call('observe',self.series),{})

    def test_only_available_timepad_category_and_party(self):
        row=dict(id=3,is_active=True,is_promocode_locked=False,buy_amount_min=1,buy_amount_max=3,remaining=2,
                 price=550,sale_starts_at='2024-12-01T00:00:00Z',sale_ends_at='2025-02-01T00:00:00Z')
        self.reply=dict(id=7,url='https://club.timepad.ru/event/7/',starts_at='2025-02-01T10:00:00Z',
                        registration_data=dict(is_registration_open=True),ticket_types=[row])
        def poll():return self.api.call('observe',self.ticket)
        self.assertEqual(poll()['value'],1100)
        self.assertEqual(self.calls[0][2]['auth'],'Bearer t')
        row['price']=0;self.assertEqual(poll()['proof'],'free')
        for change in [dict(remaining=1),dict(id=4),dict(price=None),dict(is_promocode_locked=True),dict(price=0.1),
                       dict(is_active=False),dict(sale_ends_at='2025-01-01T00:00:00Z')]:
            self.reply['ticket_types']=[dict(row,**change)]
            self.assertEqual(poll(),{})

    def serp(self,**params):
        self.reply=dict(search_metadata=dict(status='Success',processed_at='2025-01-02 11:59:30 UTC'),
                        search_parameters=dict(params,adults=2,currency='RUB'))

    def test_only_exact_nonstop_offer_never_a_snippet_or_another_currency(self):
        self.serp(engine='google_flights',departure_id='OVB',arrival_id='LED',outbound_date='2025-02-01',type=2)
        leg=dict(departure_airport=dict(id='OVB',time='2025-02-01 10:00'),arrival_airport=dict(id='LED'),travel_class='Economy')
        self.reply['best_flights']=[dict(flights=[leg],price=14500,booking_token='private'),dict(flights=[leg,leg],price=3000)]
        def poll():return self.api.call('observe',self.flight)
        sample=poll();self.assertEqual(sample['value'],14500);self.assertEqual(sample['asOf'],NOW-30)
        self.assertNotIn('private',str(sample));self.assertEqual(self.calls[0][0],'serpapi.com')
        self.assertEqual(parse_qs(urlsplit(self.calls[0][1]).query)['adults'],['2'])
        for key,bad in [('currency','USD'),('adults',1),('type',1),('arrival_id','MOW')]:
            with patch.dict(self.reply['search_parameters'],{key:bad}):self.assertEqual(poll(),{})
        self.reply['search_metadata']['processed_at']='2025-01-02 10:00:00 UTC';self.assertEqual(poll(),{})

    def test_serp_processing_time_is_checked_at_receipt(self):
        self.serp(engine='google_hotels',q='Hotel A',check_in_date='2025-02-01',check_out_date='2025-02-03')
        self.reply['properties']=[dict(name='Hotel A',property_token='token',total_rate=dict(extracted_lowest=6500),
                                       prices=[dict(source='hotel')])]
        self.stamp=NOW+2
        def poll(processed):
            self.reply['search_metadata']['processed_at']='2025-01-02 '+processed+' UTC'
            self.calls.clear()
            self.api.clock=lambda: NOW+2 if self.calls else NOW
            return self.api.call('observe',self.hotel)
        self.assertEqual(poll('12:00:02').get('asOf'),NOW+2)
        self.assertEqual(poll('12:00:03'),{})
        self.assertEqual(poll('11:00:02'),{})

    def test_single_property_details_require_exact_hotel_and_stay_offer(self):
        self.serp(engine='google_hotels',q='Hotel A',check_in_date='2025-02-01',check_out_date='2025-02-03')
        self.reply.update(search_information=dict(hotels_results_state='Showing results for property details'),
                          name='Hotel A',property_token='token',prices=[dict(source='hotel')],
                          total_rate=dict(extracted_lowest=6500),rate_per_night=dict(extracted_lowest=3200))
        def poll():return self.api.call('observe',self.hotel)
        self.assertEqual(poll().get('value'),6500)
        for field,bad in [('property_token','other'),('name','Hotel B'),('prices',[]),('total_rate',{}),
                          ('search_information',{}),('search_parameters',dict(self.reply['search_parameters'],adults=1))]:
            with self.subTest(field=field),patch.dict(self.reply,{field:bad}):
                self.assertEqual(poll(),{})

    def test_hotel_never_prices_a_stay_from_nightly_minimum(self):
        self.serp(engine='google_hotels',q='Hotel A',check_in_date='2025-02-01',check_out_date='2025-02-03')
        room=dict(name='Hotel A',property_token='token',rate_per_night=dict(extracted_lowest=3200),prices=[dict(source='hotel')])
        self.reply['properties']=[room]
        def poll():return self.api.call('observe',self.hotel)
        self.assertEqual(poll(),{})
        room['total_rate']=dict(extracted_lowest=6500)
        self.assertEqual(poll()['value'],6500)
        room['property_token']='different';self.assertEqual(poll(),{})


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.calls=[]
        self.reply=b''
        def upstream(host,path,**options):
            self.calls.append((host,path,options))
            return self.reply,NOW
        self.api=service.Service(dict(groq='g',yandex='y',catalog=[]),upstream,lambda:NOW)

    def test_only_explicit_capabilities_and_typed_data(self):
        with patch.dict(os.environ,GROQ_API_KEY='ambient'):
            cap=service.Service({'catalog':[]}).call('capabilities',{})
        self.assertEqual(cap,dict(historicalRates=True,observations=[],transcription=False,voices=[]))
        for op,body in [('rate',dict(currency='USD',date='2025-01-03')),('rate',dict(currency='USD',date='2025-02-31')),
                        ('speech',dict(text='ok',voice='other')),('speech',dict(text='ok',voice='jane/good',actor=1)),
                        ('transcribe',dict(audio=encode(b'RIFFnot audio'))),('capabilities',[]),('search',{})]:
            with self.assertRaises(ValueError):self.api.call(op,body)
        self.assertFalse(self.calls)

    def test_dated_nominal_and_no_substitute(self):
        self.reply=b'<ValCurs Date="01.01.2025"><Valute><CharCode>JPY</CharCode><Nominal>100</Nominal><Value>62,3000</Value></Valute></ValCurs>'
        q={'date':'2025-01-02','currency':'JPY'}
        self.assertEqual(self.api.call('rate',q),dict(q,amount='62.3000',nominal=100,source='CBR'))
        self.assertEqual(self.calls[0][:2],('www.cbr.ru','/scripts/XML_daily.asp?date_req=02/01/2025'))
        self.assertEqual(self.api.call('rate',dict(q,currency='LKR')),{})
        self.reply=self.reply.replace(b'01.01.',b'03.01.')
        self.assertEqual(self.api.call('rate',q),{})

    def test_whisper_and_jane_use_separate_credentials_and_formats(self):
        self.reply=b'{"text":"hello"}'
        self.assertEqual(self.api.call('transcribe',dict(audio=encode(wav()))),{'text':'hello'})
        host,path,options=self.calls.pop()
        self.assertEqual((host,path,options['auth']),('api.groq.com','/openai/v1/audio/transcriptions','Bearer g'))
        self.assertIn(wav(),options['data']);self.assertIn(b'whisper-large-v3',options['data'])
        parts=[b'OggS'+bytes(24)+b'OpusHead',b'last']
        self.reply=b'\n'.join(json.dumps({'result':{'audioChunk':{'data':encode(p)}}}).encode() for p in parts)
        self.assertEqual(self.api.call('speech',dict(text='привет',voice='jane/good')),{'audio':encode(b''.join(parts))})
        host,path,options=self.calls.pop()
        self.assertEqual((host,path,options['auth']),('tts.api.cloud.yandex.net','/tts/v3/utteranceSynthesis','Api-Key y'))
        self.assertEqual(json.loads(options['data'])['hints'],[{'voice':'jane'},{'role':'good'}])
        self.reply+=b'\n{"error":"truncated"}'
        with self.assertRaises(ValueError):self.api.call('speech',dict(text='ok',voice='jane/good'))

    def test_upstream_errors_are_bounded_and_never_redirect(self):
        with patch.object(http.client,'HTTPSConnection') as connect:
            response=connect.return_value.getresponse.return_value
            for status in (307,429,200):
                response.status=status;response.read.return_value=b'x'*101
                with self.assertRaises(ValueError):service.request('www.cbr.ru','/rates',limit=100)
            self.assertEqual(connect.return_value.request.call_count,3)
            response.read.assert_called_once_with(101)
            self.assertLess(connect.call_args.kwargs['timeout'],30)

    def test_private_https_rejects_bad_envelopes_before_dispatch(self):
        with tempfile.TemporaryDirectory() as d:
            cert,key=Path(d)/'cert.pem',Path(d)/'key.pem'
            subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1','-subj','/CN=fixture',
                            '-addext','subjectAltName=IP:127.0.0.1','-keyout',key,'-out',cert],check=True,capture_output=True)
            config=Path(d)/'service.json'
            config.write_text(json.dumps(dict(token=TOKEN,catalog=[])));config.chmod(0o644)
            with self.assertRaises(ValueError):service.server(config,port=0)
            config.chmod(0o600)
            with service.server(config,port=0) as server:
                thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                try:
                    def send(body=b'{}',path='/v1/capabilities',token=TOKEN,method='POST',**extra):
                        with closing(http.client.HTTPSConnection(*server.server_address,timeout=3,
                                context=ssl.create_default_context(cafile=cert))) as client:
                            client.request(method,path,body,{'Authorization':'Bearer '+token,'Content-Type':'application/json',**extra})
                            r=client.getresponse();return r.status,r.read()
                    status,data=send();self.assertEqual(status,200);self.assertEqual(json.loads(data)['observations'],[])
                    for args in [dict(token='wrong'),dict(method='GET'),dict(path='/v1/capabilities?x=1'),dict(body=b'\xff'),
                                 dict(body=b'[]'),dict(body=b'{"x":0,"x":1}'),{'Content-Length':'90000000'}]:
                        with self.subTest(args=args):
                            status,data=send(**args);self.assertGreaterEqual(status,400);self.assertNotIn(TOKEN.encode(),data)
                finally:server.shutdown();thread.join()
