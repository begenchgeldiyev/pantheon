import {afterEach,expect,spyOn,test} from 'bun:test';
import * as Module from 'node:module';
import * as images from '../../deploy/image-reply.mjs';
import {Bridge,type Settings} from './bridge.ts';
import {start} from './index.ts';
import {Providers} from './providers.ts';

const settings:Settings={account:'test',forum:'-100111',bot:'33',pair:['11','22'],terms:{tea:'чай'},
  topics:{general:'General'},watchRules:[]};
const dishes=[
  ['shrimp_pasta','паста с креветками','shrimp pasta'],['chicken_teriyaki','курица терияки с рисом','chicken teriyaki with rice'],
  ['shawarma','домашняя шаурма','shawarma'],['pizza','пицца','pizza'],['pilaf','плов','pilaf'],['omelette','омлет','omelette'],
];
const jpeg=(index:number)=>Buffer.from([255,216,255,224,index,255,217]);
const links='Сами фотографии прикрепить не получилось. Нажмите на название блюда.\nПаста с креветками\n'+
  'https://yandex.ru/images/search?text=pasta\nhttps://yandex.ru/images/search?text=rice';
const bare='Дай фотографии';
const hook=(key:string)=>Reflect.get(globalThis,Symbol.for('pantheon.'+key));
let gateway:Awaited<ReturnType<typeof start>>;
afterEach(()=>gateway?.stop());

