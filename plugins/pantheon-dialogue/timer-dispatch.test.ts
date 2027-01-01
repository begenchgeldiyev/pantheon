import { afterEach, beforeEach, expect, mock, test } from 'bun:test';
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import * as os from 'node:os';
import { join } from 'node:path';
import { Dialogue } from './index';

const origin = Symbol.for('pantheon.telegram.origin');
const ctx = { channelId: 'telegram', accountId: 'personal', sessionKey: 'agent:zeus:main', senderId: '123', conversationId: '123' };
const request = 'Поставь таймер на минуту';
const start = Date.parse('2026-12-01T12:00:00+07:00');
const previousOs = { ...os };
const { HOME, PANTHEON_PROFILE_FILE } = process.env;
let home: string;

beforeEach(() => {
  home = mkdtempSync(join(os.tmpdir(), 'timer-dispatch-'));
  process.env.HOME = home;
  delete process.env.PANTHEON_PROFILE_FILE;
  mock.module('node:os', () => ({ ...previousOs, homedir: () => home }));
  expect(os.homedir()).toBe(home);
  mkdirSync(join(home, 'bin/remind-impl'), { recursive: true });
  writeFileSync(join(home, 'bin/remind-impl/owner-chat'), '123\n', { mode: 0o600 });
  writeFileSync(join(home, 'calls'), '');
  writeFileSync(join(home, 'bin/remind'), `#!/usr/bin/python3
import datetime, json, pathlib, sys
home = pathlib.Path(__file__).parent.parent
with (home / 'calls').open('a') as log:
    print(json.dumps(sys.argv[1:]), file=log)
at, slug, msg = sys.argv[1:]
if (home / 'fail').exists():
    sys.exit('private scheduler detail')
ms = int(datetime.datetime.fromisoformat(at.replace('Z', '+00:00')).timestamp() * 1000)
print(json.dumps(dict(id='fixture', name='main--'+slug, agentId='main', enabled=True, deleteAfterRun=True,
    schedule=dict(kind='at', at=at), nextRunAtMs=ms, state=dict(nextRunAtMs=ms),
    payload=dict(kind='command', argv=['/bin/cat'], input=msg),
    delivery=dict(mode='announce', channel='telegram', to='123'))))
`, { mode: 0o700 });
});

afterEach(() => {
  mock.module('node:os', () => previousOs);
  for (const [key, value] of Object.entries({ HOME, PANTHEON_PROFILE_FILE })) {
    if (value === undefined) delete process.env[key];
    else process.env[key] = value;
  }
  rmSync(home, { recursive: true });
});

function calls(): string[][] {
  return readFileSync(join(home, 'calls'), 'utf8').split('\n').filter(Boolean).map(line => JSON.parse(line));
}

function fixture(delay = 18, owner = () => '123') {
  const read = mock(async () => '');
  const fork = mock(async () => ({ text: '1. Записано' }));
  const plugin = new Dialogue(ctx.accountId, owner, read, fork, () => start + delay * 1000);
  return { plugin, read, fork };
}

function inbound(voice = false, fields = {}) {
  const message = { chat: { type: 'private', id: 123 }, from: { id: 123, is_bot: false },
    message_id: 1, date: start / 1000, ...(voice ? { voice: { file_id: 'voice' } } : { text: request }), ...fields };
  return { messageId: '1', isGroup: false, content: voice ? '<media:audio>' : request,
    [origin]: { account: ctx.accountId, session: ctx.sessionKey, message, transcript: voice ? request : undefined } };
}

