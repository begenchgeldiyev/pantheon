export type LimitsQuery = { kind: 'all' } | { kind: 'period'; name: string; period: string } |
  { kind: 'recheck'; name: string };
type Subscription = { name: string; quotaName?: string; tracked: boolean; active: boolean };
type Reading = { full: string; compact: string };
type Block = { name: string; periods: Map<string, Reading | null> };
type ResetCount = { name: string; value: number };
type Report = { time?: string; blocks: Block[]; counts: Map<string, ResetCount | null> };

const key = (text: string) => text.trim().replace(/ +/g, ' ').toLowerCase();
const unavailable = 'Лимиты сейчас недоступны. Подтвердить данные не удалось.';
const noReading = 'Недоступно. Подтвердить данные не удалось.';
const ambiguous = 'Неоднозначное название. Уточни подписку или период.';

function periodKey(label: string) {
  const value = key(label);
  if (/^(?:неделя|недельный|7 дней|weekly)$/.test(value)) return 'неделя';
  if (/^(?:день|сутки|дневной|суточный|24 часа|daily)$/.test(value)) return 'день';
  if (/^(?:месяц|месячный|monthly)$/.test(value)) return 'месяц';
  if (/^(?:пятичасовой|5-часовой|5 ?(?:ч|часов|h))$/.test(value)) return '5 часов';
  return value;
}

function selector(input: string) {
  const quoted = input.match(/^«([^«»]+)»$|^"([^"]+)"$/u);
  if (quoted) return safeName(quoted[1] ?? quoted[2]);
  if (/^(?:лимит[а-я]*|покуп[а-я]*|расход[а-я]*|меня|нас)$/iu.test(input)) return;
  // Leave prose to normal routing. Allow short product names like GPT Team 2.0 unquoted.
  if (/^[\p{L}\d](?:[\p{L}\d_-]|(?<=\d)\.(?=\d))*\+*$/u.test(input) ||
      /^[A-Z\d][A-Za-z\d_-]*(?: [A-Z][A-Za-z\d_-]*)?(?: \d+(?:\.\d+)?)?\+*$/.test(input)) return safeName(input);
}

