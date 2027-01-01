import { constants } from 'node:fs';
import { open } from 'node:fs/promises';
import { homedir } from 'node:os';
import { join } from 'node:path';

// ISO 639-1 codes accepted by the pinned Telegram menu reader.
const codes = new Set(`
  aa ab ae af ak am an ar as av ay az ba be bg bi bm bn bo br bs ca ce ch co cr cs cu cv cy da de dv dz
  ee el en eo es et eu fa ff fi fj fo fr fy ga gd gl gn gu gv ha he hi ho hr ht hu hy hz ia id ie ig ii
  ik io is it iu ja jv ka kg ki kj kk kl km kn ko kr ks ku kv kw ky la lb lg li ln lo lt lu lv mg mh mi
  mk ml mn mr ms mt my na nb nd ne ng nl nn no nr nv ny oc oj om or os pa pi pl ps pt qu rm rn ro ru rw
  sa sc sd se sg si sk sl sm sn so sq sr ss st su sv sw ta te tg th ti tk tl tn to tr ts tt tw ty ug uk
  ur uz ve vi vo wa wo xh yi yo za zh zu
`.trim().split(/\s+/));

async function readInventory(botId) {
  if (typeof botId !== 'string' || !/^[1-9]\d*$/.test(botId)) return;
  const path = join(homedir(), '.local/state/pantheon', `telegram-command-scopes-${botId}.json`);
  const file = await open(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    const stat = await file.stat();
    if (!stat.isFile() || stat.uid !== process.getuid() || stat.nlink !== 1 || stat.mode & 0o077 || stat.size > 65536) return;
    return JSON.parse(await file.readFile('utf8'));
  } finally {
    await file.close();
  }
}

function addLanguages(languages, entries) {
  if (!Array.isArray(entries)) return false;
  let valid = true;
  for (const entry of entries) {
    const code = typeof entry === 'string' && entry.trim().toLowerCase();
    if (codes.has(code)) languages.add(code);
    else valid = false;
  }
  return valid;
}

function chatScope(entry) {
  const { type, chat_id, user_id } = entry ?? {};
  if (!Number.isSafeInteger(chat_id) || !chat_id) return;
  if (type === 'chat_member' && chat_id < 0 && Number.isSafeInteger(user_id) && user_id > 0 &&
      Object.keys(entry).length === 3) return { type, chat_id, user_id };
  if ((type === 'chat' || (type === 'chat_administrators' && chat_id < 0)) &&
      Object.keys(entry).length === 2) return { type, chat_id };
}

// Telegram has no list-all operation. Replay every known pair at every startup,
// including the language-neutral fallback. Never consume either source of history.
export async function clearTelegramMenus({ api, botId, runtime, ledger }) {
  const languages = new Set([undefined]);
  const scopes = new Map(['default', 'all_private_chats', 'all_group_chats', 'all_chat_administrators']
    .map(type => [type, { type }]));
  const incomplete = [];
  const inventory = await readInventory(botId).catch(() => undefined);
  let valid = addLanguages(languages, inventory?.languages) && Object.keys(inventory).length === 2;
  if (Array.isArray(inventory?.scopes)) {
    for (const entry of inventory.scopes) {
      const scope = chatScope(entry);
      if (scope) scopes.set(JSON.stringify(scope), scope);
      else valid = false;
    }
  } else valid = false;
  if (!valid) incomplete.push('scope inventory');

  let ledgerValid = addLanguages(languages, ledger?.value?.languageCodes);
  // The upstream reader normalizes malformed records to an empty v1 list.
  // Check the original too, without writing back or logging provider errors.
  if (ledger?.value && ledger.store?.lookup) {
    try {
      const raw = await ledger.store.lookup(botId);
      ledgerValid = raw?.version === 1 && addLanguages(languages, raw.languageCodes) && ledgerValid;
    } catch { ledgerValid = false; }
  }
  if (!ledgerValid || ledger?.value?.version !== 1) incomplete.push('locale ledger');

  let failures = 0;
  for (const language of languages) {
    for (const scope of scopes.values()) {
      try {
        const options = language ? { scope, language_code: language } : { scope };
        if (await api.deleteMyCommands(options, AbortSignal.timeout(10000)) !== true) failures++;
      } catch { failures++; }
    }
  }
  if (failures) incomplete.push(`${failures} failed deletions`);
  if (incomplete.length) runtime.error?.(`Telegram command menu cleanup incomplete (${incomplete.join(', ')}). Will retry on restart.`);
  return incomplete.length === 0;
}
