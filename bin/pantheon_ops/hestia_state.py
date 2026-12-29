"""Private Hestia state and durable action receipts."""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat


MAX_INT = 2**53 - 1
STATUSES = ('ok', 'clarify', 'denied', 'conflict', 'pending', 'unknown', 'failed')
MIGRATIONS = [(
    '''CREATE TABLE receipts (
         identity TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, worker TEXT NOT NULL,
         phase TEXT NOT NULL CHECK(phase IN ('claimed','submitted','settled')), outcome TEXT,
         calendar_ref TEXT,
         CHECK((phase='settled') = (outcome IS NOT NULL))
       ) WITHOUT ROWID''',
    '''CREATE TABLE recovery_records (
         kind TEXT, ref TEXT, fingerprint TEXT NOT NULL, PRIMARY KEY(kind,ref)
       ) WITHOUT ROWID''',
)]


class Store(sqlite3.Connection):
    """Only the claiming connection can take a pending action to submission."""
    worker: str


@contextmanager
def write(db: sqlite3.Connection):
    if db.in_transaction:
        raise ValueError('nested action transaction')
    with db:
        db.execute('BEGIN IMMEDIATE')
        yield


def migrate(db, migrations):
    with write(db):
        version, = db.execute('PRAGMA user_version').fetchone()
        if not 0 <= version <= len(migrations):
            raise ValueError('unsupported Hestia database version')
        for index in range(version, len(migrations)):
            for statement in migrations[index]:
                db.execute(statement)
            db.execute(f'PRAGMA user_version={index + 1}')


def _private(info, directory=False):
    expected = stat.S_IFDIR | 0o700 if directory else stat.S_IFREG | 0o600
    if info.st_uid != os.geteuid() or info.st_mode != expected or (not directory and info.st_nlink != 1):
        raise ValueError('unsafe Hestia storage')


def open_store(root: Path) -> Store:
    if not root.is_absolute() or root.resolve(strict=True) != root:
        raise ValueError('expected an absolute private directory without aliases')
    _private(root.lstat(), directory=True)
    path = root / 'hestia.sqlite'
    for suffix in ('-journal', '-wal', '-shm'):
        try:
            _private(path.with_name(path.name + suffix).lstat())
        except FileNotFoundError:
            pass
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        _private(path.lstat())
    else:
        os.close(fd)
    db = sqlite3.connect(path.as_uri() + '?mode=rw', uri=True, factory=Store, isolation_level=None)
    try:
        db.worker = secrets.token_hex(16)
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA synchronous=FULL')
        migrate(db, MIGRATIONS)
        return db
    except BaseException:
        db.close()
        raise


def _require(ok):
    if not ok:
        raise ValueError('invalid Hestia envelope')


def _fields(value, names):
    _require(type(value) is dict and value.keys() == set(names.split()))


def _integer(value):
    _require(type(value) is int and 0 <= value <= MAX_INT)


def _token(value):
    _require(isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}', value))


def _id(value, *, forum=False):
    pattern = r'-[1-9][0-9]{0,15}' if forum else r'[1-9][0-9]{0,15}'
    _require(isinstance(value, str) and re.fullmatch(pattern, value) and abs(int(value)) <= MAX_INT)


def _json(value, depth=0):
    _require(depth <= 16)
    if type(value) is dict:
        for key, child in value.items():
            _require(isinstance(key, str))
            _json(child, depth + 1)
    elif type(value) is list:
        for child in value:
            _json(child, depth + 1)
    elif type(value) is int:
        _require(abs(value) <= MAX_INT)
    else:
        _require(value is None or isinstance(value, (str, bool)))


def command(value: dict) -> dict:
    _fields(value, 'v source op item revision args')
    _require(type(value['v']) is int and value['v'] == 1)
    _token(value['item'])
    _token(value['op'])
    _integer(value['revision'])
    source = value['source']
    _require(type(source) is dict)
    if 'scope' in source:
        _fields(source, 'scope job revision occurrence epoch')
        scope = source['scope']
        _fields(scope, 'account forum')
        _token(source['job'])
        _integer(source['revision'])
        _integer(source['occurrence'])
    else:
        _fields(source, 'account forum topic actor message update epoch')
        scope = source
        for field in ('actor', 'message', 'update'):
            _id(source[field])
        if source['topic'] != 'general':
            _id(source['topic'])
            _require(source['topic'] != '1')
    _token(scope['account'])
    _id(scope['forum'], forum=True)
    _integer(source['epoch'])
    _require(type(value['args']) is dict)
    _json(value['args'])
    return value


def outcome(status, **data):
    return dict(status=status, data=data)


def result(value: dict) -> dict:
    _fields(value, 'status data')
    _require(value['status'] in STATUSES and type(value['data']) is dict)
    if value['status'] not in ('ok', 'clarify'):
        _require(not value['data'])
    _json(value['data'])
    return value


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


