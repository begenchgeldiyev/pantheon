from copy import deepcopy
import json
import unittest

from calendar_series import next_window, plan_schedule, series_matches


def schedule():
    return dict(action='schedule', owner='123', calendar='primary', request='m38',
                summary='Call', timeZone='Asia/Tomsk', startDate='2026-12-28', through='2027-03-31',
                rules=[dict(item='mon', days=['MO'], start='11:00', end='11:30'),
                       dict(item='rest', days=['TU', 'WE', 'TH', 'FR'], start='11:15', end='11:30')],
                years={'2026': dict(source='Fixture A', verified=True,
                                    daysOff=['2026-12-31'], workingDays=[]),
                       '2027': dict(source='Fixture B', verified=True,
                                    daysOff=['2027-01-01'], workingDays=['2027-01-02'])})


class ScheduleTest(unittest.TestCase):
    def test_two_bounded_masters_across_years_without_added_saturday(self):
        item = schedule()
        plan = plan_schedule(item)
        self.assertEqual(plan, plan_schedule(dict(item, item='proposal')))
        self.assertEqual(plan, json.loads(json.dumps(plan)))
        self.assertEqual(item, schedule())
        self.assertEqual(plan['sources'], {'2026': 'Fixture A', '2027': 'Fixture B'})
        self.assertEqual((plan['first'], plan['last']), ('2026-12-28', '2027-03-31'))
        self.assertEqual(plan['skipped'], ['2026-12-31', '2027-01-01'])
        mon, rest = plan['rules']
        self.assertEqual(mon['last'], '2027-03-29')
        self.assertEqual(mon['fields']['recurrence'], ['RRULE:FREQ=WEEKLY;BYDAY=MO;UNTIL=20270329T040000Z'])
        self.assertEqual(rest['first'], '2026-12-29')
        self.assertEqual(rest['skipped'], plan['skipped'])
        self.assertEqual(rest['fields'], {
            'summary': 'Call',
            'start': {'dateTime': '2026-12-29T11:15:00+07:00', 'timeZone': 'Asia/Tomsk'},
            'end': {'dateTime': '2026-12-29T11:30:00+07:00', 'timeZone': 'Asia/Tomsk'},
            'recurrence': ['RRULE:FREQ=WEEKLY;BYDAY=TU,WE,TH,FR;UNTIL=20270331T041500Z',
                           'EXDATE:20261231T041500Z,20270101T041500Z']})

    def test_actual_bounds_and_explicit_weekend_transfer(self):
        item = schedule()
        item['rules'] = [dict(item['rules'][0], days=['SA', 'SU'], start='01:00')]
        item['through'] = '2027-01-09'
        plan = plan_schedule(item)
        self.assertEqual((plan['first'], plan['last']), ('2027-01-02', '2027-01-02'))
        self.assertEqual(plan['skipped'], ['2027-01-03', '2027-01-09'])
        rule, = plan['rules']
        self.assertEqual(rule['skipped'], plan['skipped'])
        self.assertEqual(rule['fields']['recurrence'],
                         ['RRULE:FREQ=WEEKLY;BYDAY=SA,SU;UNTIL=20270101T180000Z'])
        self.assertIsNone(next_window(rule, 'SU', '2027-01-01T00:00:00+07:00'))
        item['years']['2027']['workingDays'] = []
        with self.assertRaises(ValueError):
            plan_schedule(item)

    def test_holidays_at_both_edges_and_empty_rule_in_a_nonempty_schedule(self):
        item = schedule()
        item['years']['2026']['daysOff'].append('2026-12-28')
        item['years']['2027']['daysOff'].append('2027-03-31')
        plan = plan_schedule(item)
        self.assertEqual((plan['first'], plan['last']), ('2026-12-29', '2027-03-30'))
        self.assertEqual(plan['skipped'], ['2026-12-28', '2026-12-31', '2027-01-01', '2027-03-31'])
        mon, rest = plan['rules']
        self.assertEqual(mon['fields']['start']['dateTime'], '2027-01-04T11:00:00+07:00')
        self.assertEqual(mon['skipped'], ['2026-12-28'])
        self.assertEqual(mon['fields']['recurrence'], ['RRULE:FREQ=WEEKLY;BYDAY=MO;UNTIL=20270329T040000Z'])
        self.assertEqual(rest['last'], '2027-03-30')
        self.assertEqual(rest['skipped'], ['2026-12-31', '2027-01-01', '2027-03-31'])
        self.assertEqual(rest['fields']['recurrence'],
                         ['RRULE:FREQ=WEEKLY;BYDAY=TU,WE,TH,FR;UNTIL=20270330T041500Z',
                          'EXDATE:20261231T041500Z,20270101T041500Z'])
        with self.assertRaises(ValueError):
            plan_schedule(dict(item, through='2026-12-30'))

    def test_missing_evidence_never_proposes_a_partial_plan(self):
        item = schedule()
        self.assertEqual(plan_schedule(dict(item, years={})), {'ask': 'source', 'years': [2026, 2027]})
        for field, value in [('verified', False), ('verified', 1), ('source', '  '), ('source', None)]:
            with self.subTest(field=field, value=value):
                item = schedule()
                item['years']['2027'][field] = value
                self.assertEqual(plan_schedule(item), {'ask': 'source', 'years': [2027]})
        for field in ['workingDays', 'daysOff']:
            item = schedule()
            del item['years']['2026'][field]
            self.assertEqual(plan_schedule(item), {'ask': 'source', 'years': [2026]})

    def test_bad_terms_rules_and_overrides(self):
        item = schedule()
        for overrides in [dict(startDate='20261228'), dict(through='2027-02-29'),
                          dict(through='2026-12-27'), dict(timeZone='UTC'), dict(timeZone=None),
                          dict(rules=[]), dict(summary=' '), dict(years=[])]:
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                plan_schedule(dict(item, **overrides))
        for overrides in [dict(item='mon'), dict(item=' '), dict(days=[]), dict(days='TU'),
                          dict(days=['TU', 'MO']), dict(days=['TU', 'TU']), dict(days=['XX']),
                          dict(start='9:30'), dict(start='24:00'), dict(end='11:30+07:00'),
                          dict(timeZone='UTC'), dict(recurrence=['RRULE:FREQ=DAILY']),
                          dict(end='11:15'), dict(end='00:00')]:
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                plan_schedule(dict(item, rules=[item['rules'][0], dict(item['rules'][1], **overrides)]))
        for overrides in [dict(daysOff=['2027-01-02']), dict(daysOff=['2026-12-30']),
                          dict(workingDays=['2027-02-29']), dict(workingDays='2027-01-02')]:
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                bad = deepcopy(item)
                bad['years']['2027'].update(overrides)
                plan_schedule(bad)

    def test_next_tuesday_strictly_future_and_in_the_term(self):
        item = schedule()
        item['years']['2027']['daysOff'].append('2027-01-05')
        mon, rest = plan_schedule(item)['rules']
        before = '2026-12-29T11:14:59+07:00'
        self.assertIsNone(next_window(mon, 'TU', before))
        self.assertEqual(next_window(rest, 'TU', before)['start'], '2026-12-29T11:15:00+07:00')
        self.assertEqual(next_window(rest, 'TU', '2026-12-29T11:15:00+07:00'),
                         {'start': '2027-01-12T11:15:00+07:00', 'end': '2027-01-12T11:30:00+07:00'})
        self.assertIsNone(next_window(rest, 'TU', '2027-03-30T12:00:00+07:00'))
        self.assertEqual(next_window(rest, 'TU', '2026-10-01T00:00+07:00')['start'],
                         '2026-12-29T11:15:00+07:00')
        for value in ['2026-12-29T11:00', '2026-12-29T04:00Z', '2026-12-29T11:00:00+03:00',
                      '2026-12-29T11:00:00+06:60']:
            with self.subTest(value=value), self.assertRaises(ValueError):
                next_window(rest, 'TU', value)


