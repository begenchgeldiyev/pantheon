"""Speaker-owned busy time. No transcript or calendar payload belongs here."""
import json
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

if __package__:
    from . import hestia_access as access, hestia_memory as memory, hestia_state as state
else:
    import hestia_access as access, hestia_memory as memory, hestia_state as state


def init(db):
    db.execute('''CREATE TABLE IF NOT EXISTS reported_busy(
        account TEXT, forum TEXT, ref TEXT, revision INTEGER NOT NULL, actor TEXT NOT NULL,
        topic TEXT NOT NULL, message TEXT NOT NULL, start INTEGER NOT NULL, end INTEGER NOT NULL,
        zone TEXT NOT NULL, PRIMARY KEY(account,forum,ref), CHECK(start<end)) WITHOUT ROWID''')


def reported(db, scope, now):
    rows = db.execute('SELECT actor,ref,revision,start,end,zone FROM reported_busy WHERE '+access.KEY+
                      ' AND end>? ORDER BY start,end,ref', (*access._scope(scope),now))
    return [dict(zip(('actor','ref','revision','start','end','zone'),row)) for row in rows]


def _local(db, scope, start, end, now, exclude=None):
    key = access._scope(scope)
    for actor,a,b in db.execute('SELECT actor,start,end FROM reported_busy WHERE '+access.KEY+
                                ' AND start<? AND end>? ORDER BY start,end,ref',(*key,end,max(start,now))):
        yield 'reported',dict(actor=actor,start=max(start,a),end=min(end,b))
    for ref,detail,fence in db.execute('SELECT ref,detail,fence FROM shared_events WHERE '+access.KEY,key):
        if ref==exclude:
            continue
        event = json.loads(detail)
        if not event['cancelled'] and event['start']<end and event['end']>start:
            # A fenced event is unresolved. Block the slot without naming it as confirmed.
            interval = dict(start=max(start,event['start']),end=min(end,event['end']))
            if fence:
                yield 'unresolved',interval
            else:
                yield 'shared',dict(interval,ref=ref)


def conflicts(db, cmd, now):
    if cmd['op'] not in ('calendar.create','calendar.move'):
        return False
    args = cmd['args']
    exclude = args['ref'] if cmd['op']=='calendar.move' else None
    return any(_local(db,cmd['source'],args['start'],args['end'],now,exclude))


def project(db, scope, start, end, busy, now):
    data = dict(ownerCalendar=busy,reported=[],shared=[],busy=[])
    ranges = list(busy)
    for kind,row in _local(db,scope,start,end,now):
        if kind=='unresolved':
            raise ValueError('unresolved shared event')
        data[kind].append(row)
        ranges.append([row['start'],row['end']])
    merged = data['busy']
    for a,b in sorted(ranges):
        if merged and a<=merged[-1][1]:
            merged[-1][1] = max(b,merged[-1][1])
        else:
            merged.append([a,b])
    return data


def _validate(cmd, now):
    op = state.command(cmd)['op']
    args = cmd['args']
    state._fields(args, {'availability.report':'date start end zone', 'availability.change':'date ref start end zone',
                         'availability.same':'date ref start end zone',
                         'availability.clear':'date ref', 'availability.list':''}[op])
    if 'ref' in args:
        state._token(args['ref'])
    if ('ref' in args) != (cmd['revision']>0):
        raise ValueError('invalid revision')
    if 'date' in args:
        state._integer(args['date'])
        if abs(args['date']-now)>600:
            raise ValueError('stale message')
    if 'start' in args:
        state._integer(args['start'])
        state._integer(args['end'])
        if not (args['start']<args['end']<=253402300799 and args['end']>now and
                isinstance(args['zone'],str) and len(args['zone'])<=64):
            raise ValueError('invalid interval')
        ZoneInfo(args['zone'])


def _mutate(db, cmd, key, now):
    src,args = cmd['source'],cmd['args']
    actor = src['actor']
    origin = (src['topic'],src['message'])
    state.change(db,'reported_busy','DELETE FROM reported_busy WHERE '+access.KEY+' AND end<=?',(*key,now))
    if cmd['op'] in ('availability.report','availability.same'):
        # A transcription or RPC can finish after the source was changed in another topic.
        if cmd['op']=='availability.same' and not db.execute(
                'SELECT 1 FROM reported_busy WHERE '+access.KEY+' AND ref=? AND revision=? AND actor<>? '
                'AND topic=? AND CAST(message AS INTEGER)<? AND start=? AND end=? AND zone=?',
                (*key,args['ref'],cmd['revision'],actor,src['topic'],int(src['message']),
                 args['start'],args['end'],args['zone'])).fetchone():
            return memory.CONFLICT
        rev = 1
        ref = uuid4().hex
        state.change(db,'reported_busy','INSERT INTO reported_busy VALUES(?,?,?,?,?,?,?,?,?,?)',
                     (*key,ref,rev,actor,*origin,args['start'],args['end'],args['zone']))
    else:
        rev = cmd['revision']+1
        ref = args['ref']
        where = ' WHERE '+access.KEY+' AND actor=? AND ref=? AND revision=? AND CAST(message AS INTEGER)<?'
        target = (*key,actor,ref,cmd['revision'],int(src['message']))
        if cmd['op']=='availability.clear':
            changed = state.change(db,'reported_busy','DELETE FROM reported_busy'+where,target)
        else:
            changed = state.change(db,'reported_busy',
                                   'UPDATE reported_busy SET revision=?,topic=?,message=?,start=?,end=?,zone=?'+where,
                                   (rev,*origin,args['start'],args['end'],args['zone'],*target))
        if not changed:
            return memory.CONFLICT
    return dict(status='ok',data=dict(ref=ref,revision=rev))


def apply(db, cmd: dict, now: int) -> dict:
    try:
        _validate(cmd,now)
    except (ValueError,TypeError,KeyError,ZoneInfoNotFoundError):
        return memory.DENIED
    src = cmd['source']
    if 'actor' not in src:
        return memory.DENIED
    key = access._scope(src)
    with state.write(db):
        grant = memory._active(db,key)
        admission = dict(v=1,source=src,op='ingress',item='turn',revision=0,args={})
        if (not grant or grant['epoch']!=src['epoch'] or src['actor'] not in grant['pair'] or
                not (memory.lookup(db,src,src['topic']) or {}).get('open') or
                state.receipt(db,admission)!=dict(status='ok',data={})):
            return memory.DENIED
        if cmd['op']=='availability.list':
            return dict(status='ok',data=dict(items=reported(db,src,now)))
        # A retry cannot reinterpret the same statement as a different operation.
        claim = dict(cmd,op='availability',item='turn',args=dict(action=cmd['op'],**cmd['args']))
        if state.claim_in_transaction(db,claim)!='claimed':
            return state.receipt(db,claim)
        outcome = _mutate(db,cmd,key,now)
        state.settle_in_transaction(db,claim,outcome)
        return outcome
