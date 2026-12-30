"""Hermes-only event ownership and conditional provider operations."""
from contextlib import closing
from datetime import datetime, timezone
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import secrets
import sys
import time
from typing import Protocol
from urllib.parse import quote, urlencode
from uuid import uuid4
from zoneinfo import ZoneInfo

if __package__:
    from . import hestia_calendar as shared, hestia_state as state
else:
    import hestia_calendar as shared
    import hestia_state as state

result = shared.result


class CalendarProvider(Protocol):
    def occupied(self, start: int, end: int) -> list[dict]: ...
    def read(self, key: str) -> dict | None: ...
    def write(self, op: str, key: str, etag: str | None, marker: str, fields: dict) -> None: ...


def _utc(seconds):
    return datetime.fromtimestamp(seconds,timezone.utc).isoformat()


def _instant(value,zone):
    if 'dateTime' in value:
        parsed=datetime.fromisoformat(value['dateTime'])
        if parsed.utcoffset() is None:
            raise ValueError('missing offset')
    else:
        parsed=datetime.fromisoformat(value['date']).replace(tzinfo=ZoneInfo(zone))
    if parsed.microsecond:
        raise ValueError('unexpected fractional timestamp')
    return int(parsed.timestamp())


class GoogleCalendar:
    """Fixed Google calendar. Never accept a URL, query or calendar from a request."""
    def __init__(self, calendar, transport):
        if not isinstance(calendar,str) or not calendar.strip() or calendar in ('.','..','primary'):
            raise ValueError('missing calendar')
        self.path='/calendar/v3/calendars/'+quote(calendar,safe='')+'/events'
        self.transport=transport

    def occupied(self,start,end):
        query=dict(timeMin=_utc(start),timeMax=_utc(end),singleEvents='true',showDeleted='false',
                   fields='timeZone,nextPageToken,items(id,start,end,status,transparency)')
        for _ in range(100):
            page=self.transport('GET',self.path+'?'+urlencode(query),{},None)
            if not isinstance(page['items'],list):
                raise ValueError('incomplete page')
            for item in page['items']:
                if item.get('status')=='cancelled' or item.get('transparency')=='transparent':
                    continue
                yield dict(id=item['id'],start=_instant(item['start'],page.get('timeZone')),
                           end=_instant(item['end'],page.get('timeZone')))
            if not page.get('nextPageToken'):
                return
            query['pageToken']=page['nextPageToken']
        raise ValueError('incomplete calendar')

    def read(self,key):
        item=self.transport('GET',self.path+'/'+quote(key,safe=''),{},None)
        row=dict(id=item['id'],etag=item.get('etag'),cancelled=item.get('status')=='cancelled')
        if not row['cancelled']:
            row.update(start=_instant(item['start'],None),end=_instant(item['end'],None),title=item.get('summary'),
                       marker=item.get('extendedProperties',{}).get('private',{}).get('hestiaRequest'))
        return row

    def write(self,op,key,etag,marker,fields):
        path=self.path+'/'+quote(key,safe='')
        if op=='cancel':
            self.transport('DELETE',path,{'If-Match':etag},None)
            return
        data={k:dict(dateTime=_utc(fields[k]),timeZone=fields['zone']) for k in ('start','end')}
        data['extendedProperties']={'private':{'hestiaRequest':marker}}
        if op=='create':
            self.transport('POST',self.path,{},dict(data,id=key,summary=fields['title']))
        elif op=='move':
            self.transport('PATCH',path,{'If-Match':etag},data)
        else:
            raise ValueError('unsupported write')


def _private(path):
    if path.resolve(strict=True)!=path:
        raise ValueError('aliased calendar settings')
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW),'rb') as stream:
        state._private(os.fstat(stream.fileno()))
        value=stream.read(8193)
        if not value or len(value)>8192:
            raise ValueError('invalid calendar settings')
        return value.decode().strip()


def _bearer(token):
    if not isinstance(token,str) or not token or not token.isascii() or not token.isprintable() or ' ' in token:
        raise ValueError('invalid credential')
    return token


def _mcp_bearer():
    root=Path.home()/'.openclaw'
    accounts=json.loads(_private(root/'credentials.google.token.json'))
    if set(accounts)!={'normal'} or accounts['normal'].get('token_type')!='Bearer':
        raise ValueError('unexpected calendar account')
    auth=accounts['normal']
    if auth['expiry_date']>(time.time()+90)*1000:
        return _bearer(auth['access_token'])
    # MCP owns its credential files. Renew only for this short-lived Hermes
    # process, without racing MCP's persisted updates or exposing a refresh key.
    client=json.loads(_private(root/'credentials.google.json'))['installed']
    if client.get('token_uri')!='https://oauth2.googleapis.com/token':
        raise ValueError('unexpected calendar issuer')
    form=urlencode(dict(client_id=_bearer(client['client_id']),client_secret=_bearer(client['client_secret']),
                        grant_type='refresh_token',refresh_token=_bearer(auth['refresh_token']))).encode()
    with closing(HTTPSConnection('oauth2.googleapis.com',timeout=8)) as conn:
        conn.request('POST','/token',body=form,headers={'Content-Type':'application/x-www-form-urlencoded'})
        response=conn.getresponse()
        raw=response.read(16385)
        if response.status!=200 or len(raw)>16384:
            raise ValueError('calendar renewal failed')
        fresh=json.loads(raw)
        if fresh.get('token_type')!='Bearer' or type(fresh.get('expires_in')) is not int or fresh['expires_in']<=90:
            raise ValueError('invalid calendar renewal')
        return _bearer(fresh.get('access_token'))


