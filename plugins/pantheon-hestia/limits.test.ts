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
  for (const boundary of ['———', '  ─── ', '', '   ', '**Other*', ' **Other**', ' **Other — осталось 99%',
    'Other', 'Unexpected · secret', '**Сбросы**']) {
    expect(format(boundary, 'Неделя — осталось 74%')).toBe(limitsUnavailable);
    const text = format('День — осталось 40%', boundary, 'Неделя — осталось 74%');
    expect(text).toContain('40%');
    expect(text).not.toContain('74%');
  }
});

const report = (...subscriptions: unknown[]) => JSON.stringify({version: 1, subscriptions});
const json = (...periods: unknown[]) => formatLimits(report(
  {name: ' OWNER   Private ', periods, resets: 941, error: 'secret'},
  {name: 'Other', periods: [{period: 'monthly', remaining: 78}]}), 'Owner Private');

test('v1 renders only known readings, converting instants across midnight and marking cache', () => {
  const text = json(
    {period: 'weekly', remaining: 83.5, reset: '2026-12-10T19:45:00Z', source: 'fresh'},
    {period: '5h', remaining: 11, observedAt: '2026-12-10T22:05:00+05:00', source: 'cached'},
    {period: 'День', remaining: 98, reset: '2026-12-17', source: 'failed'},
    {period: 'private label', remaining: 94});
  expect(text).toContain('по Томску');
  expect(text).toContain('Неделя — осталось 83.5%, сброс 11.12.2026 02:45');
  expect(text).toMatch(/5 ч — осталось 11%.*кеш.*11\.12\.2026 00:05/);
  expect(text).toContain('Часть данных недоступна');
  expect(text).not.toMatch(/98%|94%|78%|941|17\.12|День|owner|private|other|secret|fresh|failed/i);
});

test('v1 validates dates, offsets and percentages independently', () => {
  const text = json(null, {period: 'daily', reset: '2028-02-29', source: 'secret'},
    {period: 'monthly', remaining: 0, reset: '2027-02-29T11:00Z'},
    {period: '7 дней', remaining: 100, reset: '2027-02-21T11:00', observedAt: '2027-02-21'});
  expect(text).toContain('День — остаток неизвестен, сброс 29.02.2028 (точное время неизвестно)');
  expect(text).toContain('Месяц — осталось 0%, срок сброса неизвестен');
  expect(text).toContain('Неделя — осталось 100%, срок сброса неизвестен');
  expect(text).not.toMatch(/secret|2027|\d\d:\d\d/i);
  for (const remaining of ['8%', '73', null, [], true, -0.1, 100.1]) {
    expect(json({period: '5h', remaining})).toBe(limitsUnavailable);
  }
});

test('both formats reject normalized duplicate blocks, even when one has no periods', () => {
  const plan = {name: 'Owner Private', periods: [{period: 'weekly', remaining: 83}]};
  const legacy = '**Осталось лимитов · 11:15**\n** owner   PRIVATE **\nНеделя — осталось 83%';
  expect(formatLimits(legacy, plan.name)).toContain('83%');
  for (const raw of [report(plan, {name: '  OWNER   PRIVATE '}), legacy + '\n**Owner Private**',
    report({name: plan.name, periods: {}}), report(plan).slice(0, -1), report(plan).replace('"version":1', '"version":2'),
    '{\n' + legacy, report(plan) + ' '.repeat(16384)])
    expect(formatLimits(raw, plan.name)).toBe(limitsUnavailable);
});

test('duplicate aliases suppress only their own period, even for failed or empty rows', () => {
  expect(json({period: 'daily', source: 'failed'}, {period: 'День', remaining: 22})).toBe(limitsUnavailable);
  expect(format('Неделя — осталось 22%', '7 дней — осталось')).toBe(limitsUnavailable);
  for (const text of [
    json({period: '5h', remaining: 22}, {period: '5-часовой', source: 'failed'},
      {period: 'пятичасовой', remaining: 44}, {period: 'недельный', remaining: 83}),
    format('24 часа — осталось 22%', 'суточный — осталось', 'Дневной — осталось 44%', 'Weekly — осталось 83%'),
  ]) {
    expect(text).toContain('Неделя — осталось 83%');
    expect(text).toContain('Часть данных недоступна');
    expect(text).not.toMatch(/22%|44%|День|5 ч/);
  }
});

test('legacy duplicates after whitespace or separators suppress only the earlier matching period', () => {
  for (const gap of ['', ' \t ', '  ─── ', '———', '---']) {
    const text = format('День — осталось 41%', 'Неделя — осталось 72%', gap, 'Сутки — осталось 42%');
    expect(text).toBe('Лимиты всей подписки Гестии (время по Томску)\n' +
      'Неделя — осталось 72%, срок сброса неизвестен.\nЧасть данных недоступна.');
  }
});

test('legacy duplicate checks stop at other subscriptions, malformed headings and stray lines', () => {
  for (const boundary of ['**Another**', '**Another*', 'Unexpected · secret']) {
    const text = format('День — осталось 41%', '', 'Месяц — осталось 88%', boundary, 'Сутки — осталось 42%');
    expect(text).toBe('Лимиты всей подписки Гестии (время по Томску)\nДень — осталось 41%, срок сброса неизвестен.');
  }
});

test('masked legacy duplicates suppress only the ambiguous period', () => {
  const text = format('День — осталось 41%', 'Сутки — осталось **% · сброс в 13:15', 'Неделя — осталось 72%');
  expect(text).toContain('Неделя — осталось 72%');
  expect(text).toContain('Часть данных недоступна');
  expect(text).not.toMatch(/41%|День|13:15|\*/);
});

test('masked legacy resets and diagnostics preserve later readings with surrounding whitespace', () => {
  const text = format('5 часов — осталось 38% · сброс в **:**', '  Недоступно · ***  ',
    '  День — осталось 41%  ', ' Неделя — осталось 72% · сброс в 13:15  ');
  expect(text).toContain('5 ч — осталось 38%, срок сброса неизвестен');
  expect(text).toContain('День — осталось 41%');
  expect(text).toContain('Неделя — осталось 72%, сброс в 13:15');
  expect(text).toContain('Часть данных недоступна');
  expect(text).not.toMatch(/\*|51%/);
});

test('recognized partial legacy rows keep safe values and later periods', () => {
  for (const value of ['', ' --%', ' **%', ' bad value', ' 101%', ' 1e1%']) {
    const text = format('Недоступно · secret', 'День — осталось' + value + ' · сброс в 13:15',
      'Месячный — осталось 48.5% · сброс', 'Неделя — осталось 72% · сброс чт 29 февр');
    expect(text).toContain('День — остаток неизвестен, сброс в 13:15');
    expect(text).toContain('Месяц — осталось 48.5%, срок сброса неизвестен');
    expect(text).toContain('Неделя — осталось 72%, сброс чт 29 февр');
    expect(text).not.toMatch(/secret|bad|101%|1e1%|51%/);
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
