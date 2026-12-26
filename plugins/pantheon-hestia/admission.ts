import type {Access, Origin, Scope, TrustedUpdate} from './contracts.ts';

type Row = Record<string,unknown>;
const row = (value:unknown):value is Row => !!value && typeof value === 'object' && !Array.isArray(value);
const positive = (value:unknown):value is number => typeof value === 'number' && Number.isSafeInteger(value) && value > 0;
const membershipFields = ['new_chat_members','left_chat_member','migrate_to_chat_id','migrate_from_chat_id'];

function event({account,update}:TrustedUpdate, scope:Scope) {
  if (account !== scope.account || !positive(update?.update_id) || Object.keys(update).length !== 2) return null;
  const name = Object.keys(update).find(k => k !== 'update_id');
  if (!name) return null;
  const body = update[name];
  if (!row(body) || !row(body.chat) || typeof body.chat.id !== 'number' || !positive(-body.chat.id) ||
      String(body.chat.id) !== scope.forum) return null;
  return {name,body,chat:body.chat,update:String(update.update_id)};
}

export function membershipChange(input:TrustedUpdate, scope:Scope) {
  const item = event(input,scope);
  if (item && (item.name === 'chat_member' || item.name === 'my_chat_member' ||
    (item.name === 'message' && membershipFields.some(key => key in item.body)))) {
    return {kind:'change' as const, update:item.update, date:positive(item.body.date) ? item.body.date : null};
  }
  return null;
}

export function active(access:Access) {
  return access.verified === true && access.ownerPaused === false && access.membershipPaused === false &&
    positive(access.epoch) && Array.isArray(access.pair) && access.pair.length === 2 &&
    new Set([...access.pair,access.bot]).size === 3 && [...access.pair,access.bot].every(id =>
      typeof id === 'string' && positive(Number(id)) && String(Number(id)) === id);
}

export function admit(input:TrustedUpdate, access:Access):Origin|null {
  const item = event(input,access);
  if (!item || item.name !== 'message' || !active(access)) return null;
  const {chat,body,update} = item;
  if (chat.type !== 'supergroup' || chat.is_forum !== true || chat.is_direct_messages ||
      !positive(body.message_id) || !row(body.from) || body.from.is_bot !== false ||
      !positive(body.from.id) || !access.pair.includes(String(body.from.id))) return null;
  if (Object.keys(body).some(k => k.startsWith('forward_') || membershipFields.includes(k) ||
      ['sender_chat','via_bot','is_automatic_forward','sender_business_bot','direct_messages_topic'].includes(k))) return null;
  const thread = body.message_thread_id;
  if (thread !== undefined && !positive(thread)) return null;
  if (thread === undefined && body.is_topic_message === true) return null;
  if (thread !== undefined && thread !== 1 && body.is_topic_message !== true) return null;
  return {account:access.account,forum:access.forum,actor:String(body.from.id),update,
    topic:thread === undefined || thread === 1 ? 'general' : String(thread),
    message:String(body.message_id),epoch:access.epoch};
}
