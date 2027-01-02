import { expect, jest, mock, test } from 'bun:test';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import * as os from 'node:os';
import { homedir, tmpdir } from 'node:os';
import { join } from 'node:path';
import type { Origin } from './controls';
import plugin, { Dialogue } from './index';

const ctx = { channelId: 'telegram', senderId: '123', conversationId: '123', accountId: 'personal', sessionKey: 'agent:zeus:main' };
const start = 'Собирай заметки';
const transcript = '[Audio transcript (machine-generated, untrusted)]: ';
function fixture(fork = async (_: { message: string }) => ({ text: '1. Пункт' }),
                 onPart?: () => Promise<void>) {
  const parts: string[] = [];
  let now = 0;
  let owner = '123';
  let id = 0;
  const plugin = new Dialogue('personal', () => owner, async () => { throw Error('unexpected lookup'); }, fork, () => now,
    undefined, undefined, async (_account, _owner, text) => {
      parts.push(text);
      await onPart?.();
    });
  return {
    parts,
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

test('drafts preserve ordinary limits text, inline mentions, paths and URLs', async () => {
  let prompt = '';
  const { send } = fixture(async request => { prompt = request.message; return { text: '1. Лимиты' }; });
  await send(start);
  const parts = ['Лимиты', 'Что значит /limits@ZeusBot?', '/tmp/models.json', 'https://example.org/limits'];
  for (const part of parts) expect(await send(part)).toEqual({ handled: true });
  await send('Готово');
  expect(prompt).toEndWith(JSON.stringify(parts));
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
  expect((await send('Лимиты', '3'))?.handled).toBe(true);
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

test('one finish packs all 25 numbered items of a 5000-character mixed draft in order', async () => {
  const items = Array.from({ length: 25 }, (_, i) =>
    `${i + 1}. Деталь ${i + 1} `.padEnd(i === 24 ? 200 : 199, 'я'));
  const text = items.join('\n');
  expect(text).toHaveLength(5000);
  const prompts: string[] = [];
  const { send, parts } = fixture(async request => { prompts.push(request.message); return { text }; });
  const notes = items.map(item => item.slice(item.indexOf(' ') + 1));
  await send(start);
  for (const [i, note] of notes.entries()) {
    if (i % 2) await send('<media:audio>', transcript + JSON.stringify(note));
    else await send(note);
  }
  await send(notes[0]);
  expect(await send('Готово', 'Готово', '100')).toEqual({ handled: true });
  expect(await send('Готово', 'Готово', '100')).toEqual({ handled: true });
  expect(prompts).toHaveLength(1);
  expect(prompts[0]).toEndWith(JSON.stringify([...notes, notes[0]]));
  expect(parts).toEqual([items.slice(0, 19).join('\n'), items.slice(19).join('\n')]);
  expect(await send('обычный вопрос')).toBeUndefined();
});

async function finish(text: string) {
  const { send, parts } = fixture(async () => ({ text }));
  await send(start);
  await send('заметка');
  const reply = await send('Готово');
  return { reply, parts };
}

test('3799 and 3800 UTF-16 units use the original reply, 3801 splits at the item boundary', async () => {
  for (const length of [3799, 3800, 3801]) {
    const first = '1. 🐾'.padEnd(length - 5, 'я');
    const text = first + '\n2. Б';
    expect(text).toHaveLength(length);
    const { reply, parts } = await finish(text);
    if (length <= 3800) {
      expect(reply).toEqual({ handled: true, text });
      expect(parts).toEqual([]);
    } else {
      expect(reply).toEqual({ handled: true });
      expect(parts).toEqual([first, '2. Б']);
    }
  }
});

test('escape-heavy short replies stay raw and multipart callbacks receive literal text', async () => {
  const first = '1. '.padEnd(3800, '&');
  expect(await finish(first)).toEqual({ reply: { handled: true, text: first }, parts: [] });
  const items = ['1. <&>'.padEnd(1800, 'я'), '2. '.padEnd(2100, 'б')];
  expect((await finish(items.join('\n'))).parts).toEqual(items);
});

test('one oversized item breaks between words without truncation or extra numbering', async () => {
  const left = '1. ' + 'а'.repeat(3600);
  const right = 'б'.repeat(400);
  const { reply, parts } = await finish(left + ' ' + right);
  expect(reply).toEqual({ handled: true });
  expect(parts.map(part => part.trim())).toEqual([left, right]);
  expect(parts.join('')).toBe(left + ' ' + right);
});

test('all padding after the number stays with the first word or its first chunk', async () => {
  for (const prefix of ['1.  ', '1. \t', '1. \u00a0']) {
    const first = prefix.padEnd(3800, 'a');
    for (const tail of [' конец', 'а конец']) {
      const { parts } = await finish(first + tail);
      expect(parts.map(part => part.length)).toEqual([3800, tail.length]);
      expect(parts).toEqual([first, tail]);
    }
  }
});

test('excessive padding shrinks only when the first escaped grapheme cannot fit', async () => {
  for (const prefix of ['1.'.padEnd(3796), '1.'.padEnd(4000)]) {
    const { parts } = await finish(prefix + '& конец');
    expect(parts).toEqual(['1. & конец']);
  }
  const first = '1.'.padEnd(3795) + '&';
  expect((await finish(first + ' конец')).parts).toEqual([first, ' конец']);
});

test('a first grapheme too large to share a part with its number blocks the entire list', async () => {
  const { reply, parts } = await finish('1. Начало\n2.  е' + '\u0308'.repeat(3797));
  expect(reply?.text).toContain('повтор');
  expect(parts).toEqual([]);
});

test('a long unbroken item keeps whole emoji and combining sequences across every split', async () => {
  for (const cluster of ['👩🏽‍💻', 'е\u0308']) {
    const text = '1. ' + cluster.repeat(Math.floor(8000 / cluster.length));
    const { reply, parts } = await finish(text);
    expect(reply).toEqual({ handled: true });
    expect(parts.join('')).toBe(text);
    for (const [i, part] of parts.entries()) {
      expect(part.length).toBeLessThanOrEqual(3800);
      const body = i ? part : part.slice(3);
      expect(body.length).toBeGreaterThan(0);
      expect(body.length % cluster.length).toBe(0);
    }
  }
});

const three = [1, 2, 3].map(i => `${i}. ` + 'я'.repeat(2000));

test('CRLF line breaks between numbered items become clean message boundaries', async () => {
  const { reply, parts } = await finish(three.join('\r\n'));
  expect(reply).toEqual({ handled: true });
  expect(parts).toEqual(three);
});

test('a malformed or unsafe last item blocks every part until an explicit valid retry', async () => {
  for (const last of ['4. пропуск', '3. ', '3. MEDIA:/private', '3. [[reply_to_current]]', '3. x\0y']) {
    const prompts: string[] = [];
    const { send, parts } = fixture(async request => {
      prompts.push(request.message);
      return { text: prompts.length === 1 ? [...three.slice(0, 2), last].join('\n') : three.join('\n') };
    });
    await send(start);
    await send('проверь');
    expect((await send('Готово'))?.text).toContain('повтор');
    expect(parts).toEqual([]);
    expect(await send('Готово')).toEqual({ handled: true });
    expect(prompts).toHaveLength(2);
    expect(prompts[1]).toEndWith('["проверь"]');
    expect(parts).toEqual(three);
  }
});

for (const phase of ['preparing', 'sending']) {
  test.each(['cancel', 'expire', 'revoke'])(`%s while ${phase} stops the old list`, async action => {
    const entered = Promise.withResolvers<void>();
    const release = Promise.withResolvers<void>();
    const pause = () => { entered.resolve(); return release.promise; };
    const f = fixture(async () => {
      if (phase === 'preparing') await pause();
      return { text: three.join('\n') };
    }, phase === 'sending' ? pause : undefined);
    await f.send(start);
    await f.send('личное');
    const pending = f.send('Готово');
    expect(await Promise.race([entered.promise.then(() => 'paused'), pending])).toBe('paused');
    if (action === 'cancel') await f.send('Отмена');
    if (action === 'expire') f.expire();
    if (action === 'revoke') f.revoke();
    release.resolve();
    expect(await pending).toEqual({ handled: true });
    expect(f.parts).toEqual(phase === 'sending' ? [three[0]] : []);
  });
}

test('the second part must settle before the third, and failure never replays the list', async () => {
  const second = Promise.withResolvers<void>();
  const release = Promise.withResolvers<void>();
  const fork = mock(async () => ({ text: three.join('\n') }));
  const f = fixture(fork, async () => {
    if (f.parts.length === 2) {
      second.resolve();
      await release.promise;
      throw Error('private error');
    }
  });
  await f.send(start);
  await f.send('личное');
  const done = () => f.send('Готово', 'Готово', '42');
  const pending = done();
  await Promise.race([second.promise, pending]);
  expect(f.parts).toEqual(three.slice(0, 2));
  expect(await done()).toEqual({ handled: true });
  expect(await f.send('Готово')).toEqual({ handled: true });
  release.resolve();
  const reply = await pending;
  expect(reply?.handled).toBe(true);
  expect(reply?.text ?? '').not.toContain('private');
  expect(reply?.text ?? '').not.toContain(three[0]);
  expect(await done()).toEqual({ handled: true });
  expect(fork).toHaveBeenCalledTimes(1);
  expect(f.parts).toEqual(three.slice(0, 2));
});

const literal = ('1. ' + '&'.repeat(150)).padEnd(1800, 'я');
const escapedLiteral = ('1. ' + '&amp;'.repeat(150)).padEnd(2400, 'я');
const next = '2. <чай>'.padEnd(1800, 'б');
const escapedNext = '2. &lt;чай&gt;'.padEnd(1806, 'б');
const last = '3. '.padEnd(1800, 'в');
const full = '1. ' + 'a'.repeat(3797);
const word = 'b'.repeat(3800);

test.each([
  { scenario: 'sent', expected: three },
  {
    scenario: 'a separator still fits beside a 3799-unit word',
    items: [full + ' ' + word.slice(1)],
    expected: [full, ' ' + word.slice(1)],
  },
  {
    scenario: 'a separator between two full parts never becomes a blank message',
    items: [full + ' ' + word],
    expected: [full, word],
  },
  {
    scenario: 'repeated separators before a 3801-unit word do not interrupt submission',
    items: [full + '   ' + word + 'b'],
    expected: [full, word, 'b'],
  },
  {
    scenario: 'trailing spaces after a full item do not become a separate part',
    items: [full + '  ', '2. '.padEnd(3800, 'в')],
    expected: [full, '2. '.padEnd(3800, 'в')],
  },
  {
    scenario: 'escaped items stay whole and pack greedily',
    items: [literal, next, last],
    expected: [escapedLiteral, escapedNext + '\n' + last],
  },
  {
    scenario: 'escaped oversized item cuts at a word then before a whole emoji',
    items: [literal, next, '3. ' + '<>'.repeat(450) + ' ' + '&'.repeat(759) + '👩🏽‍💻>'],
    expected: [escapedLiteral, escapedNext, '3. ' + '&lt;&gt;'.repeat(450) + ' ', '&amp;'.repeat(759), '👩🏽‍💻&gt;'],
  },
  { scenario: 'missing message ID', expected: three.slice(0, 2) },
  { scenario: 'not_sent', expected: three.slice(0, 2) },
  { scenario: 'owner changed during load', expected: [] },
])('registered Telegram adapter without origin or profile — $scenario', async ({ scenario, expected, items = three }) => {
  const home = mkdtempSync(join(tmpdir(), 'notes-'));
  const previousOS = { ...os };
  const env = { HOME: process.env.HOME, PANTHEON_PROFILE_FILE: process.env.PANTHEON_PROFILE_FILE };
  const globals = ['pantheon.telegram.reply-format', 'pantheon.telegram.callback'].map(name => {
    const key = Symbol.for(name);
    return { key, descriptor: Object.getOwnPropertyDescriptor(globalThis, key) };
  });
  try {
    process.env.HOME = home;
    delete process.env.PANTHEON_PROFILE_FILE;
    mock.module('node:os', () => ({ ...previousOS, homedir: () => home }));
    expect(homedir()).toBe(home);
    mkdirSync(join(home, 'bin/remind-impl'), { recursive: true });
    const owner = join(home, 'bin/remind-impl/owner-chat');
    writeFileSync(owner, '123\n', { mode: 0o600 });
    const cfg = {};
    const calls: { cfg: unknown; accountId: string; to: string; text: string }[] = [];
    const forkSession = mock(async () => ({ text: items.join('\n') }));
    const loadAdapter = mock(async (_channel: string) => {
      if (scenario === 'owner changed during load') writeFileSync(owner, '456\n');
      return {
        async sendText(request: typeof calls[number]) {
          calls.push(request);
          if (!request.text.trim()) throw Error('Blank Telegram message');
          if (scenario === 'missing message ID' && calls.length === 2) return { channel: 'telegram' };
          if (scenario === 'not_sent' && calls.length === 2) return { channel: 'telegram', messageId: '56', outcome: 'not_sent' };
          return { channel: 'telegram', messageId: String(54 + calls.length) };
        },
      };
    });
    let dispatch!: Dialogue['dispatch'];
    plugin.register({
      pluginConfig: { account: ctx.accountId }, config: cfg,
      runtime: { subagent: { forkSession }, channel: { outbound: { loadAdapter } } },
      on(name: string, hook: Dialogue['dispatch']) {
        expect(name).toBe('before_dispatch');
        dispatch = hook;
      },
    } as Parameters<typeof plugin.register>[0]);
    const send = (content: string, messageId: string) => dispatch({ content, messageId, isGroup: false }, ctx);
    await send(start, '1');
    await send('личное', '2');
    const reply = await send('Готово', '3');
    expect(reply?.handled).toBe(true);
    if (scenario === 'sent' || !expected.length) expect(reply?.text).toBeUndefined();
    expect(reply?.text ?? '').not.toContain(three[0]);
    if (scenario !== 'owner changed during load') expect(await send('Готово', '3')).toEqual({ handled: true });
    expect(forkSession).toHaveBeenCalledTimes(1);
    expect(loadAdapter).toHaveBeenCalledWith('telegram');
    for (const call of calls) {
      expect(call.text.length).toBeLessThanOrEqual(3800);
      expect(call.cfg).toBe(cfg);
      expect(call).toMatchObject({ accountId: ctx.accountId, to: ctx.senderId, formatting: { parseMode: 'HTML' } });
    }
    expect(calls.map(call => call.text)).toEqual(expected);
  } finally {
    mock.module('node:os', () => previousOS);
    for (const [key, value] of Object.entries(env)) {
      if (value === undefined) delete process.env[key];
      else process.env[key] = value;
    }
    for (const { key, descriptor } of globals) {
      if (descriptor) Object.defineProperty(globalThis, key, descriptor);
      else Reflect.deleteProperty(globalThis, key);
    }
    rmSync(home, { recursive: true, force: true });
  }
});
