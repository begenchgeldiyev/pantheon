import copy
import unittest

from deploy.team_route import prepare


class RouteTest(unittest.TestCase):
    def setUp(self):
        self.cfg = {'agents': {'entries': {k: {} for k in ('zeus','main','seneca','u_22')},
                               'defaults': {'model': {'fallbacks': ['other']}}},
                    'models': {'providers': {'cliproxy-gpt': {'api': 'openai-responses', 'models': []}}},
                    'tools': {'media': {'audio': True}}, 'bindings': [{'agentId': 'zeus'}]}
        self.team = dict(connectionId='team', generation='v1', provider='cliproxy-gpt',
                         model='gpt-6.3-astra', route='pantheon-team-astra', plan='GPT Team')

    def test_exact_team_only(self):
        original = copy.deepcopy(self.cfg)
        cfg, snapshot = prepare(self.cfg, [self.team], 'team', '123')
        self.assertEqual(self.cfg, original)
        self.assertEqual(set(snapshot['profiles']), {'zeus','main','seneca'})
        for key in snapshot['profiles']:
            agent = cfg['agents']['entries'][key]
            self.assertEqual(agent['model'], {'primary':'cliproxy-gpt/pantheon-team-astra','fallbacks':[]})
            self.assertEqual(agent['thinkingDefault'], 'high')
        self.assertEqual(cfg['agents']['entries']['u_22'], {})
        self.assertEqual(cfg['commands']['ownerAllowFrom'], ['telegram:123'])
        self.assertEqual(cfg['tools'], original['tools'])
        self.assertEqual(cfg['bindings'], original['bindings'])
        model = cfg['models']['providers']['cliproxy-gpt']['models'][0]
        self.assertTrue(model['reasoning'])
        self.assertEqual(model['input'], ['text','image'])

    def test_collision_or_missing_owner(self):
        for rows, owner in [([self.team], '*'), ([self.team, dict(self.team,connectionId='personal')], '123'),
                            ([dict(self.team,plan='GPT Personal')], '123'), ([], '123')]:
            with self.assertRaises(ValueError):
                prepare(self.cfg, rows, 'team', owner)
        self.cfg['commands'] = {'ownerAllowFrom':['*']}
        with self.assertRaises(ValueError):
            prepare(self.cfg, [self.team], 'team', '123')

    def test_explicit_shared_profile_and_ordered_reserves(self):
        self.cfg['agents']['entries']['hestia']={}
        primary=dict(self.team,tools=True,images=True,efforts=['high'])
        reserve=dict(primary,connectionId='second',route='pantheon-second',plan='Other')
        cfg,state=prepare(self.cfg,[primary,reserve],'team','123',reserves=['pantheon-second'])
        self.assertEqual(len(state['profiles']),3)
        self.assertEqual(state['shared']['mode'],'individual')
        self.assertEqual(state['shared']['primary']['model'],'gpt-6.3-astra')
        self.assertEqual(state['shared']['reserves'][0]['connectionId'],'second')
        self.assertEqual(cfg['agents']['entries']['hestia']['model']['fallbacks'],[])
        for bad in [dict(reserve,images=False),dict(reserve,tools=False),dict(reserve,efforts=['low'])]:
            with self.assertRaises(ValueError):
                prepare(self.cfg,[primary,bad],'team','123',reserves=['pantheon-second'])
