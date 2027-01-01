import { afterEach, beforeEach, expect, mock, test } from 'bun:test';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import * as os from 'node:os';
import { join } from 'node:path';
import plugin, { type Dialogue } from './index';
import type { Origin } from './controls';

const ctx = { channelId: 'telegram', accountId: 'personal', senderId: '123', conversationId: '123', sessionKey: 'agent:zeus:main' };
const origin = Symbol.for('pantheon.telegram.origin');
const overview = 'Какие у меня лимиты?';
const weekly = 'А недельный у подписки А во сколько сбросится?';
const recheck = 'Цифра выглядит неверно, перепроверь только А';
const unavailable = /не удалось|недоступ|нет данных|данных нет|не найден|уточни/i;
const week = { period: 'Неделя', remaining: 72, reset: '2026-12-10T19:45:00Z', observedAt: '2026-12-10T16:45:00Z', source: 'fresh' };
const other = { name: 'Бета', periods: [{ period: 'Неделя', remaining: 93, reset: '2026-12-12' }], resets: 9 };
const report = (...subscriptions: object[]) => JSON.stringify({ version: 1, subscriptions });
const account = (id: string, name: string, quotaName = name) => ({ id, name, quotaName, generation: 'private-generation', models: [] });
const inventory = [account('private-alpha', 'А'), account('private-beta', 'Бета')];

const previousOs = { ...os };
const previousProfile = process.env.PANTHEON_PROFILE_FILE;
const previousZone = process.env.LIMITS_TZ;
let home: string;

beforeEach(() => {
  home = mkdtempSync(join(os.tmpdir(), 'limits-'));
  mock.module('node:os', () => ({ ...previousOs, homedir: () => home }));
  expect(os.homedir()).toBe(home);
  delete process.env.PANTHEON_PROFILE_FILE;
  process.env.LIMITS_TZ = 'UTC';
  mkdirSync(join(home, 'bin/remind-impl'), { recursive: true });
  writeFileSync(join(home, 'bin/remind-impl/owner-chat'), '123\n', { mode: 0o600 });
  writeFileSync(join(home, 'calls'), '');
  // Record the real invocation, including inherited timezone mistakes and extra arguments.
  writeFileSync(join(home, 'bin/ai-limits'), `#!/bin/sh
dir=\${0%/*}/..
printf '%s %s %s\\n' "$0" "$#" "$LIMITS_TZ" >> "$dir/calls"
cat "$dir/report" || { echo private-diagnostic >&2; exit 1; }
`, { mode: 0o700 });
});

afterEach(() => {
  mock.module('node:os', () => previousOs);
  for (const [key, value] of Object.entries({ PANTHEON_PROFILE_FILE: previousProfile, LIMITS_TZ: previousZone })) {
    if (value === undefined) delete process.env[key];
    else process.env[key] = value;
  }
  for (const key of ['pantheon.telegram.reply-format', 'pantheon.telegram.callback'])
    Reflect.deleteProperty(globalThis, Symbol.for(key));
  rmSync(home, { recursive: true, force: true });
});

