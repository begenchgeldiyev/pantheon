"""Private loopback provider. Only typed, bounded requests cross this boundary."""
import base64
from datetime import date, datetime
from email.utils import parsedate_to_datetime
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import stat
import sys
import threading
import time
import wave
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

if __package__:
    from .hestia_sources import Catalog
else:
    from hestia_sources import Catalog


VOICE='jane/good'
MAX_AUDIO=24*1024**2
LIMITS={'capabilities':128,'rate':256,'observe':8192,'speech':65536,'transcribe':MAX_AUDIO*4//3+128}


def require(condition):
    if not condition:
        raise ValueError('invalid provider data')


def unique(pairs):
    result=dict(pairs)
    require(len(pairs)==len(result))
    return result


def decode(raw):
    return json.loads(raw.decode('utf-8'),object_pairs_hook=unique,parse_constant=lambda _:require(False))


def request(host,path,*,auth=None,data=None,content_type='application/json',limit=2_000_000):
    headers={'User-Agent':'Pantheon/1.0'}
    if auth:
        headers['Authorization']=auth
    if data is not None:
        headers['Content-Type']=content_type
    conn=http.client.HTTPSConnection(host,timeout=18)
    try:
        conn.request('POST' if data is not None else 'GET',path,data,headers)
        response=conn.getresponse()
        require(response.status==200)
        raw=response.read(limit+1)
        require(0<len(raw)<=limit)
        stamp=parsedate_to_datetime(response.getheader('Date'))
        age=int(response.getheader('Age','0'))
        require(stamp.utcoffset() is not None and age>=0)
        return raw,min(int(stamp.timestamp()),int(time.time())-age)
    finally:
        conn.close()


def rate(fetch,currency,day,now):
    require(isinstance(currency,str) and re.fullmatch('[A-Z]{3}',currency) and currency!='RUB')
    require(isinstance(day,str) and re.fullmatch(r'\d{4}-\d\d-\d\d',day))
    target=date.fromisoformat(day)
    require(target<=datetime.fromtimestamp(now,ZoneInfo('Asia/Tomsk')).date())
    raw,_=fetch('www.cbr.ru',target.strftime('/scripts/XML_daily.asp?date_req=%d/%m/%Y'),limit=128000)
    require(b'<!' not in raw)
    root=ElementTree.fromstring(raw.decode('cp1251'))
    require(root.tag=='ValCurs')
    effective=datetime.strptime(root.attrib['Date'],'%d.%m.%Y').date()
    rows=[row for row in root.findall('Valute') if row.findtext('CharCode')==currency]
    # Weekends and holidays use the latest effective official rate.
    if len(rows)!=1 or not 0<=(target-effective).days<=14:
        return {}
    nominal=int(rows[0].findtext('Nominal'))
    amount=rows[0].findtext('Value').replace(',','.')
    require(0<nominal<=1000000 and re.fullmatch(r'[0-9]{1,9}(?:\.[0-9]{1,12})?',amount) and float(amount)>0)
    return dict(currency=currency,date=day,nominal=nominal,amount=amount,source='CBR')


def transcribe(fetch,key,audio):
    require(key and isinstance(audio,str))
    raw=base64.b64decode(audio,validate=True)
    require(44<len(raw)<=MAX_AUDIO)
    try:
        with wave.open(io.BytesIO(raw)) as stream:
            require(stream.getparams()[:3]==(1,2,16000) and stream.getnframes()>0)
    except (wave.Error,EOFError) as error:
        raise ValueError('invalid wav') from error
    boundary=secrets.token_hex(24)
    prefix=f'--{boundary}\r\nContent-Disposition: form-data; name='
    form=''.join(f'{prefix}"{name}"\r\n\r\n{value}\r\n' for name,value in
                 [('model','whisper-large-v3'),('temperature','0'),('response_format','json')])
    form+=prefix+'"file"; filename="audio.wav"\r\nContent-Type: audio/wav\r\n\r\n'
    result,_=fetch('api.groq.com','/openai/v1/audio/transcriptions',auth='Bearer '+key,
                   data=form.encode()+raw+f'\r\n--{boundary}--\r\n'.encode(),limit=256000,
                   content_type='multipart/form-data; boundary='+boundary)
    text=decode(result)['text']
    require(isinstance(text,str) and text.strip() and len(text)<=32000)
    return {'text':text}


def speech(fetch,key,text,voice):
    require(key and voice==VOICE and isinstance(text,str) and text.strip() and len(text)<=3000)
    data=dict(text=text,hints=[{'voice':'jane'},{'role':'good'}],loudnessNormalizationType='LUFS',
              outputAudioSpec={'containerAudio':{'containerAudioType':'OGG_OPUS'}})
    raw,_=fetch('tts.api.cloud.yandex.net','/tts/v3/utteranceSynthesis',auth='Api-Key '+key,
                data=json.dumps(data,ensure_ascii=False).encode(),limit=10*1024**2)
    audio=bytearray()
    for line in raw.splitlines():
        if line.strip():
            item=decode(line)
            require('error' not in item and isinstance(item['result'],dict))
            if 'audioChunk' in item['result']:
                audio.extend(base64.b64decode(item['result']['audioChunk']['data'],validate=True))
    require(audio.startswith(b'OggS') and b'OpusHead' in audio[:64])
    return {'audio':base64.b64encode(audio).decode()}


class Service:
    def __init__(self,config,fetch=request,clock=time.time):
        self.config=config
        self.catalog=Catalog(config)
        self.fetch=fetch
        self.clock=clock

    def call(self,name,body):
        require(type(body) is dict)
        if name=='capabilities' and not body:
            voices=[dict(id=VOICE,gender='female',distinct=True)] if self.config.get('yandex') else []
            return dict(historicalRates=True,observations=sorted(self.catalog.kinds),transcription=bool(self.config.get('groq')),voices=voices)
        if name=='observe' and set(body)=={'criteria','rule'}:
            return self.catalog.observe(body,self.fetch,self.clock)
        if name=='rate' and set(body)=={'currency','date'}:
            return rate(self.fetch,body['currency'],body['date'],self.clock())
        if name=='transcribe' and set(body)=={'audio'}:
            return transcribe(self.fetch,self.config.get('groq'),body['audio'])
        if name=='speech' and set(body)=={'text','voice'}:
            return speech(self.fetch,self.config.get('yandex'),body['text'],body['voice'])
        raise ValueError('invalid operation')


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass  # No request paths, payloads, headers or upstream error details.

    def do_POST(self):
        try:
            name=self.path.removeprefix('/v1/')
            require(name in LIMITS and self.path=='/v1/'+name)
            require(len(self.headers.get_all('Authorization',[]))==1 and
                    secrets.compare_digest(self.headers['Authorization'].encode(),self.server.authorization))
            require('Transfer-Encoding' not in self.headers and len(self.headers.get_all('Content-Length',[]))==1
                    and self.headers.get_content_type()=='application/json')
            length=int(self.headers['Content-Length'])
            require(0<length<=LIMITS[name])
            raw=self.rfile.read(length)
            require(len(raw)==length)
            result=self.server.service.call(name,decode(raw))
            data=json.dumps(result,allow_nan=False).encode()
        except Exception:
            self.send_error(400,'Provider unavailable')
            return
        self.send_response(200)
        self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class Server(ThreadingHTTPServer):
    def __init__(self,port,context,config):
        self.context=context
        self.authorization=('Bearer '+config['token']).encode()
        self.service=Service(config)
        self.slots=threading.BoundedSemaphore(4)
        super().__init__(('127.0.0.1',port),Handler)

    def process_request(self,request,address):
        if not self.slots.acquire(False):
            return self.shutdown_request(request)
        super().process_request(request,address)

    def process_request_thread(self,request,address):
        try:
            request.settimeout(10)
            with self.context.wrap_socket(request,server_side=True) as tls:
                self.finish_request(tls,address)
                # Flush refusals even when the rejected body remains unread.
                tls.shutdown(socket.SHUT_WR)
        except OSError:
            pass
        finally:
            self.slots.release()
            request.close()


def private(path):
    st=path.lstat()
    require(path.resolve()==path and st.st_uid==os.getuid() and stat.S_ISREG(st.st_mode) and
            st.st_nlink==1 and stat.S_IMODE(st.st_mode)==0o600 and 0<st.st_size<=65536)
    return path


def server(path,port=8443):
    parent=path.parent.stat()
    require(parent.st_uid==os.getuid() and stat.S_IMODE(parent.st_mode)==0o700)
    config=decode(private(path).read_bytes())
    require(re.fullmatch('[a-f0-9]{64}',config['token']))
    context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(path.with_name('cert.pem'),private(path.with_name('key.pem')))
    return Server(port,context,config)


def main():
    try:
        with server(Path(sys.argv[1])) as listener:
            listener.serve_forever()
    except Exception:
        return 1
