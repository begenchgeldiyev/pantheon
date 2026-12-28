"""Scope public observations, suppress stale polls and queue cited changes."""
import json
import re
from urllib.parse import unquote, urlsplit
from uuid import uuid4

if __package__:
    from . import hestia_jobs as jobs, hestia_state as state, hestia_memory as memory, hestia_access as access
else:
    import hestia_jobs as jobs
    import hestia_state as state
    import hestia_memory as memory
    import hestia_access as access


KEY=jobs.KEY
DENIED=jobs.DENIED
DEFAULT={'flights':21600,'concert':3600,'hotel':86400,'series':604800}
UNITS={'flight':'flights','ticket':'concert','night':'hotel','stay':'hotel','episode':'series'}


def _integer(value):
    return type(value) is int and 0 <= value <= state.MAX_INT


def valid_rule(kind: str, rule: dict) -> bool:
    fields={'subject','unit','currency','party','terms','host','maxAge'}
    if type(rule) is not dict:
        return False
    if kind!='series' and 'offerDigest' in rule:
        if not isinstance(rule['offerDigest'],str) or not re.fullmatch('[a-f0-9]{64}',rule['offerDigest']):
            return False
        fields.add('offerDigest')
    if set(rule)!=fields:
        return False
    host=rule['host']
    if (not isinstance(kind,str) or kind not in DEFAULT or not isinstance(rule['unit'],str) or UNITS.get(rule['unit']) != kind or
            not _integer(rule['maxAge']) or not rule['maxAge'] or not _integer(rule['party']) or
            not isinstance(host,str) or len(host)>200 or
            not re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}',host) or
            host.endswith(('.internal','.local','.localhost','.home','.lan','.onion','.home.arpa','.intranet'))):
        return False
    for key in ('subject','terms'):
        if not isinstance(rule[key],str) or not re.fullmatch(r'[\w-]{1,80}',rule[key]):
            return False
    if kind=='series':
        return rule['currency'] is None and rule['party']==0
    return rule['currency']=='RUB' and rule['party']>0


def comparable(observation: dict, rule: dict, previous: dict | None, now: int) -> bool:
    try:
        kind=UNITS.get(rule['unit'])
        fields={'rule','url','asOf','available','value','proof'}
        if kind=='series':
            fields.add('releasedAt')
        if (type(observation) is not dict or set(observation)!=fields or observation['available'] is not True or
                not valid_rule(kind,rule) or not valid_rule(kind,observation['rule']) or observation['rule']!=rule):
            return False
        url,at,value=observation['url'],observation['asOf'],observation['value']
        if (not _integer(value) or not _integer(at) or not 0<=now-at<rule['maxAge'] or
                not isinstance(url,str) or len(url)>240 or not url.startswith('https://') or
                urlsplit(url).netloc!=rule['host'] or re.search(r'\s',url) or
                re.search(r'//|[\\\x00-\x1f]|%(?:25|2f|5c)|[?&](?:url|next|redirect\w*|target|dest)=',unquote(url[8:]),re.I)):
            return False
        if previous is not None and (previous['rule']!=rule or previous['asOf']>at or
                (previous['asOf']==at and previous['value']!=value)):
            return False
        if kind=='series':
            released=observation['releasedAt']
            return (observation['proof']=='released' and value>0 and _integer(released) and released<=at and
                    (previous is None or value>=previous['value']))
        if value==0:
            return kind=='concert' and observation['proof']=='free'
        return observation['proof']=='price'
    except (ValueError,TypeError,KeyError):
        return False


def _init(db):
    jobs._init(db)
    db.execute('''CREATE TABLE IF NOT EXISTS watches(
        account TEXT,forum TEXT,ref TEXT,topic TEXT,revision INTEGER,criteria TEXT,threshold INTEGER,
        deadline INTEGER,cadence INTEGER,once_only INTEGER,next_at INTEGER,lease INTEGER,stopped INTEGER,
        last_value INTEGER,announced TEXT,failures INTEGER,actor TEXT,message TEXT,queued TEXT,rule TEXT NOT NULL,observation TEXT,
        PRIMARY KEY(account,forum,ref)) WITHOUT ROWID''')
    if not {'rule','observation'} <= {r[1] for r in db.execute('PRAGMA table_info(watches)')}:
        raise ValueError('incompatible watch store')
    db.execute('''CREATE TABLE IF NOT EXISTS initiatives(
        account TEXT,forum TEXT,subject TEXT,occasion TEXT,at INTEGER,
        PRIMARY KEY(account,forum,subject,occasion)) WITHOUT ROWID''')


def _json(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False)


