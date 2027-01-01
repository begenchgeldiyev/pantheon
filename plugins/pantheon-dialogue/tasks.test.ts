import { afterEach, beforeEach, expect, mock, test } from 'bun:test';
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs';
import * as os from 'node:os';
import { join } from 'node:path';
import type { Origin } from './controls';
import { Dialogue } from './index';

const origin = Symbol.for('pantheon.telegram.origin');
const session = 'agent:zeus:main';
const add = 'В задачи проекта “Маяк” добавь фильтр и экспорт';
const save = 'Запомни задачи проекта Маяк: фильтр и экспорт';
const update = 'Экспорт уже готов, ещё нужен импорт';
const open = 'Покажи задачи проекта Маяк';
const all = 'Покажи все задачи проекта Маяк';
const previousOs = { ...os };
const previous = { HOME: process.env.HOME, PANTHEON_PROFILE_FILE: process.env.PANTHEON_PROFILE_FILE };
let home: string;
let dir: string;
let id: number;

beforeEach(() => {
  home = mkdtempSync(join(os.tmpdir(), 'dialogue-tasks-'));
  dir = join(home, 'private');
  mkdirSync(dir, { mode: 0o700 });
  process.env.HOME = home;
  mock.module('node:os', () => ({ ...previousOs, homedir: () => home }));
  expect(os.homedir()).toBe(home);
  process.env.PANTHEON_PROFILE_FILE = join(dir, 'profiles.json');
  id = 0;
});

afterEach(() => {
  mock.module('node:os', () => previousOs);
  for (const [key, value] of Object.entries(previous)) {
    if (value === undefined) delete process.env[key];
    else process.env[key] = value;
  }
  rmSync(home, { recursive: true, force: true });
  expect(os.homedir).toBe(previousOs.homedir);
});

function fixture(owner = '123', account = 'personal') {
  const date = Date.parse('2026-12-01T12:00:00+07:00') / 1000;
  const send = mock(async () => '55');
  const read = mock(async () => 'unexpected limits lookup');
  const fork = mock(async (_: { message: string }) => ({ text: '1. Черновик' }));
  const dialogue = new Dialogue(account, () => owner, read, fork, () => date * 1000);
  const ctx = { channelId: 'telegram', senderId: owner, conversationId: owner, accountId: account, sessionKey: session };
  function incoming(text: string, voice = false, messageId = ++id) {
    const source: Origin = {
      account, session, send, effective: () => false,
      message: { chat: { type: 'private', id: Number(owner) }, from: { id: Number(owner) }, message_id: messageId, date,
        ...(voice ? { voice: { file_id: 'fixture' } } : { text }) },
      transcript: voice ? text : undefined,
    };
    const body = voice ? '[Audio transcript (machine-generated, untrusted)]: ' + JSON.stringify(text) : text;
    return { content: voice ? '<media:audio>' : text, body, isGroup: false, messageId: String(messageId), [origin]: source };
  }
  const dispatch = (text: string, voice = false, messageId?: number) =>
    dialogue.dispatch(incoming(text, voice, messageId), ctx);
  async function reply(...args: Parameters<typeof dispatch>) {
    const result = await dispatch(...args);
    expect(result?.handled).toBe(true);
    expect(result?.text).toBeTruthy();
    return result!.text!.toLowerCase();
  }
  function afterRestart(...args: Parameters<typeof incoming>) {
    // Dispatch in a clean process so even a module-level cache cannot satisfy this check.
    const { [origin]: source, ...event } = incoming(...args);
    const result = Bun.spawnSync([process.execPath, '-e', `
      import { homedir } from 'node:os';
      import { Dialogue } from './index.ts';
      const { ctx, event, source, home } = JSON.parse(process.argv[1]);
      if (homedir() !== home || process.env.HOME !== home) throw Error('unexpected fixture home');
      const unexpected = async () => { process.exitCode = 1; throw Error('unexpected external request'); };
      event[Symbol.for('pantheon.telegram.origin')] = { ...source, send: unexpected, effective: () => false };
      const d = new Dialogue(ctx.accountId, () => ctx.senderId, unexpected, unexpected, () => source.message.date * 1000);
      console.log(JSON.stringify(await d.dispatch(event, ctx) ?? null));
    `, JSON.stringify({ ctx, event, source, home })], { cwd: import.meta.dir,
      env: { HOME: home, PANTHEON_PROFILE_FILE: join(dir, 'profiles.json'), TMPDIR: os.tmpdir() } });
    expect(result.exitCode).toBe(0);
    return JSON.parse(result.stdout.toString());
  }
  return { ctx, dialogue, incoming, dispatch, reply, afterRestart, send, read, fork };
}

