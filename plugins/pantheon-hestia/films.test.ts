import {afterEach,expect,test} from 'bun:test';
import {copyFileSync,mkdirSync,mkdtempSync,readFileSync,rmSync,writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {meals,photoRequests} from '../../deploy/image-reply.mjs';
import {Bridge,type Settings} from './bridge.ts';
import {start} from './index.ts';
import type {Providers} from './providers.ts';
import {sourcesFor,type Research,type Source} from './research.ts';

const scope={account:'test',forum:'-100111'};
const settings:Settings={...scope,pair:['11','22'],bot:'33',topics:{general:'General',34:'Кино'},
  terms:{tomsk:'Томск',knives:'Достать ножи',comedy:'комедии',city_bad:'Амели'},watchRules:[]};
const open='Подбери что посмотреть завтра вечером';
const refine='Эти не нравятся, давай зарубежное';
const strict='Только в кинотеатре, после 20:00';
const fabricated='В «Маяке» в 23:45, рейтинг 9.8, уже на Netflix, https://evil.org';
const film={kind:'film',subjects:['tomsk']};
const url='https://example.org/listings';
function screening(title:string,time:string,date='01.01.2027'){
  return date+' «'+title+'» в кинотеатре «Мир» в '+time;
}
function listing(snippet:string,answer=snippet,title='Киноафиша'):Research{
  return async(_,guard)=>guard.citedAnswer({answer,citations:[0]},guard.sourcesFor([
    {title,url,snippet},{title:'Лишнее',url:'https://example.org/other',snippet:'Не цитировать'},
  ],'opened'));
}

// Exercise the real admission, tool, research and outbound paths. Only the
// helper RPC, native host, research transport and Telegram sink are local fakes.
let gateway:Awaited<ReturnType<typeof start>>;
afterEach(()=>gateway?.stop());
async function fixture(timestamp='2026-12-30T18:00Z',first:{
  receipt?:Awaited<ReturnType<Providers['send']>>;settle?:()=>Promise<void>;voice?:boolean;
}={}){
  const grant={...scope,pair:settings.pair,bot:'33',epoch:1,verified:true,ownerPaused:false,membershipPaused:false};
  const writes:string[]=[],queries:string[]=[],sent:{target:object;part:{kind:string;text:string}}[]=[];
  const bridge=new Bridge(async({action,source,command}:any)=>{
    switch(action){
      case 'setup':case 'observe':case 'grant':return grant;
      case 'begin':case 'topic':case 'discover':case 'admit':case 'submit':return true;
      case 'settle':
        if(sent.length===1)await first.settle?.();
        return true;
      case 'decode':return {images:[],audio:'fixture'};
      case 'resolve':return source.epoch===grant.epoch&&{...scope,topic:source.topic,epoch:grant.epoch,open:true,current:true};
      case 'claim':return 'claimed';
      case 'invoke':
        if(command.op!=='context')writes.push(command.op);
        return {status:'ok',data:{facts:[{...scope,subject:'11',ref:'1',revision:1,kind:'preference',value:'личное-кино-canary'}]}};
      default:throw Error('Unexpected '+action);
    }
  },undefined,{'новосибирске':['city_ovb','Новосибирск']});
  const noop=async()=>{};
  const native=()=>({scheduledCurrent:()=>false,scheduledAuthority:()=>null,meals,photoRequests,
    processingReaction:()=>({setQueued:noop,setThinking:noop,setTool:noop,finish:noop})});
  let ctx:{sessionKey:string;runId:string;agentId:string},id=100;
  gateway=await start({run:async r=>ctx={sessionKey:r.sessionKey,runId:r.idempotencyKey,agentId:'hestia'}},
    {settings,ready:async()=>true,check:async()=>({count:3,members:['11','22','33']}),
      read:async()=>'fixture',transcribe:async()=>open,synthesize:async text=>Buffer.from(text),
      send:async(target,part,audio)=>{
        if(part.kind==='voice'&&audio)sent.push({target,part:{kind:'voice',text:audio.toString()}});
        else if(part.kind==='text')sent.push({target,part});
        else throw Error('Unexpected media');
        return sent.length===1?first.receipt??'sent':'sent';
      }} as Providers,bridge,undefined,native);

  async function begin(text:string,research:Research=async()=>null,topic=34,actor=11){
    const message=++id;
    const voice=first.voice&&id===101;
    const update={update_id:id+100,message:{message_id:id,date:Math.floor(Date.parse(timestamp)/1000),
      chat:{id:-100111,type:'supergroup',is_forum:true},from:{id:actor,is_bot:false},
      ...(voice?{voice:{file_id:'fixture'}}:{text}),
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
        expect(part.kind).toBe(voice?'voice':'text');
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

test('a refusal admitted during settlement excludes acknowledged picks',async()=>{
  const settling=Promise.withResolvers<void>(),release=Promise.withResolvers<void>();
  const {begin}=await fixture(undefined,{receipt:{sent:42},settle:()=>{settling.resolve();return release.promise}});
  const first=(await begin(open)).end();
  await settling.promise;
  const second=await begin(refine).finally(()=>release.resolve());
  const rejected=titles((await first)!);
  expect(rejected).toContain('Достать ножи');
  expect(await second.call()).toBe('failed');
  const reply=(await second.end())!;
  expect(reply).toContain('Зарубежные');
  expect(titles(reply).some(title=>rejected.includes(title))).toBeFalse();
});

test.each(['text','voice'])('acknowledged %s picks survive a settlement exception',async kind=>{
  // Voice inputs must be within the media retention window.
  const {begin}=await fixture(new Date().toISOString(),{
    voice:kind==='voice',settle:async()=>{throw Error('settlement unavailable')},
  });
  const rejected=titles((await (await begin(open)).end())!);
  expect(rejected).toContain('Достать ножи');
  const second=await begin(refine);
  expect(await second.call()).toBe('failed');
  const reply=(await second.end())!;
  expect(reply).toContain('Зарубежные');
  expect(titles(reply).some(title=>rejected.includes(title))).toBeFalse();
});

test.each(['failed','unknown',{sent:0},{sent:1.5}] as const)('unacknowledged picks stay eligible (%j)',async receipt=>{
  const {begin}=await fixture(undefined,{receipt});
  expect(titles((await (await begin(open)).end())!)).toContain('Достать ножи');
  expect(titles((await (await begin(refine)).end())!)).toContain('Достать ножи');
});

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
  const row=screening('Дюна','21:15');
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
  const early=screening('Вверх','20:00'),late=screening('Трасса 60','20:01');
  const next=await begin('Давай ещё',listing(early+'\n'+late));
  expect(await next.call()).toBe('ok');
  expect(await next.end()).toBe('По афише\n'+late+'\n'+url);
  expect(queries).toEqual(['кино Томск','кино Томск','кино Томск']);
});

test('narrowing the schedule keeps a matching film until it is rejected',async()=>{
  const {begin}=await fixture();
  const row=screening('Амели','21:15'),nextRow=screening('Марсианин','21:30');
  for(const text of [open,strict]){
    const turn=await begin(text,listing(row));
    expect(await turn.call()).toBe('ok');
    expect(await turn.end()).toEndWith(row+'\n'+url);
  }
  const next=await begin(refine,listing(row+'\n'+nextRow));
  expect(await next.call()).toBe('ok');
  expect(await next.end()).toBe('По афише\n'+nextRow+'\n'+url);
});

test('strict screenings reject wrong days, unsupported details and earlier or equal starts',async()=>{
  const {begin}=await fixture();
  const late=screening('Луна','21:00');
  for(const [snippet,answer] of [[screening('Луна','19:00'),late],[screening('Луна','20:00')],
    [screening('Луна','21:00','31.12.2026')],[screening('Луна','19:30')],
    ['Отменён сеанс '+late,late],['Отменены с 18:00 '+late,late],[late+' отменён',late],[late+'0',late],
    [screening('Луна','19:30')+' '+screening('Дюна','21:00'),late]]){
    const turn=await begin(open+', '+strict,listing(snippet,answer));
    expect(await turn.call()).toBe('ok');
    const reply=(await turn.end())!;
    expect(reply).toContain('после 20:00');
    expect(reply).not.toMatch(/Луна|дом|https/iu);
  }
});

test('only an explicit cinema screening establishes a start time',async()=>{
  const {begin}=await fixture();
  for(const detail of ['на телеканале СТС в 21:15','онлайн-премьера в 21:15','в 21:15',
    'в кинотеатре «Мир» продажа билетов в 21:15','в кинотеатре «Мир» начало 19.30 конец 21:15']){
    const turn=await begin(strict,listing('01.01.2027 «Дюна» '+detail));
    expect(await turn.call()).toBe('ok');
    expect(await turn.end()).toBe('Не могу подтвердить сеансы после 20:00.');
  }
});

test('whole rows survive whitespace flattening in cited pages',async()=>{
  const {begin}=await fixture();
  const late=screening('Дюна','21:15');
  const rows=[screening('Луна','19:30'),late,screening('Амели','21:30')];
  for(const answer of [rows.join('\n'),rows.join(' '),late]){
    const turn=await begin(open+', '+strict,listing(rows.join(' '),answer));
    expect(await turn.call()).toBe('ok');
    expect(await turn.end()).toBe('По афише\n'+late+'\n'+url);
  }
});

const citedRow=screening('Амели','21:02');
test.each([0,1])('a truncated uncited cancellation blocks a screening at citation index %i',async index=>{
  const {begin}=await fixture();
  const other=Array.from({length:17},(_,i)=>screening(i<9?'Она':'Дюна','19:'+String(10+i)));
  const snippet=[...other,citedRow].join(' ');
  expect(snippet).toHaveLength(801);
  const listed={title:'Афиша',url,snippet:citedRow};
  const cancelled={title:'Сеансы отменены',url:url+'#hall',snippet};
  const research:Research=async(_,guard)=>{
    const sources=guard.sourcesFor(index?[cancelled,listed]:[listed,cancelled],'opened');
    expect(sources[1-index].snippet).toEndWith('в 21:0');
    return guard.citedAnswer({answer:citedRow,citations:[index]},sources);
  };
  const turn=await begin(strict,research);
  expect(await turn.call()).toBe('ok');
  expect(await turn.end()).toBe('Не могу подтвердить сеансы после 20:00.');
});

test.each([[199,799],[200,799],[199,800]])('opened title length %i and snippet length %i preserve ideas',async(title,snippet)=>{
  const {begin}=await fixture();
  const turn=await begin(open,async(_,guard)=>guard.citedAnswer({answer:citedRow,citations:[0]},guard.sourcesFor([
    {title:'Афиша',url,snippet:citedRow},
    {title:'Афиша'.padEnd(title),url:url+'#hall',snippet:screening('Дюна','19:00').padEnd(snippet)},
  ],'opened')));
  expect(await turn.call()).toBe('ok');
  const reply=(await turn.end())!;
  titles(reply);
  if(title===199&&snippet===799)expect(reply).toEndWith('По афише\n'+citedRow+'\n'+url);
  else{
    expect(reply).toEndWith('Не могу подтвердить сеансы на 01.01.2027.');
    expect(reply).not.toMatch(/Амели|21:02|https/u);
  }
});

test.each([
  [url+'#hall',citedRow],
  ['https://cinema.example.org/poster',citedRow],
  [url+'#hall',screening(' Амели ','21:02')],
  [url+'#hall',citedRow.replace('«Мир»','« Мир »')],
  [url+'#hall','2027-01-01 «АМЕЛИ» в кинотеатре в 21:02.'],
  [url+'#hall','01.01.2027, «Амели» — в кинотеатре «Мир», в 21:02!'],
])('an uncited cancellation at %s blocks %s in either order',async(link,row)=>{
  const {begin}=await fixture();
  const listed={title:'Афиша',url,snippet:citedRow};
  const cancelled={...listed,url:link,snippet:row+' Сеанс отменён'};
  for(const pages of [[listed,cancelled],[cancelled,listed]]){
    const turn=await begin(strict,async(_,guard)=>guard.citedAnswer({answer:citedRow,citations:[pages.indexOf(listed)]},
      guard.sourcesFor(pages,'opened')));
    expect(await turn.call()).toBe('ok');
    expect(await turn.end()).toBe('Не могу подтвердить сеансы после 20:00.');
  }
});

test('a missing venue and an unpadded hour cannot disambiguate a cancelled screening',async()=>{
  const {begin}=await fixture();
  const answer='01.01.2027 «Амели» в кинотеатре в 09:02';
  const turn=await begin('Только в кинотеатре',async(_,guard)=>guard.citedAnswer({answer,citations:[0]},guard.sourcesFor([
    {title:'Афиша',url,snippet:answer},
    {title:'Сеансы отменены',url:url+'#hall',snippet:screening('Амели','9:02','2027-01-01')},
  ],'opened')));
  expect(await turn.call()).toBe('ok');
  expect(await turn.end()).toBe('Не могу подтвердить сеансы.');
});

test('an equivalent screening without an exact cited row cannot establish availability',async()=>{
  const {begin}=await fixture();
  const turn=await begin(strict,listing(screening(' Амели ','21:02'),citedRow));
  expect(await turn.call()).toBe('ok');
  expect(await turn.end()).toBe('Не могу подтвердить сеансы после 20:00.');
});

test('a cancellation with the other supported date format leaves the next screening available',async()=>{
  const {begin}=await fixture();
  const next=screening('Амели','21:05');
  const answer=citedRow+'\n'+next;
  const turn=await begin(strict,async(_,guard)=>guard.citedAnswer({answer,citations:[0]},guard.sourcesFor([
    {title:'Афиша',url,snippet:answer},
    {title:'Сеансы отменены',url:url+'/changes',snippet:screening('Амели','21:02','2027-01-01')},
  ],'opened')));
  expect(await turn.call()).toBe('ok');
  expect(await turn.end()).toBe('По афише\n'+next+'\n'+url);
});

test('only a matching cited page can establish a screening and unrelated cancellations do not veto it',async()=>{
  const {begin}=await fixture();
  const pages=[{title:'Афиша',url,snippet:citedRow},
    {title:'Афиша',url:url+'#other',snippet:screening('Амели','21:05')+'\nСеанс отменён'},
    {title:'Афиша',url:url+'/next',snippet:screening('Дюна','21:02')},
    {title:'Сеансы отменены',url:url+'/elsewhere',snippet:citedRow.replace('«Мир»','«Заря»')},
    {title:'Сеансы отменены',url:url+'/other',snippet:screening('Дюна','21:02')}];
  for(const citations of [[2],[2,0]]){
    const turn=await begin(strict,async(_,guard)=>guard.citedAnswer({answer:citedRow,citations},
      guard.sourcesFor(pages,'opened')));
    expect(await turn.call()).toBe('ok');
    expect(await turn.end()).toBe(citations.includes(0)?'По афише\n'+citedRow+'\n'+url:
      'Не могу подтвердить сеансы после 20:00.');
  }
});

// Expose the deployed readers in a disposable copy without calling a provider.
function researchModule(dir:string){
  const deploy=new URL('../../deploy/',import.meta.url);
  copyFileSync(new URL('agent-profiles.mjs',deploy),join(dir,'pantheon-agent-profiles.mjs'));
  const module=join(dir,'zeus-research.mjs');
  writeFileSync(module,readFileSync(new URL('zeus-research.mjs',deploy),'utf8')+'\nexport {openedPages,duckDuckGoSources};');
  return module;
}

test('Groq preserves cancellation evidence across title splits and rejects incomplete pages',async()=>{
  const dir=mkdtempSync(join(tmpdir(),'film-pages-'));
  try{
    const {openedPages}=await import(researchModule(dir));
    const {begin}=await fixture();
    const search={type:'mcp_call',status:'completed',name:'browser.search',output:'snippet'};
    const done={type:'message',role:'assistant',status:'completed'};
    for(const line of [4,5]){
      const output=['L0: page','L1: URL: '+url,'L2: Афиша',
        'L3: Расписание сеансов: 01.01.2027 «Амели» в кинотеатре «Мир»',`L${line}: в 21:02`].join('\n');
      const reply={model:'openai/gpt-oss-120b',status:'completed',
        output:[search,{...search,name:'browser.open',output},done]};
      expect(openedPages(reply,{sourcesFor},false)[0].snippet).toBe('Расписание сеансов: '+citedRow);
      expect(openedPages(reply,{sourcesFor},true)).toHaveLength(line===4?1:0);
      const turn=await begin(strict,async(_,guard)=>guard.citedAnswer({answer:citedRow,citations:[0]},
        openedPages(reply,guard,false)));
      expect(await turn.call()).toBe(line===4?'ok':'failed');
      expect(await turn.end()).toBe(line===4?'По афише\n'+citedRow+'\n'+url:
        'Не удалось проверить афишу. Не могу подтвердить сеансы после 20:00.');
    }
    const page=(link:string,text:string,title='Афиша')=>({...search,name:'browser.open',
      output:['L0: page','L1: URL: '+link,'L2: '+title,'L3: '+text].join('\n')});
    const row=screening('Амели','21:01','03.01.2027'),listingPage=page(url,row);
    const blocked='Не могу подтвердить сеансы после 20:00.';
    for(const [notice,expected] of [
      [page(url+'/changes','Сеанс отменён',row),blocked],
      [page(url+'/changes','в 21:01\nL4: Сеанс отменён',row.replace(' в 21:01','')),blocked],
      [page(url+'/changes','Сеанс отменён',row.replace('21:01','21:05')),'По афише\n'+row+'\n'+url],
    ] as const){
      for(const pages of [[listingPage,notice],[notice,listingPage]]){
        const reply={model:'openai/gpt-oss-120b',status:'completed',output:[search,...pages,done]};
        const turn=await begin(strict,async(_,guard)=>guard.citedAnswer({answer:row,citations:[pages.indexOf(listingPage)]},
          openedPages(reply,guard,false)));
        expect(await turn.call()).toBe('ok');
        expect(await turn.end()).toBe(expected);
      }
    }
    const listed=page(url,citedRow),cancelled=page(url,citedRow+'\nL4: Сеанс отменён');
    for(const pages of [[listed,cancelled],[cancelled,listed],
      [page('https://EXAMPLE.org/./listings',citedRow),cancelled],
      [...Array.from({length:8},(_,i)=>page(url+i,citedRow)),cancelled]]){
      const reply={model:'openai/gpt-oss-120b',status:'completed',output:[search,...pages,done]};
      expect(openedPages(reply,{sourcesFor},false)).toHaveLength(pages.length-1);
      const turn=await begin(strict,async(_,guard)=>guard.citedAnswer({answer:citedRow,citations:[0]},
        openedPages(reply,guard,false)));
      expect(await turn.call()).toBe('failed');
      expect(await turn.end()).toBe('Не удалось проверить афишу. Не могу подтвердить сеансы после 20:00.');
    }
  }finally{rmSync(dir,{recursive:true,force:true})}
});

const ddgRow=screening('Амели','21:02','03.01.2027'),cancelled=ddgRow+' Сеанс отменён';
const unavailable='Не могу подтвердить сеансы после 20:00.';
const incomplete='Не удалось проверить афишу. '+unavailable;
test.each([
  ['missing title',{text:cancelled},incomplete],
  ['identical title and text',{title:cancelled,text:cancelled},incomplete],
  ['empty title',{title:'',text:cancelled},incomplete],
  ['title only',{title:cancelled},incomplete],
  ['normal cancellation',{title:'Афиша',text:cancelled},unavailable],
  ['unreachable first result',null,'По афише\n'+ddgRow+'\n'+url],
] as const)('DuckDuckGo screening with %s',async(_,notice,expected)=>{
  const dir=mkdtempSync(join(tmpdir(),'film-ddg-'));
  try{
    // Stand in for the pinned transport, link parser and HTML extractor.
    const parser=join(dir,'node_modules/htmlparser2');
    mkdirSync(parser,{recursive:true});
    writeFileSync(join(parser,'index.js'),`export class Parser {
      constructor(handlers){this.handlers=handlers}
      end(html){for(const href of JSON.parse(html))this.handlers.onopentag('a',{class:'result-link',href})}
    }`);
    writeFileSync(join(dir,'web-fetch-utils-BCel-QjF.mjs'),'export const t=({html})=>JSON.parse(html);');
    writeFileSync(join(dir,'fetch-guard-DeMi-KsD.mjs'),`
      import {researchTransport} from './zeus-research.mjs';
      const pages=${JSON.stringify({[url+'/changes']:notice,[url]:{title:'Афиша',text:ddgRow}})};
      export const i=({url,init})=>researchTransport(url,init,()=>{
        const body=url.startsWith('https://lite.duckduckgo.com/')?Object.keys(pages):pages[url];
        if(!body)throw Error('unreachable');
        return {response:new Response(JSON.stringify(body),{headers:{'content-type':'text/html'}}),release(){}};
      });`);
    const {duckDuckGoSources}=await import(researchModule(dir));
    const research:Research=async(query,guard)=>{
      const sources:Source[]=await duckDuckGoSources(query,guard.current,guard);
      return guard.citedAnswer({answer:ddgRow,citations:[sources.findIndex(s=>s.url===url)]},sources);
    };
    const {begin}=await fixture();
    const ordinary=await begin('Что такое комедии?',research);
    expect(await ordinary.call('search',{kind:'general',subjects:['comedy']})).toBe('ok');
    await ordinary.end();
    const turn=await begin(strict,research);
    expect([await turn.call(),await turn.end()]).toEqual([expected===incomplete?'failed':'ok',expected]);
  }finally{rmSync(dir,{recursive:true,force:true})}
});

test('a matching search snippet and cited answer cannot verify a screening',async()=>{
  const {begin}=await fixture();
  const turn=await begin(strict,async(_,guard)=>guard.citedAnswer({answer:citedRow,citations:[0]},
    guard.sourcesFor([{title:'Афиша',url,snippet:citedRow}])));
  expect(await turn.call()).toBe('failed');
  expect(await turn.end()).toBe('Не удалось проверить афишу. Не могу подтвердить сеансы после 20:00.');
});

test.each(['\n',' '])('a neutral schedule heading preserves the cited screening with separator %j',async separator=>{
  const {begin}=await fixture();
  const turn=await begin(strict,listing('Расписание сеансов:'+separator+citedRow,'Сеансы'+separator+citedRow,'Афиша'));
  expect(await turn.call()).toBe('ok');
  expect(await turn.end()).toBe('По афише\n'+citedRow+'\n'+url);
});

test.each([
  ...['Сеансы не будут проводиться','Сеансы не подтверждены','Предварительное расписание'].flatMap(heading=>[
    ['title: '+heading,citedRow,citedRow,heading],
    ['heading: '+heading,heading+'\n'+citedRow,citedRow,'Киноафиша'],
    ['flattened heading: '+heading,heading+' '+citedRow,citedRow,'Киноафиша'],
    ['flattened answer: '+heading,citedRow,heading+' '+citedRow,'Киноафиша'],
    ['answer: '+heading,citedRow,heading+'\n'+citedRow,'Киноафиша'],
  ]),
  ['cancelled title',citedRow,citedRow,'Сеансы отменены'],
  ['cancelled heading','Сеансы отменены\n'+citedRow,citedRow,'Киноафиша'],
  ['cancelled answer',citedRow,'Отмена сеансов\n'+citedRow,'Киноафиша'],
  ['cut snippet',citedRow.padEnd(800)+' отменён',citedRow,'Киноафиша'],
  ['cut title',citedRow,citedRow,'Афиша'.padEnd(200)+' отменена'],
])('strict listing rejects %s',async(_,snippet,answer,title)=>{
  const {begin}=await fixture();
  const turn=await begin(strict,listing(snippet,answer,title));
  expect(await turn.call()).toBe('ok');
  expect(await turn.end()).toBe('Не могу подтвердить сеансы после 20:00.');
});

test.each(['01.01.2020','31.02.2027','29.02.2027','2027-13-01',''])('standalone restriction rejects stale, invalid or missing date "%s"',async date=>{
  const {begin}=await fixture();
  const turn=await begin(strict,listing(screening('Амели','21:01',date).trim()));
  expect(await turn.call()).toBe('ok');
  expect(await turn.end()).toBe('Не могу подтвердить сеансы после 20:00.');
});

test('screenings must still be in the future in Tomsk at message time',async()=>{
  const {begin}=await fixture('2026-12-31T14:01:30Z'); // 21:01:30 in Tomsk
  const next=screening('Амели','21:02','2026-12-31');
  const rows=[screening('Дюна','20:59','31.12.2026'),screening('Луна','21:01','31.12.2026'),next];
  const turn=await begin(strict,listing(rows.join('\n')));
  expect(await turn.call()).toBe('ok');
  expect(await turn.end()).toBe('По афише\n'+next+'\n'+url);
});

test('the local date can already be tomorrow in Tomsk',async()=>{
  const {begin}=await fixture(); // December 31, 01:00 in Tomsk
  const turn=await begin(strict,listing(screening('Дюна','23:59','30.12.2026')+'\n'+citedRow));
  expect(await turn.call()).toBe('ok');
  expect(await turn.end()).toBe('По афише\n'+citedRow+'\n'+url);
});

test.each([strict+', пожалуйста','Гестия, пожалуйста — только в кино после 20:00!',
  'Только кинотеатр — после 20, если можно.',
  'Давай только в кинотеатр, пожалуйста, после 20:00.'])('polite restrictions keep cinema-only handling for %s',async text=>{
  const {begin,queries,writes}=await fixture();
  const turn=await begin(text);
  expect(await turn.call('search',{kind:'general',subjects:['comedy']})).toBe('denied');
  expect(await turn.call()).toBe('failed');
  expect(await turn.end('Идеи для дома')).toBe('Не удалось проверить афишу. Не могу подтвердить сеансы после 20:00.');
  expect(queries).toEqual(['кино Томск']);
  expect(writes).toEqual([]);
});

test.each([...['. ','! ','… ',' — ','; '].map(separator=>'Эти не нравятся'+separator+'Давай зарубежное.'),
  'Эти не нравятся - давай зарубежное',
  'Эти не нравятся, давай зарубежное кино','Эти не нравятся, давай только зарубежные фильмы',
  'Эти фильмы не понравились. Давайте, пожалуйста, что-нибудь иностранное!',
  'Эти не нравятся — давай зарубежный фильм'])('foreign refinements stay private for %s',async text=>{
  const {begin,queries,writes}=await fixture();
  const rejected=titles((await (await begin(open)).end())!);
  const turn=await begin(text);
  expect(await turn.call('memory.add',{subject:'both',kind:'preference',value:'не любят комедии'})).toBe('denied');
  expect(await turn.call('search',{kind:'general',subjects:['comedy']})).toBe('denied');
  expect(await turn.call()).toBe('failed');
  const reply=(await turn.end())!;
  expect(reply).toContain('Зарубежные');
  expect(titles(reply).some(title=>rejected.includes(title))).toBeFalse();
  expect(queries).toEqual(['кино Томск']);
  expect(writes).toEqual([]);
});

test('polite wording in unrelated requests does not extend a film dialogue',async()=>{
  const {begin}=await fixture();
  for(const text of ['Пожалуйста, давай зарубежное вино','Встречаемся только в кинотеатре, после 20:00, пожалуйста']){
    await (await begin(open)).end();
    expect(await (await begin(text)).end('Уточни детали')).toBe('Уточни детали');
  }
});

test('a failed schedule refinement preserves the picks for a later refusal',async()=>{
  const {begin}=await fixture();
  expect(titles((await (await begin(open)).end())!)).toContain('Достать ножи');
  const only=await begin(strict);
  expect(await only.call()).toBe('failed');
  expect(await only.end()).toContain('после 20:00');
  const late=screening('Амели','21:30');
  const next=await begin(refine,listing(screening('Достать ножи','21:15')+'\n'+late));
  expect(await next.call()).toBe('ok');
  expect(await next.end()).toBe('По афише\n'+late+'\n'+url);
});

test('film searches disclose one verified city only, even with preferences in the catalogue',async()=>{
  const {begin,queries}=await fixture();
  await (await begin(open)).end();
  const turn=await begin(refine);
  for(const subjects of [['tomsk','knives','comedy'],['knives'],['comedy'],['city_bad']])
    expect(await turn.call('search',{...film,subjects})).toBe('clarify');
  expect(await turn.call('search',{...film,month:'2027-01'})).toBe('clarify');
  expect(await turn.call()).toBe('failed');
  await turn.end();
  const city=await begin('Проверь афишу в Новосибирске');
  expect(await city.call('search',{...film,subjects:['city_ovb']})).toBe('failed');
  await city.end();
  const other=await begin('Что такое комедии?');
  expect(await other.call('search',{kind:'general',subjects:['comedy']})).toBe('failed');
  await other.end();
  expect(queries).toEqual(['кино Томск','кино Новосибирск','информация комедии']);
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
  const found=await begin(open,Object.assign(listing(screening('Дюна','21:15')),{current:()=>live}));
  expect(await found.call()).toBe('ok');
  live=false;
  expect(await found.end()).toBeUndefined();
  expect(sent).toEqual([]);
});
