import { expect, mock, test } from 'bun:test';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { Dialogue } from './index';
import { originalCommand, type Origin } from './controls';

const ctx = { channelId: 'telegram', senderId: '123', conversationId: '123', accountId: 'personal', sessionKey: 'agent:zeus:main' };
const event = (content: string, id = '1') => ({ content, isGroup: false, messageId: id, channel: 'telegram', senderId: '123' });
const report = '**Осталось лимитов · 12:00**\n———\n**GPT Team**\nНеделя — осталось 72% · сброс чт 10 дек';

test('only original owner text or a single transcribed voice can change settings',()=>{
  const message={chat:{type:'private',id:123},from:{id:123},message_id:1,text:'Верни Kimi'};
  const voice={...message,text:undefined,voice:{file_id:'v'}};
  expect(originalCommand(message,'123')).toBe('Верни Kimi');
  expect(originalCommand(voice,'123','Подписки')).toBe('Подписки');
  for(const extra of [{forward_origin:{}},{reply_to_message:{}},{edit_date:1},{quote:{}},{from:{id:99}},{sender_chat:{}},
    {photo:[{}]},{chat:{type:'group',id:123}},{via_bot:{}}]) {
    expect(originalCommand({...message,...extra},'123')).toBeUndefined();
    expect(originalCommand({...voice,...extra},'123','Верни Kimi')).toBeUndefined();
  }
});

for (const kind of ['text', 'voice']) {
  test.each([
    { text: 'Верни встречу на 15:00' },
    { text: 'Купил билеты, добавь в календарь' },
    { text: 'Купил подписку на журнал, добавь в расходы' },
    { text: 'Купил подписку на журнал запиши расход' },
    { text: 'Используй подписку Kimi при составлении отчёта' },
    { text: 'Используй Astra 6.3 medium для отчёта' },
    { text: 'Верни подписку Kimi после отпуска' },
    { text: 'Используй то же время' },
    { text: 'Верни Kimi', extra: { quote: { text: 'Верни Kimi' } } },
    { text: 'Верни Kimi', extra: { forward_origin: {} } },
    { text: 'Верни Kimi', extra: { chat: { type: 'private', id: 999 } } },
  ])(`profile controls leave ${kind} unhandled and the message ID reusable for %j`, async ({ text, extra }) => {
    const dir = mkdtempSync(join(tmpdir(), 'dialogue-'));
    const previous = process.env.PANTHEON_PROFILE_FILE;
    try {
      const file = join(dir, 'profiles.json');
      const connections = join(dir, 'connections.json');
      const active = { connectionId: 'team', generation: 'g1', provider: 'fixture', route: 'pantheon-team', model: 'test', effort: 'high' };
      const state = JSON.stringify({ version: 1, revision: 1, profiles: { zeus: active, main: active, seneca: active },
        tracking: { team: 'tracked', pro: 'hidden' }, pending: {}, seen: [] });
      // Tracking needs only names. No model can reach the installed switch adapter.
      const inventory = JSON.stringify([
        { id: 'team', generation: 'g1', name: 'GPT Team', models: [] },
        { id: 'pro', generation: 'g1', name: 'Kimi Pro', models: [] },
      ]);
      writeFileSync(file, state, { mode: 0o600 });
      writeFileSync(connections, inventory, { mode: 0o600 });
      process.env.PANTHEON_PROFILE_FILE = file;

      const read = mock(async () => report);
      const send = mock(async () => '55');
      const plugin = new Dialogue(ctx.accountId, () => ctx.senderId, read);
      const dispatch = (raw: string, fields: Partial<Origin['message']> = {}) => {
        const voice = kind === 'voice';
        const origin: Origin = {
          account: ctx.accountId, session: ctx.sessionKey, send, effective: () => false,
          message: { chat: { type: 'private', id: 123 }, from: { id: 123 }, message_id: 1,
            ...(voice ? { voice: { file_id: 'v' } } : { text: raw }), ...fields },
          transcript: voice ? raw : undefined,
        };
        return plugin.dispatch({ ...event(voice ? '<media:audio>' : raw), [Symbol.for('pantheon.telegram.origin')]: origin }, ctx);
      };

      expect(await dispatch(text, extra)).toBeUndefined();
      expect(readFileSync(file, 'utf8')).toBe(state);
      expect(readFileSync(connections, 'utf8')).toBe(inventory);
      expect(await dispatch('Верни Kimi')).toMatchObject({ handled: true, text: expect.stringContaining('Kimi Pro') });
      expect(JSON.parse(readFileSync(file, 'utf8')).tracking.pro).toBe('tracked');
      expect(read).not.toHaveBeenCalled();
      expect(send).not.toHaveBeenCalled();
    } finally {
      if (previous === undefined) delete process.env.PANTHEON_PROFILE_FILE;
      else process.env.PANTHEON_PROFILE_FILE = previous;
      rmSync(dir, { recursive: true, force: true });
    }
  });
}

test('standalone quota aliases bypass the model and retain reset and timestamp', async () => {
  const plugin = new Dialogue('personal', () => '123', async () => report);
  for (const [i, text] of ['Лимиты', ' лимиты ', 'Лимиьы', 'лимиы', 'Kbvbns'].entries()) {
    const reply = await plugin.dispatch(event(text, String(i + 1)), ctx);
    expect(reply?.handled).toBe(true);
    expect(reply?.text).toContain('72%');
    expect(reply?.text).toContain('сброс чт 10 дек');
    expect(reply?.text).toContain('12:00');
  }
});

test('other routes and mixed requests never read limits', async () => {
  let calls = 0;
  const plugin = new Dialogue('personal', () => '123', async () => { calls++; return report; });
  for (const change of [{ senderId: '2' }, { accountId: 'x' }, { channelId: 'web' }, { conversationId: '999' }, { sessionKey: 'agent:main:main' }]) {
    expect(await plugin.dispatch(event('Лимиты'), { ...ctx, ...change })).toBeUndefined();
  }
  expect(await plugin.dispatch({ ...event('Лимиты'), isGroup: true }, ctx)).toBeUndefined();
  for (const text of ['лимиты и планы', ' /limits ', '/limits@ZeusBot', 'Что значит /limits?']) {
    expect(await plugin.dispatch(event(text), ctx)).toBeUndefined();
  }
  expect(calls).toBe(0);
});

test('preserves reset counts, redacts provider errors and coalesces duplicate updates', async () => {
  let calls = 0;
  const plugin = new Dialogue('personal', () => '123', async () => {
    calls++;
    return report + '\n\n———\n\n**Other**\nНедоступно · secret\n\n———\n\n**Сбросы**\nGPT Team — 3';
  });
  const replies = await Promise.all([plugin.dispatch(event('Лимиты'), ctx), plugin.dispatch(event('Лимиты'), ctx)]);
  expect(calls).toBe(1);
  expect(replies[0]?.text).toContain('GPT Team — 3');
  expect(replies[0]?.text).not.toContain('secret');
  expect(replies[1]).toEqual({ handled: true });
});

test('helper timeouts and diagnostics stay private', async () => {
  for (const read of [async () => { throw Error('private data'); }, async () => 'private data',
    async () => report + '\nОшибка: private data']) {
    const plugin = new Dialogue('personal', () => '123', read);
    const reply = await plugin.dispatch(event('Лимиты'), ctx);
    expect(reply?.handled).toBe(true);
    expect(reply?.text).not.toContain('private data');
  }
});