def _google(token,method,path,headers,data):
    with closing(HTTPSConnection('www.googleapis.com',timeout=10)) as conn:
        conn.request(method,path,body=json.dumps(data).encode() if data is not None else None,
                     headers={**headers,'Content-Type':'application/json','Authorization':'Bearer '+token})
        response=conn.getresponse()
        raw=response.read(2**20+1)
        if response.status not in (200,201,204) or len(raw)>2**20:
            raise ValueError('calendar unavailable')
        return json.loads(raw) if raw else {}


def google_provider(calendar):
    # Resolve lazily: setup, denied requests and receipt replay are local.
    verified=None
    def transport(method,path,headers,data):
        nonlocal verified
        mode=_private(Path.home()/'.config/pantheon/hermes-calendar.token')
        if mode=='google-mcp:normal':
            if verified is None:
                token=_mcp_bearer()
                endpoint='/calendar/v3/users/me/calendarList/'+quote(calendar,safe='')+'?fields=id,primary,accessRole'
                entry=_google(token,'GET',endpoint,{},None)
                if entry.get('id')!=calendar or entry.get('primary') is not True or entry.get('accessRole')!='owner':
                    raise ValueError('calendar identity mismatch')
                verified=token
            return _google(verified,method,path,headers,data)
        return _google(_bearer(mode),method,path,headers,data)
    return GoogleCalendar(calendar,transport)


def _authorized(db, request):
    cmd = request['command']
    key,_ = state._keys(cmd)
    row = db.execute('SELECT ref,capability FROM calendar_requests WHERE identity=?',(key,)).fetchone()
    return (row and row[0]==request['ref'] and secrets.compare_digest(row[1],request['capability']) and
            type(request['epoch']) is int and (request['reconcile'] or request['epoch']==cmd['source']['epoch']) and
            state.receipt(db,cmd)==result('unknown') and shared.permitted(db,cmd,request['epoch']))


def _intervals(db, provider, start, end, *, identity=None, exclude=None):
    # Snapshot other reservations before reading Google. A concurrent write
    # may finish and retire its reservation while the provider is paging.
    intervals=[[max(start,a),min(end,b)] for a,b in db.execute(
        'SELECT starts,ends FROM writes WHERE identity IS NOT ? AND starts<? AND ends>?',
        (identity,end,start))]
    for row in provider.occupied(start,end):
        if (not isinstance(row['id'],str) or not row['id'] or type(row['start']) is not int or
                type(row['end']) is not int or row['start']>=row['end']):
            raise ValueError('incomplete calendar data')
        if row['id'] != exclude and row['start'] < end and start < row['end']:
            intervals.append([max(start,row['start']),min(end,row['end'])])
    merged=[]
    for a,b in sorted(intervals):
        if merged and a<=merged[-1][1]:
            merged[-1][1]=max(merged[-1][1],b)
        else:
            merged.append([a,b])
    return merged


def prepare(db, provider):
    """Initialize an empty, recoverable calendar store without provider I/O."""
    with state.write(db):
        if isinstance(provider,GoogleCalendar):
            db.execute('CREATE TABLE IF NOT EXISTS fixed_calendar(id INTEGER PRIMARY KEY CHECK(id=1),path TEXT NOT NULL)')
            state.change(db,'fixed_calendar','INSERT OR IGNORE INTO fixed_calendar VALUES(1,?)',(provider.path,))
            if db.execute('SELECT path FROM fixed_calendar').fetchone()[0]!=provider.path:
                raise ValueError('calendar binding changed')
        db.execute('''CREATE TABLE IF NOT EXISTS owned_events(
            account TEXT,forum TEXT,ref TEXT,revision INTEGER NOT NULL,provider_id TEXT NOT NULL UNIQUE,
            etag TEXT NOT NULL, cancelled INTEGER NOT NULL,PRIMARY KEY(account,forum,ref)) WITHOUT ROWID''')
        db.execute('''CREATE TABLE IF NOT EXISTS writes(
            identity TEXT PRIMARY KEY,provider_id TEXT NOT NULL,etag TEXT,marker TEXT NOT NULL,
            starts INTEGER,ends INTEGER) WITHOUT ROWID''')