function fixture(controls: boolean, rows = inventory, tracked = inventory) {
  if (controls) {
    const profile = join(home, 'profiles.json');
    const active = { connectionId: rows[0].id, generation: rows[0].generation, provider: 'private-provider',
      model: 'private-model', effort: 'high', route: 'pantheon-private-route' };
    writeFileSync(profile, JSON.stringify({ version: 1, revision: 1, profiles: { zeus: active, main: active, seneca: active },
      tracking: { ...Object.fromEntries(tracked.map(({ id }) => [id, 'tracked'])), 'private-hidden': 'hidden' } }), { mode: 0o600 });
    writeFileSync(join(home, 'connections.json'), JSON.stringify(rows), { mode: 0o600 });
    process.env.PANTHEON_PROFILE_FILE = profile;
  }

  let dispatch!: Dialogue['dispatch'];
  plugin.register({
    pluginConfig: { account: ctx.accountId }, config: {},
    on(name: string, hook: Dialogue['dispatch']) {
      expect(name).toBe('before_dispatch');
      dispatch = hook;
    },
  } as Parameters<typeof plugin.register>[0]);
  let sequence = 0;
  function inbound(text: string, extra = {}) {
    const id = ++sequence;
    const source: Origin = {
      account: ctx.accountId, session: ctx.sessionKey, effective: () => false,
      send: async () => { throw Error('Unexpected prompt'); },
      message: { message_id: id, from: { id: 123 }, chat: { type: 'private', id: 123 }, text, ...extra },
    };
    return { messageId: String(id), content: text, isGroup: false, [origin]: source };
  }
  async function ask(text: string) {
    const reply = await dispatch(inbound(text), ctx);
    expect(reply?.handled, text).toBe(true);
    expect(reply?.text, text).toBeTruthy();
    expect(reply!.text!).not.toMatch(/private-|pantheon-|ai-limits|stderr/);
    return reply!.text!;
  }
  function expectReads(count: number) {
    expect(readFileSync(join(home, 'calls'), 'utf8')).toBe(`${home}/bin/ai-limits 0 Asia/Tomsk\n`.repeat(count));
  }
  return { dispatch, inbound, ask, expectReads, supply: (raw: string) => writeFileSync(join(home, 'report'), raw) };
}

