import { execFile } from 'node:child_process';
import { closeSync, constants, fstatSync, openSync, readFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { promisify } from 'node:util';
import type { OpenClawPluginApi, OpenClawPluginDefinition } from 'openclaw/plugin-sdk/plugin-entry';
import { escapeNotePart, Notes, type Fork } from './notes';
import { installedControls, originalCommand, type Origin } from './controls';
import { answerLimits, parseLimits } from './limits.ts';
import { taskCommand } from './tasks.ts';
import { hasTimerMarker, reserveTimer, scheduleTimer, timerSeconds } from './timer.ts';
import { formatVoice, voiceCommand, type Reply, type Selection, type Speech } from './voice.ts';

const replyFormat = Symbol.for('pantheon.telegram.reply-format');
const origin = Symbol.for('pantheon.telegram.origin');
const callback = Symbol.for('pantheon.telegram.callback');

const route = 'agent:zeus:main';
// Native normalization interprets silence tokens before the reply hook runs.
// Keep selected words out of that path and leave a safe notice if the hook is absent.
const formatUnavailable = 'Не удалось подготовить ответ в выбранном формате.';
type Context = { senderId?: string; sessionKey?: string; messageId?: string; accountId?: string;
  conversationId?: string; channelId?: string };
type Message = Context & { content: string; channel?: string; isGroup?: boolean; body?: string; [origin]?:Origin };
type PortfolioEntry = { enabled?: boolean; config?: Record<string, unknown> };
type SendNotePart = (account: string, owner: string, text: string, current: () => boolean) => Promise<void>;

function standaloneSource(message: Origin['message']) {
  return message.message_id > 0 && !message.is_topic_message && !message.direct_messages_topic &&
    !Object.keys(message).some(key => key.startsWith('forward_') || key.startsWith('reply_to_')) &&
    !(Array.isArray(message.entities) && message.entities.some(e => ['blockquote', 'expandable_blockquote'].includes(e.type)));
}

// The portfolio webhook replaces private questions before any dispatch hook runs.
function filtersNotes(account: string, entry?: PortfolioEntry) {
  const config = entry?.config;
  return entry?.enabled !== false && config?.verifiedIsolation === true &&
    (config.account === account || (Array.isArray(config.additionalAccounts) && config.additionalAccounts.includes(account)));
}

function ownerChat() {
  const fd = openSync(homedir() + '/bin/remind-impl/owner-chat', constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    const info = fstatSync(fd);
    if (!info.isFile() || info.uid !== process.getuid?.() || info.mode & 0o077 || info.size > 64) return '';
    return readFileSync(fd, 'utf8').trim();
  } finally {
    closeSync(fd);
  }
}

async function limits() {
  const { stdout } = await promisify(execFile)(homedir() + '/bin/ai-limits', [], {
    env: { ...process.env, LIMITS_TZ: 'Asia/Tomsk' },
    timeout: 15000, killSignal: 'SIGKILL', maxBuffer: 16384, encoding: 'utf8',
  });
  return stdout;
}

export class Dialogue {
  private readonly recent = new Map<string, 'plain' | Selection>();
  private lastAnswer?: string;
  private readonly notes?: Notes;
  private currentOwner = '';

  constructor(private account: string, private owner: () => string, private read: () => Promise<string>,
              fork?: Fork, private now = Date.now, portfolio?: PortfolioEntry, private speech?: Speech,
              private sendNotePart?: SendNotePart) {
    if (fork) this.notes = new Notes(fork, now, filtersNotes(account, portfolio));
  }

  private identity() {
    let owner = '';
    try { owner = this.owner(); } catch { /* Revoke transient state on read failure. */ }
    if (this.currentOwner !== owner) {
      this.notes?.clear();
      this.lastAnswer = undefined;
      this.recent.clear();
      this.currentOwner = owner;
    }
    return owner;
  }

  private remember(key: string, selection?: Selection) {
    this.recent.set(key, selection ?? 'plain');
    if (this.recent.size > 512) this.recent.delete(this.recent.keys().next().value!);
  }

  async format(reply: Reply) {
    const { account, chat, session, messageId, text } = reply;
    if (account !== this.account || !/^[1-9]\d{0,18}$/.test(chat) || this.identity() !== chat ||
        ![route, 'agent:main:main', 'agent:seneca:main'].includes(session) ||
        !text.trim() || /^(?:NO_REPLY|REPLY_SKIP|ANNOUNCE_SKIP|HEARTBEAT_OK)$/.test(text.trim())) return;
    const key = session === route && messageId ? chat + ':' + messageId : undefined;
    const selection = key && this.recent.get(key);
    if (selection === 'plain') return;
    if (selection && key) {
      if (!text.endsWith(formatUnavailable)) return;
      this.remember(key);
      if (selection.mode === 'text') return { text: selection.text };
      reply = { ...reply, text: selection.text };
    } else this.lastAnswer = text.length <= 65536 ? text : undefined;
    const result = await formatVoice(reply, !!selection, this.speech);
    if (chat === this.identity()) return result;
  }

  async click(account:string, session:string, sender:string, chat:string, data:string, prompt:string) {
    if(account!==this.account || session!==route || !/^[1-9]\d{0,18}$/.test(sender) || sender!==chat ||
       this.identity()!==sender || this.notes?.collecting())return;
    const current=()=>this.identity()===sender && !this.notes?.collecting();
    const result=await installedControls(account+':'+sender)?.click(data,prompt,current);
    if(current())return result;
  }

  async dispatch(event: Message, ctx: Context) {
    if (ctx.channelId !== 'telegram' || ctx.accountId !== this.account || ctx.sessionKey !== route ||
        event.isGroup !== false || !event.messageId || (ctx.messageId && ctx.messageId !== event.messageId) ||
        (event.channel && event.channel !== ctx.channelId) || (event.sessionKey && event.sessionKey !== route) ||
        (event.accountId && event.accountId !== this.account) ||
        (event.conversationId && event.conversationId !== ctx.conversationId)) return;
    const owner = this.identity();
    if (!/^[1-9]\d{0,18}$/.test(owner) || ctx.senderId !== owner || ctx.conversationId !== owner ||
        (event.senderId && event.senderId !== owner)) return;
    const key = owner + ':' + event.messageId;
    if (this.recent.has(key)) return { handled: true };
    const source = event[origin];
    const trusted = source && source.account === this.account && source.session === route &&
      source.message && String(source.message.message_id) === event.messageId;
    // The same voice update can arrive with a different transcript or none at all.
    if (trusted && hasTimerMarker(source, owner)) return { handled: true };
    const command = event.content.trim().toLowerCase();
    const raw = trusted && originalCommand(source.message, owner, source.transcript);
    const standalone = trusted && standaloneSource(source.message);
    const seconds = standalone && typeof raw === 'string' ? timerSeconds(raw) : undefined;
    // The first message after expiry still belongs to Notes for its one-time notice.
    const forNotes = this.notes?.accepts(command);
    if (forNotes) {
      // Check the voice envelope even without a transcript. The placeholder is never parsed as a command.
      const voiceNote = standalone && source.message.voice && originalCommand(source.message, owner, 'voice');
      if (trusted && (voiceNote || seconds !== undefined)) {
        // The draft is transient, but replay must never turn a fragment into a command.
        try { if (!reserveTimer(source, owner)) return { handled: true }; }
        catch { /* Keep capturing notes even if timer storage is unavailable. */ }
      }
      if (standalone && raw && process.env.PANTHEON_PROFILE_FILE) {
        const current = () => this.identity() === owner;
        const text = taskCommand(raw, source, owner, current, 'draft');
        if (text !== undefined) {
          this.remember(key);
          return text && current() ? { handled: true, text } : { handled: true };
        }
      }
    } else {
      const request = trusted && voiceCommand(source, owner, this.lastAnswer);
      if (request) {
        this.remember(key, request.selection);
        const text = request.selection ? formatUnavailable : request.text;
        return text ? { handled: true, text } : { handled: true };
      }
      const current = () => this.identity() === owner && !this.notes?.collecting();
      if (trusted && seconds !== undefined) {
        this.remember(key);
        let text: string | undefined;
        try { text = await scheduleTimer(source, owner, seconds, this.now, current); }
        catch { text = 'Не удалось подтвердить таймер. Проверь напоминания.'; }
        return text && current() ? { handled: true, text } : { handled: true };
      }
      const controls = installedControls(this.account + ':' + owner);
      if (controls) {
        if (!trusted || !raw) return;
        const task = standalone ? taskCommand(raw, source, owner, current, 'execute') : undefined;
        const text = task ??
          await controls.command(raw, event.messageId, current, source.send, this.read, source.effective, source.sharedStatus);
        if (text === undefined) return;
        this.remember(key);
        return text && current() ? { handled: true, text } : { handled: true };
      }
    }
    const quota = forNotes ? undefined : parseLimits(event.content);
    if (!quota && !forNotes) return;
    this.remember(key);
    const text = quota
      ? await answerLimits(quota, this.read)
      : await this.notes?.capture(command, event.content, event.body,
        () => this.identity() === owner, this.sendNotePart?.bind(undefined, this.account, owner));
    if (!text) return { handled: true };
    return owner === this.identity() ? { handled: true, text } : { handled: true };
  }
}

export default {
  id: 'pantheon-dialogue',
  name: 'Pantheon dialogue',
  register(api: OpenClawPluginApi) {
    const account = api.pluginConfig?.account;
    if (typeof account !== 'string' || !/^[a-zA-Z0-9_-]{1,64}$/.test(account)) return;
    const plugin = new Dialogue(account, ownerChat, limits, request => api.runtime.subagent.forkSession(request),
      Date.now, api.config.plugins?.entries?.['pantheon-portfolio'],
      reply => api.runtime.tts.textToSpeech({
        text: reply.text, cfg: api.config, channel: 'telegram', disableFallback: true,
        accountId: reply.account, agentId: reply.session.split(':')[1],
      }), async (accountId, to, text, current) => {
        const adapter = await api.runtime.channel.outbound.loadAdapter('telegram');
        const assertCurrent = () => {
          if (!current()) throw Error('Note collection revoked');
        };
        assertCurrent();
        // The default adapter interprets Markdown. Escape HTML to keep the list literal.
        const result = await adapter?.sendText?.({
          cfg: api.config, accountId, to, assertDirectAdapterHandoff: assertCurrent,
          formatting: { parseMode: 'HTML' },
          text: escapeNotePart(text),
        });
        if (result?.channel !== 'telegram' || result.outcome !== undefined ||
            ('ok' in result && result.ok === false) || ('suppressed' in result && result.suppressed) ||
            typeof result.messageId !== 'string' || !/^[1-9]\d*$/.test(result.messageId) ||
            (result.target && (result.target.kind !== 'chat' || result.target.id !== to)))
          throw Error('Unconfirmed Telegram submission');
      });
    Object.assign(globalThis, { [replyFormat]: plugin.format.bind(plugin) });
    if(process.env.PANTHEON_PROFILE_FILE) Object.assign(globalThis,{[callback]:plugin.click.bind(plugin)});
    api.on('before_dispatch', (event, ctx) => plugin.dispatch(event, ctx), { priority: 9000 });
  },
} satisfies OpenClawPluginDefinition;
