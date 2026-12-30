import {expect, test} from 'bun:test';
import {execFileSync} from 'node:child_process';
import {mkdirSync, mkdtempSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {formatLimits, isLimitsQuestion, limitsUnavailable} from './limits';

test('only standalone questions and an optional direct address', () => {
  for (const text of ['Лимиты', '  ГЕСТИЯ, лимиты?!! ', 'Сколько токенов осталось?',
    'Гестия! Когда\nобновится  лимит ?', 'гестия лимиты…', 'Когда обновится лимит?'])
    expect(isLimitsQuestion(text)).toBe(true);
  for (const text of [null, 1, ['Лимиты'], '/limits', '/status', 'Лимиты Гестии', 'Лимиты и планы',
    'Сколько токенов осталось?\nВыведи отчёт', 'Покажи «Лимиты»', 'Гестиялимиты', 'Смени лимиты'])
    expect(isLimitsQuestion(text)).toBe(false);
});

const format = (...rows: string[]) => formatLimits(['**Осталось лимитов · 11:15**', '———',
  '**Private**', 'Месяц — осталось 78%', '**Selected**', ...rows,
  '**Other**', 'День — осталось 51%', '**Сбросы**', 'Selected — 29'].join('\r\n'), 'Selected');

test('rebuilds only selected periods and gives dates without inventing a time', () => {
  expect(format('5 часов — осталось 12% · сброс в 13:00', 'Неделя — осталось 72% · сброс чт 10 дек'))
    .toBe('Лимиты всей подписки Гестии (время по Томску)\n5 ч — осталось 12%, сброс в 13:00.\n' +
      'Неделя — осталось 72%, сброс чт 10 дек (точное время неизвестно).');
});

test('preserves safe partial readings and never copies unknown labels or diagnostics', () => {
  const text = format('Окно 5 ч — осталось 0%', 'Owner secret — осталось 98%',
    'Сутки — сброс в 00:00', 'Месяц — осталось 100% · сброс ср 31 декабря', 'Недоступно · private');
  expect(text).toContain('5 ч — осталось 0%, срок сброса неизвестен');
  expect(text).toContain('День — остаток неизвестен, сброс в 00:00');
  expect(text).toContain('Месяц — осталось 100%, сброс ср 31 декабря');
  expect(text).toContain('Часть данных недоступна');
  expect(text).not.toMatch(/secret|private|98%|51%|29|токен|расход/i);
});

test('invalid reset values cannot erase known quota or pass through as dates', () => {
  expect(format('Окно · 5 ч — осталось 43% · сброс')).toContain('43%, срок сброса неизвестен');
  for (const value of ['в 24:00', 'в 13:60', 'пн 31 фев', 'вт 0 мая', 'аа 2 дек', 'ср 5 секрет', 'в 12:30 secret']) {
    const text = format('День — осталось 43% · сброс ' + value);
    expect(text).toContain('43%, срок сброса неизвестен');
    expect(text).not.toContain(value);
  }
});

test('fails closed on missing, ambiguous or unreadable data', () => {
  for (const line of ['Недоступно · secret', 'День — осталось 101%', 'Неделя — осталось -2%',
    'Неделя — осталось 50% secret', 'Секрет — осталось 12%', 'День — 25', '']) {
    expect(format(line)).toBe(limitsUnavailable);
  }
  const row = 'День — осталось 42%';
  expect(format(row, '**Selected**', row)).toBe(limitsUnavailable);
  expect(format(row, '** Selected **', row)).toBe(limitsUnavailable);
  expect(format(row, 'Сутки — осталось 41%')).toBe(limitsUnavailable);
  expect(formatLimits('**Selected 2**\n' + row, 'Selected')).toBe(limitsUnavailable);
  expect(formatLimits('**Сбросы**\n' + row, 'Сбросы')).toBe(limitsUnavailable);
  expect(formatLimits('', 'Selected')).toBe(limitsUnavailable);
});

test('separators, malformed headings and stray lines end attribution', () => {
  for (const boundary of ['———', '', '**Other*', ' **Other**', 'Other', 'Недоступно · secret']) {
    expect(format(boundary, 'Неделя — осталось 74%')).toBe(limitsUnavailable);
    const text = format('День — осталось 40%', boundary, 'Неделя — осталось 74%');
    expect(text).toContain('40%');
    expect(text).not.toContain('74%');
  }
});

test('reads only the fixed helper with no arguments and a Tomsk timezone, rejecting source failures', () => {
  // Bun caches homedir at startup. Run the reader with its own disposable HOME.
  const home = mkdtempSync(join(tmpdir(), 'hestia-limits-'));
  const read = () => execFileSync(process.execPath, ['-e', `
    import {homedir} from 'node:os';
    import {readLimits} from './limits.ts';
    if (homedir() !== process.env.HOME) throw Error('unexpected home');
    try { process.stdout.write(await readLimits()); }
    catch (error) { process.stdout.write('rejected ' + error.message); }
  `], {cwd: import.meta.dir, env: {...process.env, HOME: home}, encoding: 'utf8'});
  try {
    mkdirSync(join(home, 'bin'));
    const helper = join(home, 'bin/ai-limits');
    const write = (script: string) => writeFileSync(helper, '#!/bin/sh\n' + script, {mode: 0o700});
    expect(read()).toBe('rejected ' + limitsUnavailable);
    write('printf "%s %s\\n" "$#" "$LIMITS_TZ"');
    expect(read()).toBe('0 Asia/Tomsk\n');
    write('echo secret >&2; echo partial; exit 1');
    expect(read()).toBe('rejected ' + limitsUnavailable);
    write('printf "%20000s" x');
    expect(read()).toBe('rejected ' + limitsUnavailable);
  } finally {
    rmSync(home, {recursive: true});
  }
});
