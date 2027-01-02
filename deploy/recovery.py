"""Create or check a private manifest of an offline, consistent recovery snapshot."""

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import sys
import tempfile


SCHEDULER = "state/openclaw.sqlite"
AGENT_DB = re.compile(r"agents/[^/]+/agent/openclaw-agent\.sqlite\Z")
SHARED = 'pantheon/hestia/hestia.sqlite'
HERMES = 'pantheon/hermes-calendar/hestia.sqlite'
SHARED_TABLES = 'receipts forum_access roster_checks topics facts derived forgotten shared_events calendar_requests reminder_plans reminders reminder_batches watches initiatives purchases'.split()
HERMES_TABLES = 'receipts fixed_calendar owned_events writes'.split()


def check_pending_calendar(db, expected, hestia_calendar, hestia_state):
    writes = {identity:(provider,etag,start,end) for identity,provider,etag,start,end in db.execute(
        'SELECT identity,provider_id,etag,starts,ends FROM hermes.writes')}
    submitted = {r[0] for r in db.execute("SELECT identity FROM hermes.receipts WHERE phase='submitted'")}
    if submitted != writes.keys():
        raise ValueError('incomplete calendar write evidence')
    fences = {(a,f,r):identity for a,f,r,identity in db.execute(
        'SELECT account,forum,ref,fence FROM shared_events WHERE fence IS NOT NULL')}
    # A new event has no fence or provider mapping before Hermes receives it.
    # The receipt retains its shared reference independently of the command.
    pending = dict(db.execute('''SELECT identity,calendar_ref FROM main.receipts
                                 WHERE phase='submitted' AND calendar_ref IS NOT NULL'''))
    for identity, ref, raw, fingerprint, remote, remote_fingerprint, remote_ref, outcome in db.execute('''
            SELECT c.identity,c.ref,c.pending,s.fingerprint,h.phase,h.fingerprint,h.calendar_ref,h.outcome
            FROM calendar_requests c JOIN main.receipts s USING(identity)
            LEFT JOIN hermes.receipts h USING(identity)'''):
        cmd = json.loads(raw)
        op = hestia_calendar.validate(cmd)
        src, args = cmd['source'], cmd['args']
        key = (src['account'],src['forum'],ref)
        if (pending.pop(identity,None) != ref or
                hestia_state._keys(cmd) != (identity,fingerprint) or
                (remote is not None and (remote_fingerprint,remote_ref) != (fingerprint,ref))):
            raise ValueError('inconsistent pending calendar request')
        if op == 'busy':
            continue
        private = op == 'remove' and ref.startswith('private:')
        revision, cancelled = expected.get(key,(0,False))
        if op == 'remove':
            if cancelled or private == (key in expected):
                raise ValueError('inconsistent removal target')
        elif cmd['revision'] != revision:
            raise ValueError('unexpected shared calendar revision')
        if op != 'create' and not private:
            if (op != 'remove' and args['ref'] != ref) or fences.pop(key,None) != identity:
                raise ValueError('missing calendar fence')
        if remote == 'submitted':
            provider, etag, start, end = writes.pop(identity)
            if (start,end) != (args.get('start'),args.get('end')) or not provider:
                raise ValueError('inconsistent calendar write interval')
            if private and db.execute('SELECT 1 FROM hermes.owned_events WHERE provider_id=?',(provider,)).fetchone():
                raise ValueError('private removal targets a shared event')
            if op != 'create' and not private and db.execute('''SELECT provider_id,etag FROM hermes.owned_events
                    WHERE account=? AND forum=? AND ref=?''',key).fetchone() != (provider,etag):
                raise ValueError('inconsistent pending calendar mapping')
        elif remote == 'settled' and not private:
            revision += 1
            if json.loads(outcome) == dict(status='ok',data=dict(ref=ref,revision=revision)):
                expected[key] = (revision,op in ('cancel','remove'))
    if writes or pending:
        raise ValueError('orphaned calendar write or request')
    # A provider conflict retires the request but deliberately leaves the
    # event blocked. Only matching final receipts can explain such a fence.
    for (_,_,ref),identity in fences.items():
        row = db.execute('''SELECT s.outcome FROM main.receipts s JOIN hermes.receipts h
            USING(identity,fingerprint,calendar_ref) WHERE identity=? AND calendar_ref=? AND s.phase='settled'
            AND h.phase='settled' AND s.outcome=h.outcome''',(identity,ref)).fetchone()
        if not row or json.loads(row[0]) != hestia_calendar.result('conflict'):
            raise ValueError('orphaned calendar fence')


