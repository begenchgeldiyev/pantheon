import {execFile} from 'node:child_process';
import {homedir} from 'node:os';
import {promisify} from 'node:util';

export const limitsUnavailable = 'Лимиты подписки Гестии сейчас недоступны.';

export function isLimitsQuestion(text: unknown): boolean {
  if (typeof text !== 'string') return false;
  const words = text.trim().toLowerCase().replace(/\s+/gu, ' ');
  return /^(?:гестия(?: | ?[,.!:?—-] ?))?(?:лимиты|сколько токенов осталось|когда обновится лимит)[ .?!…]*$/u.test(words);
}

export async function readLimits(): Promise<string> {
  try {
    const {stdout} = await promisify(execFile)(homedir() + '/bin/ai-limits', [], {
      timeout: 15000, killSignal: 'SIGKILL', maxBuffer: 16384, encoding: 'utf8',
      env: {...process.env, LIMITS_TZ: 'Asia/Tomsk'},
    });
    return stdout;
  } catch {
    // execFile errors can contain both streams of the private report.
    throw Error(limitsUnavailable);
  }
}

const periods = new Map([
  ['час', '1 ч'], ['окно', 'Окно'], ['день', 'День'], ['сутки', 'День'],
  ['неделя', 'Неделя'], ['месяц', 'Месяц'],
]);

function period(label: string) {
  const name = label.toLowerCase();
  const hours = name.match(/^(?:окно (?:· )?)?([1-9]\d?) ?ч(?:ас|аса|асов|\.)?$/u);
  return hours ? `${hours[1]} ч` : periods.get(name);
}

const months = [
  'янв января', 'фев февраля', 'мар марта', 'апр апреля', 'май мая', 'июн июня',
  'июл июля', 'авг августа', 'сен сент сентября', 'окт октября', 'ноя ноября', 'дек декабря',
];

function resetTime(value: string) {
  if (/^в (?:[01]\d|2[0-3]):[0-5]\d$/.test(value)) return value;
  const date = value.match(/^(пн|вт|ср|чт|пт|сб|вс) (\d{1,2}) ([а-я]{3,8})$/u);
  if (!date) return;
  const month = months.findIndex(names => names.split(' ').includes(date[3]));
  const day = Number(date[2]);
  if (month < 0 || day < 1 || day > [31,29,31,30,31,30,31,31,30,31,30,31][month]) return;
  return `${date[1]} ${day} ${date[3]} (точное время неизвестно)`;
}

export function formatLimits(raw: string, key: string): string {
  if (!key || key !== key.trim() || /[*\r\n]/.test(key) || key === 'Сбросы' ||
      key.startsWith('Осталось лимитов · ')) return limitsUnavailable;
  const lines = raw.split(/\r?\n/);
  const header = `**${key}**`;
  const start = lines.indexOf(header);
  if (start < 0 || lines.some((line, i) =>
    i !== start && line.trim().match(/^\*\*([^*]+)\*\*$/)?.[1].trim() === key)) return limitsUnavailable;

  const readings = new Map<string, string>();
  let partial = false;
  for (const line of lines.slice(start + 1)) {
    if (!line || /^[—─-]+$/.test(line) || /^\*\*.+\*\*$/.test(line)) break;
    // Never resume after a malformed heading or a diagnostic. The next
    // reading could belong to a different subscription.
    const row = line.match(/^([^*\r\n]{1,72}) — (?:осталось ([^ ]+)(?: · сброс(?: (.*))?)?|сброс (.+))$/u);
    if (!row) {
      partial = true;
      break;
    }
    const name = period(row[1]);
    if (!name) {
      partial = true;
      continue;
    }
    if (readings.has(name)) return limitsUnavailable;
    const percent = /^(?:100|[1-9]?\d)%$/.test(row[2]) ? row[2] : undefined;
    const reset = resetTime(row[3] ?? row[4] ?? '');
    if (!percent && !reset) {
      partial = true;
      continue;
    }
    const left = percent ? `осталось ${percent}` : 'остаток неизвестен';
    readings.set(name, `${name} — ${left}, ${reset ? 'сброс ' + reset : 'срок сброса неизвестен'}.`);
  }
  if (!readings.size) return limitsUnavailable;
  const reply = ['Лимиты всей подписки Гестии (время по Томску)', ...readings.values()];
  if (partial) reply.push('Часть данных недоступна.');
  const text = reply.join('\n');
  return text.length <= 3800 ? text : limitsUnavailable;
}