for (const controls of [false, true]) {
  const path = controls ? 'profile controls' : 'standalone';

  test(`${path}: one fixed read per request, scoped follow-ups and distinct Tomsk dates across midnight`, async () => {
    const f = fixture(controls);
    f.supply(report({ name: 'А', periods: [week, { period: 'День', remaining: 18 }], resets: 2 }, other));
    for (const query of ['Лимиты', 'Лиммиты', 'Покажи лимиты', overview]) {
      const reply = await f.ask(query);
      expect(reply).toContain('72%');
      expect(reply).toContain('18%');
      expect(reply).toContain('Бета');
      expect(reply).toContain('93%');
    }
    const reset = await f.ask(weekly);
    expect(reset).toContain('11.12.2026 02:45 Asia/Tomsk');
    expect(reset).not.toMatch(/Бета|93%|День|18%|12\.12\.2026/);
    f.supply(report({ name: 'А', periods: [{ ...week, remaining: 64 }] }, other));
    const checked = await f.ask(recheck);
    expect(checked).toContain('64%');
    expect(checked).toMatch(/новое чтение/i);
    expect(checked).toContain('10.12.2026 23:45 Asia/Tomsk');
    expect(checked).not.toMatch(/Бета|93%|72%|12\.12\.2026/);
    f.expectReads(6);
  });

  test(`${path}: cached observation, date-only reset, unknown freshness and failed reading stay distinct`, async () => {
    const f = fixture(controls);
    f.supply(report({ name: 'А', periods: [{ ...week, reset: '2026-12-11', observedAt: '2026-12-10T22:05:00+05:00', source: 'cached' }] }, other));
    const cached = await f.ask(recheck);
    expect(cached).toMatch(/кеш/i);
    expect(cached).toContain('11.12.2026 00:05 Asia/Tomsk');
    expect(cached).not.toMatch(/новое чтение|93%/);
    const reset = await f.ask(weekly);
    expect(reset).toContain('11.12.2026');
    expect(reset).toMatch(/точного времени нет/i);
    expect(reset).not.toContain('00:00');
    f.supply(report({ name: 'А', periods: [{ period: 'Неделя', remaining: 0 }] }, other));
    const partial = await f.ask(recheck);
    expect(partial).toContain('0%');
    expect(partial).toMatch(/свежесть неизвестна/i);
    expect(partial).not.toMatch(/\d\d:\d\d|новое чтение|кеш|Бета/);
    f.supply(report({ name: 'А', periods: [{ ...week, source: 'failed', error: 'private-diagnostic' }] }, other));
    const failed = await f.ask(recheck);
    expect(failed).toMatch(unavailable);
    expect(failed).not.toMatch(/новое чтение|\d+%|Бета/);
    f.expectReads(4);
  });

  test(`${path}: preserve usable evidence when a percentage or an offset is missing`, async () => {
    const f = fixture(controls);
    f.supply(report({ name: 'А', periods: [{ period: 'Неделя', reset: week.reset, source: 'unrecognized',
      observedAt: '2026-12-10T16:45:00' }] }, other));
    const partial = await f.ask(recheck);
    expect(partial).toContain('11.12.2026 02:45 Asia/Tomsk');
    expect(partial).toMatch(/свежесть неизвестна/i);
    expect(partial.match(/\d\d:\d\d/g)).toEqual(['02:45']);
    expect(partial).not.toMatch(/\d+%|Бета|unrecognized/);
    f.expectReads(1);
  });

  test(`${path}: legacy clocks have no implied date or freshness, and date-only reports retain their precision`, async () => {
    const f = fixture(controls);
    const legacy = '**Осталось лимитов · 15:12**\n**А**\nНеделя — осталось 72% · сброс ';
    f.supply(legacy + 'в 01:23\n**Бета**\nНедоступно · private-diagnostic');
    const reset = await f.ask(weekly);
    expect(reset).toContain('01:23');
    expect(reset).not.toMatch(/сегодня|завтра|\d{1,2}\.\d{1,2}|Бета/i);
    const checked = await f.ask(recheck);
    expect(checked).toMatch(/свежесть неизвестна/i);
    expect(checked).not.toMatch(/новое чтение|из кеша|наблюдени[^\n]*15:12/i);
    f.supply(legacy + 'чт 10 дек');
    const date = await f.ask(weekly);
    expect(date).toContain('сброс чт 10 дек');
    expect(date).toMatch(/точного времени нет/i);
    f.expectReads(3);
  });

  test(`${path}: a broken legacy clock preserves the percentage and following period`, async () => {
    const f = fixture(controls);
    f.supply('**Осталось лимитов · 16:00**\n**А**\nДень — осталось 50% · сброс в --:--\nНеделя — осталось 72% · сброс в 01:23');
    const reply = await f.ask(overview);
    expect(reply).toMatch(/День — осталось 50%.*время сброса неизвестно/);
    expect(reply).toMatch(/Неделя — осталось 72%.*01:23 Asia\/Tomsk/);
    expect(reply).not.toContain('--:--');
    expect(await f.ask(weekly)).toContain('01:23');
    f.expectReads(2);
  });

  test(`${path}: a broken legacy percentage preserves the reset and following periods`, async () => {
    const f = fixture(controls);
    const malformed = ['--%', '%', 'garbage%', '1e1%', '101%', '-1%', '--', '', 'garbage', '48'];
    const weeklyReading = 'Неделя — осталось 72% · сброс в 01:23 Asia/Tomsk';
    for (const value of malformed) {
      f.supply(['**Осталось лимитов · 16:00**', '**А**', `День — осталось${value && ' ' + value} · сброс в 13:15`,
        'Неделя — осталось 72% · сброс в 01:23', 'Месяц — осталось 0%', 'private-boundary', '5 часов — осталось 83%'].join('\n'));
      const reply = await f.ask(overview);
      expect(reply, value).toMatch(/День — остаток неизвестен · сброс в 13:15 Asia\/Tomsk/);
      expect(reply).toContain(weeklyReading);
      expect(reply).toContain('Месяц — осталось 0%');
      const scoped = await f.ask(weekly);
      expect(scoped).toContain(weeklyReading);
      expect(scoped).not.toMatch(/День|13:15|Месяц|0%/);
      for (const text of [reply, scoped]) expect(text).not.toMatch(/--|\s%|garbage|1e1|101%|-1%|48|83%/);
    }
    f.expectReads(2 * malformed.length);
  });

  test(`${path}: legacy resets reject impossible dates and times but allow leap day without a year`, async () => {
    const f = fixture(controls);
    f.supply(['**Осталось лимитов · 16:00**', '**А**', 'День — осталось 50% · сброс чт 31 фев',
      'Месяц — осталось 36% · сброс пт 12 абв', '5 часов — осталось 14% · сброс в 24:00',
      'Неделя — осталось 72% · сброс чт 29 фев'].join('\n'));
    const reply = await f.ask(recheck);
    expect(reply).toMatch(/50%.*время сброса неизвестно/);
    expect(reply).toMatch(/36%.*время сброса неизвестно/);
    expect(reply).toMatch(/14%.*время сброса неизвестно/);
    expect(reply).not.toMatch(/31 фев|абв|24:00/);
    expect(reply).toMatch(/72%.*сброс чт 29 фев.*точного времени нет/);
    f.expectReads(1);
  });

  for (const [format, size] of [['legacy', 11], ['JSON', 9]] as const) {
    test(`${path}: a large ${format} overview keeps every plan, reading and reset count`, async () => {
      const rows = Array.from({ length: size }, (_, i) => account(`private-${i}`, `Plan ${i + 1}`));
      const f = fixture(controls, rows, rows);
      const plans = rows.map(({ name }, i) => ({ name, resets: i,
        periods: ['Неделя', 'День', '5 часов', 'Месяц'].map((period, j) => ({
          period, remaining: 20 + (4 * i + j) % 15, source: 'fresh', reset: '2027-01-02T10:33Z', observedAt: '2026-12-31T02:23Z',
        })) }));
      const raw = format === 'JSON' ? report(...plans) : ['**Осталось лимитов · 15:12**',
        ...plans.flatMap(({ name, periods }) => [`**${name}**`,
          ...periods.map(p => `${p.period} — осталось ${p.remaining}% · сброс в 01:23`)]),
        '**Сбросы**', ...plans.map(p => `${p.name} — ${p.resets}`)].join('\n');
      if (format === 'legacy') expect(Buffer.byteLength(raw)).toBe(2948);
      f.supply(raw);
      const reply = await f.ask(overview);
      f.expectReads(1);
      expect(reply.length).toBeLessThanOrEqual(3800);
      for (const { period } of plans[0].periods) expect(reply).toContain(period);
      const sections = reply.split(/(?=Plan \d+\b)/);
      for (const { name, periods, resets } of plans) {
        const section = sections.find(s => new RegExp(`^${name}\\b`).test(s) && s.includes('%'));
        expect(section?.match(/\d+%/g), name).toEqual(periods.map(p => `${p.remaining}%`));
        expect(reply).toMatch(new RegExp(`${name}\\s*[—:–-]\\s*${resets}\\b`));
      }
      if (controls) expect(reply).toMatch(/Plan 1\b.*активна/i);
      expect(reply).toContain('Asia/Tomsk');
      if (format === 'JSON') {
        expect(reply).toContain('02.01.2027 17:33');
        expect(reply).toContain('31.12.2026 09:23');
        expect(reply).toMatch(/новое чтение|свежи[ей]|свеж[ао]/i);
      } else {
        expect(reply).toContain('01:23');
        expect(reply).toMatch(/дата не|без даты|нет даты|даты нет/i);
        expect(reply).toMatch(/свежесть.{0,6}неизвестна/i);
      }
    });
  }

  test(`${path}: an oversized overview shows readings and discloses shortening`, async () => {
    const f = fixture(controls);
    const raw = report({ name: 'А', periods: Array.from({ length: 80 }, (_, i) => ({
      period: `Period ${i} ${'x'.repeat(50)}`, remaining: 42,
    })) });
    expect(Buffer.byteLength(raw)).toBeLessThan(16384);
    f.supply(raw);
    const reply = await f.ask(overview);
    f.expectReads(1);
    expect(reply.length).toBeLessThanOrEqual(3800);
    expect(reply).toContain('42%');
    expect(reply).toMatch(/сокращ|обрез|не все|не помест|часть|частич|пропущ|не полностью/i);
  });

  test(`${path}: legacy slash-separated labels and periods survive the overview`, async () => {
    const f = fixture(controls, [account('private-alpha', 'Мой план', 'GPT/Team'), inventory[1]]);
    f.supply('**Осталось лимитов · 15:12**\n**GPT/Team**\nGPT/Codex — осталось 38%');
    const reply = await f.ask(overview);
    expect(reply).toContain(controls ? 'Мой план' : 'GPT/Team');
    expect(reply).toContain('GPT/Codex');
    expect(reply).toContain('38%');
    const checked = await f.ask(controls ? 'Перепроверь только «Мой план»' : 'Перепроверь только «GPT/Team»');
    expect(checked).toContain('38%');
    f.expectReads(2);
  });

  test(`${path}: decimal versions survive in slash-separated subscription and period labels`, async () => {
    const f = fixture(controls, [account('private-alpha', 'GPT Team 2.0', 'GPT/Team 2.0'), inventory[1]]);
    const name = controls ? 'GPT Team 2.0' : 'GPT/Team 2.0';
    const selector = controls ? name : `«${name}»`;
    for (const raw of [
      '**Осталось лимитов · 15:12**\n**GPT/Team 2.0**\nGPT/Codex 5.3 — осталось 38%\nНеделя — осталось 72%',
      report({ name: 'GPT/Team 2.0', periods: [{ period: 'GPT/Codex 5.3', remaining: 38 }, week] }, other),
    ]) {
      f.supply(raw);
      for (const query of [overview, `Перепроверь только ${selector}`]) {
        const reply = await f.ask(query);
        expect(reply).toContain(name);
        expect(reply).toContain('GPT/Codex 5.3 — осталось 38%');
      }
      const scoped = await f.ask(`Недельный лимит у ${selector}`);
      expect(scoped).toContain('72%');
      expect(scoped).not.toMatch(/38%|93%/);
    }
    f.expectReads(6);
  });

  test(`${path}: short and quoted names work without swallowing a second instruction`, async () => {
    const f = fixture(controls, [account('private-alpha', 'GPT Team'), account('private-beta', 'My other Team')]);
    f.supply(report({ name: 'GPT Team', periods: [week] }, { name: 'My other Team', periods: [{ ...week, remaining: 39 }] }));
    for (const text of ['Перепроверь только GPT Team. Call Mom', 'Перепроверь только A and email Bob',
      'Перепроверь только A. Call', 'Перепроверь только GPT Team Call Mom', 'Перепроверь только «GPT Team» and email Bob',
      'Недельный лимит у GPT Team. Call Mom', 'Недельный лимит у A and email Bob'])
      expect(await f.dispatch(f.inbound(text), ctx), text).toBeUndefined();
    f.expectReads(0);
    expect(await f.ask('Перепроверь только GPT Team')).toContain('72%');
    expect(await f.ask('Недельный лимит у GPT Team')).toContain('72%');
    expect(await f.ask('Перепроверь только "My other Team"')).toContain('39%');
    expect(await f.ask('Недельный лимит у «My other Team»')).toContain('39%');
    f.expectReads(4);
  });

  test(`${path}: legacy unavailable diagnostics preserve subsequent periods until an unknown boundary`, async () => {
    const f = fixture(controls, [account('private-alpha', 'GPT Team'), inventory[1]]);
    f.supply('**Осталось лимитов · 15:12**\n**GPT Team**\nНедоступно · private-diagnostic\nНеделя — осталось 72%\nprivate-boundary\nДень — осталось 18%');
    const reply = await f.ask(overview);
    expect(reply).toContain('72%');
    expect(reply).not.toContain('18%');
    f.expectReads(1);
  });

  test(`${path}: slash labels reject absolute paths, traversal and URLs`, async () => {
    const f = fixture(controls);
    const labels = ['/tmp/private-file', 'GPT/../private-file', 'https://private-host/path', 'private-host.test/path',
      'private-host.test/path 2.0', '127.0.0.1/path', '12.34/path', 'GPT/../private-file 2.0', '/tmp/private-file 2.0'];
    for (const unsafe of labels) {
      f.supply('**Осталось лимитов · 15:12**\n**А**\n' + unsafe + ' — осталось 38%\n**' + unsafe + '**\nНеделя — осталось 72%');
      expect(await f.ask(overview)).not.toMatch(/38%|72%/);
    }
    f.expectReads(labels.length);
  });

  test(`${path}: missing periods and unavailable or malformed sources never substitute other readings`, async () => {
    const f = fixture(controls);
    expect(await f.ask(recheck)).toMatch(unavailable);
    for (const raw of ['private-diagnostic', report({ name: 'А', periods: [week] }) + ' '.repeat(16384),
      report(other), report({ name: 'А', periods: [{ period: 'День', remaining: 48 }] }, other)]) {
      f.supply(raw);
      const reply = await f.ask(weekly);
      expect(reply).toMatch(unavailable);
      expect(reply).not.toMatch(/Бета|93%|48%|72%|День|12\.12\.2026/);
    }
    f.expectReads(5);
  });

  test(`${path}: legacy reset counts survive missing quota blocks only in the overview`, async () => {
    const label = controls ? 'Provider Beta' : 'Бета';
    const f = fixture(controls, [inventory[0], account('private-beta', 'Бета', label), account('private-hidden', 'Скрытая')]);
    const prefix = '**Осталось лимитов · 16:00**\n**А**\nНеделя — осталось 72%\n**Сбросы**\nА — 2\n';
    f.supply(prefix + label + ' — 9' + (controls ? '\nСкрытая — 83' : ''));
    const full = await f.ask(overview);
    expect(full).toContain('А — 2');
    expect(full).toContain('Бета — 9');
    expect(full).toMatch(/^Бета\s+недоступно/im);
    expect(full).not.toMatch(/Provider Beta|Скрытая|— 83/);
    for (const query of [weekly, recheck]) {
      const reply = await f.ask(query);
      expect(reply).toContain('72%');
      expect(reply).not.toMatch(/Сбросы|— [29]\b|Provider Beta|Бета/);
    }
    const beta = await f.ask('Перепроверь только Бета');
    expect(beta).toMatch(unavailable);
    expect(beta).not.toMatch(/Сбросы|— [29]\b|Provider Beta|72%/);
    f.supply(prefix + `${label} — 9\n${label.toLowerCase()} — 47\n/tmp/private-file — 65\nBroken — 123456`);
    const duplicate = await f.ask(overview);
    expect(duplicate).toContain('А — 2');
    expect(duplicate).not.toMatch(/— (9|47|65)|Broken|123456/);
    if (!controls) expect(duplicate).not.toMatch(/Бета/i);
    f.expectReads(5);
  });

  test(`${path}: duplicate helper blocks cannot supply a reading or reset count`, async () => {
    const f = fixture(controls);
    for (const raw of [
      report({ name: 'А', periods: [week], resets: 67 }, { name: 'А', periods: [{ ...week, remaining: 84 }], resets: 54 }),
      '**Осталось лимитов · 15:12**\n**А**\nНеделя — осталось 72%\n**А**\nНеделя — осталось 84%\n**Сбросы**\nА — 67',
    ]) {
      f.supply(raw);
      for (const query of [overview, recheck]) {
        const reply = await f.ask(query);
        expect(reply).toMatch(unavailable);
        expect(reply).not.toMatch(/72%|84%|02:45|— (67|54)/);
      }
    }
  });

  for (const text of ['Перепроверь только А...Позвони!', 'Недельный лимит у А...Позвони!',
    'Перепроверь только А+Позвони!', 'Недельный лимит у А+Позвони!']) {
    test(`${path}: bypass the helper for a second instruction in ${text}`, async () => {
      const f = fixture(controls);
      const reply = await f.dispatch(f.inbound(text), ctx);
      f.expectReads(0);
      expect(reply).toBeUndefined();
    });
  }

  test(`${path}: a quoted plus sign can be part of a subscription name`, async () => {
    const f = fixture(controls, [account('private-alpha', 'А+Позвони'), inventory[1]]);
    f.supply(report({ name: 'А+Позвони', periods: [week] }, other));
    for (const query of ['Перепроверь только «А+Позвони»', 'Недельный лимит у "А+Позвони"'])
      expect(await f.ask(query)).toContain('72%');
    f.expectReads(2);
  });

  test(`${path}: retired slash commands bypass the limits helper`, async () => {
    const f = fixture(controls);
    for (const text of ['/limits', '/limits@ZeusBot', ' /LIMITS! ', '/limits@ZeusBot Лимиты'])
      expect(await f.dispatch(f.inbound(text), ctx), text).toBeUndefined();
    f.expectReads(0);
  });

  test(`${path}: mixed instructions, purchase limits and other conversations bypass the helper`, async () => {
    const f = fixture(controls);
    for (const text of ['Лимиты и напомни про ужин', 'Какие у меня лимиты на покупки?', 'Лимит покупок',
      weekly + ' Добавь в календарь', recheck + ' и напомни завтра', recheck + ' на покупки', recheck + ' $(echo test)'])
      expect(await f.dispatch(f.inbound(text), ctx), text).toBeUndefined();
    const event = f.inbound(weekly);
    for (const change of [{ senderId: '777' }, { accountId: 'other' }, { sessionKey: 'agent:main:main' }, { sessionKey: 'agent:hestia:main' }])
      expect(await f.dispatch(event, { ...ctx, ...change })).toBeUndefined();
    expect(await f.dispatch({ ...event, isGroup: true }, ctx)).toBeUndefined();
    if (controls) {
      expect(await f.dispatch({ ...event, [origin]: undefined }, ctx)).toBeUndefined();
      expect(await f.dispatch(f.inbound(weekly, { forward_origin: {} }), ctx)).toBeUndefined();
      expect(await f.dispatch(f.inbound(weekly, { quote: {} }), ctx)).toBeUndefined();
    }
    f.expectReads(0);
    f.supply(report({ name: 'А', periods: [week] }));
    expect((await f.dispatch(event, ctx))?.text).toContain('02:45');
    expect(await f.dispatch(event, ctx)).toEqual({ handled: true });
    await f.ask('Собирай заметки');
    expect(await f.dispatch(f.inbound(recheck), ctx)).toEqual({ handled: true });
    await f.ask('Отмена');
    f.expectReads(1);
  });
}

