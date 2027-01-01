import { closeSync, constants, fstatSync, lstatSync, openSync, readFileSync } from 'node:fs';
import { dirname, isAbsolute, join } from 'node:path';

const household = ['zeus', 'main', 'seneca'];
const unavailable = () => { throw new Error('Профиль модели недоступен. Проверь «Модели» или «Подписки».'); };

function readPrivate(file) {
  if (!file || !isAbsolute(file)) return unavailable();
  let fd;
  try {
    fd = openSync(file, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
    const info = fstatSync(fd);
    if (!info.isFile() || info.uid !== process.getuid() || info.nlink !== 1 || info.mode & 0o077 || info.size > 65536) return unavailable();
    return JSON.parse(readFileSync(fd, 'utf8'));
  } catch { return unavailable(); }
  finally { if (fd !== undefined) closeSync(fd); }
}

function validateState(state) {
  if (state?.version !== 1 || !Number.isSafeInteger(state.revision) || state.revision < 1 || state.blocked || state.switching) return unavailable();
}

function validateProfile(p, registry) {
  if (!p?.connectionId || !p.generation || !p.provider || !p.model || !/^pantheon-[a-z0-9.-]{1,90}$/.test(p.route) ||
      !['low', 'medium', 'high'].includes(p.effort)) return unavailable();
  if (!registry) return;
  const provider = registry[p.provider];
  const rows = provider?.models?.filter(m => m.id === p.route);
  if (provider?.api !== 'openai-responses' || rows?.length !== 1 || !rows[0].reasoning ||
      !rows[0].input?.includes('image') || !rows[0].input.includes('text')) return unavailable();
}

export function resolveProfile(state, agentId, registry) {
  if (!household.includes(agentId)) return;
  validateState(state);
  for (const id of household) validateProfile(state.profiles?.[id], registry);
  return { ...state.profiles[agentId], agentId, revision: state.revision };
}

function verifyInventory(state, rows, p) {
  if (!Array.isArray(rows) || state.tracking?.[p.connectionId] === 'stopped') return unavailable();
  const matches = rows.filter(row => row.id === p.connectionId);
  const aliases = rows.flatMap(row => row.models.filter(model => model.route === p.route));
  const m = aliases[0];
  if (matches.length !== 1 || matches[0].generation !== p.generation || aliases.length !== 1 ||
      !matches[0].models.includes(m) || m.provider !== p.provider || m.model !== p.model ||
      m.tools !== true || m.images !== true || !Array.isArray(m.efforts) || !m.efforts.includes(p.effort)) return unavailable();
  return p;
}

function sharedRoutes(state, registry) {
  validateState(state);
  const s = state.shared;
  if (!['common','individual'].includes(s?.mode) || typeof s.paused !== 'boolean' ||
      typeof s.calendarEnabled !== 'boolean' || !Array.isArray(s.reserves)) return unavailable();
  const routes = [s.primary, ...s.reserves];
  for (const p of routes) {
    validateProfile(p, registry);
    if (state.tracking?.[p.connectionId] === 'stopped') return unavailable();
  }
  if (new Set(routes.map(p=>p.route)).size !== routes.length) return unavailable();
  return routes;
}

const health = Object.create(null);
const cooldown = {quota:300000, temporary:30000};

export function selectSharedProfile(state, registry, health, now) {
  const routes = sharedRoutes(state, registry);
  if (state.shared.paused) return unavailable();
  for (const p of routes) {
    const failure = health[p.route];
    if (failure?.generation === p.generation && failure.until > now) {
      if (!Object.hasOwn(cooldown, failure.reason)) return unavailable();
      continue;
    }
    return {...p, agentId:'hestia', revision:state.revision};
  }
  return unavailable();
}

function observeResponse(profile, resolved, status) {
  // The runner classifies arbitrary local error messages. Only the Responses
  // transport sees an HTTP result for this verified request. A proxy 503 may
  // mean missing authorization, so it is intentionally not a fallback signal.
  if (resolved?.id !== profile.route || resolved.provider !== profile.provider || resolved.api !== 'openai-responses') return;
  const reason = status === 429 ? 'quota' : [502,504].includes(status) ? 'temporary' : null;
  if (!reason) return;
  try {
    const active = profileFor('hestia');
    if (Object.keys(active).some(k=>active[k] !== profile[k])) return;
    health[profile.route] = {reason, generation:profile.generation, until:Date.now()+cooldown[reason]};
  } catch { /* An invalid or revoked profile cannot authorize a switch. */ }
}

function readSnapshot(file) {
  const state = readPrivate(file);
  const rows = readPrivate(join(dirname(file), 'connections.json'));
  return {state, rows};
}

function activeSharedProfile(state, rows, registry) {
  // Revocation or invalid inventory is not a reason to try another credential.
  for (const p of sharedRoutes(state, registry)) verifyInventory(state, rows, p);
  return selectSharedProfile(state, registry, health, Date.now());
}

export function profileFor(agentId, cfg) {
  const file = process.env.PANTHEON_PROFILE_FILE;
  if (agentId !== 'hestia' && (file === undefined || !household.includes(agentId))) return;
  const {state, rows} = readSnapshot(file);
  const registry = cfg?.models?.providers;
  if (agentId !== 'hestia') return verifyInventory(state, rows, resolveProfile(state, agentId, registry));
  if (cfg && !registry) return unavailable();
  return activeSharedProfile(state, rows, registry);
}

function quotaIdentifier(id) {
  return typeof id === 'string' && /^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,80}$/.test(id) && !Object.hasOwn(Object.prototype, id);
}

