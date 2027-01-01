import { timingSafeEqual } from "node:crypto";
import type { IncomingMessage, ServerResponse } from "node:http";
import { closeSync, constants, fstatSync, fsyncSync, lstatSync, openSync, readFileSync, type Stats } from "node:fs";
import { homedir } from "node:os";
import type { OpenClawPluginApi, OpenClawPluginDefinition } from "openclaw/plugin-sdk/plugin-entry";
import { accepts, answer, type Context, type Query, type Read, type Result } from "./queries";

function privateValue(path: string) {
  const fd = openSync(homedir() + "/" + path, constants.O_RDONLY | constants.O_NOFOLLOW);
  try {
    const s = fstatSync(fd);
    if (!s.isFile() || s.uid !== process.getuid?.() || s.mode & 0o077 || s.size > 1024)
      throw Error("Invalid configuration");
    return readFileSync(fd, "utf8").trim();
  } finally {
    closeSync(fd);
  }
}

async function read(q: Query): Promise<Result> {
  const key = privateValue(".config/pantheon/portfolio-token");
  if (!/^[!-~]{32,1024}$/.test(key)) throw Error("Invalid configuration");
  const response = await fetch("https://begenchgeldyev.com/api/pantheon/analytics", {
    method: "POST",
    headers: { authorization: "Bearer " + key, "content-type": "application/json" },
    body: JSON.stringify(q),
    redirect: "error",
    signal: AbortSignal.timeout(8000),
    cache: "no-store",
  });
  if (!response.ok || !response.body || !response.headers.get("content-type")?.startsWith("application/json"))
    throw Error("Unavailable");
  const reader = response.body.getReader();
  const chunks: Uint8Array[] = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.length;
    if (size > 1048576) {
      await reader.cancel();
      throw Error("Oversized report");
    }
    chunks.push(value);
  }
  const r = JSON.parse(Buffer.concat(chunks).toString("utf8"));
  if (r.version !== 1 || r.zone !== "Asia/Tomsk" || r.from !== q.from || r.to !== q.to || r.report !== q.report)
    throw Error("Incompatible report");
  return r;
}

type Channel = { accountId?: string; channelId?: string };
type Delivery = Channel & { senderId?: string; conversationId?: string; sessionKey?: string; messageId?: string };
type Message = {
  content: string;
  isGroup?: boolean;
  messageId?: string;
  senderId?: string;
  sessionKey?: string;
  channel?: string;
};
type Pending = { owner: string; id: string; expires: number; text: string; prior?: Context };
type RetryLedger = { has(key: string): boolean; reserve(key: string): boolean };
const placeholder = "portfolio-request-";
const blocked: { handled: true; text?: string } = { handled: true };
const object = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object";
const route = "agent:zeus:main";

// Match deploy/telegram-boundary.mjs before any private report processing.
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

type MentionApi = Pick<OpenClawPluginApi, "config" | "runtime">;

function groupMentions(message: Record<string, unknown>, accountId: string, api: MentionApi): RegExp[] {
  const { chat } = message;
  if (!object(chat) || (chat.type !== "group" && chat.type !== "supergroup")) return [];
  const cfg = api.config;
  const { routing, mentions } = api.runtime.channel;
  const id = String(chat.id);
  const forum = chat.is_forum === true || (chat.type === "supergroup" && message.is_topic_message === true);
  const topic = forum ? String(message.message_thread_id ?? 1) : undefined;
  const route = routing.resolveAgentRoute({
    cfg, channel: "telegram", accountId,
    peer: { kind: "group", id: topic ? `${id}:topic:${topic}` : id },
    parentPeer: topic ? { kind: "group", id } : undefined,
  });
  // Telegram applies a configured topic agent after resolving the peer binding.
  let agentId = route.agentId;
  if (topic) {
    const telegram = cfg.channels?.telegram;
    const accounts = telegram?.accounts ?? {};
    const account = Object.keys(accounts).find((key) => key.toLowerCase() === accountId.toLowerCase());
    const local = account ? accounts[account]?.groups : undefined;
    // On a single account an empty groups map inherits the channel defaults.
    const groups = local && (Object.keys(local).length || Object.keys(accounts).length > 1) ? local : telegram?.groups;
    const topics = (groups?.[id] ?? groups?.["*"])?.topics;
    agentId = (topics?.[topic]?.agentId ?? topics?.["*"]?.agentId)?.trim() || agentId;
  }
  // Match stripMentions, which uses the routed agent's patterns independently
  // of the provider's mention admission policy. Only wrap SDK-validated regexes.
  return mentions.buildMentionRegexes(cfg, agentId).map((pattern) =>
    new RegExp(`(?:${pattern.source})(?:!(?=\\s|$))?`, pattern.global ? pattern.flags : pattern.flags + "g"));
}

