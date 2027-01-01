import { randomBytes } from 'node:crypto';
import { closeSync, constants, fstatSync, fsyncSync, lstatSync, openSync, readFileSync, renameSync, unlinkSync, writeFileSync } from 'node:fs';
import { dirname, isAbsolute, join } from 'node:path';
import { execFile } from 'node:child_process';
import { homedir } from 'node:os';
import { isDeepStrictEqual, promisify } from 'node:util';
import { answerLimits, parseLimits, quotaLabel, type LimitsQuery } from './limits.ts';

const agents = { zeus:'Зевс', main:'Гермес', seneca:'Сенека' };
type Agent = keyof typeof agents;
const all = Object.keys(agents) as Agent[];
type Profile = { connectionId:string; generation:string; provider:string; route:string; model:string; effort:string };
type Model = Pick<Profile,'provider'|'route'|'model'> & { efforts:string[]; tools:boolean; images:boolean };
type Connection = { id:string; generation:string; name:string; models:Model[]; quotaName?:string };
type Button = { text:string; callback_data:string };
export type Prompt = (text:string,buttons:Button[])=>Promise<string>;
type TelegramMessage = { chat?:{type:string;id:number}; from?:{id:number;is_bot?:boolean}; message_id:number;
  text?:string; voice?:unknown; [k:string]:unknown };
type RegistryCheck = (state:State)=>boolean;
export type Origin = { message:TelegramMessage; transcript?:string; send:Prompt; account:string; session:string; effective:RegistryCheck; sharedStatus?:()=>string|null };

export function originalCommand(m:TelegramMessage,owner:string,transcript?:string) {
  if(m.chat?.type!=='private'||String(m.chat.id)!==owner||String(m.from?.id)!==owner||m.from?.is_bot||
    !Number.isSafeInteger(m.message_id)||['forward_origin','forward_date','sender_chat','via_bot','edit_date','quote',
      'reply_to_message','external_reply','photo','document','audio','video','media_group_id','caption','business_connection_id',
      'message_thread_id','is_automatic_forward'].some(key=>m[key]!==undefined))return;
  if(m.voice)return !m.text && transcript?.trim()?transcript:undefined;
  return m.text;
}
type Decision = { id:string; generation:string; prompt:string; expires:number; scope:string };
type State = { version:1; revision:number; profiles:Record<Agent,Profile>; blocked?:boolean; switching?:boolean;
  shared?:{mode:'common'|'individual';primary:Profile;reserves:Profile[];paused:boolean;calendarEnabled:boolean};
  labels?:Record<string,string>;
  quotaLabels?:Record<string,string>;
  removing?:Pick<Profile,'connectionId'|'generation'>;
  tracking:Record<string,'tracked'|'hidden'|'stopped'|'ignored'>; pending:Record<string,Decision>; seen:string[] };
type Adapter = (op:'verify'|'remove', subject:Partial<Profile>)=>Promise<boolean>;
const token = () => randomBytes(16).toString('hex');
const initial = ['GPT Team','GPT Personal','Kimi Pro'];
const documentedConnections = [...initial,'Kimi','OpenCode Go'];
const modelAliases = new Map([['astra 6.3','gpt-6.3-astra']]);
const unknown = 'Уточни подключение, модель и уровень усилий. Проверь «Подписки» и «Модели».';
const failed = 'Переключить не удалось. Сохранены предыдущие настройки.';
const unavailable = 'Управление временно недоступно. Проверь «Модели» и «Подписки» перед повтором.';
const stale = 'Кнопка устарела. Авторизация не удалена этой командой.';
const sharedProfiles = (s:State) => s.shared?[s.shared.primary,...s.shared.reserves]:[];
function usage(s:State,id:string) {
  const names=all.filter(k=>s.profiles[k].connectionId===id).map(k=>agents[k]);
  if(sharedProfiles(s).some(p=>p.connectionId===id))names.push('Гестия');
  return names;
}
const equal = (a:string,b:string) => a.toLowerCase()===b.toLowerCase();
const identifier = (s:string) => /^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,80}$/.test(s) && !Object.hasOwn(Object.prototype,s);
const connectionName = /^[\p{L}\d ._+-]{1,48}$/u;

export function readPrivate(file:string) {
  const fd=openSync(file,constants.O_RDONLY|constants.O_NOFOLLOW|constants.O_NONBLOCK);
  try {
    const stat=fstatSync(fd);
    if (!stat.isFile() || stat.nlink!==1 || stat.mode&0o077 || stat.uid!==process.getuid?.() || stat.size>65536) throw Error();
    return JSON.parse(readFileSync(fd,'utf8'));
  } finally { closeSync(fd); }
}

