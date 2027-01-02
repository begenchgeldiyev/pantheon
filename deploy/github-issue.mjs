import {createHash,randomUUID} from 'node:crypto';
import {closeSync,constants,fstatSync,fsyncSync,lstatSync,mkdirSync,openSync,readFileSync,renameSync,writeFileSync} from 'node:fs';
import {dirname,isAbsolute,join} from 'node:path';

const repo='begenchgeldiyev/pantheon';
const command=/^(?:(?:зевс|гермес|сенека|гестия|zeus|hermes|seneca|hestia)[, ]+\s*)?(?:(?:пожалуйста|please)[, ]+\s*)?(?:(?:заведи|создай|открой|оформи|добавь|зарегистрируй|create|open|file)\s+(?:an?\s+)?(?:github[ -])?(?:issue|ишью|иссу)|\/issue)(?=$|[\s:,.!—-])[\s:,.!—-]*/iu;
const pending=new Map();
const denied={status:'denied'};
const unknown={status:'unknown'};
const clarify={status:'clarify'};
const unavailable={status:'unavailable'};

// Only the current command can supply text. In particular the agent cannot
// attach its conversation, a quoted example or an alternative destination.
function taskFor(message){
  if(typeof message?.text!=='string'||message.from?.is_bot!==false||
     !Number.isSafeInteger(message.from.id)||message.from.id<=0||
     !Number.isSafeInteger(message.message_id)||message.message_id<=0||
     !Number.isSafeInteger(message.chat?.id)||Object.keys(message).some(k=>k.startsWith('forward_')||
       ['sender_chat','via_bot','edit_date','business_connection_id','is_automatic_forward'].includes(k))||
     message.entities?.some(e=>['blockquote','expandable_blockquote','pre','code','text_link'].includes(e.type)))return;
  const text=message.text.trim();
  if(command.test(text))return text.replace(command,'').trim().replace(/\s+/gu,' ');
}

function publishable(text,limit){
  return typeof text==='string'&&text.trim().length>=4&&text.length<=limit&&
    !/[\p{Cc}\p{Cf}@<>\\]|(?:https?|file):|www\.|\b(?:github_pat_|gh[pousr]_|sk-|bearer\b)|(?:\d[\s()+-]*){6}|[\w-]{32,}|парол|секрет|токен|password|api[_ -]?key/iu.test(text);
}

function privateText(path){
  const fd=openSync(path,constants.O_RDONLY|constants.O_NOFOLLOW|constants.O_NONBLOCK);
  try{
    const st=fstatSync(fd);
    if(!st.isFile()||st.uid!==process.getuid()||st.nlink!==1||st.mode&0o077||st.size>4096)throw Error('Unsafe file');
    return readFileSync(fd,'utf8').trim();
  }finally{closeSync(fd)}
}

function created(number){
  if(!Number.isSafeInteger(number)||number<1)return unknown;
  return {status:'created',number,url:'https://github.com/'+repo+'/issues/'+number};
}

function previous(file){
  try{
    const record=JSON.parse(privateText(file));
    if(record.status==='created')return created(record.number);
    return record.status==='rejected'?{status:'rejected'}:unknown;
  }catch(error){return error.code==='ENOENT'?undefined:unknown}
}

function persist(file,value,replace=false){
  const path=replace?file+'.'+randomUUID():file;
  const fd=openSync(path,'wx',0o600);
  try{writeFileSync(fd,JSON.stringify(value));fsyncSync(fd)}finally{closeSync(fd)}
  if(replace)renameSync(path,file);
  const dir=openSync(dirname(file),'r');
  try{fsyncSync(dir)}finally{closeSync(dir)}
}