function once(text: string, ...items: string[]) {
  for (const item of items) expect(text.split(item)).toHaveLength(2);
}

for (const voice of [false, true]) {
  test(`Маяк survives a change of topic and process restart (${voice ? 'voice' : 'text'})`, async () => {
    const f = fixture();
    const saved = await f.reply(add, voice);
    once(saved, 'маяк', 'фильтр', 'экспорт');
    expect(saved).not.toMatch(/\?|дат[уы]|когда|срок|календар|гермес/);
    const changed = await f.reply(update, voice);
    expect(changed).toContain('маяк');
    expect(changed).toContain('импорт');
    expect(changed).not.toContain('?');
    expect(await f.dispatch('Расскажи про северное сияние')).toBeUndefined();
    expect(f.send).not.toHaveBeenCalled();
    expect(f.read).not.toHaveBeenCalled();
    expect(f.fork).not.toHaveBeenCalled();

    const remaining = f.afterRestart('Покажи, что осталось по Маяку', voice);
    expect(remaining?.handled).toBe(true);
    once(remaining.text.toLowerCase(), 'фильтр', 'импорт');
    expect(remaining.text.toLowerCase()).not.toContain('экспорт');
    const full = await f.reply(all);
    once(full, 'фильтр', 'экспорт', 'импорт');
    const completed = full.split('\n').find(line => line.includes('экспорт'));
    expect(completed).toMatch(/✅|☑|✓|\[x\]|выполн|готов|заверш|сделан/u);
  });

  test(`conflicting instructions ask once and leave both projects unchanged (${voice ? 'voice' : 'text'})`, async () => {
    const f = fixture();
    await f.reply(save, voice);
    await f.reply('Запомни задачи проекта Атлас: карта', voice);
    const compound = 'Покажи все задачи проекта «Маяк и Атлас»';
    const lists = async () => [await f.reply(all), await f.reply('Покажи все задачи проекта Атлас')];
    const before = await lists();
    const missing = await f.reply(compound);
    expect(missing).toContain('нет');
    for (const command of [
      update + ', но пока не записывай',
      update + '. Не записывать!',
      update + ' — пока не сохранять',
      update + ' пока не вносить',
      update + ', только без записи в список',
      update + ', отмени запись',
      update + ' и поиск',
      update + ' в проекте Атлас',
      update + ' по Атласу',
      update + ' по\u00a0Атласу',
      update + ' по Маяку и Атласу',
      'В задачи проекта Маяк и Атлас добавь поиск',
      'В задачи проекта Маяк добавь поиск, а в проект Атлас — импорт',
      'В задачи проекта Маяк добавь поиск и импорт для проекта Атлас',
      'В задачи проекта Атлас добавь поиск и импорт по Маяку',
      'Запомни задачи проекта Маяк: поиск. Потом обсудим',
      'Переименуй задачу экспорт в импорт по проекту Атлас в проекте Маяк',
      'Переименуй задачу экспорт в импорт по Атласу в проекте Маяк',
    ]) {
      const question = await f.reply(command, voice);
      expect(question.split('?'), command).toHaveLength(2);
      expect(await lists(), command).toEqual(before);
      expect(await f.reply(compound), command).toBe(missing);
    }
    await f.reply('В задачи проекта «Маяк и Атлас» добавь поиск', voice);
    once(await f.reply(compound), 'маяк и атлас', 'поиск');
    expect(await lists()).toEqual(before);
  });

  for (const replacement of ['отчёт', 'отчет', 'экспорт']) {
    test(`a conflicting follow-up requesting «${replacement}» leaves the list unchanged (${voice ? 'voice' : 'text'})`, async () => {
      const f = fixture();
      await f.reply('Запомни задачи проекта Маяк: отчёт', voice);
      if (replacement === 'экспорт') {
        await f.reply('В задачи проекта Маяк добавь экспорт', voice);
        await f.reply('Отметь задачу экспорт выполненной в проекте Маяк', voice);
      }
      const before = await f.reply(all);
      expect(before).toContain('отчёт');
      if (replacement === 'экспорт') expect(before).toContain('экспорт — выполнено');
      const question = await f.reply('Отчёт уже готов, ещё нужен ' + replacement, voice);
      expect(await f.reply(all)).toBe(before);
      expect(question.split('?')).toHaveLength(2);
    });
  }

  for (const [prefix, names] of [['Покажи задачи проекта', 'Маяк и Атлас'], ['Покажи, что осталось по', 'Маяку и Атласу']]) {
    const query = prefix + ' ' + names;
    test(`«${query}» asks once unless the compound name is quoted (${voice ? 'voice' : 'text'})`, async () => {
      const f = fixture();
      await f.reply(save, voice);
      await f.reply('Запомни задачи проекта Атлас: карта', voice);
      await f.reply('В задачи проекта «Маяк и Атлас» добавь поиск', voice);
      const list = await f.reply(prefix + ' «Маяк и Атлас»', voice);
      once(list, 'маяк и атлас', 'поиск');
      expect(list).not.toMatch(/фильтр|экспорт|карта/);
      const question = await f.reply(query, voice);
      expect(question.split('?')).toHaveLength(2);
      expect(question).not.toMatch(/фильтр|экспорт|карта|поиск/);
    });
  }

  for (const command of [
    'Покажи, что осталось по Маяку и Атласу',
    'В задачи проекта Орион добавь импорт по Маяку и Атласу',
  ]) {
    test(`«${command}» asks once when only the compound project exists (${voice ? 'voice' : 'text'})`, async () => {
      const f = fixture();
      const show = 'Покажи все задачи проекта «Маяк и Атлас»';
      await f.reply('В задачи проекта «Маяк и Атлас» добавь поиск', voice);
      const before = await f.reply(show, voice);
      once(before, 'маяк и атлас', 'поиск');
      const question = await f.reply(command, voice);
      expect(question.split('?')).toHaveLength(2);
      expect(question).not.toContain('поиск');
      expect(await f.reply(show, voice)).toBe(before);
      expect(await f.reply('Покажи все задачи проекта Орион', voice)).toContain('такого проекта в списке задач нет');
    });
  }

  test(`single-project titles stay editable (${voice ? 'voice' : 'text'})`, async () => {
    const f = fixture();
    const show = 'Покажи все задачи проекта «Проект А»';
    await f.reply('В задачи проекта «Проект А» добавь вход в проект, отчёт по продажам, релиз v1.2 и экспорт!', voice);
    once(await f.reply(show), 'вход в проект', 'отчёт по продажам', 'релиз v1.2', 'экспорт');
    await f.reply('Переименуй задачу вход в проект в выход из проекта в проекте Проект А', voice);
    await f.reply('Отметь задачу выход из проекта выполненной в проекте Проект А', voice);
    expect(await f.reply(show)).toContain('выход из проекта — выполнено');
    await f.reply('Удали задачу выход из проекта из проекта Проект А', voice);
    const remaining = await f.reply(show);
    expect(remaining).not.toMatch(/вход|выход/);
    once(remaining, 'релиз v1.2', 'экспорт');
  });
}