def check_reminders(db, published, jobs, state):
    # Reconstruct the schedule at its last change, not at restore time. Only
    # a committed pruning pass can explain a missing expired occurrence.
    expected = {}
    plans = {}
    for a,f,r,detail,offsets,version,scheduled,pruned in db.execute('''
            SELECT account,forum,ref,detail,offsets,version,scheduled_at,pruned_at FROM reminder_plans'''):
        key = (a,f,r)
        plan = plans[key] = json.loads(detail)
        if plan != published.get(key) or version < plan['revision']:
            raise ValueError('inconsistent shared reminder plan')
        rules = json.loads(offsets) if offsets is not None else None
        for at,expires in jobs.occurrences(plan,rules,scheduled):
            if expires > pruned:
                expected[key,at] = (plan['revision'],plan['topic'],plan['title'],expires)
    if plans.keys() != published.keys():
        raise ValueError('missing shared reminder plans')
    for a,f,r,at,revision,topic,body,expires,batch,submitted in db.execute('''
            SELECT account,forum,plan,at,revision,topic,body,expires,batch,submitted FROM reminders
            WHERE plan IS NOT NULL AND plan NOT LIKE 'watch:%' AND plan NOT LIKE 'idea:%'
                AND plan NOT LIKE 'notice:%' '''):
        if submitted and batch is None:
            continue  # Retained evidence detached by a later plan revision.
        if expected.pop(((a,f,r),at),None) != (revision,topic,body,expires):
            raise ValueError('unexpected calendar reminder')
        if batch is not None:
            row = db.execute('''SELECT epoch,occurrence FROM reminder_batches
                WHERE account=? AND forum=? AND id=?''',(a,f,batch)).fetchone()
            if not row:
                raise ValueError('missing calendar reminder batch')
            source = dict(scope=dict(account=a,forum=f),job=batch,revision=1,epoch=row[0],occurrence=row[1])
            identity,_ = state._keys(dict(v=1,source=source,op='output',item='part:0',revision=0,args={}))
            receipt = db.execute('SELECT phase,outcome FROM receipts WHERE identity=?',(identity,)).fetchone()
            # A revocation can settle the claim as denied on either side of
            # submission. The job flag records which side won the race.
            if receipt and receipt[0]=='settled' and json.loads(receipt[1])==dict(status='denied',data={}):
                continue
            if submitted != bool(receipt and receipt[0] in ('submitted','settled')):
                raise ValueError('inconsistent calendar reminder submission')
    if expected:
        raise ValueError('missing calendar reminders')


