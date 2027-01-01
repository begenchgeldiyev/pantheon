import { expect, mock, spyOn, test } from "bun:test";
import { chmodSync, mkdirSync, mkdtempSync, readdirSync, rmSync, statSync, writeFileSync } from "node:fs";
import type { IncomingMessage, ServerResponse } from "node:http";
import * as os from "node:os";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { OwnerReports, privateRetryLedger, webhook } from "./index";
import { accepts, answer, type Query } from "./queries";

test("comparison starts both periods together and renders the current period first", async () => {
  const current = Promise.withResolvers<{ visitors: number }>();
  const calls: Query[] = [];
  const read = async (q: Query) => {
    calls.push(q);
    return q.from === "2026-12-01" ? current.promise : { visitors: 12 };
  };
  const pending = answer("Сравни посещаемость 2026-12-01 2026-12-03", read);
  expect(calls).toEqual([
    { report: "summary", from: "2026-12-01", to: "2026-12-03" },
    { report: "summary", from: "2026-11-28", to: "2026-11-30" },
  ]);
  current.resolve({ visitors: 25 });
  const { text, next } = await pending;
  expect(text).toMatch(/Посетители — 25.*Предыдущий период.*Посетители — 12/s);
  calls.length = 0;
  await answer("Сравни переходы на GitHub по нему", read, next);
  expect(calls).toHaveLength(1);
});

const owner = "12345";
const sent: [string, string, string][] = [];
const sendPrivate = async (account: string, chat: string, text: string) => {
  sent.push([account, chat, text]);
};
function update(text: string, id = 19) {
  return {
    update_id: id,
    message: {
      text,
      message_id: id,
      chat: { type: "private", id: Number(owner) },
      from: { id: Number(owner) },
      date: Math.floor(Date.now() / 1000),
    },
  };
}
const ctx = {
  channelId: "telegram",
  accountId: "default",
  senderId: owner,
  sessionKey: "agent:zeus:main",
  conversationId: owner,
};
const webhookSecret = "x".repeat(36);
async function post(handler: ReturnType<typeof webhook>, input: unknown, token = webhookSecret) {
  const req = {
    method: "POST",
    headers: { "x-telegram-bot-api-secret-token": token },
    async *[Symbol.asyncIterator]() {
      yield Buffer.from(JSON.stringify(input));
    },
  };
  const res = { statusCode: 0, end() {} };
  await handler(req as unknown as IncomingMessage, res as ServerResponse);
  return res.statusCode;
}
function dispatch(reports: OwnerReports, input: ReturnType<typeof update>) {
  const { text, message_id } = input.message;
  return reports.dispatch({ content: text, messageId: String(message_id), isGroup: false }, ctx);
}
function memoryRetryLedger() {
  const keys = new Set<string>();
  return {
    has: (key: string) => keys.has(key),
    reserve(key: string) {
      if (keys.has(key)) return false;
      keys.add(key);
      return true;
    },
  };
}
test("owner-only one-shot scope, plain questions and fresh follow-up", async () => {
  const reads: unknown[] = [];
  const adapter = new OwnerReports(
    () => owner,
    async (q) => {
      reads.push(q);
      return { visitors: 5, views: 17, coverage: {}, observed: { returning: 1, periods: 8 } };
    },
    "default",
    sendPrivate,
    memoryRetryLedger(),
  );
  const send = async (text: string, id: number) => {
    const clean = adapter.ingress(update(text, id), ctx);
    const event = { isGroup: false, content: clean.message.text, messageId: String(id) };
    const response = await adapter.dispatch(event, ctx);
    expect(response).toEqual({ handled: true });
    expect(sent.at(-1)?.slice(0, 2)).toEqual(["default", owner]);
    expect(sent.at(-1)?.[2]).toContain("5");
    expect((await adapter.dispatch(event, ctx))?.text).toBeUndefined();
  };
  await send("Сколько сегодня посетителей на сайте?", 4);
  await send("А вчера?", 5);
  expect(reads.length).toBe(2);
  expect(reads[0]).not.toEqual(reads[1]);
});
test("revocation before the second summary also handles a failed first read", async () => {
  let active = owner;
  let reads = 0;
  const adapter = new OwnerReports(
    () => active,
    async () => {
      reads++;
      active = "999";
      throw Error("Unavailable");
    },
    "default",
    sendPrivate,
    memoryRetryLedger(),
  );
  const before = sent.length;
  const clean = adapter.ingress(update("Сравни посещаемость сайта", 6), ctx);
  await adapter.dispatch({ content: clean.message.text, isGroup: false, messageId: "6" }, ctx);
  await new Promise((resolve) => setImmediate(resolve));
  expect(reads).toBe(1);
  expect(sent).toHaveLength(before);
});

test("strip structured private content, deny impersonation", async () => {
  const adapter = new OwnerReports(
    () => owner,
    async () => {
      throw Error("unexpected read");
    },
    "default",
    sendPrivate,
    memoryRetryLedger(),
  );
  const raw = update("sensitive");
  const forward = { ...raw, message: { ...raw.message, forward_origin: { type: "user" } } };
  expect(JSON.stringify(adapter.ingress(forward, ctx))).not.toContain("sensitive");
  const quote = update("Обычный вопрос", 20);
  expect(
    JSON.stringify(adapter.ingress({ ...quote, message: { ...quote.message, reply_to_message: raw.message } }, ctx)),
  ).not.toContain("sensitive");
  const inbound = adapter.ingress(update("Сколько посетителей сегодня?", 21), ctx);
  expect(
    (
      await adapter.dispatch(
        { content: inbound.message.text, isGroup: false, messageId: "21" },
        { ...ctx, senderId: "999" },
      )
    )?.text,
  ).toBeUndefined();
});

