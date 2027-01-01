"""Isolated synthetic scheduler, producers and transport for the personal review."""
from datetime import datetime, timedelta
from itertools import permutations
import json
import unittest
from unittest.mock import Mock

from weekly_review import Approval, DENIED, LIMIT, OVERSIZED, Request, ZONE, pages, review

DUE = datetime(2026, 12, 28, 9, tzinfo=ZONE)
WEEK = Request('session', 'activity', DUE - timedelta(days=7, hours=9), DUE - timedelta(hours=9))
APPROVED = Approval('weekly', '0 9 * * 1 Asia/Tomsk', DUE)
KEY = 'agent:zeus:cron:weekly:run:session'
ACTIVE = dict(enabled=True, jobId='weekly', schedule=APPROVED.schedule, occurrence=DUE,
              trigger='scheduled', agentId='zeus', sessionTarget='isolated',
              runSessionId='session', runSessionKey=KEY)
ORIGIN = dict(kind='internal_system', sourceTool='cron', jobId='weekly',
              runId='session', sourceSessionKey=KEY)
FACT = dict(id='a', at='2026-12-22T12:00:00+07:00', text='Прогулка')
PLAN = dict(FACT, id='b', text='Бассейн')
LARGE = [{'id': f'entry-{i}', 'at': '2026-12-22T12:00:00+07:00', 'text': 'Прогулка 🌨️'}
         for i in range(250)]


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def units(text):
    return len(text.encode('utf-16-le')) // 2


def producer(rows, *, complete=True):
    def read(request):
        for raw in pages(request, rows, complete=complete):
            yield dict(reply=raw, replyTruncated=False)
    return read


def change(reply, **fields):
    return dict(reply, reply=compact(dict(json.loads(reply['reply']), **fields)))


