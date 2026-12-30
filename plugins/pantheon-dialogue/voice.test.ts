import { afterEach, beforeEach, expect, mock, test } from 'bun:test';
import { chmodSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, symlinkSync, writeFileSync } from 'node:fs';
import * as os from 'node:os';
import { homedir, tmpdir } from 'node:os';
import { join } from 'node:path';
import plugin, { type Dialogue } from './index';

const origin = Symbol.for('pantheon.telegram.origin');
const formatter = Symbol.for('pantheon.telegram.reply-format');
const callback = Symbol.for('pantheon.telegram.callback');
const route = 'agent:zeus:main';
const voice = 'Дальше отвечай голосом';
const status = 'Какой режим ответов сейчас выбран?';
const replay = 'Теперь эти же слова текстом';
const once = 'Озвучь только это сообщение целиком';
const reset = 'Вернись к текстовым ответам';
const previousOs = { ...os };
const profile = process.env.PANTHEON_PROFILE_FILE;
let home: string, ownerFile: string, stateDir: string;

beforeEach(() => {
  home = mkdtempSync(join(tmpdir(), 'dialogue-'));
  mock.module('node:os', () => ({ ...previousOs, homedir: () => home }));
  expect(homedir()).toBe(home);
  delete process.env.PANTHEON_PROFILE_FILE;
  ownerFile = join(home, 'bin/remind-impl/owner-chat');
  stateDir = join(home, '.local/state/pantheon/dialogue');
  mkdirSync(join(home, 'bin/remind-impl'), { recursive: true });
  writeFileSync(ownerFile, '123\n', { mode: 0o600 });
});
afterEach(() => {
  mock.module('node:os', () => previousOs);
  if (profile === undefined) delete process.env.PANTHEON_PROFILE_FILE;
  else process.env.PANTHEON_PROFILE_FILE = profile;
  for (const key of [formatter, callback]) Reflect.deleteProperty(globalThis, key);
  rmSync(home, { recursive: true });
});

function fixture(account = 'personal') {
  const audioPath = join(home, 'speech.ogg');
  writeFileSync(audioPath, 'OggS simulated voice note');
  const ok = { success: true, voiceCompatible: true, audioAsVoice: true, target: 'voice-note', audioPath };
  const audio = { mediaUrl: audioPath, audioAsVoice: true };
  const calls: { text: string; channel: string; disableFallback: boolean }[] = [];
  const notes: string[] = [];
  let synthesize = async (): Promise<unknown> => ok;
  let dispatch!: Dialogue['dispatch'];
  let format!: Dialogue['format'];
  let chat = '123';
  function restart() {
    plugin.register({
      pluginConfig: { account }, config: {},
      on(name: string, hook: Dialogue['dispatch']) {
        expect(name).toBe('before_dispatch');
        dispatch = hook;
      },
      runtime: {
        tts: { textToSpeech(request: typeof calls[number]) { calls.push(request); return synthesize(); } },
        subagent: { async forkSession({ message }: { message: string }) { notes.push(message); return { text: '1. Список' }; } },
      },
    } as Parameters<typeof plugin.register>[0]);
    format = Reflect.get(globalThis, formatter);
  }
  restart();
  function inbound(text: string, id: number, extra = {}) {
    const message = { message_id: id, chat: { type: 'private', id: Number(chat) }, from: { id: Number(chat) }, text, ...extra };
    const event = { content: text, messageId: String(id), isGroup: false, [origin]: { account, session: route, message } };
    const ctx = { channelId: 'telegram', accountId: account, conversationId: chat, senderId: chat, sessionKey: route };
    return { event, ctx };
  }
  const send = (text: string, id: number, extra = {}) => {
    const { event, ctx } = inbound(text, id, extra);
    return dispatch(event, ctx);
  };
  const reply = (text: string, id?: number, session = route) =>
    format({ text, account, chat, session, messageId: id === undefined ? undefined : String(id) });
  async function plain(text: string, id: number) {
    const result = await send(text, id);
    expect(result?.handled).toBe(true);
    expect(result?.text).toBeTruthy();
    const formatted = await reply(result!.text!, id);
    if (!formatted) return result!.text!;
    expect(formatted.text).toBeTruthy();
    return formatted.text!;
  }
  return { ok, audio, calls, notes, send, reply, plain, restart, inbound,
    get dispatch() { return dispatch; }, get format() { return format; },
    setOwner(id: string) { chat = id; writeFileSync(ownerFile, id); },
    speech(fn: typeof synthesize) { synthesize = fn; } };
}