async function fixture(missing:number[]=[]){
  const queries:string[]=[],unexpected:string[]=[];
  async function commons(url:string){
    const u=new URL(url);
    if(u.hostname==='commons.wikimedia.org'){
      const query=u.searchParams.get('gsrsearch')!;
      queries.push(query);
      const i=dishes.findIndex(([,,label])=>query===label+' filetype:bitmap');
      const name='Example_'+i+'.jpg';
      return Response.json({query:{pages:i<0||missing.includes(i)?[]:[{title:'File:'+name,imageinfo:[{mime:'image/jpeg',
        thumburl:'https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/'+name+'/1280px-'+name}]}]}});
    }
    if(u.hostname==='upload.wikimedia.org')return new Response(jpeg(Number(url.match(/Example_(\d+)/)![1])),{headers:{'Content-Type':'image/jpeg'}});
    unexpected.push(url);
    throw Error('Unexpected image request');
  }
  const sent:{method:string;body:any}[]=[];
  const provider=new Providers(settings,{telegram:'33:fixture',service:'https://127.0.0.1:8443',token:'a'.repeat(64),
    voice:'v',ca:'-----BEGIN CERTIFICATE-----'},async(url,init)=>{
    const method=url.split('/').at(-1)!;
    const body=init.body instanceof FormData?init.body:JSON.parse(String(init.body));
    sent.push({method,body});
    const row={chat:{id:-100111},message_thread_id:Number(body instanceof FormData?body.get('message_thread_id'):body.message_thread_id),
      message_id:101,photo:[{}]};
    return Response.json({ok:true,result:method==='sendMediaGroup'?JSON.parse(body.get('media')).map((_:unknown,i:number)=>({...row,message_id:101+i})):row});
  },async()=>{throw Error('Unexpected service request')});
  provider.ready=async()=>true;
  provider.check=async()=>({count:3,members:['11','22','33']});
  const grant={...settings,epoch:1,verified:true,ownerPaused:false,membershipPaused:false,calendarEnabled:false};
  const bridge=new Bridge(async({action,source,command})=>{
    if(['setup','observe','grant'].includes(String(action)))return grant;
    if(action==='resolve')return {...source as object,open:true,current:true};
    if(action==='invoke'&&(command as {op:string}).op==='context')return {status:'ok',data:{facts:[]}};
    if(action==='claim')return 'claimed';
    if(['begin','topic','discover','admit','submit','settle'].includes(String(action)))return true;
    throw Error('Unexpected RPC '+action);
  });
  const runs:{sessionKey:string;idempotencyKey:string;message:string;extraSystemPrompt:string}[]=[];
  // Bun cannot resolve the staged relative imports without an installed gateway.
  const noop=async()=>{};
  const staged=Object.assign((name:string)=>{
    if(name.endsWith('/pantheon-telegram-boundary.mjs'))return {scheduledCurrent:()=>false,scheduledAuthority:()=>null};
    if(name==='./pantheon-telegram-reactions.mjs')return {processingReaction:()=>({setQueued:noop,setThinking:noop,setTool:noop,finish:noop})};
    if(name==='./pantheon-image-reply.mjs')return {...images,illustrate:(input:unknown,current:unknown)=>images.illustrate(input,current,commons,'fixture')};
    throw Error('Unexpected gateway import '+name);
  },Module.createRequire(import.meta.url));
  const spy=spyOn(Module,'createRequire').mockReturnValue(staged);
  try{
    gateway=await start({run:async request=>{runs.push(request);return {runId:request.idempotencyKey,sessionKey:request.sessionKey}}},provider,bridge);
  }finally{spy.mockRestore()}

  let id=100;
  const history=new Map<string,{role:string;content:string}[]>();
  async function turn(text:string,reply?:string,call?:object,topic=34){
    sent.length=0;
    await hook('telegram.admission')('test',{update_id:++id,message:{message_id:id,message_thread_id:topic,is_topic_message:true,
      text,date:Math.floor(Date.now()/1000),chat:{id:-100111,type:'supergroup',is_forum:true},from:{id:22,is_bot:false}}},
      async()=>({answer:'Смотрите здесь',sources:[{url:'https://example.org/research'}],untrusted:true}));
    await gateway.idle();
    const {sessionKey,idempotencyKey:runId,message,extraSystemPrompt}=runs.shift()!;
    expect(sessionKey).toEndWith(':topic:'+topic);
    const ctx={agentId:'hestia',sessionKey,runId};
    const past=history.get(sessionKey)??[];
    const user={role:'user',content:[{type:'input_text',text:message}]};
    const body={input:[...past,user]};
    expect(await hook('hestia.payload')(ctx,body)).toBeTrue();
    const request=JSON.parse(user.content[0].text).text;
    if(!call&&reply===undefined){
      // Read the previous assistant list or the tool's ordered question from the projected session.
      const role=request===bare?'assistant':'tool';
      const previous=body.input.findLast(item=>item.role===role)!;
      const list=role==='tool'?JSON.parse(String(previous.content)).data.question:previous.content;
      const catalog=JSON.parse(extraSystemPrompt.split('Дополнительно для photo: ')[1]);
      const keys=Array.from(String(list).matchAll(/^(\d+)[.)] (.+)$/gm),([,,name])=>Object.keys(catalog).find(k=>catalog[k]===name));
      const subjects=request===bare?keys:request.match(/\d+/g).map((n:string)=>keys[Number(n)-1]);
      call={op:'photo',args:{subjects}};
    }
    reply??=links; // Try to append a URL dump even after a successful tool call.
    past.push({role:'user',content:message});
    let result;
    if(call){
      const response=await gateway.tool(ctx)!.execute('fixture',call);
      result=JSON.parse(response.content[0].text);
      past.push({role:'tool',content:response.content[0].text});
    }
    past.push({role:'assistant',content:reply});
    history.set(sessionKey,past);
    await gateway.end({success:true,runId,messages:past},ctx);
    for(const {body} of sent){
      const fields=body instanceof FormData?Object.fromEntries(body):body;
      expect(String(fields.chat_id)).toBe(settings.forum);
      expect(Number(fields.message_thread_id)).toBe(topic);
      expect(JSON.stringify(fields)).not.toMatch(/yandex|example\.org|images\/search/i);
      if(fields.text)expect(fields.text).not.toMatch(/https?:|www\./i);
    }
    expect(unexpected).toEqual([]);
    return result;
  }
  async function suggest(indices:number[],topic=34){
    const list=indices.map((i,n)=>(n+1)+'. '+dishes[i][1]).join('\n');
    await turn('Что на ужин?',list,undefined,topic);
    expect(sent.map(x=>x.body.text)).toEqual([list]);
  }
  async function photos(indices:number[],miss?:RegExp){
    const single=indices.length===1;
    expect(sent.map(x=>x.method)).toEqual([single?'sendPhoto':'sendMediaGroup',...(miss?['sendMessage']:[])]);
    const form:FormData=sent[0].body;
    const media=single?[{type:'photo',media:'attach://photo',caption:form.get('caption')}]:JSON.parse(String(form.get('media')));
    expect(media).toHaveLength(indices.length);
    for(const [n,i] of indices.entries()){
      const {type,media:ref,caption}=media[n];
      expect(type).toBe('photo');
      expect(ref).toStartWith('attach://');
      expect(Buffer.from(await (form.get(ref.slice(9)) as Blob).arrayBuffer())).toEqual(jpeg(i));
      expect(caption.toLowerCase()).toContain(dishes[i][1]);
      expect(caption).toMatch(/пример/iu);
      expect(caption.match(/https?:\/\/\S+/g)).toEqual(['https://commons.wikimedia.org/wiki/File:Example_'+i+'.jpg']);
    }
    if(miss){
      expect(sent[1].body.text).toMatch(miss);
      expect(sent[1].body.text).not.toMatch(/прикрепить не получилось|нажмите|паста с креветками/iu);
    }
  }
  return {turn,suggest,photos,sent,queries};
}

