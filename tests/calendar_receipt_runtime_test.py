"""Offline receipt tools, real local CLI and a synthetic read-only label checker."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
WORK = dict(label='work', prefix='[work]', colorId='9')
PERSONAL = dict(label='personal', prefix='[personal]', colorId='2')
CREATE = dict(action='prepare', operation='create', project='Маяк', summary='Работа над Маяком',
              start='2026-12-24T11:00:00+07:00', end='2026-12-24T12:00:00+07:00')

# Each invocation starts a new runtime with fresh synthetic Telegram authority.
RUNTIME = """
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {homedir} from 'node:os';
import {calendarReceiptTool,photoReceiptTool,photoCaptionStart} from './native-images.mjs';
import {telegramReply,delegateReply,invalidateCalendarInstruction} from './pantheon-image-reply.mjs';

assert.equal(homedir(),process.cwd());
const {request,photo,args}=JSON.parse(readFileSync(0,'utf8'));
const cfg={commands:{ownerAllowFrom:['telegram:123']},channels:{telegram:{}},
  agents:{entries:{zeus:{},main:{}}},bindings:[{agentId:'zeus',match:{channel:'telegram'}}]};
const origin={kind:'inter_session',sourceSessionKey:'agent:zeus:main',sourceChannel:'telegram',sourceTool:'sessions_send'};
const provenance={...origin,sourcePromptPrefix:photoCaptionStart,telegramInstructionId:request};
const message={message_id:Number(request),text:'Запомни правило для Маяка',chat:{id:123,type:'private'},from:{id:123,is_bot:false}};
function turn(input) {
  const route={agentId:'zeus',sessionKey:origin.sourceSessionKey,accountId:'default'};
  const source=telegramReply(input,route,()=>cfg,undefined,{},cfg,true);
  const sessionKey='agent:main:main';
  return {sessionKey,inputProvenance:{...origin,imageReplyId:delegateReply(source,sessionKey,input.text)}};
}
const text=turn(message);
const tool=photo ? photoReceiptTool('main',provenance,cfg) : calendarReceiptTool('main',text);
assert.equal(tool.name,photo?'photo_calendar_receipt':'calendar_receipt');
assert.equal(tool.parameters.properties.action.enum.includes('remember'),!photo);
assert.equal('classification' in tool.parameters.properties,!photo);
if (photo) {
  assert.equal(photoReceiptTool('main',{...provenance,sourceTool:'exec'},cfg),undefined);
} else {
  assert.equal(calendarReceiptTool('main',turn({...message,forward_origin:{}})),undefined);
  const stale=turn(message);
  const revoked=calendarReceiptTool('main',stale);
  invalidateCalendarInstruction(stale);
  await assert.rejects(revoked.execute('fixture',args),/instruction expired/i);
}
try {
  const {details,content}=await tool.execute('fixture',args);
  assert.deepEqual(JSON.parse(content[0].text),details);
  assert.equal(details.request,request);
  assert.ok(!('readbackToken' in details));
  console.log(JSON.stringify(details));
} catch (err) {
  assert.match(err.message,/^(Unsupported calendar action|Invalid calendar arguments)$/);
  console.log('{"denied":true}');
}
"""

PLAN = """#!/usr/bin/env python3
import json, sys, time
from pathlib import Path
data = json.load(sys.stdin)
with Path('calls').open('a') as log:
    print(json.dumps([sys.argv[1:], data]), file=log)
assert sys.argv[1:] == ['verify-label']
if Path('pause').exists():
    Path('checking').touch()
    while Path('pause').exists():
        time.sleep(0.01)
    Path('checking').unlink()
label = data['label']
color = {'work':'9', 'personal':'2'}[label]
if Path('disagree').exists():
    color = '8'