function commandText(text: unknown, entities: unknown, check: typeof startsWithCommand) {
  if (typeof text !== "string") return false;
  if (!Array.isArray(entities)) return check(text);

  // Mark range boundaries in UTF-16 units, then mask the union in one pass.
  // Overlapping or out-of-order mentions must not change later offsets.
  let edges;
  const commands = new Set<number>();
  for (const e of entities) {
    if (e?.type !== "mention" && e?.type !== "text_mention" && e?.type !== "bot_command") continue;
    const { offset, length } = e;
    if (!Number.isInteger(offset) || !Number.isInteger(length) ||
        offset < 0 || length <= 0 || offset + length > text.length) continue;
    if (e.type === "bot_command") {
      commands.add(offset);
      continue;
    }
    edges ??= new Int32Array(text.length + 1);
    edges[offset]++;
    edges[offset + length]--;
  }
  const explicit = (offset: number) => commands.has(offset);
  if (check(text, text, explicit)) return true;
  if (!edges) return false;
  const units = text.split("");
  for (let i = 0, depth = 0; i < units.length; i++) {
    depth += edges[i];
    if (depth) units[i] = " ";
  }
  return check(units.join(""), text, explicit);
}

// Keep ECMAScript whitespace (including U+FEFF) as a command delimiter.
const ignoredFormats = /(?!\s)\p{Cf}/gu;
// Quotes, opening brackets and backticks can start a path after an address.
// A period attached to the address itself still separates a command.
const relativeDots = /(?:^|[\s\p{Quotation_Mark}\p{Ps}<`])\.{1,2}$/u;

// Match literal names (including ZWJ) before retrying without format controls.
// Remove only controls still present after masking, keeping both views aligned.
function checkMentionForms(text: string, raw: string, explicit: ((offset: number) => boolean) | undefined,
  check: typeof startsWithCommand) {
  // Some configured nicknames require trailing whitespace. Retry their
  // delimiters as spaces without moving the command or changing its arguments.
  const match: typeof startsWithCommand = (input, source = input, commandAt) => {
    if (check(input, source, commandAt)) return true;
    const lead = input.slice(0, input.indexOf("/"));
    // Fold only trailing delimiters. Keep punctuation inside literal names
    // and don't turn a separate ./ or ../ into a command prefix.
    if (relativeDots.test(lead)) return false;
    let suffix;
    const delimiters = /[\p{L}\p{M}\p{N}_\p{So}]((?:(?![@_~\\])[\s\p{P}\p{S}\uFE0E\uFE0F])+)/gu;
    for (const run of lead.matchAll(delimiters)) suffix = run;
    if (!suffix || suffix.index + suffix[0].length !== lead.length) return false;
    const spaced = lead.slice(0, -suffix[1].length) + " ".repeat(suffix[1].length);
    return spaced !== lead && check(spaced + input.slice(lead.length), spaced + source.slice(lead.length), commandAt);
  };
  if (match(text, raw, explicit)) return true;
  const clean = text.replace(ignoredFormats, "");
  if (clean === text) return false;
  const source = raw === text ? clean : raw.replace(ignoredFormats,
    (mark, index) => text.startsWith(mark, index) ? "" : mark);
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
function startsWithCommand(text: string, raw = text, explicit?: (offset: number) => boolean, isSkill?: (name: string) => boolean) {
  // Remove invisible format controls only after applying all UTF-16 ranges.
  const slash = text.indexOf("/");
  if (slash < 0) return false;
  const lead = text.slice(0, slash).replace(ignoredFormats, "").trimStart();
  if (lead) {
    // Punctuation alone is not an address. Only allow it after a username
    // or a mention removed before this slash, never one later in the text.
    const original = raw === text ? lead : raw.slice(0, slash).replace(ignoredFormats, "");
    const masked = raw !== text && original.replace(/\s/g, "") !== lead.replace(/\s/g, "");
    if (!masked && !lead.startsWith("@")) return false;
    // Test the path boundary before removing the address and its spacing.
    if (relativeDots.test(original)) return false;
    const rest = lead.replace(/@[\p{L}\p{M}\p{N}_]+/gu, "");
    if (/[@\\]|~$|[^\s\p{P}\p{S}\uFE0E\uFE0F]/u.test(rest)) return false;
  }
  const view = text.slice(slash).replace(ignoredFormats, "");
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
    if (pathMarker.test(visible.replace(ignoredFormats, ""))) return !!explicit?.(slash);
  }
  if (!component || /[:：]|(?! )\s/u.test(component)) return true;
  // Before the first path marker, a separate /file, ./file, ../file,
  // ~/file or .filename is an argument. Symbols can still end a directory.
  const last = component.slice(component.lastIndexOf(" ") + 1);
  if (["", ".", "..", "~"].includes(last)) return true;

  // A filename can precede other arguments. Keep a bare -- inside a name
  // ambiguous, as in /Trip 2026 -- final.pdf.
  if (/^ +-\S|\s(?:\p{Quotation_Mark}|`|--?[\p{L}\p{N}_]|(?:\.{1,2}|~)[\\/])/u.test(tail)) return true;
  // Masking @alice in /My Files/@alice/file must not invent a new path.
  // A later /status can illustrate a command, while /status/file is a path.
  const source = raw === text ? tail : raw.slice(slash).replace(ignoredFormats, "");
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