def reconcile_prices(db,scope,prices):
    """Retire changed offers before the new gateway can resolve saved batches."""
    key=access._scope(scope)
    allowed={(_json(row['criteria']),_json(row['rule'])) for row in prices}
    # Submission stops a one-shot watch before the final transport check.
    rows=db.execute('SELECT ref,criteria,rule FROM watches WHERE '+KEY+
                    " AND (stopped=0 OR 'watch:'||ref IN (SELECT plan FROM reminders WHERE "+KEY+
                    ' AND authority IS NOT NULL AND batch IS NOT NULL))',(*key,*key)).fetchall()
    for ref,criteria,rule in rows:
        if json.loads(rule)['unit']=='episode' or (criteria,rule) in allowed:
            continue
        state.change(db,'watches','UPDATE watches SET stopped=1,revision=revision+1,lease=NULL,queued=NULL WHERE '+
                     KEY+' AND ref=? AND stopped=0',(*key,ref))
        # A missing member invalidates the entire old batch. due() regroups
        # its still-authorized members under a new job, never the old text.
        state.change(db,'reminders','DELETE FROM reminders WHERE '+KEY+' AND plan=? AND submitted=0',(*key,'watch:'+ref))
        state.change(db,'reminders','UPDATE reminders SET batch=NULL WHERE '+KEY+' AND plan=? AND submitted=1',(*key,'watch:'+ref))


def _start(db,key,src,args,now,rule):
    fields={'criteria','threshold','deadline','once'}
    if set(args) not in [fields,fields|{'cadence'}]:
        return DENIED
    criteria=args['criteria']
    if type(criteria) is not dict or set(criteria) not in [{'kind','subjects'},{'kind','subjects','month'}]:
        return DENIED
    subjects=criteria['subjects']
    if (not valid_rule(criteria['kind'],rule) or not isinstance(subjects,list) or not 1<=len(subjects)<=6 or
            len(set(subjects))!=len(subjects) or
            any(not isinstance(s,str) or not re.fullmatch('[a-z][a-z0-9_-]{0,63}',s) for s in subjects) or
            ('month' in criteria and not re.fullmatch(r'20[0-9]{2}-(0[1-9]|1[0-2])',criteria['month']))):
        return DENIED
    cadence=args.get('cadence',DEFAULT[criteria['kind']])
    threshold=args['threshold']
    if (type(cadence) is not int or not 300<=cadence<=2592000 or type(args['once']) is not bool or
            type(args['deadline']) is not int or args['deadline']<=now or
            (threshold is not None and (criteria['kind']=='series' or not _integer(threshold) or threshold<=0))):
        return DENIED
    ref=uuid4().hex
    state.change(db,'watches','INSERT INTO watches VALUES(?,?,?,?,1,?,?,?,?,?,?,NULL,0,NULL,NULL,0,?,?,NULL,?,NULL)',
               (*key,ref,src['topic'],_json(criteria),threshold,args['deadline'],cadence,args['once'],now,
                src['actor'],src['message'],_json(rule)))
    return dict(status='ok',data=dict(ref=ref,revision=1))


def manage(db,cmd,now,*,rule:dict|None=None):
    try:
        src=state.command(cmd)['source']
        key=access._scope(src)
        op,args,rev=cmd['op'],cmd['args'],cmd['revision']
        with state.write(db):
            _init(db)
            grant=memory._active(db,key)
            if not grant or src['epoch']!=grant['epoch'] or src['actor'] not in grant['pair'] or not jobs._open(db,key,src['topic']):
                return DENIED
            if state.claim_in_transaction(db,cmd)!='claimed':
                return state.receipt(db,cmd)
            outcome=DENIED
            if op=='watch.start' and not rev:
                outcome=_start(db,key,src,args,now,rule)
            elif op in ('watch.change','watch.stop'):
                stop=op=='watch.stop'
                state._fields(args,'ref' if stop else 'ref cadence')
                ref=args['ref']
                state._token(ref)
                cadence=args.get('cadence',3600)
                if type(cadence) is not int or not 300<=cadence<=2592000:
                    raise ValueError('bad cadence')
                changed=state.change(db,'watches','UPDATE watches SET revision=revision+1,stopped=?,cadence=?,next_at=?,lease=NULL '
                                   'WHERE '+KEY+' AND ref=? AND revision=? AND deadline>? AND (stopped=0 OR ?)',
                                   (stop,cadence,now+cadence,*key,ref,rev,now,stop))
                if changed:
                    # A batch prepared under the old revision cannot be sent.
                    state.change(db,'reminders','DELETE FROM reminders WHERE '+KEY+' AND plan=?',(*key,'watch:'+ref))
                    outcome=dict(status='ok',data=dict(ref=ref,revision=rev+1))
                else:
                    outcome=jobs.CONFLICT
            state.settle_in_transaction(db,cmd,outcome)
            return outcome
    except (ValueError,TypeError,KeyError):
        return DENIED


def polls(db,scope,now):
    key=access._scope(scope)
    with state.write(db):
        _init(db)
        grant=memory._active(db,key)
        if not grant:
            return []
        rows=db.execute('SELECT ref,topic,revision,criteria,rule FROM watches WHERE '+KEY+
                         ' AND next_at<=? AND stopped=0 AND deadline>? AND (lease IS NULL OR lease<=?) ORDER BY next_at,ref',
                        (*key,now,now,now-120)).fetchall()
        # A browser lookup can take tens of seconds. Lease only the next job;
        # the rest must still have their full lease when work actually starts.
        for ref,topic,rev,criteria,rule in rows:
            if jobs._open(db,key,topic):
                state.change(db,'watches','UPDATE watches SET lease=? WHERE '+KEY+' AND ref=?',(now,*key,ref))
                return [dict(criteria=json.loads(criteria),rule=json.loads(rule),source=dict(scope=scope,job=ref,revision=rev,
                             occurrence=now,epoch=grant['epoch']))]
        return []


