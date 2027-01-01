import assert from 'node:assert/strict';
import { chmodSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { clearTelegramMenus } from '../deploy/telegram-menu.mjs';

const home = process.argv[2];
assert.equal(homedir(), home, 'run in the disposable home created by telegram_menu_test.py');
const dir = join(home, '.local/state/pantheon');
mkdirSync(dir, { recursive: true, mode: 0o700 });
const botId = '909090';
const path = join(dir, `telegram-command-scopes-${botId}.json`);
const save = data => writeFileSync(path, JSON.stringify(data), { mode: 0o600 });
const globals = ['default', 'all_private_chats', 'all_group_chats', 'all_chat_administrators'].map(type => ({ type }));
const chats = [
  { type: 'chat', chat_id: 123456 },
  { type: 'chat', chat_id: -123456 },
  { type: 'chat_administrators', chat_id: -123456 },
  { type: 'chat_member', chat_id: -123456, user_id: 654321 },
];
const inventory = { languages: ['ru', 'RU'], scopes: [...chats, chats[0]] };
const value = { version: 1, languageCodes: ['ru', 'de'] };
const writes = [];
const ledger = { value, store: {
  lookup: async id => id === botId ? value : undefined,
  register: (...args) => writes.push(args),
  delete: (...args) => writes.push(args),
} };

function pairs(scopes, ...languages) {
  return [undefined, ...languages].flatMap(language =>
    scopes.map(scope => JSON.stringify(language ? { scope, language_code: language } : { scope }))).sort();
}

const all = pairs([...globals, ...chats], 'ru', 'de');
const menus = new Set(all);
const errors = [], calls = [], registrations = [];
const runtime = { error: message => errors.push(message) };
let fail = false;
const api = {
  async setMyCommands(...args) { registrations.push(args); },
  async deleteMyCommands(options) {
    const key = JSON.stringify(options);
    calls.push(key);
    if (fail && calls.length === 1) throw Error('sensitive token 909090 chat 123456');
    if (fail && calls.length === 2) return false;
    menus.delete(key);
    return true;
  },
};

async function start(expected, problem, overrides = {}) {
  errors.length = calls.length = 0;
  const ok = await clearTelegramMenus({ api, botId, runtime, ledger, ...overrides });
  assert.deepEqual(calls.sort(), expected);
  assert.deepEqual(registrations, []);
  assert.deepEqual(writes, []);
  assert.equal(ok, !problem);
  if (problem) {
    assert.match(errors.join(' '), /incomplete/);
    assert.match(errors.join(' '), problem);
    assert.doesNotMatch(errors.join(' '), /sensitive|909090|123456|654321|\.json/);
  } else assert.deepEqual(errors, []);
}

// Missing or unreadable history cannot suppress the known global deletions.
await start(pairs(globals, 'ru', 'de'), /scope inventory/);
writeFileSync(path, '{', { mode: 0o600 });
await start(pairs(globals, 'ru', 'de'), /scope inventory/);
save(inventory);
chmodSync(path, 0o644);
await start(pairs(globals, 'ru', 'de'), /scope inventory/);
chmodSync(path, 0o600);
await start(pairs(globals), /scope inventory.*locale ledger/, { botId: undefined, ledger: null });
await start(pairs(globals), /scope inventory/, { botId: '808080', ledger: { store: {} } });

for (const key of all) menus.add(key);
fail = true;
await start(all, /2 failed deletions/);
assert.equal(menus.size, 2);
fail = false;
await start(all);
assert.equal(menus.size, 0);
// A previously successful run must not mask menus restored outside OpenClaw.
menus.add(all[0]);
await start(all);
assert.equal(menus.size, 0);
assert.deepEqual(JSON.parse(readFileSync(path, 'utf8')), inventory);
assert.deepEqual(value, { version: 1, languageCodes: ['ru', 'de'] });

for (const missing of [null, { store: {} }, { value: { version: 1, languageCodes: 'de' } }]) {
  await start(pairs([...globals, ...chats], 'ru'), /locale ledger/, { ledger: missing });
}
for (const lookup of [
  async () => ({ version: 1 }),
  async () => ({ version: 1, languageCodes: ['de', 'zz', null] }),
  async () => { throw Error('sensitive lookup failure'); },
]) {
  await start(all, /locale ledger/, { ledger: { value, store: { lookup } } });
}
save({
  languages: ['ru', 'malformed', 123],
  scopes: [chats[0], null, { type: 'chat_member', chat_id: -123456 },
    { type: 'chat', chat_id: 0 }, { type: 'unknown', chat_id: 123456 }],
});
await start(pairs([...globals, chats[0]], 'ru', 'de'), /scope inventory/);
save({ languages: [], scopes: [] });
await start(pairs(globals), null, { ledger: { value: { version: 1, languageCodes: [] } } });