// Mirror pantheon-dialogue's safeName and safeSlashes without loading the plugin.
function safeQuotaName(value) {
  if (typeof value !== 'string' || !/^[\p{L}\d ._()+/-]{1,72}$/u.test(value) || !/[\p{L}\d]/u.test(value)) return null;
  if (value.includes('/')) {
    if (/(?<![\p{L}\d])\/|\/(?![\p{L}\d])/u.test(value)) return null;
    if (value.split(' ').some(word => word.includes('.') && !/^\d+\.\d+$/.test(word))) return null;
  }
  return value.trim();
}

function ambiguousQuotaSource(state, rows, row) {
  // Zeus checks display names and helper labels independently, before filtering by tracking.
  const normalize = value => value?.trim().replace(/ +/g, ' ').toLowerCase();
  const display = normalize(row.name);
  const label = normalize(row.quotaName ?? row.name);
  const conflicts = (name, quotaName) => normalize(name) === display || normalize(quotaName ?? name) === label;
  if (rows.some(r => r !== row && conflicts(r.name, r.quotaName))) return true;

  // A cached reading may still refer to a missing connection. Live rows supersede saved labels.
  const present = new Set(rows.map(r => r.id));
  const saved = new Set([...Object.keys(state.labels ?? {}), ...Object.keys(state.quotaLabels ?? {})]);
  for (const id of saved) {
    if (!present.has(id) && conflicts(state.labels?.[id], state.quotaLabels?.[id])) return true;
  }
  return false;
}

export function sharedQuotaSource(cfg) {
  try {
    const registry = cfg?.models?.providers;
    if (!registry) return null;
    const file = process.env.PANTHEON_PROFILE_FILE;
    const {state, rows} = readSnapshot(file);
    if (state.removing || lstatSync(file+'.lock', {throwIfNoEntry:false})) return null;
    const {connectionId, generation, route, revision} = activeSharedProfile(state, rows, registry);
    const row = rows.find(r=>r.id === connectionId);
    if (!quotaIdentifier(connectionId) || !quotaIdentifier(generation) || !safeQuotaName(row.name)) return null;
    // Mirror the private controls' first-use defaults without publishing a snapshot.
    const tracked = state.tracking == null ? ['GPT Team','GPT Personal','Kimi Pro'].includes(row.name)
      : !Array.isArray(state.tracking) && state.tracking[connectionId] === 'tracked';
    if (!tracked) return null;
    const key = safeQuotaName(row.quotaName ?? row.name);
    if (!key || /^(?:Сбросы|Осталось лимитов|Лимиты|Недоступно)$/iu.test(key) ||
        ambiguousQuotaSource(state, rows, row)) return null;
    return {key, connectionId, generation, route, revision};
  } catch { return null; }
}

export function sharedStatus(cfg) {
  try { return profileFor('hestia', cfg).route; } catch { return null; }
}