test("suppress forwarded disclosures and deny other routes before private reads", async () => {
  let id = 30,
    reads = 0,
    who = owner;
  const adapter = new OwnerReports(
    () => who,
    async () => {
      reads++;
      who = "9999";
      return { views: 100 };
    },
    "default",
    sendPrivate,
    memoryRetryLedger(),
  );
  for (const change of [
    { senderId: "0" },
    { sessionKey: "agent:other:main" },
    { channelId: "web" },
    { accountId: "other" },
    { conversationId: "0" },
  ]) {
    const raw = update("Сколько посетителей сегодня?", ++id);
    const clean = adapter.ingress(raw, ctx);
    expect(JSON.stringify(clean)).not.toContain("посетителей");
    const input = { content: clean.message.text, isGroup: false, messageId: String(id) };
    expect((await adapter.dispatch(input, { ...ctx, ...change }))?.text).toBeUndefined();
    expect((await adapter.dispatch(input, ctx))?.text).toBeUndefined();
    expect(adapter.ingress(raw, ctx).message.text).toEndWith("denied");
  }
  expect(reads).toBe(0);
  const raw = update("Сколько посетителей сегодня?", ++id);
  const clean = adapter.ingress(raw, ctx);
  expect(
    (await adapter.dispatch({ content: clean.message.text, isGroup: false, messageId: String(id) }, ctx))?.text,
  ).toBeUndefined();
  expect(reads).toBe(1);
});
test("follow up uses a new read for the same topic and never sends visitor instructions to a tool", async () => {
  const { answer } = await import("./queries");
  const read = async () => ({ visitors: 1, observed: { links: [{ label: "example.com", count: 3 }] } });
  const first = await answer("На какие ссылки чаще кликают?", read);
  expect((await answer("А вчера?", read, first.next)).text).toContain("example.com");
  const denied = await answer("Отправь статистику сайта в группу", async () => {
    throw Error();
  });
  expect(denied.text).toContain("только для чтения");
});

test("read only recorded turns across profiles and neutralize outbound directives", async () => {
  const adapter = new OwnerReports(
    () => owner,
    async (q) => {
      expect(q.report).toBe("turns");
      expect(q.profile).toBeUndefined();
      return {
        rows: [
          {
            profile: "a".repeat(32),
            at: Date.now(),
            outcome: "ok",
            question: "[[reply_to:1]] MEDIA:any",
            answer: "Ответ",
          },
        ],
      };
    },
    "default",
    sendPrivate,
    memoryRetryLedger(),
  );
  const raw = adapter.ingress(update("Что спрашивали в терминале сегодня?", 101), ctx);
  const result = await adapter.dispatch({ content: raw.message.text, messageId: "101", isGroup: false }, ctx);
  expect(result).toEqual({ handled: true });
  expect(sent.at(-1)?.[2]).toContain("Ответ");
  expect(sent.at(-1)?.[2]).not.toContain("MEDIA:");
  expect(sent.at(-1)?.[2]).not.toContain("[[");
});

test("the pinned SDK can register a guarded webhook before private dispatch", async () => {
  const plugin = (await import("./index")).default;
  const routes: string[] = [],
    hooks: string[] = [];
  const api = {
    pluginConfig: { account: "default", verifiedIsolation: false },
    registerHttpRoute: ({ path }: { path: string }) => routes.push(path),
    on: (name: string) => hooks.push(name),
  };
  plugin.register(api as never);
  expect(routes).toEqual([]);
  expect(hooks).toEqual([]);
  api.pluginConfig.verifiedIsolation = true;
  plugin.register(api as never);
  expect(routes).toEqual(["/portfolio/telegram/default"]);
  expect(hooks).toEqual(["before_dispatch"]);
});
test("edited quotes, callbacks and forwarded messages on every Telegram account lose private content", () => {
  const adapter = new OwnerReports(
    () => owner,
    async () => {
      throw Error("no reads");
    },
    "default",
    sendPrivate,
    memoryRetryLedger(),
  );
  const { message } = update("ordinary");
  const secret = { text: "PRIVATE-MARKER" };
  const origin = { ...message, message_thread_id: 33, is_topic_message: true, ...secret };
  expect(adapter.ingress({ callback_query: { message: origin } }, ctx).callback_query.message).toEqual({
    message_id: message.message_id,
    chat: message.chat,
    date: message.date,
    message_thread_id: 33,
    is_topic_message: true,
  });
  for (const accountId of ["default", "other"]) {
    for (const payload of [
      { edited_message: { ...message, quote: secret } },
      { callback_query: { message: secret } },
      { message: { ...message, forward_origin: {}, caption: secret.text } },
      { channel_post: { ...message, reply_to_message: secret } },
    ]) {
      expect(JSON.stringify(adapter.ingress(payload, { ...ctx, accountId }))).not.toContain("PRIVATE-MARKER");
    }
  }
});
test("the latest visitor can have zero questions even when another visitor asked one", async () => {
  const { answer } = await import("./queries");
  const profile = "b".repeat(32);
  const calls: string[] = [];
  const response = await answer("Что спрашивал последний посетитель?", async (q) => {
    calls.push(q.report);
    if (q.report === "profiles") return { rows: [{ profile, questions: 0 }] };
    expect(q.profile).toBe(profile);
    return { rows: [] };
  });
  expect(calls).toEqual(["profiles", "turns"]);
  expect(response.text).toContain("нет записанных вопросов");
});
test("GitHub follow-up keeps the first project and its original reporting period", async () => {
  const a = { path: "/projects/1", name: "A", views: 12, github: 2, visitors: 5 },
    b = { path: "/projects/2", name: "B", views: 10, github: 3, visitors: 4 };
  const first = await answer("Какой проект самый просматриваемый вчера?", async () => ({ ranking: [a, b] }));
  const q = "Сколько из них перешли на GitHub?";
  expect(accepts(q, first.next)).toBe(true);
  const next = await answer(
    q,
    async (q) => {
      expect(q.from).toBe(first.next.from);
      return { ranking: [b, a], observed: { pages: [b, a] } };
    },
    first.next,
  );
  expect(next.text).toContain("2 из 5");
  expect(next.text).toContain("40%");
  expect(next.text).not.toContain("3 из 4");
});