def _begin(db, request, op):
    cmd,ref = request['command'],request['ref']
    src=cmd['source']
    key,fingerprint=state._keys(cmd)
    with state.write(db):
        saved = state.receipt(db,cmd)
        if saved:
            if saved['status']!='unknown':
                return saved
            return (*db.execute('SELECT provider_id,etag,marker FROM writes WHERE identity=?',(key,)).fetchone(),True)
        if request['reconcile']:
            return result('unknown')
        start,end=cmd['args'].get('start'),cmd['args'].get('end')
        row=db.execute('SELECT revision,provider_id,etag,cancelled FROM owned_events WHERE account=? AND forum=? AND ref=?',
                       (src['account'],src['forum'],ref)).fetchone()
        if op=='create':
            if row:
                return result('conflict')
            provider_id,etag=uuid4().hex,None
        elif not row or row[3] or row[0]!=cmd['revision'] or cmd['args']['ref']!=ref:
            return result('denied')
        else:
            provider_id,etag=row[1:3]
        marker=uuid4().hex
        state.change(db,'receipts','''INSERT INTO receipts(identity,fingerprint,worker,phase,calendar_ref)
                      VALUES(?,?,?,'submitted',?)''',(key,fingerprint,db.worker,ref))
        state.change(db,'writes','INSERT INTO writes VALUES(?,?,?,?,?,?)',(key,provider_id,etag,marker,start,end))
        return provider_id,etag,marker,False


def _finish(db,request,status,observed=None,**data):
    cmd,ref=request['command'],request['ref']
    src=cmd['source']
    with state.write(db):
        saved=state.receipt(db,cmd)
        if saved['status']!='unknown':
            return saved
        outcome=result(status,**data)
        if observed:
            revision=cmd['revision']+1
            state.change(db,'owned_events','''INSERT INTO owned_events VALUES(?,?,?,?,?,?,?) ON CONFLICT(account,forum,ref)
                DO UPDATE SET revision=excluded.revision,etag=excluded.etag,cancelled=excluded.cancelled''',
                (src['account'],src['forum'],ref,revision,observed['id'],observed.get('etag') or '',cmd['op']=='calendar.cancel'))
            outcome=result('ok',ref=ref,revision=revision)
        state.change(db,'writes','DELETE FROM writes WHERE identity=?',(state._keys(cmd)[0],))
        state.settle_in_transaction(db,cmd,outcome)
        return outcome


def execute(db, request: dict, provider: CalendarProvider, *, authority) -> dict:
    try:
        state._fields(request,'command ref capability reconcile epoch')
        cmd=request['command']
        op=shared.validate(cmd)
        if type(request['reconcile']) is not bool or not _authorized(authority,request):
            return result('denied')
        prepare(db,provider)
    except Exception:
        return result('denied')
    args=cmd['args']
    try:
        if op=='busy':
            busy=_intervals(db,provider,args['start'],args['end'])
            return result('ok',busy=busy) if len(busy)<=shared.MAX_BUSY else result('failed')
        started=_begin(db,request,op)
        if isinstance(started,dict):
            return started
        key,etag,marker,reconcile=started
        if not reconcile:
            try:
                if op!='create':
                    current=provider.read(key)
                    if not current or current['id']!=key or current['etag']!=etag or current.get('cancelled'):
                        return _finish(db,request,'conflict')
                if op!='cancel':
                    start,end=args['start'],shared.check_end(args)
                    busy=_intervals(db,provider,start,end,identity=state._keys(cmd)[0],
                                    exclude=key if op=='move' else None)
                    if busy and busy[0][0]<args['end']:
                        if len(busy)>shared.MAX_BUSY:
                            return _finish(db,request,'clarify')
                        return _finish(db,request,'clarify',start=start,end=end,busy=busy)
            except Exception:
                return _finish(db,request,'failed')
            fields={k:args[k] for k in ('title','start','end','zone') if k in args}
            if not _authorized(authority,request):
                return _finish(db,request,'denied')
            provider.write(op,key,etag,marker,fields)
        observed=provider.read(key)
        if not observed or observed['id']!=key:
            return result('unknown')
        if op=='cancel':
            # Only the mapped ID may be retired. Deleted events can lose private metadata.
            if observed.get('cancelled') is not True:
                return result('unknown')
        elif (not observed.get('etag') or observed['etag']==etag or observed.get('marker')!=marker or observed.get('cancelled') or
              any(observed.get(k)!=args[k] for k in ('start','end')) or
              (op=='create' and observed.get('title')!=args['title'])):
            return result('unknown')
        return _finish(db,request,'ok',observed)
    except Exception:
        # A transport exception never proves non-submission. Only readback can settle it.
        return result('unknown')


def main():
    outcome=result('denied')
    try:
        if len(sys.argv)!=1:
            raise ValueError('no arguments allowed')
        raw=sys.stdin.buffer.read(16385)
        if len(raw)>16384:
            raise ValueError('oversize request')
        request=json.loads(raw)
        home=Path.home()
        root=home/'.local/state/pantheon'
        provider=google_provider(_private(home/'.config/pantheon/hermes-calendar.id'))
        if request=={'action':'prepare'}:
            with closing(state.open_store(root/'hermes-calendar')) as db:
                prepare(db,provider)
                outcome=result('ok')
        else:
            state._fields(request,'command ref capability reconcile epoch')
            with closing(state.open_store(root/'hestia')) as authority, closing(state.open_store(root/'hermes-calendar')) as db:
                outcome=execute(db,request,provider,authority=authority)
    except Exception:
        outcome=result('unknown')
    print(json.dumps(outcome))