# Only current records, no second copy of message bodies or deleted facts.
# An authorized mutation and its recovery evidence commit in one transaction.
def _records(kind, rows):
    keys = {
        'receipts':'identity', 'calendar_requests':'identity', 'writes':'identity',
        'fixed_calendar':'id', 'reminder_batches':'id', 'forum_access':'account forum',
        'roster_checks':'account forum ticket', 'topics':'account forum topic', 'topic_trips':'account forum topic',
        'initiatives':'account forum subject occasion', 'derived':'parent child',
        'forgotten':'account forum message',
    }.get(kind,'account forum ref')
    columns = [field[0] for field in rows.description]
    indices = [columns.index(name) for name in keys.split()]
    for row in rows:
        yield _digest([row[i] for i in indices]), row


def change(db, kind, sql, params):
    """Apply a domain mutation with immutable primary keys inside write()."""
    if not db.in_transaction:
        raise ValueError('recovery evidence requires a transaction')
    rows = db.execute(sql+' RETURNING *',params)
    if sql.lstrip().upper().startswith('DELETE '):
        db.executemany('DELETE FROM recovery_records WHERE kind=? AND ref=?',
                       ((kind,key) for key,_ in _records(kind,rows)))
    else:
        db.executemany('INSERT OR REPLACE INTO recovery_records VALUES(?,?,?)',
                       ((kind,key,_digest(row)) for key,row in _records(kind,rows)))
    return rows.rowcount


def verify_records(db, schema, tables):
    for kind in tables:
        rows = db.execute(f'SELECT * FROM {schema}.{kind}')
        expected = dict(db.execute(f'SELECT ref,fingerprint FROM {schema}.recovery_records WHERE kind=?',(kind,)))
        for key,row in _records(kind,rows):
            if expected.pop(key,None) != _digest(row):
                raise ValueError('inconsistent recovery record')
        if expected:
            raise ValueError('missing recovery record')


def _keys(cmd):
    source = command(cmd)['source']
    # Transport retries get new update IDs. An epoch change invalidates the
    # old claim but cannot make the same message a new instruction.
    origin = {k:v for k,v in source.items() if k not in ('update', 'epoch')}
    return (_digest([origin, cmd['op'], cmd['item']]),
            _digest([source['epoch'], cmd['revision'], cmd['args']]))


def receipt(db, cmd):
    key, fingerprint = _keys(cmd)
    row = db.execute('SELECT fingerprint,phase,outcome FROM receipts WHERE identity=?', (key,)).fetchone()
    if not row:
        return None
    previous, phase, outcome = row
    if fingerprint != previous:
        return {'status':'conflict', 'data':{}}
    if phase == 'settled':
        return result(json.loads(outcome))
    return {'status':'pending' if phase == 'claimed' else 'unknown', 'data':{}}


def claim(db: Store, cmd: dict) -> str:
    with write(db):
        return claim_in_transaction(db, cmd)


def claim_in_transaction(db: Store, cmd: dict) -> str:
    """For local mutations that commit the claim, data and outcome together."""
    if not db.in_transaction:
        raise ValueError('no transaction')
    key, fingerprint = _keys(cmd)
    inserted = change(db,'receipts','''INSERT INTO receipts(identity,fingerprint,worker,phase)
        VALUES(?,?,?,'claimed') ON CONFLICT(identity) DO NOTHING''', (key, fingerprint, db.worker))
    return 'claimed' if inserted else receipt(db, cmd)['status']


def submit(db: Store, cmd: dict) -> None:
    """Commit once before external I/O. A crash from here on means unknown."""
    with write(db):
        submit_in_transaction(db, cmd)


def submit_in_transaction(db, cmd):
    if not db.in_transaction:
        raise ValueError('no transaction')
    key, fingerprint = _keys(cmd)
    changed = change(db,'receipts','''UPDATE receipts SET phase='submitted' WHERE identity=? AND fingerprint=?
        AND phase='claimed' AND worker=?''', (key, fingerprint, db.worker))
    if not changed:
        raise ValueError('no active claim')


def settle(db: Store, cmd: dict, result: dict) -> None:
    with write(db):
        settle_in_transaction(db, cmd, result)


def settle_in_transaction(db: Store, cmd: dict, outcome: dict) -> None:
    """For atomic domain writes or authoritative reconciliation after submission."""
    if not db.in_transaction:
        raise ValueError('no transaction')
    key, fingerprint = _keys(cmd)
    status = result(outcome)['status']
    if status == 'pending':
        raise ValueError('pending is not an outcome')
    if status == 'unknown':
        if receipt(db, cmd) != outcome:
            raise ValueError('action was not submitted')
        return
    changed = change(db,'receipts','''UPDATE receipts SET phase='settled',outcome=? WHERE identity=? AND fingerprint=?
        AND (phase='submitted' OR (phase='claimed' AND worker=?))''',
        (json.dumps(outcome), key, fingerprint, db.worker))
    if not changed:
        raise ValueError('receipt mismatch or already settled')
