"""Shared side of the calendar: only approved commands from the trusted adapter."""
import json
import secrets
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

if __package__:
    from . import hestia_access as access, hestia_memory as memory, hestia_state as state
else:
    import hestia_access as access
    import hestia_memory as memory
    import hestia_state as state


def result(status, **data):
    return dict(status=status,data=data)


def init(db):
    db.execute('''CREATE TABLE IF NOT EXISTS shared_events(
        account TEXT,forum TEXT,ref TEXT,revision INTEGER NOT NULL,detail TEXT NOT NULL,
        fence TEXT,PRIMARY KEY(account,forum,ref)) WITHOUT ROWID''')
    db.execute('''CREATE TABLE IF NOT EXISTS calendar_requests(
        identity TEXT PRIMARY KEY, ref TEXT NOT NULL, capability TEXT NOT NULL, pending TEXT NOT NULL,
        FOREIGN KEY(identity) REFERENCES receipts) WITHOUT ROWID''')


def event(db, scope, ref):
    row = db.execute('SELECT revision,detail,fence FROM shared_events WHERE account=? AND forum=? AND ref=?',
                     (*access._scope(scope),ref)).fetchone()
    if row:
        return dict(json.loads(row[1]),ref=ref,revision=row[0],fenced=row[2] is not None)


def permitted(db, cmd, epoch=None):
    src = cmd['source']
    grant = access.current(db,src)
    return (grant['verified'] and grant['calendarEnabled'] and not grant['ownerPaused'] and
            not grant['membershipPaused'] and (src['epoch'] if epoch is None else epoch)==grant['epoch'] and
            src['actor'] in grant['pair'] and
            (memory.lookup(db,src,src['topic']) or {}).get('open') is True)


def validate(cmd):
    state.command(cmd)
    op = cmd['op'].removeprefix('calendar.')
    args = cmd['args']
    fields = {'busy':'start end','create':'start end title zone kind','move':'start end ref zone','cancel':'ref'}
    if 'actor' not in cmd['source'] or cmd['op'] != 'calendar.'+op or op not in fields:
        raise ValueError('unsupported calendar action')
    state._fields(args,fields[op])
    if (cmd['revision']==0) != (op in ('busy','create')):
        raise ValueError('invalid revision')
    if 'ref' in args:
        state._token(args['ref'])
    if 'start' in args:
        start,end = args['start'],args['end']
        if not (type(start) is int and type(end) is int and 0 <= start < end <= 253402300799 and end-start <= 366*86400):
            raise ValueError('invalid interval')
    if 'zone' in args:
        ZoneInfo(args['zone'])
    if op=='create' and (not isinstance(args['title'],str) or not 1 <= len(args['title'].strip()) <= 200 or
                         args['kind'] not in ('cinema','restaurant','flight','birthday','task','other')):
        raise ValueError('invalid event')
    return op


def _reserve(db, cmd, op):
    src,args = cmd['source'],cmd['args']
    key,fingerprint = state._keys(cmd)
    with state.write(db):
        init(db)
        if not permitted(db,cmd):
            return result('denied')
        previous = state.receipt(db,cmd)
        if previous:
            if previous['status']!='unknown':
                return previous
            ref,token = db.execute('SELECT ref,capability FROM calendar_requests WHERE identity=?',(key,)).fetchone()
        else:
            ref = args.get('ref') or secrets.token_hex(16)
            if op in ('move','cancel'):
                old = event(db,src,ref)
                if not old:
                    return result('denied')
                if old['revision']!=cmd['revision'] or old['cancelled'] or old['fenced']:
                    return result('conflict')
                state.change(db,'shared_events','UPDATE shared_events SET fence=? WHERE account=? AND forum=? AND ref=?',
                           (key,*access._scope(src),ref))
            token = secrets.token_hex(32)
            # The event fence and submission must survive a crash together.
            state.change(db,'receipts','''INSERT INTO receipts(identity,fingerprint,worker,phase,calendar_ref)
                          VALUES(?,?,?,'submitted',?)''',(key,fingerprint,db.worker,ref))
            state.change(db,'calendar_requests','INSERT INTO calendar_requests VALUES(?,?,?,?)',(key,ref,token,json.dumps(cmd)))
        return dict(command=cmd,ref=ref,capability=token,reconcile=bool(previous),epoch=src['epoch'])


