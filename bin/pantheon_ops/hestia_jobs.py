"""Topic reminders and restart-safe batches. All instants are UTC seconds."""
from datetime import datetime, time as wall, timedelta
import json
import time
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

if __package__:
    from . import hestia_state as state, hestia_access as access, hestia_memory as memory
else:
    import hestia_state as state
    import hestia_access as access
    import hestia_memory as memory


def local(value, zone='Asia/Tomsk'):
    if not isinstance(value,str) or 'T' not in value or not zone:
        raise ValueError('missing local time')
    naive=datetime.fromisoformat(value)
    if naive.tzinfo or naive.microsecond:
        raise ValueError('expected local clock to seconds')
    try:
        tz=ZoneInfo(zone)
    except ZoneInfoNotFoundError as exc:
        raise ValueError('unknown zone') from exc
    instants={int(naive.replace(tzinfo=tz,fold=i).timestamp()) for i in (0,1)}
    if len(instants)!=1 or datetime.fromtimestamp(min(instants),tz).replace(tzinfo=None)!=naive:
        raise ValueError('ambiguous or missing local time')
    return instants.pop()


def _requested_at(args):
    rule=args['reminder']
    return rule['at'] if 'at' in rule else args['start']-rule['offset']


DEFAULT_OFFSETS={'restaurant':7200,'cinema':3600,'task':0}


def times(plan, offsets=None):
    start,zone,kind=plan['start'],plan['zone'],plan['kind']
    if offsets is not None:
        return sorted({start-o for o in offsets if o>0 or kind!='flight'})
    if 'reminder' in plan:
        at=_requested_at(plan)
        return [at] if kind!='flight' or at<start else []
    if kind in DEFAULT_OFFSETS:
        return [start-DEFAULT_OFFSETS[kind]]
    if kind not in ('birthday','flight'):
        return []
    clock=datetime.fromtimestamp(start,ZoneInfo(zone)).replace(tzinfo=None)
    morning=datetime.combine(clock.date(),wall(9))
    if kind=='birthday':
        return [local(d.isoformat(),zone) for d in (morning-timedelta(days=7),morning)]
    midnight=local(datetime.combine(clock.date(),wall()).isoformat(),zone)
    day=max(midnight,min(local(morning.isoformat(),zone),start-7200))
    week=local((clock-timedelta(days=7)).isoformat(),zone)
    return sorted({at for at in (week,start-86400,day) if at<start})


KEY='account=? AND forum=?'
DENIED=dict(status='denied',data={})
CONFLICT=dict(status='conflict',data={})


def _single_rule(plan,offsets):
    if plan['cancelled']:
        return None
    if offsets is None:
        if 'reminder' in plan:
            return plan['reminder'] if times(plan) else None
        if plan['kind'] not in DEFAULT_OFFSETS:
            return None
    instants=times(plan,offsets)
    if len(instants)==1:
        return dict(offset=plan['start']-instants[0])


def effective_reminder(db,scope,event):
    key=access._scope(scope)
    row=db.execute('SELECT detail,offsets FROM reminder_plans WHERE '+KEY+' AND ref=?',
                   (*key,event['ref'])).fetchone()
    if row:
        plan=json.loads(row[0])
        if dict(plan,fenced=event['fenced'])==dict(event,account=key[0],forum=key[1]):
            return _single_rule(plan,json.loads(row[1]) if row[1] is not None else None)


def _init(db):
    db.execute('''CREATE TABLE IF NOT EXISTS reminder_plans(
        account TEXT,forum TEXT,ref TEXT,detail TEXT NOT NULL,offsets TEXT,version INTEGER NOT NULL,
        scheduled_at INTEGER NOT NULL,pruned_at INTEGER NOT NULL,
        PRIMARY KEY(account,forum,ref)) WITHOUT ROWID''')
    db.execute('''CREATE TABLE IF NOT EXISTS reminders(
        account TEXT,forum TEXT,ref TEXT,revision INTEGER NOT NULL,topic TEXT NOT NULL,
        at INTEGER NOT NULL,expires INTEGER NOT NULL,body TEXT NOT NULL,plan TEXT,
        batch TEXT,submitted INTEGER NOT NULL DEFAULT 0,epoch INTEGER NOT NULL,authority TEXT,PRIMARY KEY(account,forum,ref)) WITHOUT ROWID''')
    if 'authority' not in {r[1] for r in db.execute('PRAGMA table_info(reminders)')}:
        raise ValueError('incompatible reminder store')
    db.execute('''CREATE TABLE IF NOT EXISTS reminder_batches(
        id TEXT PRIMARY KEY,account TEXT,forum TEXT,epoch INTEGER,topic TEXT,occurrence INTEGER,
        members INTEGER NOT NULL) WITHOUT ROWID''')