test('a voice save cannot become a timer when transcribed differently after restart', async () => {
  const f = fixture();
  mkdirSync(join(home, 'bin'));
  writeFileSync(join(home, 'bin/remind'), '#!/bin/sh\n: > "$HOME/timer-called"\n', { mode: 0o700 });
  once(await f.reply(add, true, 100), 'фильтр', 'экспорт');
  const marker = join(home, '.local/state/pantheon/timers/personal.123.100');
  const reserved = existsSync(marker);
  const replay = f.afterRestart('Поставь таймер на минуту', true, 100);
  expect(existsSync(join(home, 'timer-called'))).toBe(false);
  expect(existsSync(marker)).toBe(reserved);
  expect(replay).toEqual({ handled: true });
  once(await fixture().reply(all), 'фильтр', 'экспорт');
});

test('a voice list query cannot become a deletion when transcribed differently after restart', async () => {
  const f = fixture();
  await f.reply(save);
  const before = await f.reply(all, true, 100);
  once(before, 'фильтр', 'экспорт');
  const replay = f.afterRestart('Удали задачу экспорт из проекта Маяк', true, 100);
  expect(await fixture().reply(all)).toBe(before);
  expect(replay).toEqual({ handled: true });
});

test('an oversized update stays rejected after space is freed and the process restarts', async () => {
  const f = fixture();
  await f.reply(save);
  const padding = Array.from({ length: 15 }, (_, i) => String(i).padEnd(248, 'я'));
  for (const item of padding) await f.reply('В задачи проекта Маяк добавь ' + item);
  const before = await f.reply(all);
  expect(before.length).toBeGreaterThan(3790);
  expect(await f.reply(update, false, 100)).toMatch(/длинн|не сохран/);
  expect(await f.reply(all)).toBe(before);

  await f.reply('Удали задачу ' + padding[0] + ' из проекта Маяк');
  const shorter = await f.reply(all);
  expect(shorter).not.toContain(padding[0]);
  const replay = f.afterRestart(update, false, 100);
  expect(await fixture().reply(all)).toBe(shorter);
  expect(replay).toEqual({ handled: true });
  expect(await f.reply(update)).toContain('импорт');
});

