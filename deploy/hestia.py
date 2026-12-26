"""Render an offline candidate from a private forum inventory. Never install it."""
from copy import deepcopy
from pathlib import PurePosixPath
import re


def require(condition):
    if not condition:
        raise ValueError('incomplete or conflicting Hestia inventory')


def directory(name):
    require(isinstance(name, str) and re.fullmatch(r'/[A-Za-z0-9_./-]+', name))
    path = PurePosixPath(name)
    require(path.root == '/' and str(path) == name and '..' not in path.parts)
    return path


def check_inventory(policy, agents):
    require(set(policy) == {'account','forum','owner','other','bot','workspace','agentDir','evidence'})
    account, forum = policy['account'], policy['forum']
    require(re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,63}', str(account)) and isinstance(account, str))
    require(isinstance(forum, str) and re.fullmatch(r'-100[1-9][0-9]{0,12}', forum))
    owner, other, bot = (policy[k] for k in ('owner', 'other', 'bot'))
    for who in (owner, other, bot):
        require(isinstance(who, str) and re.fullmatch('[1-9][0-9]{0,15}', who) and int(who) < 2**53)
    require(len({owner, other, bot}) == 3)
    evidence = policy['evidence']
    require(isinstance(evidence, dict) and evidence == dict(account=account, forum=forum, bot=bot,
            pair=[owner, other], count=3, isForum=True, unmentioned=True, canSend=True, canObserve=True))
    require(all(evidence[key] is True for key in ('isForum','unmentioned','canSend','canObserve')))
    existing = [directory(entry[k]) for entry in [agents.get('defaults',{}), *agents['entries'].values()]
                for k in ('workspace','agentDir','cwd') if k in entry]
    for key in ('workspace','agentDir'):
        path = directory(policy[key])
        require('hestia' in path.parts if key == 'agentDir' else path.name == 'workspace-hestia')
        require(all(not path.is_relative_to(old) and not old.is_relative_to(path) for old in existing))
        existing.append(path)


def check_routes(bindings, account, forum, owner, other, groups):
    direct = previous = False
    for binding in bindings:
        require(binding['agentId'].strip().lower() != 'hestia')
        match = binding['match']
        if match['channel'].strip().lower() != 'telegram':
            continue
        require(re.fullmatch('[a-z0-9][a-z0-9_-]{0,63}',match.get('accountId','default')))
        if match.get('accountId','default') != account:
            continue
        peer = match.get('peer',{})
        key = str(peer.get('id',''))
        if peer.get('kind') == 'direct':
            require(re.fullmatch('[1-9][0-9]*',key) and key != other)
            if key == owner:
                require(binding['agentId'] == 'zeus' and not direct)
                direct = True
        else:
            require(peer.get('kind') == 'group' and re.fullmatch('-[1-9][0-9]*',key) and key != forum)
            previous |= binding['agentId'] == 'zeus' and key in groups
    require(direct and previous)


def prepare(config: dict, policy: dict) -> dict:
    cfg = deepcopy(config)
    agents = cfg['agents']
    check_inventory(policy, agents)
    require(not any(key.strip().lower() == 'hestia' for key in agents['entries']))
    account, forum, owner, other = (policy[k] for k in ('account','forum','owner','other'))
    telegram = cfg['channels']['telegram']
    accounts = telegram.get('accounts',{})
    require(all(re.fullmatch('[a-z0-9][a-z0-9_-]{0,63}',k) for k in accounts))
    require(account in accounts if accounts else account == 'default')
    target = accounts[account] if accounts else telegram
    effective = {**telegram, **target}
    require(telegram.get('enabled',True) is True and effective.get('enabled',True) is True)
    require(effective.get('dmPolicy') == 'allowlist' and effective.get('groupPolicy') != 'disabled')
    allowed = {str(user).removeprefix('telegram:') for user in effective.get('allowFrom',[])}
    require(owner in allowed and other not in allowed and all(re.fullmatch('[1-9][0-9]*',v) for v in allowed))
    require(all(re.fullmatch('[1-9][0-9]*',k) and k != other for k in effective.get('direct',{})))
    # A nonempty account map replaces inherited groups, so carry the entire
    # effective map forward without changing the root or any other account.
    groups = target.get('groups',{})
    if not groups and len(accounts) <= 1:
        groups = telegram.get('groups',{})
    for layer in (telegram, target):
        for key in layer.get('groups',{}):
            require(re.fullmatch('-[1-9][0-9]*',key) and key != forum)
    check_routes(cfg['bindings'], account, forum, owner, other, groups)
    agents['entries']['hestia'] = {
        'workspace':policy['workspace'], 'agentDir':policy['agentDir'],
        'memory':{'search':{'enabled':False}}, 'skills':[],
        'tools':{'allow':['hestia'], 'elevated':{'enabled':False}, 'agentToAgent':{'send':[]}},
    }
    target['groups'] = {**deepcopy(groups), forum:{'groupPolicy':'allowlist','allowFrom':[owner, other],
                        'requireMention':False,'requireMentionInBotThreads':False,'tools':{'allow':['hestia']}}}
    cfg['bindings'].append({'agentId':'hestia','match':{'channel':'telegram','accountId':account,
                                                       'peer':{'kind':'group','id':forum}}})
    return cfg
