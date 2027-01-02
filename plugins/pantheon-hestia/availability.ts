import type {Data,Result,TrustedTurn} from './contracts.ts';
import type {Message} from './plans.ts';

type Interval={start:number;end:number;zone:string};
type Report=Interval & {actor:string;ref:string;revision:number};
type Invoke=(op:string,args:Data)=>Promise<Result>;
type Reference={interval:Interval;actor:string;epoch:number;date:number;generation:number;source?:{ref:string;revision:number}};
const clarify:Result={status:'clarify',data:{}};
const tomsk='Asia/Tomsk';
const pad=(n:number)=>String(n).padStart(2,'0');

// The helper returns sorted, merged, half-open ranges clipped to this window.
export function firstGap(start:number,end:number,duration:number,busy:number[][]):number|null{
  let cursor=start;
  for(const [a,b] of busy){
    if(a-cursor>=duration)return cursor;
    cursor=Math.max(cursor,b);
  }
  return end-cursor>=duration?cursor:null;
}

export function participantLabels(names?:[string,string]):[string,string]{
  if(names===undefined)return ['владелец календаря','второй участник'];
  if(!Array.isArray(names)||names.length!==2||!names.every(name=>typeof name==='string'&&name.length<=48&&
    /^\p{L}+(?:[ ’'-]\p{L}+)*$/u.test(name))||names[0].toLowerCase()===names[1].toLowerCase())
    throw Error('Invalid participant names');
  return names;
}

function local(seconds:number,zone:string){
  const parts=new Intl.DateTimeFormat('sv-SE',{timeZone:zone,year:'numeric',month:'2-digit',day:'2-digit',
    hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).formatToParts(seconds*1000);
  const p=Object.fromEntries(parts.map(({type,value})=>[type,value]));
  return {day:`${p.year}-${p.month}-${p.day}`,time:`${p.hour}:${p.minute}`};
}
function addDays(day:string,n:number){
  return new Date(Date.parse(day+'T00:00:00Z')+n*86400000).toISOString().slice(0,10);
}
function dayOf(word:string,date:number,zone:string){
  if(/^\d{4}-/.test(word))return word;
  const today=local(date,zone).day;
  if(/^\d/.test(word)){
    const [day,month,year]=word.split('.');
    return `${year??today.slice(0,4)}-${pad(+month)}-${pad(+day)}`;
  }
  return addDays(today,word==='послезавтра'?2:word==='завтра'?1:0);
}
function hour(token:string){
  const [h,m='00']=token.split(':');
  return `${pad(+h)}:${m}`;
}
async function clock(call:Invoke,day:string,time:string,zone:string){
  const result=await call('clock',{local:`${day}T${time}:00`,zone});
  const instant=result.data.instant;
  if(result.status!=='ok'||typeof instant!=='number'||!Number.isSafeInteger(instant))throw Error('Invalid local time');
  return instant;
}

// Only normalize complete number words, including Russian genitives in speech.
const hours=['нуля','одного','двух','трех','четырех','пяти','шести','семи','восьми','девяти','десяти',
  'одиннадцати','двенадцати','тринадцати','четырнадцати','пятнадцати','шестнадцати','семнадцати',
  'восемнадцати','девятнадцати','двадцати','двадцати одного','двадцати двух','двадцати трех'];
function normalize(text:string){
  let value=text.toLowerCase().replaceAll('ё','е').trim().replace(/[.!]+$/u,'').replace(/\s+/gu,' ')
    .replace(/^гестия[, ]+/u,'').replace(/^(сегодня|завтра|послезавтра), /u,'$1 ');
  if(/(?:^| )(?:с|до|в) [а-я]/u.test(value)){
    for(let i=hours.length-1;i>=0;i--)value=value.replaceAll(new RegExp(`(?<= )${hours[i]}(?= |$)`,'gu'),String(i));
  }
  return value;
}
const day='(?:сегодня|завтра|послезавтра|\\d{4}-\\d{2}-\\d{2}|\\d{1,2}\\.\\d{1,2}(?:\\.\\d{4})?)';
const time='(?:[01]?\\d|2[0-3])(?::[0-5]\\d)?';
const leading=new RegExp(`^(${day}) (с ${time} до ${time}) (я (?:буду )?занята?|я не могу)$`,'u');
const proposal=new RegExp(`^давай(?:те)? (${day}) с (${time}) до (${time})(?: посмотрим кино| встретимся)?$`,'u');
const range=new RegExp(`^(?:(${day}) )?(?:я )?(?:(${day}) )?(занят[а]?|не могу|буду занят[а]?|свобод(?:ен|на))`+
  `(?: (${day}))? (?:с )?(${time})(?: часов)?(?: (?:до|по) | ?[–—-] ?)(${time})(?: часов)?(?: (${day}))?$`,'u');
const correction=new RegExp(`^(?:я )?освобожусь в (${time}),? а не в (${time})$`,'u');
const zones:Record<string,string>={'по москве':'Europe/Moscow','мск':'Europe/Moscow','по мск':'Europe/Moscow',
  'по томску':tomsk,'по томскому времени':tomsk,'по московскому времени':'Europe/Moscow','utc':'UTC'};

function zoned(original:string){
  const suffix=original.match(/ (?:по )?([A-Za-z_]+\/[A-Za-z_]+(?:\/[A-Za-z_]+)?)\s*[.!]*$/u);
  let zone=suffix?.[1];
  let text=normalize(suffix?original.slice(0,suffix.index):original);
  if(!suffix)for(const key of Object.keys(zones).sort((a,b)=>b.length-a.length)){
    if(text.endsWith(' '+key)){zone=zones[key];text=text.slice(0,-key.length-1);break}
  }
  return {text,zone};
}

const months='января февраля марта апреля мая июня июля августа сентября октября ноября декабря'.split(' ');
const calendarDay=`(?:${day}|\\d{1,2} (?:${months.join('|')})(?: \\d{4})?)`;
const eventTime='(?:[01]?\\d|2[0-3]):[0-5]\\d|1[2-9]|2[0-3]';
const removal=new RegExp(`^(?:из календаря )?(?:(${calendarDay}) )?(?:встречу|событие|запись)(?: из календаря)?`+
  `(?: (${calendarDay}))? (?:в (${eventTime})|с (${eventTime}) до (${eventTime})|(на весь день))(?: (${calendarDay}))?$`,'u');

export async function cancelOccurrence(msg:Message,call:Invoke){
  const {text,zone=tomsk}=zoned(msg.text!);
  const request=text.match(/^(?:пожалуйста,? )?(?:отмени|удали)(?:,? пожалуйста,?)?(?: (.*))?$/u);
  if(!request)return;
  const body=request[1]??'';
  if(body&&!/(?:встреч|событи|календар|^запись|^это$)/u.test(body))return;
  const ask='Укажи дату и точное время начала одной встречи, например: «Удали встречу завтра в 19:00».';
  const match=body.replace(/^завтрашнюю встречу /u,'завтра встречу ').replace(/^сегодняшнюю встречу /u,'сегодня встречу ')
    .replace(/^завтрашнее событие /u,'завтра событие ').match(removal);
  if(!match||/[\r\n]/u.test(msg.text!))return ask;
  const dates=[match[1],match[2],match[7]].filter(Boolean);
  if(dates.length!==1)return ask;
  const allDay=!!match[6],from=hour(match[3]??match[4]??'00:00'),to=match[5]&&hour(match[5]);
  if(to===from)return ask;
  let date,start,end;
  try {
    const [d,m,y]=dates[0].split(' ');
    date=dayOf(m?`${d}.${months.indexOf(m)+1}${y?'.'+y:''}`:d,msg.date,zone);
    if(!y&&!/^\d{4}-|\.\d{4}$/u.test(d)&&date<local(msg.date,zone).day)return ask;
    start=await clock(call,date,from,zone);
    end=to?await clock(call,to<from?addDays(date,1):date,to,zone):null;
  } catch {return ask}
  const when=`${date} ${allDay?'на весь день':`${from}${to?'–'+to:''} (${zone===tomsk?'по Томску':zone})`}`;
  const outcome=await call('calendar.remove',{date:msg.date,start,end,zone,allDay});
  if(outcome.status==='ok')return `Удалила событие из календаря: ${when}.`;
  if(outcome.status==='clarify'){
    if(outcome.data.reason==='missing')return `Не нашла события с таким началом: ${when}.`;
    if(outcome.data.reason==='ambiguous')return to||allDay?'Нашла несколько событий. Обратись к Зевсу в личном чате.':
      'Нашла несколько событий. Повтори команду с датой, временем начала и окончания.';
    return 'Не удалось однозначно определить событие. Проверь календарь.';
  }
  if(outcome.status==='unknown'||outcome.status==='pending')return 'Не удалось подтвердить удаление. Проверь календарь перед новой командой.';
  return 'Не удалось проверить и удалить событие.';
}

function parse(original:string){
  const {text,zone}=zoned(original);
  if(/^(?:я )?тоже (?:занята?|не могу)$/u.test(text))return {kind:zone?'ask':'same'} as const;
  if(/^(?:у меня все отменилось,? )?я свобод(?:ен|на)$/u.test(text))return {kind:zone?'ask':'clear'} as const;
  const change=text.match(correction);
  if(change)return {kind:'change',to:hour(change[1]),from:hour(change[2]),zone} as const;
  const plan=text.match(proposal);
  if(plan&&hour(plan[2])!==hour(plan[3]))return {kind:'proposal',day:plan[1],from:hour(plan[2]),to:hour(plan[3]),zone:zone??tomsk} as const;
  const match=text.replace(leading,'$1 $3 $2').match(range);
  if(match){
    const dates=[match[1],match[2],match[4],match[7]].filter(Boolean);
    if(dates.length!==1||hour(match[5])===hour(match[6]))return {kind:'ask'} as const;
    return {kind:'range',clear:match[3].startsWith('свобод'),day:dates[0],from:hour(match[5]),to:hour(match[6]),zone:zone??tomsk} as const;
  }
  if(/^(?:(?:сегодня|завтра|послезавтра) )?(?:я )?(?:тоже )?(?:буду )?(?:занята?|не могу(?= (?:с |до |завтра|сегодня|послезавтра)))(?: |$)/u.test(text)
    && !/[?«»"\n]|(?:^| )(?:если|возможно|наверное|может)(?: |$)/u.test(text))return {kind:'ask'} as const;
}

export class Availability {
  private latest=new Map<string,number>();
  private references=new Map<string,Reference>();
  private previous=new WeakMap<TrustedTurn,Reference>();
  private proposals=new WeakMap<TrustedTurn,Reference>();
  private generations=new Map<string,number>();

  latestTurn(turn:TrustedTurn){return this.latest.get(turn.sessionKey)===Number(turn.origin.message)}

  checked(turn:TrustedTurn,args:Data,result:Result){
    const ref=this.proposals.get(turn);
    if(!ref||this.latest.get(turn.sessionKey)!==Number(turn.origin.message))return;
    const {start,end}=ref.interval;
    const {ownerCalendar,reported,shared}=result.data;
    if(result.status!=='ok'||args.start!==start||args.end!==end||
       !(ownerCalendar as number[][]).every(([a,b])=>a===start&&b===end)||
       ![...reported as Interval[],...shared as Interval[]].every(r=>r.start===start&&r.end===end)){
      this.proposals.delete(turn);
      this.references.delete(turn.sessionKey);
    }else this.references.set(turn.sessionKey,ref);
  }

  admit(turn:TrustedTurn){
    const {origin,sessionKey:key}=turn;
    if(Number(origin.message)<=(this.latest.get(key)??0))return;
    this.latest.set(key,Number(origin.message));
    const previous=this.references.get(key);
    if(previous)this.previous.set(turn,previous);
    this.references.delete(key);
  }

  async observe(turn:TrustedTurn,msg:Message,call:Invoke):Promise<Result|undefined>{
    if(!msg.text||'external_reply' in msg||msg.quote||msg.reply_to_message||msg.document||msg.photo||msg.video||msg.caption||msg.media_group_id)return;
    const {origin,sessionKey:key}=turn;
    const parsed=parse(msg.text);
    if(!parsed)return;
    const fresh=(date:number)=>Number.isSafeInteger(date)&&Math.abs(Date.now()-date*1000)<=600000;
    const current=()=>fresh(msg.date)&&this.latest.get(key)===Number(origin.message);
    if(parsed.kind==='ask')return clarify;
    if(!current())return parsed.kind==='proposal'?undefined:clarify;
    const generation=this.generations.get(origin.actor)??0;
    const reference=(interval:Interval)=>({interval,actor:origin.actor,epoch:origin.epoch,date:msg.date,
      generation:this.generations.get(origin.actor)??0});
    let interval:Interval|undefined;
    let op='report',target:Data={};
    if(parsed.kind==='same'){
      const last=this.previous.get(turn);
      if(!last||last.actor===origin.actor||last.epoch!==origin.epoch||last.date>msg.date||!fresh(last.date))return clarify;
      if(last.generation!==(this.generations.get(last.actor)??0))return clarify;
      if(last.source){op='same';target=last.source}
      interval=last.interval;
    }
    if(parsed.kind==='range'||parsed.kind==='proposal'){
      const {from,to,zone}=parsed;
      try {
        const day=dayOf(parsed.day,msg.date,zone);
        const start=await clock(call,day,from,zone);
        const end=await clock(call,to<from?addDays(day,1):day,to,zone);
        interval={start,end,zone};
      } catch {return parsed.kind==='proposal'?undefined:clarify}
      if(parsed.kind==='proposal'){
        if(current())this.proposals.set(turn,reference(interval));
        return;
      }
    }
    if(parsed.kind==='clear'||parsed.kind==='change'||parsed.kind==='range'&&parsed.clear){
      const list=await call('availability.list',{});
      if(list.status!=='ok')return list;
      const matches=(list.data.items as Report[]).filter(r=>r.actor===origin.actor &&
        (!interval||r.start===interval.start&&r.end===interval.end)&&
        (parsed.kind!=='change'||local(r.end,parsed.zone??r.zone).time===parsed.from));
      if(matches.length!==1)return clarify;
      const {start,end,zone,ref,revision}=matches[0];
      target={ref,revision};
      if(parsed.kind==='change'){
        const stated=parsed.zone??zone;
        const first=local(start,stated).day,last=local(end,stated).day;
        if(first!==last&&addDays(first,1)!==last)return clarify;
        const candidates=[];
        for(const day of new Set([first,last])){
          const updated=await clock(call,day,parsed.to,stated);
          if(start<updated&&updated<end)candidates.push(updated);
        }
        if(candidates.length!==1)return clarify;
        op='change';interval={start,end:candidates[0],zone};
      } else {op='clear';interval=undefined}
    }
    if(!current()||interval&&interval.end*1000<=Date.now())return clarify;
    const outcome=await call('availability.'+op,{...target,...interval,date:msg.date});
    if(outcome.status==='conflict')return clarify;
    if(outcome.status!=='ok')return outcome;
    if(op==='change'||op==='clear')this.generations.set(origin.actor,(this.generations.get(origin.actor)??0)+1);
    const {ref,revision}=outcome.data;
    if(interval&&current()&&typeof ref==='string'&&typeof revision==='number'&&
       (op==='change'||generation===(this.generations.get(origin.actor)??0)))
      this.references.set(key,{...reference(interval),source:{ref,revision}});
    return {status:'ok',data:{action:op,...interval}};
  }
}

export function acknowledgement(result:Result){
  if(result.status==='clarify')return 'Уточни, пожалуйста, на какую дату и с какого до какого времени?';
  if(result.status!=='ok')return 'Не удалось подтвердить изменение занятости.';
  if(result.data.action==='clear')return 'Убрала этот промежуток из твоей занятости.';
  const {start,end,zone}=result.data as Interval;
  const a=local(start,zone),b=local(end,zone);
  return `Учту твою занятость: ${a.day} с ${a.time} до ${a.day===b.day?'':b.day+' '}${b.time} (${zone===tomsk?'по Томску':zone}).`;
}