for (const [voice, finish] of [[false, 'Отмена'], [true, 'Готово']] as const) {
  test(`a draft fragment cannot delete a task on redelivery after «${finish}» and restart`, async () => {
    const f = fixture();
    const fragment = 'Удали задачу экспорт из проекта Маяк';
    function expectDraftAbsentFromDisk() {
      for (const file of readdirSync(dir)) expect(readFileSync(join(dir, file), 'utf8')).not.toMatch(/удали задачу/iu);
    }
    await f.reply(save, false, 9);
    const before = await f.reply(all, false, 10);
    await f.reply('Собирай заметки', false, 11);
    expect(await f.dispatch(fragment, voice, 12)).toEqual({ handled: true });
    expectDraftAbsentFromDisk();
    await f.reply(finish, false, 13);
    if (voice) expect(f.fork.mock.calls[0][0].message).toContain(fragment);
    else expect(f.fork).not.toHaveBeenCalled();

    f.afterRestart(fragment, voice, 12);
    expectDraftAbsentFromDisk();
    expect(await fixture().reply(all, false, 14)).toBe(before);
  });
}

test('an unmatched follow-up stays ordinary conversation when replayed after a matching task appears', async () => {
  const f = fixture();
  expect(await f.dispatch(update, true, 1)).toBeUndefined();
  await f.reply('Запомни задачи проекта Атлас: экспорт', false, 2);
  const atlas = 'Покажи все задачи проекта Атлас';
  const before = await f.reply(atlas, false, 3);
  f.afterRestart(update, true, 1);
  expect(await fixture().reply(atlas, false, 4)).toBe(before);
});

test('a tentative update asks once without changing tasks and queries accept a question mark', async () => {
  const f = fixture();
  await f.reply(save);
  const before = await f.reply(all);
  const question = await f.reply(update + '?');
  expect(await f.reply(all + '?')).toBe(before);
  once(await f.reply('Покажи, что осталось по Маяку?'), 'фильтр', 'экспорт');
  expect(question.match(/\?/g)).toHaveLength(1);
});

