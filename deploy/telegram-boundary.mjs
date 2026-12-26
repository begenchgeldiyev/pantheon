// This module runs in the staged gateway, before the ordinary plugin dispatch.
import {a as snapshot} from './runtime-snapshot-CHOx-IX-.mjs';
import {o as normalizeTarget, s as parseTarget} from './targets-CsXx-Ab0.mjs';

function forums(config) {
  return (config.bindings ?? []).filter(b => b.agentId?.trim().toLowerCase() === 'hestia' &&
    b.match?.channel === 'telegram').map(b => b.match);
}

export async function admitTelegram(config, accountId, update) {
  const bindings = forums(config);
  if (!bindings.length) return !config.agents?.entries?.hestia;
  // Telegram updates have one top-level event. Buttons carry the original
  // message one level deeper. Unknown shapes cannot establish a safe route.
  const events = Object.entries(update).filter(([name]) => name !== 'update_id');
  if (events.length !== 1) return false;
  const [name, event] = events[0];
  const chat = name === 'callback_query' ? event?.message?.chat : event?.chat;
  if (!Number.isSafeInteger(chat?.id)) return false;
  if (!bindings.some(b => String(b.peer?.id) === String(chat.id))) return true;
  if (bindings.length !== 1 || bindings[0].accountId !== accountId || bindings[0].peer.kind !== 'group') return false;
  const admit = globalThis[Symbol.for('pantheon.telegram.admission')];
  return typeof admit === 'function' && await admit(accountId, update) === true;
}

export function protectedTurn(sessionKey) {
  return /^agent:hestia:/i.test(sessionKey ?? '');
}

// Native hooks are best effort. A shared turn additionally requires a positive
// result from the trusted adapter, even when the plugin registry is empty.
export async function allowTelegram(stage, input) {
  const context = input.context ?? input;
  const key = input.sessionKey ?? context.sessionKey;
  const shared = protectedTurn(key);
  if ((input.channel ?? context.channelId) !== 'telegram') return !shared;
  try {
    const config = snapshot();
    if (!config) return false;
    const bindings = forums(config);
    const to = String(input.to ?? context.conversationId ?? '').trim();
    const {chatId, directMessagesTopicId} = parseTarget(normalizeTarget(to));
    const target = chatId.trim().replace(/^-0+(?=\d)/, '-');
    const match = bindings.find(b => String(b.peer?.id) === target);
    if (!shared) return !match;
    if (!match || bindings.length !== 1 || match.accountId !== context.accountId || match.peer.kind !== 'group' ||
        directMessagesTopicId !== undefined || target !== chatId) return false;
    const check = globalThis[Symbol.for('pantheon.telegram.outbound')];
    return typeof check === 'function' && await check(stage, input) === true;
  } catch {
    return false;
  }
}