print(json.dumps(dict(status='verified', label=label, colorId=color)))
"""


class CalendarReceiptRuntimeTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.engine = shutil.which('node') or shutil.which('bun')
        self.assertTrue(self.engine, 'Node or Bun required for the calendar runtime fixture')
        runtime = self.home / 'native-images.mjs'
        shutil.copyfile(ROOT / 'deploy/native-images.mjs', runtime)
        shutil.copyfile(ROOT / 'deploy/image-reply.mjs', self.home / 'pantheon-image-reply.mjs')
        # Only unrelated OpenClaw imports are inert. Never import an installed bundle.
        for names, filename in re.findall(r"import \{ (.*?) \} from '\./([^/]+\.mjs)';", runtime.read_text()):
            if filename != 'pantheon-image-reply.mjs':
                exports = [name.split()[0] + '=undefined' for name in names.split(',')]
                (self.home / filename).write_text('export const ' + ','.join(exports) + ';')
        (self.home / 'run.mjs').write_text(RUNTIME)
        helper = self.home / 'bin/pantheon-dialogue'
        helper.mkdir(parents=True)
        (helper / 'pantheon-calendar').symlink_to(ROOT / 'bin/pantheon-calendar')
        plan = self.home / 'bin/pantheon-plan'
        plan.write_text(PLAN)
        plan.chmod(0o700)

    def call(self, message_id, *, photo=False, **args):
        payload = dict(request=str(message_id), photo=photo, args={'calendar': 'primary', 'item': 'one', **args})
        result = subprocess.run([self.engine, 'run.mjs'], cwd=self.home, text=True,
                                env=dict(HOME=str(self.home), TMPDIR=str(self.home), PATH=os.defpath,
                                         PYTHONDONTWRITEBYTECODE='1', PANTHEON_PROFILE_FILE=str(self.home / 'profile')),
                                input=json.dumps(payload), capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_classified_readback_and_operator_disagreement(self):
        rule = dict(action='remember', project='Маяк', classification=WORK)
        for bad in [dict(photo=True), dict(owner='456'), dict(request='999')]:
            self.assertEqual(self.call(1, **rule, **bad), {'denied': True})
        self.assertEqual(self.call(1, **rule), {'status': 'remembered', 'request': '1'})
        self.assertEqual(self.call(2, **CREATE, ambiguous=True)['ask'], 'category')
        for photo, request in [(False, 2), (True, 3)]:
            with self.subTest(photo=photo):
                ready = self.call(request, photo=photo, **CREATE)
                self.assertEqual((ready['status'], ready['label']), ('ready', 'work'))
                event = dict(ready['fields'], id=f'event-{request}')
                self.assertEqual((event['summary'], event['colorId']), ('[work] Работа над Маяком', '9'))
                self.assertEqual(self.call(request, photo=photo, action='resolve', label='personal', event=event),
                                 {'denied': True})
                for injection in (dict(requireLabel=False), dict(verifiedLabel='work'), dict(readbackToken='fake')):
                    self.assertEqual(self.call(request, photo=photo, action='resolve', event=event, **injection),
                                     {'denied': True})
                partial = self.call(request, photo=photo, action='resolve', event=dict(event, colorId='2'))
                self.assertEqual((partial['status'], partial['time'], partial['color']), ('unknown', 'verified', 'unknown'))
                self.assertNotIn('fields', self.call(request, photo=photo, **CREATE))

                fault = self.home / 'disagree'
                fault.touch()
                uncertain = self.call(request, photo=photo, action='resolve', event=event)
                self.assertEqual((uncertain['status'], uncertain['labelStatus']), ('unknown', 'unknown'))
                self.assertEqual([uncertain[k] for k in ('time', 'summary', 'color')], ['verified'] * 3)
                self.assertEqual(uncertain['lookup'], {'eventId': event['id']})
                self.assertNotIn('fields', uncertain)
                for args in [CREATE, dict(action='status')]:
                    replay = self.call(request, photo=photo, **args)
                    self.assertEqual(replay, uncertain)
                fault.unlink()
                wrong = self.call(request, photo=photo, action='resolve', event=dict(event, id='another'))
                self.assertEqual(wrong['status'], 'unknown')
                checked = self.call(request, photo=photo, action='resolve', event=event)
                self.assertEqual((checked['status'], checked['labelStatus'], checked['label']),
                                 ('verified', 'verified', 'work'))
                self.assertEqual(self.call(request, photo=photo, action='status'), checked)
        calls = [json.loads(line) for line in (self.home / 'calls').read_text().splitlines()]
        self.assertEqual(calls, [[['verify-label'], dict(calendar='primary', label='work',
                                 event=dict(id=f'event-{request}', summary='[work] Работа над Маяком', colorId='9'))]
                                 for request in (2, 2, 3, 3)])

    def test_linked_settle_checks_label_before_releasing_slot(self):
        self.call(1, action='remember', project=CREATE['project'], classification=WORK)
        original = dict(id='original', summary='Чтение', start=CREATE['start'], end=CREATE['end'])
        move = dict(request='2', item='move')
        replacement = dict(request='3', item='replacement')
        staged = self.call(2, action='stage', item='move', operation='update', event=original,
                           change='move', minutes=60, override=PERSONAL, events=[original])
        add = dict(CREATE, action='stage', item='replacement', related=move,
                   revision=staged['revision'], events=[original])
        self.assertEqual(self.call(3, **add, ambiguous=True)['ask'], 'category')
        pair = self.call(3, **add)

        def advance(state, event):
            return self.call(3, action='advance', item='replacement', related=replacement,
                             revision=state['revision'], events=[event])

        first = advance(pair, original)
        self.assertEqual((first['status'], first['write']), ('ready', move))
        moved = {**original, **first['fields']}
        settle = dict(action='settle', item='replacement', related=move, event=moved)
        for injection in (dict(requireLabel=False), dict(verifiedLabel='personal'), dict(readbackToken='fake')):
            self.assertEqual(self.call(3, **settle, **injection), {'denied': True})

        fault = self.home / 'disagree'
        fault.touch()
        pending = self.call(3, **settle)
        self.assertEqual((pending['status'], pending['labelStatus'], pending['write']), ('unknown', 'unknown', move))
        self.assertIn('Не проверено', pending['summary'])
        blocked = advance(pending, moved)
        self.assertEqual(blocked['status'], 'unknown')
        self.assertNotIn('fields', blocked)

        fault.unlink()
        checked = self.call(3, **settle)
        self.assertEqual((checked['labelStatus'], checked['label']), ('verified', 'personal'))
        self.assertIn('12:00–13:00', checked['summary'])
        second = advance(checked, moved)
        self.assertEqual((second['status'], second['write']), ('ready', replacement))
        created = dict(second['fields'], id='replacement')
        done = self.call(3, action='settle', item='replacement', related=replacement, event=created)
        self.assertEqual((done['status'], done['labelStatus'], done['label']), ('verified', 'verified', 'work'))
        self.assertIn('11:00–12:00', done['summary'])
        self.assertIn('12:00–13:00', done['summary'])
        calls = [json.loads(line) for line in (self.home / 'calls').read_text().splitlines()]
        self.assertEqual([(data['event']['id'], data['label']) for _, data in calls],
                         [('original', 'personal'), ('original', 'personal'), ('replacement', 'work')])

    def test_repeated_settle_rechecks_only_the_matching_verified_member(self):
        reading = dict(request='1', item='reading')
        lunch = dict(request='2', item='lunch')
        original = dict(id='book', summary='Чтение', start='2026-12-24T12:00:00+07:00',
                        end='2026-12-24T13:00:00+07:00')
        cut = self.call(1, action='stage', item='reading', operation='update', event=original,
                        change='shorten', minutes=30, override=WORK, events=[original])
        pair = self.call(2, action='stage', item='lunch', operation='create', summary='Обед',
                         start='2026-12-24T12:30:00+07:00', end=original['end'], override=PERSONAL,
                         related=reading, revision=cut['revision'], events=[original])
        advance = dict(action='advance', item='lunch', related=lunch)
        first = self.call(2, **advance, revision=pair['revision'], events=[original])
        self.assertEqual(first['write'], reading)
        moved = {**original, **first['fields']}
        settle = dict(action='settle', item='lunch', related=reading, event=moved)
        checked = self.call(2, **settle)
        self.assertEqual((checked['status'], checked['labelStatus']), ('staged', 'verified'))
        self.assertIn('Проверено', checked['summary'])
        self.assertIn('12:00–12:30', checked['summary'])
        saved = self.call(1, action='status', item='reading')
        self.assertEqual(saved['labelStatus'], 'verified')

        fault = self.home / 'disagree'
        fault.touch()
        repeated = self.call(2, **settle)
        self.assertEqual((repeated['label'], repeated['labelStatus']), ('work', 'unknown'))
        self.assertEqual((repeated['status'], repeated['lookup']), ('unknown', {'eventId': 'book'}))
        self.assertEqual(repeated['summary'], checked['summary'])
        self.assertEqual(repeated['summaryStatus'], 'verified')
        wrong_color = dict(settle, event=dict(moved, colorId='7'))
        partial = self.call(2, **wrong_color)
        self.assertEqual(partial['color'], 'unknown')
        self.assertNotIn('labelStatus', partial)
        self.assertNotIn('write', partial)
        self.assertEqual(partial['summary'], checked['summary'])
        self.assertEqual(self.call(1, action='status', item='reading'), saved)
        second = self.call(2, **advance, revision=checked['revision'], events=[moved])
        self.assertEqual(second['write'], lunch)
        meal = dict(second['fields'], id='meal')
        partial = self.call(2, **wrong_color)
        self.assertEqual((partial['status'], partial['color']), ('unknown', 'unknown'))
        self.assertEqual((partial['write'], partial['lookup']), (lunch, meal['extendedProperties']['private']))
        self.assertEqual(partial['summary'], second['summary'])
        self.assertNotIn('fields', partial)
        pending = self.call(2, action='settle', item='lunch', related=lunch, event=meal)
        self.assertEqual((pending['label'], pending['labelStatus']), ('personal', 'unknown'))
        partial = self.call(2, **wrong_color)
        self.assertEqual((partial['write'], partial['lookup']), (lunch, {'eventId': 'meal'}))
        self.assertEqual(partial['summary'], pending['summary'])
        repeated = self.call(2, **settle)
        self.assertEqual((repeated['label'], repeated['labelStatus']), ('work', 'unknown'))
        self.assertEqual((repeated['write'], repeated['lookup']), (lunch, {'eventId': 'meal'}))
        self.assertEqual(repeated['summary'], pending['summary'])
        fault.unlink()
        done = self.call(2, action='settle', item='lunch', related=lunch, event=meal)
        self.assertEqual(done['status'], 'verified')
        self.assertEqual(self.call(2, **settle)['summary'], done['summary'])
        self.assertEqual(self.call(1, action='status', item='reading'), saved)
        calls = [json.loads(line) for line in (self.home / 'calls').read_text().splitlines()]
        book_check, meal_check = ('book', 'work'), ('meal', 'personal')
        self.assertEqual([(data['event']['id'], data['label']) for _, data in calls],
                         [book_check, book_check, meal_check, book_check, meal_check, book_check])

    def test_delayed_verifier_cannot_release_slot_after_newer_readback(self):
        original = dict(id='one', summary=CREATE['summary'], start=CREATE['start'], end=CREATE['end'])
        ready = self.call(1, action='prepare', operation='update', event=original,
                          change='move', minutes=60, override=WORK)
        moved = {**original, **ready['fields']}
        dependent = dict(action='prepare', item='mail', operation='create', dependsOn='one',
                         summary='Почта', start=original['start'], end=original['end'])
        pause = self.home / 'pause'
        pause.touch()
        with ThreadPoolExecutor(max_workers=1) as pool:
            delayed = pool.submit(self.call, 1, action='resolve', event=moved)
            try:
                deadline = time.monotonic() + 4
                while not (self.home / 'checking').exists():
                    self.assertLess(time.monotonic(), deadline, 'verifier did not start')
                    time.sleep(0.01)
                latest = self.call(1, action='resolve', event=original)
                self.assertEqual(latest, dict(request='1', status='unknown', lookup={'eventId': 'one'}))
                self.assertEqual(self.call(1, action='status'), latest)
            finally:
                pause.unlink()
            self.assertEqual(delayed.result(), latest)
            self.assertFalse((self.home / 'checking').exists(), 'verifier timed out before release')
        self.assertEqual(self.call(1, action='status'), latest)
        self.assertEqual(self.call(1, **dependent)['reason'], 'unverified_dependency')
        self.assertEqual(self.call(1, action='resolve', event=moved)['labelStatus'], 'verified')
        self.assertEqual(self.call(1, **dependent)['status'], 'ready')

    def test_matching_resolve_rechecks_mapping_without_changing_verified_history(self):
        ready = self.call(1, **CREATE, override=WORK)
        event = dict(ready['fields'], id='one')
        historical = self.call(1, action='resolve', event=event)
        self.assertEqual(historical['labelStatus'], 'verified')
        self.assertEqual(self.call(1, action='resolve', event=event), historical)
        (self.home / 'disagree').touch()
        for fault in ('disagree', 'unavailable'):
            with self.subTest(fault=fault):
                if fault == 'unavailable':
                    (self.home / 'bin/pantheon-plan').unlink()
                current = self.call(1, action='resolve', event=event)
                self.assertEqual(current, dict(historical, status='unknown', labelStatus='unknown',
                                               lookup={'eventId': 'one'}))
                partial = self.call(1, action='resolve', event=dict(event, colorId='2'))
                self.assertEqual((partial['status'], partial['time'], partial['color']),
                                 ('unknown', 'verified', 'unknown'))
                self.assertEqual(self.call(1, action='status'), historical)

    def test_mapping_disagreement_keeps_move_and_dependent_create_pending(self):
        for request, choice in [(10, WORK), (20, PERSONAL)]:
            with self.subTest(label=choice['label']):
                original = dict(id=f'event-{request}', summary=CREATE['summary'],
                                start=CREATE['start'], end=CREATE['end'])
                move = dict(action='prepare', operation='update', change='move', minutes=60)
                ready = self.call(request, **move, event=original, override=choice)
                moved = {**original, **ready['fields']}
                dependent = dict(action='prepare', item='mail', operation='create', dependsOn='one',
                                 summary='Почта', start=original['start'], end=original['end'])
                fault = self.home / 'disagree'
                fault.touch()
                pending = self.call(request, action='resolve', event=moved)
                self.assertEqual(pending['status'], 'unknown')
                self.assertEqual(pending['labelStatus'], 'unknown')
                self.assertEqual(pending['lookup'], {'eventId': original['id']})
                self.assertEqual(self.call(request, action='status'), pending)
                self.assertEqual(self.call(request, **dependent)['reason'], 'unverified_dependency')
                self.assertNotIn('fields', self.call(request + 1, photo=True, **move, event=moved))
                fault.unlink()
                checked = self.call(request, action='resolve', event=moved)
                self.assertEqual((checked['status'], checked['labelStatus'], checked['label']),
                                 ('verified', 'verified', choice['label']))
                self.assertEqual(self.call(request, action='status'), checked)
                self.assertEqual(self.call(request, **dependent)['status'], 'ready')
                self.assertEqual(self.call(request + 1, photo=True, **move, event=moved)['label'], choice['label'])

    def test_photo_exception_survives_text_move_and_legacy_check_is_unchanged(self):
        self.call(1, action='remember', project='Маяк', classification=WORK)
        once = self.call(2, photo=True, **CREATE, override=PERSONAL, owner='456', request='999')
        original = dict(once['fields'], id='personal-event')
        self.assertEqual(self.call(2, photo=True, action='resolve', event=original)['labelStatus'], 'verified')
        move = self.call(3, action='prepare', operation='update', change='shorten', minutes=30, event=original)
        fields = move['fields']
        self.assertEqual((fields['eventId'], fields['end']), ('personal-event', '2026-12-24T11:30:00+07:00'))
        self.assertEqual((fields['summary'], fields['colorId']), ('[personal] Работа над Маяком', '2'))
        self.assertEqual(self.call(3, action='resolve', event={**original, **fields})['labelStatus'], 'verified')
        self.assertEqual(self.call(4, **CREATE)['label'], 'work')
        legacy = self.call(5, action='verify_label', label='personal', event=original)
        self.assertEqual(legacy, dict(status='verified', label='personal', colorId='2', request='5'))
