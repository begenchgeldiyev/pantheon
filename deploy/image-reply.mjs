import {randomUUID} from 'node:crypto';
import {isDeepStrictEqual} from 'node:util';

// Only reviewed public labels may leave the shared forum. The model picks a
// key, never a URL, a filename, a transcript excerpt or a Telegram recipient.
const dishes={
  fried_rice:['egg fried rice','жареный рис с яйцом'],pasta:['pasta','паста'],
  carbonara:['spaghetti carbonara','паста карбонара'],chicken_rice:['chicken with rice','курица с рисом'],
  baked_chicken:['roast chicken','запечённая курица'],salmon:['grilled salmon','лосось на гриле'],
  omelette:['omelette','омлет'],pizza:['pizza','пицца'],pilaf:['pilaf','плов'],borsch:['borscht','борщ'],
  soup:['soup','суп'],buckwheat:['buckwheat porridge','гречневая каша'],salad:['vegetable salad','овощной салат'],
  pancakes:['pancakes','блины'],dumplings:['pelmeni','пельмени'],shrimp_pasta:['shrimp pasta','паста с креветками'],
  chicken_teriyaki:['chicken teriyaki with rice','курица терияки с рисом'],shawarma:['shawarma','домашняя шаурма'],
};
export const meals=Object.fromEntries(Object.entries(dishes).map(([key,[,name]])=>[key,name]));