def _insert(db,key,topic,at,expires,body,plan=None,revision=1,*,authority=None):
    row=db.execute('SELECT ref,revision FROM reminders WHERE '+KEY+' AND topic=? AND at=? AND body=? '
                   'AND submitted=0 AND (? IS NULL OR plan=?)',(*key,topic,at,body,plan,plan)).fetchone()
    if row:
        return dict(ref=row[0],revision=row[1])
    ref=uuid4().hex
    epoch=access.current(db,dict(account=key[0],forum=key[1]))['epoch']
    state.change(db,'reminders','INSERT INTO reminders VALUES(?,?,?,?,?,?,?,?,?,NULL,0,?,?)',(*key,ref,revision,topic,at,expires,body,plan,epoch,authority))
    return dict(ref=ref,revision=revision)


def occurrences(plan,offsets,scheduled_at=None):
    if plan['cancelled']:
        return
    for at in times(plan,offsets):
        if scheduled_at is None or at>scheduled_at:
            expires=plan['start'] if plan['kind'] in ('flight','cinema','restaurant') else max(plan['start'],at+3600)
            if plan['kind']!='flight' and 'reminder' in plan and offsets is None and at>=expires:
                expires=at+3600
            yield at,expires


def _manual_matches(db,key,topic,title,at,original_at,now):
    return db.execute('SELECT ref FROM reminders WHERE '+KEY+' AND topic=? AND body=? AND at IN (?,?) '
                      'AND plan IS NULL AND authority IS NULL AND submitted=0 AND expires>? LIMIT 2',
                      (*key,topic,title,at,original_at,now)).fetchall()


def _proposed_schedule(db,key,cmd):
    args,src=cmd['args'],cmd['source']
    offsets=None
    if cmd['op']=='calendar.move':
        detail,rules=db.execute('SELECT detail,offsets FROM reminder_plans WHERE '+KEY+' AND ref=?',
                                (*key,args['ref'])).fetchone()
        plan=dict(json.loads(detail),**args)
        if rules and 'reminder' not in args:
            offsets=json.loads(rules)
    else:
        plan=dict(args,topic=src['topic'])
    return plan,offsets


def needs_clarification(db,cmd):
    _init(db)
    key,now=access._scope(cmd['source']),int(time.time())
    plan,offsets=_proposed_schedule(db,key,cmd)
    instants=times(plan,offsets)
    # A fixed reminder can become invalid when a flight moves earlier.
    # An offsets override (including []) supersedes the stored rule.
    if offsets is None and 'reminder' in plan and not instants:
        return True
    return any(len(_manual_matches(db,key,plan['topic'],plan['title'],at,plan.get('originalAt'),now))>1
               for at in instants)


def _held(db,key):
    # The durable request spans the original deadline, restart and readback.
    # A successful publication adopts the manual row in the same transaction
    # that removes this fence. A refused write simply releases it.
    held=set()
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='calendar_requests'").fetchone():
        for raw, in db.execute('SELECT pending FROM calendar_requests'):
            cmd=json.loads(raw)
            if cmd['op'] not in ('calendar.create','calendar.move') or access._scope(cmd['source'])!=key:
                continue
            plan,offsets=_proposed_schedule(db,key,cmd)
            for at in times(plan,offsets):
                held.add((plan['topic'],plan['title'],at))
                if 'originalAt' in plan:
                    held.add((plan['topic'],plan['title'],plan['originalAt']))
    return held


def _schedule(db,key,plan,offsets,now,original_at=None,*,confirmed=False):
    # Keep submission evidence, but detach even submitted members from the
    # old batch. A final transport check requires the full original membership.
    state.change(db,'reminders','UPDATE reminders SET batch=NULL WHERE '+KEY+' AND plan=? AND submitted=1',(*key,plan['ref']))
    state.change(db,'reminders','DELETE FROM reminders WHERE '+KEY+' AND plan=? AND submitted=0',(*key,plan['ref']))
    # Calendar confirmation also resolves the held manual when readback
    # arrives too late to schedule the agreed time. Rule edits hold no jobs.
    for at,expires in occurrences(plan,offsets,None if confirmed else now):
        matches=_manual_matches(db,key,plan['topic'],plan['title'],at,original_at,now)
        if len(matches)>1:
            raise ValueError('ambiguous manual reminders')
        if at<=now:
            if matches:
                state.change(db,'reminders','DELETE FROM reminders WHERE '+KEY+' AND ref=?',(*key,matches[0][0]))
        elif matches:
            state.change(db,'reminders','UPDATE reminders SET at=?,plan=?,revision=?,expires=?,batch=NULL WHERE '+KEY+' AND ref=?',
                         (at,plan['ref'],plan['revision'],expires,*key,matches[0][0]))
        else:
            _insert(db,key,plan['topic'],at,expires,plan['title'],plan['ref'],plan['revision'])


