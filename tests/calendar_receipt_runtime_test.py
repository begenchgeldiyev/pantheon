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
import {existsSync,readFileSync} from 'node:fs';
import {homedir} from 'node:os';
import {calendarReceiptTool,photoReceiptTool,photoCaptionStart,registerCalendarQuestion} from './native-images.mjs';
import {telegramReply,delegateReply,invalidateCalendarInstruction} from './pantheon-image-reply.mjs';

assert.equal(homedir(),process.cwd());
const {request,photo,args,body,reply,account}=JSON.parse(readFileSync(0,'utf8'));
const cfg={commands:{ownerAllowFrom:['telegram:123']},channels:{telegram:{}},
  agents:{entries:{zeus:{},main:{}}},bindings:[{agentId:'zeus',match:{channel:'telegram',accountId:account}}]};
const origin={kind:'inter_session',sourceSessionKey:'agent:zeus:main',sourceChannel:'telegram',sourceTool:'sessions_send'};
const provenance={...origin,sourcePromptPrefix:photoCaptionStart,telegramInstructionId:request};
const message={message_id:Number(request),text:body,chat:{id:123,type:'private'},from:{id:123,is_bot:false}};
if(reply){
  const {reply_to_message,...sent}=reply;
  message.reply_to_message=sent;
}
let question;
const api={async sendMessage(chat,text,options){
  assert.equal(chat,123);
  assert.deepEqual(options.reply_parameters,{message_id:message.message_id,allow_sending_without_reply:false});
  question={message_id:1000+message.message_id,text,chat:message.chat,from:{id:456,is_bot:true},
    reply_to_message:message};
  if(existsSync('lose-question'))throw Error('response lost');
  return question;
}};
function turn(input) {
  const route={agentId:'zeus',sessionKey:origin.sourceSessionKey,accountId:account};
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
assert.ok(!('approved' in tool.parameters.properties));
assert.ok(!('scheduleHint' in tool.parameters.properties));
assert.equal(tool.parameters.properties.action.enum.includes('advance'),!photo);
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
  assert.equal(details.request,reply && !details.ask ? String(reply.reply_to_message.message_id) : request);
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

    def call(self, message_id, *, photo=False, body='Запомни правило для Маяка', reply=None,
             route_account='default', **args):
        payload = dict(request=str(message_id), photo=photo, body=body, reply=reply, account=route_account,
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

    def test_named_time_range_only_authorizes_the_matching_create(self):
        create = dict(body='с 1230до1300 обед', action='prepare', operation='create', summary='Обед',
                      start='2026-12-24T12:30:00+07:00', end='2026-12-24T13:00:00+07:00')
        for change in (dict(summary='Звонок'), dict(start=CREATE['end']), dict(end='2026-12-24T13:10:00+07:00'),
                       dict(scheduleHint=dict(title='обед', start='12:30', end='13:00'))):
            with self.subTest(change=change):
                result = self.call(1, **{**create, **change})
                self.assertNotIn('fields', result)
                self.assertNotIn('question', result)
        for request, state in [(1, 'unknown'), (2, 'verified')]:
            with self.subTest(state=state):
                ready = self.call(request, **create)
                self.assertEqual((ready['status'], ready['fields']['summary']), ('ready', 'Обед'))
                if state == 'verified':
                    event = dict(ready['fields'], id='meal')
                    resolve = dict(body=create['body'], action='resolve')
                    wrong = self.call(request, **resolve, event=dict(event, summary='обед'))
                    self.assertEqual(wrong['status'], 'unknown')
                    self.assertEqual(self.call(request, **resolve, event=event)['status'], 'verified')
                self.assertNotIn('fields', self.call(request, **create))
                self.assertNotIn('fields', self.call(request, **dict(create, item='other', summary='обед')))

    def test_title_spacing_and_category_change_cannot_duplicate_a_create(self):
        body = 'Добавь «Работа над Маяком» и добавь «Разбор почты» на 11:00'
        ready = self.call(1, body=body, **CREATE, override=WORK)
        self.assertEqual(ready['fields']['summary'], '[work] Работа над Маяком')
        alias = dict(CREATE, summary='Работа   над Маяком', override=PERSONAL)
        self.assertNotIn('fields', self.call(1, body=body, item='other', **alias))
        mail = self.call(1, body=body, item='mail', **dict(alias, summary='Разбор почты'))
        self.assertEqual((mail['fields']['summary'], mail['fields']['colorId']), ('[personal] Разбор почты', '2'))

    def test_correction_cannot_change_another_title_or_start(self):
        create = dict(action='stage', operation='create', summary='Обед', events=[],
                      start='2026-12-24T12:30:00+07:00', end='2026-12-24T13:00:00+07:00')
        lunch = self.call(1, body='с 1230до1300 обед', **create)
        change = dict(create, body='нет, обед до 1310', end='2026-12-24T13:10:00+07:00',
                      replaces=dict(request='1', item='one'), revision=lunch['revision'])
        for altered in (dict(summary='Звонок'), dict(start=CREATE['end']),
                        dict(body='нет, звонок до 1310', summary='Звонок')):
            with self.subTest(altered=altered):
                result = self.call(2, **{**change, **altered})
                self.assertNotIn('fields', result)
                self.assertNotIn(result.get('status'), ('staged', 'confirm', 'ready'))
        self.assertEqual(self.call(2, **change)['status'], 'staged')

    def assert_renamed_create_blocked(self, request, create, book, action):
        args = dict(create, calendar=action, item='other')
        if action == 'prepare':
            self.assertNotIn('fields', self.call(request, **args, action='prepare'))
            return
        staged = self.call(request, **args, action='stage', events=[book])
        ref = dict(request=str(request), item='other')
        result = self.call(request, calendar=action, body=create['body'], action='advance',
                           item='other', related=ref, revision=staged.get('revision', 1), events=[book])
        if 'question' in result:
            result = self.call(request + 100, calendar=action, body='Да', reply=result['question'],
                               action='advance', events=[book])
        self.assertNotIn('fields', result)
        self.assertNotIn(staged.get('status'), ('staged', 'confirm', 'ready'))

    def test_lunch_staged_first_stays_blocked_after_rejected_shortening(self):
        book = dict(id='reading', summary='Чтение', start=CREATE['end'], end='2026-12-24T13:00:00+07:00')
        lunch = dict(body='с 1230до1300 обед', operation='create', summary='Обед',
                     start='2026-12-24T12:30:00+07:00', end=book['end'])
        for action in ('prepare', 'stage'):
            with self.subTest(action=action):
                first = self.call(52, calendar=action, **lunch, action='stage', item='step52', events=[book])
                cut = dict(calendar=action, body='Чтение до 1230', item='step51')
                pair = self.call(51, **cut, action='stage', operation='update', event=book, events=[book],
                                 start=book['start'], end=lunch['start'], revision=first['revision'],
                                 related=dict(request='52', item='step52'))
                reading = dict(request='51', item='step51')
                write = self.call(51, **cut, action='advance', related=reading,
                                  revision=pair['revision'], events=[book])
                self.assertEqual((write['status'], write['write']), ('ready', reading))
                failed = self.call(51, **cut, action='settle', related=reading, rejected=True)
                self.assertEqual(failed['status'], 'failed')
                self.assert_renamed_create_blocked(52, dict(lunch, summary='обед'), book, action)

    def test_refused_link_and_its_correction_cannot_be_renamed_into_creates(self):
        half = '2026-12-24T12:30:00+07:00'
        book = dict(id='reading', summary='Чтение', start=CREATE['end'], end='2026-12-24T13:00:00+07:00')
        cut = dict(body='Чтение до 1230', item='step51')
        lunch = dict(body='с 1230до1300 обед', operation='create', summary='Обед', start=half, end=book['end'])
        # Use separate calendars so a bypass on one path cannot mask the other.
        for action in ('prepare', 'stage'):
            with self.subTest(action=action):
                ready = self.call(51, calendar=action, **cut, action='prepare', operation='update',
                                  event=book, start=book['start'], end=half)
                self.assertEqual(ready['status'], 'ready')
                failed = self.call(51, calendar=action, **cut, action='resolve', rejected=True)
                self.assertEqual(failed['status'], 'failed')
                refused = self.call(52, calendar=action, **lunch, action='stage', item='step52', events=[book],
                                    related=dict(request='51', item='step51'), revision=0)
                self.assertEqual(refused['status'], 'failed')
                # Use an explicit command so the shorthand guard cannot mask a lost dependency.
                extend = dict(lunch, body='Продли «Обед» до 13:10', end='2026-12-24T13:10:00+07:00')
                chained = self.call(53, calendar=action, **extend, action='stage', item='step53', events=[book],
                                    replaces=dict(request='52', item='step52'), revision=0)
                self.assertNotIn('fields', chained)
                visit = dict(lunch, body='с 1230до1300 приём', summary='Приём')
                refused = self.call(54, calendar=action, **visit, action='stage', item='visit', events=[book],
                                    related=dict(request='51', item='step51'), revision=0)
                self.assertEqual(refused['status'], 'failed')
                self.assertNotIn('fields', self.call(54, calendar=action, action='prepare', item='lowercase',
                                                     **dict(visit, summary='приём')))
                for request, create in [(52, lunch), (53, extend), (54, dict(visit, summary='прие\u0308м'))]:
                    with self.subTest(request=request):
                        self.assert_renamed_create_blocked(request, create, book, action)

    def test_skipped_create_keeps_its_item_without_blocking_an_independent_create(self):
        body = 'Перенеси «Чтение» на 13:00 и добавь «Обед» на 12:00 и добавь «Ужин» на 18:00'
        book = dict(id='reading', summary='Чтение', start=CREATE['end'], end='2026-12-24T13:00:00+07:00')
        move = self.call(61, body=body, action='prepare', item='move', operation='update',
                         event=book, change='move', minutes=60)
        self.assertEqual(move['status'], 'ready')
        lunch = dict(body=body, operation='create', summary='Обед', start=book['start'], end=book['end'])
        dependent = dict(lunch, action='prepare', item='lunch', dependsOn='move')
        self.assertEqual(self.call(61, **dependent)['status'], 'skipped')
        self.assertNotIn('fields', self.call(61, **lunch, action='prepare', item='renamed'))
        staged = self.call(61, **lunch, action='stage', item='another', events=[book])
        self.assertNotIn(staged.get('status'), ('staged', 'confirm', 'ready'))
        dinner = self.call(61, body=body, operation='create', summary='Ужин', action='prepare', item='dinner',
                           start='2026-12-24T18:00:00+07:00', end='2026-12-24T19:00:00+07:00')
        self.assertEqual(dinner['status'], 'ready')
        verified = self.call(61, body=body, action='resolve', item='move', event={**book, **move['fields']})
        self.assertEqual(verified['status'], 'verified')
        self.assertEqual(self.call(61, **dependent)['status'], 'ready')
        self.assertNotIn('fields', self.call(61, **dependent))

    def test_immediate_lunch_waits_for_shortening_but_adjacent_create_does_not(self):
        book = dict(id='book', summary='Чтение', start=CREATE['end'], end='2026-12-24T13:00:00+07:00')
        cut = dict(body='Чтение до 1230', item='cut')
        half = '2026-12-24T12:30:00+07:00'
        ready = self.call(51, **cut, action='prepare', operation='update', event=book, start=book['start'], end=half)
        pending = self.call(51, **cut, action='resolve', error='timeout')
        self.assertEqual((pending['status'], pending['lookup']), ('unknown', {'eventId': book['id']}))
        lunch = dict(body='с 1230до1300 обед', item='meal', action='prepare', operation='create', summary='Обед',
                     start=half, end=book['end'])
        self.assertNotIn('fields', self.call(52, **lunch))
        adjacent = self.call(53, body='с 1300до1400 звонок', action='prepare', operation='create', summary='Звонок',
                             start=book['end'], end='2026-12-24T14:00:00+07:00')
        self.assertEqual(adjacent['status'], 'ready')
        self.assertEqual(self.call(51, **cut, action='status'), pending)
        verified = self.call(51, **cut, action='resolve', event={**book, **ready['fields']})
        self.assertEqual(verified['status'], 'verified')
        self.assertEqual(self.call(52, **lunch)['status'], 'ready')
        self.assertNotIn('fields', self.call(52, **lunch))

    def test_immediate_extension_checks_both_ends_of_an_unresolved_move(self):
        meal = dict(id='meal', summary='Обед', start='2026-12-24T12:30:00+07:00', end='2026-12-24T13:00:00+07:00')
        near = dict(start='2026-12-24T13:05:00+07:00', end='2026-12-24T13:25:00+07:00')
        far = dict(start='2026-12-24T15:00:00+07:00', end='2026-12-24T15:20:00+07:00')
        for index, case in enumerate(('incoming', 'outgoing', 'staged', 'boundary', 'rejected')):
            with self.subTest(case=case):
                request = 51 + 2 * index
                call = dict(id='call', summary='Звонок', **(near if case == 'outgoing' else far))
                destination = far if case == 'outgoing' else near
                if case == 'boundary':
                    destination = dict(near, start='2026-12-24T13:10:00+07:00')
                phone = dict(calendar=case, body=f"Перенеси «Звонок» на {destination['start'][11:16]}", item='phone')
                move = dict(phone, operation='update', event=call, **destination)
                if case == 'staged':
                    plan = self.call(request, **move, action='stage', events=[call, meal])
                    ref = dict(request=str(request), item='phone')
                    issued = self.call(request, **phone, action='advance', related=ref,
                                       revision=plan['revision'], events=[call, meal])
                    resolve = dict(phone, action='settle', related=ref)
                else:
                    issued = self.call(request, **move, action='prepare')
                    resolve = dict(phone, action='resolve')
                self.assertEqual(issued['status'], 'ready')
                evidence = dict(rejected=True) if case == 'rejected' else dict(error='timeout')
                pending = self.call(request, **resolve, **evidence)
                self.assertEqual(pending['status'], 'failed' if case == 'rejected' else 'unknown')
                extend = dict(calendar=case, body='обед до 1310', item='extend', action='prepare', operation='update',
                              event=meal, start=meal['start'], end='2026-12-24T13:10:00+07:00')
                result = self.call(request + 1, **extend)
                self.assertEqual('fields' in result, case in ('boundary', 'rejected'))
                self.assertNotIn('fields', self.call(request + 1, **extend))
                if case == 'outgoing':
                    checked = self.call(request, **resolve, event={**call, **issued['fields']})
                    self.assertEqual(checked['status'], 'verified')
                    self.assertEqual(self.call(request + 1, **extend)['fields']['eventId'], meal['id'])

    def test_dependent_reply_checks_an_unlisted_pending_move_into_lunch(self):
        body = 'Перенеси «Чтение» на 13:00 и добавь «Обед» в 12:00'
        book = dict(id='book', summary='Чтение', start=CREATE['end'], end='2026-12-24T13:00:00+07:00')
        move = self.call(51, body=body, item='move', action='prepare', operation='update', event=book,
                         change='move', minutes=60)
        verified = self.call(51, body=body, item='move', action='resolve', event={**book, **move['fields']})
        self.assertEqual(verified['status'], 'verified')
        proposal = self.call(51, body=body, item='meal', action='prepare', operation='create', summary='Обед',
                             start=book['start'], end=book['end'], dependsOn='move', ask=True, conflicts=[])
        self.assertEqual(proposal['questionStatus'], 'accepted')
        call = dict(id='call', summary='Звонок', start='2026-12-24T15:00:00+07:00', end='2026-12-24T15:20:00+07:00')
        phone = dict(body='Перенеси «Звонок» на 12:40', item='phone')
        earlier = self.call(54, **phone, action='prepare', operation='update', event=call,
                            start='2026-12-24T12:40:00+07:00', end=book['end'])
        pending = self.call(54, **phone, action='resolve', error='timeout')
        self.assertEqual((pending['status'], pending['lookup']), ('unknown', {'eventId': call['id']}))
        answer = dict(body='Да', reply=proposal['question'], action='confirm', conflicts=[])
        self.assertNotIn('fields', self.call(55, **answer))
        checked = self.call(54, **phone, action='resolve', event={**call, **earlier['fields']})
        self.assertEqual(checked['status'], 'verified')
        self.assertNotIn('fields', self.call(55, **answer))
        self.assertEqual(self.call(51, body=body, item='move', action='status'), verified)

    def test_restaging_a_dependent_lunch_rechecks_the_freed_slot(self):
        body = 'Перенеси «Чтение» на 14:00 и добавь «Обед» в 12:00'
        book = dict(id='book', summary='Чтение', start=CREATE['end'], end='2026-12-24T13:00:00+07:00')
        call = dict(id='call', summary='Звонок', start='2026-12-24T12:45:00+07:00', end=book['end'])
        for index, case in enumerate(('new-call', 'restored', 'unchanged')):
            with self.subTest(case=case):
                request = 111 + 2 * index
                source = dict(body=body, calendar=case, item='move')
                move = self.call(request, **source, action='prepare', operation='update', event=book,
                                 change='move', minutes=120)
                moved = {**book, **move['fields']}
                checked = self.call(request, **source, action='resolve', event=moved)
                self.assertEqual(checked['status'], 'verified')
                meal = dict(source, item='meal', operation='create', summary='Обед',
                            start=book['start'], end=book['end'])
                asked = self.call(request, **meal, action='prepare', dependsOn='move', ask=True, conflicts=[])
                self.assertEqual(asked['questionStatus'], 'accepted')
                events = [book] if case == 'restored' else [moved]
                if case == 'new-call':
                    events.append(call)
                self.assertNotIn('fields', self.call(request, **meal, action='stage', events=events))
                answer = dict(calendar=case, body='Да', reply=asked['question'], action='confirm', conflicts=[])
                result = self.call(request + 1, **answer)
                self.assertEqual('fields' in result, case == 'unchanged')
                self.assertNotIn('fields', self.call(request + 1, **answer))
                self.assertEqual(self.call(request, **source, action='status'), checked)

    def test_lunch_update_checks_an_incoming_move_even_with_no_listed_conflicts(self):
        meal = dict(id='meal', summary='Обед', start='2026-12-24T12:30:00+07:00', end='2026-12-24T13:00:00+07:00')
        call = dict(id='call', summary='Звонок', start='2026-12-24T15:00:00+07:00', end='2026-12-24T15:25:00+07:00')
        for index, case in enumerate(('timeout', 'direct', 'touching', 'rejected')):
            with self.subTest(case=case):
                request = 51 + 3 * index
                source = dict(calendar=case, body='обед до 1310', item='extend')
                update = dict(source, operation='update', event=meal, start=meal['start'],
                              end='2026-12-24T13:10:00+07:00')
                if case == 'direct':
                    plan = self.call(request, **update, action='stage', events=[meal])
                    answer = dict(source, action='advance', related=dict(request=str(request), item='extend'),
                                  revision=plan['revision'], events=[meal])
                else:
                    asked = self.call(request, **update, action='prepare', ask=True, conflicts=[])
                    self.assertEqual(asked['questionStatus'], 'accepted')
                    answer = dict(calendar=case, body='Да', reply=asked['question'], action='confirm',
                                  event=meal, conflicts=[])
                start = '13:10' if case == 'touching' else '13:05'
                phone = dict(calendar=case, body=f'Перенеси «Звонок» на {start}', item='phone')
                move = self.call(request + 1, **phone, action='prepare', operation='update', event=call,
                                 start=f'2026-12-24T{start}:00+07:00', end='2026-12-24T13:30:00+07:00')
                self.assertEqual(move['status'], 'ready')
                evidence = dict(rejected=True) if case == 'rejected' else dict(error='timeout')
                pending = self.call(request + 1, **phone, action='resolve', **evidence)
                self.assertEqual(pending['status'], 'failed' if case == 'rejected' else 'unknown')
                if case != 'rejected':
                    self.assertEqual(pending['lookup'], {'eventId': call['id']})
                turn = request if case == 'direct' else request + 2
                result = self.call(turn, **answer)
                self.assertEqual('fields' in result, case in ('touching', 'rejected'))
                self.assertNotIn('fields', self.call(turn, **answer))
                self.assertEqual(self.call(request + 1, **phone, action='status'), pending)
                if case == 'timeout':
                    self.assertEqual(self.call(request + 1, **phone, action='resolve', rejected=True)['status'], 'failed')
                    self.assertEqual(self.call(turn, **answer)['fields']['eventId'], meal['id'])
                    self.assertNotIn('fields', self.call(turn, **answer))

    def test_dependent_reply_cannot_reuse_a_slot_after_a_separate_return_move(self):
        body = 'Перенеси «Чтение» на 16:00 и добавь «Обед» в 15:00'
        for request, state in [(1, 'unknown'), (4, 'verified')]:
            with self.subTest(state=state):
                book = dict(id=f'book-{request}', summary='Чтение', start='2026-12-24T15:00:00+07:00',
                            end='2026-12-24T16:00:00+07:00')
                source = dict(body=body, calendar=state)
                move = self.call(request, **source, item='move', action='prepare', operation='update',
                                 event=book, change='move', minutes=60)
                moved = {**book, **move['fields']}
                verified = self.call(request, **source, item='move', action='resolve', event=moved)
                self.assertEqual(verified['status'], 'verified')
                proposal = self.call(request, **source, item='meal', action='prepare', operation='create',
                                     summary='Обед', start=book['start'], end=book['end'], dependsOn='move',
                                     ask=True, conflicts=[])
                self.assertEqual(proposal['questionStatus'], 'accepted')
                undo = dict(calendar=state, body='Перенеси «Чтение» на 15:00', item='undo')
                back = self.call(request + 1, **undo, action='stage', operation='update', event=moved,
                                 change='move', minutes=-60, events=[moved])
                ref = dict(request=str(request + 1), item='undo')
                write = self.call(request + 1, **undo, action='advance', related=ref,
                                  revision=back['revision'], events=[moved])
                self.assertEqual(write['write'], ref)
                if state == 'verified':
                    settled = self.call(request + 1, **undo, action='settle', related=ref, event=book)
                    self.assertEqual(settled['status'], 'verified')
                replay = self.call(request + 2, calendar=state, body='Да', reply=proposal['question'],
                                   action='confirm', conflicts=[])
                self.assertEqual(replay['status'], 'skipped')
                self.assertNotIn('fields', replay)
                self.assertEqual(self.call(request, **source, item='move', action='status'), verified)

    def test_linked_lunch_checks_later_verified_reading_even_with_a_delayed_snapshot(self):
        book = dict(id='book', summary='Чтение', etag='R1', start=CREATE['end'], end='2026-12-24T13:00:00+07:00')
        half = '2026-12-24T12:30:00+07:00'
        for request, case in [(1, 'direct'), (5, 'reply'), (9, 'rejected')]:
            with self.subTest(case=case):
                reading = dict(request=str(request), item='cut')
                lunch = dict(request=str(request + 1), item='lunch')
                cut = self.call(request, calendar=case, body='Чтение до 1230', action='stage', item='cut',
                                operation='update', event=book, events=[book], start=book['start'], end=half)
                source = dict(message_id=request + 1, calendar=case, body='с 1230до1300 обед', item='lunch')
                pair = self.call(**source, action='stage', operation='create', summary='Обед', start=half,
                                 end=book['end'], events=[book], related=reading, revision=cut['revision'],
                                 ask=case != 'direct')
                first = self.call(**source, action='advance', related=lunch, revision=pair['revision'], events=[book])
                if case != 'direct':
                    source = dict(message_id=request + 2, calendar=case, body='Да', reply=first['question'])
                    first = self.call(**source, action='advance', events=[book])
                self.assertEqual(first['write'], reading)
                short = {**book, **first['fields'], 'etag': 'R2'}
                settled = self.call(**source, action='settle', related=reading, event=short)
                self.assertIn('Проверено — Чтение 12:00–12:30', settled['summary'])
                undo = dict(message_id=request + 3, calendar=case, body='Продли «Чтение» до 13:00', item='undo')
                back = self.call(**undo, action='stage', operation='update', event=short, events=[short],
                                 start=book['start'], end=book['end'])
                ref = dict(request=str(request + 3), item='undo')
                write = self.call(**undo, action='advance', related=ref, revision=back['revision'], events=[short])
                self.assertEqual(write['write'], ref)
                rejected = case == 'rejected'
                evidence = dict(rejected=True) if rejected else dict(event=dict(book, etag='R3'))
                result = self.call(**undo, action='settle', related=ref, **evidence)
                self.assertEqual(result['status'], 'failed' if rejected else 'verified')
                if case == 'direct':
                    source.update(related=lunch, revision=settled['revision'])
                delayed = self.call(**source, action='advance', events=[short])
                if rejected:
                    self.assertEqual((delayed['status'], delayed['write']), ('ready', lunch))
                else:
                    self.assertEqual(delayed['status'], 'stale')
                    self.assertNotIn('fields', delayed)
                self.assertNotIn('fields', self.call(**source, action='advance', events=[short]))

    def test_repeated_prepare_rechecks_bound_evidence_without_resending_the_question(self):
        meal = dict(id='meal', summary='Обед', etag='M1', start='2026-12-24T12:30:00+07:00',
                    end='2026-12-24T13:00:00+07:00')
        call = dict(id='call', summary='Звонок', etag='C1', start=meal['end'], end='2026-12-24T14:00:00+07:00')
        cases = [('update', dict(event=dict(meal, etag='M2'))), ('update', dict(event=dict(meal, status='cancelled'))),
                 ('create', dict(conflicts=[dict(call, etag='C2')])), ('create', dict(conflicts=[])),
                 ('update', {}), ('create', {})]
        for index, (operation, change) in enumerate(cases):
            with self.subTest(operation=operation, change=change):
                request = 56 + 2 * index
                calendar = f'proposal-{index}'
                plan = dict(calendar=calendar, action='prepare', operation=operation, item='meal', ask=True,
                            start=meal['start'], end='2026-12-24T13:10:00+07:00')
                original = dict(conflicts=[call])
                if operation == 'update':
                    plan.update(body='обед до 1310')
                    original.update(event=meal)
                else:
                    plan.update(body='с 1230до1310 обед', summary='Обед')
                asked = self.call(request, **plan, **original)
                self.assertEqual(asked['questionStatus'], 'accepted')
                repeated = self.call(request, **plan, **dict(original, **change))
                self.assertNotIn('question', repeated)
                self.assertNotIn('fields', repeated)
                answer = dict(calendar=calendar, body='Да', reply=asked['question'], action='confirm', **original)
                result = self.call(request + 1, **answer)
                self.assertEqual('fields' in result, not change)
                self.assertNotIn('fields', self.call(request + 1, **answer))

    def test_restaging_shorthand_rechecks_evidence_for_single_questions(self):
        half = '2026-12-24T12:30:00+07:00'
        book = dict(id='book', summary='Чтение', etag='R1', start=CREATE['end'], end='2026-12-24T13:00:00+07:00')
        call = dict(id='call', summary='Звонок', etag='C1', start='2026-12-24T12:40:00+07:00', end=book['end'])
        cut = dict(calendar='cut', body='Чтение до 1230', operation='update', start=book['start'], end=half)
        meal = dict(calendar='meal', body='с 1230до1300 обед', operation='create', summary='Обед',
                    start=half, end=book['end'])
        for request, plan, original, changed in [(1, cut, dict(event=book, conflicts=[]), dict(book, etag='R2')),
                                                 (3, meal, dict(conflicts=[call]), dict(call, etag='C2'))]:
            with self.subTest(body=plan['body']):
                asked = self.call(request, **plan, action='prepare', ask=True, **original)
                self.assertEqual(asked['questionStatus'], 'accepted')
                stage = dict(plan, event=changed) if 'event' in original else plan
                repeated = self.call(request, **stage, action='stage', events=[changed])
                self.assertNotIn('fields', repeated)
                reply = self.call(request + 1, calendar=plan['calendar'], body='Да', reply=asked['question'],
                                  action='confirm', **original)
                self.assertNotIn('fields', reply)

    def test_target_only_drift_revokes_a_bound_update_before_replay_or_clarification(self):
        book = dict(id='book', summary='Чтение', etag='R1', start=CREATE['end'], end='2026-12-24T13:00:00+07:00')
        cases = [('repeat', dict(etag='R2')), ('repeat', dict(status='cancelled')),
                 ('repeat', dict(extendedProperties={'private': {'pantheonRequest': 'other'}})),
                 ('replace', dict(summary='Другое')), ('replace', dict(etag='R2')), ('obsolete', dict(etag='R2'))]
        for index, (action, change) in enumerate(cases):
            with self.subTest(action=action, change=change):
                request = 51 + 3 * index
                calendar = f'cut-{index}'
                source = dict(body='Сократи «Чтение» до 12:30', item='cut', calendar=calendar)
                stage = dict(source, action='stage', operation='update', start=book['start'],
                             end='2026-12-24T12:30:00+07:00', events=[book], ask=True)
                plan = self.call(request, **stage, event=book)
                ref = dict(request=str(request), item='cut')
                asked = self.call(request, **source, action='advance', related=ref, revision=plan['revision'],
                                  events=[book])
                self.assertEqual(asked['questionStatus'], 'accepted')
                if action != 'repeat':
                    stage.update(body='Сократи «Чтение» до 12:20', item='revise', replaces=ref, ambiguous=True,
                                 end='2026-12-24T12:20:00+07:00',
                                 revision=0 if action == 'obsolete' else plan['revision'])
                observed = self.call(request if action == 'repeat' else request + 1, **stage,
                                     event=dict(book, **change))
                self.assertNotIn('fields', observed)
                answer = dict(calendar=calendar, body='Да', reply=asked['question'], action='advance', events=[book])
                result = self.call(request + 2, **answer)
                if action == 'obsolete':
                    self.assertEqual((result['status'], result['write']), ('ready', ref))
                else:
                    self.assertNotIn('fields', result)
                self.assertNotIn('fields', self.call(request + 2, **answer))

    def test_failed_link_invalidates_the_original_single_question(self):
        for index, change in enumerate([dict(etag='v2'), dict(status='cancelled'), dict(summary='Другое')]):
            with self.subTest(change=change):
                request = 1 + 3 * index
                book = dict(id=f'book-{index}', summary='Чтение', etag='v1', start=CREATE['end'],
                            end='2026-12-24T13:00:00+07:00')
                half = '2026-12-24T12:30:00+07:00'
                proposal = self.call(request, body='Сократи «Чтение» до 12:30', item='cut', action='prepare',
                                     operation='update', event=book, start=book['start'], end=half,
                                     ask=True, conflicts=[])
                self.assertEqual(proposal['questionStatus'], 'accepted')
                stale = self.call(request + 1, body='с 1230до1300 обед', item='lunch', action='stage',
                                  operation='create', summary='Обед', start=half, end=book['end'],
                                  related=dict(request=str(request), item='cut'), revision=0, events=[dict(book, **change)])
                self.assertEqual(stale['status'], 'stale')
                replay = self.call(request + 2, body='Да', reply=proposal['question'], action='confirm',
                                   event=book, conflicts=[])
                self.assertNotEqual(replay.get('status'), 'ready')
                self.assertNotIn('fields', replay)

    def test_failed_link_rechecks_conflicts_before_category_clarification(self):
        book = dict(id='book', summary='Чтение', etag='v1', start=CREATE['end'], end='2026-12-24T13:00:00+07:00')
        half = '2026-12-24T12:30:00+07:00'
        call = dict(id='call', summary='Звонок', etag='v1', start='2026-12-24T12:15:00+07:00',
                    end='2026-12-24T12:20:00+07:00')
        later = dict(call, id='later', start=book['end'], end='2026-12-24T14:00:00+07:00')
        cases = [('new', [], [call]), ('gone', [call], []), ('changed', [call], [dict(call, etag='v2')]),
                 ('unrelated', [call], [call, later])]
        for index, (case, before, now) in enumerate(cases):
            with self.subTest(case=case):
                request = 1 + 3 * index
                proposal = self.call(request, calendar=case, body='Сократи «Чтение» до 12:30', item='cut',
                                     action='prepare', operation='update', event=book, start=book['start'],
                                     end=half, ask=True, conflicts=before)
                self.assertEqual(proposal['questionStatus'], 'accepted')
                failed = self.call(request + 1, calendar=case, body='с 1230до1300 обед', item='lunch', action='stage',
                                   operation='create', summary='Обед', start=half, end=book['end'], ambiguous=True,
                                   related=dict(request=str(request), item='cut'), revision=0, events=[book, *now])
                self.assertNotIn('fields', failed)
                answer = dict(calendar=case, body='Да', reply=proposal['question'], action='confirm',
                              event=book, conflicts=before)
                replay = self.call(request + 2, **answer)
                if case == 'unrelated':
                    self.assertEqual(failed.get('ask'), 'category')
                    self.assertEqual(replay['status'], 'ready')
                else:
                    self.assertNotEqual(replay.get('status'), 'ready')
                    self.assertNotIn('fields', replay)
                self.assertNotIn('fields', self.call(request + 2, **answer))

    def test_rejected_cross_date_correction_keeps_the_verified_date(self):
        book = dict(id='book', summary='Чтение', start='2026-12-19T12:00:00+07:00', end='2026-12-19T13:00:00+07:00')
        cut = self.call(1, body='Чтение до 1230', action='prepare', operation='update',
                        event=book, start=book['start'], end='2026-12-19T12:30:00+07:00')
        short = {**book, **cut['fields']}
        self.assertEqual(self.call(1, body='Чтение до 1230', action='resolve', event=short)['status'], 'verified')
        body = 'Перенеси «Чтение» на 20 декабря с 15:00 до 16:00'
        plan = self.call(2, body=body, action='stage', operation='update', event=short, events=[short],
                         replaces=dict(request='1', item='one'), revision=0,
                         start='2026-12-20T15:00:00+07:00', end='2026-12-20T16:00:00+07:00')
        write = self.call(2, body=body, action='advance', related=dict(request='2', item='one'),
                          revision=plan['revision'], events=[short])
        failed = self.call(2, body=body, action='settle', related=write['write'], rejected=True)
        self.assertIn('Проверено — Чтение 19.12.2026 12:00–12:30', failed['summary'])
        self.assertIn('Отклонено — Чтение 20.12.2026 15:00–16:00', failed['summary'])

    def test_unrelated_turn_cannot_settle_an_unknown_reading_update(self):
        group = self.stage_conflicting_correction()
        sources = [(72, 'random', 'нет, обед до 1310'), (73, 'other', 'Добавь «Ужин» на 18:00'),
                   (3, group['item'], group['body'])]
        for index, (request, item, body) in enumerate(sources):
            for reject in (True, False):
                with self.subTest(request=request, reject=reject):
                    source = 51 + 2 * index + int(not reject)
                    original = dict(body='Чтение до 1230', item=f'step{source}')
                    book = dict(id=f'book-{source}', summary='Чтение', start='2026-12-25T12:00:00+07:00',
                                end='2026-12-25T13:00:00+07:00')
                    ready = self.call(source, **original, action='prepare', operation='update', event=book,
                                      start=book['start'], end='2026-12-25T12:30:00+07:00')
                    moved = {**book, **ready['fields']}
                    evidence = dict(rejected=True) if reject else dict(event=moved)
                    ref = dict(request=str(source), item=original['item'])
                    self.call(request, body=body, item=item, action='settle', related=ref, **evidence)
                    status = self.call(source, **original, action='status')
                    self.assertEqual((status['status'], status.get('lookup')), ('unknown', {'eventId': book['id']}))
                    retry = self.call(source + 100, **original, action='prepare', operation='update', event=book,
                                      start=book['start'], end=moved['end'])
                    self.assertNotIn('fields', retry)
                    checked = self.call(source, **original, action='resolve', event=moved)
                    self.assertEqual(checked['status'], 'verified')

    def stage_conflicting_correction(self, *, first=1, calendar='primary', promoted=False, shared_call=False):
        noon = CREATE['end']
        half, one, ten = [f'2026-12-24T{time}:00+07:00' for time in ('12:30', '13:00', '13:10')]
        book = dict(id='book', summary='Чтение', start=noon, end=one, etag='book-v1')
        meeting = dict(id='call', summary='Звонок', start=one, end='2026-12-24T14:00:00+07:00', etag='v1')
        pair_conflicts, final_conflicts = [], [dict(start=one, end=ten)]
        if shared_call:
            meeting.update(start='2026-12-24T12:15:00+07:00', end='2026-12-24T13:05:00+07:00')
            reading_conflict = dict(start=meeting['start'], end=half)
            pair_conflicts = [reading_conflict, dict(start=half, end=one)]
            final_conflicts = [reading_conflict, dict(start=half, end=meeting['end'])]
        events = [book, meeting]
        reading = dict(request=str(first), item='cut')
        update = dict(calendar=calendar, body='Чтение до 1230', item='cut', operation='update',
                      event=book, start=noon, end=half)
        lunch = dict(calendar=calendar, body='с 1230до1300 обед', item='lunch', related=reading)
        if promoted:
            proposal = self.call(first, **update, action='prepare', ask=True, conflicts=[])
            self.assertEqual(proposal['questionStatus'], 'accepted')
            self.assertNotIn('fields', proposal)
            cut = self.call(first + 1, **lunch, action='inspect')
        else:
            cut = self.call(first, **update, action='stage', events=events)
        pair = self.call(first + 1, **lunch, action='stage', operation='create', summary='Обед',
                         start=half, end=one, events=events, revision=cut['revision'])
        self.assertEqual(pair['conflicts'], pair_conflicts)
        body = 'нет, обед до 1310'
        plan = self.call(first + 2, calendar=calendar, body=body, action='stage', item='extend',
                         operation='create', summary='Обед', start=half, end=ten, events=events,
                         replaces=dict(request=str(first + 1), item='lunch'), revision=pair['revision'])
        self.assertEqual(plan['conflicts'], final_conflicts)
        for result in (cut, pair, plan):
            self.assertNotIn('fields', result)
            self.assertNotIn('question', result)
        return dict(calendar=calendar, body=body, action='advance', item='extend',
                    related=dict(request=str(first + 2), item='extend'), revision=plan['revision'], events=events)

    def test_one_group_question_claim_and_stale_reply_across_restarts(self):
        finalize = self.stage_conflicting_correction()
        self.assertEqual(self.call(3, **finalize, approved=True), {'denied': True})
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.call(3, **finalize), range(2)))
        for result in results:
            self.assertNotIn('fields', result)
        asked, = [result for result in results if 'question' in result]
        self.assertEqual((asked['status'], asked['questionStatus']), ('confirm', 'accepted'))
        question = asked['question']
        self.assertEqual(question['reply_to_message']['text'], finalize['body'])
        answer = dict(body='Да', reply=question)
        selected = self.call(4, **answer, action='context')
        self.assertEqual((selected['item'], selected['revision']), ('extend', finalize['revision']))
        self.assertNotIn('fields', selected)
        book, meeting = finalize['events']
        for events in ([book, dict(meeting, etag='v2')], [book, meeting]):
            stale = self.call(4, **answer, action='advance', events=events)
            self.assertNotEqual(stale.get('status'), 'ready')
            self.assertNotIn('fields', stale)
            self.assertNotIn('question', stale)

    def assert_lunch_permission(self, request, question, events, *, calendar, allowed, item='meal'):
        answer = dict(calendar=calendar, body='Да', reply=question, action='advance', events=events)
        result = self.call(request + 1, **answer)
        self.assertNotIn('denied', result)
        if allowed:
            self.assertEqual((result['status'], result['write']), ('ready', dict(request=str(request), item=item)))
            self.assertIn('fields', result)
        else:
            self.assertNotEqual(result.get('status'), 'ready')
            self.assertNotIn('fields', result)
            self.assertNotIn('question', result)
        self.assertNotIn('fields', self.call(request + 1, **answer))

    def move_call_earlier(self, request, call, *, rejected=False, calendar='primary'):
        phone = dict(calendar=calendar, body='Перенеси «Звонок» на 12:40', item='phone')
        move = self.call(request, **phone, action='prepare', operation='update', event=call,
                         start='2026-12-24T12:40:00+07:00', end=call['end'])
        self.assertEqual(move['status'], 'ready')
        evidence = dict(rejected=True) if rejected else dict(event={**call, **move['fields'], 'etag': 'c2'})
        result = self.call(request, **phone, action='resolve', **evidence)
        self.assertEqual(result['status'], 'failed' if rejected else 'verified')

    def test_direct_lunch_checks_a_call_moved_into_the_free_slot(self):
        call = dict(id='call', summary='Звонок', etag='c1', start='2026-12-24T13:00:00+07:00',
                    end='2026-12-24T14:00:00+07:00')
        lunch = dict(body='с 1230до1300 обед', item='meal')
        plan = self.call(52, **lunch, action='stage', operation='create', summary='Обед', events=[call],
                         start='2026-12-24T12:30:00+07:00', end=call['start'])
        self.assertEqual(plan['conflicts'], [])
        self.move_call_earlier(54, call)
        delayed = self.call(52, **lunch, action='advance', related=dict(request='52', item='meal'),
                            revision=plan['revision'], events=[call])
        self.assertEqual(delayed['status'], 'stale')
        self.assertNotIn('fields', delayed)

    def test_lunch_reply_rechecks_verified_and_restaged_call_changes(self):
        cases = ('verified', 'rejected', 'restaged', 'unchanged', 'related', 'cancelled', 'obsolete', 'unrelated')
        for index, case in enumerate(cases):
            with self.subTest(case=case):
                request = 52 + 4 * index
                call = dict(id=f'call-{index}', summary='Звонок', etag='c1',
                            start='2026-12-24T13:00:00+07:00', end='2026-12-24T14:00:00+07:00')
                lunch = dict(calendar=case, body='с 1230до1310 обед', item='meal')
                stage = dict(lunch, action='stage', operation='create', summary='Обед',
                             start='2026-12-24T12:30:00+07:00', end='2026-12-24T13:10:00+07:00')
                plan = self.call(request, **stage, events=[call])
                self.assertEqual(plan['conflicts'], [dict(start=call['start'], end=stage['end'])])
                asked = self.call(request, **lunch, action='advance', related=dict(request=str(request), item='meal'),
                                  revision=plan['revision'], events=[call])
                self.assertEqual(asked['questionStatus'], 'accepted')
                if case in ('verified', 'rejected'):
                    self.move_call_earlier(request + 2, call, rejected=case == 'rejected', calendar=case)
                elif case in ('restaged', 'unchanged'):
                    earlier = dict(call, start='2026-12-24T12:40:00+07:00', etag='c2')
                    repeated = self.call(request, **stage, events=[earlier if case == 'restaged' else call])
                    self.assertNotIn('fields', repeated)
                    self.assertNotIn('question', repeated)
                else:
                    # The individual read is newer than the list used to ask the question.
                    event = dict(call, start='2026-12-24T12:35:00+07:00', etag='c2')
                    if case == 'cancelled':
                        event = dict(call, status='cancelled')
                    if case == 'unrelated':
                        event = dict(call, id='other', start='2026-12-24T13:30:00+07:00')
                    observed = self.call(request + 2, calendar=case, body='Перенеси «Звонок» на 15:00', item='phone',
                                         action='stage', operation='update', event=event, events=[call],
                                         start='2026-12-24T15:00:00+07:00', end='2026-12-24T16:00:00+07:00',
                                         ambiguous=case != 'cancelled',
                                         related=dict(request=str(request), item='meal'),
                                         revision=0 if case == 'obsolete' else plan['revision'])
                    self.assertNotIn('fields', observed)
                self.assert_lunch_permission(request, asked['question'], [call], calendar=case,
                                             allowed=case in ('rejected', 'unchanged', 'obsolete', 'unrelated'))

    def test_lunch_reply_rechecks_evidence_after_reading_settles(self):
        half = '2026-12-24T12:30:00+07:00'
        for index, case in enumerate(('restored', 'changed', 'verified', 'unchanged')):
            with self.subTest(case=case):
                request = 52 + 4 * index
                book = dict(id=f'book-{index}', summary='Чтение', start=CREATE['end'], end='2026-12-24T13:00:00+07:00')
                call = dict(id=f'call-{index}', summary='Звонок', etag='c1', start=book['end'],
                            end='2026-12-24T14:00:00+07:00')
                cut = self.call(request - 1, calendar=case, body='Чтение до 1230', item='cut', action='stage',
                                operation='update', event=book, events=[book, call], start=book['start'], end=half)
                lunch = dict(calendar=case, body='с 1230до1310 обед', item='meal')
                plan = self.call(request, **lunch, action='stage', operation='create', summary='Обед', start=half,
                                 end='2026-12-24T13:10:00+07:00', events=[book, call], revision=cut['revision'],
                                 related=dict(request=str(request - 1), item='cut'))
                advance = dict(lunch, action='advance', related=dict(request=str(request), item='meal'))
                asked = self.call(request, **advance, revision=plan['revision'], events=[book, call])
                answer = dict(calendar=case, body='Да', reply=asked['question'])
                first = self.call(request + 1, **answer, action='advance', events=[book, call])
                short = {**book, **first['fields'], 'etag': 'R2'}
                settled = self.call(request + 1, **answer, action='settle', related=first['write'], event=short)
                self.assertIn('Проверено — Чтение 12:00–12:30', settled['summary'])
                if case == 'verified':
                    self.move_call_earlier(request + 2, call, calendar=case)
                else:
                    fresh = [book if case == 'restored' else short,
                             dict(call, etag='c2') if case == 'changed' else call]
                    checked = self.call(request, **advance, revision=settled['revision'], events=fresh)
                    self.assertNotIn('fields', checked)
                    self.assertNotIn('question', checked)
                self.assert_lunch_permission(request, asked['question'], [short, call], calendar=case,
                                             allowed=case == 'unchanged')

    def test_lost_group_question_cannot_be_resubmitted_or_confirmed(self):
        finalize = self.stage_conflicting_correction()
        loss = self.home / 'lose-question'
        loss.touch()
        result = self.call(3, **finalize)
        self.assertEqual((result['status'], result['questionStatus']), ('confirm', 'unknown'))
        loss.unlink()
        replay = self.call(3, **finalize)
        self.assertNotIn('question', replay)
        self.assertNotIn('fields', replay)
        answer = self.call(4, body='Да', reply=result['question'], action='advance', events=finalize['events'])
        self.assertNotIn('fields', answer)
        self.assertNotEqual(answer.get('status'), 'ready')

    def test_bound_reply_continues_only_after_group_readback(self):
        finalize = self.stage_conflicting_correction()
        question = self.call(3, **finalize)['question']
        answer = dict(body='Да, оставь пересечение', reply=question)
        book, meeting = finalize['events']
        first = self.call(4, **answer, action='advance', events=[book, meeting])
        self.assertEqual((first['item'], first['write']), ('extend', dict(request='1', item='cut')))
        moved = {**book, **first['fields'], 'etag': 'book-v2'}
        wrong = self.call(4, **answer, action='settle', related=finalize['related'], event=moved)
        self.assertEqual(wrong.get('ask'), 'target')
        self.assertNotIn('fields', self.call(4, **answer, action='advance', events=[moved, meeting]))
        settled = self.call(4, **answer, action='settle', related=first['write'], event=moved)
        self.assertEqual(settled['item'], 'extend')
        self.assertIn('12:00–12:30', settled['summary'])
        second = self.call(4, **answer, action='advance', events=[moved, meeting])
        self.assertEqual((second['item'], second['write']), ('extend', finalize['related']))
        meal = dict(second['fields'], id='meal')
        done = self.call(4, **answer, action='settle', related=second['write'], event=meal)
        self.assertEqual((done['item'], done['status']), ('extend', 'verified'))
        self.assertIn('12:30–13:10', done['summary'])
        self.assertNotIn('fields', self.call(4, **answer, action='advance', events=[moved, meeting, meal]))

    def issue_reading_before_lunch(self, first, calendar, *, promoted=False, shared_call=False):
        plan = self.stage_conflicting_correction(first=first, calendar=calendar, promoted=promoted,
                                                 shared_call=shared_call)
        question = self.call(first + 2, **plan)['question']
        reply = dict(body='Да', reply=question, calendar=calendar)
        write = self.call(first + 3, **reply, action='advance', events=plan['events'])
        self.assertEqual(write['write'], dict(request=str(first), item='cut'))
        moved = {**plan['events'][0], **write['fields'], 'etag': 'book-v2'}
        return plan, question, dict(reply, action='settle', related=write['write'], event=moved)

    def test_in_flight_reading_observations_survive_delayed_readback(self):
        cases = [('advance', 'extended'), ('stage', 'cancelled'), ('prepare', 'extended'),
                 ('advance', 'same'), ('stage', 'original'), ('prepare', 'same')]
        for index, (action, change) in enumerate(cases):
            with self.subTest(action=action, change=change):
                first = 41 + 4 * index
                calendar = f'{action}-{change}'
                plan, question, settle = self.issue_reading_before_lunch(first, calendar)
                book, call = plan['events']
                moved = settle['event']
                observed = {'extended': dict(moved, end='2026-12-24T13:24:00+07:00', etag='book-v3'),
                            'cancelled': dict(moved, status='cancelled'), 'same': moved, 'original': book}[change]
                reply = dict(body='Да', reply=question, calendar=calendar, action='advance')
                # Seeing the expected result again cannot erase a contradictory observation.
                for event, path in [(moved, 'advance'), (observed, action), (moved, 'advance')]:
                    if path == 'advance':
                        result = self.call(first + 3, **reply, events=[event, call])
                        self.assertEqual((result['status'], result['write'], result['lookup']),
                                         ('unknown', settle['related'], {'eventId': book['id']}))
                    else:
                        evidence = dict(events=[event, call]) if path == 'stage' else dict(ask=True, conflicts=[])
                        result = self.call(first, calendar=calendar, body='Чтение до 1230', item='cut',
                                           action=path, operation='update', event=event,
                                           start=moved['start'], end=moved['end'], **evidence)
                    self.assertNotIn('denied', result)
                    self.assertNotIn('fields', result)
                    self.assertNotIn('question', result)
                settled = self.call(first + 3, **settle)
                self.assertIn('Проверено — Чтение 12:00–12:30', settled['summary'])
                self.assert_lunch_permission(first + 2, question, [moved, call], calendar=calendar,
                                             allowed=change in ('same', 'original'), item='extend')

    def test_promoted_lunch_retry_compares_the_original_reading_in_its_conflicts(self):
        book = dict(id='book', summary='Чтение', start=CREATE['end'], end='2026-12-24T13:00:00+07:00', etag='v1')
        call = dict(id='call', summary='Звонок', start=book['end'], end='2026-12-24T14:00:00+07:00', etag='v1')
        events = [book, call]
        for index, calendar in enumerate(('identical', 'changed', 'external-only')):
            with self.subTest(calendar=calendar):
                first = 41 + 3 * index
                meal = dict(calendar=calendar, body='с 1230до1310 обед', item='meal', action='prepare',
                            operation='create', summary='Обед', start='2026-12-24T12:30:00+07:00',
                            end='2026-12-24T13:10:00+07:00', ask=True)
                proposal = self.call(first + 1, **meal, conflicts=events)
                self.assertEqual(proposal['questionStatus'], 'accepted')
                lunch = dict(request=str(first + 1), item='meal')
                cut = dict(calendar=calendar, body='Чтение до 1230', item='reading')
                inspected = self.call(first, **cut, action='inspect', related=lunch)
                plan = self.call(first, **cut, action='stage', operation='update', event=book, events=events,
                                 start=book['start'], end=meal['start'], related=lunch, revision=inspected['revision'])
                self.assertEqual(plan['conflicts'], [dict(start=call['start'], end=meal['end'])])
                reading = dict(request=str(first), item='reading')
                asked = self.call(first, **cut, action='advance', related=reading,
                                  revision=plan['revision'], events=events)
                conflicts = {'identical': events, 'changed': [dict(book, etag='v2'), call],
                             'external-only': [call]}[calendar]
                retry = self.call(first + 1, **meal, conflicts=conflicts)
                self.assertNotIn('denied', retry)
                self.assertNotIn('fields', retry)
                self.assertNotIn('question', retry)
                reply = dict(calendar=calendar, body='Да', reply=asked['question'])
                write = self.call(first + 2, **reply, action='advance', events=events)
                self.assertNotIn('denied', write)
                self.assertNotIn('question', write)
                if calendar == 'changed':
                    self.assertNotIn('fields', write)
                    continue
                self.assertEqual((write.get('status'), write.get('write')), ('ready', reading))
                moved = {**book, **write['fields'], 'etag': 'book-v2'}
                self.call(first + 2, **reply, action='settle', related=reading, event=moved)
                self.assert_lunch_permission(first + 1, asked['question'], [moved, call], calendar=calendar, allowed=True)

    def test_verified_reading_retry_rechecks_consent_before_lunch(self):
        cases = [('prepare', 'restored'), ('prepare', 'etag'), ('prepare', 'cancelled'),
                 ('prepare', 'same'), ('prepare', 'foreign'), ('partial', 'etag'), ('partial', 'same'),
                 ('promoted', 'etag'), ('promoted', 'same'), ('stage', 'etag'), ('stage', 'same'),
                 ('stage', 'current'), ('stage', 'old')]
        for index, (path, change) in enumerate(cases):
            with self.subTest(path=path, change=change):
                first = 1 + 4 * index
                calendar = f'{path}-{change}'
                plan, question, settle = self.issue_reading_before_lunch(first, calendar, promoted=path == 'promoted')
                book, meeting = plan['events']
                moved = settle['event']
                settled = self.call(first + 3, **settle)
                self.assertIn('Проверено — Чтение 12:00–12:30', settled['summary'])

                observed = dict(book if change == 'restored' else moved, etag='book-v3')
                if change == 'cancelled':
                    observed = dict(moved, status='cancelled')
                if change == 'same':
                    observed = moved
                reading = dict(calendar=calendar, body='Чтение до 1230', item='cut')
                retry = dict(action='prepare', operation='update', event=observed,
                             start=moved['start'], end=moved['end'])
                if path == 'stage':
                    retry.update(action='stage', events=[observed, meeting])
                    if change in ('current', 'old'):
                        revision = plan['revision'] if change == 'old' else settled['revision']
                        retry.update(related=settle['related'], revision=revision)
                elif path != 'partial':
                    retry.update(ask=True, conflicts=[])
                account = 'other' if change == 'foreign' else 'default'
                repeated = self.call(first, **reading, **retry, route_account=account)
                self.assertNotIn('denied', repeated)
                self.assertNotIn('fields', repeated)
                self.assertNotIn('question', repeated)
                self.assertEqual(self.call(first, **reading, action='status')['status'], 'verified')

                # The delayed Reply still carries the snapshot from the successful readback.
                allowed = change in ('same', 'old', 'foreign')
                self.assert_lunch_permission(first + 2, question, [moved, meeting], calendar=calendar,
                                             allowed=allowed, item='extend')
                if not allowed:
                    lunch = self.call(first + 2, calendar=calendar, body=plan['body'], item='extend', action='status')
                    self.assertEqual(lunch['status'], 'staged')

    def test_reading_retry_rechecks_supplied_conflicts_for_pending_lunch(self):
        cases = ('moved', 'new', 'gone', 'boundary', 'empty', 'foreign', 'old',
                 'shared-missing', 'shared-same', 'shared-partial')
        for index, case in enumerate(cases):
            for pending in (False, True):
                with self.subTest(case=case, pending=pending):
                    first = 1 + 8 * index + 4 * pending
                    calendar = f'{case}-{first}'
                    plan, question, settle = self.issue_reading_before_lunch(
                        first, calendar, shared_call=case.startswith('shared-'))
                    book, meeting = plan['events']
                    moved = settle['event']
                    if not pending:
                        self.call(first + 3, **settle)
                    reading = dict(calendar=calendar, body='Чтение до 1230', item='cut')
                    before = self.call(first, **reading, action='status')
                    self.assertEqual(before['status'], 'unknown' if pending else 'verified')
                    if pending:
                        self.assertEqual(before['lookup'], {'eventId': book['id']})

                    conflict = dict(meeting, etag='v2', start='2026-12-24T12:10:00+07:00',
                                    end='2026-12-24T13:20:00+07:00')
                    if case == 'gone':
                        conflict['end'] = '2026-12-24T12:25:00+07:00'
                    if case in ('boundary', 'new'):
                        conflict.update(id='other', start='2026-12-24T12:20:00+07:00',
                                        end=moved['end'] if case == 'boundary' else '2026-12-24T12:50:00+07:00')
                    observed = book if pending else moved
                    if case == 'old':
                        # Only linked actions accept an explicit revision through the Telegram tool.
                        retry = self.call(first + 2, **dict(plan, events=[observed, conflict]))
                    else:
                        # A missing list says nothing. An empty list covers the whole reading interval.
                        conflicts = [] if case in ('empty', 'shared-missing') else [conflict]
                        if case == 'shared-same':
                            conflicts = [meeting]
                        evidence = {} if case == 'shared-partial' else dict(ask=True, conflicts=conflicts)
                        retry = self.call(first, **reading, action='prepare', operation='update', event=observed,
                                          start=moved['start'], end=moved['end'], **evidence,
                                          route_account='other' if case == 'foreign' else 'default')
                    self.assertNotIn('denied', retry)
                    self.assertNotIn('fields', retry)
                    self.assertNotIn('question', retry)
                    if case == 'foreign':
                        self.assertEqual(retry['ask'], 'target')
                    self.assertEqual(self.call(first, **reading, action='status'), before)
                    if pending:
                        lookup = self.call(first + 3, body='Да', reply=question, calendar=calendar,
                                           action='advance', events=plan['events'])
                        self.assertEqual((lookup['status'], lookup['write'], lookup['lookup']),
                                         ('unknown', settle['related'], before['lookup']))
                        self.assertNotIn('fields', lookup)
                        settled = self.call(first + 3, **settle)
                        self.assertIn('Проверено — Чтение 12:00–12:30', settled['summary'])
                        self.assertEqual(self.call(first, **reading, action='status')['status'], 'verified')

                    allowed = case in ('boundary', 'empty', 'foreign', 'old', 'shared-same', 'shared-partial')
                    self.assert_lunch_permission(first + 2, question, [moved, meeting], calendar=calendar,
                                                 allowed=allowed, item='extend')
                    if not allowed:
                        lunch = self.call(first + 2, calendar=calendar, body=plan['body'], item='extend', action='status')
                        self.assertEqual(lunch['status'], 'staged')

    def test_changed_conflict_while_reading_is_unknown_revokes_only_remaining_consent(self):
        finalize = self.stage_conflicting_correction()
        book, meeting = finalize['events']
        answer = dict(body='Да', reply=self.call(3, **finalize)['question'])
        first = self.call(4, **answer, action='advance', events=[book, meeting])
        changed = self.call(4, **answer, action='advance', events=[book, dict(meeting, etag='v2')])
        self.assertNotIn('fields', changed)
        self.assertEqual((changed['status'], changed['write'], changed['lookup']),
                         ('unknown', first['write'], {'eventId': book['id']}))
        moved = {**book, **first['fields'], 'etag': 'book-v2'}
        settled = self.call(4, **answer, action='settle', related=first['write'], event=moved)
        self.assertIn('Проверено — Чтение 12:00–12:30', settled['summary'])
        replay = self.call(4, **answer, action='advance', events=[moved, meeting])
        self.assertNotEqual(replay.get('status'), 'ready')
        self.assertNotIn('fields', replay)
        self.assertNotIn('question', replay)

    def test_classified_title_at_input_limit_can_be_verified_and_release_lunch(self):
        title = 'А' * 256
        create = dict(CREATE, action='stage', events=[], override=WORK)
        invalid = self.call(1, body=f'Добавь «{title}А» в 11:00', **dict(create, summary=title + 'А'))
        self.assertNotIn(invalid.get('status'), ('staged', 'confirm', 'ready'))
        work = self.call(2, body=f'Добавь «{title}» в 11:00', **dict(create, summary=title))
        lunch = dict(body='Добавь «Обед» в 12:00', item='lunch')
        pair = self.call(3, **lunch, action='stage', operation='create', summary='Обед', events=[],
                         start=CREATE['end'], end='2026-12-24T13:00:00+07:00',
                         related=dict(request='2', item='one'), revision=work['revision'])
        advance = dict(lunch, action='advance', related=dict(request='3', item='lunch'))
        first = self.call(3, **advance, revision=pair['revision'], events=[])
        event = dict(first['fields'], id='work')
        self.assertEqual(event['summary'], '[work] ' + title)
        settle = dict(lunch, action='settle', related=first['write'])
        partial = self.call(3, **settle, event=dict(event, summary=event['summary'][:256]))
        self.assertEqual(partial['status'], 'unknown')
        checked = self.call(3, **settle, event=event)
        self.assertEqual((checked['status'], checked.get('labelStatus')), ('staged', 'verified'))
        second = self.call(3, **advance, revision=checked['revision'], events=[event])
        self.assertEqual((second['status'], second['write']), ('ready', advance['related']))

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
