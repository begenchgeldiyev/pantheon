import {test,expect} from 'bun:test';
import {illustrate,imageRequest,bindReply,replyTool,delegateReply,telegramReply} from '../../deploy/image-reply.mjs';

const jpg=new Uint8Array([255,216,255,224,1,2,255,217]);
const file=(name:string)=>({title:`File:${name}.jpg`,imageinfo:[{mime:'image/jpeg',
  thumburl:`https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/${name}.jpg/1280px-${name}.jpg`} ]});
const dinner={subject:'fried_rice'};
const msg={text:'Скинь фотографию ужина',from:{id:123,is_bot:false},chat:{id:123,type:'private'},message_id:7};
const request=imageRequest(dinner,msg,{});

test('dinner follow-up sends only the vetted dish to Commons and cites the original',async()=>{
  const calls:string[]=[];
  const result=await illustrate(request,async()=>true,async(url:string,options:RequestInit)=>{
    calls.push(url);expect(options.redirect).toBe('error');
    if(calls.length===1)return Response.json({query:{pages:[file('AI-generated'),file('Fried_rice')]}});
    return new Response(jpg,{headers:{'Content-Type':'image/jpeg'}});
  });
  expect(new URL(calls[0]).searchParams.get('gsrsearch')).toContain('fried rice');
  expect(calls[1]).toStartWith('https://upload.wikimedia.org/');
  expect(result).toHaveLength(1);
  expect(result[0].caption).toContain('Пример');
  expect(result[0].caption).toContain('https://commons.wikimedia.org/wiki/File:Fried_rice.jpg');
  expect(JSON.stringify(calls)).not.toContain('ужина');
});

test('Commons thumbnail host and tracking suffix from the egg fried rice response',async()=>{
  const url='https://thumb.wikimedia.org/wikipedia/commons/thumb/f/f0/Fried_rice_with_egg.jpg/1280px-Fried_rice_with_egg.jpg';
  const page=file('Fried rice with egg');
  page.imageinfo[0].thumburl=url+'?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail';
  const calls:string[]=[];
  const photos=await illustrate(request,async()=>true,async(target:string)=>{
    calls.push(target);
    return calls.length===1?Response.json({query:{pages:[page]}}):new Response(jpg,{headers:{'content-type':'image/jpeg'}});
  });
  expect(calls[1]).toBe(url);
  expect(photos[0].caption).toContain('File:Fried_rice_with_egg.jpg');
});

test('untrusted destinations, redirects, invalid media and revocation never produce a picture',async()=>{
  for(const url of ['http://127.0.0.1/','https://upload.wikimedia.org.evil.org/a','file:///etc/passwd']){
    const row=file('Rice');row.imageinfo[0].thumburl=url;
    let n=0;
    expect(await illustrate(request,async()=>true,async()=>{n++;return Response.json({query:{pages:[row]}})})).toEqual([]);
    expect(n).toBe(1);
  }
  for(const response of [new Response('html'),Response.redirect('https://example.org'),new Response('x',{headers:{'Content-Type':'image/jpeg'}})]){
    expect(await illustrate(request,async()=>true,async(url:string)=>url.includes('api.php')?
      Response.json({query:{pages:[file('Rice')]}}):response)).toEqual([]);
  }
  let live=true;
  expect(await illustrate(request,async()=>live,async()=>{expect(live).toBe(true);live=false;return Response.json({query:{pages:[file('Rice')]}})})).toEqual([]);
});

test('no miss or forwarded, negated, historical or quoted request can trigger generation',async()=>{
  const generate={...dinner,generate:true};
  for(const m of [msg,{text:'Не генерируй фото'},{text:'Он сказал: «нарисуй фото»'},
    {text:'Нарисуй рис',entities:[{type:'blockquote',offset:0,length:11}]},
    {caption:'Нарисуй рис',caption_entities:[{type:'expandable_blockquote',offset:0,length:11}]},
    {text:'Нарисуй рис',forward_origin:{}},{text:'Скинь фото',reply_to_message:{text:'Сгенерируй рис'}}])
    expect(imageRequest(generate,m,{})).toBeUndefined();
  for(const args of [{subject:'secret'},{subject:'constructor'},{...dinner,url:'x'},{...dinner,count:4},{...dinner,target:1}])
    expect(imageRequest(args,msg,{})).toBeUndefined();
  let calls=0;
  expect(await illustrate(request,async()=>true,async()=>{calls++;return Response.json({})},'fixture')).toEqual([]);
  expect(calls).toBe(1);
  const explicit=imageRequest(generate,{text:'Сгенерируй фото риса'},{});
  const photos=await illustrate(explicit,async()=>true,async(url:string,init:RequestInit)=>{
    expect(url).toBe('https://api.openai.com/v1/images/generations');
    expect(JSON.parse(String(init.body)).prompt).toContain('fried rice');
    return Response.json({data:[{b64_json:Buffer.from(jpg).toString('base64')}]});
  },'fixture');
  expect(photos[0].caption).toContain('Создано ИИ');
});