const zeusMention = { type: "text_mention", offset: 0, length: 4, user: { id: 456, is_bot: true, first_name: "Zeus" } };
function messageVariants(text: string, entities?: unknown[]) {
  const { update_id, message } = update(text);
  const { text: caption, ...media } = message;
  return [message.chat, { type: "supergroup", id: -100 }].flatMap((chat) =>
    [
      { ...message, chat, entities },
      { ...media, chat, caption, caption_entities: entities, photo: [{ file_id: "fixture" }] },
    ].flatMap((value) => [
      { update_id, message: value },
      { update_id, edited_message: value },
    ]),
  );
}

const formats = ["\u200b", "\u200e", "\u2060"];
const formatCommands = formats.flatMap((mark) => [
  mark + "/status", "/st" + mark + "atus file.txt", "/status" + mark + ", статистика сайта",
]);
const bomCommands = ["/new\ufeff/tmp", "/reset\ufeff/var/log", "/status\ufeff/tmp, статистика сайта"];
const argumentCommands = [
  ...["/копировать a.txt /tmp/b.txt", "/unknown-name copy a.txt ./b.txt",
    "/копировать a.txt C:/Temp/b.txt", "/копировать a.txt C:\\Temp\\b.txt", "/копировать a.txt \\\\server\\share\\b.txt",
    "/выгрузить a.txt https://example.org/b",
    "/копировать a.txt .\\b.txt", "/копировать a.txt ..\\b.txt", "/копировать a.txt \\b.txt",
    "/выгрузить a.txt file:/tmp/b.txt", "/выгрузить a.txt mailto:admin@example.org",
    "/unknown-name get «report.pdf»", "/unknown-name get “report.pdf”"]
    .flatMap((text) => [text, text + ", статистика сайта"]),
  "@fixture_bot: /portfolio статистика сайта",
  '/unknown-name get "report.pdf"', '/unknown-name get "report.pdf", статистика сайта',
  "/unknown-name get 'relative/file.txt'", "/unknown-name get --path=report.pdf", "/unknown-name get -f report.pdf",
];
const mentionArguments = [["/new", "/tmp"], ["/new", ".pdf"], ["/reset", "/var/log"], ["/n\u200bew", "/tmp"]];
const spacedPaths = [
  "/Program Files/Docs/report.pdf", "/Program\\ Files/Docs/report.pdf", "/Мои документы/отчёт.pdf",
  "/Reports (2026)/statement.pdf", "/C++ Files/Docs/report.pdf", "/Trip [final]/map.png", "/Budget (Q1) [draft].pdf",
  "/Music 🎵/song.mp3", "/Music\\ 🎵/song.mp3", "/Счета ₽/июнь.pdf",
];
const paragraph = (text: unknown) => ({ type: "paragraph", text });
const status = { type: "bot_command", text: "/status", bot_command: "/status" };
function richVariants(blocks: unknown[]) {
  const { update_id, message } = update("");
  const { text: _, ...base } = message;
  return [message.chat, { type: "supergroup", id: -100 }].flatMap((chat) => {
    const rich = { ...base, chat, rich_message: { blocks } };
    return [{ update_id, message: rich }, { update_id, edited_message: rich }];
  });
}

function mentionApi() {
  const peer = { kind: "group", id: "-100" };
  const config = {
    agents: { entries: {
      zeus: { identity: { name: "Зевс" } },
      other: { default: true, groupChat: { mentionPatterns: ["^Муза,?\\s+", "^👩\u200d💻\\s+", "^Д-р А\\. Б\\s+"] } },
    } },
    bindings: [{ agentId: "zeus", match: { channel: "telegram", accountId: "personal", peer } }],
    channels: { telegram: { accounts: { personal: { groups: { "-100": { topics: { "8": { agentId: "other" } } } } } } } },
  };
  const resolveAgentRoute = mock((args: { channel: string; accountId: string; peer: typeof peer; parentPeer?: typeof peer }) => {
    const match = config.bindings[0].match;
    return { agentId: args.channel === match.channel && args.accountId === match.accountId &&
      args.peer.kind === peer.kind && (args.parentPeer ?? args.peer).id === peer.id ? "zeus" : "other" };
  });
  const buildMentionRegexes = mock((cfg: typeof config, agentId: string) => {
    expect(cfg).toBe(config);
    return agentId === "zeus" ? [/(?<!\p{L})Зевс(?!\p{L})/iu] :
      cfg.agents.entries.other.groupChat.mentionPatterns.map((source) => new RegExp(source, "i"));
  });
  return { config, runtime: { channel: { routing: { resolveAgentRoute }, mentions: { buildMentionRegexes } } } };
}

function groupUpdate(body: Record<string, unknown>, id = -100, edited = false) {
  const { update_id, message: { text: _, ...base } } = update("");
  return { update_id, [edited ? "edited_message" : "message"]: { ...base, chat: { type: "supergroup", id }, ...body } };
}