def sync_event(db,previous,current,*,notice=None,original_at=None,explicit=False):
    if not db.in_transaction:
        raise ValueError('event and reminders require one transaction')
    _init(db)
    key=access._scope(current)
    ref=current['ref']
    row=db.execute('SELECT detail,offsets FROM reminder_plans WHERE '+KEY+' AND ref=?',(*key,ref)).fetchone()
    if row:
        saved=json.loads(row[0])
        if not previous or previous['ref']!=ref or saved['revision']!=previous['revision'] or saved['cancelled']:
            raise ValueError('stale plan')
    if current['revision']!=(previous['revision']+1 if previous else 1):
        raise ValueError('invalid plan revision')
    now=int(time.time())
    rules=row[1] if row and not explicit else None
    offsets=json.loads(rules) if rules else None
    state.change(db,'reminder_plans','INSERT INTO reminder_plans VALUES(?,?,?,?,?,1,?,0) ON CONFLICT(account,forum,ref) '
               'DO UPDATE SET detail=excluded.detail,offsets=excluded.offsets,version=version+1,scheduled_at=excluded.scheduled_at,pruned_at=0',
               (*key,ref,json.dumps(current),rules,now))
    _schedule(db,key,current,offsets,now,original_at,confirmed=True)
    # A background readback has no active turn to announce its result. Retire
    # stale notices with the revision, including any last pre-transport check.
    plan='notice:'+ref
    state.change(db,'reminders','DELETE FROM reminders WHERE '+KEY+' AND plan=?',(*key,plan))
    if notice:
        op,topic=notice
        verb={'create':'добавлено','move':'перенесено','cancel':'отменено'}[op]
        zone=current['zone']
        local_start=datetime.fromtimestamp(current['start'],ZoneInfo(zone))
        text=f"Событие {verb}: «{current['title']}», {local_start:%d.%m.%Y %H:%M} ({zone})."
        rule=_single_rule(current,offsets)
        if rule:
            at=_requested_at(dict(current,reminder=rule))
            if at>now:
                text+=f" Напоминание назначено на {datetime.fromtimestamp(at,ZoneInfo(zone)):%d.%m.%Y %H:%M} ({zone})."
            else:
                text+=" Время напоминания уже прошло, новое не назначено."
        _insert(db,key,topic,now,now+86400,text,plan,current['revision'])


def _open(db,key,topic):
    return memory.is_open(db,dict(account=key[0],forum=key[1]),topic)


def _fenced(db,key,plan):
    if plan and plan.startswith('notice:'):
        plan=plan[7:]
        if not access.current(db,dict(account=key[0],forum=key[1]))['calendarEnabled']:
            return True
    if not plan or not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='shared_events'").fetchone():
        return False
    return bool(db.execute('SELECT 1 FROM shared_events WHERE '+KEY+' AND ref=? AND fence IS NOT NULL',(*key,plan)).fetchone())


