import {afterEach,expect,test} from 'bun:test';
import {Bridge,type Settings} from './bridge.ts';
import {start} from './index.ts';
import type {Providers} from './providers.ts';
import type {Research} from './research.ts';
import {checkPrices,prepareBasket,preview,StoreChecks,missedBasket} from './shopping.ts';
import {meals,photoRequests} from '../../deploy/image-reply.mjs';

const request='Посмотри, можно ли купить в ярче и сколько выйдет по сумме';
const args={store:'Ярче!',items:[{name:'филе лосося',amount:400,unit:'г'},{name:'рис',amount:150,unit:'г'}]};
const basket=prepareBasket(args,request,{})!;
const listing='Филе лосося 250 г — 299,95 ₽ в наличии';
const market='Ярче! Томск';
function page(snippet=listing,answer=snippet,title=market,opened=true):Research{
  return async(_,guard)=>guard.citedAnswer({answer,citations:[0]},guard.sourcesFor([
    {title,url:'https://shop.example.org/item',snippet}],opened?'opened':undefined));
}
const active=async()=>true;
const prices=(research:Research)=>checkPrices(basket,research,active,new AbortController().signal);

test('the store can be new, but only a bounded shopping question may propose it',()=>{
  expect(basket.queries).toEqual(['цена наличие Ярче Томск филе лосося','цена наличие Ярче Томск рис']);
  expect(basket.review).toBeTrue();
  expect(prepareBasket(args,'Узнай цены в Ярче!',{})?.review).toBeTrue();
  expect(prepareBasket(args,'Можно купить в Ярче?',{})?.review).toBeTrue();
  expect(prepareBasket(args,'Проверь цены в @ярче',{})).toBeUndefined();
  expect(prepareBasket(args,'Проверь цены в ярче.example',{})).toBeUndefined();
  const other=prepareBasket({store:'Лавка у реки',items:[{name:'зубная паста'}]},'Сколько стоит зубная паста в «Лавка у реки»?',{});
  expect(other?.queries).toEqual(['цена наличие Лавка у реки Томск зубная паста']);
  for(const name of ['https://evil.org','Ленина 10 кв 3','@user','+79991112233','номер заказа','токен abc','1234','рис\nличное','рис\u202e']){
    expect(prepareBasket({...args,items:[{name}]},request,{})).toBeUndefined();
  }
  for(const input of [{...args,actor:11},{...args,store:'Лента'},{...args,city:'дом'},
    {...args,items:[{name:'рис',url:'https://evil.org'}]},{...args,items:[{name:'рис',unit:'г'}]},
    {...args,items:[{name:'рис',amount:-1,unit:'г'}]},{...args,items:[{name:'рис'},{name:'Рис'}]}])
    expect(prepareBasket(input,request,{})).toBeUndefined();
  for(const text of ['Обсудим Ярче','Не проверяй цены в Ярче','Напомни купить в Ярче','Следи за ценой в Ярче'])
    expect(prepareBasket(args,text,{})).toBeUndefined();
});

test('missing tool fallback proposes a review and never silently chooses between ingredients',()=>{
  expect(missedBasket(request,'- 🐟 Филе лосося — 400 г\n- Рис — 150 г\nНет доступа')?.basket?.review).toBeTrue();
  const first=missedBasket(request,'- Филе лосося или форели — 400 г\n- Кунжут — по желанию')?.basket;
  expect(first?.items).toEqual([{name:'Филе лосося',amount:400,unit:'г'}]);
  expect(first?.review).toBeTrue();
  expect(missedBasket('Найди билеты в Томск','- рис — 150 г')).toBeUndefined();
  expect(missedBasket('Проверь цены в Сочи', 'Уточните даты поездки')).toBeUndefined();
  expect(missedBasket('Сколько стоит творог в «Северном»?', 'Нет доступа')?.basket?.queries)
    .toEqual(['цена наличие Северном Томск творог']);
});

