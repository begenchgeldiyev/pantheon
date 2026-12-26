export type Scope = {account:string; forum:string};
export type Origin = Scope & {topic:string; actor:string; message:string; update:string; epoch:number};
export type JobRef = {scope:Scope; job:string; revision:number; occurrence:number; epoch:number};
export type Access = Scope & {pair:readonly [string,string]; bot:string; verified:boolean; epoch:number;
  membershipPaused:boolean; ownerPaused:boolean; calendarEnabled:boolean};
export type TrustedUpdate = {account:string; update:Record<string,unknown>};
export type TrustedTurn = {origin:Origin; sessionKey:string};
type Json = string | number | boolean | null | Json[] | {[key:string]:Json};
export type Data = Record<string,Json>;
export type Command = {v:1; source:Origin | JobRef; op:string; item:string; revision:number; args:Data};
export type Result = {status:'ok'|'clarify'; data:Data} |
  {status:'denied'|'conflict'|'pending'|'unknown'|'failed'; data:Record<string,never>};

function requireValid(condition:unknown): asserts condition {
  if (!condition) throw new Error('Invalid Hestia envelope');
}

function object(value:unknown): asserts value is Record<string,unknown> {
  requireValid(value !== null && typeof value === 'object' && Object.getPrototypeOf(value) === Object.prototype);
}

function fields(value:unknown, names:string): asserts value is Record<string,unknown> {
  object(value);
  const keys = names.split(' ');
  requireValid(Object.keys(value).length === keys.length && keys.every(k => Object.hasOwn(value,k)));
}

function integer(value:unknown) {
  requireValid(typeof value === 'number' && Number.isSafeInteger(value) && value >= 0);
}

function token(value:unknown) {
  requireValid(typeof value === 'string' && /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$/.test(value));
}

function id(value:unknown, forum=false) {
  const format = forum ? /^-[1-9][0-9]{0,15}$/ : /^[1-9][0-9]{0,15}$/;
  requireValid(typeof value === 'string' && format.test(value) && Number.isSafeInteger(Number(value)));
}

function json(value:unknown, depth=0) {
  requireValid(depth <= 16);
  if (value === null || typeof value === 'string' || typeof value === 'boolean') return;
  if (typeof value === 'number') return requireValid(Number.isSafeInteger(value));
  if (!Array.isArray(value)) object(value);
  for (const child of Object.values(value)) json(child, depth + 1);
}

export function command(value:unknown):Command {
  fields(value,'v source op item revision args');
  requireValid(value.v === 1);
  token(value.op);
  token(value.item);
  integer(value.revision);
  const source = value.source;
  object(source);
  integer(source.epoch);
  if (Object.hasOwn(source,'scope')) {
    fields(source,'scope job revision occurrence epoch');
    fields(source.scope,'account forum');
    token(source.scope.account);
    id(source.scope.forum,true);
    token(source.job);
    integer(source.revision);
    integer(source.occurrence);
  } else {
    fields(source,'account forum topic actor message update epoch');
    token(source.account);
    id(source.forum,true);
    id(source.actor);
    id(source.message);
    id(source.update);
    if (source.topic !== 'general') {
      id(source.topic);
      requireValid(source.topic !== '1');
    }
  }
  object(value.args);
  json(value.args);
  return value as Command;
}

export function result(value:unknown):Result {
  fields(value,'status data');
  object(value.data);
  if (value.status !== 'ok' && value.status !== 'clarify') {
    requireValid(typeof value.status === 'string' && ['denied','conflict','pending','unknown','failed'].includes(value.status));
    requireValid(Object.keys(value.data).length === 0);
  }
  json(value.data);
  return value as Result;
}
