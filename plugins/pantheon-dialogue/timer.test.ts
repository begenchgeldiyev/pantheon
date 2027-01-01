import { afterEach, beforeEach, expect, mock, test } from 'bun:test';
import { chmodSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, statSync, symlinkSync, writeFileSync } from 'node:fs';
import * as os from 'node:os';
import { join } from 'node:path';
import type { Origin } from './controls.ts';
import { scheduleTimer, timerSeconds } from './timer.ts';

test('standalone Russian timers accept one positive duration through an hour', () => {
  for (const [raw, seconds] of [
    ['Поставь таймер на минуту', 60], ['Таймер на секунду!', 1], ['запусти таймер на одну минуту.', 60],
    ['  УСТАНОВИ  МНЕ ТАЙМЕР на ДВЕ минуты  ', 120], ['Таймер 15 сек.', 15], ['Таймер на 60 минут', 3600],
    ['Пожалуйста, поставь таймер на пять минут.', 300], ['Заведи таймер на двадцать одну секунду', 21],
    ['Таймер на девятнадцать секунд', 19], ['Таймер на 3600 секунд', 3600], ['Таймер на сто двадцать секунд', 120],
    ['Таймер на три тысячи шестьсот секунд', 3600], ['Таймер на шестьдесят минут', 3600],
  ] as const) expect(timerSeconds(raw)).toBe(seconds);
});

test('quotes, mixed requests, questions and ambiguous or out-of-range durations stay outside the grammar', () => {
  for (const raw of [
    '«Поставь таймер на минуту»', 'Поставь таймер на минуту?', 'Не ставь таймер на минуту', 'Поставь таймер',
    'таймер на минут', 'Таймер на ноль секунд', 'таймер на 0 секунд', 'таймер на -1 минуту', 'таймер на 1.5 минуты',
    'таймер на 61 минуту', 'таймер на 3601 секунду', 'таймер на шестьдесят одну минуту', 'таймер на двадцать десять минут',
    'таймер на минуту и 5 секунд', 'таймер на 3 минуты\nпроверь календарь', 'таймер\nна минуту', 'таймер на минуту --to=123',
    'таймер на минуту для Маши', 'напомни через минуту', 'таймер на 12:30', 'таймер на минуту; echo hi',
  ]) expect(timerSeconds(raw)).toBeUndefined();
});

const previousOs = { ...os };
const start = Date.parse('2026-12-01T12:00:00+07:00');
const deadline = start + 60000;
const at = new Date(deadline).toISOString();
const success = 'Таймер на 12:01:00 (Томск).';
const uncertain = 'Не удалось подтвердить таймер. Проверь напоминания.';
const job = {
  id: 'fixture', name: 'main--SLUG', agentId: 'main', enabled: true, deleteAfterRun: true,
  schedule: { kind: 'at', at }, nextRunAtMs: deadline, state: { nextRunAtMs: deadline },
  payload: { kind: 'command', argv: ['/bin/cat'], input: 'Время вышло!' },
  delivery: { mode: 'announce', channel: 'telegram', to: '123' },
};
const preview = {
  label: 'announce -> telegram:123',
  detail: 'commits to the destination conversation; sends one external notification',
};
let home: string, dir: string, marker: string;

function source(id = 1): Origin {
  return {
    message: { message_id: id, date: start / 1000, text: 'Поставь таймер на минуту', from: { id: 123 },
      chat: { type: 'private', id: 123 } },
    account: 'personal', session: 'agent:zeus:main', effective: () => false, send: async () => { throw Error(); },
  };
}

function reply(result: unknown, error = '', status = 0) {
  writeFileSync(join(home, 'response'), typeof result === 'string' ? result : JSON.stringify(result));
  writeFileSync(join(home, 'error'), error);
  writeFileSync(join(home, 'status'), status + '\n');
}

function calls(): string[][] {
  return readFileSync(join(home, 'calls'), 'utf8').split('\n').filter(Boolean).map(line => line.split('\t'));
}

beforeEach(() => {
  home = mkdtempSync(join(os.tmpdir(), 'timer-'));
  mock.module('node:os', () => ({ ...previousOs, homedir: () => home }));
  expect(os.homedir()).toBe(home);
  dir = join(home, '.local/state/pantheon/timers');
  marker = join(dir, 'personal.123.1');
  mkdirSync(join(home, 'bin'));
  writeFileSync(join(home, 'calls'), '');
  writeFileSync(join(home, 'bin/remind'), `#!/bin/sh
set -eu
cd "\${0%/*}/.."
IFS="$(printf '\\t')"
printf '%s\\n' "$*" >> calls
test "$#" -eq 3
/bin/sed "s/SLUG/$2/g" response
/bin/cat error >&2
read -r code < status
if [ "$code" = -1 ]; then exec /bin/sleep 30; fi
exit "$code"
`, { mode: 0o700 });
  reply(job);
});

afterEach(() => {
  mock.module('node:os', () => previousOs);
  rmSync(home, { recursive: true });
});

