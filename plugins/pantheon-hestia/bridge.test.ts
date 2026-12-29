import {test,expect} from 'bun:test';
import {Bridge} from './bridge.ts';

const origin={account:'test',forum:'-100111',actor:'11',message:'23',update:'24',topic:'general',epoch:1};
const turn={origin,sessionKey:'agent:hestia:telegram:group:-100111:topic:1'};
const secrets={telegram:'33:fixture',service:'https://127.0.0.1:8443',token:'a'.repeat(64),voice:'v',ca:'-----BEGIN CERTIFICATE-----\nfixture'};

test('tool cannot choose identity, pass a job, overwrite policy or select a binary',async()=>{
  const bridge=new Bridge(async()=>{throw Error('unexpected RPC')});
  for(const key of ['actor','update','epoch','source','helper','sessionKey','item','path','topic','capability']) {
    expect(await bridge.invoke(turn,'reminder.list',{[key]:'11'})).toEqual({status:'denied',data:{}});
  }
  expect((await bridge.invoke({...turn},'reminder.list',{})).status).toBe('denied');
  for(const op of ['configure','controls','settle','send','__proto__','exec'])
    expect((await bridge.invoke(turn,op as never,{})).status).toBe('denied');
});

test('missing dependency blocks activation before publishing admission',async()=>{
  const {start}=await import('./index.ts');
  await expect(start({} as never,{} as never)).rejects.toThrow();
  expect(Reflect.get(globalThis,Symbol.for('pantheon.telegram.admission'))).toBeUndefined();
});

test('Telegram adapter verifies all three identities and preserves explicit topic on outbound requests',async()=>{
  const {Providers}=await import('./providers.ts');
  const calls:any[]=[];
  const settings={account:'test',forum:'-100111',bot:'33',pair:['11','22'] as [string,string],terms:{tea:'чай'},topics:{general:'General'},watchRules:[]};
  const fetcher=async(url:string,options:any)=>{
    const body=JSON.parse(options.body);calls.push({url,body});
    const value=url.endsWith('getChatMemberCount')?3:url.endsWith('getChatMember')?
      {status:body.user_id===33?'administrator':'member',user:{id:body.user_id,is_bot:body.user_id===33}}:
      {message_id:4,chat:{id:-100111},message_thread_id:34};
    return Response.json({ok:true,result:value});
  };
  const p=new Providers(settings,secrets,fetcher);
  expect((await p.check()).members.sort()).toEqual(['11','22','33']);
  expect(await p.send({...settings,topic:'34'},{kind:'text',text:'чай'})).toEqual({sent:4});
  expect(calls.at(-1).body).toEqual({chat_id:'-100111',message_thread_id:34,text:'чай'});
  expect(await p.send({...settings,forum:'-100222',topic:'34'},{kind:'text',text:'чай'})).toBe('failed');
});

test('only public series fields leave for the private service',async()=>{
  const {Providers}=await import('./providers.ts');
  const criteria={kind:'series' as const,subjects:['tea']};
  const rule={subject:'tea',unit:'episode' as const,currency:null,party:0,terms:'regular',host:'www.tvmaze.com',maxAge:300};
  const settings={account:'test',forum:'-100111',bot:'33',pair:['11','22'] as [string,string],terms:{tea:'чай'},topics:{general:'General'},watchRules:[{criteria,rule}]};
  const p=new Providers(settings,secrets,async()=>{throw Error('unexpected fetch')},async(name,body,ca,token)=>{
    expect(name).toBe('observe');expect(ca).toBe(secrets.ca);expect(token).toBe(secrets.token);
    expect(body).toEqual({criteria,rule});
    return {available:false};
  });
  expect(await p.observe(criteria,rule)).toEqual({available:false});
});

test('a short-lived alert is dispatched before waiting for subsequent observations',async()=>{
  const criteria={kind:'series' as const,subjects:['tomsk']};
  const rule={subject:'tomsk',unit:'episode' as const,currency:null,party:0,terms:'regular',host:'www.tvmaze.com',maxAge:60};
  const order:string[]=[];
  const b=new Bridge(async({action,source})=>{
    if(action==='polls')return [1,2,3].map(source=>({source,criteria,rule}));
    if(action==='pollCurrent')return true;
    if(action==='report')return {data:{comparable:true}};
    if(action==='acceptReport')return {data:{queued:source===1}};
  });
  await b.setup({account:'test',forum:'-100111',bot:'33',pair:['11','22'],terms:{tomsk:'Томск'},topics:{general:'General'},watchRules:[{criteria,rule}]});
  await b.poll({observe:async()=>{order.push('poll');if(order.length>1)throw Error('timeout');return {rule};}},
    async()=>{order.push('dispatch');});
  expect(order).toEqual(['poll','dispatch','poll','poll']);
});

