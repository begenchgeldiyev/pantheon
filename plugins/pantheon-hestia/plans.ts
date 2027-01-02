import {isDeepStrictEqual} from 'node:util';
import {randomUUID} from 'node:crypto';
import {authorizePlan,type Evidence,type Proposal} from './agreements.ts';
import type {Access,Data,Origin,Result} from './contracts.ts';

export type Message = {date:number;text?:string;caption?:string;quote?:unknown;reply_to_message?:unknown;
  document?:unknown;photo?:unknown;video?:unknown;voice?:unknown;media_group_id?:string};
type Plan={proposal:Proposal;args:Data;first:Evidence;title:string;topic:string;
  effectiveReminder?:Data[string];originalAt?:number;manual?:Data};
type Pending=Plan & {after:number};
type PlanIO={
  question:(text:string)=>Promise<Result>;
  describe:(ref:string)=>Promise<Data|undefined>;
  reminders:()=>Promise<Result>;
  write:(originalAt?:number)=>Promise<Result>;
};
const clean=(m:Message)=>!m.quote && !m.reply_to_message && !m.document && !m.photo && !m.video && !m.caption;
const cancelConfirmation=/^(?:точно отменяем|да, отменяем)[.!]?$/iu;
const affirmative=(text:string)=>cancelConfirmation.test(text)||/^(?:да|подтверждаю|согласен|согласна|договорились)[.!]?$/iu.test(text);
const refusal=/^(?:нет|не надо|не нужно|отказываюсь|не хочу|не ставь|не добавляй|не переноси|не подходит|отбой|отмена)(?:[\s,.!]|$)/iu;
const request=/^(?:гестия[,! ]+)?(?:пожалуйста[, ]+)?(?:добавь|запиши|внеси|поставь|создай|запланируй)\s/iu;
const move=/^(?:гестия[,! ]+)?(?:пожалуйста[, ]+)?(?:перенеси|передвинь|сдвинь)\s/iu;
const agreement=/^(?:давай|идём|идем|согласна|согласен)\s/iu;
const cancel=/^(?:гестия[,! ]+)?(?:отмени|удали)\s/iu;
const remind=/^напомни(?:\s|$)/iu;
const reminderObject=/(?<!\p{L})напоминани[еяй](?!\p{L})/iu;
const otherObject=/^(?:в\s+)?(?:расходы?|покупку|трату|бюджет|память|список|заметку|наблюдение)(?!\p{L})/iu;
// Keep dots inside numeric dates and after single-letter units (г., ч.).
const sentenceEnd=/(?:[;!?…\n]|(?<!\s\p{L})\.(?!\d))\s*/u;
const separator=/(?<=[,—–])\s*|(?<=:|\s(?:и|а|затем|потом|также|ещ[её]))\s+/iu;
// Keep in sync with the single-offset defaults in hestia_jobs.py.
const defaultOffsets=new Map([['cinema',3600],['restaurant',7200],['task',0]]);
const clarify:Result={status:'clarify',data:{}};
const denied:Result={status:'denied',data:{}};
const unchanged='Событие оставила без изменений. Напоминание не меняла.';
const ambiguous='Нашла несколько подходящих напоминаний. Какое оставить?';
const unknown='Не удалось подтвердить запись события. Статус напоминания пока неизвестен.';
const day=86400;

// A new sentence can name a reminder without repeating a verb. Within one
// sentence, keep dates, recipients and polite inserts with their instruction.
// This guard does not grant permission to write a calendar event.
function scheduling(text:string,includeCancel=false){
  return text.split(sentenceEnd).some(sentence=>schedulesEvent(sentence,includeCancel));
}

export function calendarIntent(msg:Message){
  const text=(msg.text??msg.caption??'').trim();
  if(scheduling(text,true))return 'schedule';
  if(reminderObject.test(text)||/(?<!\p{L})напомни(?!\p{L})/iu.test(text))return 'reminder';
}

