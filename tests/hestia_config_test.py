from copy import deepcopy
import unittest

from deploy.hestia import prepare


def fixture():
    cfg = {'agents':{'ownership':'explicit', 'entries':{
        'zeus':{'workspace':'/private/zeus','tools':{'allow':['sessions_send']}}, 'seneca':{}, 'main':{}}},
        'bindings':[{'agentId':'zeus','match':{'channel':'telegram','accountId':'default',
                     'peer':{'kind':kind,'id':peer}}} for kind,peer in [('direct','123'),('group','-99')]],
        'channels':{'telegram':{'enabled':True,'dmPolicy':'allowlist','allowFrom':['123'],
            'groups':{'-99':{'allowFrom':['123'],'requireMention':True}}, 'groupPolicy':'allowlist'}},
        'tools':{'agentToAgent':{'enabled':True,'allow':['main','zeus','seneca']}}}
    policy = dict(account='default',forum='-1001234567',owner='123',other='456',bot='789',
                  workspace='/private/workspace-hestia',agentDir='/private/agents/hestia/agent',
                  evidence=dict(account='default',forum='-1001234567',bot='789',pair=['123','456'],
                                count=3,isForum=True,unmentioned=True,canSend=True,canObserve=True))
    return cfg, policy


class ConfigTest(unittest.TestCase):
    def test_candidate_diff(self):
        for nested in (False,True):
            cfg,p = fixture()
            if nested:
                cfg['channels']['telegram']['accounts'] = {'default':{'enabled':True}}
            before = deepcopy(cfg)
            result = prepare(cfg,p)
            self.assertEqual(cfg,before)
            self.assertEqual(result['bindings'].pop(), {'agentId':'hestia','match':{
                'channel':'telegram','accountId':'default','peer':{'kind':'group','id':p['forum']}}})
            telegram = result['channels']['telegram']
            groups = telegram['accounts']['default'].pop('groups') if nested else telegram['groups']
            group = groups.pop(p['forum'])
            self.assertEqual(groups, before['channels']['telegram']['groups'])
            self.assertEqual(group['allowFrom'], ['123','456'])
            self.assertFalse(group['requireMention'])
            self.assertEqual(group['groupPolicy'],'allowlist')
            agent = result['agents']['entries'].pop('hestia')
            self.assertEqual(agent['workspace'],p['workspace'])
            self.assertEqual(agent['agentDir'],p['agentDir'])
            self.assertEqual(agent['tools']['allow'],['hestia'])
            self.assertFalse(agent['tools']['elevated']['enabled'])
            self.assertFalse(agent['memory']['search']['enabled'])
            self.assertEqual(result,before)

    def test_rejects_mismatched_policy_or_missing_evidence(self):
        cfg,p = fixture()
        for change in [dict(owner='456'),dict(other='789'),dict(other='00456'),dict(bot='123'),
                       dict(account='*'),dict(forum='-99'),dict(forum='*'),dict(workspace='~/.openclaw'),
                       dict(workspace='/private/zeus/other'),dict(agentDir=p['workspace']),
                       dict(workspace='/private/../zeus'),dict(evidence=None),dict(tools=['exec'])]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                prepare(cfg,dict(p,**change))
        for change in [dict(account='other'),dict(forum='-100777'),dict(bot='123'),dict(pair=['456','999']),
                       dict(isForum=False),dict(count=4),dict(unmentioned=False),dict(canSend=False),dict(canObserve=False)]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                prepare(cfg,dict(p,evidence=dict(p['evidence'],**change)))

    def test_rejects_policy_shadows(self):
        cfg,p = fixture()
        for key in ['*',p['forum'],p['forum']+':topic:34','-01001234567']:
            with self.subTest(key=key),self.assertRaises(ValueError):
                candidate = deepcopy(cfg)
                candidate['channels']['telegram']['groups'][key] = {'topics':{'34':{'agentId':'zeus'}}}
                prepare(candidate,p)
            with self.subTest(peer=key),self.assertRaises(ValueError):
                candidate = deepcopy(cfg)
                candidate['bindings'][1]['match']['peer']['id'] = key
                prepare(candidate,p)
        for change in [dict(dmPolicy='open'),dict(allowFrom=['123','456']),dict(allowFrom=['*']),
                       dict(groups={}),dict(enabled=False),dict(groupPolicy='disabled'),
                       dict(accounts={'default':{'allowFrom':['456']}})]:
            candidate = deepcopy(cfg)
            candidate['channels']['telegram'].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                prepare(candidate,p)

    def test_aliases_do_not_enable_other_routes(self):
        cfg,p = fixture()
        for alias in ['DEFAULT',' default ', '']:
            candidate = deepcopy(cfg)
            candidate['bindings'].insert(0,{'agentId':'main','match':{'channel':'telegram','accountId':alias,
                'peer':{'kind':'group','id':p['forum']}}})
            with self.subTest(alias=alias), self.assertRaises(ValueError):
                prepare(candidate,p)
        for key in ['telegram:456','tg:456', '0456']:
            candidate = deepcopy(cfg)
            candidate['channels']['telegram']['direct'] = {key:{'enabled':True}}
            with self.subTest(key=key), self.assertRaises(ValueError):
                prepare(candidate,p)