for (const voice of [false, true]) {
  for (const [field, value] of Object.entries({
    reply_to_story: { chat: { type: 'private', id: 123 }, id: 7 },
    reply_to_checklist_task_id: 7,
    reply_to_poll_option_id: 'option',
  })) {
    test(`${voice ? 'voice' : 'text'} timer request with only ${field} follows ordinary routing`, async () => {
      const reply = await fixture().plugin.dispatch(inbound(voice, { [field]: value }), ctx);
      expect(reply).toBeUndefined();
      expect(calls()).toEqual([]);
      expect(existsSync(join(home, '.local/state/pantheon/timers/personal.123.1'))).toBe(false);
    });
  }

  test.each(['Отмена', 'Готово', 'unfinished'])(`${voice ? 'voice' : 'text'} timer note stays consumed across restart (%s)`, async finish => {
    const { plugin, fork } = fixture(0);
    const event = { ...inbound(voice), body: voice ? '[Audio transcript (machine-generated, untrusted)]: ' + JSON.stringify(request) : request };
    await plugin.dispatch({ content: 'Собирай заметки', isGroup: false, messageId: '9' }, ctx);
    expect(await plugin.dispatch(event, ctx)).toEqual({ handled: true });
    if (finish !== 'unfinished') await plugin.dispatch({ content: finish, isGroup: false, messageId: '10' }, ctx);
    if (finish === 'Готово') expect(fork).toHaveBeenCalledWith(expect.objectContaining({
      message: expect.stringContaining(JSON.stringify([request])),
    }));
    const replay = await fixture(18).plugin.dispatch(event, ctx);
    expect(calls()).toEqual([]);
    expect(replay).toEqual({ handled: true });
  });

  test.each([0, 18, 60, 75])(`${voice ? 'voice' : 'text'} timer uses the Telegram deadline after %i seconds`, async delay => {
    const { plugin, read, fork } = fixture(delay);
    const event = inbound(voice);
    const reply = await plugin.dispatch(event, ctx);
    expect(reply?.handled).toBe(true);
    expect(read).not.toHaveBeenCalled();
    expect(fork).not.toHaveBeenCalled();
    if (delay < 60) {
      expect(reply?.text).toContain('12:01:00');
      expect(calls()).toHaveLength(1);
      const [args] = calls();
      expect(args).toHaveLength(3);
      expect(Date.parse(args[0])).toBe(start + 60000);
      expect(args[1]).toMatch(/^[a-z0-9][a-z0-9-]{0,63}$/);
      expect(args[2]).toBe('Время вышло!');
    } else {
      expect(reply?.text).toBe('Время вышло!');
      expect(calls()).toEqual([]);
    }
    expect(await plugin.dispatch(event, ctx)).toEqual({ handled: true });
    expect(await fixture(delay).plugin.dispatch(event, ctx)).toEqual({ handled: true });
    expect(calls()).toHaveLength(delay < 60 ? 1 : 0);
  });
}

test.each(['changed', 'missing'])('a voice note with a %s transcript cannot become a timer on replay', async variant => {
  const { plugin, fork } = fixture(0);
  const event = inbound(true);
  const part = request + '?';
  await plugin.dispatch({ content: 'Собирай заметки', isGroup: false, messageId: '9' }, ctx);
  expect(await plugin.dispatch({
    ...event, body: '[Audio transcript (machine-generated, untrusted)]: ' + JSON.stringify(part),
    [origin]: { ...event[origin], transcript: variant === 'missing' ? undefined : part },
  }, ctx)).toEqual({ handled: true });
  await plugin.dispatch({ content: 'Готово', isGroup: false, messageId: '10' }, ctx);
  expect(fork).toHaveBeenCalledWith(expect.objectContaining({ message: expect.stringContaining(JSON.stringify([part])) }));
  const replay = await fixture(18).plugin.dispatch(event, ctx);
  expect(calls()).toEqual([]);
  expect(replay).toEqual({ handled: true });
  expect(readFileSync(join(home, '.local/state/pantheon/timers/personal.123.1'), 'utf8')).toBe('');
});