test('discard unsupported prices, snippets, wrong store, city, item or missing pack',async()=>{
  for(const research of [page(listing,listing,market,false),page(listing,'Филе лосося 250 г — 1 ₽'),
    page(listing,listing,'Лента Томск'),page(listing,listing,'Ярче Омск'),page('Филе минтая 250 г — 299 ₽'),
    page('Филе лосося — 500 ₽'),page(listing+' по карте'),page(listing+' нет в наличии'),
    page(listing+' старая цена 500 ₽'),page(listing+' по карте',listing),page('Нет в наличии. '+listing,listing),
    page(listing.padEnd(800)+' только по карте',listing),
    page('199 ₽','99 ₽','Рис 800 г | Ярче! Томск'),page('1250 г 199 ₽','250 г 199 ₽','Рис | Ярче! Томск'),page(listing+' за кг',listing)]){
    const result=(await prices(research))!.join('\n');
    expect(result).not.toContain('₽');
    expect(result).not.toContain('https:');
    expect(result).toContain('Полная сумма не подтверждена');
  }
});

test('partial results, mismatched measures, unavailable research and cancellation stay explicit',async()=>{
  expect((await prices(page('Филе лосося 200 г — 1 299 ₽')))!.join('\n')).toContain('2 × 200 г, 2598,00 ₽');
  expect((await prices(page('199 ₽','199 ₽','Рис 800 г | Ярче! Томск')))!.join('\n')).toContain('1 × 800 г, 199,00 ₽');
  const text=(await prices(page()))!.join('\n');
  expect(text).toContain('Часть корзины — 599,90 ₽');
  expect(text).toContain('На блюдо по известным количествам — 479,92 ₽');
  expect(text).toContain('рис — цену и наличие не удалось подтвердить');
  expect((await prices(page('Рис 2 шт 160 ₽')))!.join('\n')).toContain('вне суммы');
  expect((await prices(async()=>{throw Error('offline')}))!.join('\n')).not.toContain('₽');
  const stop=new AbortController();
  const result=await checkPrices(basket,async()=>{stop.abort();return new Promise(()=>{})},active,stop.signal);
  expect(result!.join('\n')).toContain('Полная сумма не подтверждена');
});

test('the next original reply must target the exact acknowledged preview and initiator within its lifetime',()=>{
  const turn=(message:string,actor='11',topic='12',epoch=1)=>({sessionKey:'topic:'+topic,
    origin:{account:'test',forum:'-100111',actor,topic,epoch,update:message,message}});
  const message={text:'Ищи цены',reply_to_message:{message_id:101,from:{id:33,is_bot:true},text:preview(basket)}};
  const original=Date.now;
  try{
    for(const [target,change,expires] of [
      [turn('102','22'),{}],[turn('102','11','13'),{}],[turn('102','11','12',2),{}],[turn('100'),{}],
      [turn('102'),{quote:{}}],[turn('102'),{entities:[{type:'blockquote'}]}],
      [turn('102'),{reply_to_message:{...message.reply_to_message,message_id:105}}],
      [turn('102'),{reply_to_message:{...message.reply_to_message,text:'другой список'}}],
      [turn('102'),{},true]] as const){
      const stores=new StoreChecks();
      stores.begin(turn('100'),{text:request},request,'33').remember(basket,101);
      if(expires)Date.now=()=>original()+600001;
      expect(stores.begin(target,{...message,...change},message.text,'33').confirmed).toBeUndefined();
      Date.now=original;
    }
  }finally{Date.now=original}
  const stores=new StoreChecks();
  const stale=stores.begin(turn('100'),{text:request},request,'33');
  stores.begin(turn('102'),{text:'Отмена'},'Отмена','33');
  stale.remember(basket,101);
  expect(stores.begin(turn('103'),message,message.text,'33').confirmed).toBeUndefined();
});

