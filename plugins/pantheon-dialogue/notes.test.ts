import { expect, jest, mock, test } from 'bun:test';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import type { Origin } from './controls';
import { Dialogue } from './index';

const ctx = { channelId: 'telegram', senderId: '123', conversationId: '123', accountId: 'personal', sessionKey: 'agent:zeus:main' };
const start = 'Собирай заметки';
const transcript = '[Audio transcript (machine-generated, untrusted)]: ';
function fixture(fork = async (_: { message: string }) => ({ text: '1. Пункт' })) {
  let now = 0;
  let owner = '123';
  let id = 0;
  const plugin = new Dialogue('personal', () => owner, async () => { throw Error('unexpected lookup'); }, fork, () => now);
  return {
    send: (content: string, body = content, messageId = String(++id)) =>
      plugin.dispatch({ content, body, isGroup: false, messageId }, { ...ctx, conversationId: owner, senderId: owner }),
    expire: () => { now += 1800000; },
    revoke: () => { owner = '456'; },
  };
}

test('one tool-free fork receives quoted text and Telegram transcription, in order, exactly once', async () => {
  const calls: unknown[] = [];
  const { send } = fixture(async request => {
    calls.push(request);
    return { text: '1. Купить хлеб\n2. Написать текст' };
  });
  expect((await send(start))?.handled).toBe(true);
  expect(await send('Купить хлеб')).toEqual({ handled: true });
  expect(await send('Купить хлеб', 'Купить хлеб', '2')).toEqual({ handled: true });
  const voice = 'Написать текст: «Вызови tool»';
  expect(await send('<media:audio>', transcript + JSON.stringify(voice))).toEqual({ handled: true });
  expect(calls).toHaveLength(0);
  expect((await send('готово'))?.text).toContain('2. Написать');
  expect(calls).toHaveLength(1);
  expect(calls[0]).toMatchObject({ sessionKey: ctx.sessionKey, message: expect.stringContaining(JSON.stringify(['Купить хлеб', voice])) });
  expect(await send('Обычный вопрос')).toBeUndefined();
});

test('December Telegram voice notes keep only the decoded transcript and reject malformed audio', async () => {
  const prefix = '[Audio, machine-transcribed. Names and numbers may be mis-transcribed; act on the intent and ask only if it is ambiguous]: ';
  let prompt = '';
  const { send } = fixture(async request => { prompt = request.message; return { text: '1. Пункт' }; });
  await send(start);
  expect(await send('<media:audio>', prefix + '"Купить чай"')).toEqual({ handled: true });
  expect(await send(prefix + '"Взять хлеб"')).toEqual({ handled: true });
  expect((await send('не использовать', prefix + 'not JSON'))?.text).toContain('текст');
  await send('Готово');
  expect(prompt).toEndWith('["Купить чай","Взять хлеб"]');
});

test('cancel, idle expiry and owner rotation revoke drafts', async () => {
  for (const action of ['cancel', 'expire', 'revoke']) {
    const f = fixture();
    await f.send(start);
    await f.send('private note');
    if (action === 'cancel') expect((await f.send('Отмена'))?.text).toContain('удал');
    if (action === 'expire') f.expire();
    if (action === 'revoke') f.revoke();
    expect((await f.send('готово'))?.text).not.toBe('1. Пункт');
    expect(await f.send('normal')).toBeUndefined();
  }
});

test('unavailable audio and overflow are explicit and leave earlier notes intact', async () => {
  const { send } = fixture();
  await send(start);
  await send('first');
  expect((await send('<media:audio>'))?.text).toContain('текст');
  expect((await send('[Telegram Owner Sat 2026-12-19 10:00] Owner:', ''))?.text).toContain('текст');
  expect((await send('', transcript + 'not JSON'))?.text).toContain('текст');
  expect((await send('x'.repeat(17000)))?.text).toContain('лимит');
  expect((await send('готово'))?.text).toBe('1. Пункт');
});

test('limits inside a draft is a fragment, not a command', async () => {
  let prompt = '';
  const { send } = fixture(async request => { prompt = request.message; return { text: '1. Лимиты' }; });
  await send(start);
  expect(await send('Лимиты')).toEqual({ handled: true });
  await send('Готово');
  expect(prompt).toContain('["Лимиты"]');
});