function schedulesEvent(sentence:string,includeCancel:boolean){
  const clauses:string[]=[];
  for(const fragment of sentence.split(separator)){
    const part=fragment.replace(/,$/,' ');
    if(!clauses.length || [request,move,cancel,agreement,remind].some(verb=>verb.test(part)))clauses.push(part);
    else clauses[clauses.length-1]+=' '+part;
  }
  return clauses.some(clause=>{
    const verb=[request,move,cancel,agreement].find(pattern=>pattern.test(clause));
    if(!verb || verb===cancel&&!includeCancel)return false;
    const object=clause.replace(verb,'').trim();
    if(remind.test(object)||otherObject.test(object)&&!/календар/iu.test(clause))return false;
    return !reminderObject.test(clause)||/\s(?:и|без)\s+напоминани/iu.test(clause);
  });
}

function clock(zone:string){
  const date=new Intl.DateTimeFormat('ru-RU',{timeZone:zone,dateStyle:'short'});
  const minutes=new Intl.DateTimeFormat('ru-RU',{timeZone:zone,timeStyle:'short'});
  const seconds=new Intl.DateTimeFormat('ru-RU',{timeZone:zone,timeStyle:'medium'});
  const time=(at:number)=>(at%60?seconds:minutes).format(at*1000);
  const instant=(at:number)=>`${date.format(at*1000)} в ${time(at)}`;
  const range=(start:number,end:number)=>date.format(start*1000)===date.format(end*1000)?
    `${date.format(start*1000)} с ${time(start)} до ${time(end)}`:`${instant(start)} — ${instant(end)}`;
  return {instant,range};
}

// The adapter verifies and clips the intervals. Require complete coverage before
// deriving a suggestion, including the tail of a slot starting 24 hours later.
function availability(start:number,end:number,busy:unknown,zone:string,duration?:number){
  if(!Number.isSafeInteger(start)||!Number.isSafeInteger(end)||start>=end||!Array.isArray(busy))return;
  const {range}=clock(zone);
  let candidate=start,previous=start;
  const intervals:string[]=[];
  for(const pair of busy){
    if(!Array.isArray(pair)||pair.length!==2||!pair.every(Number.isSafeInteger))return;
    const [from,to]=pair;
    if(from<previous||from>=to||to>end)return;
    previous=to;
    if(duration && from<candidate+duration)candidate=to;
    if(intervals.length<6)intervals.push(range(from,to));
  }
  const summary=`Проверила календарь ${range(start,end)} (${zone}). `+
    (intervals.length?`Занято: ${intervals.join(', ')}${busy.length>intervals.length?' и другие интервалы':''}.`:'Занятых интервалов нет.');
  if(duration===undefined)return {summary};
  if(duration<=0 || end!==Math.min(start+duration+day,253402300799) || candidate===start)return;
  return {summary,next:candidate+duration<=end?candidate:undefined};
}

function reminderAt({args,effectiveReminder}:Plan){
  const rule=args.reminder??effectiveReminder;
  if(!rule||typeof rule!=='object'||Array.isArray(rule))return;
  if(typeof rule.offset==='number')return Number(args.start)-rule.offset;
  if(typeof rule.at==='number')return rule.at;
}

async function reminders(io:PlanIO){
  const {status,data}=await io.reminders();
  if(status==='ok' && Array.isArray(data.items))return data.items as Data[];
}

async function matches(plan:Plan,io:PlanIO){
  const at=reminderAt(plan);
  if(at===undefined)return [];
  return (await reminders(io))?.filter(r=>r.plan===null && r.topic===plan.topic && r.text===plan.title &&
    (r.at===at || r.at===plan.originalAt || plan.manual && r.at===plan.manual.at));
}

function reminderIntent(plan:Plan){
  const at=reminderAt(plan);
  if(at===undefined)return plan.proposal.op==='move'?
    'Напоминания пока не меняла. При переносе сохраню их настройки.':'Напоминания пока не меняла.';
  const {instant}=clock(String(plan.args.zone));
  const existing=plan.manual?`Напоминание уже есть на ${instant(Number(plan.manual.at))}. `:'Новое напоминание пока не ставила. ';
  if(at<=Date.now()/1000)return existing+'Время напоминания уже прошло.';
  if(plan.manual?.at===at)return existing+'Второе не нужно.';
  return existing+`После подтверждения ${plan.manual?'перенесу его':'поставлю его'} на ${instant(at)}.`;
}