test('racing dispatches and restart never retry an uncertain scheduler write', async () => {
  writeFileSync(join(home, 'fail'), '');
  process.env.PANTHEON_PROFILE_FILE = join(home, 'unused.json');
  const event = inbound(true);
  const replies = await Promise.all([fixture().plugin.dispatch(event, ctx), fixture().plugin.dispatch(event, ctx)]);
  expect(replies.every(reply => reply?.handled)).toBe(true);
  const notices = replies.flatMap(reply => reply?.text ? [reply.text] : []);
  expect(notices).toHaveLength(1);
  expect(notices[0]).toBe('Не удалось подтвердить таймер. Проверь напоминания.');
  expect(await fixture().plugin.dispatch(event, ctx)).toEqual({ handled: true });
  expect(calls()).toHaveLength(1);
});

test('missing original date is handled without scheduling or using dispatch time', async () => {
  const reply = await fixture().plugin.dispatch(inbound(true, { date: undefined }), ctx);
  expect(reply?.handled).toBe(true);
  expect(reply?.text).toBeTruthy();
  expect(calls()).toEqual([]);
});

test('only original, standalone owner commands on this route can schedule', async () => {
  const { plugin } = fixture();
  const event = inbound();
  for (const extra of [{ accountId: 'other' }, { sessionKey: 'agent:main:main' }, { channelId: 'other' },
    { senderId: '321' }, { conversationId: '321' }, { messageId: '2' }])
    expect(await plugin.dispatch(event, { ...ctx, ...extra })).toBeUndefined();
  for (const extra of [{ isGroup: true }, { senderId: '321' }, { messageId: '2' }, { [origin]: undefined },
    { [origin]: { ...event[origin], session: 'agent:main:main' } }, { [origin]: { ...event[origin], account: 'other' } }])
    expect(await plugin.dispatch({ ...event, ...extra }, ctx)).toBeUndefined();
  for (const fields of [{ from: { id: 321 } }, { chat: { type: 'group', id: 123 } }, { from: { id: 123, is_bot: true } },
    { quote: {} }, { reply_to_message: {} }, { external_reply: {} }, { forward_origin: {} }, { forward_from: {} },
    { entities: [{ type: 'blockquote' }] }, { entities: [{ type: 'expandable_blockquote' }] },
    { message_thread_id: 7 }, { is_topic_message: true }, { direct_messages_topic: {} }, { edit_date: 1 }, { caption: request }])
    for (const voice of [false, true]) expect(await plugin.dispatch(inbound(voice, fields), ctx)).toBeUndefined();
  for (const text of ['Напомни через минуту', request + ' и проверь календарь', request + ' --to=321', 'Таймер на 61 минуту']) {
    // Neither the formatted body nor the hook's content may supply a command.
    expect(await plugin.dispatch({ ...inbound(false, { text }), body: request }, ctx)).toBeUndefined();
  }
  const audio = inbound(true);
  expect(await plugin.dispatch({ ...audio, content: request, [origin]: { ...audio[origin], transcript: undefined } }, ctx)).toBeUndefined();
  expect(calls()).toEqual([]);
});

for (const fail of [false, true]) {
  test.each(['', request + '?', 'Отвечай голосом', 'Собирай заметки'])(
    `${fail ? 'uncertain' : 'confirmed'} voice timer consumes replay before shortcuts (transcript "%s")`, async transcript => {
      if (fail) writeFileSync(join(home, 'fail'), '');
      const event = inbound(true);
      const first = await fixture(0).plugin.dispatch(event, ctx);
      expect(first?.text).toContain(fail ? 'Не удалось подтвердить' : '12:01:00');
      const replay = { ...event, content: transcript || event.content, [origin]: { ...event[origin], transcript: transcript || undefined } };
      expect(await fixture(18).plugin.dispatch(replay, ctx)).toEqual({ handled: true });
      expect(calls()).toHaveLength(1);
      expect(existsSync(join(home, '.local/state/pantheon/dialogue'))).toBe(false);
    });
}