function requested(message){
  if(message.forward_origin||message.forward_from||message.forward_date||message.is_automatic_forward||
     message.via_bot||message.sender_chat||[message.entities,message.caption_entities].some(entities=>
       entities?.some(e=>['blockquote','expandable_blockquote','pre','code'].includes(e.type))))return false;
  const text=(message.text??message.caption??'').trim();
  return /^(?:(?:пожалуйста|please)[, ]+)?(?:сгенерируй|нарисуй|создай (?:картинку|изображение|иллюстрацию)|generate (?:an? )?(?:image|picture)|draw)(?:[ ,!:.]|$)/iu.test(text)&&
    !/(?:^|\s)(?:не|нет|don’t|don't|not)(?:\s|$)|[«»"\n]/iu.test(text);
}

export function imageRequest(args,message,terms){
  if(!args||Object.getPrototypeOf(args)!==Object.prototype||Object.keys(args).some(k=>!['subject','count','generate'].includes(k)))return;
  const {subject,count=1,generate=false}=args;
  if(typeof subject!=='string'||![1,2,3].includes(count)||typeof generate!=='boolean'||
     generate&&(count!==1||!requested(message)))return;
  const dish=Object.hasOwn(dishes,subject)?dishes[subject]:undefined;
  const label=terms===undefined?subject:Object.hasOwn(terms,subject)?terms[subject]:dish?.[0];
  if(typeof label!=='string'||!/^\p{L}[\p{L}\p{M}0-9 '-]{0,79}$/u.test(label))return;
  if(terms===undefined)return {label,count,generate};
  // Compare only within this key. Keep the reviewed query verbatim for lookup.
  const display=label.trim().replace(/ +/g,' ');
  const name=dish&&display.toLowerCase()===dish[0]?dish[1]:display;
  return {label,count,generate,name};
}

// Only Hestia supplies a public catalogue. Resolve the entire selection before
// allowing the first lookup, even when the result will be a clarification.
export function photoRequests(args,message,terms){
  if(!terms||!args||Object.getPrototypeOf(args)!==Object.prototype)return;
  if(!Object.hasOwn(args,'subjects')){
    const single=imageRequest(args,message,terms);
    if(single)return [single];
    return;
  }
  const {subjects}=args;
  if(Object.keys(args).length!==1||!Array.isArray(subjects)||subjects.length<1||subjects.length>6||
     new Set(subjects).size!==subjects.length)return;
  const requests=Array.from(subjects,subject=>imageRequest({subject},message,terms));
  if(requests.every(Boolean))return requests;
}

const maxBytes=5*1024**2;
async function read(response,limit){
  if(response.status!==200||!response.body||Number(response.headers.get('content-length'))>limit)throw Error('Image unavailable');
  const reader=response.body.getReader(),chunks=[];
  let size=0;
  try{
    for(;;){
      const {value,done}=await reader.read();
      if(done)break;
      size+=value.length;
      if(size>limit)throw Error('Image too large');
      chunks.push(value);
    }
  }finally{await reader.cancel()}
  return Buffer.concat(chunks);
}

function jpeg(data){
  return data.length<=maxBytes&&data[0]===255&&data[1]===216&&data[2]===255&&data.at(-2)===255&&data.at(-1)===217;
}

function candidate({title,imageinfo},subject){
  const info=imageinfo?.[0];
  const url=typeof info?.thumburl==='string'?info.thumburl.split('?')[0]:'';
  if(info?.mime!=='image/jpeg'||typeof title!=='string'||!/^File:[^\x00-\x1f/\\]{1,220}\.jpe?g$/iu.test(title)||
     /(?:\bai\b|generated|illustration|drawing|rendering|midjourney|stable.diffusion|dall.e)/i.test(title.replaceAll('_',' '))||
     !/^https:\/\/(?:upload|thumb)\.wikimedia\.org\/wikipedia\/commons\/thumb\/[a-f0-9]\/[a-f0-9]{2}\/[^/?#\\]+\/\d+px-[^/?#\\]+\.jpe?g$/i.test(url))return;
  const name=title.slice(5).replaceAll(' ','_');
  if(decodeURIComponent(url.split('/').at(-2))!==name)return;
  const caption=(subject?subject+' · ':'')+'Пример · Wikimedia Commons\nhttps://commons.wikimedia.org/wiki/File:'+encodeURIComponent(name);
  if(caption.length<=1024)return {url,caption};
}

export async function illustrate({label,name,count,generate},current,request=fetch,key=process.env.PANTHEON_IMAGE_API_KEY){
  const signal=AbortSignal.timeout(generate?90000:20000);
  async function get(url,limit,init){
    if(!await current())throw Error('Expired image request');
    const response=await request(url,{...init,signal,redirect:'error',headers:{'User-Agent':'Pantheon/1.0 (https://github.com/begenchgeldiyev/pantheon)',...init?.headers}});
    if(!init&&limit===maxBytes&&response.headers.get('content-type')?.split(';')[0]!=='image/jpeg')throw Error('Expected JPEG');
    return read(response,limit);
  }
  try{
    if(generate){
      if(!key)return [];
      const raw=await get('https://api.openai.com/v1/images/generations',8*1024**2,{
        method:'POST',headers:{Authorization:`Bearer ${key}`,'Content-Type':'application/json'},
        body:JSON.stringify({model:'gpt-image-1',prompt:`Illustration: ${label}`,n:1,output_format:'jpeg'})});
      const data=Buffer.from(JSON.parse(raw).data[0].b64_json,'base64');
      return jpeg(data)&&await current()?[{data,caption:'Создано ИИ'}]:[];
    }
    const query=new URLSearchParams({action:'query',format:'json',formatversion:'2',generator:'search',
      gsrnamespace:'6',gsrsearch:`${label} filetype:bitmap`,gsrlimit:'12',prop:'imageinfo',iiprop:'url|mime',iiurlwidth:'1280'});
    const {pages}=JSON.parse(await get('https://commons.wikimedia.org/w/api.php?'+query,256000)).query;
    const photos=[],seen=new Set();
    for(const page of pages.slice(0,12).sort((a,b)=>a.index-b.index)){
      if(!await current())return [];
      if(seen.size>=5||photos.length===count)break;
      try{
        const item=candidate(page,name);
        if(!item||seen.has(item.url))continue;
        seen.add(item.url);
        const data=await get(item.url,maxBytes);
        if(jpeg(data))photos.push({data,caption:item.caption});
      }catch{ /* Skip a broken thumbnail, never follow it elsewhere. */ }
    }
    return await current()?photos:[];
  }catch{return []}
}

// Carry an opaque, short-lived capability across sessions_send. No Telegram
// credentials or destination are serialized, and a restart loses authority.
const transfers=new Map();
// Only Telegram ingress can bind an instruction. Generic reply objects
// and reconstructed provenance carry no calendar authority.
const calendarInputs=new WeakMap();
const telegramId=id=>Number.isSafeInteger(id)&&id>0;
function originalPrivate(message,chat){
  return message?.chat?.type==='private' && message.chat.id===chat && telegramId(message.message_id) &&
    !Object.keys(message).some(key=>key.startsWith('forward_')) &&
    !['is_automatic_forward','via_bot','edit_date','external_reply','quote','reply_to_story','sender_chat',
      'business_connection_id','sender_business_bot','message_thread_id','direct_messages_topic','is_topic_message',
      'media_group_id','photo','caption','document','audio','video','sticker'].some(key=>message[key]!==undefined);
}

function botQuestion(message,chat,botId){
  return telegramId(botId) && originalPrivate(message,chat) && message.from?.id===botId &&
    message.from.is_bot===true && typeof message.text==='string' && !!message.text.trim() && !message.voice;
}

function answerOrRefusal(word){
  return /^(?:да|нет|не|отбой|стоп|передумал[аи]?|отказываюсь|забудь|пропусти|подожди|хотя|лучше)$/iu.test(word) ||
    /^(?:стой|отставить|против|запрещаю)$/iu.test(word) ||
    /^(?:оставь|согласен|согласна|ответ|цитата|reply)$/iu.test(word);
}

// A named time grants only the matching edit. Keep its constraints separate
// from ordinary commands and never treat a correction as a new request.
function namedSchedule(text){
  const line=text.trim();
  const range=/^с[ \t]+(\d{4})[ \t]*до[ \t]*(\d{4})[ \t]+([а-яё]{2,64})$/iu.exec(line);
  const until=/^(нет,[ \t]+)?([а-яё]{2,64})[ \t]+до[ \t]+(\d{4})$/iu.exec(line);
  if(!range&&!until)return;
  const title=range?range[3]:until[2];
  if(answerOrRefusal(title)||/^(?:отмен|удали)|^(?:хорошо|ладно|давай|потом|позже|пожалуйста|надо|нельзя|разрешаю|подтверждаю|пересечение)$/iu.test(title))return;
  const clock=value=>/^(?:[01]\d|2[0-3])[0-5]\d$/u.test(value)?value.slice(0,2)+':'+value.slice(2):undefined;
  const end=clock(range?range[2]:until[3]);
  if(!end)return;
  if(!range)return Object.freeze({title,end,...until[1]&&{correction:true}});
  const start=clock(range[1]);
  if(start&&start<end)return Object.freeze({title,start,end});
}

function newCalendarRequest(text){
  // Recognize a request independently of any proposed item. A copy of the
  // question (even without an answer) must never supply its own authority.
  const command=/^(?:добавь|запланируй|создай|поставь|внеси|запиши|перенеси|сдвинь|сократи|продли|измени|отмени|удали)$/iu;
  const subject=/^(?:встречу|событие|созвон|календар[ье]|проект[ауе]?)$/iu;
  const quote=/«[^«»\r\n]+»|“[^“”\r\n]+”|„[^„“\r\n]+“|"[^"\r\n]+"|‘[^‘’\r\n]+’|'[^'\r\n]+'/gu;
  const line=text.trim();
  if(/[\r\n\u0085\u2028\u2029]/u.test(line))return false;
  const words=line.replace(quote,(span,index,body)=>{
    const before=/(\p{L}+)[ \t]+$/u.exec(body.slice(0,index))?.[1];
    if(/^[\p{L}\p{N}]/u.test(body.slice(index+span.length)))return span;
    return command.test(before)||subject.test(before)||/^(?:названием|над)$/iu.test(before)?'название':span;
  });
  // Only one sentence can grant permission. Ignore punctuation in named
  // titles and numeric dates, then reject any remaining sentence boundary.
  const sentence=words.replace(/[.!]+$/u,'');
  const plain=sentence.replace(/\b\d{1,2}\.\d{1,2}(?:\.\d{2}(?:\d{2})?)?\b/gu,'0')
    .replace(/(?<=\d)[ \t]*[-–—][ \t]*(?=\d)|(?<=\p{L})-(?=\p{L})/gu,' ');
  if (/[^\p{L}\p{N} \t,:\[\]]|\[(?:reply|ответ)|(?<!\d):|:(?!\d)/iu.test(plain))return false;
  const request=sentence.replace(/^(?:(?:гермес|зевс|пожалуйста)[,\s]+)+/iu,'');
  // A correction or refusal overrides every cue, including a leading time.
  // «Отмени» and «Удали» can themselves start a direct deletion request.
  const tokens=request.match(/[\p{L}\p{N}]+/gu)??[];
  if(tokens.some((word,index)=>answerOrRefusal(word) ||
    (index>0 && /^(?:отмен|удали)/iu.test(word))))return false;
  // Even an imperative can just be an answer («Добавь всё равно»). Require
  // an event, calendar, project or time cue in the owner's own words.
  const [verb,...args]=request.split(/[,\s.]+/u);
  if(command.test(verb)||/^(?:запомни|отмечай)$/iu.test(verb)){
    const cue=word=>subject.test(word)||/^(?:название|правило|метку|\[\p{L}+\])$/iu.test(word) ||
      /^(?:\d{1,4}(?::\d\d)?(?:[–—-]\d{1,4}(?::\d\d)?)?|сегодня|завтра|послезавтра|полчаса|часа?|минут)$/iu.test(word);
    // A trailing aside cannot borrow the first clause's calendar cue.
    // Keep compound actions, time details, project rules and courtesy.
    return args.some(cue) && request.split(',').slice(1).every(part=>{
      const clause=part.trim();
      if(/^пожалуйста$/iu.test(clause))return true;
      const [head,...rest]=clause.replace(/^(?:[иа]\s+)?(?:(?:потом|затем)\s+)?/iu,'').split(/[\s.]+/u);
      return cue(head) || (command.test(head)||/^(?:в|на|с|до|к|у|для|над|ставь|отмечай)$/iu.test(head)) &&
        rest.some(cue);
    });
  }
  // Match the whole shorthand. Only a range can name a project, with
  // multi-word names already masked above as a single title.
  const time=request.replace(/,?\s+пожалуйста$/iu,'');
  return /^до\s+\d{1,4}(?::\d\d)?$/iu.test(time) ||
    /^с\s+\d{1,4}(?::\d\d)?\s+до\s+\d{1,4}(?::\d\d)?(?:\s+работа\s+над\s+[\p{L}\p{N}-]+)?$/iu.test(time) ||
    /^(?:на полчаса (?:меньше|больше)|только сегодня это (?:личное|рабочее)|теперь всегда отмечай так)$/iu.test(request);
}

// A recurring request can be shorthand and can end in a second sentence
// about holidays. Match the entire instruction separately from ordinary
// commands so neither the extra sentence nor a weekday grants general access.
const weekdays={понедельник:'MO',вторник:'TU',среду:'WE',четверг:'TH',пятницу:'FR',субботу:'SA',воскресенье:'SU'};
function weeklyInterval(rule){
  const hours=/ (?:[-–—] )?(?:с |в )?\d{1,2}(?::\d\d)?(?: до | ?[-–—] ?)\d{1,2}(?::\d\d)?$/u;
  if(!hours.test(rule))return false;
  const days=rule.replace(hours,'');
  if(days.startsWith('по '))return days.slice(3).split(' и ').every(day=>
    /^(?:понедельникам|вторникам|средам|четвергам|пятницам|субботам|воскресеньям|будням)$/u.test(day));
  const single=/^кажд(?:ый|ую|ое) (\p{L}+)$/u.exec(days);
  const range=/^со? (?:понедельника|вторника|среды|четверга|пятницы|субботы|воскресенья) по (\p{L}+)$/u.exec(days);
  return Object.hasOwn(weekdays,(single??range)?.[1]);
}

function seriesRequest(text){
  const line=text.trim().toLowerCase().replaceAll('ё','е').replace(/[ \t]+/gu,' ')
    .replace(/^(?:(?:гермес|зевс|пожалуйста)[, ]+)+/u,'').replace(/[.!]+$/u,'').replace(/,? пожалуйста$/u,'');
  const cancel=/^(?:отмени|удали) (?:только )?(.+)$/u.exec(line);
  if(cancel){
    const target=cancel[1].replace(/^(?:созвон|встречу|звонок) (?:только )?(?:в |на )?/u,'');
    const next=/^(?:ближайш|следующ)(?:ий|ую|ее) (?:(?:созвон|встречу|звонок) (?:во? |на ))?(\p{L}+)$/u.exec(target);
    if(next&&Object.hasOwn(weekdays,next[1]))return {cancelWeekday:weekdays[next[1]]};
    return;
  }

  const source=/[.,;]? (?:ориентируйся на|по|согласно) (?:российск(?:ий|ому) )?производственн(?:ый|ому) календар(?:ь|ю)(?: рф| россии)?$/u;
  const holidays=/[.,;]? (?:праздники (?:пропусти|пропускай|исключи)|(?:пропусти|пропускай|исключи) праздники|без праздников)$/u;
  const request=line.replace(source,'').replace(holidays,'')
    .replace(/^(?:добавь|запланируй|создай|поставь|назначь|внеси) (?:в календарь )?/u,'');
  const period=/(?:^| )(?:до|по) (?:(?:конца|\d{1,2}) (?:января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)(?: \d{4}(?: года)?)?|\d{1,2}\.\d{1,2}(?:\.\d{4})?)(?= |$)/u;
  const meeting=/(?:^| )(?:созвоны?|встреч[ауи]|звонок|звонки|планерк[ауи])(?= |,|$)/u;
  if(!period.test(request)||!meeting.test(request))return;
  const rules=request.replace(period,'').replace(meeting,'').trim().split(/(?:[,;] *| и (?=по |со? |кажд))(?:а )?/u);
  if(rules.every(weeklyInterval))return {canSchedule:true};
}

function calendarInput(message,account,botId,transcript,api,registerQuestion){
  const chat=message.chat.id, id=message.message_id;
  if(!originalPrivate(message,chat)||typeof account!=='string'||!account.trim())return;
  const voice=message.voice!==undefined;
  if(voice && (message.text!==undefined||!message.voice?.file_id))return;
  const text=voice?transcript:message.text;
  if(typeof text!=='string'||!text.trim()||message.entities?.some(e=>
    ['blockquote','expandable_blockquote','pre','code'].includes(e.type)))return;
  const reply=message.reply_to_message;
  const telegram={account,chat:String(chat)};
  if(reply!==undefined){
    if(!originalPrivate(reply,chat)||reply.message_id===id)return;
    if(botQuestion(reply,chat,botId)){
      telegram.replyTo=String(reply.message_id);
      telegram.question=reply.text;
    }else if(reply.from?.is_bot!==false||reply.from.id!==chat)return;
  }
  const affirmative=/^да(?:(?:[,.!]\s*|\s+)оставь\s+пересечение)?[.!]*$/iu.test(text.trim());
  const series=!voice&&reply===undefined&&seriesRequest(text);
  const individual=!voice&&!telegram.replyTo&&!series;
  const canPrepare=individual&&newCalendarRequest(text);
  const scheduleHint=individual&&!canPrepare?namedSchedule(text):undefined;
  // A named meeting can also be a standalone event. Bare weekday shorthand
  // has no ordinary calendar cue and remains exclusive to the managed path.
  const canAskDelete=series?.cancelWeekday&&newCalendarRequest(text);
  const instruction=Object.freeze({owner:String(chat),request:String(id),telegram:Object.freeze(telegram),
    affirmative,canPrepare,scheduleHint,canAskDelete,unboundReply:reply!==undefined&&!telegram.replyTo,...series});
  if((canPrepare||scheduleHint||canAskDelete||instruction.canSchedule)&&telegramId(botId)&&typeof api?.sendMessage==='function'){
    registerQuestion?.(instruction,async question=>{
      const sent=await api.sendMessage(chat,question,{reply_parameters:{message_id:id,allow_sending_without_reply:false}});
      const anchor=sent?.reply_to_message;
      if(botQuestion(sent,chat,botId)&&sent.message_id!==id&&sent.text===question&&
         anchor?.message_id===id && (!anchor.chat||anchor.chat.id===chat&&anchor.chat.type==='private') &&
         (!anchor.from||anchor.from.id===chat&&anchor.from.is_bot===false) &&
         (anchor.text===undefined||anchor.text===text))return String(sent.message_id);
    });
  }
  return {text,instruction};
}

export function telegramReply(message,route,config,api,options={},admitted,original=false,botId,transcript,registerQuestion){
  const {agentId,sessionKey,accountId}=route;
  const chat=message.chat.id;
  const direct=message.chat.type==='private';
  if(agentId==='hestia'||!sessionKey.startsWith(`agent:${agentId}:`)||message.from?.is_bot!==false||
     message.sender_chat||!Number.isSafeInteger(chat)||direct&&message.from.id!==chat||
     !direct&&!['supergroup','group'].includes(message.chat.type))return;
  // Telegram has already admitted this sender. Invalidate the turn on policy
  // changes rather than reconstructing native group/topic overrides here.
  const policy=structuredClone(admitted.channels?.telegram);
  const groups=structuredClone(admitted.accessGroups);
  const current=delegated=>{
    const cfg=config();
    if(!policy||!cfg?.agents?.entries?.[agentId]||!isDeepStrictEqual(policy,cfg.channels?.telegram)||
       !isDeepStrictEqual(groups,cfg.accessGroups)||policy.enabled===false||policy.accounts?.[accountId]?.enabled===false)return false;
    const owner=direct && cfg.commands?.ownerAllowFrom?.includes(`telegram:${chat}`);
    if(delegated&&!owner)return false;
    const bindings=cfg.bindings?.filter(b=>b.match?.channel==='telegram'&&
      (b.match.accountId==='*'||(b.match.accountId?.trim().toLowerCase()||'default')===accountId))??[];
    const exact=bindings.filter(b=>String(b.match.peer?.id)===String(chat));
    if(exact.length)return exact.length===1&&exact[0].agentId===agentId&&exact[0].match.peer.kind===(direct?'direct':'group');
    return owner&&bindings.some(b=>!b.match.peer&&b.agentId===agentId);
  };
  if(!current())return;
  const source=bindReply(message,sessionKey,current,async (photos,live=current)=>{
    const {InputFile}=await import('grammy');
    if(!live())return false;
    const media=photos.map(({data,caption})=>({type:'photo',media:new InputFile(data,'example.jpg'),caption}));
    const rows=media.length===1?[await api.sendPhoto(chat,media[0].media,{...options,caption:media[0].caption})]:
      await api.sendMediaGroup(chat,media,options);
    return rows.length===media.length&&rows.every(row=>row.chat?.id===chat&&row.photo?.length&&row.message_id>0&&
      (options.direct_messages_topic_id!=null?row.direct_messages_topic?.topic_id===options.direct_messages_topic_id:
        (row.message_thread_id??1)===(options.message_thread_id??1)));
  });
  const soleOwner=cfg=>Array.isArray(cfg?.commands?.ownerAllowFrom)&&cfg.commands.ownerAllowFrom.length===1&&
    cfg.commands.ownerAllowFrom[0]===`telegram:${chat}`;
  if(original && direct && chat>0 && sessionKey==='agent:zeus:main' && soleOwner(admitted)){
    const input=calendarInput(message,accountId,botId,transcript,api,registerQuestion);
    // Snapshot the admitted words and Reply. Telegram objects can change later.
    if(input)calendarInputs.set(source,{text:input.text,current:()=>{
      const live=config();
      if(live?.agents?.entries?.main && soleOwner(live) && source.current(true))return input.instruction;
    }});
  }
  return source;
}

export function bindReply(message,session,current,send){
  const expires=Date.now()+600000;
  return {message,session,send,current:delegated=>Date.now()<expires&&current(delegated),used:false};
}

export function delegateReply(source,session,forwardedText){
  if(source?.session!=='agent:zeus:main'||source.message.chat.type!=='private'||!source.current(true)||source.used||
     !['agent:main:main','agent:seneca:main'].includes(session))return;
  const id=randomUUID();
  const admitted=calendarInputs.get(source);
  transfers.set(id,{session,source,instruction:admitted && admitted.text===forwardedText?admitted.current:undefined});
  setTimeout(()=>transfers.delete(id),600000).unref();
  return id;
}

function delegatedTicket({inputProvenance:p,sessionKey}){
  const ticket=transfers.get(p?.imageReplyId);
  if(ticket && ticket.session===sessionKey && p.kind==='inter_session' && p.sourceSessionKey==='agent:zeus:main' &&
     p.sourceTool==='sessions_send' && p.sourceChannel==='telegram')return ticket;
}

export function calendarInstruction(turn){
  const p=turn.inputProvenance;
  if(turn.sessionKey!=='agent:main:main'||(turn.agentId && turn.agentId!=='main')||
     p?.sourceRole==='subagent'||p?.sourcePromptPrefix!==undefined||p?.sourceSummary!==undefined||
     p?.telegramInstructionId!==undefined)return;
  return delegatedTicket(turn)?.instruction?.();
}

// A new input in the same attempt cannot reuse the previous owner's request ID.
export function invalidateCalendarInstruction(turn){
  const ticket=delegatedTicket(turn);
  if(ticket)ticket.instruction=undefined;
  if(turn.pantheonImageReply)calendarInputs.delete(turn.pantheonImageReply);
}

function sourceFor(turn){
  const {inputProvenance:p,sessionKey}=turn;
  let source=turn.pantheonImageReply;
  const delegated=p?.kind==='inter_session';
  if(delegated)source=delegatedTicket(turn)?.source;
  else if(p&&p.kind!=='external_user'||source?.session!==sessionKey)return;
  if(!source||!source.current(delegated))return;
  return source;
}

export function issueTool(turn){
  const source=sourceFor(turn);
  if(!source?.issue||source.session!=='agent:zeus:main'||!source.current(true))return;
  return {name:'request_issue',label:'Задача для Pantheon',
    description:'Попроси Зевса создать GitHub Issue в begenchgeldiyev/pantheon по явной команде владельца. Текст берётся из текущего сообщения. При created ответь номером и ссылкой url. При clarify попроси повторить команду с публичным описанием. При unknown сообщи о неопределённом результате. Не повторяй запрос.',
    parameters:{type:'object',properties:{},additionalProperties:false},
    async execute(_,args,signal){
      const live=()=>!signal?.aborted&&source.current(true);
      const result=args&&Object.getPrototypeOf(args)===Object.prototype&&!Object.keys(args).length&&live()?
        await source.issue(live,signal):{status:'denied'};
      return {content:[{type:'text',text:JSON.stringify(result)}],details:result};
    }};
}

export function replyTool(turn,lookup=illustrate){
  const source=sourceFor(turn);
  const delegated=turn.inputProvenance?.kind==='inter_session';
  if(!source||source.used)return;
  const result=status=>({content:[{type:'text',text:JSON.stringify({status})}],
    details:{status,...status==='unknown'&&delegated&&{ownerHandoff:true}}});
  return {name:'image_reply',label:'Фото в ответ',
    description:'Отправь фото из Wikimedia Commons в текущий чат по просьбе или когда полезна иллюстрация. subject — короткое общедоступное название объекта без личных данных. generate:true только по прямой просьбе нарисовать. После accepted заверши NO_REPLY, при unavailable объясни кратко, при unknown не повторяй.',
    parameters:{type:'object',additionalProperties:false,required:['subject'],properties:{subject:{type:'string'},count:{type:'integer',minimum:1,maximum:3},generate:{type:'boolean'}}},
    async execute(_,args,signal){
      const input=imageRequest(args,source.message);
      const live=()=>!signal?.aborted&&source.current(delegated);
      if(!input||source.used||!live())return result('denied');
      source.used=true;
      const photos=await lookup(input,live);
      if(!photos.length||!live())return result('unavailable');
      try{return result(await source.send(photos,live)?'accepted':'unknown')}catch{return result('unknown')}
    }};
}