let gateway:Awaited<ReturnType<typeof start>>;
afterEach(()=>gateway?.stop());
async function fixture(terms:Record<string,string>={tomsk:'Томск'}){
  const settings:Settings={account:'test',forum:'-100111',pair:['11','22'],bot:'33',terms,topics:{general:'Дом'},watchRules:[]};
  const grant={...settings,epoch:1,verified:true,ownerPaused:false,membershipPaused:false};
  const queries:string[]=[],sent:{text:string;message_id:number;from:{id:number;is_bot:boolean}}[]=[],writes:string[]=[];
  let sequence=100,ctx:any,modelCalls=0,revoked=false;
  const bridge=new Bridge(async({action,source,command}:any)=>{
    switch(action){
      case 'setup':case 'observe':case 'grant':return grant;
      case 'begin':case 'topic':case 'discover':case 'admit':case 'submit':case 'settle':return true;
      case 'resolve':return !revoked&&{...grant,topic:source.topic,open:true,current:true};
      case 'claim':return 'claimed';
      case 'invoke':
        if(command.op!=='context')writes.push(command.op);
        return {status:'ok',data:{facts:[{...grant,subject:'11',ref:'1',revision:1,kind:'preference',value:'CANARY'}]}};
      default:throw Error(action);
    }
  });
  const noop=async()=>{};
  const native=()=>({scheduledCurrent:()=>false,scheduledAuthority:()=>null,meals,photoRequests,
    processingReaction:()=>({setQueued:noop,setThinking:noop,setTool:noop,finish:noop})});
  gateway=await start({run:async r=>{
    modelCalls++;
    return ctx={sessionKey:r.sessionKey,runId:r.idempotencyKey,agentId:'hestia'};
  }},{settings,ready:async()=>true,check:async()=>({count:3,members:['11','22','33']}),
    send:async(target,part)=>{
      if(part.kind!=='text'||target.topic!=='34')throw Error('wrong destination');
      sent.push({text:part.text,message_id:++sequence,from:{id:33,is_bot:true}});
      return {sent:sequence};
    }} as Providers,bridge,undefined,native);
  async function send(text:string,reply?:object,withdraw=false){
    const message={message_id:++sequence,date:Math.floor(Date.now()/1000),chat:{id:-100111,type:'supergroup',is_forum:true},
      from:{id:22,is_bot:false},text,message_thread_id:34,is_topic_message:true,reply_to_message:reply};
    const research:Research=async(query,guard)=>{
      if(!guard.shopping||!await guard.current())throw Error('wrong research');
      queries.push(query);
      if(withdraw)revoked=true;
      return page(query.endsWith('рис')?'Рис 0,5 кг 99 ₽':listing)(query,guard);
    };
    await Reflect.get(globalThis,Symbol.for('pantheon.telegram.admission'))('test',{update_id:sequence,message},research);
    await gateway.idle();
  }
  async function startTurn(){
    await send(request);
    const body={input:[{role:'user',content:request}]};
    expect(await Reflect.get(globalThis,Symbol.for('pantheon.hestia.payload'))(ctx,body)).toBeTrue();
    expect(JSON.stringify(body)).toContain('CANARY');
    return async(op:string,input:object)=>(await gateway.tool(ctx)!.execute('fixture',{op,args:input})).details.status;
  }
  const end=(content='Нет доступа. Пришлите скриншоты')=>gateway.end({success:true,messages:[{role:'assistant',content}]},ctx);
  return {send,startTurn,end,queries,sent,writes,calls:()=>modelCalls};
}

test('unknown shop and recipe go through one local preview, isolated searches and a single calculated reply',async()=>{
  const f=await fixture();
  const call=await f.startTurn();
  expect(await call('shopping.check',args)).toBe('ok');
  expect(await call('budget.add',{})).toBe('denied');
  await f.end();
  expect(f.sent[0].text).toBe(preview(basket));
  expect(f.queries).toEqual([]);
  await f.send('Ищи цены',f.sent[0]);
  expect(f.queries).toEqual(basket.queries);
  expect(f.sent[1].text).toContain('Корзина — 698,90 ₽');
  expect(f.sent[1].text).toContain('На блюдо — 509,62 ₽');
  expect(f.sent[1].text).toContain('https://shop.example.org/item');
  expect(f.sent[1].text).toContain('наличие не подтверждено');
  expect(f.sent[1].text).not.toMatch(/скриншот|доступа|CANARY/);
  await f.send('Ищи цены',f.sent[0]);
  expect(f.queries).toHaveLength(2);
  expect(f.calls()).toBe(1);
  expect(f.writes).toEqual([]);
});

test('the original refusal becomes a preview if the model omits the tool',async()=>{
  const f=await fixture();
  await f.startTurn();
  await f.end('- Филе лосося — 400 г\n- Рис — 150 г\nНет доступа, пришлите скриншоты');
  expect(f.sent[0].text).toContain('Ищи цены');
  expect(f.queries).toEqual([]);
  await f.send('Ищи цены',f.sent[0],true);
  expect(f.queries).toHaveLength(1);
  expect(f.sent).toHaveLength(1);
});

test('already vetted shop and items need no extra confirmation',async()=>{
  const f=await fixture({shop:'Ярче',fish:'филе лосося',rice:'рис',city:'Томск'});
  expect(await (await f.startTurn())('shopping.check',args)).toBe('ok');
  await Promise.all([f.end(),f.end()]);
  expect(f.queries).toEqual(basket.queries);
  expect(f.sent[0].text).toContain('Корзина');
});
