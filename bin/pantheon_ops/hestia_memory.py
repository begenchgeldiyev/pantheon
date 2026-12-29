"""Shared facts and trusted topic registry. Transcripts stay in native topic sessions."""
import time
from uuid import uuid4

if __package__:
    from . import hestia_access as access, hestia_state as state
else:
    import hestia_access as access
    import hestia_state as state


KINDS = ('preference','date','place','film','plan','expense','joke','summary')
DENIED = {'status':'denied','data':{}}
CONFLICT = {'status':'conflict','data':{}}
KEY = 'account=? AND forum=?'


def _init(db):
    db.execute('''CREATE TABLE IF NOT EXISTS topics(
        account TEXT, forum TEXT, topic TEXT, name TEXT NOT NULL, opened INTEGER NOT NULL,
        sequence INTEGER NOT NULL, PRIMARY KEY(account,forum,topic)) WITHOUT ROWID''')
    db.execute('''CREATE TABLE IF NOT EXISTS facts(
        ref TEXT PRIMARY KEY, account TEXT NOT NULL, forum TEXT NOT NULL, topic TEXT NOT NULL,
        actor TEXT NOT NULL, message TEXT NOT NULL, recorded INTEGER NOT NULL,
        revision INTEGER NOT NULL, subject TEXT NOT NULL, kind TEXT NOT NULL, value TEXT NOT NULL,
        FOREIGN KEY(account,forum,topic) REFERENCES topics) WITHOUT ROWID''')
    db.execute('''CREATE TABLE IF NOT EXISTS derived(
        parent TEXT REFERENCES facts ON DELETE CASCADE, child TEXT REFERENCES facts ON DELETE CASCADE,
        PRIMARY KEY(parent,child)) WITHOUT ROWID''')
    db.execute('''CREATE TABLE IF NOT EXISTS forgotten(
        account TEXT, forum TEXT, message TEXT, PRIMARY KEY(account,forum,message)) WITHOUT ROWID''')


def _active(db, key):
    try:
        saved = access.current(db,dict(account=key[0],forum=key[1]))
    except ValueError:
        return None
    if saved['verified'] and not saved['membershipPaused'] and not saved['ownerPaused']:
        return saved


def topic(db, scope, topic_id, sequence, *, name=None, opened=None):
    """Apply a trusted inventory or service update in adapter observation order."""
    key = (scope['account'],scope['forum'])
    if topic_id != 'general' and (not access._id(topic_id) or topic_id == '1'):
        raise ValueError('invalid topic')
    if type(sequence) is not int or sequence < 0 or (opened is not None and type(opened) is not bool):
        raise ValueError('invalid topic observation')
    if name is not None and (not isinstance(name,str) or not 1 <= len(name.strip()) <= 128):
        raise ValueError('invalid topic name')
    with state.write(db):
        _init(db)
        if not _active(db,key):
            # Retire an existing destination without learning a new name or
            # opening a topic. Reopening requires fresh, active evidence.
            if opened is False:
                state.change(db,'topics','UPDATE topics SET opened=0,sequence=? WHERE '+KEY+' AND topic=? AND sequence<?',
                           (sequence,*key,topic_id,sequence))
            return
        previous = lookup(db,scope,topic_id)
        if previous is None and (name is None or opened is None):
            return
        state.change(db,'topics','''INSERT INTO topics VALUES(?,?,?,?,?,?) ON CONFLICT(account,forum,topic)
            DO UPDATE SET name=excluded.name,opened=excluded.opened,sequence=excluded.sequence
            WHERE excluded.sequence>topics.sequence''',
            (*key,topic_id,name if name is not None else previous['name'],
             opened if opened is not None else previous['open'],sequence))


def lookup(db, scope, topic_id):
    key = (scope['account'],scope['forum'])
    row = db.execute('SELECT name,opened FROM topics WHERE '+KEY+' AND topic=?',(*key,topic_id)).fetchone()
    if row:
        return {'topic':topic_id,'name':row[0],'open':bool(row[1])}


def is_open(db, scope, topic_id):
    return bool((lookup(db, scope, topic_id) or {}).get('open'))


