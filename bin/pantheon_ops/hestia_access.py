"""Persist trusted roster checks separately from the owner's permissions."""
import re

if __package__:
    from .hestia_state import change, write
else:
    from hestia_state import change, write


KEY = 'account=? AND forum=?'


def _id(value):
    return isinstance(value, str) and re.fullmatch('[1-9][0-9]{0,15}', value) and int(value) < 2**53


def _scope(scope):
    account, forum = scope.get('account'), scope.get('forum')
    if not (isinstance(account, str) and re.fullmatch('[a-z0-9][a-z0-9_-]{0,63}', account) and
            isinstance(forum, str) and forum.startswith('-100') and _id(forum[1:])):
        raise ValueError('invalid forum scope')
    return account, forum


def configure(db, scope, *, pair, bot):
    """Initialize from private inventory, never from an observed membership list."""
    if not (isinstance(pair, list) and len(pair) == 2 and all(map(_id, [*pair, bot])) and len(set([*pair,bot])) == 3):
        raise ValueError('invalid forum roster')
    with write(db):
        db.execute('''CREATE TABLE IF NOT EXISTS forum_access (
            account TEXT NOT NULL, forum TEXT NOT NULL, owner TEXT NOT NULL, other TEXT NOT NULL, bot TEXT NOT NULL,
            verified INTEGER NOT NULL DEFAULT 0, fenced INTEGER NOT NULL DEFAULT 1,
            paused INTEGER NOT NULL DEFAULT 0, calendar INTEGER NOT NULL DEFAULT 1, epoch INTEGER NOT NULL DEFAULT 0,
            issued INTEGER NOT NULL DEFAULT 0, consumed INTEGER NOT NULL DEFAULT 0,
            last_date INTEGER NOT NULL DEFAULT 0, last_update INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(account,forum)) WITHOUT ROWID''')
        db.execute('''CREATE TABLE IF NOT EXISTS roster_checks (
            account TEXT NOT NULL, forum TEXT NOT NULL, ticket INTEGER NOT NULL,
            PRIMARY KEY(account,forum,ticket), FOREIGN KEY(account,forum) REFERENCES forum_access)
            WITHOUT ROWID''')
        change(db,'forum_access','''INSERT INTO forum_access(account,forum,owner,other,bot) VALUES(?,?,?,?,?)
                      ON CONFLICT(account,forum) DO NOTHING''', (*_scope(scope), *pair, bot))
        saved = current(db,scope)
        if saved['pair'] != pair or saved['bot'] != bot:
            raise ValueError('forum roster mismatch')
        return saved


def current(db, scope: dict) -> dict:
    account, forum = _scope(scope)
    row = db.execute('SELECT owner,other,bot,verified,fenced,paused,calendar,epoch FROM forum_access WHERE ' + KEY,
                     (account, forum)).fetchone()
    if not row:
        raise ValueError('unconfigured forum')
    owner, other, bot, verified, fenced, paused, calendar, epoch = row
    return dict(account=account, forum=forum, pair=[owner, other], bot=bot, epoch=epoch, verified=bool(verified),
                membershipPaused=bool(fenced), ownerPaused=bool(paused), calendarEnabled=bool(calendar))


def controls(db, scope, *, owner_paused, calendar_enabled):
    if type(owner_paused) is not bool or type(calendar_enabled) is not bool:
        raise ValueError('invalid owner settings')
    with write(db):
        change(db,'forum_access','UPDATE forum_access SET paused=?,calendar=?,epoch=epoch+1 WHERE ' + KEY +
                   ' AND (paused!=? OR calendar!=?)',
                   (owner_paused,calendar_enabled,*_scope(scope),owner_paused,calendar_enabled))
        return current(db,scope)


def begin_check(db, scope):
    """Reserve ordering before network I/O; service updates invalidate outstanding checks."""
    with write(db):
        key = _scope(scope)
        if not change(db,'forum_access','UPDATE forum_access SET issued=issued+1 WHERE ' + KEY,key):
            raise ValueError('unconfigured forum')
        ticket, = db.execute('SELECT issued FROM forum_access WHERE ' + KEY,key).fetchone()
        change(db,'roster_checks','INSERT INTO roster_checks VALUES(?,?,?)', (*key,ticket))
        return ticket


def observe(db, scope: dict, evidence: dict) -> dict:
    key = _scope(scope)
    with write(db):
        saved = current(db,scope)
        kind = evidence.get('kind')
        if kind == 'change' and _id(evidence.get('update')):
            update = int(evidence['update'])
            # Telegram may restart update numbering after a quiet week. The
            # service event's own timestamp orders sequences; IDs break ties.
            date = evidence.get('date')
            if type(date) is int and 0 < date < 2**53:
                changed = change(db,'forum_access','UPDATE forum_access SET last_date=?,last_update=? WHERE ' + KEY +
                                     ' AND (last_date,last_update)<(?,?)', (date,update,*key,date,update))
                if not changed:
                    return saved
            # Missing ordering evidence cannot prove that a change is stale.
            change(db,'forum_access','UPDATE forum_access SET consumed=issued,epoch=epoch+(fenced=0),fenced=1 WHERE ' + KEY,key)
            change(db,'roster_checks','DELETE FROM roster_checks WHERE ' + KEY, key)
        elif kind in ('snapshot', 'unavailable'):
            ticket = evidence.get('ticket')
            issued, consumed = db.execute('SELECT issued,consumed FROM forum_access WHERE ' + KEY, key).fetchone()
            if type(ticket) is not int or not 0 < ticket <= issued:
                raise ValueError('unissued membership observation')
            if ticket <= consumed or not change(db,'roster_checks','DELETE FROM roster_checks WHERE ' + KEY + ' AND ticket=?',
                                                (*key, ticket)):
                return saved
            # A timeout consumes its own ticket, but carries no facts that
            # could supersede a concurrently observed roster change.
            if kind == 'snapshot':
                change(db,'roster_checks','DELETE FROM roster_checks WHERE ' + KEY + ' AND ticket<?', (*key,ticket))
                change(db,'forum_access','UPDATE forum_access SET consumed=? WHERE ' + KEY, (ticket, *key))
                members = evidence.get('members')
                exact = (type(evidence.get('count')) is int and evidence['count'] == 3 and
                         isinstance(members,list) and len(members) == 3 and all(map(_id,members)) and
                         set(members) == {*saved['pair'],saved['bot']})
                change(db,'forum_access','''UPDATE forum_access SET verified=max(verified,?),
                              epoch=epoch+(fenced!=?), fenced=? WHERE ''' + KEY, (exact, not exact, not exact, *key))
        else:
            raise ValueError('invalid membership observation')
        return current(db,scope)
