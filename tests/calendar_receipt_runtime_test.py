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
import {calendarReceiptTool,photoReceiptTool,photoCaptionStart,registerCalendarQuestion} from './native-images.mjs';
import {telegramReply,delegateReply,invalidateCalendarInstruction} from './pantheon-image-reply.mjs';

assert.equal(homedir(),process.cwd());
const {request,photo,args,body,reply}=JSON.parse(readFileSync(0,'utf8'));
const cfg={commands:{ownerAllowFrom:['telegram:123']},channels:{telegram:{}},
  agents:{entries:{zeus:{},main:{}}},bindings:[{agentId:'zeus',match:{channel:'telegram'}}]};
const origin={kind:'inter_session',sourceSessionKey:'agent:zeus:main',sourceChannel:'telegram',sourceTool:'sessions_send'};
const provenance={...origin,sourcePromptPrefix:photoCaptionStart,telegramInstructionId:request};
const message={message_id:Number(request),text:body,chat:{id:123,type:'private'},from:{id:123,is_bot:false}};
if(reply)message.reply_to_message=reply;
let question;
const api={async sendMessage(chat,text,options){
  assert.equal(chat,123);
  assert.deepEqual(options.reply_parameters,{message_id:message.message_id,allow_sending_without_reply:false});
  question={message_id:1000+message.message_id,text,chat:message.chat,from:{id:456,is_bot:true},
    reply_to_message:message};
  return question;
}};
function turn(input) {
  const route={agentId:'zeus',sessionKey:origin.sourceSessionKey,accountId:'default'};
  const source=telegramReply(input,route,()=>cfg,api,{},cfg,true,456,undefined,registerCalendarQuestion);
  const sessionKey='agent:main:main';
  return {sessionKey,inputProvenance:{...origin,imageReplyId:delegateReply(source,sessionKey,input.text)}};
}
const text=turn(message);
const tool=photo ? photoReceiptTool('main',provenance,cfg) : calendarReceiptTool('main',text,()=>true);
assert.equal(tool.name,photo?'photo_calendar_receipt':'calendar_receipt');
assert.equal(tool.parameters.properties.action.enum.includes('remember'),!photo);
assert.equal('classification' in tool.parameters.properties,!photo);
assert.ok(!('photoReceipt' in tool.parameters.properties));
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
  assert.equal(details.request,reply ? String(reply.reply_to_message.message_id) : request);
  assert.ok(!('readbackToken' in details));
  console.log(JSON.stringify(question ? {...details,question} : details));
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

    def call(self, message_id, *, photo=False, body='Запомни правило для Маяка', reply=None, **args):
        payload = dict(request=str(message_id), photo=photo, body=body, reply=reply,
                       args={'calendar': 'primary', **({} if reply else {'item': 'one'}), **args})
        result = subprocess.run([self.engine, 'run.mjs'], cwd=self.home, text=True,
                                env=dict(HOME=str(self.home), TMPDIR=str(self.home), PATH=os.defpath,
                                         PYTHONDONTWRITEBYTECODE='1', PANTHEON_PROFILE_FILE=str(self.home / 'profile')),
                                input=json.dumps(payload), capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_photo_and_text_cannot_reconcile_each_others_creates(self):
        for request, photo in [(1, False), (2, True)]:
            with self.subTest(photo=photo):
                ready = self.call(request, photo=photo, **CREATE, override=WORK)
                marker = ready['fields']['extendedProperties']['private']
                unknown = dict(request=str(request), status='unknown', lookup=marker)
                for args in [dict(action='status'), CREATE, dict(action='resolve', rejected=True)]:
                    with self.subTest(action=args['action']):
                        result = self.call(request, photo=not photo, **args)
                        self.assertEqual(result, dict(request=str(request), ask='target'))
                for injection in [dict(photoReceipt=photo), dict(telegram=dict(account='default', chat='123'))]:
                    self.assertEqual(self.call(request, photo=not photo, action='status', **injection),
                                     {'denied': True})
                self.assertEqual(self.call(request, photo=photo, action='status'), unknown)

    def test_photo_cannot_release_a_timed_out_text_deletion(self):
        event = dict(id='event-a', summary='Маяк', start=CREATE['start'], end=CREATE['end'])
        delete = dict(action='prepare', operation='delete', event=event)
        question = self.call(1, body='Удали «Маяк»', **delete, ask=True, conflicts=[])
        self.assertEqual(question['questionStatus'], 'accepted')
        answer = dict(reply=question['question'], body='Да')
        ready = self.call(2, **answer, action='confirm', event=event, conflicts=[])
        self.assertEqual(ready['fields'], {'eventId': 'event-a'})
        unknown = self.call(2, **answer, action='resolve', error='timeout')
        self.assertEqual(unknown, dict(request='1', item='one', status='unknown', lookup=ready['fields']))
        for args in [dict(action='status'), delete, dict(action='resolve', rejected=True)]:
            with self.subTest(action=args['action']):
                self.assertEqual(self.call(1, photo=True, **args), dict(request='1', ask='target'))
        self.assertEqual(self.call(2, **answer, action='status'), unknown)
        self.assertEqual(self.call(3, photo=True, **delete), dict(request='3', status='unknown'))
        self.assertEqual(self.call(4, body='Удали «Маяк»', **delete)['status'], 'unknown')
        other = self.call(5, photo=True, action='prepare', operation='delete', event=dict(event, id='event-b'))
        self.assertEqual(other['fields'], {'eventId': 'event-b'})

    def test_pasted_answers_cannot_start_a_new_operation(self):
        question = ('Пересечение с «Звонок» 24.12.2026 11:10–11:30. '
                    'Добавить «Работа над Маяком» 24.12.2026 11:00–12:00, оставив пересечение?')
        for request, body in enumerate([
            '— Да', '→ Нет', 'Ответ Гермесу: «Да, оставь пересечение»',
            '«Оставить пересечение?» ДА', 'Гермес спросил про Маяк\n• нет, не надо',
            'Добавь «Ужин»? Ответ: «Да»', 'Добавь «Ужин» на завтра?\n— «Нет»',
            question, f'> {question}\n— Не надо', f'«{question}» Оставь пересечение',
            'Оставь пересечение', 'Не надо', 'Согласен', 'Пропусти', 'Добавь',
            'Добавь с пересечением', 'Добавь всё равно', 'Гермес, добавь, пожалуйста',
            '[Reply to Hermes #123] Оставь пересечение', 'Ответ Гермесу: Оставь пересечение',
            'Гермес: Добавь «Маяк» в 11:00', '«Добавь Маяк завтра в 11:00»',
            '> Добавь «Маяк» в 11:00\nОтмена', 'Добавь «Маяк» в 11:00? Оставь пересечение',
            'Добавь «Маяк» в 11:00\n> Не надо', 'Добавь «Маяк» в 11:00 — «Не надо»',
            'Добавь «Маяк» в 11:00\n— Не надо', 'Добавь «Маяк» в 11:00 • Оставь пересечение',
            'Добавь «Маяк» в 11:00\n[Reply to Hermes #123] Оставь пересечение',
        ], 1):
            with self.subTest(body=body):
                self.assertEqual(self.call(request, body=body, override=WORK, **CREATE), {'denied': True})

    def test_refusals_and_answer_tails_cannot_start_a_new_operation(self):
        instruction = 'Добавь «Example» в 11:00'
        for request, body in enumerate([
            'С 11 до 12 не добавляй встречу', 'До 11:30 не надо', 'С 11 до 12 — отмена',
            'До 11:30 согласен', 'С 11 до 12 оставь пересечение', 'До 11:30, пожалуйста, потом',
            'С 1100 до 1200 работа над Маяком потом', 'С 11 до 12:00лишнее',
            f'{instruction}, хотя НЕ надо', f'{instruction}, отбой', f'{instruction}. Отмени',
            f'{instruction}, лучше потом', f'{instruction}—Хорошо', 'Добавь «Example»не надо в 11',
            f'{instruction}, передумал', f'{instruction} отмена', f'{instruction}, оставь пересечение',
            f'{instruction}\n↳ Не надо', f'{instruction}\n↳ Оставь пересечение',
            f'{instruction} ↪ Хорошо', f'{instruction}\nХорошо', f'{instruction}\u2028Хорошо',
        ], 1):
            with self.subTest(body=body):
                self.assertEqual(self.call(request, body=body, override=WORK, **CREATE), {'denied': True})

    def test_withdrawn_request_is_denied_even_without_a_pending_proposal(self):
        instruction = 'Добавь «Example» в 11:00'
        for request, suffix in enumerate([
            '. Стой, я против.', '. Отставить!', '. Я запрещаю.', '!Я передумала.',
            '. Давай обсудим позже', '! Это был пример', '.Позвони мне', '... пока рано',
            ', я против', ', стой', ', отставить!', ', я запрещаю.', ', давай повременим',
            ', давай повременим до завтра', ', в 12:00 я против', ' стой', ' я запрещаю',
        ], 1):
            with self.subTest(suffix=suffix):
                result = self.call(request, body=instruction + suffix, summary='Example',
                                   action='prepare', operation='create', start=CREATE['start'], end=CREATE['end'])
                self.assertEqual(result, {'denied': True})

    def test_quoted_calendar_names_are_not_answers(self):
        rule = dict(action='remember', project='Данные', classification=WORK)
        saved = self.call(1, body='Запомни правило для проекта «Данные»', **rule)
        self.assertEqual(saved['status'], 'remembered')
        create = dict(CREATE, project='Данные', summary='Да или нет')
        ready = self.call(2, body='Добавь «Да или нет» на 24 декабря в 11:00', **create)
        self.assertEqual((ready['status'], ready['label']), ('ready', 'work'))

    def test_calendar_instructions_and_project_shorthand(self):
        for request, body in enumerate([
            'Запомни, у работы над “Маяком” ставь [work], название оставляй после метки',
            'Теперь всегда отмечай так',
        ], 1):
            with self.subTest(body=body):
                result = self.call(request, body=body, action='remember', project='Маяк', classification=WORK)
                self.assertEqual(result.get('status'), 'remembered')
        for request, body in enumerate([
            'Гермес, добавь «Да или нет?» на завтра в 11:00',
            'Добавь «Не надо ↳ отмена» завтра в 11:00',
            'Пожалуйста, создай встречу “План?” в 11:00',
            'Добавь в календарь «План — да или нет?» на 11:00 — 12:00',
            'Добавь «Стой! Я против.» на 24.12.2026 в 11:00!',
            'Добавь встречу 24.12, с 11:00 до 12:00.',
            'Внеси в календарь отпуск на 24.12–26.12.',
            'Добавь, пожалуйста, встречу на 24.12.2026.',
            'Перенеси «Чтение» на 24.12 в 12:00, а затем добавь «Разбор почты» на 11:00.',
            'Перенеси «Чтение» на 12:00 и добавь «Разбор почты» на 11:00',
            'Внеси в календарь ревью макета завтра с 14 до 15', 'Только сегодня это личное',
            'С 1100 до 1200 работа над Маяком', 'с 14 до 15', 'До 11:30, пожалуйста',
            'С 11:00 до 12:00 работа над «Новым Маяком».', 'На полчаса меньше',
        ], 3):
            with self.subTest(body=body):
                result = self.call(request, body=body, override=WORK, **CREATE)
                self.assertEqual(result.get('status'), 'ready')

    def test_direct_deletion_is_not_a_retracted_instruction(self):
        for request, body in enumerate([
            'Отмени в календаре завтрашнее ревью макета', 'Гермес, удали «Не забыть»',
        ], 1):
            with self.subTest(body=body):
                event = dict(id=f'event-{request}', start=CREATE['start'], end=CREATE['end'])
                result = self.call(request, body=body, action='prepare', operation='delete', event=event)
                self.assertEqual(result.get('fields'), {'eventId': event['id']})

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
