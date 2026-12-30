import { closeSync, constants, fstatSync, lstatSync, mkdirSync, openSync, readSync } from 'node:fs';
import { homedir } from 'node:os';
import { isAbsolute, join } from 'node:path';
import type { OpenClawPluginApi } from 'openclaw/plugin-sdk/plugin-entry';
import { originalCommand, publish, readPrivate, type Origin } from './controls.ts';

export type Reply = { account: string; chat: string; session: string; messageId?: string; text: string };
export type Speech = (reply: Reply) => ReturnType<OpenClawPluginApi['runtime']['tts']['textToSpeech']>;
type Mode = 'text' | 'voice';
export type Selection = { mode: Mode; text: string };
type Request = { text?: string; selection?: Selection };
type Preference = { mode: Mode; seen: string[] };
const missing = 'Пришли текст после двоеточия или ответь на сообщение с текстом.';
const unavailable = 'Не удалось проверить настройку формата ответов.';

// One gateway instance owns this DM. Keep only a mode and bounded Telegram
// request IDs on disk, including one-shot requests that must not be retried.
function preference(account: string, owner: string, id?: string, change?: Mode) {
  const dir = join(homedir(), '.local/state/pantheon/dialogue');
  const file = join(dir, account + '.' + owner + '.json');
  let state: Preference = { mode: 'text', seen: [] };
  if (id) mkdirSync(dir, { recursive: true, mode: 0o700 });
  try {
    const stat = lstatSync(dir);
    if (!stat.isDirectory() || stat.uid !== process.getuid?.() || stat.mode & 0o077) throw Error();
    state = readPrivate(file);
    if (!['text', 'voice'].includes(state.mode) || !Array.isArray(state.seen) ||
        state.seen.length > 128 || !state.seen.every(n => typeof n === 'string' && /^\d{1,19}$/.test(n))) throw Error();
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code !== 'ENOENT') throw error;
  }
  if (id) {
    if (state.seen.includes(id)) return;
    state.seen = [...state.seen.slice(-127), id];
    if (change) state.mode = change;
    publish(file, state);
  }
  return state.mode;
}

function intent(source: Origin, owner: string, last?: string): (Request & { change?: Mode }) | undefined {
  // Only one-shot speech may be requested via Reply. Validate the current
  // instruction separately and never parse the target as a command.
  const { reply_to_message: reply, ...current } = source.message;
  const raw = originalCommand(current, owner, source.transcript);
  if (typeof raw !== 'string' || current.message_id <= 0 || current.is_topic_message ||
      Object.keys(current).some(key => key.startsWith('forward_')) ||
      (Array.isArray(current.entities) && current.entities.some(e => ['blockquote', 'expandable_blockquote'].includes(e.type)))) return;
  const once = raw.match(/^\s*озвучь\s+только\s+это\s+сообщение\s+целиком[.!?]?[ \t]*(?:(?::[ \t]*|\r?\n)([\s\S]*))?\s*$/iu);
  if (once) {
    let text = once[1];
    if (text === undefined && reply === undefined) text = last;
    if (text === undefined && reply && typeof reply === 'object') {
      const target = reply as Origin['message'];
      if (target.chat?.type === 'private' && String(target.chat.id) === owner && target.message_thread_id === undefined && !target.is_topic_message)
        text = target.text ?? (typeof target.caption === 'string' ? target.caption : undefined);
    }
    return typeof text === 'string' && text.trim() ? { selection: { mode: 'voice', text } } : { text: missing };
  }
  if (reply !== undefined) return;
  const command = raw.trim().toLowerCase().replace(/[.!?]+$/, '').replace(/\s+/g, ' ');
  if (/^(?:(?:дальше|теперь|всегда) )?отвечай голосом$/.test(command)) return { change: 'voice' };
  if (/^(?:вернись к текстовым ответам|(?:(?:дальше|теперь|всегда) )?отвечай текстом)$/.test(command))
    return { change: 'text' };
  if (/^какой (?:сейчас )?режим ответов(?: (?:сейчас )?выбран)?$/.test(command)) return {};
  if (/^(?:теперь )?эти же слова текстом$/.test(command))
    return last ? { selection: { mode: 'text', text: last } } : { text: 'Нет предыдущего ответа в памяти. Пришли нужное сообщение.' };
}

export function voiceCommand(source: Origin, owner: string, last?: string): Request | undefined {
  const request = intent(source, owner, last);
  if (!request) return;
  try {
    const mode = preference(source.account, owner, String(source.message.message_id), request.change);
    if (!mode) return {};
    if (request.text || request.selection) return request;
    return { text: mode === 'voice' ? 'Выбран режим ответов голосом.' : 'Выбран режим ответов текстом.' };
  } catch { return { text: unavailable }; }
}

function usableAudio(path?: string) {
  if (!path || !isAbsolute(path)) return false;
  const fd = openSync(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    const header = Buffer.alloc(4);
    return fstatSync(fd).isFile() && readSync(fd, header, 0, header.length, 0) === 4 && header.toString() === 'OggS';
  } finally { closeSync(fd); }
}

export async function formatVoice(reply: Reply, once: boolean, speech?: Speech) {
  const { account, chat, text } = reply;
  try {
    if (!once && preference(account, chat) !== 'voice') return;
  } catch { return { text: text + '\n\n' + unavailable }; }
  try {
    const result = await speech?.(reply);
    if (result?.success === true && !result.error && result.voiceCompatible === true && result.audioAsVoice === true &&
        result.target === 'voice-note' && result.audioPath && usableAudio(result.audioPath))
      return { mediaUrl: result.audioPath, audioAsVoice: true as const };
    // Only extract the numeric limit from the pinned SDK's preflight error.
    const limit = result?.error?.match(/^Text too long \(\d+ chars, max (\d+)\)$/)?.[1];
    if (limit) return { text: text + '\n\nДля озвучки допустимо до ' + limit + ' символов. Текст оставлен целиком.' };
  } catch { /* Provider diagnostics and local paths stay private. */ }
  return { text: text + '\n\nНе удалось озвучить ответ. Оставляю текст.' };
}
