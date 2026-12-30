// This module runs in the staged gateway, before the ordinary plugin dispatch.
import {a as snapshot} from './runtime-snapshot-CHOx-IX-.mjs';
import {o as normalizeTarget, s as parseTarget} from './targets-CsXx-Ab0.mjs';
import {issueRequest} from './pantheon-github-issue.mjs';
import {researchAuthority,zeusResearch} from './pantheon-zeus-research.mjs';

function forums(config) {
  return (config.bindings ?? []).filter(b => b.agentId?.trim().toLowerCase() === 'hestia' &&
    b.match?.channel === 'telegram').map(b => b.match);
}

function scheduledConfig({account,forum},admit){
  try {
    const cfg=snapshot();
    const matches=cfg&&forums(cfg);
    return typeof admit==='function'&&globalThis[Symbol.for('pantheon.telegram.admission')]===admit&&
      cfg?.agents?.entries?.hestia&&matches.length===1&&matches[0].accountId===account&&
      matches[0].peer?.kind==='group'&&String(matches[0].peer.id)===forum?cfg:null;
  } catch {return null;}
}

export function scheduledCurrent(scope,admit){
  return scheduledConfig(scope,admit)!==null;
}

export function scheduledAuthority(scope,admit){
  const cfg=scheduledConfig(scope,admit);
  return cfg?researchAuthority(cfg):null;
}

// Recreate authority on every poll, including the first after a cold start.
// A scheduled lookup never borrows a participant's turn or its profile pin.
export function scheduledResearch(scope,admit){
  const live=()=>scheduledConfig(scope,admit);
  const cfg=live();
  return cfg?zeusResearch(cfg,live,true):undefined;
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
  if(typeof admit !== 'function')return false;
  const forum=String(chat.id);
  const liveForum=()=>{
    const live=snapshot();
    const current=live && forums(live);
    return current?.length===1 && current[0].accountId===accountId && current[0].peer?.kind==='group' &&
      String(current[0].peer.id)===forum && globalThis[Symbol.for('pantheon.telegram.admission')]===admit ? live : null;
  };
  const owner='telegram:'+event.from?.id;
  const ownerForum=()=>{
    const cfg=liveForum();
    return cfg?.agents?.entries?.hestia&&cfg.commands?.ownerAllowFrom?.includes(owner)?cfg:null;
  };
  const issue=name==='message'&&config.commands?.ownerAllowFrom?.includes(owner)?
    issueRequest(event,accountId,ownerForum):undefined;
  // Bridge.current also checks this binding during final reply and delivery.
  return await admit(accountId,update,zeusResearch(config,issue?ownerForum:liveForum),issue)===true;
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