export function publish(file:string,s:object) {
  const data=JSON.stringify(s);
  if(Buffer.byteLength(data)>65536) throw Error();
  const tmp=file+'.'+token();
  const fd=openSync(tmp,'wx',0o600);
  try { writeFileSync(fd,data); fsyncSync(fd); } finally { closeSync(fd); }
  renameSync(tmp,file);
  const dir=openSync(dirname(file),'r');
  try { fsyncSync(dir); } finally { closeSync(dir); }
}

function validate(rows:Connection[]) {
  const ids=new Set(), aliases=new Set();
  for (const row of rows) {
    if (!identifier(row.id) || !identifier(row.generation) || ids.has(row.id) || !connectionName.test(row.name)) throw Error();
    ids.add(row.id);
    for (const m of row.models) {
      if (!identifier(m.provider) || !identifier(m.model) || !/^pantheon-[a-z0-9.-]{1,90}$/.test(m.route) || aliases.has(m.route)) throw Error();
      aliases.add(m.route);
    }
  }
  return rows;
}

function missingTracked(s:State,rows:Connection[]) {
  const present=new Set(rows.map(r=>r.id));
  return Object.keys(s.tracking).filter(id=>s.tracking[id]==='tracked' && !present.has(id));
}

function rememberQuotaLabel(s:State,row:Connection) {
  // The display name already covers default labels and older profile files.
  const label=quotaLabel(row);
  if(s.tracking[row.id]==='tracked' && label && label!==row.name) (s.quotaLabels??={})[row.id]=label;
  else delete s.quotaLabels?.[row.id];
}

function connectionNotices(s:State,rows:Connection[]) {
  const lines=missingTracked(s,rows).map(id=>`${s.labels?.[id]??'Подписка'} · подключение недоступно`);
  for(const r of rows) if(!s.tracking[r.id]) lines.push(`Новое подключение: «Отслеживай ${r.name}» или «Игнорируй ${r.name}».`);
  return lines;
}

function report(s:State,rows:Connection[],query:LimitsQuery,read:()=>Promise<string>,scope?:Set<string>) {
  // Keep hidden rows for ambiguity checks, without passing connection details.
  const inventory=rows.map(({id,name,quotaName})=>({
    name,quotaName,active:query.kind==='all' && usage(s,id).length>0,
    tracked:s.tracking[id]==='tracked' && (!scope || scope.has(id)),
  }));
  for(const id of missingTracked(s,rows)) {
    const name=s.labels?.[id];
    if(typeof name==='string')inventory.push({name,quotaName:s.quotaLabels?.[id],active:false,tracked:false});
  }
  const frame=scope ? {heading:'Гестия · лимиты подключений целиком'}
    : query.kind==='all' ? {notices:connectionNotices(s,rows)} : {};
  return answerLimits(query,read,inventory,frame);
}

const normalize = (text:string) => text.trim().replace(/[.!?]+$/,'').replace(/\s+/g,' ');

function standaloneName(arg:string,inventory:()=>Connection[]) {
  const target=arg.replace(/^на /i,'');
  const quoted=target.match(/^«(.+)»$|^"(.+)"$/);
  const name=quoted?.[1]??quoted?.[2]??target;
  if(quoted)return connectionName.test(name) && /[\p{L}\d]/u.test(name);
  if(!/^.{1,48}$/u.test(name))return false;
  const words=name.split(' ');
  const plausible=words.every(word=>/^[\p{L}\p{Nd}][\p{L}\p{M}\p{Nd}]*(?:[._+-][\p{L}\p{M}\p{Nd}]+)*\+*$/u.test(word));
  if(plausible && words.length===1)return true;
  if(!plausible && !connectionName.test(name))return false;

  // A configured name can start with «на» or with a shorter known name.
  const rows=validate(inventory());
  const models=new Set(rows.flatMap(r=>r.models.map(m=>m.model.toLowerCase())));
  for(const [alias,model] of modelAliases)if(models.has(model))models.add(alias);
  const known=[...documentedConnections,...rows.flatMap(r=>[r.name,r.id]),...models,'high','medium','low']
    .map(label=>normalize(label).toLowerCase());
  const candidates=[arg.toLowerCase(),name.toLowerCase()];
  if(known.some(label=>candidates.includes(label)))return true;
  if(!plausible || known.some(label=>candidates.some(value=>value.startsWith(label+' '))))return false;
  return words.length===2 || /^[\p{Script=Latin}\p{M}\d ._+-]+$/u.test(name);
}