async function success(plan:Plan,receipt:Data,io:PlanIO){
  const {op}=plan.proposal;
  if(op==='cancel')return `Событие «${plan.title}» отменено. Связанные напоминания отменены.`;
  const {start,end,zone}=plan.args;
  const {range,instant}=clock(String(zone));
  const event=`Событие «${plan.title}» ${op==='move'?'перенесено':'добавлено в календарь'} на ${range(Number(start),Number(end))} (${zone}).`;
  const items=await reminders(io);
  if(!items)return event+' Не удалось проверить напоминание.';
  const times=items.filter(r=>r.plan===receipt.ref).map(r=>Number(r.at));
  if(times.length===1)return event+` Напоминание запланировано на ${instant(times[0])}.`;
  if(times.length)return event+` Напоминания запланированы на ${times.map(instant).join(', ')}.`;
  const at=reminderAt(plan);
  return event+(at!==undefined && at<=Date.now()/1000?' Напоминание не поставлено: время уже прошло.':' Активных напоминаний нет.');
}

export class Plans {
  private pending=new Map<string,Pending>();
  private latest=new Map<string,number>();
  private voice=new WeakMap<Origin,Pending>();
  // An empty reply means the question already owns this turn's output.
  private replies=new WeakMap<Origin,string>();

  reply(origin:Origin){return this.replies.get(origin)}
  blocksReminder(origin:Origin,msg:Message){
    const text=(msg.text??msg.caption??'').trim();
    return this.replies.has(origin)||affirmative(text)||refusal.test(text)||calendarIntent(msg)==='schedule';
  }
  busy(origin:Origin,msg:Message,args:Data,outcome:Result){
    if(!scheduling(msg.text?.trim()??''))return;
    const checked=outcome.status==='ok' && availability(Number(args.start),Number(args.end),outcome.data.busy,'Asia/Tomsk');
    this.replies.set(origin,(checked?checked.summary:'Не удалось проверить занятость.')+
      ' '+unchanged+' Уточните, на какое время поставить событие.');
  }

  observe(origin:Origin,msg:Message,awaitingVoice=false){
    const key=origin.topic,id=Number(origin.message),text=msg.text?.trim()??'';
    if(scheduling(text) && /напомни|напоминани/iu.test(text))this.replies.set(origin,unchanged);
    // Hide the proposal while a voice message could still be a correction.
    // Only that exact, still-latest message can restore it as an affirmation.
    const held=this.voice.get(origin);
    if(held){
      this.voice.delete(origin);
      if(this.latest.get(key)!==id)return;
      this.pending.set(key,held);
    }
    const saved=this.pending.get(key);
    if(saved && (saved.first.origin.epoch!==origin.epoch || saved.proposal.expires<=Date.now()))this.pending.delete(key);
    else if(saved && id>saved.after){
      const withdrawn=cancelConfirmation.test(text)&&saved.proposal.op!=='cancel';
      if(awaitingVoice || withdrawn || !affirmative(text)){
        this.pending.delete(key);
        if(awaitingVoice)this.voice.set(origin,saved);
        else if(withdrawn||refusal.test(text)||/^да[,! ]/iu.test(text))this.replies.set(origin,unchanged);
      } else this.replies.set(origin,'Не удалось подтвердить этот вариант. '+unchanged);
    }
    this.latest.set(key,Math.max(id,this.latest.get(key)??0));
  }

  current(origin:Origin){return this.latest.get(origin.topic)===Number(origin.message)}
  context(origin:Origin):Data{
    const saved=this.pending.get(origin.topic);
    if(saved && saved.first.origin.epoch===origin.epoch && saved.proposal.expires>Date.now() &&
       Number(origin.message)>saved.after && this.current(origin))
      return {proposal:{op:`calendar.${saved.proposal.op}`,args:structuredClone(saved.args)}};
    return {};
  }

  private async ask(origin:Origin,plan:Plan,text:string,io:PlanIO){
    if(!this.current(origin))return clarify;
    const sent=await io.question(text);
    if(sent.status==='ok'||sent.status==='unknown')this.replies.set(origin,'');
    if(sent.status!=='ok')return sent;
    const after=sent.data.messageId;
    if(!this.current(origin)||typeof after!=='number'||!Number.isSafeInteger(after)||after<=Number(origin.message))return clarify;
    plan.proposal.issued=Date.now();plan.first.at=plan.proposal.issued;
    this.pending.set(origin.topic,{...plan,after});
    return clarify;
  }