def facts(db, scope):
    key = (scope['account'],scope['forum'])
    with state.write(db):
        if not _active(db,key):
            return []
        _init(db)
        fields = 'account,forum,topic,actor,message,recorded,ref,revision,subject,kind,value'
        rows = db.execute('SELECT '+fields+' FROM facts WHERE '+KEY+' ORDER BY recorded,ref',key)
        return [dict(zip(fields.split(','),row)) for row in rows]


def _matches(db, key, ref, revision):
    return (isinstance(ref,str) and type(revision) is int and revision > 0 and
            db.execute('SELECT 1 FROM facts WHERE '+KEY+' AND ref=? AND revision=?',
                       (*key,ref,revision)).fetchone() is not None)


def _invalidate(db, key, ref, forget):
    # Collect before deleting: ON DELETE CASCADE also removes dependency edges.
    rows = db.execute('''WITH RECURSIVE affected(id) AS (
        SELECT ? UNION SELECT child FROM derived JOIN affected ON parent=id)
        SELECT ref,message FROM facts JOIN affected ON ref=id WHERE '''+KEY, (ref,*key)).fetchall()
    for r,message in rows:
        state.change(db,'forgotten','INSERT OR IGNORE INTO forgotten VALUES(?,?,?)',(*key,message))
        if forget or r != ref:
            # Retire dependency evidence before SQLite can cascade the delete.
            state.change(db,'derived','DELETE FROM derived WHERE parent=? OR child=?',(r,r))
            state.change(db,'facts','DELETE FROM facts WHERE ref=?',(r,))


def _apply(db, key, cmd):
    src, args, rev = cmd['source'],cmd['args'],cmd['revision']
    if db.execute('SELECT 1 FROM forgotten WHERE '+KEY+' AND message=?',(*key,src['message'])).fetchone():
        return CONFLICT
    origin = (src['topic'],src['actor'],src['message'],int(time.time()))
    if cmd['op'] == 'memory.add':
        if rev != 0:
            return CONFLICT
        parents = args.get('parents',[])
        if any(not _matches(db,key,p['ref'],p['revision']) for p in parents):
            return CONFLICT
        ref = uuid4().hex
        state.change(db,'facts','INSERT INTO facts VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                   (ref,*key,*origin,1,args['subject'],args['kind'],args['value']))
        for parent in parents:
            state.change(db,'derived','INSERT INTO derived VALUES(?,?)',(parent['ref'],ref))
    else:
        ref = args['ref']
        if not _matches(db,key,ref,rev):
            return CONFLICT
        forget = cmd['op'] == 'memory.forget'
        _invalidate(db,key,ref,forget)
        if not forget:
            state.change(db,'facts','UPDATE facts SET topic=?,actor=?,message=?,recorded=?,value=?,revision=revision+1 WHERE ref=?',
                       (*origin,args['value'],ref))
    return {'status':'ok','data':{'ref':ref,'revision':rev+1}}


def _valid(op, args, pair):
    if op == 'memory.forget':
        return set(args) == {'ref'}
    value = args.get('value')
    if not isinstance(value,str) or not 0 < len(value.strip()) <= 300 or len(value) > 300 or '\n' in value:
        return False
    if op == 'memory.correct':
        return set(args) == {'ref','value'}
    if op != 'memory.add' or args.get('kind') not in KINDS or args.get('subject') not in [*pair,'both']:
        return False
    if args['kind'] != 'summary':
        return set(args) == {'kind','subject','value'}
    parents = args.get('parents')
    return (set(args) == {'kind','subject','value','parents'} and isinstance(parents,list) and 1 <= len(parents) <= 16
            and all(isinstance(p,dict) and set(p) == {'ref','revision'} and isinstance(p['ref'],str) for p in parents)
            and len({p['ref'] for p in parents}) == len(parents))


def remember(db, cmd: dict) -> dict:
    src = state.command(cmd)['source']
    if 'scope' in src:
        return DENIED
    key = (src['account'],src['forum'])
    with state.write(db):
        _init(db)
        grant = _active(db,key)
        if (not grant or grant['epoch'] != src['epoch'] or src['actor'] not in grant['pair'] or
                not (lookup(db,src,src['topic']) or {}).get('open') or not _valid(cmd['op'],cmd['args'],grant['pair'])):
            return DENIED
        if state.claim_in_transaction(db,cmd) != 'claimed':
            return state.receipt(db,cmd)
        outcome = _apply(db,key,cmd)
        state.settle_in_transaction(db,cmd,outcome)
        return outcome