test('dinner list then «Дай фотографии» uploads one Commons example per dish in suggestion order',async()=>{
  const f=await fixture();
  await f.suggest([2,0,1]);
  await f.turn(bare);
  await f.photos([2,0,1]);
  expect(f.queries).toHaveLength(3);
});

test('four to six dishes ask without lookup, then the same topic’s numbered choice determines the album',async()=>{
  const f=await fixture();
  for(const size of [4,5,6]){
    const choices=dishes.slice(0,size);
    await f.suggest(choices.map((_,i)=>i));
    await f.suggest([5,3],78);
    const result=await f.turn(bare);
    expect(result.status).toBe('clarify');
    expect(f.queries).toEqual([]);
    const question=result.data.question;
    expect(f.sent.map(x=>x.body.text)).toEqual([question]);
    expect(question).toMatch(/1[–-]3.*\?.*назван.*номер/iu);
    expect(question.split('\n').slice(1)).toEqual(choices.map(([,name],i)=>(i+1)+'. '+name));
  }
  await f.suggest([3,5],78);
  await f.turn('5 и 2');
  await f.photos([4,1]);
  expect(f.queries).toHaveLength(2);
});

test('one dish gets a photo, partial misses name the missing dish, total miss stays short',async()=>{
  const f=await fixture([1,2]);
  await f.suggest([0]);
  await f.turn(bare);
  await f.photos([0]);
  await f.suggest([0,1,4]);
  await f.turn(bare);
  await f.photos([0,4],/не нашла.*курица терияки с рисом/iu);
  await f.suggest([1,2]);
  await f.turn(bare);
  expect(f.sent.map(x=>x.body.text)).toEqual(['Не нашла подходящего фото.']);
  expect(f.queries).toHaveLength(6);
});

test('invalid, skipped and search calls cannot turn a photo follow-up into model links or citations',async()=>{
  const f=await fixture();
  const subjects=['pizza'];
  const fallback=[expect.stringMatching(/фото.*\?|не нашла.*фото/iu)];
  expect(images.imageRequest({subjects},{text:bare})).toBeUndefined();
  for(const args of [{subjects:'pizza'},{subjects:[]},{subjects:[null]},{subjects:['pizza','pizza']},{subjects:['pizza','unknown']},{subjects:[...dishes.map(d=>d[0]),'soup']},
      {subjects,count:1},{subjects,generate:false},{subjects,generate:true},{subjects,subject:'pizza'},{subjects,url:'https://example.org'}]){
    expect((await f.turn(bare,links,{op:'photo',args})).status).toBe('denied');
    expect(f.sent.map(x=>x.body.text)).toEqual(fallback);
  }
  await f.turn(bare,'Вот ссылки:\n'+links);
  expect(f.sent.map(x=>x.body.text)).toEqual(fallback);
  await f.turn(bare,links,{op:'search',args:{kind:'food',subjects:['tea']}});
  expect(f.sent.map(x=>x.body.text)).toEqual(fallback);
  expect(f.queries).toEqual([]);
});
