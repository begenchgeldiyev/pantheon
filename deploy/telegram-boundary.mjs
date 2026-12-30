// This module runs in the staged gateway, before the ordinary plugin dispatch.
import {a as snapshot} from './runtime-snapshot-CHOx-IX-.mjs';
import {o as normalizeTarget, s as parseTarget} from './targets-CsXx-Ab0.mjs';
import {n as defaultTelegramAccount} from './account-selection-UmyVcX3v.mjs';
import {c as metadata, j as setMetadata, m as hostNotice, o as copyMetadata, x as terminalContent} from './reply-payload-ZGNrJSsP.mjs';
import {researchAuthority,zeusResearch} from './pantheon-zeus-research.mjs';
import {sharedQuotaSource} from './pantheon-agent-profiles.mjs';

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

// Use the gateway's live registry and the same process-local route cooldowns as pinRun.
export function forumQuotaSource(scope,admit){
  const cfg=scheduledConfig(scope,admit);
  return cfg?sharedQuotaSource(cfg):null;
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
  const research=zeusResearch(config,()=>{
    const live=snapshot();
    const current=live && forums(live);
    return current?.length===1 && current[0].accountId===accountId && current[0].peer?.kind==='group' &&
      String(current[0].peer.id)===forum && globalThis[Symbol.for('pantheon.telegram.admission')]===admit ? live : null;
  });
  return await admit(accountId, update, research) === true;
}

export function protectedTurn(sessionKey) {
  return /^agent:hestia:/i.test(sessionKey ?? '');
}

// The plugin owns preferences and synthesis. Only replace the payload, leaving
// routing, submission and uncertain outcomes with the original SDK caller.
async function formatOwnerText(payload,account,to,session,messageId) {
  const format=globalThis[Symbol.for('pantheon.telegram.reply-format')];
  const chat=/^(?:telegram:)?([1-9]\d{0,18})$/.exec(to)?.[1];
  const {text}=payload;
  if(typeof format!=='function'||!chat||!account||typeof text!=='string'||!text.trim()||
     ['NO_REPLY','REPLY_SKIP','ANNOUNCE_SKIP','HEARTBEAT_OK'].includes(text.trim())||
     !terminalContent(payload)||hostNotice(payload)||payload.failure||payload.mediaUrl||payload.mediaUrls?.length||
     payload.attachments?.length||payload.audioAsVoice||payload.spokenText||payload.ttsSupplement||
     payload.location||payload.presentation||payload.interactive||payload.channelData||payload.btw)return payload;
  const facts=metadata(payload);
  if(facts?.runFailureReply||facts?.terminalProviderError||facts?.queueAdmissionNotice||facts?.ttsExplicit)return payload;
  const cfg=snapshot();
  const telegram=cfg?.channels?.telegram;
  if(!telegram||telegram.enabled===false||cfg.plugins?.enabled===false)return payload;
  const plugin=cfg?.plugins?.entries?.['pantheon-dialogue'];
  if(plugin?.enabled===false||plugin?.config?.account!==account||
     !cfg.commands?.ownerAllowFrom?.includes(`telegram:${chat}`)||
     !cfg.agents?.entries?.[session.split(':')[1]]||telegram.accounts?.[account]?.enabled===false)return payload;
  const result=await format({account,chat,session,...messageId?{messageId}:{},text});
  if(result?.audioAsVoice===true&&result.mediaUrl)
    return copyMetadata(payload,{...payload,text:undefined,mediaUrl:result.mediaUrl,audioAsVoice:true});
  return result?.text?copyMetadata(payload,{...payload,text:result.text}):payload;
}

export async function formatTelegramFinal(payload,context,messageId) {
  if(!messageId||context.channelId!=='telegram'||context.sessionKey!=='agent:zeus:main'||
     !context.senderId||context.conversationId?.replace(/^telegram:/,'')!==context.senderId)return payload;
  const formatted=await formatOwnerText(payload,context.accountId,context.conversationId,context.sessionKey,messageId);
  // Native metadata follows payload copies without becoming model or Telegram data.
  return formatted===payload?payload:setMetadata(formatted,{pantheonFormattedReply:true});
}

export function formatSpecialistReply(payload,input,agent,account,to) {
  const source=input.pantheonSource;
  if(!['main','seneca'].includes(agent)||input.sessionKey!==`agent:${agent}:main`||
     input.sourceReplySessionKey!==input.sessionKey||source?.kind!=='inter_session'||
     source.sourceSessionKey!=='agent:zeus:main'||source.sourceChannel!=='telegram'||
     source.sourceTool!=='sessions_send')return payload;
  // The tool may leave accountId implicit. Use Telegram's own selection and
  // refuse ambiguous defaults or a changed route. Never override its target.
  if(account==null) {
    const cfg=snapshot();
    if(!cfg||!input.cfg)return payload;
    const selected=defaultTelegramAccount(cfg);
    if(selected.shouldWarnMissingDefault||selected.accountId!==defaultTelegramAccount(input.cfg).accountId)return payload;
    account=selected.accountId;
  }
  return formatOwnerText(payload,account,to,input.sessionKey);
}

// Keep this distinct from both a native request timeout (which the SDK
// reconciles by resubmission) and a successful message action.
export class UnknownSpecialistSubmission extends Error {
  constructor(chatId,cause) {
    super('Telegram submission outcome unknown',{cause});
    this.receipt={status:'unknown',pantheonFormattedReply:true,chatId,
      message:'Do not resend. End with NO_REPLY.'};
  }
}

export async function submitSpecialistReply(to,request) {
  try {
    return await request();
  } catch(error) {
    const {u:provenNotSent}=await import('./delivery-recovery.shared-LpqALh5u.mjs');
    const {p:safeToRetry,g:rejected}=await import('./fetch-transport-CVypkW4U.mjs');
    // The gateway can flatten a lost acknowledgement to bare UNAVAILABLE.
    // Structured outcomes such as queue custody still belong to the SDK.
    if(error?.requestSent===false||error?.requestDispatched===false||
       (error?.name==='GatewayTransportError'&&error.requestDispatched!==true)||
       (error?.name==='GatewayClientRequestError'&&(error.code!=='UNAVAILABLE'||error.details!=null||error.retryable===true))||
       ['GatewayPayloadLimitError','GatewayProtocolRequestError',
        'MessageActionDeniedError','OutboundHandoffRejectedError','AbortError'].includes(error?.name)||
       provenNotSent(error)||safeToRetry(error)||rejected(error))throw error;
    throw new UnknownSpecialistSubmission(to.replace(/^telegram:/,''),error);
  }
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