def _apply(db,cmd,now,key):
    op=cmd['op'].removeprefix('reminder.')
    args,revision,topic=cmd['args'],cmd['revision'],cmd['source']['topic']
    fields={'list':'','create':'at text','change':'ref at text','cancel':'ref','rules':'ref offsets'}
    if op not in fields or 'reminder.'+op!=cmd['op']:
        return DENIED
    state._fields(args,fields[op])
    if op=='list':
        rows=db.execute('SELECT ref,revision,topic,at,body,plan FROM reminders WHERE '+KEY+
                         " AND submitted=0 AND expires>? AND authority IS NULL AND (plan IS NULL OR plan NOT LIKE 'notice:%') ORDER BY at,ref",(*key,now))
        versions={ref:v for ref,v in db.execute('SELECT ref,version FROM reminder_plans WHERE '+KEY,key)}
        return dict(status='ok',data=dict(items=[dict(ref=r,revision=v,topic=t,at=a,text=b,plan=p)
            for r,v,t,a,b,p in rows if not _fenced(db,key,p)],versions=versions))
    if op in ('create','change'):
        at,body=args['at'],args['text']
        if type(at) is not int or at<=now or not isinstance(body,str) or not 1<=len(body.strip())<=300:
            return dict(status='clarify',data={})
    if op=='create':
        if revision!=0 or (topic,body,at) in _held(db,key):
            return CONFLICT
        return dict(status='ok',data=_insert(db,key,topic,at,at+86400,body))
    ref=args['ref']
    state._token(ref)
    if op=='rules':
        offsets=args['offsets']
        if not isinstance(offsets,list) or len(offsets)>16 or any(type(i) is not int or not 0<=i<=366*86400 for i in offsets):
            return DENIED
        row=db.execute('SELECT detail,version FROM reminder_plans WHERE '+KEY+' AND ref=?',(*key,ref)).fetchone()
        plan=row and json.loads(row[0])
        if not plan or row[1]!=revision or plan['cancelled'] or _fenced(db,key,ref):
            return CONFLICT
        state.change(db,'reminder_plans','UPDATE reminder_plans SET offsets=?,version=version+1,scheduled_at=?,pruned_at=0 WHERE '+KEY+
                   ' AND ref=?',(json.dumps(offsets),now,*key,ref))
        revision+=1
        _schedule(db,key,plan,offsets,now)
    else:
        where=KEY+' AND ref=? AND revision=? AND plan IS NULL AND submitted=0 AND expires>?'
        params=(*key,ref,revision,now)
        if op=='cancel':
            changed=state.change(db,'reminders','DELETE FROM reminders WHERE '+where,params)
        else:
            current=db.execute('SELECT topic FROM reminders WHERE '+where,params).fetchone()
            if not current or (current[0],body,at) in _held(db,key):
                return CONFLICT
            changed=state.change(db,'reminders','UPDATE reminders SET at=?,expires=?,body=?,revision=revision+1,batch=NULL WHERE '+where,
                               (at,at+86400,body,*params))
        if not changed:
            return CONFLICT
        revision+=1
    return dict(status='ok',data=dict(ref=ref,revision=revision))


def manual(db,cmd,now):
    try:
        src=state.command(cmd)['source']
        if 'actor' not in src:
            return DENIED
        key=access._scope(src)
        with state.write(db):
            _init(db)
            grant=memory._active(db,key)
            if not grant or src['epoch']!=grant['epoch'] or src['actor'] not in grant['pair'] or not _open(db,key,src['topic']):
                return DENIED
            if cmd['op']=='reminder.list':
                return _apply(db,cmd,now,key)
            if state.claim_in_transaction(db,cmd)!='claimed':
                return state.receipt(db,cmd)
            outcome=_apply(db,cmd,now,key)
            state.settle_in_transaction(db,cmd,outcome)
            return outcome
    except (ValueError,TypeError,KeyError):
        return DENIED


def _batch(db,source,now,held=None):
    key=access._scope(source['scope'])
    grant=memory._active(db,key)
    if not grant or grant['epoch']!=source['epoch'] or source['revision']!=1:
        return None
    row=db.execute('SELECT topic,members FROM reminder_batches WHERE '+KEY+' AND id=? AND epoch=? AND occurrence=?',
                   (*key,source['job'],source['epoch'],source['occurrence'])).fetchone()
    if not row or not _open(db,key,row[0]):
        return None
    members=db.execute('SELECT topic,body,plan,at,submitted FROM reminders WHERE '+KEY+
                       ' AND batch=? AND at<=? AND expires>? ORDER BY at,ref',(*key,source['job'],now,now)).fetchall()
    if held is None:
        held=_held(db,key)
    if len(members)!=row[1] or any(not _open(db,key,t) or _fenced(db,key,p) or
            (not p and not submitted and (t,b,a) in held) for t,b,p,a,submitted in members):
        return None
    return row[0],[member[:3] for member in members]


def resolve(db,source,now):
    batch=_batch(db,source,now)
    if batch:
        return dict(source['scope'],topic=batch[0],epoch=source['epoch'],current=True,open=True)


def submit(db,source,now):
    """Called in the same transaction as the outbound receipt submission."""
    if not db.in_transaction:
        raise ValueError('submission transaction required')
    batch=_batch(db,source,now)
    if not batch:
        return False
    if state.change(db,'reminders','UPDATE reminders SET submitted=1 WHERE batch=? AND submitted=0',
                    (source['job'],))!=len(batch[1]):
        return False
    # Only submission, never queueing or expiry, records an announcement.
    for _,_,plan in batch[1]:
        if plan and plan.startswith('watch:'):
            state.change(db,'watches','UPDATE watches SET announced=queued,queued=NULL,stopped=once_only WHERE '+KEY+' AND ref=?',
                         (*access._scope(source['scope']),plan[6:]))
    return True


