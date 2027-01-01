import { execFile } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { closeSync, constants, fstatSync, fsyncSync, lstatSync, mkdirSync, openSync, type Stats } from 'node:fs';
import { homedir } from 'node:os';
import { dirname, isAbsolute, join } from 'node:path';
import { isDeepStrictEqual, promisify } from 'node:util';
import type { Origin } from './controls.ts';

const small = ['одну', 'две', 'три', 'четыре', 'пять', 'шесть', 'семь', 'восемь', 'девять', 'десять',
  'одиннадцать', 'двенадцать', 'тринадцать', 'четырнадцать', 'пятнадцать', 'шестнадцать',
  'семнадцать', 'восемнадцать', 'девятнадцать'];
const tens = ['двадцать', 'тридцать', 'сорок', 'пятьдесят', 'шестьдесят', 'семьдесят', 'восемьдесят', 'девяносто'];
const hundreds = ['сто', 'двести', 'триста', 'четыреста', 'пятьсот', 'шестьсот', 'семьсот', 'восемьсот', 'девятьсот'];

function quantity(raw: string) {
  if (/^[1-9]\d{0,3}$/.test(raw)) return Number(raw);
  const words = raw.split(' ');
  let value = 0;
  if (words[0] === 'тысячу') { value = 1000; words.shift(); }
  else if ((words[0] === 'две' || words[0] === 'три') && words[1] === 'тысячи') {
    value = words[0] === 'две' ? 2000 : 3000;
    words.splice(0, 2);
  }
  const h = hundreds.indexOf(words[0]);
  if (h >= 0) { value += (h + 1) * 100; words.shift(); }
  const t = tens.indexOf(words[0]);
  if (t >= 0) { value += (t + 2) * 10; words.shift(); }
  if (!words.length) return value;
  const units = words[0] === 'одна' ? 1 : small.indexOf(words[0]) + 1;
  if (words.length === 1 && units && (t < 0 || units < 10)) return value + units;
}

export function timerSeconds(raw: string): number | undefined {
  const command = raw.trim().toLowerCase().replace(/[ \t\u00a0]+/g, ' ');
  const match = command.match(/^(?:пожалуйста,? )?(?:(?:поставь|установи|запусти|заведи|включи) (?:мне )?)?таймер (?:на )?(?:([а-яё\d ]+) )?(минуту|минута|минуты|минут|мин|секунду|секунда|секунды|секунд|сек)(?:,? пожалуйста)?[.!]?$/u);
  if (!match) return;
  const [, amount, unit] = match;
  const count = amount ? quantity(amount) : /^(минуту|секунду)$/.test(unit) ? 1 : undefined;
  if (!count) return;
  const seconds = count * (unit.startsWith('мин') ? 60 : 1);
  if (seconds <= 3600) return seconds;
}

function syncDirectory(path: string) {
  const fd = openSync(path, constants.O_RDONLY | constants.O_DIRECTORY | constants.O_NOFOLLOW);
  try { fsyncSync(fd); } finally { closeSync(fd); }
}

function checkMarker(stat: Stats) {
  if (!stat.isFile() || stat.uid !== process.getuid?.() || (stat.mode & 0o7777) !== 0o600 ||
      stat.nlink !== 1 || stat.size !== 0) throw Error();
}

function markerPath(home: string, source: Origin, owner: string, create: boolean) {
  const id = source.message.message_id;
  if (!isAbsolute(home) || !/^[a-zA-Z0-9_-]{1,64}$/.test(source.account) || !/^[1-9]\d{0,18}$/.test(owner) ||
      !Number.isSafeInteger(id) || id <= 0) throw Error();
  let dir = home;
  for (const part of ['.local', 'state', 'pantheon', 'timers']) {
    const parent = dir;
    dir = join(parent, part);
    if (create) {
      try {
        mkdirSync(dir, { mode: 0o700 });
        syncDirectory(parent);
      } catch (error) {
        if ((error as NodeJS.ErrnoException).code !== 'EEXIST') throw error;
      }
    }
    const stat = lstatSync(dir);
    if (!stat.isDirectory() || (stat.uid !== process.getuid?.() && stat.uid !== 0) || stat.mode & 0o022) throw Error();
    if (part === 'timers' && (stat.uid !== process.getuid?.() || (stat.mode & 0o7777) !== 0o700)) throw Error();
  }
  return join(dir, `${source.account}.${owner}.${id}`);
}