def _alert(rule,observation):
    value=observation['value']
    unit=rule['unit']
    if unit=='episode':
        detail=f'вышла серия {value}'
    else:
        label={'flight':'перелёт','ticket':'билет','stay':'всё проживание','night':'ночь'}[unit]
        price=f'{value} ₽' if value else 'бесплатно'
        detail=f"{label}, {rule['party']} чел.: {price}"
    return f"{rule['subject']} — {detail} — {observation['url']}"


def observe_watch(db, ref: dict, observation: dict, now: int, *, preview=False, confirm=None, authority=None) -> dict:
    key=access._scope(ref['scope'])
    with state.write(db):
        _init(db)
        grant=memory._active(db,key)
        where=KEY+' AND ref=? AND revision=? AND lease=? AND deadline>? AND stopped=0'
        params=(*key,ref['job'],ref['revision'],ref['occurrence'],now)
        row=db.execute('SELECT topic,threshold,cadence,last_value,announced,failures,deadline,queued,rule,observation FROM watches WHERE '+where,params).fetchone()
        if not grant or grant['epoch']!=ref['epoch'] or not row or not 0<=now-ref['occurrence']<120:
            return DENIED
        topic,threshold,cadence,last,announced,errors,deadline,queued,saved,previous=row
        if not jobs._open(db,key,topic):
            return DENIED
        rule=json.loads(saved)
        if not comparable(observation,rule,json.loads(previous) if previous else None,now):
            delay=cadence*2**min(5,errors+1)
            state.change(db,'watches','UPDATE watches SET next_at=?,lease=NULL,failures=failures+1 WHERE '+where,(now+delay,*params))
            return dict(status='failed',data={})
        # A concurrent reminder tick must not see a price until the native
        # caller has revalidated the result. Keep the lease, not a queued job.
        if preview:
            return dict(status='ok',data=dict(comparable=True))
        if confirm and rule['unit']!='episode' and not (isinstance(authority,str) and re.fullmatch('[a-f0-9]{64}',authority)):
            return DENIED
        value=observation['value']
        change=str(value) if threshold is None else 'threshold'
        significant=(last is not None and (value!=last or queued==change)) if threshold is None else value<=threshold
        plan='watch:'+ref['job']
        pending=db.execute('SELECT ref FROM reminders WHERE '+KEY+' AND plan=? AND submitted=0',(*key,plan)).fetchone()
        notify=significant and change!=announced
        # A queued observation can expire before transport. Refresh only from
        # fresh evidence, invalidating a worker that still has the old quote.
        if pending:
            state.change(db,'reminders','DELETE FROM reminders WHERE '+KEY+' AND ref=?',(*key,pending[0]))
        if last!=value:
            state.change(db,'reminders','UPDATE reminders SET batch=NULL WHERE '+KEY+' AND plan=? AND submitted=1',(*key,plan))
        if notify:
            expires=min(deadline,now+cadence)
            if rule['unit']!='episode':
                expires=min(expires,observation['asOf']+rule['maxAge'])
            jobs._insert(db,key,topic,now,expires,_alert(rule,observation),plan,authority=authority)
        elif threshold is not None and value>threshold:
            announced=None
        state.change(db,'watches','UPDATE watches SET observation=?,last_value=?,announced=?,queued=?,next_at=?,lease=NULL,failures=0 WHERE '+where,
                   (_json(observation),value,announced,change if notify else None,now+cadence,*params))
        if confirm and confirm() is not True:
            raise PermissionError('revoked observation')
        return dict(status='ok',data=dict(queued=notify))


def suggest(db,scope,idea,now):
    key=access._scope(scope)
    with state.write(db):
        _init(db)
        if (not memory._active(db,key) or not jobs._open(db,key,idea['topic']) or
                idea['reason'] not in ('release','anniversary','opening','shared-interest') or
                type(idea['expires']) is not int or not now<idea['expires']<=now+86400 or
                not isinstance(idea['text'],str) or not 1<=len(idea['text'].strip())<=300):
            return False
        subject,occasion=idea['subject'],idea['occasion']
        state._token(subject)
        state._token(occasion)
        if db.execute('SELECT 1 FROM initiatives WHERE '+KEY+' AND subject=? AND (occasion=? OR at>?)',
                      (*key,subject,occasion,now-7*86400)).fetchone():
            return False
        state.change(db,'initiatives','INSERT INTO initiatives VALUES(?,?,?,?,?)',(*key,subject,occasion,now))
        jobs._insert(db,key,idea['topic'],now,idea['expires'],idea['text'],'idea:'+uuid4().hex)
        return True