test('profile controls resolve the display name locally and keep discovery, activity and counts in the overview', async () => {
  const f = fixture(true, [account('private-alpha', 'А', 'Provider Alpha'), inventory[1],
    account('private-hidden', 'Скрытая'), account('private-new', 'Новая')]);
  f.supply(report({ name: 'Provider Alpha', periods: [week], resets: 2 }, other,
    { name: 'Скрытая', periods: [{ period: 'Неделя', remaining: 81 }] },
    { name: 'Новая', periods: [{ period: 'Неделя', remaining: 63 }] }));
  const full = await f.ask(overview);
  expect(full).toMatch(/А.*активна/i);
  expect(full).toContain('А — 2');
  expect(full).toContain('Новая');
  expect(full).not.toMatch(/Provider Alpha|Скрытая|81%|63%/);
  for (const query of [weekly, recheck]) {
    const reply = await f.ask(query);
    expect(reply).toContain('02:45');
    expect(reply).not.toMatch(/Provider Alpha|Бета|Скрытая|Новая|93%|81%|63%/);
  }
  const hidden = await f.ask('Перепроверь только Скрытая');
  expect(hidden).toMatch(unavailable);
  expect(hidden).not.toMatch(/81%|72%|93%|63%/);
  f.expectReads(4);
});

