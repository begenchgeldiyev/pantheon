import {afterEach,expect,test} from 'bun:test';
import {Bridge,type Settings} from './bridge.ts';
import {start} from './index.ts';
import type {Providers} from './providers.ts';
import type {Research} from './research.ts';

const scope={account:'test',forum:'-100111'};
const settings:Settings={...scope,pair:['11','22'],bot:'33',topics:{general:'General',34:'Кино'},
  terms:{tomsk:'Томск'},watchRules:[]};
const open='Подбери что посмотреть завтра вечером';
const refine='Эти не нравятся, давай зарубежное';
const strict='Только в кинотеатре, после 20:00';
const fabricated='В «Маяке» в 23:45, рейтинг 9.8, уже на Netflix, https://evil.org';
const film={kind:'film',subjects:['tomsk']};
const url='https://example.org/listings';
function listing(snippet:string,answer=snippet):Research{
  return async(_,guard)=>guard.citedAnswer({answer,citations:[0]},guard.sourcesFor([
    {title:'Киноафиша',url,snippet},{title:'Лишнее',url:'https://example.org/other',snippet:'Не цитировать'},
  ]));
}

// Exercise the real admission, tool, research and outbound paths. Only the
// helper RPC, native host, research transport and Telegram sink are local fakes.
let gateway:Awaited<ReturnType<typeof start>>;
afterEach(()=>gateway?.stop());
async function fixture(){
  const grant={...scope,pair:settings.pair,bot:'33',epoch:1,verified:true,ownerPaused:false,membershipPaused:false};
  const writes:string[]=[],queries:string[]=[],sent:{target:object;part:{kind:string;text:string}}[]=[];
  const bridge=new Bridge(async({action,source,command}:any)=>{
    switch(action){
      case 'setup':case 'observe':case 'grant':return grant;
      case 'begin':case 'topic':case 'discover':case 'admit':case 'submit':case 'settle':return true;
      case 'resolve':return source.epoch===grant.epoch&&{...scope,topic:source.topic,epoch:grant.epoch,open:true,current:true};
      case 'claim':return 'claimed';
      case 'invoke':
        if(command.op!=='context')writes.push(command.op);
        return {status:'ok',data:{facts:[{...scope,subject:'11',ref:'1',revision:1,kind:'preference',value:'личное-кино-canary'}]}};
      default:throw Error('Unexpected '+action);
    }
  },undefined,{});
  const noop=async()=>{};
  const native=()=>({scheduledCurrent:()=>false,scheduledAuthority:()=>null,meals:{},
    processingReaction:()=>({setQueued:noop,setThinking:noop,setTool:noop,finish:noop})});
  let ctx:{sessionKey:string;runId:string;agentId:string},id=100;
  gateway=await start({run:async r=>ctx={sessionKey:r.sessionKey,runId:r.idempotencyKey,agentId:'hestia'}},
    {settings,ready:async()=>true,check:async()=>({count:3,members:['11','22','33']}),
      send:async(target,part)=>{
        if(part.kind!=='text')throw Error('Unexpected media');
        sent.push({target,part});return 'sent';
      }} as Providers,bridge,undefined,native);

  async function begin(text:string,research:Research=async()=>null,topic=34,actor=11){
    const message=++id;
    const update={update_id:id+100,message:{message_id:id,date:Date.parse('2026-12-30T18:00Z')/1000,
      chat:{id:-100111,type:'supergroup',is_forum:true},from:{id:actor,is_bot:false},text,
      ...(topic===1?{}:{message_thread_id:topic,is_topic_message:true})}};
    const lookup:Research=Object.assign(async(...args:Parameters<Research>)=>{queries.push(args[0]);return research(...args)},
      {current:research.current});
    await Reflect.get(globalThis,Symbol.for('pantheon.telegram.admission'))('test',update,lookup);
    await gateway.idle();
    const turn=ctx;
    const body={input:[{role:'user',content:text}]};
    expect(await Reflect.get(globalThis,Symbol.for('pantheon.hestia.payload'))(turn,body)).toBeTrue();
    expect(JSON.stringify(body)).toContain('личное-кино-canary');
    const tool=gateway.tool(turn)!;
    return {
      call:async(op='search',args:object=film)=>(await tool.execute('fixture',{op,args})).details.status,
      end:async(content=fabricated,success=true)=>{
        const before=sent.length;
        await gateway.end({success,messages:[{role:'assistant',content}]},turn);
        if(sent.length===before)return;
        expect(sent).toHaveLength(before+1);
        const {target,part}=sent[before];
        expect(target).toEqual({...scope,topic:topic===1?'general':String(topic),message:String(message)});
        expect(part.kind).toBe('text');
        expect(part.text).not.toMatch(/Маяке|23:45|рейтинг|Netflix|evil|canary/iu);
        return part.text;
      },
    };
  }
  return {begin,queries,writes,grant,sent};
}

function titles(reply:string){
  const names=Array.from(reply.matchAll(/^«(.+)» — (.{12,})\.$/gmu),m=>m[1]);
  expect(names.length).toBeGreaterThanOrEqual(2);
  return names;
}