const active = () => true;
const now = () => start + 18000;
const run = (id = 1) => scheduleTimer(source(id), '123', 60, now, active);

test.each([0, 18000, 59999])('at +%i ms the wrapper receives only the original deadline, slug and fixed text', async delay => {
  if (delay) reply({ created: true, job });
  expect(await scheduleTimer(source(), '123', 60, () => start + delay, active)).toBe(success);
  expect(calls()).toEqual([[at, expect.stringMatching(/^[a-z0-9][a-z0-9-]{0,63}$/), 'Время вышло!']]);
  expect(statSync(dir).mode & 0o777).toBe(0o700);
  expect(statSync(marker).mode & 0o777).toBe(0o600);
  expect(readFileSync(marker, 'utf8')).toBe('');
});

test.each([60000, 75000])('at +%i ms the timer has elapsed and cannot restart', async delay => {
  expect(await scheduleTimer(source(), '123', 60, () => start + delay, active)).toBe('Время вышло!');
  expect(await run()).toBeUndefined();
  expect(calls()).toEqual([]);
});

test('a seconds timer crosses midnight in Tomsk without rounding to a minute', async () => {
  const sent = Date.parse('2026-12-01T23:59:55+07:00');
  const end = sent + 12000;
  const input = source();
  input.message.date = sent / 1000;
  reply({ ...job, schedule: { kind: 'at', at: new Date(end).toISOString() }, nextRunAtMs: end, state: { nextRunAtMs: end } });
  expect(await scheduleTimer(input, '123', 12, () => sent + 9500, active)).toBe('Таймер на 00:00:07 (Томск).');
  expect(calls()[0][0]).toBe('2026-12-01T17:00:07.000Z');
});

test('reservation precedes the last authorization and clock checks', async () => {
  let reads = 0;
  expect(await scheduleTimer(source(), '123', 60, () => ++reads === 1 ? start : deadline, active)).toBe('Время вышло!');
  let checks = 0;
  expect(await scheduleTimer(source(2), '123', 60, now, () => {
    if (++checks === 1) return true;
    return !statSync(join(dir, 'personal.123.2')).isFile();
  })).toBeUndefined();
  expect(checks).toBe(2);
  expect(await run(2)).toBeUndefined();
  expect(calls()).toEqual([]);
});

test('a delayed scheduler result does not promise a future timer after expiry', async () => {
  let reads = 0;
  expect(await scheduleTimer(source(), '123', 60, () => ++reads <= 2 ? start : deadline, active)).toBe('Время вышло!');
  expect(calls()).toHaveLength(1);
});

test('only a valid original Telegram second and a valid clock can authorize a deadline', async () => {
  let id = 0;
  for (const date of [undefined, null, '1', 0, -1, 1.25, NaN, Infinity, start, start / 1000 + 19]) {
    const input = source(++id);
    input.message.date = date;
    expect(await scheduleTimer(input, '123', 60, now, active)).toBe(uncertain);
    expect(await run(id)).toBeUndefined();
  }
  for (const seconds of [0, -1, 1.25, 3601, NaN])
    expect(await scheduleTimer(source(++id), '123', seconds, now, active)).toBe(uncertain);
  for (const time of [NaN, Infinity, start - 1])
    expect(await scheduleTimer(source(++id), '123', 60, () => time, active)).toBe(uncertain);
  expect(calls()).toEqual([]);
});

async function freshProcess() {
  const child = Bun.spawn([process.execPath, '-e', `
    import { scheduleTimer } from './timer.ts';
    import { homedir } from 'node:os';
    if (homedir() !== process.env.HOME) throw Error();
    const result = await scheduleTimer(${JSON.stringify(source())}, '123', 60, () => ${start}, () => true);
    console.log(JSON.stringify(result ?? null));
  `], { cwd: import.meta.dir, env: { HOME: home, TMPDIR: home }, stdout: 'pipe', stderr: 'pipe' });
  const output = await new Response(child.stdout).text();
  expect(await child.exited).toBe(0);
  return JSON.parse(output);
}

test('exclusive reservation wins once across overlapping processes, retries and restart', async () => {
  const results = await Promise.all([freshProcess(), freshProcess(), freshProcess()]);
  expect(results.filter(Boolean)).toEqual([success]);
  expect(await run()).toBeUndefined();
  expect(await freshProcess()).toBeNull();
  expect(calls()).toHaveLength(1);
});

test('account, owner and message ID distinguish separate requests', async () => {
  expect(await run()).toBe(success);
  expect(await run(2)).toBe(success);
  expect(await scheduleTimer({ ...source(), account: 'other' }, '123', 60, now, active)).toBe(success);
  reply({ ...job, delivery: { ...job.delivery, to: '456' } });
  expect(await scheduleTimer(source(), '456', 60, now, active)).toBe(success);
  expect(readdirSync(dir).sort()).toEqual(['other.123.1', 'personal.123.1', 'personal.123.2', 'personal.456.1']);
});