async function submit(post,token,draft,signal){
  const response=await post('https://api.github.com/repos/'+repo+'/issues',{
    method:'POST',redirect:'error',signal,headers:{Accept:'application/vnd.github+json',
      Authorization:'Bearer '+token,'User-Agent':'Pantheon','Content-Type':'application/json'},
    body:JSON.stringify({title:draft.title,body:draft.body}),
  });
  if(response.status!==201){
    await response.body?.cancel();
    return [400,401,403,404,410,422,429].includes(response.status)?{status:'rejected'}:unknown;
  }
  const row=await response.json();
  const result=created(row.number);
  return result.status==='created'&&row.html_url===result.url&&!row.pull_request?result:unknown;
}

// Bind at Telegram admission. The caller supplies only liveness and cancellation
// at execution. The forum additionally verifies its owner, topic and epoch.
export function issueRequest(message,account,live,{
  profileFile=process.env.PANTHEON_PROFILE_FILE,tokenFile=process.env.PANTHEON_GITHUB_TOKEN_FILE,
  draft=async(...args)=>(await import('./pantheon-zeus-research.mjs')).zeusIssueDraft(...args),post=fetch,
}={}){
  const task=taskFor(message);
  if(task===undefined||!account)return;
  const {id:actor}=message.from,{id:chat,type}=message.chat;
  if(!(type==='private'&&actor===chat||type==='supergroup'&&chat<0&&message.chat.is_forum===true))return;
  const authorized=()=>{
    const cfg=live();
    return cfg?.agents?.entries?.zeus&&cfg.commands?.ownerAllowFrom?.includes('telegram:'+actor)?cfg:null;
  };
  if(!authorized())return;
  const key=createHash('sha256').update(JSON.stringify([account,chat,actor,message.message_id])).digest('hex');
  return async(current=()=>true,abort)=>{
    const timeout=AbortSignal.timeout(60000);
    const signal=abort?AbortSignal.any([abort,timeout]):timeout;
    const permitted=async()=>await current()===true&&!abort?.aborted&&!!authorized();
    const active=async()=>await permitted()&&!timeout.aborted;
    async function resultFor(write){
      const result=await write;
      return await permitted()?result:denied;
    }
    try{
      if(!await active())return denied;
      if(!publishable(task,1200)||/^(?:про )?(?:это|этом|этому|этот баг|об этом|this|it)[.!]?$/iu.test(task))return clarify;
      if(!profileFile||!isAbsolute(profileFile))return unavailable;
      const directory=join(dirname(profileFile),'github-issues');
      try{mkdirSync(directory,{mode:0o700})}catch(error){if(error.code!=='EEXIST')throw error}
      const st=lstatSync(directory);
      if(!st.isDirectory()||st.uid!==process.getuid()||st.mode&0o077)return unavailable;
      const file=join(directory,key+'.json');
      if(pending.has(file))return await resultFor(pending.get(file));
      const known=previous(file);
      if(known)return known;
      if(!tokenFile||!isAbsolute(tokenFile))return unavailable;
      const token=privateText(tokenFile);
      if(!/^[a-zA-Z0-9_.-]+$/.test(token))return unavailable;
      const proposal=await draft(task,authorized,active,signal);
      if(!await permitted()||privateText(tokenFile)!==token)return denied;
      if(timeout.aborted)return unavailable;
      if(pending.has(file))return await resultFor(pending.get(file));
      if(!proposal||!publishable(proposal.title,180)||!publishable(proposal.body,2000)||
         Object.keys(proposal).some(k=>k!=='title'&&k!=='body'))return clarify;
      // Exclusive creation elects one writer across sessions and processes.
      // A crash anywhere after this point leaves an uncertain, non-retryable attempt.
      try{persist(file,unknown)}catch(error){
        if(error.code==='EEXIST')return previous(file)??unknown;
        throw error;
      }
      const write=submit(post,token,proposal,signal).then(result=>{
        if(result!==unknown)persist(file,result,true);
        return result;
      }).catch(()=>unknown).finally(()=>pending.delete(file));
      pending.set(file,write);
      return await resultFor(write);
    }catch{
      if(!await permitted().catch(()=>false))return denied;
      return unavailable;
    }
  };
}
