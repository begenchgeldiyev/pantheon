import {h as onAgentEventForRun} from './agent-events-bUz_oB5b.mjs';
import {s as definitive,u as terminalFacts,i as classify} from './agent-run-terminal-outcome-DAG2egzw.mjs';

// A transient status is never an answer receipt. Serialize writes so that a
// slow Telegram request cannot undo a later clear or a deliberate reaction.
export function processingReaction(write) {
  let tail = Promise.resolve(), last, closed = false;
  function show(emoji) {
    if (!closed && last !== emoji) {
      last = emoji;
      tail = tail.then(() => write(emoji)).catch(() => {});
    }
    return tail;
  }
  return {
    setQueued: () => show('👀'),
    setThinking: () => show('🤔'),
    setTool: () => show('⚡'),
    setCompacting: () => show('⚡'),
    cancelPending() {},
    idle: () => tail,
    finish(outcome) {
      if (outcome !== 'preserve') show(outcome === 'failed' ? '😢' : outcome === 'silent' ? '👀' : '');
      closed = true;
      return tail;
    },
  };
}

// Only the gateway can bind a run to an admitted update. Never reconstruct
// the target from an agent's arguments, session history or the current chat.
const runs = new Map();

export function ownerReaction(cfg, route, msg, api, current) {
  const chat = msg.chat?.id, id = msg.message_id;
  const allowed = config => config?.commands?.ownerAllowFrom?.includes(`telegram:${chat}`);
  if (!['zeus','main','seneca'].includes(route.agentId) || msg.chat?.type !== 'private' ||
      !Number.isSafeInteger(chat) || chat <= 0 || !Number.isSafeInteger(id) || id <= 0 ||
      msg.from?.id !== chat || msg.from.is_bot !== false || !allowed(cfg) ||
      !(msg.text || msg.caption || msg.photo || msg.document || msg.voice || msg.audio || msg.video || msg.sticker)) return;
  const status = processingReaction(emoji => {
    if (allowed(current())) return api.setMessageReaction(chat, id, emoji ? [{type:'emoji', emoji}] : [],
      {}, AbortSignal.timeout(3000));
  });
  const active = new Set(), children = new Map();
  let ended = false, closed = false, failed = false;
  const timer = setTimeout(() => close('cancelled'), 600000);
  timer.unref();
  function close(outcome) {
    if (closed) return status.idle();
    closed = true;
    clearTimeout(timer);
    for (const unsubscribe of children.values()) unsubscribe();
    for (const key of active) runs.delete(key);
    return status.finish(outcome);
  }
  function bind(key) {
    if (closed || !key || runs.has(key)) return;
    active.add(key);
    runs.set(key, {agent:route.agentId, follow});
  }
  // Subscribe before dispatch. Multiple inputs can join one busy run; each
  // retains its original message and its own unsubscribe handle.
  function follow(key, agent) {
    if (closed || !key || runs.has(key)) return;
    active.add(key);
    runs.set(key,{watch,complete});
    void status.setTool();
    watch(key);
    function watch(runId) {
      children.get(key)?.();
      children.set(key,onAgentEventForRun(runId,event=>{
        if (event.sessionKey && event.sessionKey!==`agent:${agent}:main`) return;
        const {stream,data}=event;
        if (stream==='tool') return void status.setTool();
        if (stream!=='lifecycle') return;
        if (data.phase==='start') return void status.setThinking();
        const terminal={phase:data.phase,data};
        if (definitive(terminal)) void complete(key,classify(terminalFacts(terminal))==='failure'?'failed':'done');
      }));
    }
  }
  function complete(key, outcome) {
    children.get(key)?.();
    if (!children.delete(key)) return;
    active.delete(key);
    runs.delete(key);
    failed ||= outcome === 'failed';
    if (ended && !children.size) return close(failed ? 'failed' : 'done');
  }
  return {...status, bind, finish(outcome) {
    ended = true;
    if (outcome === 'silent' && children.size) return status.idle();
    return close(failed ? 'failed' : outcome === 'silent' ? 'done' : outcome);
  }};
}

export function specialistStarted(source, target, key) {
  const parent = runs.get(source);
  if (parent?.agent !== 'zeus' || !['main','seneca'].includes(target)) return;
  parent.follow(key, target);
}

export function specialistAccepted(key, start) {
  const entry = runs.get(key);
  if (!entry?.watch) return;
  if (!start.ok) return entry.complete(key,'cancelled');
  const actual = start.steeredRunId || start.runId;
  if (actual && actual !== key) entry.watch(actual);
}
