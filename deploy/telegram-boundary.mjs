// This module runs in the staged gateway, before the ordinary plugin dispatch.
import {t as listSkillCommandsForAgents} from './chat-commands-YWJsqdRG.mjs';
import {s as registerSkillsChangeListener} from './refresh-state-DQEO5OFV.mjs';
import {a as snapshot} from './runtime-snapshot-CHOx-IX-.mjs';
import {o as normalizeTarget, s as parseTarget} from './targets-CsXx-Ab0.mjs';
import {issueRequest} from './pantheon-github-issue.mjs';
import {n as defaultTelegramAccount} from './account-selection-UmyVcX3v.mjs';
import {c as metadata, j as setMetadata, m as hostNotice, o as copyMetadata, x as terminalContent} from './reply-payload-ZGNrJSsP.mjs';
import {r as projectChannelCommandText} from './command-source-DRJinArP.mjs';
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

// Keep in sync with the separately packaged portfolio webhook.
// Only resolves ambiguous spaces. Unregistered slash commands are still commands.
// Pinned getChatCommands().textAliases plus the retired Pantheon commands.
const commandAliases = new Set(`
  /help /commands /tools /skill /dashboard /learn /loop /status /goal /diagnostics /login /openclaw
  /allowlist /approve /context /btw /side /fork /export-session /export /export-trajectory /trajectory
  /tts /whoami /id /session /subagents /acp /agents /steer /tell /followup /config /mcp /plugins /plugin
  /debug /usage /stop /restart /update /activation /send /reset /new /name /compact /think /thinking
  /t /verbose /v /trace /fast /reasoning /reason /elevated /elev /exec /model /models /queue /bash
  /limits /subscriptions /portfolio
`.trim().split(/\s+/));

// Snapshot the pinned gateway-local catalog at monitor creation, before
// any sender or queue row is examined. Collect names even for collisions
// across agents, which the merged command menu would otherwise discard.
let catalogs = new WeakMap();
registerSkillsChangeListener(() => { catalogs = new WeakMap(); });
function telegramSkillNames(cfg) {
  let names = catalogs.get(cfg);
  if (!names) {
    names = new Set();
    listSkillCommandsForAgents({cfg, collectReservedNames:names});
    catalogs.set(cfg, names);
  }
  return names;
}

export function telegramSkillLookup(cfg) {
  telegramSkillNames(cfg);
  return name => telegramSkillNames(cfg).has(name);
}

function commandText(text, entities, check) {
  if (typeof text !== 'string') return false;
  if (!Array.isArray(entities)) return check(text);

  // Mark range boundaries in UTF-16 units, then mask the union in one pass.
  // Overlapping or out-of-order mentions must not change later offsets.
  let edges;
  const commands = new Set();
  for (const e of entities) {
    if (e?.type !== 'mention' && e?.type !== 'text_mention' && e?.type !== 'bot_command') continue;
    const {offset, length} = e;
    if (!Number.isInteger(offset) || !Number.isInteger(length) ||
        offset < 0 || length <= 0 || offset + length > text.length) continue;
    if (e.type === 'bot_command') {
      commands.add(offset);
      continue;
    }
    edges ??= new Int32Array(text.length + 1);
    edges[offset]++;
    edges[offset + length]--;
  }
  const explicit = offset => commands.has(offset);
  if (check(text, text, explicit)) return true;
  if (!edges) return false;
  const units = text.split('');
  for (let i = 0, depth = 0; i < units.length; i++) {
    depth += edges[i];
    if (depth) units[i] = ' ';
  }
  return check(units.join(''), text, explicit);
}

