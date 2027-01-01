import { lstatSync, realpathSync } from 'node:fs';
import { dirname, isAbsolute, join } from 'node:path';
import { publish, readPrivate, type Origin } from './controls.ts';
import { reserveTimer } from './timer.ts';

type Task = { text: string; done: boolean };
type Project = { name: string; tasks: Task[] };
type State = { version: 1; account: string; owner: string; projects: Project[]; seen: string[] };
type Command =
  | { op: 'clarify' }
  | { op: 'show'; project: string; all: boolean; dative: boolean; target?: 'quoted' | 'ambiguous' }
  | { op: 'add'; project: string; proposal: string }
  | { op: 'done' | 'remove'; project?: string; task: string }
  | { op: 'rename'; project: string; change: string }
  | { op: 'followup'; task: string; proposal: string };

const clarify = 'Какой проект и какую задачу ты имеешь в виду?';
const clarifyChange = 'Какое изменение внести в список задач?';
const tooLong = 'Слишком длинный список. Изменения не сохранены.';
const spaces = (text: string) => text.replace(/[\t\p{Zs}]+/gu, ' ');
const key = (text: string) => spaces(text).toLowerCase().replace(/ё/g, 'е');
const same = (a: string, b: string) => key(a) === key(b);
const dativeEnding = /[бвгджзклмнпрстфхцчшщ]$/u;
const projectSeparator = /( *[,/&+] *| (?:и|а также) )/iu;

function projectNames(name: string, dative: boolean) {
  const base = key(name);
  return dative && dativeEnding.test(base) ? [base, base + 'у'] : [base];
}

function unquote(text: string) {
  const name = text.trim();
  const end = name.slice(-1);
  return ['«»', '“”', '„“', '""', "''"].includes(name[0] + end) &&
    name.indexOf(end, 1) === name.length - 1 ? name.slice(1, -1).trim() : name;
}

// Only one pair of quotes around the entire target makes «А и Б» a
// single name. Keep lookups read-only even when they need clarification.
function resolveProjectTarget(command: Extract<Command, { project?: string }>): Command {
  const { project } = command;
  if (project === undefined) return command;
  const name = unquote(project);
  const quoted = name !== project.trim();
  const ambiguous = !quoted && projectSeparator.test(name);
  if (command.op === 'show' && (quoted || ambiguous)) {
    return { ...command, project: name, target: quoted ? 'quoted' : 'ambiguous' };
  }
  if (ambiguous) return { op: 'clarify' };
  return { ...command, project: name };
}

function items(text: string) {
  return text.split(/,\s*|\s+и\s+/iu).map(unquote);
}

function parse(raw: string): Command | undefined {
  const text = spaces(raw.trim().replace(/[.!?]+$/, ''));
  // The text to summarize can itself look like a follow-up.
  if (/^составь список из этого текста(?:$|[,:.\s])/iu.test(text)) return;
  const add = text.match(/^в задачи проекта (.+?),? добавь[,:]? (.+)$/iu) ??
    text.match(/^запомни задачи проекта (.+?): *(.+)$/iu) ??
    text.match(/^запомни задачи проекта (.+?), *(.+)$/iu);
  if (add) return resolveProjectTarget({ op: 'add', project: add[1], proposal: add[2] });
  const show = text.match(/^покажи (?:(все|открытые) )?задачи проекта (.+)$/iu);
  if (show) return resolveProjectTarget({ op: 'show', project: show[2], all: show[1]?.toLowerCase() === 'все', dative: false });
  const left = text.match(/^покажи,? что осталось по (?:проекту )?(.+)$/iu);
  if (left) return resolveProjectTarget({ op: 'show', project: left[1], all: false, dative: true });
  const rename = text.match(/^переименуй задачу (.+) в проекте (.+)$/iu);
  if (rename) return resolveProjectTarget({ op: 'rename', project: rename[2], change: rename[1] });
  const complete = text.match(/^отметь задачу (.+?) выполненной(?: в проекте (.+))?$/iu);
  if (complete) return resolveProjectTarget({ op: 'done', task: unquote(complete[1]), project: complete[2] });
  if (/^отметь задачу .+? выполненной(?:\s|[,.;:!?…—])/iu.test(text)) return { op: 'clarify' };
  // Match the final qualifier so a title can itself end in «из проекта».
  const remove = text.match(/^удали задачу (.+) из проекта (.+)$/iu) ??
    text.match(/^удали задачу (.+)$/iu);
  if (remove) return resolveProjectTarget({ op: 'remove', task: unquote(remove[1]), project: remove[2] });
  const follow = text.match(/^(.+?) уже готов[аоы]?(?:[,.]|\?[.!?]*)? (?:и )?ещ[её] нуж(?:ен|на|но|ны) (.+)$/iu);
  if (follow) return { op: 'followup', task: unquote(follow[1]), proposal: follow[2] };
}

