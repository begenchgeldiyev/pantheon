import {randomUUID} from 'node:crypto';
import {isDeepStrictEqual} from 'node:util';

// Only reviewed public labels may leave the shared forum. The model picks a
// key, never a URL, a filename, a transcript excerpt or a Telegram recipient.
export const meals={fried_rice:'egg fried rice',pasta:'pasta',carbonara:'spaghetti carbonara',
  chicken_rice:'chicken with rice',baked_chicken:'roast chicken',salmon:'grilled salmon',
  omelette:'omelette',pizza:'pizza',pilaf:'pilaf',borsch:'borscht',soup:'soup',
  buckwheat:'buckwheat porridge',salad:'vegetable salad',pancakes:'pancakes',dumplings:'pelmeni'};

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
  const label=terms===undefined?subject:Object.hasOwn(terms,subject)?terms[subject]:Object.hasOwn(meals,subject)?meals[subject]:null;
  if(typeof label!=='string'||!/^\p{L}[\p{L}\p{M}0-9 '-]{0,79}$/u.test(label))return;
  return {label,count,generate};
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

function candidate({title,imageinfo}){
  const info=imageinfo?.[0];
  const url=typeof info?.thumburl==='string'?info.thumburl.split('?')[0]:'';
  if(info?.mime!=='image/jpeg'||typeof title!=='string'||!/^File:[^\x00-\x1f/\\]{1,220}\.jpe?g$/iu.test(title)||
     /(?:\bai\b|generated|illustration|drawing|rendering|midjourney|stable.diffusion|dall.e)/i.test(title.replaceAll('_',' '))||
     !/^https:\/\/(?:upload|thumb)\.wikimedia\.org\/wikipedia\/commons\/thumb\/[a-f0-9]\/[a-f0-9]{2}\/[^/?#\\]+\/\d+px-[^/?#\\]+\.jpe?g$/i.test(url))return;
  const name=title.slice(5).replaceAll(' ','_');
  if(decodeURIComponent(url.split('/').at(-2))!==name)return;
  const caption='Пример · Wikimedia Commons\nhttps://commons.wikimedia.org/wiki/File:'+encodeURIComponent(name);
  if(caption.length<=1024)return {url,caption};
}

export async function illustrate({label,count,generate},current,request=fetch,key=process.env.PANTHEON_IMAGE_API_KEY){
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
        const item=candidate(page);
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
export function telegramReply(message,route,config,api,options={},admitted){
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
  return bindReply(message,sessionKey,current,async (photos,live=current)=>{
    const {InputFile}=await import('grammy');
    if(!live())return false;
    const media=photos.map(({data,caption})=>({type:'photo',media:new InputFile(data,'example.jpg'),caption}));
    const rows=media.length===1?[await api.sendPhoto(chat,media[0].media,{...options,caption:media[0].caption})]:
      await api.sendMediaGroup(chat,media,options);
    return rows.length===media.length&&rows.every(row=>row.chat?.id===chat&&row.photo?.length&&row.message_id>0&&
      (options.direct_messages_topic_id!=null?row.direct_messages_topic?.topic_id===options.direct_messages_topic_id:
        (row.message_thread_id??1)===(options.message_thread_id??1)));
  });
}

export function bindReply(message,session,current,send){
  const expires=Date.now()+600000;
  return {message,session,send,current:delegated=>Date.now()<expires&&current(delegated),used:false};
}

export function delegateReply(source,session){
  if(source?.session!=='agent:zeus:main'||source.message.chat.type!=='private'||!source.current(true)||source.used||
     !['agent:main:main','agent:seneca:main'].includes(session))return;
  const id=randomUUID();
  transfers.set(id,{session,source});
  setTimeout(()=>transfers.delete(id),600000).unref();
  return id;
}

function sourceFor(turn){
  const {inputProvenance:p,sessionKey}=turn;
  let source=turn.pantheonImageReply;
  const delegated=p?.kind==='inter_session';
  if(delegated){
    const ticket=transfers.get(p.imageReplyId);
    if(!ticket||ticket.session!==sessionKey||p.sourceSessionKey!=='agent:zeus:main'||
       p.sourceTool!=='sessions_send'||p.sourceChannel!=='telegram')return;
    source=ticket.source;
  }else if(p&&p.kind!=='external_user'||source?.session!==sessionKey)return;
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