function parse(text:string) {
  const query=parseLimits(text);
  if(query)return {op:'limits',arg:'',query};
  const input=normalize(text);
  const cmd=input.toLowerCase();
  if (/^(подписки|\/subscriptions|покажи подписки)$/.test(cmd)) return {op:'subscriptions',arg:''};
  if (/^(модели|\/models|покажи модели)$/.test(cmd)) return {op:'models',arg:''};
  if (/^(?:покажи )?лимиты гестии$/.test(cmd))return {op:'sharedLimits',arg:''};
  if (/^(пауза гестии|приостанови гестию|возобнови гестию|отключи календарь гестии|включи календарь гестии)$/.test(cmd))return {op:'permission',arg:cmd};
  const bare=input.match(/^(верни|(?:я )?купил|используй) (.+)$/i);
  if(bare) {
    // Lowercasing can change a label's characters and length (İ → i + combining dot).
    const subscription=bare[2].match(/^подписку(?: (.+))?$/i);
    if(subscription) {
      if(/[\r\n\u2028\u2029]/.test(text.trim()))return;
      return {op:'clarify',arg:subscription[1]??'',bare:true};
    }
    const verb=bare[1].toLowerCase();
    const op=verb==='верни'?'track':verb==='используй'?'switch':'buy';
    return {op,arg:bare[2].toLowerCase(),cmd,bare:true};
  }
  for (const [op,re] of [
    ['shared',/^(?:переведи гестию на|пусть гестия работает через) (.+)$/],
    ['reserves',/^резерв гестии: (.+)$/],
    ['catalog',/^(?:какие модели доступны в|модели в) (.+)$/],
    ['ignore',/^игнорируй (.+)$/],
    ['hide',/^(?:скрой|убери) (.+?) из лимитов$/],
    ['track',/^(?:отслеживай|добавь в лимиты) (.+)$/],
    ['stop',/^(?:я больше не пользуюсь|отключи подписку|удали подключение) (.+)$/],
    ['switch',/^(?:переведи всех на|поставь всем|зевс,? поставь себе|пусть (?:сенека|гермес|зевс) работает через|переведи (?:сенеку|гермеса|зевса) на) (.+)$/],
  ] as const) {
    const match=cmd.match(re);
    if(match) return {op,arg:match[1],cmd};
  }
}

function named(rows:Connection[],arg:string,key=(label:string)=>label) {
  return rows.filter(r=>equal(key(r.name),arg) || equal(key(r.id),arg) || (arg==='kimi' && key(r.name)==='Kimi Pro'));
}

function selection(arg:string) {
  const effort=arg.match(/(?:^| )(high|medium|low)$/);
  const target=effort?arg.slice(0,effort.index):arg;
  const choice=modelAliases.get(target)??target;
  return {target,choice,effort:effort?.[1]};
}

function bareTarget(op:string,arg:string,rows:Connection[]) {
  const {target,choice}=op==='switch'?selection(arg):{target:arg,choice:arg};
  const matches=named(rows,choice);
  // Normalization can hide a visible name at any step. Only the exact choice
  // may select an account, and a model alias must never select one.
  const forms=[...new Set([arg,target,choice].map(normalize).filter(Boolean))];
  if(matches.length>1 || (matches.length && target!==choice) ||
    forms.some(form=>named(rows,form,normalize).some(r=>form!==choice || r!==matches[0])))return 'ambiguous';
  if(op==='switch') {
    const models=rows.flatMap(r=>r.models).filter(m=>forms.includes(normalize(m.model).toLowerCase()));
    if(models.length)return !matches.length && models.every(m=>equal(m.model,choice))?'known':'ambiguous';
  }
  if(matches.length) {
    const {id,generation}=matches[0];
    return {id,generation};
  }
  if(!choice || documentedConnections.some(name=>equal(name,choice)))return 'known';
}

function preflight(op:string,arg:string,inventory:()=>Connection[]) {
  try {
    if(op==='clarify')return !arg || documentedConnections.some(name=>equal(name,arg)) || standaloneName(arg,inventory);
    return bareTarget(op,arg,validate(inventory()));
  } catch {return op!=='clarify' && bareTarget(op,arg,[]);}
}

export class Controls {
  constructor(private file:string, private inventory:()=>Connection[], private adapter:Adapter, private scope='fixture') {}