// Validate the full candidate with the same registry checks as pinRun. Only
// this dry run may inspect a fenced revision as if it were already published.
export function acceptsProfiles(state, cfg) {
  if (!cfg.models?.providers) return false;
  try {
    const candidate = {...state, switching:false};
    resolveProfile(candidate, 'zeus', cfg.models.providers);
    if (candidate.shared) sharedRoutes(candidate, cfg.models.providers);
    return true;
  } catch { return false; }
}

// Channel admission also resolves agent config. Leave it usable for owner
// recovery; pinRun and verifyAttempt still require a valid live snapshot.
export function admissionProfile(agentId, cfg) {
  try { return profileFor(agentId, cfg); }
  catch { return {provider:'pantheon',route:'unavailable',effort:'high'}; }
}

export function pinRun(params, cfg) {
  const agentId = params.sessionKey?.match(/^agent:([^:]+):/)?.[1] ?? params.agentId;
  if (params.agentId === 'hestia' && agentId !== 'hestia') return unavailable();
  const profile = profileFor(agentId, cfg);
  if (!profile) return params;
  if (params.agentId && params.agentId !== agentId) return unavailable();
  return { ...params, provider: profile.provider, model: profile.route, fallbacksOverride: [],
    requestedRouteResolution: undefined, thinkLevel: profile.effort, thinkLevelOverride: profile.effort,
    thinkingExplicit: true, pantheonProfile: profile };
}

export function verifyAttempt(profile, model, body) {
  const active = profileFor(profile.agentId);
  if (!active || Object.keys(active).some(k => active[k] !== profile[k]) || model.provider !== profile.provider ||
      model.id !== profile.route || model.api !== 'openai-responses' || !model.reasoning || !model.input?.includes('image') ||
      body.model !== profile.route || body.reasoning?.effort !== profile.effort) return unavailable();
}

export function profileOptions(attempt, agentId, model, options) {
  const profile = attempt.pantheonProfile ?? profileFor(agentId, attempt.config);
  const handoff = attempt.pantheonPhotoHandoff;
  if (!profile && !handoff) return options;
  if (profile && (profile.agentId !== agentId || model.id !== profile.route || model.provider !== profile.provider)) return unavailable();
  let verified = false;
  const response = profile?.agentId === 'hestia' ? {onResponse: (http, resolved) => {
    if (verified) observeResponse(profile, resolved, http?.status);
    return options.onResponse?.(http, resolved);
  }} : {};
  return { ...options, ...response, ...(profile && { reasoning: profile.effort }), onPayload: async (payload, resolved) => {
    verified = false;
    const body = await options.onPayload?.(payload, resolved) ?? payload;
    if (profile) verifyAttempt(profile, model, body);
    if (Array.isArray(body.input)) {
      // OpenClaw may append another user-role runtime context. Match the
      // complete ordered set from this attempt, never role or prompt text alone.
      const expected = handoff?.photoUnavailable ? [] : (attempt.pantheonImages ?? []).map(
        image=>`data:${image.mimeType};base64,${image.data}`);
      const current = expected.length ? body.input.findLastIndex(item=>{
        if (item.role !== 'user' || !Array.isArray(item.content)) return false;
        const images = item.content.filter(part=>part.type === 'input_image');
        return images.length === expected.length && images.every((part,i)=>part.image_url === expected[i]);
      }) : -1;
      if (expected.length && current === -1) return unavailable();
      const withoutImages = parts => parts.filter(part=>part.type !== 'input_image');
      body.input = body.input.map((item,index)=> {
        if (item.type === 'function_call_output' && Array.isArray(item.output))
          return {...item, output:withoutImages(item.output)};
        if (!Array.isArray(item.content) || (index === current && !handoff?.photoUnavailable)) return item;
        return {...item, content:withoutImages(item.content)};
      });
    }
    if (handoff?.readOnly) {
      body.tools = [];
      delete body.tool_choice;
    }
    if (agentId === 'hestia') {
      const bind = globalThis[Symbol.for('pantheon.hestia.payload')];
      const {runId, sessionKey} = attempt;
      if (!runId || !sessionKey || typeof bind !== 'function' ||
          await bind({agentId,runId,sessionKey},body)!==true) return unavailable();
      verifyAttempt(profile, model, body);
    }
    verified = true;
    return body;
  } };
}
