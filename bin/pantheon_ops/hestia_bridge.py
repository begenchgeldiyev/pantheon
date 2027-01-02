"""One authenticated gateway request per process. Never accept a tool envelope directly."""
from contextlib import closing
import json
import os
from pathlib import Path
import secrets
import select
import sys
import time

# Every access check starts a fresh process. Load tool dependencies only for
# the actions that use them; setup still checks the full installation.
from . import hestia_access as access, hestia_memory as memory, hestia_state as state


def hermes(request):
    import subprocess

    path = Path.home()/'hermes-calendar/pantheon-hermes-calendar'
    raw = subprocess.check_output([path], input=json.dumps(request).encode(), timeout=45,
                                  stderr=subprocess.DEVNULL)
    if len(raw) > 65536:
        raise ValueError('invalid calendar response')
    return state.result(json.loads(raw))


def route(db, scope, source, now):
    key = access._scope(scope)
    grant = memory._active(db, key)
    if not grant or source['epoch'] != grant['epoch']:
        return None
    if 'scope' in source:
        if source['scope'] == scope:
            from . import hestia_jobs as jobs
            return jobs.resolve(db, source, now)
    elif (access._scope(source) == key and source['actor'] in grant['pair'] and
          memory.is_open(db, scope, source['topic']) and state.receipt(db, admission(source)) == state.outcome('ok')):
        return dict(scope, topic=source['topic'], epoch=grant['epoch'], open=True, current=True)


def admission(source):
    return dict(v=1, source=source, op='ingress', item='turn', revision=0, args={})


def output(db, scope, request, now):
    cmd = state.command(request['command'])
    source = cmd['source']
    if cmd['op'] != 'output' or len(request['worker']) != 64:
        raise ValueError('invalid receipt')
    # Separate CLI invocations share only this unguessable claim capability.
    db.worker = request['worker']
    state._token(db.worker)
    with state.write(db):
        if request['action'] == 'settle':
            key, = db.execute('SELECT worker FROM receipts WHERE identity=?', (state._keys(cmd)[0],)).fetchone()
            if not secrets.compare_digest(key, db.worker):
                raise ValueError('wrong worker')
            state.settle_in_transaction(db, cmd, request['outcome'])
            return True
        target = route(db, scope, source, now)
        if not target or target['topic'] != cmd['args']['topic']:
            return memory.DENIED
        if request['action'] == 'claim':
            if state.claim_in_transaction(db, cmd) == 'claimed':
                return 'claimed'
            return state.receipt(db, cmd)
        state.submit_in_transaction(db, cmd)
        if 'scope' in source:
            from . import hestia_jobs as jobs
            if not jobs.submit(db, source, now):
                raise ValueError('stale batch')
        return True


def listing(db, scope, src, op, args, now):
    # Expose only shared business identifiers and revisions, never the source
    # message, internal leases, provider mappings or calendar capabilities.
    with state.write(db):
        if not route(db, scope, src, now) or set(args)-{'offset'}:
            return memory.DENIED
        offset = args.get('offset', 0)
        state._integer(offset)
        page = (*access._scope(scope), offset)
        if op == 'calendar.list':
            if not access.current(db, scope)['calendarEnabled']:
                return memory.DENIED
            rows = db.execute('SELECT ref,revision,detail FROM shared_events WHERE '+access.KEY+
                              ' AND fence IS NULL ORDER BY ref LIMIT 21 OFFSET ?', page)
            items = [dict(json.loads(detail), ref=ref, revision=rev) for ref,rev,detail in rows]
        elif op == 'watch.list':
            rows = db.execute('SELECT ref,revision,criteria,threshold,deadline,cadence FROM watches WHERE '+access.KEY+
                              ' AND stopped=0 AND deadline>? ORDER BY ref LIMIT 21 OFFSET ?', (*page[:2],now,offset))
            items = [dict(ref=ref,revision=rev,criteria=json.loads(criteria),threshold=threshold,deadline=end,cadence=cadence)
                     for ref,rev,criteria,threshold,end,cadence in rows]
        else:
            rows = db.execute('SELECT ref,revision,details FROM purchases WHERE '+access.KEY+
                              ' ORDER BY day DESC,ref LIMIT 21 OFFSET ?', page)
            items = []
            cashback_fields = ('expected','received','expectedDate','receivedDate','final')
            for ref,rev,detail in rows:
                item = json.loads(detail)
                gift = item['input'].get('gift')
                cashback = {recipient:{k:entry[k] for k in cashback_fields}
                            for recipient,entry in item.get('cashback',{}).items()}
                items.append(dict(ref=ref, revision=rev, amount=item['input']['amount'],
                    cashback=cashback,
                    gift=None if gift is None else {k:gift[k] for k in ('from','amount')}, **{
                    k:item[k] for k in ('date','purpose','category','currency','payer','trip','kopecks','rate','rateSource')}))
        return state.outcome('ok', items=items[:20], next=offset+20 if len(items)>20 else None)