  private async locked(owner:()=>boolean,fn:(s:State,rows:Connection[])=>Promise<string>) {
    const lock=this.file+'.lock';
    let fd;
    try {
      const dir=lstatSync(dirname(this.file));
      if (!owner() || !isAbsolute(this.file) || !dir.isDirectory() || dir.mode&0o077 || dir.uid!==process.getuid?.()) return unavailable;
      fd=openSync(lock,'wx',0o600);
      const s:State=readPrivate(this.file);
      if (s.version!==1 || !Number.isSafeInteger(s.revision) || s.revision<1 || s.switching || s.removing || !all.every(k=>s.profiles[k]?.connectionId)) return unavailable;
      const rows=validate(this.inventory());
      s.tracking??=Object.fromEntries(rows.filter(r=>initial.includes(r.name)).map(r=>[r.id,'tracked']));
      s.labels??={};
      for (const row of rows) {
        s.labels[row.id]=row.name;
        rememberQuotaLabel(s,row);
      }
      s.seen??=[]; s.pending??={};
      for (const [key,value] of Object.entries(s.pending)) if(value.expires<=Date.now())delete s.pending[key];
      return await fn(s,rows);
    } catch {return unavailable;}
    finally {if(fd!==undefined){closeSync(fd);unlinkSync(lock);}}
  }

  async command(text:string,id:string,owner:()=>boolean,send:Prompt,limits:()=>Promise<string>,effective?:RegistryCheck,sharedStatus?:()=>string|null) {
    const intent=parse(text);
    if (!intent) return;
    // Ordinary speech must pass through even while a profile change holds the lock.
    const target=intent.bare && preflight(intent.op,intent.arg,()=>owner()?this.inventory():[]);
    if(intent.bare && !target)return;
    return this.locked(owner,async(s,rows)=>{
      const {op,arg}=intent;
      if(s.blocked && !['subscriptions','limits','catalog'].includes(op))return unavailable;
      const key=this.scope+':'+id;
      if(s.seen.includes(key)) return '';
      s.seen=[...s.seen.slice(-127),key];
      publish(this.file,s);
      if(op==='clarify')return 'Уточни название или ID подключения из списка «Подписки». Не отправляй ключ в чат.';
      if(intent.bare && (target==='ambiguous' || !isDeepStrictEqual(target,bareTarget(op,arg,rows))))return unknown;
      const label=(p:Profile)=>rows.find(r=>r.id===p.connectionId && r.generation===p.generation)?.name??'подключение недоступно';
      const describe=(p:Profile)=>`${label(p)} · ${p.model} · ${p.effort}`;
      if(op==='models') {
        const lines=all.map(k=>`${agents[k]}: ${describe(s.profiles[k])}`);
        if(s.shared){
          const route=sharedStatus?.();
          const active=sharedProfiles(s).find(p=>p.route===route);
          lines.push(`Гестия: ${s.shared.paused?'пауза':active?describe(active):'недоступно'}`,
            `Основная: ${describe(s.shared.primary)} (${s.shared.mode==='common'?'общая':'отдельная'})`,
            `Резерв: ${s.shared.reserves.map(describe).join(', ')||'нет'}`,
            `Календарь: ${s.shared.calendarEnabled?'включён':'отключён'}`);
        }
        return lines.join('\n');
      }
      if(op==='sharedLimits') {
        if(!s.shared)return unavailable;
        const ids=new Set(sharedProfiles(s).map(p=>p.connectionId));
        return report(s,rows,{kind:'all'},limits,ids);
      }
      if(op==='permission') {
        if(!s.shared || !owner())return unavailable;
        const apply=Reflect.get(globalThis,Symbol.for('pantheon.hestia.controls'));
        if(typeof apply!=='function')return unavailable;
        const change={paused:arg.includes('календарь')?s.shared.paused:!arg.startsWith('возобнови'),
          calendarEnabled:arg.includes('календарь')?arg.startsWith('включи'):s.shared.calendarEnabled};
        if(await apply(change)!==true || !owner())return unavailable;
        Object.assign(s.shared,change);
        s.revision++;
        publish(this.file,s);
        if(JSON.stringify(readPrivate(this.file))!==JSON.stringify(s))return unavailable;
        return `Гестия: ${change.paused?'пауза':'пауза владельца снята'}, календарь ${change.calendarEnabled?'включён':'отключён'}.`;
      }
      if(intent.query)return report(s,rows,intent.query,limits);
      if(op==='subscriptions') {
        const lines:string[]=[];
        for(const r of rows) {
          const used=usage(s,r.id).join(', ');
          lines.push(`${r.name} (${r.id}) · ${s.tracking[r.id]==='tracked'?'в лимитах':'скрыта'} · ${used||'не используется'}`);
        }
        lines.push(...connectionNotices(s,rows));
        return lines.join('\n').slice(0,3800)||'Нет подключений.';
      }
      if(op==='switch'||op==='shared'||op==='reserves') return this.switch(s,rows,arg,intent.cmd!,owner,effective,op);
      const matches=named(rows,arg);
      if(!matches.length && ['buy','track'].includes(op))return 'Нет подключения. Нужна серверная интеграция и авторизация у провайдера. Не отправляй ключ в чат.';
      if(matches.length!==1)return unknown;
      const row=matches[0];
      if(op==='catalog') return row.models.map(m=>`${m.model}: ${m.tools && m.images && m.efforts.length ? 'проверена · '+m.efforts.join(', '):'в каталоге, не проверена'}`).join('\n')||'Каталог недоступен.';
      if(op==='buy')return `Подключение есть. Скажи «Отслеживай ${row.name}».`;
      if(op==='stop' && usage(s,row.id).length) return 'Сначала выбери замену для: '+usage(s,row.id).join(', ')+'.';
      for(const [key,d] of Object.entries(s.pending)) if(d.id===row.id)delete s.pending[key];
      if(op==='track') s.tracking[row.id]='tracked';
      else if(op==='stop') s.tracking[row.id]='stopped';
      else if(s.tracking[row.id]!=='stopped') s.tracking[row.id]=op==='ignore'?'ignored':'hidden';
      rememberQuotaLabel(s,row);
      publish(this.file,s);
      if(op!=='stop')return `${row.name}: ${op==='track'?'в лимитах':'скрыта из лимитов'}.`;
      const nonce=token();
      if(!owner())return unavailable;
      const prompt=await send(`${row.name} (${row.id}) отключена в Pantheon. Удалить авторизацию с общего сервера? Это может нарушить работу других приложений. Аккаунт у провайдера и оплата останутся.`,[
        {text:'Удалить полностью',callback_data:`ph:delete:${nonce}`},
        {text:'Оставить подключение',callback_data:`ph:keep:${nonce}`},
      ]);
      if(!/^\d+$/.test(prompt)||!owner()) return unavailable;
      s.pending[nonce]={id:row.id,generation:row.generation,prompt,expires:Date.now()+300000,scope:this.scope};
      publish(this.file,s);
      return '';
    });
  }

