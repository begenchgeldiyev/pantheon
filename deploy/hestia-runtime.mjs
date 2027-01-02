// Loaded only in the staged gateway. Native policy checks still apply.
import {a as snapshot} from './runtime-snapshot-CHOx-IX-.mjs';
import {p as resolveWorkspace} from './agent-scope-config-CnbR1gon.mjs';
import {lstatSync,realpathSync} from 'node:fs';
import {dirname,isAbsolute,resolve,sep} from 'node:path';

const sharedKey = key => /^agent:hestia:/i.test(String(key ?? '').trim());
const sharedId = id => String(id ?? '').trim().toLowerCase() === 'hestia';

export function crossesSharedSession(request, agent, row) {
  const from = sharedId(agent) || sharedKey(request.requesterSessionKey);
  const to = sharedId(row.agentId) || sharedKey(row.key);
  if (!from && !to) return false;
  return !(from && to && sharedId(agent) && sharedKey(row.key) && row.key === request.requesterSessionKey &&
    (!row.agentId || sharedId(row.agentId)));
}

function ownFile(workspace, args, create=false) {
  if (!isAbsolute(workspace) || typeof args?.path !== 'string' || !args.path || 'file_path' in args ||
      /^[~@]|[\0\\]|^\s|\s$/.test(args.path) || args.path.split('/').includes('..')) return false;
  try {
    const root = realpathSync(workspace);
    const file = resolve(root,args.path);
    if (root !== workspace || !file.startsWith(root+sep)) return false;
    // A write may create parents, but must never follow a dangling link.
    for(let path=file;path!==root;path=dirname(path)) {
      const stat=lstatSync(path,{throwIfNoEntry:false});
      if(!stat){if(!create)return false;continue;}
      if(path===file ? !stat.isFile() || stat.nlink!==1 : !stat.isDirectory())return false;
    }
    return true;
  } catch { return false; }
}

function ownMemory(cfg,agent,name,args) {
  // The pinned memory tool binds the index to the session agent. A custom
  // corpus, external index or extra roots need separate isolation evidence.
  if(!args || cfg.memory?.backend && cfg.memory.backend!=='builtin' ||
     args.corpus!==undefined && args.corpus!=='memory')return false;
  for(const entry of [cfg,cfg.agents.defaults,cfg.agents.entries[agent]]){
    const search=entry?.memory?.search;
    if(search?.extraPaths?.length || search?.store?.path)return false;
  }
  if(name==='memory_get')return Object.keys(args).every(k=>['path','from','lines','corpus'].includes(k)) &&
    ownFile(resolveWorkspace(cfg,agent),args);
  return typeof args.query==='string' && Object.keys(args).every(k=>['query','maxResults','minScore','corpus'].includes(k));
}

function reminder(agent, args) {
  if (!/^(main|seneca|u_[1-9]\d*)$/.test(agent) || typeof args?.command !== 'string' ||
      Object.keys(args).some(k => k !== 'command')) return false;
  const base = '/home/openclaw/bin/';
  const prefix = agent === 'main' && args.command.startsWith(base+'remind') ? base : `${base}agents/${agent}/`;
  return args.command.startsWith(prefix) && /^remind(?:-in|-cron|-list|-rm)?(?: [^;&|<>`$()\r\n\\]*)?$/.test(args.command.slice(prefix.length));
}

function privateMessage(cfg,args) {
  if (args?.channel !== 'telegram' || typeof args.target !== 'string') return false;
  const target = args.target.replace(/^telegram:/,'');
  if (!/^-?[1-9]\d*$/.test(target) || !cfg.bindings?.some(b => !sharedId(b.agentId) &&
      b.match?.channel === 'telegram' && String(b.match.peer?.id) === target)) return false;
  const fields = ['action','channel','target'];
  if (args.action === 'poll') {
    fields.push('pollQuestion','pollOption','pollDurationHours','pollDurationSeconds','pollMulti','pollAnonymous');
  } else if (args.action === 'send') {
    if (args.location) fields.push('location');
    else if (typeof args.message === 'string' && !/media\s*:/i.test(args.message)) fields.push('message');
    else return false;
  } else return false;
  return Object.keys(args).every(k => fields.includes(k));
}

function calendarTool(agent,name) {
  return agent === 'main' && /^google-calendar__[a-zA-Z0-9_-]+$/.test(name);
}

function privateTool(cfg,agent,name,args) {
  switch (name) {
    case 'dispatch_action': {
      if (typeof args?.id !== 'string' || !args.args || Object.keys(args).some(k => !['id','args'].includes(k))) return false;
      const calendarPrefix = 'mcp:google-calendar:';
      if (args.id.startsWith(calendarPrefix)) return calendarTool(agent,args.id.slice(calendarPrefix.length));
      const inner = args.id.replace(/^openclaw:core:/,'');
      return inner !== 'dispatch_action' && privateTool(cfg,agent,inner,args.args);
    }
    case 'read': case 'edit': case 'write': return ownFile(resolveWorkspace(cfg,agent),args,name==='write');
    case 'memory_search': case 'memory_get': return ownMemory(cfg,agent,name,args);
    case 'exec': return reminder(agent,args);
    case 'sessions_send': return /^agent:(zeus|main|seneca):main$/.test(args?.sessionKey) &&
      Object.keys(args).every(k => ['sessionKey','message','timeoutSeconds'].includes(k));
    case 'message': return privateMessage(cfg,args);
    case 'request_issue': return ['zeus','main','seneca'].includes(agent) && !!args && Object.keys(args).length===0;
    case 'image_reply': return typeof args?.subject==='string' && Object.keys(args).every(k=>['subject','count','generate'].includes(k));
    case 'web_fetch': return typeof args?.url === 'string' && /^https?:\/\//i.test(args.url);
    case 'web_search': return true;
    case 'calendar_receipt': case 'photo_calendar_receipt': return agent === 'main';
    default: return calendarTool(agent,name);
  }
}

export function assertSharedTool(ctx, caller, name, plugin, args) {
  const live = snapshot();
  const cfg = live?.agents?.entries?.hestia ? live : ctx?.config;
  const agent = ctx?.agentId ?? caller?.agentId;
  const session = ctx?.sessionKey ?? caller?.sessionKey;
  const shared = [ctx,caller].some(c => sharedId(c?.agentId) || sharedKey(c?.sessionKey));
  if (!shared && !cfg?.agents?.entries?.hestia) return;
  const consistent = !caller || ((!caller.agentId || caller.agentId === agent) &&
    (!caller.sessionKey || caller.sessionKey === session));
  if (consistent && cfg?.agents?.entries?.hestia && agent && session?.startsWith(`agent:${agent}:`)) {
    if (shared) {
      const topic = session.split(':').at(-1);
      if (agent === 'hestia' && plugin === 'pantheon-hestia' && name === 'hestia' &&
          /^[1-9]\d*$/.test(topic) && Number.isSafeInteger(Number(topic)) &&
          cfg.bindings?.some(b => b.agentId === agent && b.match?.channel === 'telegram' &&
            b.match.peer?.kind === 'group' && session === `agent:hestia:telegram:group:${b.match.peer.id}:topic:${topic}`)) return;
    } else if (privateTool(cfg,agent,name,args)) return;
  }
  throw new Error('Shared agent boundary');
}