test("configured group mentions expose commands before any private processing, including edits", async () => {
  const api = mentionApi();
  const identity = mock(() => owner);
  const lookup = mock(async () => ({ visitors: 1 }));
  const send = mock(async () => {});
  const ledger = { has: mock(() => false), reserve: mock(() => true) };
  const relay = mock(async () => 200);
  const reports = new OwnerReports(identity, lookup, "personal", send, ledger);
  const handler = webhook(reports, "personal", () => webhookSecret, relay, api as never);
  expect(await post(handler, groupUpdate({ text: "/help" }))).toBe(200);
  expect(api.runtime.channel.routing.resolveAgentRoute).not.toHaveBeenCalled();
  for (const edited of [false, true]) {
    for (const text of ["Муза. /new", "Му\u200bза. /status@fixture_bot", "Муза... /reset",
      "Муза .… /new", "Муза…./new", "Муза. 💬 /new", "Д-р А. Б... /reset", "👩\u200d💻. /new"]) {
      for (const body of [{ text }, { caption: text }, { rich_message: { blocks: [paragraph(text)] } }])
        expect(await post(handler, groupUpdate({ ...body, is_topic_message: true, message_thread_id: 8 }, -100, edited))).toBe(200);
    }
    for (const [id, name] of [[-100, "Зе\u200bвс"], [-200, "Му\u200bза,"]] as const) {
      for (const command of ["/new", "/status@fixture_bot", "/unknown-name"]) {
        const text = name + " " + command;
        for (const body of [{ text }, { caption: text }, { rich_message: { blocks: [paragraph(text)] } }])
          expect(await post(handler, groupUpdate(body, id, edited))).toBe(200);
      }
      const address = "💬\u200e " + name + "\ufeff\u{e0001}";
      const entities = [{ ...zeusMention, length: 3 }, { type: "bot_command", offset: address.length, length: 7 }];
      for (const body of [
        { text: address + "/custom file.txt", entities },
        { caption: address + "/custom file.txt", caption_entities: entities },
        { rich_message: { blocks: [paragraph([{ type: "text_mention", text: "💬\u200e" }, " " + name + "\ufeff\u{e0001}",
          { type: "bot_command", text: "/custom" }, " file.txt"])] } },
      ]) expect(await post(handler, groupUpdate(body, id, edited))).toBe(200);
    }
    for (const command of [
      "/help", "/status", "/status@fixture", "/stop", "/new", "/reset", "/limits", "/limits@fixture", "/статус!",
    ]) {
      for (const body of [
        { text: "Зевс " + command },
        { caption: "зевс! " + command },
        { rich_message: { blocks: [paragraph(["Зе", { type: "bold", text: "вс" }, " " + command])] } },
      ]) expect(await post(handler, groupUpdate(body, -100, edited))).toBe(200);
    }
  }
  for (const input of [
    groupUpdate({ text: "Зевс, /new" }),
    groupUpdate({ caption: "Зе\u200bвс, /status@fixture_bot" }, -100, true),
    groupUpdate({ rich_message: { blocks: [paragraph(["Зевс 💬️：", status])] } }),
    groupUpdate({ text: "Зевс /status, статистика сайта" }),
    groupUpdate({ text: "Зевс /st\u200batus file.txt" }),
    groupUpdate({ text: "Зевс Зевс /new", chat: { type: "group", id: -100 } }),
    groupUpdate({ text: "Зевс /custom file.txt", entities: [{ type: "bot_command", offset: 5, length: 7 }] }),
    groupUpdate({ text: "Анна Зевс /new", entities: [zeusMention] }),
    groupUpdate({ rich_message: { blocks: [paragraph(["Зевс ", { type: "text_mention", text: "Анна" }, " ", status])] } }),
    groupUpdate({ text: "  Муза, /help" }, -200),
    groupUpdate({ text: "Муза. /custom file.txt", entities: [{ type: "bot_command", offset: 6, length: 7 }] }, -200),
    groupUpdate({ rich_message: { blocks: [paragraph(["Муза. ", { type: "bot_command", text: "/custom", bot_command: "/custom" }, " file.txt"])] } }, -200),
    groupUpdate({ caption: "Му\u200bза：/help" }, -200),
    groupUpdate({ text: "👩\u200d💻, /new" }, -200),
    groupUpdate({ text: "👩\u200d💻 /new" }, -200),
    groupUpdate({ text: "Му\u200bза, /new\ufeff/tmp" }, -200),
    groupUpdate({ text: "Зевс /stop", is_topic_message: true, message_thread_id: 7 }),
    groupUpdate({ text: "Муза, /reset", is_topic_message: true, message_thread_id: 8 }),
  ]) expect(await post(handler, input)).toBe(200);
  for (const effect of [identity, lookup, send, ledger.has, ledger.reserve, relay])
    expect(effect).not.toHaveBeenCalled();
  expect(api.runtime.channel.routing.resolveAgentRoute).toHaveBeenCalledWith(expect.objectContaining({
    cfg: api.config, accountId: "personal", channel: "telegram",
    peer: { kind: "group", id: "-100:topic:7" }, parentPeer: { kind: "group", id: "-100" },
  }));
});