test('registered hooks select voice, reuse the exact final words across status and return to text', async () => {
  const f = fixture();
  expect(await f.plain('Какой режим ответов?', 1)).toContain('текстом');
  expect(await f.plain(voice, 2)).toContain('голосом');
  expect(await f.send('Назови пять предметов', 3)).toBeUndefined();
  const words = 'Стол,  стул,\nчашка, ключ и ёлка.';
  expect(await f.reply(words, 3)).toEqual(f.audio);
  expect(f.calls).toHaveLength(1);
  expect(f.calls[0]).toMatchObject({ text: words, channel: 'telegram', disableFallback: true, accountId: 'personal', agentId: 'zeus' });
  expect(await f.plain(status, 4)).toBe('Выбран режим ответов голосом.');
  expect(await f.plain(replay, 5)).toBe(words);
  expect(await f.plain(reset, 6)).toContain('текстом');
  expect(await f.reply('следующий ответ', 7)).toBeUndefined();
  expect(f.calls).toHaveLength(1);
});

test('private state survives restart, never persists answers and rejects duplicate requests', async () => {
  const f = fixture();
  await f.plain(voice, 1);
  await f.reply('секрет', 2);
  const file = join(stateDir, 'personal.123.json');
  expect(statSync(stateDir).mode & 0o777).toBe(0o700);
  expect(statSync(file).mode & 0o777).toBe(0o600);
  expect(readFileSync(file, 'utf8')).not.toContain('секрет');
  f.restart();
  expect(await f.plain(status, 3)).toContain('голосом');
  expect(await f.plain(replay, 4)).toContain('Нет предыдущего');
  await f.plain(reset, 5);
  f.restart();
  expect(await f.send(voice, 1)).toEqual({ handled: true });
  expect(await f.plain(status, 6)).toContain('текстом');
  chmodSync(file, 0o644);
  expect(await f.plain(voice, 7)).toContain('Не удалось');
  expect(await f.plain(status, 8)).toContain('Не удалось');
});

test('one-shot requests select body, Reply or last answer only for their own ID', async () => {
  const f = fixture();
  expect(await f.plain(once, 1)).toContain('Пришли текст');
  const words = 'раз\nдва  три';
  await f.reply(words, 2);
  const last = await f.send(once, 3);
  expect(last?.handled).toBe(true);
  expect(last?.text).not.toContain(words);
  expect(await f.reply('другое', 4)).toBeUndefined();
  expect(await f.reply(last!.text!, 3)).toEqual(f.audio);
  const target = { message_id: 25, chat: { type: 'private', id: 123 }, from: { id: 999, is_bot: true }, text: voice };
  const extra = { reply_to_message: target };
  const selected = await f.send(once, 5, extra);
  expect(selected?.text).not.toContain(voice);
  expect(await f.reply(selected!.text!, 5)).toEqual(f.audio);
  expect(await f.send(voice, 6, extra)).toBeUndefined();
  expect((await f.send(once, 7, { reply_to_message: { ...target, text: undefined } }))?.text).toContain('Пришли текст');
  expect((await f.send(once, 8, { reply_to_message: { ...target, chat: { type: 'supergroup', id: -123 } } }))?.text).toContain('Пришли текст');
  const body = 'Начало\n' + 'слово '.repeat(1000) + '\nконец.';
  const request = once + ': ' + body;
  const [first, duplicate] = await Promise.all([f.send(request, 9), f.send(request, 9)]);
  expect(duplicate).toEqual({ handled: true });
  expect(first?.text).not.toContain(body);
  expect(await Promise.all([f.reply(first!.text!, 9), f.reply(first!.text!, 9)])).toEqual([f.audio, undefined]);
  expect(f.calls.map(c => c.text)).toEqual([words, voice, body]);
  expect(await f.plain(status, 10)).toContain('текстом');
  f.restart();
  expect(await f.send(request, 9)).toEqual({ handled: true });
  expect(await f.reply('следующий ответ', 11)).toBeUndefined();
});