  private async switch(s:State,rows:Connection[],arg:string,cmd:string,owner:()=>boolean,effective:RegistryCheck|undefined,op:string) {
    const targets:Agent[]=op!=='switch'?[]:/^(переведи сенеку|пусть сенека)/.test(cmd)?['seneca']:
      /^(переведи гермеса|пусть гермес)/.test(cmd)?['main']:/^(зевс|переведи зевса|пусть зевс)/.test(cmd)?['zeus']:all;
    function choose(arg:string,old:Profile):Profile|undefined {
      const {choice,effort}=selection(arg);
      const matches=named(rows,choice);
      if(matches.length>1)return;
      const row=matches[0]??rows.find(r=>r.id===old.connectionId && r.generation===old.generation);
      if(!row || s.tracking[row.id]==='stopped')return;
      const model=matches.length?'':choice||old.model;
      const level=effort??old.effort;
      const options=row.models.filter(m=>(!model||equal(m.model,model)) && m.tools && m.images && m.efforts.includes(level));
      if(options.length!==1)return;
      const m=options[0];
      return {connectionId:row.id,generation:row.generation,provider:m.provider,model:m.model,route:m.route,effort:level};
    }
    const next=structuredClone(s);
    for(const k of targets) {
      const chosen=choose(arg,s.profiles[k]);
      if(!chosen)return unknown;
      next.profiles[k]=chosen;
    }
    const changingShared=op!=='switch'||(targets===all&&next.shared?.mode==='common');
    const checks=targets.map(k=>next.profiles[k]);
    if(changingShared) {
      const shared=next.shared;
      if(!shared)return unavailable;
      if(op==='reserves') {
        shared.reserves=[];
        for(const name of arg==='нет'?[]:arg.split(/\s*,\s*/)) {
          const chosen=choose(name,shared.primary);
          if(!chosen)return unknown;
          shared.reserves.push(chosen);
        }
      } else if(op==='shared' && arg!=='общий профиль') {
        const chosen=choose(arg,shared.primary);
        if(!chosen)return unknown;
        shared.mode='individual';shared.primary=chosen;
      } else {
        if(!all.every(k=>Object.keys(next.profiles.main).every(key=>
          next.profiles[k][key as keyof Profile]===next.profiles.main[key as keyof Profile])))return unknown;
        shared.mode='common';shared.primary={...next.profiles.main};
      }
      const routes=sharedProfiles(next);
      if(new Set(routes.map(p=>p.route)).size!==routes.length)return unknown;
      checks.push(...routes);
    }
    const distinct=checks.filter((p,i)=>checks.findIndex(q=>isDeepStrictEqual(p,q))===i);
    const verify=async()=>{
      for(const p of distinct) if(!owner() || !await this.adapter('verify',p))return false;
      const current=validate(this.inventory());
      return owner() && effective?.(next)===true && checks.every(p=>{
        return current.some(r=>r.id===p.connectionId && r.generation===p.generation && r.models.some(m=>
          m.model===p.model && m.route===p.route && m.provider===p.provider && m.images && m.tools && m.efforts.includes(p.effort)));
      });
    };
    if(!await verify().catch(()=>false))return failed;
    next.revision++;
    next.switching=true;
    publish(this.file,next);
    try {
      if(await verify() && JSON.stringify(readPrivate(this.file))===JSON.stringify(next)) {
        delete next.switching;
        publish(this.file,next);
        if(JSON.stringify(readPrivate(this.file))!==JSON.stringify(next))throw Error();
        const describe=(p:Profile)=>`${rows.find(r=>r.id===p.connectionId)!.name} · ${p.model} · ${p.effort}`;
        const lines=targets.map(k=>`${agents[k]}: ${describe(next.profiles[k])}`);
        if(changingShared && next.shared)lines.push(`Гестия: ${describe(next.shared.primary)}. Резерв: ${next.shared.reserves.map(describe).join(', ')||'нет'}.`);
        return lines.join('\n');
      }
    } catch { /* restore the whole prior revision */ }
    s.revision=next.revision+1;
    publish(this.file,s);
    return failed;
  }