test('an open question and two refusals get distinct picks despite missing listings',async()=>{
  const {begin,queries,writes}=await fixture();
  const first=(await (await begin(open)).end('Какой жанр?'))!;
  const rejected=titles(first);
  const second=await begin(refine,undefined,34,22);
  expect(await second.call('memory.add',{subject:'both',kind:'preference',value:'не любят комедии'})).toBe('denied');
  expect(await second.call('search',{...film,subjects:['личное-кино-canary']})).toBe('clarify');
  expect(await second.call()).toBe('failed');
  const reply=(await second.end())!;
  expect(reply).toContain('Не удалось проверить афишу');
  expect(reply).toContain('Зарубежные');
  expect(titles(reply)).toContain('Амели');
  const third=await begin('Эти тоже не нравятся, давай ещё');
  expect(await third.call()).toBe('failed');
  const more=(await third.end('NO_REPLY',false))!;
  expect(more).toContain('Зарубежные');
  const all=[...rejected,...titles(reply),...titles(more)];
  expect(new Set(all).size).toBe(all.length);
  expect(queries).toEqual(['кино Томск','кино Томск']);
  expect(writes).toEqual([]);
});

test('ideas and a sourced screening are distinct, and strict follow-ups keep the date and cutoff',async()=>{
  const {begin,queries}=await fixture();
  const row='01.01.2027 «Дюна» в кинотеатре «Мир» в 21:15';
  const first=await begin(open,listing(row));
  expect(await first.call()).toBe('ok');
  const reply=(await first.end())!;
  titles(reply);
  expect(reply).toEndWith('По афише\n'+row+'\n'+url);
  const only=await begin(strict);
  expect(await only.call()).toBe('failed');
  const failure=(await only.end())!;
  expect(failure).toContain('после 20:00');
  expect(failure).not.toMatch(/дом|«|https/iu);
  const early='01.01.2027 «Вверх» в 20:00',late='01.01.2027 «Трасса 60» в 20:01';
  const next=await begin('Давай ещё',listing(early+'\n'+late));
  expect(await next.call()).toBe('ok');
  expect(await next.end()).toBe('По афише\n'+late+'\n'+url);
  expect(queries).toEqual(['кино Томск','кино Томск','кино Томск']);
});

test('narrowing the schedule keeps a matching film until it is rejected',async()=>{
  const {begin}=await fixture();
  const row='01.01.2027 «Амели» в кинотеатре «Мир» в 21:15';
  for(const text of [open,strict]){
    const turn=await begin(text,listing(row));
    expect(await turn.call()).toBe('ok');
    expect(await turn.end()).toEndWith(row+'\n'+url);
  }
  const next=await begin(refine,listing(row+'\n01.01.2027 «Марсианин» в кинотеатре «Мир» в 21:30'));
  expect(await next.call()).toBe('ok');
  expect(await next.end()).toBe('По афише\n01.01.2027 «Марсианин» в кинотеатре «Мир» в 21:30\n'+url);
});

test('strict screenings reject wrong days, unsupported details and earlier or equal starts',async()=>{
  const {begin}=await fixture();
  for(const [snippet,answer] of [['01.01.2027 «Луна» 19:00','01.01.2027 «Луна» 21:00'],
    ['01.01.2027 «Луна» 20:00'],['31.12.2026 «Луна» 21:00'],['01.01.2027 «Луна» 19:30']]){
    const turn=await begin(open+', '+strict,listing(snippet,answer));
    expect(await turn.call()).toBe('ok');
    const reply=(await turn.end())!;
    expect(reply).toContain('после 20:00');
    expect(reply).not.toMatch(/Луна|дом|https/iu);
  }
});

test('standalone restriction, topic and epoch isolation, and unrelated questions',async()=>{
  const {begin,grant}=await fixture();
  const only=await begin(strict);
  expect(await only.call()).toBe('failed');
  expect(await only.end()).toContain('после 20:00');
  expect(await (await begin(refine,undefined,1)).end('Уточни, о чём речь?')).toBe('Уточни, о чём речь?');
  expect(await (await begin(refine)).end()).not.toContain('дома');
  grant.epoch++;
  expect(await (await begin(refine)).end('Что заменить?')).toBe('Что заменить?');
  await (await begin(open)).end();
  const other=await begin('Что посмотреть завтра вечером в музее?');
  expect(await other.call('search',{kind:'general',subjects:['tomsk']})).toBe('failed');
  expect(await other.end()).toBe('Не удалось проверить информацию по источникам.');
  expect(await (await begin('Давай ещё')).end('Про музей?')).toBe('Про музей?');
});

test('revocation during lookup or before the reply suppresses recommendations and citations',async()=>{
  const {begin,sent}=await fixture();
  let live=true;
  const revoked=await begin(open,Object.assign(async()=>{live=false;return null},{current:()=>live}));
  expect(await revoked.call()).toBe('denied');
  expect(await revoked.end()).toBeUndefined();
  live=true;
  const found=await begin(open,Object.assign(listing('01.01.2027 «Дюна» 21:15'),{current:()=>live}));
  expect(await found.call()).toBe('ok');
  live=false;
  expect(await found.end()).toBeUndefined();
  expect(sent).toEqual([]);
});
