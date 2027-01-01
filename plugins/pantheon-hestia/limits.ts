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

const normalize = (value: string) => value.trim().replace(/ +/g, ' ').toLowerCase();

// Keep the helper's aliases in sync with pantheon-dialogue, but only print known periods.
function period(label: unknown) {
  if (typeof label !== 'string') return;
  const name = normalize(label);
  if (/^(?:неделя|недельный|7 дней|weekly)$/.test(name)) return 'Неделя';
  if (/^(?:день|сутки|дневной|суточный|24 часа|daily)$/.test(name)) return 'День';
  if (/^(?:месяц|месячный|monthly)$/.test(name)) return 'Месяц';
  if (/^(?:пятичасовой|5-часовой|5 ?h)$/.test(name)) return '5 ч';
  if (name === 'окно') return 'Окно';
  if (name === 'час') return '1 ч';
  const hours = name.match(/^(?:окно (?:· )?)?([1-9]\d?) ?ч(?:ас|аса|асов|\.)?$/u);
  if (hours) return hours[1] === '24' ? 'День' : hours[1] + ' ч';
}

const tomsk = new Intl.DateTimeFormat('ru-RU', {
  timeZone: 'Asia/Tomsk', day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit',
});

function timestamp(value: unknown, allowDate = false) {
  if (typeof value !== 'string') return;
  const match = value.match(/^([1-9]\d{3})-(\d\d)-(\d\d)(T(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:\.\d+)?)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d))?$/);
  if (!match) return;
  const [, year, month, day, time] = match;
  const date = new Date(Date.UTC(+year, +month - 1, +day));
  if (date.toISOString().slice(0, 10) !== value.slice(0, 10)) return;
  if (!time) return allowDate ? day + '.' + month + '.' + year + ' (точное время неизвестно)' : undefined;
  const instant = Date.parse(value);
  if (Number.isFinite(instant)) return tomsk.format(instant).replace(',', '');
}

const months = [
  'янв января', 'фев февр февраля', 'мар марта', 'апр апреля', 'май мая', 'июн июня',
  'июл июля', 'авг августа', 'сен сент сентября', 'окт октября', 'ноя нояб ноября', 'дек декабря',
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

type Reading = {period?: unknown; remaining?: unknown; reset?: string; source?: unknown; observed?: string};

function jsonReadings(raw: string, key: string): Reading[] | undefined {
  let data;
  try { data = JSON.parse(raw); } catch { return; }
  if (data?.version !== 1 || !Array.isArray(data.subscriptions)) return;
  const matches = data.subscriptions.filter((s: {name?: unknown}) =>
    typeof s?.name === 'string' && normalize(s.name) === key);
  if (matches.length !== 1 || !Array.isArray(matches[0].periods)) return;
  return matches[0].periods.map((p: Record<string, unknown> | null) => ({
    period: p?.period, remaining: p?.remaining, source: p?.source,
    reset: timestamp(p?.reset, true), observed: timestamp(p?.observedAt),
  }));
}

function legacyReadings(raw: string, key: string): Reading[] | undefined {
  const lines = raw.split(/\r?\n/);
  let start = -1;
  for (const [i, line] of lines.entries()) {
    const heading = line.trim().match(/^\*\*([^*]+)\*\*$/)?.[1];
    if (!heading || normalize(heading) !== key) continue;
    if (start !== -1) return;
    start = i;
  }
  if (start < 0) return;

  const rows: Reading[] = [];
  const priorPeriods = new Set<string>();
  let duplicatesOnly = false;
  for (const rawLine of lines.slice(start + 1)) {
    const line = rawLine.trim();
    if (line.startsWith('**')) break;
    if (!line || /^[—─-]+$/.test(line)) {
      // Zeus skips these lines within a block. Later labels can invalidate earlier readings only.
      duplicatesOnly = true;
      continue;
    }
    if (/^Недоступно · .+$/u.test(line)) {
      if (!duplicatesOnly) rows.push({});
      continue;
    }
    // Masks belong in values, never in labels. Validate each field independently.
    const row = line.match(/^([^*\r\n]{1,72}) — (?:осталось(?: ([^·\r\n]*))?(?: · сброс(?: (.*))?)?|сброс(?: (.*))?)$/u);
    if (!row) {
      // An unknown line may begin another subscription. Never resume after it.
      if (!duplicatesOnly) rows.push({});
      break;
    }
    const name = period(row[1]);
    if (duplicatesOnly) {
      if (name && priorPeriods.has(name)) rows.push({period: name});
      continue;
    }
    if (name) priorPeriods.add(name);
    const percent = row[2]?.match(/^((?:100|\d{1,2})(?:\.\d+)?)%$/);
    rows.push({period: row[1], remaining: percent ? Number(percent[1]) : undefined,
      reset: resetTime(row[3] ?? row[4] ?? '')});
  }
  return rows;
}

export function formatLimits(raw: string, key: string): string {
  if (typeof raw !== 'string' || typeof key !== 'string' || Buffer.byteLength(raw) > 16384) return limitsUnavailable;
  const id = normalize(key);
  if (!id || /[*\r\n]/.test(key) || id === 'сбросы' || id.startsWith('осталось лимитов · ')) return limitsUnavailable;
  const input = raw.trim();
  const json = input.startsWith('{');
  const rows = json ? jsonReadings(input, id) : input.startsWith('**') && legacyReadings(input, id);
  if (!rows) return limitsUnavailable;

  const readings = new Map<string, string | null>();
  let partial = false;
  for (const row of rows) {
    const name = period(row.period);
    if (!name) {
      partial = true;
      continue;
    }
    const {remaining, reset, source, observed} = row;
    const valid = typeof remaining === 'number' && Number.isFinite(remaining) && remaining >= 0 && remaining <= 100;
    // Even an unusable reading counts when checking for duplicate periods.
    if (readings.has(name) || source === 'failed' || (!valid && !reset)) {
      readings.set(name, null);
      partial = true;
      continue;
    }
    const left = valid ? `осталось ${remaining}%` : 'остаток неизвестен';
    const parts = [left, reset ? 'сброс ' + reset : 'срок сброса неизвестен'];
    if (source === 'cached') parts.push('данные из кеша');
    else if (json && source !== 'fresh') parts.push('свежесть неизвестна');
    if (observed) parts.push('замер ' + observed);
    readings.set(name, `${name} — ${parts.join(', ')}.`);
  }
  const lines = [...readings.values()].filter(Boolean);
  if (!lines.length) return limitsUnavailable;
  const reply = ['Лимиты всей подписки Гестии (время по Томску)', ...lines];
  if (partial) reply.push('Часть данных недоступна.');
  const text = reply.join('\n');
  return text.length <= 3800 ? text : limitsUnavailable;
}