// Keep ECMAScript whitespace (including U+FEFF) as a command delimiter.
const ignoredFormats = /(?!\s)\p{Cf}/gu;
// Quotes, opening brackets and backticks can start a path after an address.
// A period attached to the address itself still separates a command.
const relativeDots = /(?:^|[\s\p{Quotation_Mark}\p{Ps}<`])\.{1,2}$/u;

// Match literal names (including ZWJ) before retrying without format controls.
// Remove only controls still present after masking, keeping both views aligned.
function checkMentionForms(text, raw, explicit, check) {
  // Some configured nicknames require trailing whitespace. Retry their
  // delimiters as spaces without moving the command or changing its arguments.
  const match = (input, source, commandAt) => {
    if (check(input, source, commandAt)) return true;
    const lead = input.slice(0, input.indexOf('/'));
    // Fold only trailing delimiters. Keep punctuation inside literal names
    // and don't turn a separate ./ or ../ into a command prefix.
    if (relativeDots.test(lead)) return false;
    let suffix;
    const delimiters = /[\p{L}\p{M}\p{N}_\p{So}]((?:(?![@_~\\])[\s\p{P}\p{S}\uFE0E\uFE0F])+)/gu;
    for (const run of lead.matchAll(delimiters)) suffix = run;
    if (!suffix || suffix.index + suffix[0].length !== lead.length) return false;
    const spaced = lead.slice(0, -suffix[1].length) + ' '.repeat(suffix[1].length);
    return spaced !== lead && check(spaced + input.slice(lead.length), spaced + source.slice(lead.length), commandAt);
  };
  if (match(text, raw, explicit)) return true;
  const clean = text.replace(ignoredFormats, '');
  if (clean === text) return false;
  const source = raw === text ? clean : raw.replace(ignoredFormats,
    (mark, index) => text.startsWith(mark, index) ? '' : mark);
  return match(clean, source, explicit && (offset => {
    // Restore the original UTF-16 slash offset only for ambiguous paths.
    for (const mark of text.matchAll(ignoredFormats)) {
      if (mark.index > offset) break;
      offset += mark[0].length;
    }
    return explicit(offset);
  }));
}

const pathMarker = /\/|\.[\p{L}\p{M}\p{N}_-]/u;
function startsWithCommand(text, raw = text, explicit, isSkill) {
  // Remove invisible format controls only after applying all UTF-16 ranges.
  const slash = text.indexOf('/');
  if (slash < 0) return false;
  const lead = text.slice(0, slash).replace(ignoredFormats, '').trimStart();
  if (lead) {
    // Punctuation alone is not an address. Only allow it after a username
    // or a mention removed before this slash, never one later in the text.
    const original = raw === text ? lead : raw.slice(0, slash).replace(ignoredFormats, '');
    const masked = raw !== text && original.replace(/\s/g, '') !== lead.replace(/\s/g, '');
    if (!masked && !lead.startsWith('@')) return false;
    // Test the path boundary before removing the address and its spacing.
    if (relativeDots.test(original)) return false;
    const rest = lead.replace(/@[\p{L}\p{M}\p{N}_]+/gu, '');
    if (/[@\\]|~$|[^\s\p{P}\p{S}\uFE0E\uFE0F]/u.test(rest)) return false;
  }
  const view = text.slice(slash).replace(ignoredFormats, '');
  const prefix = /^(\/[\p{L}\p{M}\p{N}_-]+)(@[\p{L}\p{M}\p{N}_]+)?/u.exec(view);
  if (!prefix) return false;
  const tail = view.slice(prefix[0].length);
  const marker = tail.search(pathMarker);
  const component = marker < 0 ? null : tail.slice(0, marker);
  if (component !== null && !/[\s:：]/u.test(component)) return false;
  if (!/^(?:$|[\s\p{P}\p{S}])/u.test(tail)) return false;

  // /new/file is unbroken, but /new followed by a masked mention and
  // /file projects to a command with an argument. Prefer that reading.
  const command = prefix[1].toLowerCase();
  if (prefix[2] || commandAliases.has(command) || isSkill?.(command.slice(1))) return true;
  if (raw !== text) {
    // A mention can also be inside an ordinary path such as /docs@alice/file.
    const [original] = raw.slice(slash + 1).split(/[\s:：]/u, 1);
    const visible = text.slice(slash + 1, slash + 1 + original.length);
    if (pathMarker.test(visible.replace(ignoredFormats, ''))) return !!explicit?.(slash);
  }
  if (!component || /[:：]|(?! )\s/u.test(component)) return true;
  // Before the first path marker, a separate /file, ./file, ../file,
  // ~/file or .filename is an argument. Symbols can still end a directory.
  const last = component.slice(component.lastIndexOf(' ') + 1);
  if (['', '.', '..', '~'].includes(last)) return true;

  // A filename can precede other arguments. Keep a bare -- inside a name
  // ambiguous, as in /Trip 2026 -- final.pdf.
  if (/^ +-\S|\s(?:\p{Quotation_Mark}|`|--?[\p{L}\p{N}_]|(?:\.{1,2}|~)[\\/])/u.test(tail)) return true;
  // Masking @alice in /My Files/@alice/file must not invent a new path.
  // A later /status can illustrate a command, while /status/file is a path.
  const source = raw === text ? tail : raw.slice(slash).replace(ignoredFormats, '');
  // A URI scheme also covers drive letters. Backslashes can root a path
  // on the current drive or a network share.
  if (/\s(?:[a-z][a-z0-9+.-]*:\S|\\(?=\S|$))/i.test(source)) return true;
  for (const [, token] of source.matchAll(/\s(\/\S*)/gu)) {
    const alias = /^\/[\p{L}\p{M}\p{N}_-]+/u.exec(token);
    if (!alias || pathMarker.test(token.slice(1))) return true;
    const name = alias[0].toLowerCase();
    if (!commandAliases.has(name) && !isSkill?.(name.slice(1))) return true;
  }
  return !!explicit?.(slash);
}