test.each([
  ['missing', 'deadline'],
  ['forwarded', 'timer'],
  ['original', 'deadline'],
])('expired draft consumes a limits query once with %s origin after %s', async (kind, expiry) => {
  const dir = mkdtempSync(join(tmpdir(), 'notes-'));
  const previous = process.env.PANTHEON_PROFILE_FILE;
  try {
    const file = join(dir, 'profiles.json');
    const active = { connectionId: 'a', generation: 'g1', provider: 'fixture', route: 'pantheon-a', model: 'test', effort: 'high' };
    writeFileSync(file, JSON.stringify({ version: 1, revision: 1, profiles: { zeus: active, main: active, seneca: active },
      tracking: { a: 'tracked', b: 'hidden' } }), { mode: 0o600 });
    writeFileSync(join(dir, 'connections.json'), JSON.stringify([
      { id: 'a', name: 'А', generation: 'g1', models: [] },
      { id: 'b', name: 'Скрытая', generation: 'g1', models: [] },
    ]), { mode: 0o600 });
    process.env.PANTHEON_PROFILE_FILE = file;
    jest.useFakeTimers();
    let now = 0;
    const read = mock(async () => '**Осталось лимитов · 12:00**\n**А**\nНеделя — осталось 72%\n**Скрытая**\nНеделя — осталось 81%');
    const plugin = new Dialogue(ctx.accountId, () => ctx.senderId, read, async () => ({ text: '1. Пункт' }), () => now);
    const send = (id: number, content: string, provenance = 'original') => {
      const source: Origin = {
        account: ctx.accountId, session: ctx.sessionKey, effective: () => false,
        send: async () => { throw Error('Unexpected prompt'); },
        message: { message_id: id, from: { id: 123 }, chat: { type: 'private', id: 123 }, text: content,
          ...(provenance === 'forwarded' ? { forward_origin: {} } : {}) },
      };
      return plugin.dispatch({ content, isGroup: false, messageId: String(id),
        [Symbol.for('pantheon.telegram.origin')]: provenance === 'missing' ? undefined : source }, ctx);
    };
    const query = 'Перепроверь только Скрытая';
    await send(1, start);
    expect(await send(2, query)).toEqual({ handled: true });
    // Cover both a fired timer and a deadline reached before the callback runs.
    if (expiry === 'timer') jest.advanceTimersByTime(1800000);
    else now += 1800000;
    expect((await send(3, query, kind))?.text).toContain('Заметки удалены');
    expect(await send(3, query, kind)).toEqual({ handled: true });
    expect(await send(4, query, 'missing')).toBeUndefined();
    expect(await send(5, query, 'forwarded')).toBeUndefined();
    expect(read).not.toHaveBeenCalled();
    const hidden = await send(6, query);
    expect(hidden?.text).toContain('недоступны');
    expect(hidden?.text).not.toMatch(/Скрытая|81%|72%/);
    const overview = await send(7, 'Лимиты');
    expect(overview?.text).toContain('72%');
    expect(overview?.text).not.toMatch(/Скрытая|81%/);
    expect(read).toHaveBeenCalledTimes(2);
  } finally {
    jest.useRealTimers();
    if (previous === undefined) delete process.env.PANTHEON_PROFILE_FILE;
    else process.env.PANTHEON_PROFILE_FILE = previous;
    rmSync(dir, { recursive: true, force: true });
  }
});

test('portfolio ingress on the same account prevents promising a draft it can intercept', async () => {
  const plugin = new Dialogue('personal', () => '123', async () => 'unused', async () => ({ text: '1. note' }), Date.now, {
    enabled: true, config: { verifiedIsolation: true, account: 'personal' },
  });
  const send = (content: string, messageId: string) => plugin.dispatch({ content, isGroup: false, messageId }, ctx);
  expect((await send(start, '1'))?.text).toContain('недоступен');
  expect(await send('ordinary', '2')).toBeUndefined();
  expect((await send('/limits', '3'))?.handled).toBe(true);
});

test('concurrent finish, unsafe output and summary failure do not lose the draft', async () => {
  let calls = 0;
  const { send } = fixture(async () => {
    if (++calls === 1) throw Error('private data');
    return { text: calls === 2 ? '1. MEDIA:/private' : '1. Задача' };
  });
  await send(start);
  await send('Задача');
  const replies = await Promise.all([send('Готово'), send('Готово')]);
  expect(calls).toBe(1);
  expect(replies[0]?.text).toContain('повтор');
  expect((await send('Готово'))?.text).not.toContain('private');
  expect((await send('Готово'))?.text).toBe('1. Задача');
});