def _publish(db,cmd,op,ref,outcome,epoch,background):
    key,_ = state._keys(cmd)
    scope = access._scope(cmd['source'])
    with state.write(db):
        saved = state.receipt(db,cmd)
        if not permitted(db,cmd,epoch):
            return result('denied')
        if saved['status'] != 'unknown':
            return saved
        if outcome['status']=='unknown':
            return outcome
        if op!='busy' and outcome['status']=='ok':
            if __package__:
                from .hestia_jobs import sync_event
            else:
                from hestia_jobs import sync_event
            previous = event(db,cmd['source'],ref)
            rev = cmd['revision']+1
            if outcome['data'] != dict(ref=ref,revision=rev):
                return result('unknown')
            if op=='create':
                detail = dict(cmd['args'],topic=cmd['source']['topic'],cancelled=False)
            else:
                detail = json.loads(db.execute('SELECT detail FROM shared_events WHERE account=? AND forum=? '
                                               'AND ref=? AND fence=?',(*scope,ref,key)).fetchone()[0])
                if op=='move':
                    detail.update({k:v for k,v in cmd['args'].items() if k!='ref'})
                else:
                    detail['cancelled']=True
            state.change(db,'shared_events','INSERT INTO shared_events VALUES(?,?,?,?,?,NULL) ON CONFLICT(account,forum,ref) '
                       'DO UPDATE SET revision=excluded.revision,detail=excluded.detail,fence=NULL',
                       (*scope,ref,rev,json.dumps(detail)))
            sync_event(db,previous,dict(detail,account=scope[0],forum=scope[1],ref=ref,revision=rev),
                       notice=(op,cmd['source']['topic']) if background else None)
        elif outcome['status']!='conflict':
            state.change(db,'shared_events','UPDATE shared_events SET fence=NULL WHERE fence=?',(key,))
        state.change(db,'calendar_requests','DELETE FROM calendar_requests WHERE identity=?',(key,))
        state.settle_in_transaction(db,cmd,outcome)
        return outcome


def calendar(db, cmd: dict, hermes) -> dict:
    try:
        op = validate(cmd)
        request = _reserve(db,cmd,op)
    except (ValueError,TypeError,KeyError,ZoneInfoNotFoundError):
        return result('denied')
    if 'status' in request:
        return request
    return _dispatch(db,request,op,hermes)


def reconcile(db,scope,epoch,hermes):
    """Recover submitted writes only. A new epoch permits readback, never a new write."""
    with state.write(db):
        init(db)
        rows=db.execute('SELECT ref,capability,pending FROM calendar_requests').fetchall()
    completed=0
    for ref,token,pending in rows:
        cmd=json.loads(pending)
        op=validate(cmd)
        if op=='busy' or access._scope(cmd['source'])!=access._scope(scope) or not permitted(db,cmd,epoch):
            continue
        request=dict(command=cmd,ref=ref,capability=token,reconcile=True,epoch=epoch)
        if _dispatch(db,request,op,hermes,background=True)['status']=='ok':
            completed+=1
    return completed


def _dispatch(db,request,op,hermes,*,background=False):
    cmd=request['command']
    try:
        outcome = state.result(hermes(request))
        # A refused readback says nothing about an earlier provider write.
        if request['reconcile'] and op!='busy' and outcome['status']=='denied':
            return result('unknown')
        if op=='busy' and outcome['status']=='ok':
            busy = outcome['data']['busy']
            if not isinstance(busy,list) or not all(type(pair) is list and len(pair)==2 and
                    all(type(i) is int for i in pair) and cmd['args']['start']<=pair[0]<pair[1]<=cmd['args']['end']
                    for pair in busy):
                return result('unknown')
            outcome = result('ok',busy=busy)
        elif outcome['status']=='clarify':
            outcome = result('clarify')
    except Exception:
        return result('unknown')
    return _publish(db,cmd,op,request['ref'],outcome,request['epoch'],background)