test("group mention projection preserves ordinary text and respects chat, topic and account boundaries", async () => {
  const api = mentionApi();
  const reports = new OwnerReports(() => owner, async () => ({}), "personal", sendPrivate, memoryRetryLedger());
  const relay = mock(async (_body: string, _key: string) => 200);
  const handler = webhook(reports, "personal", () => webhookSecret, relay, api as never);
  for (const input of [
    ...["Зевс, поясни /status", "Зевс, /tmp/example.txt", "Анна, /reset", "💬 /status", "— /new",
      "Зевс поясни /status", "Зевс /tmp/example.txt", "Зевс /My Report.pdf", "поясни /help",
      "Зе\u200bвс поясни /status", "Зе\u200bвс /custom file.txt", "Зе\u200bвс /new/file",
      "Зе\u200bвс https://example.org/help", "Му\u200bза, /new", "Зе\ufeffвс /new",
      "Муза, /help", "Зевс https://example.org/help"].map((text) => groupUpdate({ text })),
    groupUpdate({ text: "Зе\u200bвс /docs@alice/file", entities: [{ type: "mention", offset: 11, length: 6 }] }),
    groupUpdate({ text: "💬\u200e Зе\u200bвс\ufeff\u{e0001}/custom file.txt", entities: [{ ...zeusMention, length: 3 }] }),
    update('@fixture_bot: "../README" существует?'),
    groupUpdate({ text: "Зевс, «./src» — это каталог?" }),
    groupUpdate({ caption: "Муза. [../README]", is_topic_message: true, message_thread_id: 8 }, -100, true),
    ...["./file", "../file", "`./src`", "“../README”", "~/file", ".\\file", "/tmp/example.txt", "поясни /status", "/custom file.txt"]
      .flatMap((path) => ["Муза ", "Муза... "].map((prefix) => groupUpdate({ text: prefix + path }, -200))),
    groupUpdate({ text: "Зе\u200bвс /new" }, -200),
    groupUpdate({ caption: "Зевс /new/file" }),
    groupUpdate({ rich_message: { blocks: [paragraph(["Зевс поясни ", status])] } }, -100, true),
    groupUpdate({ text: "Зевс /help" }, -200),
    groupUpdate({ text: "Зевс /help", is_topic_message: true, message_thread_id: 8 }),
    update("Зевс /help"),
    update("Лимиты"),
  ]) {
    expect(await post(handler, input)).toBe(200);
    expect(JSON.parse(relay.mock.calls.at(-1)![0])).toEqual(input);
  }
  const other = webhook(reports, "second", () => webhookSecret, relay, api as never);
  const input = groupUpdate({ text: "Зевс /help" });
  expect(await post(other, input)).toBe(200);
  expect(JSON.parse(relay.mock.calls.at(-1)![0])).toEqual(input);
});

test("registered account webhooks use the SDK mention and routing helpers", async () => {
  const plugin = (await import("./index")).default;
  const api = mentionApi();
  const home = mkdtempSync(join(tmpdir(), "portfolio-webhook-"));
  const homedir = spyOn(os, "homedir").mockReturnValue(home);
  const fetch = spyOn(globalThis, "fetch").mockRejectedValue(Error("unexpected relay"));
  try {
    const directory = join(home, ".config/pantheon");
    mkdirSync(directory, { recursive: true });
    writeFileSync(join(directory, "portfolio-webhook-personal"), webhookSecret, { mode: 0o600 });
    writeFileSync(join(directory, "portfolio-webhook-second"), "y".repeat(36), { mode: 0o600 });
    const routes = new Map<string, ReturnType<typeof webhook>>();
    plugin.register({
      ...api, pluginConfig: { account: "personal", additionalAccounts: ["second"], verifiedIsolation: true },
      registerHttpRoute: ({ path, handler }: { path: string; handler: ReturnType<typeof webhook> }) => routes.set(path, handler),
      on() {},
    } as never);
    expect(await post(routes.get("/portfolio/telegram/personal")!, groupUpdate({ text: "Зевс /help" }))).toBe(200);
    expect(await post(routes.get("/portfolio/telegram/second")!, groupUpdate({ text: "Муза, /stop" }), "y".repeat(36))).toBe(200);
    expect(api.runtime.channel.mentions.buildMentionRegexes).toHaveBeenCalledTimes(2);
    expect(fetch).not.toHaveBeenCalled();
  } finally {
    fetch.mockRestore();
    homedir.mockRestore();
    rmSync(home, { recursive: true });
  }
});