def shared_tables(root: Path, files: dict) -> dict:
    # Use the same scheduling, validation and receipt keys as the private helpers.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bin'))
    try:
        from pantheon_ops import hestia_calendar, hestia_jobs, hestia_state
    finally:
        sys.path.pop(0)
    # Compare copies from the same sealed point. SQLite may recover a rollback
    # journal or rebuild a WAL index; never do that in the original capture.
    counts = {}
    with tempfile.TemporaryDirectory(prefix='pantheon-shared-') as tmp:
        for name in (SHARED, HERMES):
            if name not in files or stat.S_IMODE((root/name).parent.stat().st_mode) != 0o700:
                raise ValueError('missing or unsafe shared recovery store')
            for suffix in ('', '-wal', '-journal'):
                item = name + suffix
                if item in files:
                    if files[item]['mode'] != 0o600 or (root/item).stat().st_nlink != 1:
                        raise ValueError('unsafe shared recovery file')
                    shutil.copyfile(root/item, Path(tmp)/((root/name).parent.name + suffix))
        try:
            with closing(sqlite3.connect(Path(tmp)/'hestia')) as db:
                db.execute('PRAGMA trusted_schema=OFF')
                db.execute('ATTACH DATABASE ? AS hermes', (str(Path(tmp)/'hermes-calendar'),))
                for schema, name, required in [('main',SHARED,SHARED_TABLES),('hermes',HERMES,HERMES_TABLES)]:
                    if (db.execute(f'PRAGMA {schema}.integrity_check').fetchall() != [('ok',)] or
                            db.execute(f'PRAGMA {schema}.foreign_key_check').fetchone() or
                            db.execute(f'PRAGMA {schema}.user_version').fetchone() != (1,)):
                        raise ValueError('invalid shared recovery database')
                    tables = {r[0] for r in db.execute(f"SELECT name FROM {schema}.sqlite_schema WHERE type='table'")}
                    if not {*required,'recovery_records'} <= tables:
                        raise ValueError('incomplete shared recovery schema')
                    if schema=='main':
                        if 'reported_busy' in tables:
                            required = [*required,'reported_busy']
                        elif db.execute("SELECT 1 FROM recovery_records WHERE kind='reported_busy'").fetchone():
                            raise ValueError('missing reported availability')
                        if 'topic_trips' in tables:
                            required = [*required,'topic_trips']
                        elif db.execute("SELECT 1 FROM recovery_records WHERE kind='topic_trips'").fetchone():
                            raise ValueError('missing trip settings')
                    counts[name] = {table:db.execute(f'SELECT count(*) FROM {schema}.{table}').fetchone()[0]
                                    for table in [*required,'recovery_records']}
                    hestia_state.verify_records(db,schema,required)
                if not {'rule','observation'} <= {r[1] for r in db.execute('PRAGMA main.table_info(watches)')}:
                    raise ValueError('incompatible watch evidence schema')
                if 'authority' not in {r[1] for r in db.execute('PRAGMA main.table_info(reminders)')}:
                    raise ValueError('incompatible reminder authority schema')
                if counts[SHARED]['forum_access'] != 1 or counts[HERMES]['fixed_calendar'] != 1:
                    raise ValueError('missing shared authority')
                # Hermes may have committed the *next* revision before the shared
                # side saw the reply. Accept that gap only with the exact pending
                # request and a matching successful Hermes receipt.
                published = {(a,f,r):dict(json.loads(detail),account=a,forum=f,ref=r,revision=v)
                             for a,f,r,v,detail in db.execute('SELECT account,forum,ref,revision,detail FROM shared_events')}
                check_reminders(db,published,hestia_jobs,hestia_state)
                confirmed = set()
                for ref,outcome in db.execute('''SELECT calendar_ref,h.outcome FROM hermes.receipts h JOIN main.receipts s
                        USING(identity,fingerprint,calendar_ref) WHERE s.phase='settled' AND h.phase='settled' AND s.outcome=h.outcome'''):
                    receipt = json.loads(outcome)
                    if ref.startswith('private:') and receipt == hestia_state.outcome('ok'):
                        continue
                    if receipt['status']=='ok' and receipt['data']['ref']==ref:
                        confirmed.add((ref,receipt['data']['revision']))
                expected = {}
                for key, event in published.items():
                    if (key[2],1) not in confirmed or (key[2],event['revision']) not in confirmed:
                        raise ValueError('missing shared ownership receipt')
                    expected[key] = (event['revision'],event['cancelled'])
                owned = {(a,f,r):(v,c) for a,f,r,v,c in db.execute(
                    'SELECT account,forum,ref,revision,cancelled FROM hermes.owned_events')}
                check_pending_calendar(db,expected,hestia_calendar,hestia_state)
                if expected != owned:
                    raise ValueError('inconsistent shared calendar snapshot')
        except (sqlite3.Error, KeyError, TypeError, ValueError) as error:
            raise ValueError('unreadable shared recovery snapshot') from error
    return counts