  async click(data:string,prompt:string,owner:()=>boolean) {
    return this.locked(owner,async(s,rows)=>{
      const match=data.match(/^ph:(delete|keep):([a-f0-9]{32})$/);
      const d=match && s.pending[match[2]];
      if(!match || !d || d.scope!==this.scope || d.prompt!==prompt)return stale;
      delete s.pending[match[2]];
      publish(this.file,s);
      if(match[1]==='keep')return 'Подключение сохранено.';
      if(s.blocked || !owner() || d.expires<=Date.now() || usage(s,d.id).length || s.tracking[d.id]!=='stopped' ||
         !rows.some(r=>r.id===d.id && r.generation===d.generation))return stale;
      s.removing={connectionId:d.id,generation:d.generation};
      publish(this.file,s);
      let ok=false;
      try { if(owner())ok=await this.adapter('remove',s.removing); }
      catch { /* reconcile below, never retry */ }
      finally { delete s.removing;publish(this.file,s); }
      try {
        const remaining=validate(this.inventory()).find(r=>r.id===d.id);
        if(!remaining && ok)return 'Серверная авторизация удалена. Для возврата нужно подключиться заново.';
        if(remaining && remaining.generation!==d.generation)return 'Подключение изменилось. Удаление прежней авторизации не подтверждено.';
      } catch { /* no retry on timeout */ }
      return 'Удаление не подтверждено. Проверь «Подписки». Повторной попытки не было.';
    });
  }
}

export function installedControls(scope:string) {
  const file=process.env.PANTHEON_PROFILE_FILE;
  if (!file) return;
  async function invoke(op:string,subject:Partial<Profile>) {
    const {stdout}=await promisify(execFile)(join(homedir(),'bin','pantheon-connection'),[op,JSON.stringify(subject)],
      {timeout:5000,killSignal:'SIGKILL',maxBuffer:4096,encoding:'utf8'});
    return stdout.trim()==='ok';
  }
  return new Controls(file,()=>readPrivate(join(dirname(file),'connections.json')),async(op,subject)=>{
    const ok=await invoke(op,subject).catch(()=>false);
    if(!ok && op==='remove')await invoke('inventory',{}).catch(()=>false);
    return ok;
  },scope);
}