export function parseLimits(text: string): LimitsQuery | undefined {
  if (text.length > 256) return;
  const input = text.trim().replace(/[.!?]+$/, '').replace(/[ \t]+/g, ' ').trim();
  if (/^(?:лимиты|лиммиты|лимиьы|лимиы|kbvbns|\/limits|покажи лимиты|какие у меня лимиты)$/iu.test(input))
    return { kind: 'all' };
  const check = input.match(/^(?:цифра выглядит неверно,? )?перепроверь (?:только (?:подписку )?|подписку |лимиты у (?:подписки )?)(.+)$/iu);
  if (check) {
    // Without a subscription cue, leave ordinary requests like «перепроверь только отчёт» alone.
    if (/^перепроверь только /iu.test(input) && !/^перепроверь только подписку /iu.test(input) &&
        !/^(?:[\p{L}\d]$|[«"A-ZА-ЯЁ])/u.test(check[1])) return;
    const name = selector(check[1]);
    if (name) return { kind: 'recheck', name };
    return;
  }
  const match = input.match(/^(?:а )?(?:(?:во сколько|когда) сбросится |покажи )?(недельный|дневной|суточный|месячный|пятичасовой|5-часовой)(?: лимит)? у (?:подписки )?(.+?)(?: (?:во сколько|когда) сбросится)?$/iu);
  if (match && /(?: лимит у | у подписки | сбросится(?: |$))/iu.test(input)) {
    const name = selector(match[2]);
    if (name) return { kind: 'period', name, period: periodKey(match[1]) };
  }
}

const zone = 'Asia/Tomsk';
const tomsk = new Intl.DateTimeFormat('ru-RU', {
  timeZone: zone, day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit',
});

function timestamp(value: unknown, allowDate = false) {
  if (typeof value !== 'string') return;
  const match = value.match(/^([1-9]\d{3})-(\d\d)-(\d\d)(T(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:\.\d+)?)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d))?$/);
  if (!match) return;
  const [, year, month, day, time] = match;
  const date = new Date(Date.UTC(+year, +month - 1, +day));
  if (date.toISOString().slice(0, 10) !== value.slice(0, 10)) return;
  if (!time) return allowDate ? day + '.' + month + '.' + year + ' (точного времени нет)' : undefined;
  const instant = Date.parse(value);
  if (Number.isFinite(instant)) return tomsk.format(instant).replace(',', '') + ' ' + zone;
}

// In slash labels only a separate version word may contain a dot.
function safeSlashes(value: string) {
  if (!value.includes('/')) return true;
  if (/(?<![\p{L}\d])\/|\/(?![\p{L}\d])/u.test(value)) return false;
  return value.split(' ').every(word => !word.includes('.') || /^\d+\.\d+$/.test(word));
}

function safeName(value: unknown) {
  if (typeof value === 'string' && /^[\p{L}\d ._()+/-]{1,72}$/u.test(value) && /[\p{L}\d]/u.test(value) && safeSlashes(value))
    return value.trim();
}

export function quotaLabel(row: Pick<Subscription, 'name' | 'quotaName'>) {
  return safeName(row.quotaName ?? row.name);
}

// Keep collisions visible even when a duplicate has no usable readings.
function put<T>(map: Map<string, T | null>, id: string, value: T) {
  map.set(id, map.has(id) ? null : value);
}

function addPeriod(block: Block, label: unknown, remaining: unknown, reset?: string, source?: unknown, observed?: string) {
  if (typeof label !== 'string' || !/^[\p{L}\d ._·()+/-]{1,72}$/u.test(label) || !key(label) || !safeSlashes(label)) return;
  const valid = typeof remaining === 'number' && Number.isFinite(remaining) && remaining >= 0 && remaining <= 100;
  const parts = [valid ? 'осталось ' + remaining + '%' : 'остаток неизвестен',
    reset ? 'сброс ' + reset : 'время сброса неизвестно',
    source === 'fresh' ? 'новое чтение' : source === 'cached' ? 'данные из кеша' : 'свежесть неизвестна'];
  if (observed) parts.push('наблюдение ' + observed);
  const result = source === 'failed' || (!valid && !reset) ? 'не удалось подтвердить' : parts.join(' · ');
  // Only fold generated wording into the compact heading. Labels are opaque.
  const prefix = label.trim() + ' — ';
  put(block.periods, periodKey(label), {
    full: prefix + result,
    compact: prefix + result.replace(/^осталось /, '').replaceAll(' ' + zone, ''),
  });
}

function jsonReport(raw: string): Report | undefined {
  const data = JSON.parse(raw);
  if (data?.version !== 1 || !Array.isArray(data.subscriptions)) return;
  const report: Report = { blocks: [], counts: new Map() };
  for (const item of data.subscriptions) {
    const name = safeName(item?.name);
    if (!name) continue;
    const block: Block = { name, periods: new Map() };
    report.blocks.push(block);
    if (Number.isSafeInteger(item.resets) && item.resets >= 0 && item.resets <= 99999)
      put(report.counts, key(name), { name, value: item.resets });
    if (!Array.isArray(item.periods)) continue;
    for (const p of item.periods)
      addPeriod(block, p?.period, p?.remaining, timestamp(p?.reset, true), p?.source, timestamp(p?.observedAt));
  }
  return report;
}

// A yearless report can legitimately include leap day.
const monthDays: Record<string, number> = {
  янв: 31, января: 31, фев: 29, февр: 29, февраля: 29, мар: 31, марта: 31,
  апр: 30, апреля: 30, май: 31, мая: 31, июн: 30, июня: 30,
  июл: 31, июля: 31, авг: 31, августа: 31, сен: 30, сент: 30, сентября: 30,
  окт: 31, октября: 31, ноя: 30, нояб: 30, ноября: 30, дек: 31, декабря: 31,
};

function legacyReset(value: string | undefined) {
  if (!value) return;
  if (/^в (?:[01]\d|2[0-3]):[0-5]\d$/.test(value)) return value + ' ' + zone + ' (дата не указана)';
  const date = value.match(/^(?:пн|вт|ср|чт|пт|сб|вс) (\d{1,2}) ([а-я]{3,10})$/u);
  if (date && +date[1] > 0 && +date[1] <= monthDays[date[2]]) return value + ' (точного времени нет)';
}

function legacyReport(raw: string): Report | undefined {
  const lines = raw.split(/\r?\n/);
  const time = lines.shift()?.match(/^\*\*Осталось лимитов · ((?:[01]\d|2[0-3]):[0-5]\d)\*\*$/)?.[1];
  if (!time) return;
  const report: Report = { time, blocks: [], counts: new Map() };
  let block: Block | undefined;
  let counts = false;
  for (const rawLine of lines) {
    const line = rawLine.trim();
    if (!line || /^[—─-]+$/.test(line)) continue;
    if (line.startsWith('**')) {
      counts = line === '**Сбросы**';
      const name = safeName(line.match(/^\*\*(.+)\*\*$/)?.[1]);
      block = !counts && name ? { name, periods: new Map() } : undefined;
      if (block) report.blocks.push(block);
    } else if (counts) {
      const count = line.match(/^(.+?) —(?: (.*))?$/);
      if (!count) { counts = false; continue; }
      const name = safeName(count[1]);
      if (!name) continue;
      if (/^\d{1,5}$/.test(count[2])) put(report.counts, key(name), { name, value: Number(count[2]) });
      else report.counts.set(key(name), null);
    } else if (block) {
      if (line.startsWith('Недоступно · ')) continue;
      const row = line.match(/^(.{1,72}) — осталось(?: ([^·]*))?(?: · сброс(?: (.*))?)?$/u);
      if (!row) { block = undefined; continue; }
      const percent = row[2]?.match(/^(100|\d{1,2})%$/);
      addPeriod(block, row[1], percent ? Number(percent[1]) : undefined, legacyReset(row[3]));
    }
  }
  return report;
}

function format(query: LimitsQuery, report: Report | undefined, inventory: Subscription[] | undefined) {
  if (!report && (!inventory || query.kind !== 'all')) return [unavailable];
  const reported = report?.blocks ?? [];
  const blocks = new Map<string, Block | null>();
  for (const block of reported) put(blocks, key(block.name), block);
  const rows: Subscription[] = inventory ?? reported.map(({ name }) => ({ name, tracked: true, active: false }));
  if (!inventory && report && query.kind === 'all') {
    for (const [id, count] of report.counts)
      if (count && !blocks.has(id)) rows.push({ name: count.name, tracked: true, active: false });
  }
  const names = new Map<string, Subscription | null>();
  const labels = new Map<string, Subscription | null>();
  // Hidden and missing connections participate in both uniqueness checks, never in the readings.
  for (const row of rows) {
    put(names, key(row.name), row);
    const label = quotaLabel(row);
    if (label) put(labels, key(label), row);
  }
  const lines: (string | Reading)[] = [], counts: string[] = [];
  for (const row of rows) {
    if (!row.tracked || (query.kind !== 'all' && key(query.name) !== key(row.name))) continue;
    const name = safeName(row.name);
    if (!name) { lines.push(unavailable); continue; }
    lines.push(name + (query.kind === 'all' && row.active ? ' · активна' : ''));
    const label = quotaLabel(row);
    if (!report || !label) { lines.push(noReading); continue; }
    const id = key(label);
    const block = blocks.get(id);
    if (!names.get(key(name)) || !labels.get(id) || block === null) {
      lines.push(ambiguous);
      continue;
    }
    const count = report.counts.get(id);
    if (query.kind === 'all' && count) counts.push(name + ' — ' + count.value);
    if (!block) { lines.push(noReading); continue; }
    if (query.kind === 'period') {
      const result = block.periods.get(query.period);
      lines.push(result === null ? ambiguous : result ?? 'Для этого периода нет данных.');
      continue;
    }
    if (!block.periods.size) lines.push(noReading);
    for (const result of block.periods.values()) lines.push(result ?? ambiguous);
  }
  if (!lines.length) return ['Данные по подписке недоступны. Уточни название.'];
  if (query.kind === 'all') lines.unshift(report?.time ? 'Лимиты · время отчёта ' + report.time : 'Лимиты');
  if (counts.length) lines.push('Сбросы', ...counts);
  return lines;
}

export async function answerLimits(query: LimitsQuery, read: () => Promise<string>, inventory?: Subscription[],
  frame: { heading?: string; notices?: string[] } = {}): Promise<string> {
  let report: Report | undefined;
  try {
    const raw = await read();
    if (Buffer.byteLength(raw) <= 16384) {
      const input = raw.trim();
      report = input.startsWith('{') ? jsonReport(input) : legacyReport(input);
    }
  } catch {
    // Keep the local inventory even when the helper fails or emits invalid JSON.
  }
  const limit = 3800;
  const lines = format(query, report, inventory);
  const render = (mode: keyof Reading) => {
    const output = lines.map(line => typeof line === 'string' ? line : line[mode]);
    if (mode === 'compact' && lines.some(line => typeof line !== 'string' && line.full !== line.compact))
      output.splice(1, 0, 'Остаток в процентах · время в ' + zone);
    if (frame.heading) output.unshift(frame.heading);
    if (frame.notices) output.push(...frame.notices);
    return output.join('\n');
  };
  const full = render('full');
  if (full.length <= limit) return full;
  const compact = render('compact');
  if (compact.length <= limit) return compact;
  const notice = '\nОтчёт сокращён. Уточни подписку или период.';
  return compact.slice(0, compact.lastIndexOf('\n', limit - notice.length)) + notice;
}