// The transport supplies its renderer because importing Telegram helpers here
// creates a cycle when the gateway loads this boundary from outbound hooks.
// Check only the incoming text, never a quoted message or a button's parent.
export function telegramCommandMessage(update, getTelegramTextParts, groupMentions, cfg) {
  const isSkill = cfg && (name => telegramSkillNames(cfg).has(name));
  return ['message', 'edited_message', 'channel_post', 'edited_channel_post',
    'business_message', 'edited_business_message'].some(key => {
    const msg = update?.[key];
    if (!msg) return false;
    let strip;
    function check(text, raw = text, explicit) {
      if (startsWithCommand(text, raw, explicit, isSkill)) return true;
      if (!groupMentions || !text.includes('/') ||
          (msg.chat?.type !== 'group' && msg.chat?.type !== 'supergroup')) return false;
      // Resolve only the configured group route, once per message. Match the
      // native command view after masking entities, including anchored patterns.
      strip ??= groupMentions(msg);
      return checkMentionForms(text, raw, explicit, (input, source, commandAt) => {
        const view = strip(input.trim());
        if (view === input || !view.includes('/')) return false;
        // Restore the slash offset and retain the original address for comparison.
        const trimmed = input.trimEnd();
        const prefix = trimmed.endsWith(view) ? trimmed.length - view.length : input.indexOf('/') - view.indexOf('/');
        return startsWithCommand(view.padStart(view.length + prefix), source, commandAt, isSkill);
      });
    }
    if (commandText(msg.text, msg.entities, check) || commandText(msg.caption, msg.caption_entities, check)) return true;
    if (!msg.rich_message) return false;
    try {
      // Inspect the rich body independently of fallback text or a caption.
      // OpenClaw masks text mentions when interpreting commands.
      const {text, commandSource} = getTelegramTextParts({rich_message:msg.rich_message});
      // The renderer discards bot_command metadata. Only for an ambiguous
      // path, probe whether that exact slash belongs to a command run.
      const explicit = offset => {
        const probe = JSON.parse(JSON.stringify(msg.rich_message, (_, run) =>
          run?.type === 'bot_command' && typeof run.text === 'string'
            ? {...run, text:run.text.replaceAll('/', '#')} : run));
        return getTelegramTextParts({rich_message:probe}).text[offset] !== '/';
      };
      if (check(text, text, explicit)) return true;
      const projected = projectChannelCommandText(commandSource);
      return projected !== text && check(projected, text, explicit);
    } catch {
      // An unrenderable update must not poison admission or queue replay.
      return true;
    }
  });
}

export async function admitTelegram(config, accountId, update, getTelegramTextParts, groupMentions) {
  if (telegramCommandMessage(update, getTelegramTextParts, groupMentions, config)) return false;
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