test('a malformed marker still consumes a changed voice replay after an uncertain write', async () => {
  writeFileSync(join(home, 'fail'), '');
  const event = inbound(true);
  expect((await fixture().plugin.dispatch(event, ctx))?.text).toContain('Не удалось подтвердить');
  const marker = join(home, '.local/state/pantheon/timers/personal.123.1');
  const replay = { ...event, [origin]: { ...event[origin], transcript: request + '?' } };
  chmodSync(marker, 0o644);
  expect(await fixture().plugin.dispatch(replay, ctx)).toEqual({ handled: true });
  rmSync(marker);
  symlinkSync(join(home, 'missing'), marker);
  expect(await fixture().plugin.dispatch(replay, ctx)).toEqual({ handled: true });
  expect(calls()).toHaveLength(1);
});

test('an existing marker only consumes a matching trusted private source', async () => {
  const event = inbound(true);
  expect((await fixture(75).plugin.dispatch(event, ctx))?.text).toBe('Время вышло!');
  const { plugin } = fixture();
  const source = { ...event[origin], transcript: undefined };
  for (const changes of [{ account: 'other' }, { session: 'agent:main:main' }])
    expect(await plugin.dispatch({ ...event, [origin]: { ...source, ...changes } }, ctx)).toBeUndefined();
  for (const fields of [{ from: { id: 321 } }, { from: { id: 123, is_bot: true } },
    { chat: { type: 'group', id: 123 } }, { chat: { type: 'private', id: 321 } }, { message_id: 2 }]) {
    const message = { ...source.message, ...fields };
    expect(await plugin.dispatch({ ...event, [origin]: { ...source, message } }, ctx)).toBeUndefined();
  }
  expect(await plugin.dispatch({ ...event, messageId: '2',
    [origin]: { ...source, message: { ...source.message, message_id: 2 } } }, ctx)).toBeUndefined();
  expect(await plugin.dispatch({ ...event, [origin]: source }, ctx)).toEqual({ handled: true });
  expect(calls()).toEqual([]);
});

test('ordinary messages, unrelated text notes and ineligible voice notes do not create timer state', async () => {
  const { plugin } = fixture();
  const event = { ...inbound(false, { text: 'Купить чай' }), content: 'Купить чай' };
  expect(await plugin.dispatch(event, ctx)).toBeUndefined();
  const audio = inbound(true);
  expect(await plugin.dispatch({ ...audio, [origin]: { ...audio[origin], transcript: 'Купить чай' } }, ctx)).toBeUndefined();
  await plugin.dispatch({ content: 'Собирай заметки', isGroup: false, messageId: '9' }, ctx);
  expect(await plugin.dispatch(event, ctx)).toEqual({ handled: true });
  for (const [i, fields] of [{ quote: {} }, { forward_from: {} }, { caption: request }, { from: { id: 321 } }].entries()) {
    const note = inbound(true, { message_id: i + 2, ...fields });
    expect((await plugin.dispatch({ ...note, messageId: String(i + 2) }, ctx))?.handled).toBe(true);
  }
  expect(existsSync(join(home, '.local'))).toBe(false);
});

test('unavailable marker storage does not break note capture or permit a launch', async () => {
  writeFileSync(join(home, '.local'), '');
  const { plugin } = fixture();
  expect(await plugin.dispatch({ ...inbound(false, { text: 'Купить чай' }), content: 'Купить чай' }, ctx)).toBeUndefined();
  await plugin.dispatch({ content: 'Собирай заметки', isGroup: false, messageId: '9' }, ctx);
  expect(await plugin.dispatch(inbound(), ctx)).toEqual({ handled: true });
  expect((await plugin.dispatch({ content: 'Готово', isGroup: false, messageId: '10' }, ctx))?.text).toBe('1. Записано');
  expect((await fixture().plugin.dispatch(inbound(), ctx))?.text).toContain('Не удалось подтвердить');
  expect(calls()).toEqual([]);
});

test('owner rotation before scheduling revokes the command', async () => {
  let reads = 0;
  const rotating = fixture(18, () => ++reads === 1 ? '123' : '321');
  expect(await rotating.plugin.dispatch(inbound(), ctx)).toEqual({ handled: true });
  expect(calls()).toEqual([]);
});