def due(db,scope,now):
    key=access._scope(scope)
    with state.write(db):
        _init(db)
        grant=memory._active(db,key)
        if not grant:
            return []
        epoch=grant['epoch']
        # Recovery must distinguish intentionally retired occurrences from
        # lost work, even if the backup is verified long after the event.
        state.change(db,'reminder_plans','UPDATE reminder_plans SET pruned_at=max(pruned_at,?) WHERE '+KEY+
                   ' AND ref IN (SELECT plan FROM reminders WHERE '+KEY+' AND expires<=?)',(now,*key,*key,now))
        # A price belongs to the access epoch in which it was checked. Leave
        # its watch active for a fresh poll rather than replaying it on resume.
        state.change(db,'reminders','DELETE FROM reminders WHERE '+KEY+
                     ' AND (expires<=? OR (authority IS NOT NULL AND submitted=0 AND epoch!=?))',(*key,now,epoch))
        held=_held(db,key)
        pending=db.execute('SELECT id,occurrence FROM reminder_batches WHERE '+KEY+' AND id IN '
                           '(SELECT batch FROM reminders WHERE submitted=0)',key).fetchall()
        for job,at in pending:
            source=dict(scope=scope,job=job,revision=1,occurrence=at,epoch=epoch)
            if not _batch(db,source,now,held):
                state.change(db,'reminders','UPDATE reminders SET batch=NULL WHERE batch=? AND submitted=0',(job,))
        state.change(db,'reminder_batches','DELETE FROM reminder_batches WHERE '+KEY+' AND id NOT IN '
                   '(SELECT batch FROM reminders WHERE batch IS NOT NULL)',key)
        # A pause changes the epoch. Carry future work forward without folding
        # unrelated, simultaneous reminders into the recovery digest.
        state.change(db,'reminders','UPDATE reminders SET epoch=? WHERE '+KEY+' AND at>? AND submitted=0 AND epoch!=?',(epoch,*key,now,epoch))
        rows=db.execute('SELECT ref,topic,at,plan,epoch,authority,body FROM reminders WHERE '+KEY+
                        ' AND at<=? AND submitted=0 AND batch IS NULL ORDER BY at,ref',(*key,now))
        groups={}
        for r,t,a,p,created,authority,body in rows:
            if _open(db,key,t) and not _fenced(db,key,p) and (p or (t,body,a) not in held):
                # Each readback gets a separate output receipt in its source topic.
                group=p if p and p.startswith('notice:') else (None if created!=epoch else t)
                groups.setdefault((group,authority),[]).append((r,t,a))
        for (group,_),available in groups.items():
            topic=available[0][1] if len({t for _,t,_ in available})==1 else 'general'
            if _open(db,key,topic):
                size=6 if group else len(available)
                for i in range(0,len(available),size):
                    chunk=available[i:i+size]
                    job=uuid4().hex
                    state.change(db,'reminder_batches','INSERT INTO reminder_batches VALUES(?,?,?,?,?,?,?)',
                               (job,*key,epoch,topic,chunk[0][2],len(chunk)))
                    for r,_,_ in chunk:
                        state.change(db,'reminders','UPDATE reminders SET batch=? WHERE '+KEY+' AND ref=?',(job,*key,r))
        out=[]
        for job,at in db.execute('SELECT id,occurrence FROM reminder_batches WHERE '+KEY+' AND id IN '
                                 '(SELECT batch FROM reminders WHERE submitted=0)',key):
            source=dict(scope=scope,job=job,revision=1,occurrence=at,epoch=epoch)
            batch=_batch(db,source,now,held)
            if batch:
                bodies=list(dict.fromkeys(b for _,b,_ in batch[1]))
                notice=any(p and p.startswith('notice:') for _,_,p in batch[1])
                text=bodies[0] if notice else 'Напоминаю: '+'; '.join(bodies)
                if len(text)>2000:
                    text='Напоминаю: '+'; '.join(bodies[:5])+f'… Всего напоминаний: {len(bodies)}.'
                (authority,),=db.execute('SELECT DISTINCT authority FROM reminders WHERE '+KEY+' AND batch=?',(*key,job))
                item=dict(source=source,text=text)
                if authority is not None:
                    item['authority']=authority
                out.append(item)
        return out