// The standalone webhook cannot import the gateway's getTelegramTextParts.
// Follow its reading order. Inline runs concatenate, while blocks and captions
// are separated by whitespace. Do not scan metadata or individual runs.
function richText(rich: unknown, maskMentions: boolean, maskCommands = false) {
  function record(value: unknown) {
    if (!object(value)) throw Error("Invalid rich message");
    return value;
  }
  function rows(value: unknown, render: (item: Record<string, unknown>) => string): string {
    if (!Array.isArray(value)) throw Error("Invalid rich message");
    return value.map((item) => render(record(item))).join("\n");
  }
  function inline(value: unknown): string {
    if (value === undefined) return "";
    if (typeof value === "string") return value;
    if (Array.isArray(value)) return value.map(inline).join("");
    const run = record(value);
    switch (run.type) {
      case "anchor": return "";
      case "button": return inline(record(run.button).text);
      case "custom_emoji": return inline(run.alternative_text);
      case "mathematical_expression": return inline(run.expression);
      case "bot_command": {
        const text = inline(run.text);
        return maskCommands ? text.replaceAll("/", "#") : text;
      }
      case "text_mention": {
        const text = inline(run.text);
        return maskMentions ? " ".repeat(text.length) : text;
      }
    }
    return inline(run.text);
  }
  function caption(value: unknown): string {
    if (!value) return "";
    const { text, credit } = record(value);
    return [inline(text), inline(credit)].join("\n");
  }
  function block(b: Record<string, unknown>): string {
    switch (b.type) {
      case "paragraph": case "heading": case "pre": case "footer": case "thinking":
        return inline(b.text);
      case "expandable_blockquote":
        return "blocks" in b ? [rows(b.blocks, block), inline(b.credit)].join("\n") : caption(b);
      case "pullquote": return caption(b);
      case "mathematical_expression": return inline(b.expression);
      case "blockquote": return [inline(b.credit), rows(b.blocks, block)].join("\n");
      case "collage": case "slideshow": return [caption(b.caption), rows(b.blocks, block)].join("\n");
      case "details": return [inline(b.summary), rows(b.blocks, block)].join("\n");
      case "list": return rows(b.items, (item) => [inline(item.label), rows(item.blocks, block)].join("\n"));
      case "table": {
        if (!Array.isArray(b.cells)) throw Error("Invalid rich message");
        return [inline(b.caption), ...b.cells.map((row) => rows(row, (cell) => inline(cell.text)))].join("\n");
      }
      case "animation": case "audio": case "document": case "map": case "photo": case "video": case "voice_note":
        return caption(b.caption);
      case "buttons": return rows(b.buttons, (button) => inline(button.text));
      default: return "";
    }
  }
  return rows(record(rich).blocks, block);
}