test('profile controls keep a removed tracked name in ambiguity checks', async () => {
  const first = account('private-alpha', 'А', 'First');
  const f = fixture(true, [first, account('private-beta', 'А', 'Second')]);
  f.supply(report({ name: 'First', periods: [week], resets: 67 },
    { name: 'Second', periods: [{ ...week, remaining: 84 }], resets: 54 }));
  await f.ask(overview);
  writeFileSync(join(home, 'connections.json'), JSON.stringify([first]), { mode: 0o600 });
  const full = await f.ask(overview);
  expect(full).toContain('А · подключение недоступно');
  const scoped = [await f.ask(weekly), await f.ask(recheck)];
  for (const reply of scoped) expect(reply).toMatch(/уточни/i);
  for (const reply of [full, ...scoped])
    expect(reply).not.toMatch(/\d+%|\d\d:\d\d|— (67|54)|First|Second/);
  f.expectReads(4);
});

for (const state of ['tracked', 'hidden']) {
  test(`profile controls keep a missing ${state} connection’s shared helper label ambiguous`, async () => {
    const first = account('private-alpha', 'А', 'Team');
    const f = fixture(true, [first, account('private-beta', 'Бета', 'Team')]);
    f.supply(report({ name: 'Team', periods: [{ ...week, remaining: 87, source: 'cached' }], resets: 9 }));
    const initial = await f.ask(overview);
    if (state === 'hidden') expect(await f.ask('Скрой Бета из лимитов')).toContain('скрыта из лимитов');
    writeFileSync(join(home, 'connections.json'), JSON.stringify([first]), { mode: 0o600 });
    const full = await f.ask(overview);
    const scoped = [await f.ask(weekly), await f.ask(recheck)];
    f.supply('**Осталось лимитов · 16:00**\n**Сбросы**\nTeam — 9');
    const counts = await f.ask(overview);
    if (state === 'tracked') expect(full).toContain('Бета · подключение недоступно');
    for (const reply of state === 'hidden' ? [full, ...scoped, counts] : scoped)
      expect(reply).not.toContain('Бета');
    for (const reply of [initial, full, ...scoped, counts]) {
      expect(reply).toMatch(/^А(?: · активна)?\s+неоднозначное название/im);
      expect(reply).not.toMatch(/Team|87%|02:45|23:45|— 9/);
    }
    f.expectReads(5);
  });
}