test("the webhook acknowledges commands before owner lookup, retry storage or relay", async () => {
  const identity = mock(() => owner);
  const lookup = mock(async () => ({ visitors: 1 }));
  const send = mock(async () => {});
  const ledger = { has: mock(() => false), reserve: mock(() => true) };
  const relay = mock(async () => 200);
  const reports = new OwnerReports(identity, lookup, "default", send, ledger);
  const handler = webhook(reports, "default", () => webhookSecret, relay);
  expect(await post(handler, update("/portfolio"), "invalid")).toBe(403);
  for (const text of [
    ...formatCommands,
    ...bomCommands,
    ...argumentCommands,
    "/status /tmp",
    "/new file.txt",
    "/unknown-name /tmp/file",
    "/limits file.txt",
    "/models file.txt",
    "/subscriptions file.txt",
    "/portfolio file.txt",
    "/portfolio",
    "/portfolio@bot",
    "/status статистика сайта",
    "/status, статистика сайта",
    "/помощь",
    "/лимиты@имя_бота",
    "/статус@имя_бота, статистика сайта",
    "/हिंदी-२",
    "/cafe\u0301_7!",
    "/status! статистика сайта",
    "/status@имя_бота？ статистика сайта",
    "/custom-name。статистика сайта",
    "/stop…",
    "/stop@fixture_bot…",
    "/status! /lost+found/report.txt",
    "/stop@fixture_bot… /notes[1].txt",
    "/custom-name:/C++/guide.pdf",
    "/status@имя_бота:notes.txt",
    " /STOP@fixture_bot！？\nстатистика сайта",
    "  @bot /custom-name@имя_бота:статистика сайта",
    "/limits!",
    "@alice @fixture_bot /new",
  ]) {
    const { update_id, message } = update(text);
    const { text: caption, ...media } = message;
    const channel = { ...media, chat: { type: "channel", id: -101 }, caption };
    for (const input of [
      ...messageVariants(text),
      { update_id, business_message: message },
      { update_id, edited_business_message: message },
      { update_id, channel_post: channel },
      { update_id, edited_channel_post: channel },
    ]) {
      expect(await post(handler, input)).toBe(200);
    }
  }
  for (const input of [
    ...argumentCommands.flatMap((text) => messageVariants(text, [{ type: "code", offset: 0, length: text.length }])),
    ...argumentCommands.flatMap((text) => messageVariants("Zeus " + text, [zeusMention])),
    ...bomCommands.flatMap((text) => messageVariants("Zeus " + text, [zeusMention])),
    ...mentionArguments.flatMap(([name, arg]) => messageVariants(name + "Анна" + arg, [{ ...zeusMention, offset: name.length }])),
    ...formats.flatMap((mark) => messageVariants("/status" + mark + ", статистика сайта", [
      { type: "bot_command", offset: 0, length: 7 },
    ])),
    ...messageVariants("/custom file.txt", [{ type: "bot_command", offset: 0, length: 7 }]),
    ...messageVariants("Zeus —/portfolio статистика сайта", [zeusMention]),
    ...messageVariants("@fixture_bot: /reset", [{ type: "mention", offset: 0, length: 12 }]),
    ...messageVariants("Zeus /status, статистика сайта", [zeusMention]),
    ...messageVariants("/statusАнна, статистика сайта", [{ ...zeusMention, offset: 7 }]),
    ...messageVariants("/status.Анна, статистика сайта", [{ ...zeusMention, offset: 8 }]),
    ...messageVariants("Zeus /stop.Анна", [
      { ...zeusMention, offset: 12, length: 3 },
      zeusMention,
      { ...zeusMention, offset: 11, length: 3 },
    ]),
    ...messageVariants("Zeus 💬 Зевс /stop@fixture_bot…", [zeusMention, { ...zeusMention, offset: 5, length: 7 }]),
    ...messageVariants("@alice @fixture_bot /reset", [
      { type: "mention", offset: 0, length: 6 },
      { type: "mention", offset: 7, length: 12 },
    ]),
  ]) expect(await post(handler, input)).toBe(200);
  for (const blocks of [
    ...argumentCommands.map((text) => [paragraph(text)]),
    ...formatCommands.map((text) => [paragraph(text)]),
    ...bomCommands.flatMap((text) => [
      [paragraph(text)], [paragraph([{ type: "text_mention", text: "Zeus" }, " " + text])],
    ]),
    ...mentionArguments.map(([name, arg]) => [paragraph([name, { type: "text_mention", text: "Анна" }, arg])]),
    [paragraph([{ type: "bot_command", text: "/custom", bot_command: "/custom" }, " file.txt"])],
    [paragraph(status)],
    [paragraph("/unknown-name")],
    [paragraph(["/", { type: "bold", text: "status" }, "@имя_бота, статистика сайта"])],
    [paragraph([{ type: "text_mention", text: "Zeus" }, "：/new"])],
    [paragraph([{ type: "text_mention", text: "Zeus" }, " /new"])],
    [paragraph(["/stop.", { type: "text_mention", text: "Анна" }])],
    [paragraph("/статус@имя_бота, статистика сайта")],
    [{ type: "photo", caption: { text: status } }],
    [{ type: "details", blocks: [{ type: "slideshow", blocks: [{ type: "video", caption: { credit: "/reset" } }] }] }],
    [{ type: "divider" }, { type: "list", items: [{ label: "", blocks: [paragraph("/stop…")] }] }],
    [{ type: "table", cells: [[{ text: ["/st", { type: "italic", text: "op" }] }]] }],
    [{ type: "buttons", buttons: [{ text: "/help" }] }],
  ]) {
    for (const input of richVariants(blocks)) expect(await post(handler, input)).toBe(200);
  }
  const mixed = update("статистика сайта");
  expect(await post(handler, { ...mixed, message: { ...mixed.message, rich_message: { blocks: [paragraph(status)] } } })).toBe(200);
  expect(await post(handler, { ...mixed, message: { ...mixed.message, rich_message: {} } })).toBe(200);
  for (const effect of [identity, lookup, send, ledger.has, ledger.reserve, relay])
    expect(effect).not.toHaveBeenCalled();
  expect(accepts("/portfolio")).toBe(false);
  expect(accepts("/portfolio@bot")).toBe(false);
});

test("ordinary messages, paths, URLs and confirmation callbacks still reach the gateway", async () => {
  const forwarded: unknown[] = [];
  const reports = new OwnerReports(() => owner, async () => ({}), "default", sendPrivate, memoryRetryLedger());
  const handler = webhook(reports, "default", () => webhookSecret, async (body) => {
    forwarded.push(JSON.parse(body));
    return 200;
  });
  for (const text of [
    "Лимиты",
    "Что значит /portfolio@bot?",
    "Поясни /stop…",
    "/portfolio/index.html",
    "/tmp/name",
    "/file.ext",
    "/stop@fixture_bot.txt",
    "/tmp/a.txt сравни с /tmp/b.txt",
    "/notes.txt поясни «/status»",
    "/My Report.pdf поясни /stop…",
    "https://example.org/status",
  ]) {
    const input = update(text);
    expect(await post(handler, input)).toBe(200);
    expect(forwarded.at(-1)).toEqual(input);
  }
  for (const text of [...spacedPaths, "/new/file", "/lost+found/report.txt", "/C++/guide.pdf", "/notes[1].txt", "/a,b/README", "/draft(2).отчёт"]) {
    for (const input of messageVariants(text)) {
      expect(await post(handler, input)).toBe(200);
      expect(forwarded.at(-1)).toEqual(input);
    }
  }
  for (const input of [
    ...spacedPaths.flatMap((text) => messageVariants(text, [{ type: "code", offset: 0, length: text.length }])),
    ...messageVariants("Zeus поясни /status", [zeusMention]),
    ...messageVariants("Zeus /notes[1].txt", [zeusMention]),
    ...messageVariants("Zeus /new", [{ ...zeusMention, offset: -1, length: 5 }]),
    ...messageVariants("/stop.Анна", [{ ...zeusMention, offset: 6, length: 5 }]),
    ...messageVariants("/отчёт.Анна.pdf", [{ ...zeusMention, offset: 7 }]),
    ...messageVariants("/My Files/@alice/file", [{ type: "mention", offset: 10, length: 6 }]),
    ...messageVariants("/docs@alice/file", [{ type: "mention", offset: 5, length: 6 }]),
    ...messageVariants("Что значит /статусАнна?", [{ ...zeusMention, offset: 18 }]),
  ]) {
    expect(await post(handler, input)).toBe(200);
    expect(forwarded.at(-1)).toEqual(input);
  }
  for (const blocks of [
    ...spacedPaths.map((text) => [paragraph(text)]),
    [paragraph(["/Program Files/Docs/report.pdf ", status])],
    [paragraph("Лимиты")],
    [paragraph(["Что значит ", status, "?"])],
    [paragraph(["/C", { type: "bold", text: "++/guide.pdf" }])],
    [paragraph(["/отчёт.", { type: "text_mention", text: "Анна" }, ".pdf"])],
    [{ type: "photo", caption: { text: "/notes[1].txt", credit: status } }],
    [{ type: "details", summary: "https://example.org/help", blocks: [paragraph(status)] }],
    [{ type: "list", items: [{ label: "Пример", blocks: [paragraph("/reset")] }] }],
    [{ type: "buttons", buttons: [{ text: "Подтвердить", data: "/status" }] }],
  ]) {
    for (const input of richVariants(blocks)) {
      expect(await post(handler, input)).toBe(200);
      expect(forwarded.at(-1)).toEqual(input);
    }
  }
  const { update_id, message } = update("/status");
  const { chat, date, message_id, from } = message;
  const callback = { id: "button", data: "/confirm", from };
  const rich = { ...message, text: undefined, rich_message: { blocks: [paragraph(status)] } };
  for (const origin of [message, rich]) {
    expect(await post(handler, { update_id, callback_query: { ...callback, message: origin } })).toBe(200);
    expect(forwarded.at(-1)).toEqual({ update_id, callback_query: { ...callback, message: { chat, date, message_id } } });
  }
});