test('mismatched or incomplete native jobs never confirm or retry', async () => {
  const { payload, delivery } = job;
  let id = 0;
  for (const changes of [
    { id: ' ' }, { id: 3 }, { name: 'other' }, { agentId: 'zeus' }, { enabled: false }, { deleteAfterRun: false },
    { reauthorizationRequired: true }, { schedule: { kind: 'every', at } }, { schedule: { kind: 'at', at: '1m' } },
    { sessionTarget: 'main' }, { nextRunAtMs: null }, { nextRunAtMs: deadline + 1000 },
    { state: { nextRunAtMs: deadline + 1000 } }, { state: {}, nextRunAtMs: undefined },
    { payload: { ...payload, kind: 'agentTurn' } }, { payload: { ...payload, argv: ['/bin/cat', '/etc/passwd'] } },
    { payload: { ...payload, input: 'other' } }, { payload: { ...payload, env: { KEY: 'value' } } },
    { delivery: { ...delivery, to: '456' } }, { delivery: { ...delivery, mode: 'none' } },
    { delivery: { ...delivery, channel: 'other' } }, { delivery: { ...delivery, accountId: 'other' } },
  ]) {
    reply({ ...job, ...changes });
    expect(await run(++id)).toBe(uncertain);
    expect(await run(id)).toBeUndefined();
  }
  expect(calls()).toHaveLength(id);
}, 30000);

test.each(['raw', 'wrapped'])('a present delivery preview must resolve the owner announcement (%s job)', async shape => {
  const result = shape === 'wrapped' ? { created: true, job } : job;
  reply({ ...result, deliveryPreview: preview });
  let id = 1;
  expect(await run(id)).toBe(success);
  for (const deliveryPreview of [
    { ...preview, label: 'announce -> telegram:321' },
    { ...preview, detail: 'delivery preview unavailable: private diagnostic' },
    { ...preview, detail: 'Target unresolved. Configure a channel and delivery target, or use delivery:{mode:"none"} for no automatic delivery.' },
    { ...preview, failed: true }, { label: preview.label }, null, 'invalid',
  ]) {
    reply({ ...result, deliveryPreview });
    expect(await run(++id)).toBe(uncertain);
    expect(await run(id)).toBeUndefined();
  }
  expect(calls()).toHaveLength(id);
});

test.each([
  ['wrong recipient', { ...preview, label: 'announce -> telegram:321' }, undefined],
  ['unavailable', { ...preview, detail: 'delivery preview unavailable: private diagnostic' }, undefined],
  ['unavailable despite valid outer preview', { ...preview, detail: 'delivery preview unavailable: private diagnostic' }, preview],
  ['matching owner', preview, undefined],
])('a nested delivery preview on a wrapped job never confirms or retries (%s)', async (_, nested, outer) => {
  reply({ created: true, job: { ...job, deliveryPreview: nested }, deliveryPreview: outer });
  expect(await run()).toBe(uncertain);
  expect(await freshProcess()).toBeNull();
  expect(calls()).toHaveLength(1);
});

test('only an unambiguous creation result on a clean exit confirms a timer', async () => {
  let id = 0;
  for (const result of ['private text', 'null', {}, [], { job }, { created: false, job }, { created: true },
    { created: true, updated: true, job }, { ...job, created: false }, { ...job, error: 'private' },
    { created: true, job: { ...job, error: 'private' } }, { ...job, ok: false }, 'x'.repeat(70000)]) {
    reply(result);
    expect(await run(++id)).toBe(uncertain);
  }
  reply(job, 'warning: the automations scheduler is disabled in the Gateway; jobs are saved but will not run automatically.');
  expect(await run(++id)).toBe(uncertain);
  reply(job, 'private diagnostic', 1);
  expect(await run(++id)).toBe(uncertain);
  reply(job);
  for (let i = 1; i <= id; i++) expect(await run(i)).toBeUndefined();
  expect(calls()).toHaveLength(id);
}, 30000);

test('timeout after a possible write stays unknown across restart', async () => {
  reply(job, '', -1);
  expect(await run()).toBe(uncertain);
  reply(job);
  expect(await freshProcess()).toBeNull();
  expect(calls()).toHaveLength(1);
}, 15000);

test('unsafe storage cannot schedule or expose diagnostics', async () => {
  mkdirSync(dir, { recursive: true, mode: 0o700 });
  chmodSync(dir, 0o755);
  expect(await run()).toBe(uncertain);
  chmodSync(dir, 0o700);
  writeFileSync(marker, '', { mode: 0o644 });
  chmodSync(marker, 0o644);
  expect(await run()).toBe(uncertain);
  symlinkSync(marker, join(dir, 'personal.123.2'));
  expect(await run(2)).toBe(uncertain);
  expect(calls()).toEqual([]);
});

test('reject a symlink in the state path before creating any marker', async () => {
  symlinkSync(join(home, 'bin'), join(home, '.local'));
  expect(await run()).toBe(uncertain);
  expect(readdirSync(join(home, 'bin'))).toEqual(['remind']);
  expect(calls()).toEqual([]);
});