for (const failure of ['nonzero exit', 'malformed report']) {
  test(`profile controls retain tracked names and activity on ${failure}`, async () => {
    const f = fixture(true, [...inventory, account('private-hidden', 'Скрытая')]);
    // Without a report the fixture helper exits 1.
    if (failure === 'malformed report') f.supply(report({ name: 'Скрытая', periods: [week] }).slice(0, -1));
    const reply = await f.ask(overview);
    expect(reply).toMatch(/^А · активна\s+недоступно/im);
    expect(reply).toMatch(/^Бета\s+недоступно/im);
    expect(reply).not.toMatch(/Скрытая|\d+%|\d\d:\d\d|наблюдение|новое чтение|из кеша/i);
    f.expectReads(1);
  });
}

for (const duplicate of [account('private-beta', 'А', 'Second'), account('private-beta', 'Бета', 'First'),
  account('private-hidden', 'Скрытая', 'First')]) {
  test(`profile controls refuse ambiguous inventory mapping to ${duplicate.name} / ${duplicate.quotaName}`, async () => {
    const rows = [account('private-alpha', 'А', 'First'), duplicate];
    if (duplicate.id === 'private-hidden') rows.push(inventory[1]);
    const f = fixture(true, rows);
    f.supply(report({ name: 'First', periods: [week], resets: 67 }, { name: 'Second', periods: [{ ...week, remaining: 84 }] }));
    for (const query of [overview, weekly, recheck]) {
      const reply = await f.ask(query);
      expect(reply).toMatch(unavailable);
      expect(reply).not.toMatch(/72%|84%|02:45|— 67|First|Second/);
    }
  });
}