class SeriesReadbackTest(unittest.TestCase):
    def setUp(self):
        self.fields = plan_schedule(schedule())['rules'][1]['fields']
        self.fields['extendedProperties'] = {'private': {'pantheonRequest': 'marker'}}
        self.event = dict(deepcopy(self.fields), id='master', status='confirmed')

    def test_provider_reordered_parts_days_and_regrouped_exclusions(self):
        self.assertTrue(series_matches(self.fields, self.event))
        self.event['recurrence'] = ['EXDATE;TZID=Asia/Tomsk:20270101T111500',
                                    'RRULE:UNTIL=20270331T041500Z;BYDAY=FR,TU,TH,WE;FREQ=WEEKLY',
                                    'EXDATE:20261231T041500Z']
        self.event['start']['dateTime'] = '2026-12-29T11:15:00.000+07:00'
        self.assertTrue(series_matches(self.fields, self.event))
        self.fields['eventId'] = 'different'
        self.assertFalse(series_matches(self.fields, self.event))

    def test_rejects_incomplete_or_contradictory_readback(self):
        rule, exceptions = self.fields['recurrence']
        for lines in [[], [rule], [exceptions], [rule, exceptions, rule], [rule, exceptions, exceptions],
                      [rule, exceptions, 'RDATE:20270102T041500Z'], [rule + ';COUNT=4', exceptions],
                      [rule + ';FREQ=WEEKLY', exceptions], [rule.replace('TU,', ''), exceptions],
                      [rule.replace('0331', '0401'), exceptions], [rule, exceptions.replace('0415', '0400')]]:
            with self.subTest(lines=lines):
                self.assertFalse(series_matches(self.fields, dict(self.event, recurrence=lines)))
        start = self.event['start']
        for overrides in [dict(id=' '), dict(id=True), dict(status='cancelled'), dict(summary='Other'),
                          dict(recurringEventId='parent'), dict(originalStartTime=start),
                          dict(extendedProperties={'private': {'pantheonRequest': 'other'}}),
                          dict(extendedProperties=None), dict(end=start), dict(start=dict(start, date='2026-12-29')),
                          dict(start=dict(start, timeZone='Asia/Novosibirsk')),
                          dict(start=dict(start, dateTime='2026-12-29T11:15:00')),
                          dict(start=dict(start, dateTime='2026-12-29T11:15:00+06:60')),
                          dict(start=dict(start, dateTime='2026-12-29T11:15:00+03:00'))]:
            with self.subTest(overrides=overrides):
                self.assertFalse(series_matches(self.fields, dict(self.event, **overrides)))
        self.assertFalse(series_matches(self.fields, None))
        del self.fields['extendedProperties']
        self.assertFalse(series_matches(self.fields, self.event))


if __name__ == '__main__':
    unittest.main()