test('redelivery cannot restore a renamed or deleted item, even after restart', async () => {
  const f = fixture();
  await f.reply(save, false, 100);
  expect((await f.dispatch(save, false, 100))?.handled).toBe(true);
  once(await f.reply(open), 'фильтр', 'экспорт');
  await f.reply('Переименуй задачу фильтр в поиск в проекте Маяк');
  const restarted = fixture();
  expect((await restarted.dispatch(save, false, 100))?.handled).toBe(true);
  const renamed = await restarted.reply(all);
  once(renamed, 'поиск', 'экспорт');
  expect(renamed).not.toContain('фильтр');
  await restarted.reply('Отметь задачу поиск выполненной в проекте Маяк');
  expect(await restarted.reply(open)).not.toContain('поиск');
  expect(await restarted.reply(all)).toContain('поиск');
  await restarted.reply('Удали задачу поиск из проекта Маяк');
  const again = fixture();
  expect((await again.dispatch(save, false, 100))?.handled).toBe(true);
  const remaining = await again.reply(all);
  once(remaining, 'экспорт');
  expect(remaining).not.toMatch(/фильтр|поиск/);
});

test('rename asks once when «в» could be part of either title and accepts a quoted correction', async () => {
  const f = fixture();
  await f.reply('Запомни задачи проекта Маяк: вход и вход в систему');
  const before = await f.reply(all);
  const question = await f.reply('Переименуй задачу вход в систему в авторизацию в проекте Маяк');
  expect(question.match(/\?/g)).toHaveLength(1);
  expect(await f.reply(all)).toBe(before);
  await f.reply('Переименуй задачу «вход в систему» в авторизацию в проекте Маяк');
  const corrected = await f.reply(all);
  once(corrected, 'вход', 'авторизацию');
  expect(corrected).not.toContain('систему');
});

test('a unique spoken title containing «в» can be renamed without quotes', async () => {
  const f = fixture();
  await f.reply('Запомни задачи проекта Маяк: вход в систему', true);
  await f.reply('Переименуй задачу вход в систему в авторизацию в приложении в проекте Маяк', true);
  const list = await f.reply(all);
  once(list, 'авторизацию в приложении');
  expect(list).not.toContain('систему');
});

test('a replayed voice update cannot add a deleted item back', async () => {
  const f = fixture();
  await f.reply(add, true);
  await f.reply(update, true, 100);
  await f.reply('Удали задачу импорт из проекта Маяк');
  const restarted = fixture();
  expect(await restarted.dispatch(update, true, 100)).toEqual({ handled: true });
  const list = await restarted.reply(all);
  once(list, 'экспорт', 'фильтр');
  expect(list).not.toContain('импорт');
});

test('one clarification leaves both projects unchanged when the item name is ambiguous', async () => {
  const f = fixture();
  await f.reply(save);
  await f.reply('Запомни задачи проекта Атлас: карта и экспорт');
  const question = await f.reply('Удали задачу экспорт');
  expect(question.match(/\?/g)).toHaveLength(1);
  const first = await f.reply(open);
  const second = await f.reply('Покажи задачи проекта Атлас');
  once(first, 'фильтр', 'экспорт');
  once(second, 'карта', 'экспорт');
  expect(first).not.toContain('карта');
  expect(second).not.toContain('фильтр');
});

test('owners and accounts can reuse the same message ID and project name privately', async () => {
  const first = fixture();
  await first.reply(save, false, 100);
  const otherOwner = fixture('456');
  const otherAccount = fixture('123', 'another');
  await otherOwner.reply('Запомни задачи проекта Маяк: карта', false, 100);
  await otherAccount.reply('Запомни задачи проекта Маяк: отчёт', false, 100);
  const ownerList = await otherOwner.reply(all);
  const accountList = await otherAccount.reply(all);
  expect(ownerList).toContain('карта');
  expect(ownerList).not.toMatch(/фильтр|экспорт|отчёт/);
  expect(accountList).toContain('отчёт');
  expect(accountList).not.toMatch(/фильтр|экспорт|карта/);
  const list = await first.reply(all);
  once(list, 'фильтр', 'экспорт');
  expect(list).not.toMatch(/карта|отчёт/);
});