function hasCommand(message: unknown, accountId: string, api?: MentionApi, isSkill?: (name: string) => boolean) {
  if (!object(message)) return false;
  let mentions: RegExp[] | undefined;
  const check: typeof startsWithCommand = (text, raw = text, explicit) => {
    if (startsWithCommand(text, raw, explicit, isSkill)) return true;
    if (!api || !text.includes("/")) return false;
    const patterns = mentions ??= groupMentions(message, accountId, api);
    if (!patterns.length) return false;
    return checkMentionForms(text, raw, explicit, (input, source, commandAt) => {
      // Trim before anchored patterns and keep UTF-16 offsets for bot_command.
      let projected = input.trimStart();
      for (const pattern of patterns) {
        projected = projected.replace(pattern, (match) =>
          /\s!$/.test(match) ? " ".repeat(match.length - 1) + "!" : " ".repeat(match.length));
      }
      projected = projected.padStart(input.length);
      return projected !== input && startsWithCommand(projected, source, commandAt, isSkill);
    });
  };
  if (commandText(message.text, message.entities, check) ||
      commandText(message.caption, message.caption_entities, check)) return true;
  if (!message.rich_message) return false;
  try {
    const text = richText(message.rich_message, false);
    const explicit = (offset: number) => richText(message.rich_message, false, true)[offset] !== "/";
    if (check(text, text, explicit)) return true;
    const projected = richText(message.rich_message, true);
    return projected !== text && check(projected, text, explicit);
  } catch {
    // Discard malformed rich bodies before any private processing or relay.
    return true;
  }
}

export function privateRetryLedger(directory: string): RetryLedger {
  const marker = (key: string) => {
    if (!/^-?\d+\.-?\d+$/.test(key)) throw Error("Invalid retry key");
    return directory + "/" + key;
  };
  const verify = (s: Stats) => {
    if (!s.isDirectory() || s.uid !== process.getuid?.() || (s.mode & 0o777) !== 0o700)
      throw Error("Invalid retry ledger");
  };
  return {
    has(key) {
      verify(lstatSync(directory));
      return lstatSync(marker(key), { throwIfNoEntry: false }) !== undefined;
    },
    reserve(key) {
      const dir = openSync(directory, constants.O_RDONLY | constants.O_DIRECTORY | constants.O_NOFOLLOW);
      try {
        verify(fstatSync(dir));
        let fd: number;
        try {
          fd = openSync(marker(key), constants.O_WRONLY | constants.O_CREAT | constants.O_EXCL, 0o600);
        } catch (error) {
          if ((error as NodeJS.ErrnoException).code === "EEXIST") return false;
          throw error;
        }
        try {
          fsyncSync(fd);
          fsyncSync(dir);
          return true;
        } finally {
          closeSync(fd);
        }
      } finally {
        closeSync(dir);
      }
    },
  };
}