  private async alternative(origin:Origin,plan:Plan,data:Data,io:PlanIO){
    const {args,proposal}=plan;
    const start=Number(args.start),duration=Number(args.end)-start,zone=String(args.zone);
    const checked=data.start===start && availability(start,Number(data.end),data.busy,zone,duration);
    if(!checked){
      this.replies.set(origin,'Не удалось полностью проверить занятость. '+unchanged);
      return;
    }
    const event=proposal.op==='move'?'Событие не переносила.':'Событие не добавляла.';
    const prefix=`${checked.summary} ${event} `;
    const next=checked.next;
    if(next===undefined){
      this.replies.set(origin,prefix+'Свободного окна такой длительности в проверенном интервале нет. Напоминание не меняла.');
      return;
    }
    const originalAt=plan.originalAt??reminderAt(plan);
    plan.args={...args,start:next,end:next+duration};
    if(originalAt!==reminderAt(plan))plan.originalAt=originalAt;
    const manual=await matches(plan,io);
    if(!manual || manual.length>1 || plan.manual && !isDeepStrictEqual(plan.manual,manual[0])){
      this.replies.set(origin,prefix+'Напоминания не меняла. '+(manual && manual.length>1?ambiguous:'Уточните напоминание.'));
      return;
    }
    plan.manual=manual[0];
    proposal.alternative=true;
    proposal.id=randomUUID();plan.first.id=proposal.id;
    proposal.expires=Date.now()+600000;
    // The participants' agreement to the old interval does not cover the new one.
    if(plan.first.intent==='agree')plan.first.intent='suggest';
    const window=clock(zone).range(next,next+duration);
    this.replies.set(origin,prefix+'Напоминание не меняла.');
    await this.ask(origin,plan,prefix+reminderIntent(plan)+
      ` Ближайшее свободное окно — ${window} (${zone}). ${proposal.op==='move'?'Перенести':'Добавить'} «${plan.title}» на это время?`,io);
  }

  private async commit(origin:Origin,plan:Plan,io:PlanIO){
    const manual=await matches(plan,io);
    if(!manual || manual.length>1 || plan.proposal.alternative && !isDeepStrictEqual(plan.manual,manual[0])){
      this.replies.set(origin,unchanged+' '+(manual && manual.length>1?ambiguous:'Не удалось подтвердить прежнее напоминание. Уточните его, пожалуйста.'));
      return clarify;
    }
    if(!this.current(origin)||plan.proposal.expires<=Date.now())return clarify;
    this.replies.set(origin,unknown);
    // A matched reminder may still be at a now-blocked earlier offer.
    const matchedAt=manual[0]?.at,target=reminderAt(plan);
    const outcome=await io.write(typeof matchedAt==='number' && target!==undefined && matchedAt<target?
      matchedAt:plan.originalAt);
    if(outcome.status==='ok'){
      this.replies.set(origin,await success(plan,outcome.data,io));
    } else if(outcome.status==='clarify' && plan.proposal.op!=='cancel'){
      await this.alternative(origin,plan,outcome.data,io);
    } else if(outcome.status!=='unknown' && outcome.status!=='pending'){
      this.replies.set(origin,'Не удалось изменить событие. Напоминание не меняла.');
    }
    return outcome;
  }