def invoke(db, scope, request, now):
    cmd = state.command(request['command'])
    src, op, args = cmd['source'], cmd['op'], cmd['args']
    if 'actor' not in src or not route(db, scope, src, now):
        return memory.DENIED
    if op == 'context' and not args:
        from . import hestia_budget as budget
        return state.outcome('ok', facts=memory.facts(db, scope), trip=budget.topic_trip(db, src)[1])
    if op in ('calendar.list','budget.list','watch.list'):
        return listing(db, scope, src, op, args, now)
    if op == 'clock':
        from . import hestia_jobs as jobs
        state._fields(args, 'local zone')
        return state.outcome('ok', instant=jobs.local(args['local'], args['zone']))
    if op.startswith('memory.'):
        return memory.remember(db, cmd)
    if op.startswith('availability.'):
        from . import hestia_availability as availability
        return availability.apply(db,cmd,now)
    if op.startswith('calendar.'):
        from . import hestia_calendar as calendar
        if op=='calendar.busy':
            return calendar.availability_for(db,cmd,hermes)
        return calendar.calendar(db, cmd, hermes)
    if op.startswith('reminder.'):
        from . import hestia_jobs as jobs
        return jobs.manual(db, cmd, now)
    if op.startswith('watch.'):
        from . import hestia_watches as watches
        return watches.manage(db, cmd, now, rule=request.get('rule'))
    if op.startswith('budget.'):
        from . import hestia_budget as budget
        if op == 'budget.totals':
            return state.outcome('ok', **budget.totals(db, scope, args))
        return budget.record_purchase(db, cmd, request.get('quote'))
    return memory.DENIED


def _confirm_report():
    # Bound the write lock even if the gateway disappears or stops responding.
    print('ready',flush=True)
    return bool(select.select([sys.stdin],[],[],1)[0]) and os.read(0,7)==b'commit\n'