export function hasTimerMarker(source: Origin, owner: string) {
  const { chat, from } = source.message;
  if (chat?.type !== 'private' || String(chat.id) !== owner || String(from?.id) !== owner || from?.is_bot) return false;
  try {
    // Any entry at this identity blocks replay, even a damaged marker or dangling symlink.
    lstatSync(markerPath(homedir(), source, owner, false));
    return true;
  } catch {
    // Storage failure must not silence unrelated input. New timers still require an exclusive write.
    return false;
  }
}

// Never release a claim, even on timeout. The wrapper might already have added the job.
export function reserveTimer(source: Origin, owner: string, home = homedir()) {
  const path = markerPath(home, source, owner, true);
  let fd;
  try { fd = openSync(path, 'wx', 0o600); }
  catch (error) {
    if ((error as NodeJS.ErrnoException).code !== 'EEXIST') throw error;
    checkMarker(lstatSync(path));
    return false;
  }
  try { checkMarker(fstatSync(fd)); fsyncSync(fd); } finally { closeSync(fd); }
  syncDirectory(dirname(path));
  return true;
}

const alert = 'Время вышло!';
const uncertain = 'Не удалось подтвердить таймер. Проверь напоминания.';
const execute = promisify(execFile);
const clock = new Intl.DateTimeFormat('ru-RU', {
  timeZone: 'Asia/Tomsk', hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
});

function confirmed(stdout: string, name: string, owner: string, deadline: number) {
  // cron.add returns either the read view itself or a creation result containing it.
  const result = JSON.parse(stdout);
  if (!result || typeof result !== 'object' || result.error || result.warning || result.updated || result.ok === false) return false;
  const wrapped = 'job' in result;
  if (wrapped ? result.created !== true : 'created' in result) return false;
  if ('deliveryPreview' in result && !isDeepStrictEqual(result.deliveryPreview, {
    label: `announce -> telegram:${owner}`,
    detail: 'commits to the destination conversation; sends one external notification',
  })) return false;
  const job = wrapped ? result.job : result;
  // cronAddResultReadView puts the preview only on the outer result.
  if (wrapped && job?.deliveryPreview !== undefined) return false;
  return typeof job?.id === 'string' && /^\S+$/.test(job.id) && job.name === 'main--' + name &&
    job.agentId === 'main' && job.enabled === true && job.deleteAfterRun === true && !job.reauthorizationRequired &&
    (job.sessionTarget === undefined || job.sessionTarget === 'isolated') && !job.error && !job.warning &&
    isDeepStrictEqual(job.schedule, { kind: 'at', at: new Date(deadline).toISOString() }) &&
    (job.nextRunAtMs === undefined ? job.state?.nextRunAtMs : job.nextRunAtMs) === deadline &&
    (job.state?.nextRunAtMs === undefined || job.state.nextRunAtMs === deadline) &&
    isDeepStrictEqual(job.payload, { kind: 'command', argv: ['/bin/cat'], input: alert }) &&
    isDeepStrictEqual(job.delivery, { mode: 'announce', channel: 'telegram', to: owner });
}

export async function scheduleTimer(source: Origin, owner: string, seconds: number, now: () => number,
  current: () => boolean): Promise<string | undefined> {
  try {
    if (!current()) return;
    const home = homedir();
    const { date } = source.message;
    const received = now();
    if (!reserveTimer(source, owner, home)) return;
    if (typeof date !== 'number' || !Number.isSafeInteger(date) || date <= 0 ||
        !Number.isSafeInteger(seconds) || seconds <= 0 || seconds > 3600 ||
        !Number.isSafeInteger(received) || date * 1000 > received) return uncertain;
    const deadline = (date + seconds) * 1000;
    const name = 'timer-' + randomUUID();
    const args = [new Date(deadline).toISOString(), name, alert];
    if (!current()) return;
    const before = now();
    if (!Number.isSafeInteger(before) || date * 1000 > before) return uncertain;
    if (received >= deadline || before >= deadline) return alert;
    const { stdout, stderr } = await execute(join(home, 'bin/remind'), args, {
      encoding: 'utf8', timeout: 10000, killSignal: 'SIGKILL', maxBuffer: 65536,
    });
    // The CLI prints the job before warning on stderr that the scheduler is disabled.
    if (stderr.trim() || !confirmed(stdout, name, owner, deadline)) return uncertain;
    const after = now();
    if (!Number.isSafeInteger(after) || after < date * 1000) return uncertain;
    return after >= deadline ? alert : `Таймер на ${clock.format(deadline)} (Томск).`;
  } catch { return uncertain; }
}
