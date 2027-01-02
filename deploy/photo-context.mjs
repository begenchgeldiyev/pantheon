import { createHash, randomUUID } from 'node:crypto';
import { closeSync, constants, fstatSync, openSync, readFileSync, renameSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

const digest = value => createHash('sha256').update(value).digest('hex');
function fingerprint(path) {
  const fd = openSync(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    const stat = fstatSync(fd);
    if (!stat.isFile() || !stat.size || stat.size > 20 * 1024 ** 2) throw Error('unavailable');
    return digest(readFileSync(fd));
  } finally { closeSync(fd); }
}

function fingerprints(facts) {
  try { return facts.map(f=>fingerprint(f.path)); }
  catch { return undefined; }
}

const forwarded = message => message.forward_origin || message.forward_date || message.forward_from ||
  message.forward_from_chat || message.forward_sender_name || message.is_automatic_forward;

function plainTextReply(reply) {
  return reply.message_id != null && typeof reply.text === 'string' && reply.text.trim() &&
    !reply.photo && !reply.document && !reply.media_group_id && reply.caption == null &&
    !reply.external_reply && !forwarded(reply);
}

// Keep the selected group ID across outages so a restored index cannot
// silently substitute an older upload. Only the index supplies photos.
const selectionIntents = new Map();

function rememberSelection(path, {active, unavailable}) {
  const intent = unavailable ? 'unavailable' : active ? {groupId:active} : 'text';
  selectionIntents.set(path,intent);
  return intent;
}

// Store only the original inbound references, never a second copy of the media.
// The caller admits just one owner DM and one session before accessing the index.
export function photoContext({dir, account, owner, message, messageId, current, media}) {
  const path = join(dir, `photos-${digest(JSON.stringify([account,owner]))}.json`);
  const reply = message.reply_to_message;
  const text = message.text ?? '';
  const reference = text.trim().replace(/[.?!]+$/, '').trim();
  const visual = /^(?:а )?(?:(?:что |что там |посмотри )?(?:внизу|наверху|сверху|слева|справа|на (?:первом|втором|третьем)|второе|на (?:этом |той )?(?:фото|снимке|скрине|картинке))|что там написано)$/iu.test(reference);
  const followup = visual || /^(?:а )?добавь (?:это )?в календарь$/iu.test(reference);
  const missing = {photos:{captions:[''],messageIds:[],factIndexes:[]},media:[]};
  let state = {groups:[]};
  try {
    const trusted = !forwarded(message) && !message.external_reply && (!message.quote || reply) &&
      (!reply || (String(reply.chat?.id) === owner && (!reply.chat.type || reply.chat.type === 'private')));
    const textReply = reply && trusted && plainTextReply(reply);
    const prior = selectionIntents.get(path);
    try {
      state = JSON.parse(readFileSync(path,'utf8'));
      if (!Array.isArray(state?.groups) || !state.groups.every(g => g?.id != null &&
          Array.isArray(g.photos?.messageIds) && Array.isArray(g.photos.factIndexes) &&
          Array.isArray(g.media) && Array.isArray(g.hashes))) throw Error('invalid photo index');
    } catch (e) {
      // A missing index may be temporary, even when the directory is gone.
      if (!current && trusted && !media.length && text.trim() &&
          (reply ? textReply : !followup || prior === 'text')) {
        selectionIntents.set(path,'text');
        return visual ? missing : undefined;
      }
      if (e.code !== 'ENOENT') throw e;
    }
    const intent = prior ?? rememberSelection(path,state);
    const target = reply && !textReply && state.groups.find(g => g.photos.messageIds.includes(String(reply.message_id)));
    const replyImage = reply?.photo?.length || reply?.document?.mime_type?.startsWith('image/');
    const save = (active, unavailable = false) => {
      try {
        const tmp = `${path}.${randomUUID()}`;
        const next = {active,unavailable,groups:state.groups.slice(-64)};
        writeFileSync(tmp, JSON.stringify(next), {mode:0o600,flag:'wx'});
        renameSync(tmp,path);
        rememberSelection(path,next);
      } catch (error) {
        const needsPhoto = active !== null || unavailable;
        selectionIntents.set(path,needsPhoto ? 'unavailable' : 'text');
        if (needsPhoto) throw error;
      }
    };
    // A failed upload supersedes older selections, even for a short calendar request.
    const unavailable = () => {
      save(null,true);
      return missing;
    };
    if (current) {
      state.groups = state.groups.filter(g=>g.id !== messageId);
      if (!current.factIndexes.length || current.factIndexes.length !== current.messageIds.length ||
          target || replyImage || message.external_reply) return unavailable();
      const facts = current.factIndexes.map(i=>media[i]);
      const hashes = fingerprints(facts);
      if (!hashes) return unavailable();
      const photos = {...current, factIndexes:facts.map((_,i)=>i)};
      state.groups.push({id:messageId,photos,media:facts,hashes});
      save(messageId);
      return {photos:current,media};
    }
    const group = reply ? !reply.text && target :
      followup && intent.groupId && intent.groupId === state.active &&
      state.groups.find(g=>g.id === intent.groupId);
    if (!group || media.length || !text || !trusted) {
      if (target || replyImage) return unavailable();
      // Only a trusted Reply to text can override a failed selection on a retry.
      const textFollowup = followup && !media.length;
      if (textFollowup && intent === 'unavailable' && !textReply) {
        return state.unavailable ? missing : unavailable();
      }
      if (textFollowup && !reply && trusted && intent.groupId) return missing;
      if (state.active || state.unavailable) save(null);
      else selectionIntents.set(path,'text');
      return textFollowup && (visual || !trusted || (reply && !textReply)) ? missing : undefined;
    }
    const hashes = fingerprints(group.media);
    if (!hashes?.length || hashes.length !== group.photos.messageIds.length ||
        hashes.length !== group.photos.factIndexes.length || hashes.length !== group.hashes.length ||
        !hashes.every((hash,i)=>hash === group.hashes[i])) return unavailable();
    save(group.id);
    return {photos:{...group.photos,instruction:text,instructionId:messageId},media:group.media};
  } catch {
    // An upload or unresolved Reply can fail before reaching save().
    if (current || reply) selectionIntents.set(path,'unavailable');
    return current || reply || followup ? missing : undefined;
  }
}