class ReviewTest(unittest.TestCase):
    def setUp(self):
        self.claimed = set()

    def claim(self, job, due, run):
        if due != DUE or (job, due) in self.claimed:
            return False
        self.claimed.add((job, due))
        return True

    def render(self, activity=producer([FACT]), calendar=producer([PLAN]), **overrides):
        args = dict(approved=APPROVED, active=ACTIVE, input_provenance=ORIGIN,
                    claim=self.claim, activity=activity, calendar=calendar)
        return review(**{**args, **overrides})

    def test_observations_first_and_plans_separate(self):
        activity = Mock(side_effect=producer([FACT]))
        calendar = Mock(side_effect=producer([PLAN]))
        self.assertEqual(self.render(activity, calendar),
                         '21.12.2026–27.12.2026\nФакты: 1 — Прогулка.\nПланы календаря: 1 — Бассейн.')
        for reader, source in [(activity, 'activity'), (calendar, 'calendar')]:
            reader.assert_called_once_with(Request('session', source,
                                                  datetime(2026, 12, 21, tzinfo=ZONE),
                                                  datetime(2026, 12, 28, tzinfo=ZONE)))

    def test_missing_or_untrusted_evidence_never_opens_readers(self):
        cases = [dict(approved=None), dict(active=None), dict(input_provenance=None),
                 dict(input_provenance=compact(ORIGIN)), dict(claim=None),
                 dict(claim=Mock(side_effect=TimeoutError)), dict(claim=lambda *args: 1)]
        for name, values in [('active', ACTIVE), ('input_provenance', ORIGIN)]:
            for field in values:
                cases.append({name: {k: v for k, v in values.items() if k != field}})
                cases.append({name: dict(values, **{field: 'wrong'})})
        for changes in [dict(trigger='manual'), dict(enabled=False), dict(agentId='main'),
                        dict(sessionTarget='main'), dict(occurrence=DUE - timedelta(days=7))]:
            cases.append(dict(active=dict(ACTIVE, **changes)))
        for case in cases:
            with self.subTest(case=case):
                private = Mock()
                self.assertEqual(self.render(private, private, **case), DENIED)
                private.assert_not_called()
        self.assertFalse(self.claimed)

    def test_manual_flag_must_be_absent_or_strictly_false_before_claim(self):
        for flag in (True, 0, None, 'false'):
            with self.subTest(flag=flag):
                claim = Mock(return_value=True)
                private = Mock()
                self.assertEqual(self.render(private, private, active=dict(ACTIVE, manualRun=flag),
                                             claim=claim), DENIED)
                claim.assert_not_called()
                private.assert_not_called()
        self.assertIn('Прогулка', self.render(active=dict(ACTIVE, manualRun=False)))

    def test_stale_and_replayed_launch_even_with_matching_metadata(self):
        private = Mock()
        stale = DUE - timedelta(days=7)
        old = Approval(APPROVED.job_id, APPROVED.schedule, stale)
        self.assertEqual(self.render(private, private, approved=old,
                                     active=dict(ACTIVE, occurrence=stale)), DENIED)
        self.assertIn('Прогулка', self.render())
        self.assertEqual(self.render(private, private), DENIED)
        key = 'agent:zeus:cron:weekly:run:again'
        self.assertEqual(self.render(private, private,
                                     active=dict(ACTIVE, runSessionId='again', runSessionKey=key),
                                     input_provenance=dict(ORIGIN, runId='again', sourceSessionKey=key)),
                         DENIED)
        private.assert_not_called()

    def test_large_snapshot_paged_before_transport_and_exactly_reassembled(self):
        self.assertEqual(units(compact(LARGE)), 18391)
        received = []

        def transport(request):
            for raw in pages(request, LARGE, complete=True):
                self.assertLess(units(raw), 4096)
                page = json.loads(raw)
                received.append(page)
                yield dict(reply=raw, replyTruncated=False)

        result = self.render(calendar=transport)
        self.assertGreater(len(received), 1)
        self.assertEqual([p['part'] for p in received], [f'{i:08d}' for i in range(1, len(received) + 1)])
        self.assertTrue(all(p['parts'] == f'{len(received):08d}' and p['count'] == 250 for p in received))
        self.assertEqual([r for p in received for r in p['records']], LARGE)
        self.assertEqual(result.splitlines()[-1], 'Планы календаря: 250 — например, Прогулка 🌨️.')
        self.assertNotIn('Пробелы', result)
        self.assertLess(len(result), 400)

    def test_distinct_examples_after_repeats_and_punctuation_before_gaps(self):
        rows = [*LARGE[:4], PLAN, dict(PLAN, id='c', text='я' * 100),
                dict(PLAN, id='d', text='Чтение')]
        result = self.render(calendar=producer(rows, complete=False))
        self.assertEqual(result.splitlines()[-1],
                         'Планы календаря: 7 — например, Прогулка 🌨️, Бассейн, '
                         + 'я' * 79 + '… Пробелы: неполный охват недели.')

    def test_lost_first_middle_or_last_part_keeps_remaining_evidence(self):
        for index in (0, 1, -1):
            self.claimed.clear()
            missing = []

            def lost(request):
                replies = list(producer(LARGE)(request))
                missing.extend(json.loads(replies.pop(index)['reply'])['records'])
                return replies

            result = self.render(calendar=lost)
            self.assertIn('Прогулка.', result)
            self.assertIn(f'Планы календаря: {250 - len(missing)}', result)
            self.assertIn('получено частей', result)

    def test_reordered_duplicate_parts_and_overlapping_records(self):
        def overlap(request):
            first, second = list(producer([dict(FACT, text='я' * 2200), PLAN,
                                           dict(FACT, id='c', text='ю' * 2200)])(request))
            rows = json.loads(second['reply'])['records']
            last = change(second, records=[PLAN, *rows])
            return [last, first, last]

        result = self.render(activity=overlap)
        self.assertIn('Факты: 3', result)
        self.assertNotIn('Пробелы', result)

    def test_conflicting_parts_and_identities_are_not_counted(self):
        def conflict(request):
            first, second = list(producer([dict(FACT, text='я' * 2200),
                                           dict(PLAN, text='ю' * 2200)])(request))
            return [first, second, change(first, records=[FACT]), first]

        rows = [FACT, dict(FACT, text='Ошибка'), FACT, PLAN]
        result = self.render(activity=producer(rows), calendar=conflict)
        self.assertIn('Факты: 1 — Бассейн', result)
        self.assertIn('противоречивые записи', result)
        self.assertIn('Планы календаря: 1 — ю', result)
        self.assertIn('противоречивые части', result)
        self.assertNotIn('Прогулка', result)

    def test_conflicting_copies_taint_an_identity_even_on_an_independent_part(self):
        reply, = producer([FACT, PLAN])(WEEK)
        first = change(reply, parts='00000002', records=[FACT])
        conflict = change(first, records=[dict(FACT, text='Ошибка')])
        second = change(reply, part='00000002', parts='00000002')
        for order in permutations([first, conflict, second]):
            with self.subTest(order=order):
                self.claimed.clear()
                facts = self.render(activity=lambda request: order).splitlines()[1]
                self.assertIn('Факты: 1 — Бассейн.', facts)
                self.assertIn('противоречивые части', facts)
                self.assertIn('противоречивые записи', facts)
                self.assertNotIn('Прогулка', facts)
                self.assertNotIn('Ошибка', facts)

    def test_oversized_conflict_cannot_leave_a_verified_copy(self):
        long = dict(FACT, text='я' * 5000)
        for pair in [(FACT, long), (long, FACT)]:
            with self.subTest(short_first=pair[0] is FACT):
                self.claimed.clear()
                facts = self.render(activity=producer([*pair, PLAN])).splitlines()[1]
                self.assertIn('Факты: 1 — Бассейн.', facts)
                self.assertIn('слишком длинная запись', facts)
                self.assertIn('противоречивые записи', facts)
                self.assertIn('подтверждено записей 1 из 2', facts)
                self.assertNotIn('Прогулка', facts)

    def test_producer_excludes_conflicts_even_if_only_one_page_survives(self):
        rows = [dict(FACT, id='x', text='Ложный факт'), dict(FACT, id='z', text='Гамма'),
                dict(FACT, id='x', text='Б' * 3850)]
        for extra in ([], [dict(FACT, text='А' * 2200), dict(PLAN, text='В' * 2200)]):
            replies = list(producer(rows + extra)(WEEK))
            self.assertEqual(len(replies), 2 if extra else 1)
            for reply in replies:
                self.claimed.clear()
                page = json.loads(reply['reply'])
                self.assertNotIn('x', [row['id'] for row in page['records']])
                facts = self.render(activity=lambda request: [reply]).splitlines()[1]
                self.assertIn('противоречивые записи', facts)
                self.assertNotIn('Ложный факт', facts)
                if page['part'] == '00000001':
                    self.assertIn('Гамма', facts)
                if extra:
                    self.assertIn('получено частей 1 из 2', facts)
                else:
                    self.assertIn('подтверждено записей 1 из 2', facts)

    def test_oversized_conflict_does_not_displace_a_borderline_page(self):
        short = dict(FACT, id='x', text='А' * 2200)
        long = dict(FACT, id='x', text='Б' * 5000)
        valid = [dict(FACT, id=str(i), text='В' * 2200) for i in range(8)]
        last = dict(FACT, id='z', text='я' * 3875)
        for rows in ([short, *valid, long, last], [*valid, long, last, short]):
            self.claimed.clear()
            replies = list(producer(rows)(WEEK))
            self.assertTrue(all(units(reply['reply']) < LIMIT for reply in replies))
            self.assertEqual([r for reply in replies for r in json.loads(reply['reply'])['records']],
                             [*valid, last])
            facts = self.render(activity=lambda request: replies).splitlines()[1]
            self.assertIn('подтверждено записей 9 из 10', facts)
            self.assertIn('противоречивые записи', facts)
            self.assertIn('слишком длинная запись', facts)

    def test_oversized_row_does_not_displace_a_row_that_fits_with_the_gap(self):
        long = dict(FACT, text='А' * 5000)
        raw, = pages(WEEK, [long, PLAN], complete=True)
        exact = dict(PLAN, text=PLAN['text'] + 'я' * (4095 - units(raw)))
        for rows in ([long, exact], [exact, long], [long, exact, long, exact]):
            reply, = pages(WEEK, rows, complete=True)
            self.assertEqual(units(reply), 4095)
            page = json.loads(reply)
            self.assertEqual(page['records'], [exact])
            self.assertEqual(page['count'], 2)
            self.assertEqual(page['record_flags'], OVERSIZED)

    def test_malformed_truncated_or_wrong_binding_is_a_gap(self):
        def broken(request):
            reply, = producer([PLAN])(request)
            raw = reply['reply']
            return [dict(reply=raw[:-1]), dict(reply=raw, replyTruncated=True),
                    dict(reply=raw, status='error'), change(reply, unknown=True),
                    dict(reply=raw + ' ' * (LIMIT - units(raw))),
                    dict(reply='{"part":1,' + raw[1:]), dict(reply='[]'), {},
                    *[change(reply, **fields) for fields in [
                        dict(source='activity'), dict(run='old'), dict(start='wrong'),
                        dict(end='wrong'), dict(part='00000002'), dict(count=-1),
                        dict(parts=0), dict(records=None), dict(complete=1),
                        dict(record_flags=True), dict(record_flags=4), dict(record_flags=-1)]]]

        result = self.render(calendar=broken)
        self.assertIn('Факты: 1 — Прогулка', result)
        self.assertNotIn('Бассейн', result)
        self.assertIn('повреждённая или обрезанная часть', result)
        self.assertNotIn('записей нет', result)

    def assert_rejected_field(self, key, value):
        with self.subTest(key=key, value=value):
            self.claimed.clear()
            reply, = producer([FACT])(WEEK)
            bad = change(reply, **{key: value})
            facts = self.render(activity=lambda request: [bad]).splitlines()[1]
            self.assertIn('повреждённая или обрезанная часть', facts)
            self.assertNotIn('Прогулка', facts)

    def test_part_numbers_require_positive_fixed_width_ascii_digits(self):
        for key in ('part', 'parts'):
            for value in (1, True, None, '1', '000000001', '00000000', '0000000１',
                          '0000000x', '+0000001', ' 0000001', '0000001\n'):
                self.assert_rejected_field(key, value)

    def test_week_binding_requires_exact_integer_epoch_seconds(self):
        reply, = producer([FACT])(WEEK)
        page = json.loads(reply['reply'])
        for key, instant in [('start', WEEK.start), ('end', WEEK.end)]:
            self.assertIs(type(page[key]), int)
            self.assertEqual(page[key], instant.timestamp())
            self.assert_rejected_field(key, instant.timestamp())
            self.assert_rejected_field(key, page[key] + 1)

    def test_manifest_conflict_and_silent_record_loss(self):
        def mismatch(request):
            replies = list(producer(LARGE)(request))
            replies[0] = change(replies[0], count=251)
            replies[-1] = change(replies[-1], records=[])
            return replies

        result = self.render(activity=mismatch)
        self.assertIn('расходятся итоги частей', result)
        self.assertIn('подтверждено записей', result)
        self.assertIn('Планы календаря: 1 — Бассейн', result)

    def test_verified_empty_requires_an_affirmative_complete_snapshot(self):
        self.assertEqual(self.render(producer([]), producer([])).count('записей нет'), 2)
        self.claimed.clear()
        result = self.render(producer([], complete=False), lambda request: [])
        self.assertIn('неполный охват недели', result)
        self.assertIn('нет ответа', result)
        self.assertNotIn('записей нет', result)

    def test_unavailable_keeps_independent_facts_and_does_not_leak_errors(self):
        def interrupted(request):
            yield next(producer(LARGE)(request))
            raise TimeoutError('private')

        result = self.render(activity=interrupted, calendar=Mock(side_effect=OSError('private')))
        self.assertIn('Прогулка', result)
        self.assertEqual(result.count('источник недоступен'), 2)
        self.assertNotIn('private', result)
        self.claimed.clear()
        result = self.render(activity=Mock(side_effect=TimeoutError))
        self.assertNotIn('Бассейн', result.splitlines()[1])
        self.assertIn('Планы календаря: 1 — Бассейн', result)

    def test_week_uses_local_occurrence_across_new_year(self):
        # Sunday UTC, already Monday in Tomsk.
        due = datetime.fromisoformat('2027-01-03T18:00:00Z')
        approved = Approval('weekly', '0 1 * * 1 Asia/Tomsk', due)
        result = self.render(producer([]), producer([]), approved=approved,
                             active=dict(ACTIVE, schedule=approved.schedule, occurrence=due),
                             claim=lambda *args: True)
        self.assertIn('28.12.2026–03.01.2027', result)

    def test_tomsk_half_open_week_and_invalid_records(self):
        rows = [dict(FACT, at='2026-12-20T17:00:00Z'),
                dict(PLAN, at='2026-12-27T16:59:59.999999Z')]
        bad = [dict(FACT, at=at, text='Ошибка') for at in
               ('2026-12-20T16:59:59Z', '2026-12-28T00:00:00+07:00', '2026-12-21T12:00:00')]
        bad.extend([None, dict(FACT, id=''), dict(FACT, text=False)])

        def tampered(request):
            reply, = producer(rows)(request)
            return [change(reply, records=rows + bad)]

        result = self.render(activity=tampered, calendar=producer(rows + bad))
        self.assertIn('Факты: 2 — Прогулка, Бассейн', result)
        self.assertIn('некорректная запись', result)
        self.assertIn('неполный охват недели', result)
        self.assertNotIn('Ошибка', result)

    def test_invalid_offset_components_rejected_by_both_sides(self):
        valid = [dict(FACT, at='2026-12-22T05:00:00.123Z'),
                 dict(PLAN, at='2026-12-22T12:00:00.456+06:30')]
        invalid = [dict(FACT, id=offset, at='2026-12-22T12:00:00' + offset, text='Ошибка')
                   for offset in ('+06:99', '+06:60', '-06:60', '+06:30:60', '+24:00')]

        def tampered(request):
            reply, = producer(valid)(request)
            return [change(reply, records=valid + invalid)]

        result = self.render(activity=tampered, calendar=producer(valid + invalid))
        self.assertIn('Факты: 2 — Прогулка, Бассейн. Пробелы: некорректная запись.', result)
        self.assertIn('Планы календаря: 2 — Прогулка, Бассейн. Пробелы: неполный охват недели.', result)

    def test_malformed_timestamps_leave_gaps_and_keep_independent_evidence(self):
        reply, = producer([FACT])(WEEK)
        for at in ('2026-12-22T12:00:00.123456xZ', '2026-12-22T12:00:00.1234567x+07:00',
                   '2026-12-22T12:00:00,123456.7-03:30', '2026-12-22T12:00:00.123456\nZ',
                   '2026-12-22T12:00:00.123456７Z', '2026-12-22T12:00:00.Z',
                   '2026-12-22x12:00:00Z', '2026-12-22T12:00:00Z\n',
                   '2026-12-22T12:00:00+06:30:15', '2026-12-22T12:00:00-033015',
                   '2026-12-20T17:00:00+00:00:00.5', '2026-12-27T16:59:59.600-00:00:00.5'):
            rows = [FACT, dict(FACT, id='bad', at=at, text='Ошибка')]
            injected = change(reply, records=rows, count=2)
            for path, reader, gap in [
                ('producer', producer(rows), 'неполный охват недели'),
                ('consumer', lambda request: [injected], 'некорректная запись, подтверждено записей 1 из 2'),
            ]:
                with self.subTest(at=at, path=path):
                    self.claimed.clear()
                    _, facts, plans = self.render(activity=reader).splitlines()
                    self.assertEqual(facts, f'Факты: 1 — Прогулка. Пробелы: {gap}.')
                    self.assertEqual(plans, 'Планы календаря: 1 — Бассейн.')

    def test_fractional_seconds_and_numeric_offsets_survive_both_sides(self):
        times = ['12:00:00.123456789Z', '12:00:00,5-03:30', '12:00:00+07', '12:00:00.123+0630']
        rows = [dict(FACT, id=str(i), at='2026-12-22T' + time) for i, time in enumerate(times)]
        self.assert_full_snapshot(rows)
        result = self.render(activity=producer(rows))
        self.assertIn(f'Факты: {len(rows)} — например, Прогулка.', result)
        self.assertNotIn('Пробелы', result)

    def test_mixed_row_sizes_survive_either_side_of_ten_pages(self):
        base = [dict(FACT, id=str(i), text='В' * 3200) for i in range(7)]
        a = dict(FACT, id='a', text='a' * 1000)
        b = dict(FACT, id='b', text='b' * 1000)
        z = dict(FACT, id='z', text='я' * 3859)
        for rows in ([*base, a, z, b], [*base, a, b, z]):
            self.claimed.clear()
            replies = self.assert_full_snapshot(rows)
            facts = self.render(activity=lambda request: (dict(reply=r) for r in replies)).splitlines()[1]
            self.assertIn('Факты: 10', facts)
            self.assertNotIn('Пробелы', facts)

    def assert_full_snapshot(self, rows):
        replies = list(pages(WEEK, rows, complete=True))
        decoded = [json.loads(raw) for raw in replies]
        self.assertTrue(all(units(raw) < LIMIT for raw in replies))
        for index, page in enumerate(decoded, 1):
            self.assertEqual(page['part'], f'{index:08d}')
            self.assertEqual(page['parts'], f'{len(replies):08d}')
            self.assertEqual(page['count'], len(rows))
            self.assertEqual(page['record_flags'], 0)
        self.assertEqual([r for p in decoded for r in p['records']], rows)
        return replies

    def test_serialized_sizes_across_page_number_transitions(self):
        for total, index, size in [(2, 1, 4095), (2, 1, 4094), (2, 1, 4093),
                                   (10, 9, 4095), (10, 10, 4095),
                                   (100, 99, 4095), (100, 100, 4095)]:
            with self.subTest(total=total, index=index, size=size):
                rows = [dict(FACT, id=str(i), text='я' * (2200 if total > 2 else 1))
                        for i in range(max(10, total))]
                row = rows[index - 1]
                sample = json.loads(next(pages(WEEK, rows, complete=True)))
                row['text'] += 'я' * (size - units(compact(dict(sample, records=[row]))))
                replies = self.assert_full_snapshot(rows)
                self.assertEqual(len(replies), total)
                self.assertEqual(units(replies[index - 1]), size)

    def test_near_limit_rows_keep_input_order_across_page_number_transitions(self):
        base = [dict(FACT, id=str(i), text='В' * 2200) for i in range(99)]
        for size in (3857, 3858, 3859, 3875):
            for count in (1, 9, 10):
                extra = [dict(FACT, id=chr(97 + i), text='я' * size) for i in range(count)]
                for rows in (base[:9] + extra, extra + base[:9]):
                    with self.subTest(size=size, count=count, first=rows[0]['id']):
                        self.assert_full_snapshot(rows)
        extra = [dict(FACT, id=chr(97 + i), text='я' * 3855) for i in range(9)]
        for size in (3856, 3874):
            widest = dict(FACT, id='z', text='я' * size)
            self.assert_full_snapshot([*base, *extra, widest])
            self.assert_full_snapshot([widest, *extra, *base])

    def test_nine_full_pages_and_a_short_record_all_fit(self):
        rows = [dict(FACT, id=str(i), text='я' * 3875) for i in range(9)] + [PLAN]
        replies = self.assert_full_snapshot(rows)
        self.assertEqual(list(map(units, replies[:-1])), [4095] * 9)
        self.assertEqual(json.loads(replies[-1])['records'], [PLAN])

    def test_serialized_size_boundary_and_oversized_record(self):
        request = WEEK
        row = dict(FACT, text='🌨️"\n')
        raw, = pages(request, [row], complete=True)
        row['text'] += 'я' * (4095 - units(raw))
        exact, = pages(request, [row], complete=True)
        self.assertEqual(units(exact), 4095)
        self.assertLess(len(exact), 4095)
        too_big = dict(row, text=row['text'] + 'я')
        oversized = compact(dict(json.loads(exact), records=[too_big]))
        self.assertEqual(units(oversized), 4096)
        rejected, = pages(request, [too_big], complete=True)
        self.assertEqual(json.loads(rejected)['record_flags'], OVERSIZED)
        self.assertEqual(json.loads(rejected)['records'], [])
        with self.assertRaises(ValueError):
            list(pages(Request('x' * LIMIT, 'activity', request.start, request.end), [], complete=True))
        result = self.render(activity=producer([row]), calendar=producer([too_big, PLAN]))
        self.assertIn('Факты: 1 — 🌨️"', result)
        self.assertIn('Планы календаря: 1 — Бассейн', result)
        self.assertIn('слишком длинная запись', result)
        self.assertEqual(result.count('Пробелы'), 1)