def database_tables(path: Path, *, scheduler: bool) -> dict[str, int]:
    # Read a disposable copy. SQLite can create a shared-memory index to read WAL,
    # but must never generate sidecars in the snapshot being verified.
    with tempfile.TemporaryDirectory(prefix="pantheon-sqlite-") as tmp:
        local = Path(tmp) / "state.sqlite"
        shutil.copyfile(path, local)
        for suffix in ("-wal", "-journal"):
            sidecar = path.with_name(path.name + suffix)
            if sidecar.is_file():
                shutil.copyfile(sidecar, local.with_name(local.name + suffix))
        try:
            with closing(sqlite3.connect(local.as_uri() + "?mode=ro", uri=True)) as connection:
                if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                    raise ValueError("SQLite integrity check failed")
                tables = [row[0] for row in connection.execute(
                    "SELECT name FROM sqlite_schema WHERE type='table' ORDER BY name"
                )]
                wanted = [name for name in tables if name == "cron_jobs"] if scheduler else [
                    name for name in tables if "session" in name.lower()
                ]
                if not wanted:
                    raise ValueError("SQLite required scheduler or session tables are missing")
                return {name: connection.execute(
                    'SELECT count(*) FROM "' + name.replace('"', '""') + '"'
                ).fetchone()[0] for name in wanted}
        except sqlite3.Error as error:
            raise ValueError("SQLite could not read the snapshot") from error


def inventory(root: Path) -> dict:
    if not root.is_absolute() or root.is_symlink() or not root.is_dir():
        raise ValueError("snapshot must be an absolute path to a real directory")

    def fail_walk(error):
        raise error

    files = {}
    directories = []
    for current, dirs, names in os.walk(root, onerror=fail_walk):
        folder = Path(current)
        for name in dirs:
            path = folder / name
            if not stat.S_ISDIR(path.lstat().st_mode):
                raise ValueError("snapshot entries must be a directory or regular file")
            directories.append(path.relative_to(root).as_posix())
        for name in names:
            path = folder / name
            mode = path.lstat().st_mode
            if not stat.S_ISREG(mode):
                raise ValueError("snapshot entries must be a directory or regular file")
            if name.endswith((".sqlite-shm", ".sqlite3-shm", ".db-shm")):
                continue  # Transient SQLite index, rebuilt from the DB and WAL.
            with path.open("rb") as file:
                files[path.relative_to(root).as_posix()] = {
                    "sha256": hashlib.file_digest(file, "sha256").hexdigest(),
                    "mode": stat.S_IMODE(mode),
                }
    if SCHEDULER not in files:
        raise ValueError("snapshot is missing the scheduler database")
    agents = sorted(name for name in files if AGENT_DB.fullmatch(name))
    if not agents:
        raise ValueError("snapshot is missing an agent database")
    if not any("/" not in name and (name == "workspace" or name.startswith("workspace-"))
               for name in directories):
        raise ValueError("snapshot is missing workspace directories")
    tables = {name: database_tables(root / name, scheduler=name == SCHEDULER)
              for name in [SCHEDULER, *agents]}
    if any(d in directories for d in ('agents/hestia','workspace-hestia','pantheon/hestia','pantheon/hermes-calendar')):
        if 'agents/hestia/agent/openclaw-agent.sqlite' not in agents or 'workspace-hestia' not in directories:
            raise ValueError('missing shared session or workspace')
        tables.update(shared_tables(root, files))
    return {"format": 1, "directories": sorted(directories), "files": files, "tables": tables}


def verify(root: Path, expected: dict) -> None:
    if inventory(root) != expected:
        raise ValueError("snapshot does not match the private manifest")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("manifest", "verify"))
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()
    try:
        if args.manifest.resolve().is_relative_to(args.snapshot.resolve()):
            raise ValueError("keep the manifest outside the snapshot directory")
        if args.command == "manifest":
            contents = json.dumps(inventory(args.snapshot), indent=2, sort_keys=True) + "\n"
            fd = os.open(args.manifest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as file:
                file.write(contents)
            print("Private recovery manifest created.")
        else:
            verify(args.snapshot, json.loads(args.manifest.read_text()))
            print("Recovery snapshot matches the private manifest; required databases passed integrity checks.")
    except (OSError, ValueError) as error:
        # OS errors can embed paths containing private agent names or other data.
        detail = error.strerror if isinstance(error, OSError) else str(error)
        parser.exit(1, f"recovery: {detail}\n")


if __name__ == "__main__":
    main()