function stripQuoted(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(stripQuoted);
  if (!object(value)) return value;
  if (Object.keys(value).some((k) => k.startsWith("forward_")) || value.is_automatic_forward) return {};
  return Object.fromEntries(
    Object.entries(value)
      .filter(
        ([key]) => !["external_reply", "reply_to_message", "quote", "reply_to_story", "pinned_message"].includes(key),
      )
      .map(([key, v]) => [key, stripQuoted(v)]),
  );
}

type PrivateSender = (account: string, owner: string, text: string) => Promise<void>;

// Bypass the gateway's outbound transcript mirror and Telegram prompt cache.
async function sendPrivate(account: string, owner: string, text: string) {
  const token = privateValue(".config/pantheon/portfolio-bot-" + account);
  if (!/^[1-9]\d{3,19}:[A-Za-z0-9_-]{30,128}$/.test(token)) throw Error("Invalid configuration");
  const response = await fetch("https://api.telegram.org/bot" + token + "/sendMessage", {
    method: "POST",
    redirect: "error",
    cache: "no-store",
    signal: AbortSignal.timeout(8000),
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ chat_id: owner, text, protect_content: true, link_preview_options: { is_disabled: true } }),
  });
  const receipt = await response.json();
  if (!response.ok || receipt?.ok !== true || String(receipt.result?.chat?.id) !== owner)
    throw Error("Unconfirmed delivery");
}