test('selected words bypass normalization once, while genuine silence stays silent', async () => {
  const f = fixture();
  const words = 'Точный ответ.\nHEARTBEAT_OK';
  await f.reply(words, undefined, 'agent:seneca:main');
  const first = await f.send(once + ': NO_REPLY', 1);
  const second = await f.send(once + ': HEARTBEAT_OK', 2);
  expect(readFileSync(join(stateDir, 'personal.123.json'), 'utf8')).not.toContain('HEARTBEAT_OK');
  for (const text of ['NO_REPLY', 'REPLY_SKIP', 'ANNOUNCE_SKIP', 'HEARTBEAT_OK'])
    expect(await f.reply(text, 1)).toBeUndefined();
  expect(await f.reply(second!.text!, 2)).toEqual(f.audio);
  expect(await f.reply(first!.text!, 1)).toEqual(f.audio);
  expect(await f.reply(first!.text!, 1)).toBeUndefined();
  expect(await f.plain(replay, 3)).toBe(words);
  expect(f.calls.map(c => c.text)).toEqual(['HEARTBEAT_OK', 'NO_REPLY']);
  expect(await f.plain(status, 4)).toContain('текстом');
});

test('only trusted current original owner instructions can choose a format', async () => {
  const f = fixture();
  for (const extra of [{ forward_origin: {} }, { forward_from: {} }, { is_topic_message: true }, { quote: { text: voice } }, { via_bot: {} }, { edit_date: 1 },
    { entities: [{ type: 'blockquote' }] }, { from: { id: 456 } }, { from: { id: 123, is_bot: true } },
    { message_thread_id: 4 }, { chat: { type: 'supergroup', id: -123 } }, { caption: voice, text: undefined }]) {
    expect(await f.send(voice, 1, extra)).toBeUndefined();
    expect(await f.send(once, 1, { ...extra, reply_to_message: { text: voice } })).toBeUndefined();
  }
  const { event, ctx } = f.inbound(voice, 2);
  for (const change of [{ accountId: 'other' }, { channelId: 'web' }, { senderId: '456' },
    { conversationId: '456' }, { sessionKey: 'agent:hestia:telegram:group:-123:topic:4' }])
    expect(await f.dispatch(event, { ...ctx, ...change })).toBeUndefined();
  for (const change of [{ isGroup: true }, { messageId: '8' }, { accountId: 'other' }, { conversationId: '-123' }, { [origin]: undefined },
    { [origin]: { ...event[origin], account: 'other' } }, { [origin]: { ...event[origin], session: 'agent:seneca:main' } }])
    expect(await f.dispatch({ ...event, ...change }, ctx)).toBeUndefined();
  for (const text of ['/voice', 'Скажи «Дальше отвечай голосом»', voice + ' и покажи лимиты'])
    expect(await f.send(text, 3)).toBeUndefined();
  expect(await f.plain(status, 4)).toContain('текстом');
});

test('only original input may authorize speech and an oversized answer clears stale replay material', async () => {
  const f = fixture();
  const { event, ctx } = f.inbound(voice, 1, { text: 'обычный вопрос' });
  expect(await f.dispatch(event, ctx)).toBeUndefined();
  const audio = f.inbound('<media:audio>', 2, { text: undefined, voice: { file_id: 'fixture' } });
  const transcribed = { ...audio.event, [origin]: { ...audio.event[origin], transcript: voice } };
  expect((await f.dispatch(transcribed, audio.ctx))?.text).toContain('голосом');
  await f.plain(reset, 3);
  await f.reply('предыдущий', 4);
  await f.reply('я'.repeat(65537), 5);
  expect(await f.plain(replay, 6)).toContain('Нет предыдущего');
  expect(await f.plain(once, 7)).toContain('Пришли текст');
  expect(f.calls).toHaveLength(0);
});