def dispatch(db, scope, request):
    action = request['action']
    now = int(time.time())
    if action in ('setup', 'decode'):
        from . import hestia_media as media
    if action in ('setup', 'event', 'reconcile'):
        from . import hestia_calendar as calendar
    if action in ('setup', 'polls', 'report', 'acceptReport', 'suggest'):
        from . import hestia_watches as watches
    if action == 'setup':
        from . import hestia_budget as budget
        media.inventory()
        from PIL import Image  # Verify the decoder is installed before admission.
        if hermes({'action':'prepare'}) != state.outcome('ok'):
            raise ValueError('missing calendar adapter')
        grant = access.configure(db, scope, pair=request['pair'], bot=request['bot'])
        with state.write(db):
            memory._init(db)
            calendar.init(db)
            watches._init(db)
            budget._init(db)
            watches.reconcile_prices(db,scope,request['prices'])
        return grant
    grant = access.current(db, scope)
    if action == 'grant':
        return grant
    if action == 'controls':
        return access.controls(db, scope, owner_paused=request['paused'], calendar_enabled=request['calendarEnabled'])
    if action == 'begin':
        return access.begin_check(db, scope)
    if action == 'observe':
        return access.observe(db, scope, request['evidence'])
    if action == 'topic':
        memory.topic(db, scope, request['topic'], request['sequence'], name=request.get('name'), opened=request.get('opened'))
        return memory.lookup(db, scope, request['topic'])
    if action == 'discover':
        topic = request['topic']
        if not memory.lookup(db, scope, topic):
            memory.topic(db, scope, topic, request['sequence'], name=topic, opened=True)
        return None
    if action == 'event':
        from . import hestia_jobs as jobs
        with state.write(db):
            if access.current(db, scope)['calendarEnabled'] and route(db, scope, request['source'], now):
                event = calendar.event(db, scope, request['ref'])
                if event:
                    event['effectiveReminder'] = jobs.effective_reminder(db, scope, event)
                return event
    if action == 'admit':
        cmd = state.command(admission(request['source']))
        src = cmd['source']
        with state.write(db):
            saved = memory._active(db, access._scope(scope))
            if (not saved or access._scope(src) != access._scope(scope) or saved['epoch'] != src['epoch'] or
                    src['actor'] not in saved['pair'] or not memory.is_open(db, scope, src['topic']) or
                    state.claim_in_transaction(db, cmd) != 'claimed'):
                return False
            # Advance the existing Telegram topic sequence in the admission
            # transaction, so Hermes sees corrections even during a slow lookup.
            message=int(src['message'])
            state.change(db,'topics','UPDATE topics SET sequence=? WHERE '+access.KEY+' AND topic=? AND sequence<?',
                         (message,*access._scope(scope),src['topic'],message))
            state.settle_in_transaction(db, cmd, state.outcome('ok'))
            return True
    if action == 'resolve':
        return route(db, scope, request['source'], now)
    if action in ('claim','submit','settle'):
        return output(db, scope, request, now)
    if action == 'invoke':
        return invoke(db, scope, request, now)
    if action == 'decode' and route(db, scope, request['source'], now):
        from base64 import b64decode
        from io import BytesIO
        return media.extract(BytesIO(b64decode(request['data'], validate=True)),dict(media.MAXIMUM,mime=request['mime']))
    if action == 'due':
        from . import hestia_jobs as jobs
        return jobs.due(db, scope, now)
    if action == 'polls':
        return watches.polls(db, scope, now)
    if action == 'pollCurrent':
        src = request['source']
        key = access._scope(scope)
        row = db.execute('SELECT topic FROM watches WHERE '+access.KEY+
                         ' AND ref=? AND revision=? AND lease=? AND deadline>? AND stopped=0',
                         (*key,src['job'],src['revision'],src['occurrence'],now)).fetchone()
        return bool(row and scope == src['scope'] and memory._active(db,key) and grant['epoch']==src['epoch'] and
                    0<=now-src['occurrence']<120 and memory.is_open(db, scope, row[0]))
    if action in ('report','acceptReport') and request['source']['scope'] == scope:
        return watches.observe_watch(db, request['source'], request['observation'], now, preview=action=='report',
                                     confirm=_confirm_report,authority=request.get('authority'))
    if action == 'suggest' and request['epoch'] == grant['epoch']:
        return watches.suggest(db, scope, request['idea'], now)
    if action == 'reconcile':
        return calendar.reconcile(db, scope, grant['epoch'], hermes)
    raise ValueError('unknown action')


def main():
    try:
        if len(sys.argv) != 1:
            return 2
        home = Path.home()
        path = home/'.config/pantheon/hestia.key'
        if path.resolve(strict=True) != path:
            return 2
        with os.fdopen(os.open(path, os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)) as stream:
            state._private(os.fstat(stream.fileno()))
            key = stream.read(129).strip()
        token = sys.stdin.buffer.readline(66).decode().rstrip('\n')
        if len(key) != 64 or not secrets.compare_digest(key, token):
            return 2
        raw = sys.stdin.buffer.readline(46*1024**2+1)
        if len(raw)>46*1024**2:
            return 2
        request = json.loads(raw)
        if request['action'] != 'decode' and len(raw)>65536:
            return 2
        scope = request.pop('scope')
        state._fields(scope, 'account forum')
        with closing(state.open_store(home/'.local/state/pantheon/hestia')) as db:
            value = dispatch(db, scope, request)
        print(json.dumps(value,ensure_ascii=False))
    except Exception:
        return 2
    return 0