test('revoking owner rights invalidates delegated tickets without disabling ordinary DMs',async()=>{
  const sessionKey='agent:zeus:main';
  const cfg={commands:{ownerAllowFrom:['telegram:123']},agents:{entries:{zeus:{}}},channels:{telegram:{allowFrom:['123']}},
    bindings:[{agentId:'zeus',match:{channel:'telegram',peer:{kind:'direct',id:'123'}}}]};
  const source=telegramReply(msg,{agentId:'zeus',sessionKey,accountId:'default'},()=>cfg,{},undefined,cfg);
  const target='agent:seneca:main';
  const turn={sessionKey:target,inputProvenance:{kind:'inter_session',sourceSessionKey:sessionKey,
    sourceTool:'sessions_send',sourceChannel:'telegram',imageReplyId:delegateReply(source,target)}};
  let queries=0;
  const tool=replyTool(turn,async()=>{queries++;return []});
  expect(tool).toBeDefined();
  cfg.commands.ownerAllowFrom=[];
  expect(replyTool(turn)).toBeUndefined();
  expect((await tool.execute('1',{subject:'rice'})).details.status).toBe('denied');
  expect(queries).toBe(0);
  expect(delegateReply(source,target)).toBeUndefined();
  expect(replyTool({sessionKey,pantheonImageReply:source})).toBeDefined();
});

test('a hand-off can use only its own live source and only once',async()=>{
  const sent:any[]=[];
  const session='agent:zeus:main';
  const source=bindReply(msg,session,()=>true,async photos=>{sent.push(photos);return true});
  const token=delegateReply(source,'agent:main:main');
  const provenance={kind:'inter_session',sourceSessionKey:session,sourceTool:'sessions_send',sourceChannel:'telegram',imageReplyId:token};
  const turn={sessionKey:'agent:main:main',inputProvenance:provenance};
  const lookup=async()=>[{caption:'example',data:jpg}];
  expect(replyTool({...turn,sessionKey:'agent:seneca:main'},lookup)).toBeUndefined();
  expect(replyTool({...turn,inputProvenance:{...provenance,sourceTool:'other'}},lookup)).toBeUndefined();
  const tool=replyTool(turn,lookup);
  await tool.execute('1',{subject:'fried rice',target:'123'});
  expect(sent).toHaveLength(0);
  await Promise.all([tool.execute('2',{subject:'fried rice'}),tool.execute('3',{subject:'fried rice'})]);
  expect(sent).toHaveLength(1);
  const uncertain=bindReply(msg,session,()=>true,async()=>{throw Error('timeout')});
  const imageReplyId=delegateReply(uncertain,turn.sessionKey);
  const retry=replyTool({...turn,inputProvenance:{...provenance,imageReplyId}},lookup);
  expect((await retry.execute('4',{subject:'rice'})).details).toEqual({status:'unknown',ownerHandoff:true});
  expect((await retry.execute('5',{subject:'rice'})).details.status).toBe('denied');
});

test('only Zeus and the addressed specialist can request an issue for this owner message',async()=>{
  const {issueTool}=await import('../../deploy/image-reply.mjs');
  const sessionKey='agent:zeus:main';
  let live=true,calls=0;
  const source=bindReply(msg,sessionKey,()=>live,async()=>false);
  source.issue=async()=>{calls++;return {status:'created',number:1}};
  const direct={sessionKey,pantheonImageReply:source};
  expect(issueTool(direct)).toBeDefined();
  expect(issueTool({...direct,sessionKey:'agent:other:main'})).toBeUndefined();
  expect(issueTool({...direct,inputProvenance:{kind:'internal_system'}})).toBeUndefined();
  for(const target of ['agent:main:main','agent:seneca:main']){
    const turn={sessionKey:target,inputProvenance:{kind:'inter_session',sourceSessionKey:sessionKey,
      sourceChannel:'telegram',sourceTool:'sessions_send',imageReplyId:delegateReply(source,target)}};
    const tool=issueTool(turn);
    expect(tool).toBeDefined();
    expect(issueTool({...turn,sessionKey:'agent:hestia:main'})).toBeUndefined();
    expect(issueTool({...turn,inputProvenance:{...turn.inputProvenance,sourceChannel:'other'}})).toBeUndefined();
    expect((await tool.execute('1',{title:'external'})).details.status).toBe('denied');
    expect((await tool.execute('2',{})).details.status).toBe('created');
    live=false;
    expect((await tool.execute('3',{})).details.status).toBe('denied');
    live=true;
  }
  expect(calls).toBe(2);
});