test("only authenticated sanitized owner updates reach the native webhook", async () => {
  const forwarded: string[] = [];
  const reports = new OwnerReports(
    () => owner,
    async () => ({ visitors: 42 }),
    "default",
    sendPrivate,
    memoryRetryLedger(),
  );
  const handler = webhook(
    reports,
    "default",
    () => webhookSecret,
    async (body, token) => {
      expect(token).toBe(webhookSecret);
      forwarded.push(body);
      return forwarded.length === 1 ? 503 : 200;
    },
  );
  const raw = update("Сколько сегодня посетителей на сайте?");
  const input = { ...raw, message: { ...raw.message, quote: { text: "private-marker" } } };
  expect(await post(handler, input, "y".repeat(36))).toBe(403);
  expect(forwarded).toHaveLength(0);
  expect(await post(handler, input)).toBe(502);
  expect(await post(handler, input)).toBe(200);
  expect(await post(handler, input)).toBe(200);
  expect(forwarded).toHaveLength(2);
  expect(JSON.parse(forwarded[0]).message.text).toBe(JSON.parse(forwarded[1]).message.text);
  expect(forwarded[0]).not.toMatch(/private-marker|посетителей/);
  const safe = JSON.parse(forwarded[0]);
  const start = sent.length;
  for (let i = 0; i < 2; i++) expect(await dispatch(reports, safe)).toEqual({ handled: true });
  expect(sent).toHaveLength(start + 1);
  expect(sent.at(-1)?.[2]).toContain("42");
});

test.each(["restart", "ledger expiry"])("a failed private follow-up is not relayed raw after %s", async (boundary) => {
  const directory = mkdtempSync(join(tmpdir(), "portfolio-retries-"));
  const original = Date.now;
  let clock = original();
  Date.now = () => clock;
  try {
    const make = () =>
      new OwnerReports(
        () => owner,
        async () => ({ visitors: 1 }),
        "default",
        async () => {},
        privateRetryLedger(directory),
      );
    const reports = make();
    const first = update("Сколько было посетителей?", 91);
    await dispatch(reports, reports.ingress(first, ctx));
    clock += 899000;
    const follow = update("А вчера?", 92);
    const forwarded: ReturnType<typeof update>[] = [];
    const relay = async (body: string) => {
      forwarded.push(JSON.parse(body));
      return forwarded.length <= 2 ? 503 : 200;
    };
    const live = webhook(reports, "default", () => webhookSecret, relay);
    expect(await post(live, follow)).toBe(502);
    expect(forwarded[0].message.text).toStartWith("portfolio-request-");
    clock += 2000;
    expect(await post(live, follow)).toBe(502);
    expect(forwarded[1]).toEqual(forwarded[0]);
    const markers = readdirSync(directory).sort();
    expect(markers).toEqual([`91.${first.message.date}`, `92.${follow.message.date}`]);
    expect(markers.map((name) => statSync(join(directory, name)).size)).toEqual([0, 0]);
    if (boundary === "ledger expiry") clock += 301000;
    const handler = webhook(boundary === "restart" ? make() : reports, "default", () => webhookSecret, relay);
    const ordinary = update("А вчера?", 93);
    expect(await post(handler, follow)).toBe(200);
    expect(await post(handler, ordinary)).toBe(200);
    expect(forwarded).toEqual([forwarded[0], forwarded[0], ordinary]);
    clock += 8 * 86400000;
    const reusedId = update("А вчера?", follow.update_id);
    expect(await post(handler, reusedId)).toBe(200);
    expect(forwarded.at(-1)).toEqual(reusedId);
  } finally {
    Date.now = original;
    rmSync(directory, { recursive: true });
  }
});