  async decide(origin:Origin,msg:Message,grant:Access,op:Proposal['op'],args:Data,io:PlanIO):Promise<Result> {
    const now=Date.now(),key=origin.topic,text=msg.text?.trim()??'';
    this.replies.set(origin,unchanged);
    if(refusal.test(text)||cancelConfirmation.test(text)&&op!=='cancel')return denied;
    if(!this.current(origin))return clarify;
    const previous=this.pending.get(key);
    if(previous && (previous.proposal.expires<=now || origin.epoch!==previous.first.origin.epoch))this.pending.delete(key);
    if('originalAt' in args || 'effectiveReminder' in args || grant.epoch!==origin.epoch || !grant.calendarEnabled || msg.quote || msg.reply_to_message || !Number.isSafeInteger(msg.date) ||
       Math.abs(msg.date*1000-now)>600000)return denied;
    if(affirmative(text) && clean(msg)) {
      const saved=this.pending.get(key);
      if(!saved || saved.proposal.op!==op || !isDeepStrictEqual(saved.args,args) ||
         Number(origin.message)<=saved.after || msg.date<Math.floor(saved.proposal.issued/1000))return clarify;
      const plan={...saved.proposal,now};
      const current:Evidence={id:plan.id,origin,original:true,at:now,revision:plan.revision,
        intent:plan.booking || op==='cancel' || plan.alternative && saved.first.intent==='request'?'confirm':'agree'};
      if(plan.alternative && saved.first.intent==='suggest' && !plan.booking){
        saved.first=current;
        this.replies.set(origin,unchanged+' Для нового времени нужно согласие второго участника.');
        return clarify;
      }
      if(authorizePlan(origin,[saved.first,current],plan)!=='allow')return clarify;
      this.pending.delete(key);
      // Reminder rules can change independently of the calendar revision.
      if(op==='move' && !('reminder' in args)){
        const fresh=await io.describe(String(args.ref));
        if(!fresh || fresh.revision!==args.revision || fresh.cancelled || fresh.fenced ||
           !isDeepStrictEqual(fresh.effectiveReminder,saved.effectiveReminder)){
          this.replies.set(origin,unchanged+' Уточните, пожалуйста, время напоминания.');
          return clarify;
        }
      }
      return this.commit(origin,saved,io);
    }
    const booking=!clean(msg) || /(?:билет|брони|бронь|рейс)/iu.test(text) || args.kind==='flight';
    if(op==='cancel' && (!clean(msg)||!cancel.test(text)))return denied;
    const explicit=!booking && (op==='create'?request:move).test(text) && !/[?«»"\n]/.test(text);
    const existing=op!=='create'?await io.describe(String(args.ref)):undefined;
    if(!this.current(origin))return clarify;
    if(op!=='create' && (!existing || existing.revision!==args.revision || existing.cancelled || existing.fenced)){
      this.replies.set(origin,'Не удалось подтвердить, что это актуальное общее событие. '+unchanged);
      return denied;
    }
    const title=existing?.title??args.title;
    if(typeof title!=='string'||!title.trim()||title.length>200||/[\r\n]/.test(title))return denied;
    const zone=String(args.zone??existing?.zone);
    const interval=clock(zone).range(Number(args.start??existing?.start),Number(args.end??existing?.end));
    const proposal:Proposal={op,booking,issued:now,now,expires:now+600000,pair:grant.pair,requester:origin.actor,
      id:randomUUID(),revision:1,complete:true};
    const first:Evidence={origin,id:proposal.id,revision:1,original:true,at:now,
      intent:explicit?'request':agreement.test(text)?'agree':'suggest'};
    const plan:Plan={proposal,first,args:structuredClone(args),title,topic:String(existing?.topic??origin.topic)};
    if(!('reminder' in args)){
      if(op==='move')plan.effectiveReminder=structuredClone(existing?.effectiveReminder);
      if(op==='create' && typeof args.kind==='string'){
        const offset=defaultOffsets.get(args.kind);
        if(offset!==undefined)plan.effectiveReminder={offset};
      }
    }
    this.pending.delete(key);
    const kind=op==='move'?existing?.kind:args.kind;
    if(op!=='cancel' && kind==='flight'){
      const at=reminderAt(plan);
      if(at!==undefined && at>=Number(args.start)){
        this.replies.set(origin,unchanged+' О рейсе нужно напомнить до вылета. Какое время выбрать?');
        return clarify;
      }
    }
    if(authorizePlan(origin,[first],proposal)==='allow')return this.commit(origin,plan,io);
    if(!booking && op!=='cancel' && first.intent!=='agree'){
      this.replies.set(origin,unchanged+' Уточните, пожалуйста, что и на какое время запланировать.');
      return clarify;
    }
    const prefix=op==='cancel'?'Точно отменяем?':op==='move'?'Переносим?':'Добавляем в календарь?';
    return this.ask(origin,plan,`${prefix} ${title} · ${interval} (${zone}). ${reminderIntent(plan)}`,io);
  }
}