function valid(text: string) {
  return typeof text === 'string' && text.length <= 256 && text === text.trim() &&
    /[\p{L}\d]/u.test(text) && !/[\p{C}\p{Zl}\p{Zp}\[\]«»“”„"]|MEDIA:/iu.test(text);
}

function unique(values: string[]) {
  return new Set(values.map(key)).size === values.length;
}

function load(file: string, account: string, owner: string): State {
  let state: State;
  try { state = readPrivate(file); }
  catch (error) {
    if ((error as NodeJS.ErrnoException).code !== 'ENOENT') throw error;
    return { version: 1, account, owner, projects: [], seen: [] };
  }
  if (state.version !== 1 || state.account !== account || state.owner !== owner ||
      !Array.isArray(state.seen) || !state.seen.every(id => typeof id === 'string' && /^[1-9]\d{0,18}$/.test(id)) ||
      !Array.isArray(state.projects) || !state.projects.every(p => valid(p.name) &&
        Array.isArray(p.tasks) && p.tasks.every(t => valid(t.text) && typeof t.done === 'boolean') &&
        unique(p.tasks.map(t => t.text)) && list(p, true).length <= 3800) ||
      !unique(state.projects.map(p => p.name))) throw Error();
  return state;
}

function list(project: Project, all: boolean) {
  const lines = project.tasks.filter(t => all || !t.done).map(t => t.done ? '✓ ' + t.text + ' — выполнено' : '• ' + t.text);
  return 'Проект «' + project.name + '»\n' + (lines.join('\n') || (all ? 'Задач нет.' : 'Открытых задач нет.'));
}

// Both titles can contain « в ». Match every possible old title before
// choosing a split. Quotes around the old title exclude shorter prefixes.
function resolveRename(project: Project, change: string) {
  const matches = [];
  for (const { index } of change.matchAll(/(?= в )/giu)) {
    const name = unquote(change.slice(0, index));
    const task = project.tasks.find(t => same(t.text, name));
    if (task) matches.push({ task, replacement: unquote(change.slice(index + 3)) });
  }
  if (matches.length !== 1) return;
  const { task, replacement } = matches[0];
  if (!valid(replacement) || project.tasks.some(t => t !== task && same(t.text, replacement))) return;
  return { task, replacement };
}

// Check free text after consuming the supported clauses and project suffix.
// A standalone «не» negates a write regardless of the following verb form.
function unclearName(text: string, field: 'project' | 'task') {
  if (/[;!…]|[.:](?=\s|$)|\s[-–—]\s|(?:^|,\s*)а\s/iu.test(text)) return true;
  const words = key(text).match(/[\p{L}\d]+/gu) ?? [];
  return words.some((word, i) =>
    /^(?:не|нет|нельзя|но|или|либо|отмена|отмени(?:те|ть)?)$/u.test(word) ||
    word === 'без' && /^(?:записи|сохранения|добавления|внесения|изменений)$/u.test(words[i + 1] ?? '') ||
    /^(?:добавь|запиши|запомни|отметь|удали|переименуй|напомни|запланируй|поставь|покажи)$/u.test(word) ||
    /^проект(?:а|е|у|ом)?$/u.test(word) && i + 1 < words.length && (i > 0 || field === 'task'));
}

// Keep separators literal and allow each part of «Маяк и Атлас» to inflect
// independently. Neither part alone is a mention of the saved project.
function mentionsProject(text: string, projects: Project[], except?: string) {
  const phrase = key(text);
  const word = String.raw`[\p{L}\p{M}\p{N}_]`;
  return projects.some(p => {
    if (except !== undefined && same(p.name, except)) return false;
    const pattern = key(p.name).split(projectSeparator)
      .map(part => RegExp.escape(part) + (dativeEnding.test(part) ? 'у?' : '')).join('');
    return new RegExp(`(?<!${word})${pattern}(?!${word})`, 'u').test(phrase);
  });
}

function apply(state: State, cmd: Command, raw: string): { text?: string; changed?: boolean } | undefined {
  if (cmd.op === 'clarify') return { text: clarifyChange };
  if (cmd.op === 'show' && cmd.target === 'ambiguous') {
    if (cmd.dative && !mentionsProject(cmd.project, state.projects)) return;
    return { text: 'Какой проект ты имеешь в виду?' };
  }
  const additions = 'proposal' in cmd ? items(cmd.proposal) : [];
  if (('project' in cmd && cmd.project !== undefined && (!valid(cmd.project) || / или /iu.test(cmd.project))) ||
      ('task' in cmd && !valid(cmd.task)) || !additions.every(valid)) return { text: clarify };

  if (cmd.op === 'show') {
    const inflect = cmd.dative && cmd.target !== 'quoted';
    const matches = state.projects.filter(p => projectNames(p.name, inflect).includes(key(cmd.project)));
    if (!matches.length) return cmd.dative ? undefined : { text: 'Такого проекта в списке задач нет.' };
    return { text: matches.length === 1 ? list(matches[0], cmd.all) : 'Какой проект ты имеешь в виду?' };
  }

  const matches = 'task' in cmd ? state.projects.filter(p =>
    (cmd.op === 'followup' || cmd.project === undefined || same(p.name, cmd.project)) &&
    p.tasks.some(t => same(t.text, cmd.task))) : [];
  // Let ordinary conversation through once. A future project could match
  // these words, so remember the ID even when there is no reply.
  if (cmd.op === 'followup' && !matches.length) return;
  if (raw.includes('?') || ('project' in cmd && cmd.project && unclearName(cmd.project, 'project'))) return { text: clarifyChange };
  // Record the attempted command without changing either list. A replay
  // after a qualified deletion could otherwise target the other project.
  if ('task' in cmd && matches.length !== 1) return { text: matches.length ? 'В каком проекте изменить задачу?' : clarify };
  if ('proposal' in cmd) {
    const target = cmd.op === 'add' ? cmd.project : matches[0].name;
    if (cmd.op === 'followup' && (additions.length !== 1 || same(cmd.task, additions[0]) ||
        matches[0].tasks.some(t => t.done && same(t.text, additions[0])))) return { text: clarifyChange };
    if (additions.some(item => unclearName(item, 'task')) ||
        mentionsProject(cmd.proposal, state.projects, target)) return { text: clarifyChange };
  }

  let project: Project;
  let result = '';
  if (cmd.op === 'add') {
    project = state.projects.find(p => same(p.name, cmd.project)) ?? { name: cmd.project, tasks: [] };
    if (!state.projects.includes(project)) state.projects.push(project);
  } else if (cmd.op === 'rename') {
    const target = state.projects.find(p => same(p.name, cmd.project));
    if (!target) return { text: clarify };
    const edit = resolveRename(target, cmd.change);
    if (!edit) return { text: 'Укажешь старое и новое названия задачи в кавычках?' };
    if (unclearName(edit.replacement, 'task') ||
        mentionsProject(edit.replacement, state.projects, target.name)) return { text: clarifyChange };
    project = target;
    edit.task.text = edit.replacement;
    result = 'Новая формулировка задачи — «' + edit.task.text + '».';
  } else {
    project = matches[0];
    const task = project.tasks.find(t => same(t.text, cmd.task))!;
    if (cmd.op === 'remove') {
      project.tasks.splice(project.tasks.indexOf(task), 1);
      result = 'Удалил задачу «' + task.text + '».';
    } else {
      task.done = true;
      result = 'Отметил задачу «' + task.text + '» выполненной.';
    }
  }
  for (const text of additions) {
    const existing = project.tasks.find(t => same(t.text, text));
    if (!existing) project.tasks.push({ text, done: false });
    result += '\n' + (existing ? 'Уже в списке — ' : 'Добавил ') + '«' + text + '».';
  }
  const text = 'Проект «' + project.name + '»\n' + result.trim();
  if (text.length > 3800 || list(project, true).length > 3800) return { text: tooLong };
  return { text, changed: true };
}

// One gateway owns the DM. Keep lookup, mutation and publication synchronous
// so no other dispatch can interleave. Never evict IDs when deleting tasks.
export function taskCommand(raw: string, source: Origin, owner: string, current: () => boolean, mode: 'draft' | 'execute') {
  const { account, message } = source;
  if (message.message_id <= 0 || message.is_topic_message || message.direct_messages_topic ||
      Object.keys(message).some(k => k.startsWith('forward_')) ||
      (Array.isArray(message.entities) && message.entities.some(e => ['blockquote', 'expandable_blockquote'].includes(e.type)))) return;
  const normalized = raw.replace(/[？⁇⁈⁉]/gu, '?');
  const cmd = parse(normalized);
  if (!cmd) return;
  const unavailable = mode === 'draft'
    ? 'Не удалось сохранить защиту от повтора. Фрагмент не добавлен в заметки.'
    : 'Список задач сейчас недоступен. Не удалось подтвердить изменения.';
  try {
    const profile = process.env.PANTHEON_PROFILE_FILE;
    if (!profile || !isAbsolute(profile) || !/^[a-zA-Z0-9_-]{1,64}$/.test(account) || !current()) return unavailable;
    // Draft voice messages are already reserved by dispatch. Claim standalone
    // voice commands, including lookups, before accessing the task file.
    if (mode === 'execute' && message.voice && !reserveTimer(source, owner)) return '';
    const dir = dirname(profile);
    const stat = lstatSync(dir);
    if (!stat.isDirectory() || stat.uid !== process.getuid?.() || stat.mode & 0o077 || realpathSync(dir) !== dir) return unavailable;
    const file = join(dir, 'tasks.' + account + '.' + owner + '.json');
    if (file === profile) return unavailable;
    const state = load(file, account, owner);
    const id = String(message.message_id);
    if (state.seen.includes(id)) return '';
    if (mode === 'execute' && cmd.op === 'show') return apply(state, cmd, normalized)?.text;
    // Drafts and rejected writes consume only the ID. Stage the entire edit
    // separately so rejecting a combined update cannot publish half of it.
    state.seen.push(id);
    const next = { ...state, projects: structuredClone(state.projects) };
    const result = mode === 'execute' ? apply(next, cmd, normalized) : undefined;
    if (!current()) return unavailable;
    if (result?.changed && Buffer.byteLength(JSON.stringify(next)) > 65536) {
      publish(file, state);
      return tooLong;
    }
    publish(file, result?.changed ? next : state);
    return result?.text;
  } catch { return unavailable; }
}