test('notes, quota and profile controls stay plain and do not become replay material', async () => {
  const f = fixture();
  await f.plain(voice, 1);
  await f.reply('до заметок', 2);
  await f.plain('Собирай заметки', 3);
  expect(await f.send(reset, 4)).toEqual({ handled: true });
  expect(await f.send(once, 5)).toEqual({ handled: true });
  expect(await f.plain('Готово', 6)).toBe('1. Список');
  expect(f.notes[0]).toEndWith(JSON.stringify([reset, once]));
  await f.plain('Лимиты', 7);
  process.env.PANTHEON_PROFILE_FILE = join(home, 'missing.json');
  await f.plain('Модели', 8);
  expect(await f.plain(status, 9)).toContain('голосом');
  expect(await f.plain(replay, 10)).toBe('до заметок');
  expect(f.calls).toHaveLength(1);
});

test('direct specialist answers share owner DM mode and replay, isolated from other accounts, owners and topics', async () => {
  const f = fixture();
  await f.plain(voice, 1);
  for (const id of ['main', 'seneca']) {
    expect(await f.reply('ответ ' + id, undefined, 'agent:' + id + ':main')).toEqual(f.audio);
    expect(f.calls.at(-1)).toMatchObject({ agentId: id });
  }
  for (const change of [{ chat: '-123' }, { chat: '456' }, { account: 'other' },
    { session: 'agent:hestia:main' }, { session: 'agent:zeus:telegram:group:-123:topic:4' }, { text: 'NO_REPLY' }])
    expect(await f.format({ account: 'personal', chat: '123', session: route, text: 'чужой', ...change })).toBeUndefined();
  expect(await f.plain(replay, 2)).toBe('ответ seneca');
  expect(f.calls).toHaveLength(2);
  f.setOwner('456');
  expect(await f.plain(status, 1)).toContain('текстом');
  expect(await f.plain(replay, 2)).toContain('Нет предыдущего');
  f.setOwner('123');
  expect(await f.plain(replay, 3)).toContain('Нет предыдущего');
  const other = fixture('other');
  expect(await other.plain(status, 1)).toContain('текстом');
  expect(await other.plain(replay, 2)).toContain('Нет предыдущего');
});

test('one pre-send fallback retains the full text, suppresses diagnostics and reports the exact SDK limit', async () => {
  const f = fixture();
  await f.plain(voice, 1);
  const empty = join(home, 'empty.ogg'), bad = join(home, 'bad.ogg'), link = join(home, 'symlink.ogg');
  writeFileSync(empty, '');
  writeFileSync(bad, 'not audio');
  symlinkSync(f.ok.audioPath, link);
  const failures = [{ success: false, error: 'secret' }, { success: undefined }, { voiceCompatible: false },
    { audioAsVoice: false }, { target: 'audio-file' }, { audioPath: undefined }, { audioPath: home },
    { audioPath: home + '/missing' }, { audioPath: empty }, { audioPath: bad }, { audioPath: link }];
  const text = 'Важный текст.';
  for (const [i, failure] of failures.entries()) {
    f.speech(async () => ({ ...f.ok, ...failure }));
    expect(await f.reply(text, i + 2)).toEqual({ text: text + '\n\nНе удалось озвучить ответ. Оставляю текст.' });
  }
  f.speech(async () => { throw Error('secret'); });
  expect(await f.reply(text, 15)).toEqual({ text: text + '\n\nНе удалось озвучить ответ. Оставляю текст.' });
  expect(await f.plain(replay, 16)).toBe(text);
  const long = 'абвг'.repeat(1500);
  f.speech(async () => ({ success: false, error: 'Text too long (6000 chars, max 4096)' }));
  expect(await f.reply(long, 17)).toEqual({ text: long + '\n\nДля озвучки допустимо до 4096 символов. Текст оставлен целиком.' });
  expect(f.calls.at(-1)?.text).toBe(long);
  expect(f.calls).toHaveLength(failures.length + 2);
  expect(await f.plain(status, 18)).toBe('Выбран режим ответов голосом.');
});