test("an unavailable retry ledger fails closed before forwarding owner text", async () => {
  const directory = mkdtempSync(join(tmpdir(), "portfolio-retries-"));
  try {
    const lookup = async () => ({ visitors: 1 });
    const send = async () => {};
    const ledger = privateRetryLedger(directory);
    const reports = new OwnerReports(() => owner, lookup, "default", send, {
      has: ledger.has,
      reserve: () => {
        throw Error("write failed");
      },
    });
    const raw = update("Сколько было посетителей?", 100);
    const forwarded: string[] = [];
    const relay = async (body: string) => {
      forwarded.push(body);
      return 200;
    };
    expect(await post(webhook(reports, "default", () => webhookSecret, relay), raw)).toBe(503);
    const recovered = new OwnerReports(() => owner, lookup, "default", send, ledger);
    const handler = webhook(recovered, "default", () => webhookSecret, relay);
    expect(await post(handler, raw)).toBe(200);
    chmodSync(directory, 0o755);
    expect(await post(handler, raw)).toBe(503);
    expect(await post(handler, update("А вчера?", 102))).toBe(503);
    expect(forwarded).toHaveLength(1);
    expect(JSON.parse(forwarded[0]).message.text).toStartWith("portfolio-request-");
  } finally {
    rmSync(directory, { recursive: true });
  }
});

test("dispatch uses the report scope captured at ingress even after another report", async () => {
  const reads: import("./queries").Query[] = [];
  const reports = new OwnerReports(
    () => owner,
    async (q) => {
      reads.push(q);
      return {};
    },
    "default",
    async () => {},
    memoryRetryLedger(),
  );
  await dispatch(reports, reports.ingress(update("Покажи список посетителей за 2026-12-10", 94), ctx));
  const follow = reports.ingress(update("Дальше", 95), ctx);
  await dispatch(reports, reports.ingress(update("Сколько было посетителей за 2026-12-11?", 96), ctx));
  await dispatch(reports, follow);
  expect(reads).toEqual([
    { report: "profiles", from: "2026-12-10", to: "2026-12-10", page: 1 },
    { report: "summary", from: "2026-12-11", to: "2026-12-11" },
    { report: "profiles", from: "2026-12-10", to: "2026-12-10", page: 2 },
  ]);
});

test("dispatch asks for scope without a read when the captured context expires", async () => {
  const original = Date.now;
  let clock = original();
  Date.now = () => clock;
  try {
    const reads: import("./queries").Query[] = [];
    const replies: string[] = [];
    const reports = new OwnerReports(
      () => owner,
      async (q) => {
        reads.push(q);
        return {};
      },
      "default",
      async (_account, _owner, text) => {
        replies.push(text);
      },
      memoryRetryLedger(),
    );
    await dispatch(reports, reports.ingress(update("Покажи список посетителей за 2026-12-10", 97), ctx));
    clock += 899000;
    const follow = reports.ingress(update("А вчера?", 98), ctx);
    clock += 2000;
    await dispatch(reports, reports.ingress(update("Сколько было посетителей за 2026-12-11?", 99), ctx));
    expect(await dispatch(reports, follow)).toEqual({ handled: true });
    expect(reads).toHaveLength(2);
    expect(replies).toHaveLength(3);
    expect(replies.at(-1)).toMatch(/укажи.*период/i);
  } finally {
    Date.now = original;
  }
});
test("latest visitor spans retention unless the owner explicitly limits dates", async () => {
  const { answer } = await import("./queries");
  const profile = "f".repeat(32);
  const read: import("./queries").Read = async (q) => {
    if (q.from === q.to) return { rows: [] };
    expect(Date.parse(q.to) - Date.parse(q.from)).toBe(30 * 86400000);
    return q.report === "profiles"
      ? { rows: [{ profile }] }
      : { rows: [{ profile, at: 1, question: "yesterday-marker" }] };
  };
  const question = "Что спрашивал последний посетитель?";
  expect((await answer(question, read)).text).toContain("yesterday-marker");
  expect((await answer(question + " сегодня", read)).text).not.toContain("yesterday-marker");
});
test("GitHub conversion follows the displayed active time ranking", async () => {
  const { answer } = await import("./queries");
  const a = { path: "/projects/1", name: "Alpha", views: 7, meanMs: 30, github: 1, visitors: 5 };
  const b = { path: "/projects/2", name: "Beta", views: 5, meanMs: 3000, github: 3, visitors: 4 };
  const read = async () => ({ ranking: [a, b], observed: { pages: [a, b] } });
  const first = await answer("На каком проекте задерживаются дольше?", read);
  expect(first.text.indexOf("Beta")).toBeLessThan(first.text.indexOf("Alpha"));
  expect((await answer("Сколько из них перешли на GitHub?", read, first.next)).text).toContain("3 из 4");
});

test("private retries never fall through to ordinary text once follow-up context expires", async () => {
  const original = Date.now;
  let clock = original();
  Date.now = () => clock;
  try {
    const reports = new OwnerReports(
      () => owner,
      async () => ({ visitors: 1 }),
      "default",
      sendPrivate,
      memoryRetryLedger(),
    );
    const first = reports.ingress(update("Сколько было посетителей?", 81), ctx);
    await reports.dispatch({ isGroup: false, content: first.message.text, messageId: "81" }, ctx);
    clock += 899000;
    const follow = update("А вчера?", 82);
    const pending = reports.ingress(follow, ctx).message.text;
    expect(pending).toStartWith("portfolio-request-");
    clock += 2000;
    expect(reports.ingress(follow, ctx).message.text).toBe(pending);
    reports.admitted(82, pending);
    expect(reports.ingress(follow, ctx).message.text).toEndWith("denied");
    clock += 30000;
    expect(reports.ingress(follow, ctx).message.text).toEndWith("denied");
  } finally {
    Date.now = original;
  }
});
test("timeline labels time ending at midnight by the start of the sample", async () => {
  const { answer } = await import("./queries");
  const profile = "f".repeat(32);
  const result = await answer("Покажи профиль " + profile + " за 2026-12-13", async () => ({
    rows: [{ kind: "time", profile, at: Date.parse("2026-12-13T17:00:00Z"), ms: 10000, path: "/" }],
  }));
  expect(result.text).toContain("23:59:50");
});