export class OwnerReports {
  private pending = new Map<string, Pending>();
  private recent = new Map<number, { expires: number; key: string; admitted: boolean }>();
  private prior?: Context;
  private lastOwner?: string;
  constructor(
    private owner: () => string,
    private lookup: Read,
    private account: string,
    private send: PrivateSender,
    private retries: RetryLedger,
  ) {}
  private identity() {
    try {
      const id = this.owner();
      if (id !== this.lastOwner) {
        this.lastOwner = id;
        this.prior = undefined;
        this.pending.clear();
      }
      if (/^[1-9]\d{0,18}$/.test(id)) return id;
    } catch {}
  }
  ingress<T>(input: T, ctx: Channel): T {
    if (ctx.channelId !== "telegram" || !object(input)) return input;
    if (object(input.callback_query)) {
      const { message: origin, ...callback_query } = input.callback_query;
      const ref =
        object(origin) && object(origin.chat)
          ? {
              message_id: origin.message_id,
              chat: origin.chat,
              date: origin.date,
              message_thread_id: origin.message_thread_id,
              is_topic_message: origin.is_topic_message,
            }
          : undefined;
      return { update_id: input.update_id, callback_query: stripQuoted({ ...callback_query, message: ref }) } as T;
    }
    const raw = input.message;
    if (!object(raw) || !object(raw.chat) || !object(raw.from)) return stripQuoted(input) as T;
    const owner = this.identity();
    const direct = raw.chat.type === "private" && String(raw.chat.id) === String(raw.from.id) && ctx.accountId === this.account;
    const mine = direct && owner && String(raw.from.id) === owner;
    const now = Date.now();
    for (const [k, v] of this.pending) if (v.expires <= now) this.pending.delete(k);
    for (const [k, v] of this.recent) if (v.expires <= now) this.recent.delete(k);
    const sanitized = (text: string) =>
      ({
        update_id: input.update_id,
        message: { message_id: raw.message_id, chat: raw.chat, from: raw.from, date: raw.date, text },
      }) as T;
    if (
      Object.keys(raw).some((k) => k.startsWith("forward_")) ||
      raw.is_automatic_forward ||
      raw.via_bot ||
      raw.sender_chat
    )
      return sanitized(placeholder + "denied");
    const update =
      typeof input.update_id === "number" && Number.isSafeInteger(input.update_id) ? input.update_id : undefined;
    const date = typeof raw.date === "number" && Number.isSafeInteger(raw.date) ? raw.date : undefined;
    const retryKey = direct && update !== undefined ? `${update}.${date ?? 0}` : undefined;
    const previous = retryKey === undefined || update === undefined ? undefined : this.recent.get(update);
    const reserved = retryKey !== undefined && this.retries.has(retryKey);
    const fresh =
      Number.isSafeInteger(raw.message_id) && date !== undefined && Math.abs(now - date * 1000) <= 120000;
    if (previous || reserved) {
      const request = previous && !previous.admitted ? this.pending.get(previous.key) : undefined;
      if (
        reserved &&
        mine &&
        !raw.from.is_bot &&
        fresh &&
        previous &&
        request &&
        request.owner === owner &&
        request.id === String(raw.message_id) &&
        request.text === raw.text
      )
        return sanitized(previous.key);
      return sanitized(placeholder + "denied");
    }
    const prior = mine && this.prior && this.prior.expires > now ? this.prior : undefined;
    if (typeof raw.text !== "string" || !accepts(raw.text, prior))
      return { update_id: input.update_id, message: stripQuoted(raw) } as T;
    if (!mine || !owner || raw.from.is_bot || update === undefined || retryKey === undefined)
      return sanitized(placeholder + "denied");
    if (!this.retries.reserve(retryKey) || !fresh || this.pending.size >= 32 || this.recent.size >= 512)
      return sanitized(placeholder + "denied");
    const key = placeholder + crypto.randomUUID();
    this.recent.set(update, { expires: now + 300000, key, admitted: false });
    this.pending.set(key, {
      owner,
      text: raw.text,
      id: String(raw.message_id),
      expires: now + 30000,
      prior: prior && { ...prior },
    });
    setTimeout(() => this.pending.delete(key), 30000).unref();
    return sanitized(key);
  }
  admitted(update: number, key: unknown) {
    const entry = this.recent.get(update);
    if (entry && entry.key === key) entry.admitted = true;
  }
  async dispatch(event: Message, ctx: Delivery) {
    const key = event.content?.trim();
    if (!key?.startsWith(placeholder)) return;
    const item = this.pending.get(key);
    this.pending.delete(key);
    if (!item) return blocked;
    const valid = () =>
      item.expires > Date.now() &&
      item.owner === this.identity() &&
      ctx.channelId === "telegram" &&
      ctx.accountId === this.account &&
      ctx.senderId === item.owner &&
      ctx.conversationId === item.owner &&
      ctx.sessionKey === route &&
      event.isGroup === false &&
      event.messageId === item.id &&
      (!ctx.messageId || ctx.messageId === item.id) &&
      (!event.senderId || event.senderId === item.owner) &&
      (!event.sessionKey || event.sessionKey === route) &&
      (!event.channel || event.channel === "telegram");
    if (!valid()) return blocked;
    let text: string;
    let next: Context | undefined;
    try {
      if (item.prior && item.prior.expires <= Date.now()) {
        text = "Срок действия контекста истёк. Укажи тему отчёта и период заново.";
      } else {
        const result = await answer(
          item.text,
          async (q) => {
            if (!valid()) throw Error("Expired");
            return this.lookup(q);
          },
          item.prior,
        );
        next = result.next;
        // Visitor text must stay literal even when the channel parses delivery directives.
        text = result.text.replace(/\[\[/g, "[\u200b[").replace(/MEDIA:/gi, "MEDIA\u200b:");
      }
    } catch {
      text = "Не удалось получить отчёт. Проверь период и доступность сайта.";
    }
    if (!valid()) return blocked;
    try {
      await this.send(this.account, item.owner, text);
      if (valid() && next) this.prior = next;
    } catch {
      // A transport failure can mean Telegram accepted the message. Never replay it.
      console.warn("Portfolio report delivery unconfirmed");
    }
    return blocked;
  }
}

type Relay = (body: string, secret: string) => Promise<number>;
async function relay(body: string, secret: string) {
  const response = await fetch("http://127.0.0.1:18789/telegram-webhook", {
    method: "POST",
    redirect: "error",
    headers: { "content-type": "application/json", "x-telegram-bot-api-secret-token": secret },
    body,
    signal: AbortSignal.timeout(10000),
  });
  await response.body?.cancel();
  return response.status;
}

// Runs ahead of Telegram's durable ingress on the pinned OpenClaw release.
export function webhook(
  reports: OwnerReports, accountId: string, secret: () => string, forward: Relay = relay, api?: MentionApi,
) {
  // The staged gateway caches a name-only predicate for its configured agents.
  const commands = api?.runtime?.channel?.commands;
  const lookup = commands && "telegramSkillLookup" in commands && commands.telegramSkillLookup;
  const isSkill = typeof lookup === "function" && api ? lookup(api.config) : undefined;
  return async (req: IncomingMessage, res: ServerResponse) => {
    const finish = (status: number) => {
      res.statusCode = status;
      res.end();
    };
    try {
      if (req.method !== "POST") return finish(405);
      const key = secret();
      const raw = req.headers["x-telegram-bot-api-secret-token"];
      if (
        !/^[A-Za-z0-9_-]{32,256}$/.test(key) ||
        typeof raw !== "string" ||
        Buffer.byteLength(raw) !== key.length ||
        !timingSafeEqual(Buffer.from(raw), Buffer.from(key))
      )
        return finish(403);
      const chunks: Buffer[] = [];
      let size = 0;
      for await (const chunk of req) {
        size += chunk.length;
        if (size > 1048576) return finish(413);
        chunks.push(Buffer.from(chunk));
      }
      const input = JSON.parse(Buffer.concat(chunks).toString("utf8"));
      if (!object(input) || typeof input.update_id !== "number" || !Number.isSafeInteger(input.update_id))
        return finish(400);
      // Drop commands before a report can reserve the update or hide its text behind a placeholder.
      const messages = [
        input.message,
        input.edited_message,
        input.channel_post,
        input.edited_channel_post,
        input.business_message,
        input.edited_business_message,
      ];
      if (messages.some((message) => hasCommand(message, accountId, api, isSkill))) return finish(200);
      const safe = reports.ingress(input, { accountId, channelId: "telegram" });
      if (object(safe.message) && safe.message.text === placeholder + "denied") return finish(200);
      const status = await forward(JSON.stringify(safe), key);
      if (status !== 200 && status !== 204) return finish(502);
      if (object(safe.message)) reports.admitted(input.update_id, safe.message.text);
      finish(200);
    } catch {
      finish(503);
    }
  };
}

export default {
  id: "pantheon-portfolio",
  name: "Pantheon portfolio",
  register(api: OpenClawPluginApi) {
    const config = api.pluginConfig;
    if (config?.verifiedIsolation !== true || typeof config.account !== "string" || !config.account) return;
    const accounts = [config.account, ...(Array.isArray(config.additionalAccounts) ? config.additionalAccounts : [])];
    if (!accounts.every((id) => typeof id === "string" && /^[a-zA-Z0-9_-]{1,64}$/.test(id))) return;
    const reports = new OwnerReports(
      () => privateValue("bin/remind-impl/owner-chat"),
      read,
      config.account,
      sendPrivate,
      privateRetryLedger(homedir() + "/.config/pantheon/portfolio-retries-" + config.account),
    );
    const ids = [...new Set(accounts)];
    function secret(id: string) {
      const keys = ids.map((account) => privateValue(".config/pantheon/portfolio-webhook-" + account));
      if (new Set(keys).size !== keys.length) throw Error("Duplicate Telegram account secret");
      return keys[ids.indexOf(id)];
    }
    for (const id of ids) {
      api.registerHttpRoute({
        path: "/portfolio/telegram/" + id,
        auth: "plugin",
        match: "exact",
        handler: webhook(reports, id, () => secret(id), relay, api),
      });
    }
    api.on("before_dispatch", (event, ctx) => reports.dispatch(event, ctx), { priority: 10000 });
  },
} satisfies OpenClawPluginDefinition;