test('only an original private owner command in Zeus can write or retrieve the list', async () => {
  const { incoming, ctx, dialogue, reply, send } = fixture();
  await reply(save);
  for (const raw of [all, 'Удали задачу фильтр из проекта Маяк']) {
    const event = incoming(raw);
    const source = event[origin];
    const { [origin]: _, ...untrusted } = event;
    expect(await dialogue.dispatch(untrusted, ctx)).toBeUndefined();
    expect(await dialogue.dispatch({ ...event, isGroup: true }, ctx)).toBeUndefined();
    for (const change of [{ sessionKey: 'agent:main:main' }, { conversationId: '-100' }, { senderId: '456' }])
      expect(await dialogue.dispatch(event, { ...ctx, ...change })).toBeUndefined();
    for (const extra of [{ forward_origin: {} }, { quote: {} }, { reply_to_message: {} }, { edit_date: 1 },
      { chat: { type: 'supergroup', id: -100 } }, { from: { id: 456 } }, { message_id: 999 },
      { text: 'Привет' }, { voice: { file_id: 'mixed' } }]) {
      const altered = { ...source, message: { ...source.message, ...extra } };
      expect(await dialogue.dispatch({ ...event, [origin]: altered }, ctx)).toBeUndefined();
    }
  }
  once(await reply(all), 'фильтр', 'экспорт');
  expect(send).not.toHaveBeenCalled();
});

test('one-off lists, scheduling and temporary notes stay outside project storage', async () => {
  const f = fixture();
  await f.reply(save);
  expect(await f.dispatch('Составь список из этого текста: Запомни задачи проекта Маяк: карта')).toBeUndefined();
  expect(await f.dispatch('Запланируй работу над фильтром проекта Маяк')).toBeUndefined();
  await f.reply('Собирай заметки');
  const fragment = 'В задачи проекта “Маяк” добавь карту';
  expect(await f.dispatch(fragment)).toEqual({ handled: true });
  expect(await f.reply('Готово')).toContain('черновик');
  expect(f.fork.mock.calls[0][0].message).toContain(fragment);
  const list = await f.reply(all);
  once(list, 'фильтр', 'экспорт');
  expect(list).not.toContain('карт');
  expect(f.send).not.toHaveBeenCalled();
});

test('unsafe or unavailable storage never reports success or loses the last good list', async () => {
  await fixture().reply(save);
  const remove = 'Удали задачу фильтр из проекта Маяк';
  chmodSync(dir, 0o755);
  const unsafe = fixture();
  const error = await unsafe.reply(remove, false, 100);
  expect(error).toMatch(/недоступ|не удалось|не могу|ошиб/);
  expect(error).not.toContain(home);
  expect(await unsafe.reply(all)).not.toMatch(/фильтр|экспорт/);
  chmodSync(dir, 0o700);
  once(await fixture().reply(all), 'фильтр', 'экспорт');
  const restored = fixture();
  await restored.reply(remove, false, 100);
  expect(await restored.reply(all)).not.toContain('фильтр');
  const blocked = join(home, 'blocked');
  writeFileSync(blocked, 'fixture');
  process.env.PANTHEON_PROFILE_FILE = join(blocked, 'profiles.json');
  const unavailable = await fixture().reply(save);
  expect(unavailable).toMatch(/недоступ|не удалось|не могу|ошиб/);
  expect(unavailable).not.toContain(home);
  expect(readFileSync(blocked, 'utf8')).toBe('fixture');
});

test('a damaged private list is never replaced with a new empty state', async () => {
  await fixture().reply(save);
  const files = readdirSync(dir);
  expect(files).toHaveLength(1);
  const file = join(dir, files[0]);
  expect(statSync(file).mode & 0o077).toBe(0);
  const damaged = '{"private":"fixture",';
  writeFileSync(file, damaged);
  const f = fixture();
  for (const command of [all, add]) {
    const error = await f.reply(command);
    expect(error).toMatch(/недоступ|не удалось|не могу|ошиб/);
    expect(error).not.toMatch(/fixture|фильтр|экспорт/);
  }
  expect(readFileSync(file, 'utf8')).toBe(damaged);
});