test('a price poll cannot use the private service or an unverified answer when research is missing',async()=>{
  const criteria={kind:'flights' as const,subjects:['tomsk']};
  const rule={subject:'tomsk',unit:'flight' as const,currency:'RUB' as const,party:2,terms:'regular',host:'example.org',maxAge:60};
  const seen:unknown[]=[];
  const b=new Bridge(async({action,observation})=>{
    if(action==='polls')return [{source:1,criteria,rule}];
    if(action==='pollCurrent')return true;
    if(action==='report'){seen.push(observation);return {data:{}};}
  });
  await b.setup({account:'test',forum:'-100111',bot:'33',pair:['11','22'],terms:{tomsk:'Томск'},topics:{general:'General'},watchRules:[{criteria,rule}]});
  await b.poll({observe:async()=>{seen.push('leaked');return {rule};}});
  expect(seen).toEqual([{}]);
});

test('real service and Telegram adapters isolate credentials, files and voice, reject missing capabilities',async()=>{
  const {Providers}=await import('./providers.ts');
  const settings={account:'test',forum:'-100111',bot:'33',pair:['11','22'] as [string,string],terms:{tea:'чай'},topics:{general:'General'},watchRules:[]};
  const cap={search:true,historicalRates:true,transcription:true,watchValues:true,observations:[] as string[],voices:[{id:'v',gender:'female',distinct:true}]};
  const quote={date:'2026-01-03',currency:'USD',amount:'88',nominal:1,source:'test'};
  const reactions:unknown[]=[];
  const f=async(url:string,options:RequestInit)=>{
    expect(options.redirect).toBe('error');
    const auth=new Headers(options.headers).get('authorization');
    const method=url.split('/').at(-1)!;
    expect(auth).toBeNull();
    expect(url.startsWith('https://api.telegram.org/')).toBeTrue();
    if(method==='f.jpg')return new Response('photo');
    if(method==='setMessageReaction')reactions.push(JSON.parse(String(options.body)));
    if(method==='sendVoice'){
      const form=options.body as FormData;
      expect(form.get('message_thread_id')).toBe('34');
      expect(await (form.get('voice') as Blob).text()).toBe('OggSdata');
    }
    return Response.json({ok:true,result:({getMe:{id:33,can_read_all_group_messages:true},
      getChat:{id:-100111,is_forum:true,type:'supergroup'},getFile:{file_id:'a',file_path:'photo/f.jpg'},
      sendVoice:{chat:{id:-100111},message_thread_id:34,message_id:7},setMessageReaction:true} as any)[method]});
  };
  const p=new Providers(settings,secrets,f,async(method,data,ca,token)=>{
    expect(ca).toBe(secrets.ca);expect(token).toBe(secrets.token);
    if(method==='rate')expect(data).toEqual({currency:'USD',date:'2026-01-03'});
    if(method==='speech')expect(data).toEqual({text:'чай',voice:'v'});
    return ({capabilities:cap,rate:quote,speech:{audio:btoa('OggSdata')},transcribe:{text:'чай'}} as any)[method];
  });
  expect(await p.ready()).toBeFalse();cap.observations.push('flights','hotel','concert');
  expect(await p.ready()).toBeFalse();cap.observations=['series'];
  expect(await p.ready()).toBeTrue();cap.voices[0].distinct=false;expect(await p.ready()).toBeFalse();
  expect(await p.rate('USD',quote.date)).toEqual(quote);
  expect(await p.read('a')).toBe(btoa('photo'));
  expect(await p.transcribe('YQ==')).toBe('чай');
  expect(await p.send({...origin,topic:'34'},{kind:'voice',ref:'v'},await p.synthesize('чай'))).toEqual({sent:7});
  expect(await p.send(origin,{kind:'reaction',emoji:'👍'})).toBe('sent');
  await p.status(origin,'👀');await p.status(origin,'');
  await p.status({...origin,forum:'-100222'},'😢');
  expect(reactions).toEqual(['👍','👀',''].map(emoji=>({chat_id:'-100111',message_id:23,
    reaction:emoji?[{type:'emoji',emoji}]:[]})));
});
