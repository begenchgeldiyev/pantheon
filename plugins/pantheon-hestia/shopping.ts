import type {TrustedTurn} from './contracts.ts';
import {citedAnswer,sourcesFor,type Research,type Source} from './research.ts';

type Unit='г'|'мл'|'шт';
type Item={name:string;amount?:number;unit?:Unit};
export type Basket={store:string;city:string;items:Item[];queries:string[];review:boolean};
type Message=Record<string,any>;
const norm=(s:string)=>s.toLowerCase().replaceAll('ё','е').replace(/!/gu,'').replace(/\s+/gu,' ').trim();
function includes(text:string,word:string){
  return (' '+norm(text).replace(/[^а-яa-z0-9-]+/gu,' ')+' ').includes(' '+norm(word)+' ');
}
function fields(o:unknown,keys:string[]):o is Record<string,unknown>{
  return !!o&&Object.getPrototypeOf(o)===Object.prototype&&Object.keys(o).every(k=>keys.includes(k));
}
const privateWord=/(?:^| )(?:ул|улиц[аеуы]|дом|кв|квартир[аеуы]|проспект|переулок|адрес|телефон|код|номер|пароль|паспорт|карта|карты|заказа?|почта|логин|токен|подъезд|работа|офис|мой|моя|наш|мне|меня|секрет|pin|token|password)(?: |$)/u;
function label(s:unknown):s is string{
  return typeof s==='string'&&s.length>=2&&s.length<=54&&/^[а-яёa-z0-9]+(?:[ -][а-яёa-z0-9]+){0,5}$/iu.test(s)&&
    /[а-яёa-z]{2}/iu.test(s)&&!privateWord.test(norm(s).replaceAll('-',' '))&&(s.match(/\d/g)?.length??0)<=3;
}

// Recognition alone can only ask for a local preview. It never grants access
// to unknown labels, even if they occur verbatim in an admitted message.
function storeRequest(text:string){
  const s=norm(text).replace(/[,.?«»]/gu,' ').replace(/ +/gu,' ');
  return /(?:^| )(?:в|у|из|на) /u.test(s)&&
    /(?:^| )(?:можно (?:ли )?купить|есть ли|сколько сто(?:ит|ят)|сколько выйдет|проверь|посмотри|найди|сравни|поищи|посчитай|покажи|узнай|какая цена|сколько будет стоить|почем)(?: |$)/u.test(s)&&
    /(?:^| )(?:купить|цен[ауы]|почем|наличие|наличии|есть ли|стоит|стоят|стоить|корзин[ау]|продукты|магазине)(?: |$)/u.test(s)&&
    !/(?:^| )(?:не|отмена|билеты|авиабилеты|отель|кино|концерт|запиши|напомни|отслеживай|следи)(?: |$)/u.test(s);
}

export function prepareBasket(args:unknown,text:string,terms:Record<string,string>):Basket|undefined{
  if(!storeRequest(text)||!fields(args,['store','city','items'])||typeof args.store!=='string')return;
  const shop=args.store.replace(/!$/u,''),city=args.city??'Томск';
  const original=text.replace(/\S+/gu,token=>/[@_/|]|[:.]\S/u.test(token)?'|':token);
  if(!label(shop)||!includes(original,shop)||!label(city)||norm(shop)===norm(city)||
      city!=='Томск'&&!Object.entries(terms).some(([k,v])=>/^city_[a-z]{3}$/u.test(k)&&v===city)||
      !Array.isArray(args.items)||!args.items.length||args.items.length>10)return;
  // The automatic path emits the operator's canonical spelling, including
  // case. Even a near match cannot authorize arbitrary model-supplied bytes.
  const vetted=new Map(Object.values(terms).filter(label).map(t=>[norm(t),t]));
  const store=vetted.get(norm(shop))??shop;
  const items:Item[]=[];
  for(const item of args.items){
    if(!fields(item,['name','amount','unit'])||!label(item.name))return;
    const name=vetted.get(norm(item.name))??item.name;
    if(items.some(i=>norm(i.name)===norm(name)))return;
    if('amount' in item||'unit' in item){
      const {amount,unit}=item;
      if(typeof amount!=='number'||!Number.isSafeInteger(amount)||amount<1||amount>100000||
          unit!=='г'&&unit!=='мл'&&unit!=='шт')return;
      items.push({name,amount,unit});
    }else items.push({name});
  }
  const queries=items.map(({name})=>`цена наличие ${store} ${city} ${name}`);
  return {store,city,items,queries,review:[store,...items.map(i=>i.name)].some(t=>!vetted.has(norm(t)))};
}

export const clarifyBasket='В каком магазине и какие товары проверить? Напишите название магазина и список без адреса и личных данных.';
export function preview(b:Basket){
  const quantities=b.items.filter(i=>i.amount).map(i=>i.name+' — '+i.amount+' '+i.unit);
  return (quantities.length?'Для расчёта беру '+quantities.join(', ')+'.\n\n':'')+
    'В поиск уйдут только эти запросы, по одному на товар.\n'+
    b.queries.join('\n')+'\n\nЕсли всё верно, ответьте на это сообщение «Ищи цены» в течение 10 минут.';
}

// One latest turn per initiator. An acknowledged Telegram message id binds
// consent to the displayed basket even when two drafts race or the bot restarts.
type Draft={basket:Basket;message:number};
type Pending={sequence:number;expires:number;draft?:Draft};
export class StoreChecks {
  private latest=new Map<string,Pending>();
  begin(turn:TrustedTurn,msg:Message,text:string,bot:string){
    const key=JSON.stringify([turn.sessionKey,turn.origin.actor,turn.origin.epoch]);
    const now=Date.now(),sequence=Number(turn.origin.message);
    for(const [k,v] of this.latest)if(v.expires<=now)this.latest.delete(k);
    const previous=this.latest.get(key);
    const next:Pending={sequence,expires:now+600000};
    if(!previous||sequence>previous.sequence)this.latest.set(key,next);
    const current=()=>this.latest.get(key)===next&&next.expires>Date.now();
    const reply=msg.reply_to_message;
    const confirming=/^ищи цены[.!]?$/iu.test(msg.text?.trim()??'');
    const draft=previous?.draft;
    const confirmed=confirming&&current()&&draft&&msg.text===text&&!msg.quote&&!msg.external_reply&&
      !msg.caption&&!msg.voice&&!msg.photo&&!msg.document&&!msg.video&&!msg.entities?.length&&
      reply?.message_id===draft.message&&reply.from?.is_bot===true&&String(reply.from.id)===bot&&
      reply.text===preview(draft.basket)&&sequence>draft.message?draft.basket:undefined;
    return {current,confirming,confirmed,remember:(basket:Basket,message:unknown)=>{
      if(current()&&typeof message==='number'&&Number.isSafeInteger(message)&&message>sequence){
        next.expires=Date.now()+600000;
        next.draft={basket,message};
      }
    }};
  }
}

const money=(kopecks:number)=>(kopecks/100).toFixed(2).replace('.',',')+' ₽';
const clean=(value:string)=>value.toLowerCase().replace(/\s+/gu,' ').trim();
const qualified=/скидк|по карт|вместо|распродан|нет в наличии|не в наличии|отсутствует|закончил|недоступ|старая цена|цена от |(?:^| )от \d|за (?:1 )?кг|\/\s*кг/u;
function offer(page:Source,quote:string,b:Basket,item:Item){
  const body=clean(page.snippet),line=clean(quote),context=page.title+' '+body;
  const title=clean(page.title);
  // A selected quote can omit a loyalty condition or stock warning.
  if(!body.includes(line)||!includes(context,b.city)||!includes(context,b.store)||!(includes(line,item.name)||includes(title,item.name))||
      qualified.test(clean(context)))return;
  // Parse numbers in the original text so a quote starting at “99 ₽”
  // cannot turn the page's “199 ₽” into a lower price.
  const prices=[...body.matchAll(/(?<![\d.,-])(\d{1,3} \d{3}|\d{1,6})(?:[.,](\d\d?))?\s*(?:₽|руб(?:\.|ля|лей|ль)?(?!\p{L}))/gu)];
  const pack=/(?<![\d.,-])(\d{1,5}(?:[.,]\d{1,3})?)\s*(кг|г|мл|л|шт)(?!\p{L})/gu;
  const packs=[...body.matchAll(pack)];
  if(packs.length&&!line.includes(packs[0][0]))return;
  if(!packs.length)packs.push(...title.matchAll(pack));
  if(prices.length!==1||!line.includes(prices[0][0])||packs.length!==1||body.match(/₽|руб(?:\.|ля|лей|ль)?(?!\p{L})/gu)?.length!==1)return;
  const [,whole,fraction='']=prices[0],price=Number(whole.replace(' ',''))*100+Number(fraction.padEnd(2,'0'));
  const [,size,measure]=packs[0],unit=measure==='кг'?'г':measure==='л'?'мл':measure;
  const [integer,decimal='']=size.split(/[.,]/u);
  const amount=(Number(integer)*1000+Number(decimal.padEnd(3,'0')))/(unit===measure?1000:1);
  if(!price||!Number.isSafeInteger(amount)||!amount)return;
  return {price,unit,amount,stock:/(?:^| )в наличии(?!\p{L})/u.test(line),url:page.url};
}

async function lookup(b:Basket,index:number,research:Research,current:()=>Promise<boolean>,signal:AbortSignal){
  const opened=new Map<Source,string>();
  const result=await research(b.queries[index],{current,signal,shopping:true,citedAnswer,
    sourcesFor(rows,provenance){
      const sources=sourcesFor(rows);
      if(provenance==='opened'&&Array.isArray(rows)){
        // sourcesFor truncates excerpts. A nearby condition just beyond
        // the cut still disqualifies the price selected by Zeus.
        for(const page of sources){
          const matches=rows.filter(row=>row?.url===page.url);
          if(matches.length===1)opened.set(page,matches[0].snippet);
        }
      }
      return sources;
    }});
  if(!result||result.sources.length!==1)return;
  const page=result.sources[0],original=opened.get(page);
  if(!original||qualified.test(clean(original.slice(0,page.snippet.length+120))))return;
  return offer(page,result.answer,b,b.items[index]);
}

export async function checkPrices(b:Basket,research:Research|undefined,active:()=>Promise<boolean>,signal:AbortSignal){
  const rows:string[]=[],links:string[]=[];
  let total=0,used=0,priced=0,measured=0;
  const current=async()=>!signal.aborted&&await active()&&!signal.aborted;
  for(const [index,item] of b.items.entries()){
    if(!await active())return;
    let found;
    if(research&&!signal.aborted){
      const cancelled=Promise.withResolvers<undefined>();
      const abort=()=>cancelled.resolve(undefined);
      signal.addEventListener('abort',abort,{once:true});
      try{found=await Promise.race([lookup(b,index,research,current,signal),cancelled.promise])}
      catch{ /* Leave this item unverified. Never try another provider. */ }
      finally{signal.removeEventListener('abort',abort)}
    }
    if(!found){rows.push(item.name+' — цену и наличие не удалось подтвердить.');continue}
    const {amount,unit,price,stock,url}=found;
    const compatible=item.unit===unit;
    const count=compatible?Math.ceil(item.amount!/amount):1;
    const cost=price*count;
    if(compatible||!item.unit){total+=cost;priced++}
    if(compatible){used+=Math.round(price*item.amount!/amount);measured++}
    if(!links.includes(url))links.push(url);
    rows.push(`${item.name} — ${count} × ${amount} ${unit}, ${money(cost)}`+
      (item.unit&&!compatible?' (другая единица, вне суммы)':'')+
      (stock?', на странице указано «в наличии»':', наличие не подтверждено')+` [${links.indexOf(url)+1}]`);
  }
  if(!await active())return;
  if(priced)rows.push((priced===b.items.length?'Корзина':'Часть корзины')+' — '+money(total)+'.');
  if(b.items.some(i=>!i.unit))rows.push('Без указанного количества считаю одну упаковку.');
  if(measured)rows.push((measured===b.items.length?'На блюдо':'На блюдо по известным количествам')+' — '+money(used)+'.');
  if(priced!==b.items.length)rows.push('Полная сумма не подтверждена. Если пришлёте цены и размеры упаковок, досчитаю остаток.');
  return [`${b.store}, ${b.city}`,...rows,...links.map((url,i)=>`[${i+1}] ${url}`)];
}

// If the model drafted a list but forgot the tool, salvage a preview only.
// Never authorize research from generated prose or a previous topic reply.
export function missedBasket(text:string,answer:string){
  const direct=text.trim().match(/^(?:сколько стоит|поч[её]м|есть ли|проверь цену на) ([а-яёa-z0-9 -]+?) в (?:магазине )?[«"]?([а-яёa-z0-9 -]+?)[!»"?.]*$/iu);
  if(direct&&!/ (?:и|или) /iu.test(direct[1])&&/доступ|скриншот|не могу|не удалось/iu.test(answer)){
    const basket=prepareBasket({store:direct[2],items:[{name:direct[1]}]},text,{});
    if(basket)return {basket};
  }
  const shop=text.match(/(?:можно (?:ли )?купить|проверь цены|посмотри цены) в (?:магазине )?[«"]?([а-яёa-z0-9 -]+?)[!»"]*(?= и сколько|[?,.!]|$)/iu);
  if(!shop||!storeRequest(text))return;
  if(!/купить|корзин|продукт|магазин/iu.test(text)&&!/доступ|скриншот|не могу|не удалось/iu.test(answer))return;
  const items=[];
  for(const line of answer.split('\n')){
    const row=line.match(/^\s*[-•*]\s+[^а-яёa-z0-9]*([^—–]+?)\s+[—–]\s+(.+)$/iu);
    if(!row)continue;
    const name=row[1].replace(/\*+/gu,'').trim();
    const m=row[2].match(/^(\d+)\s*(г|шт|мл)(?!\p{L})/iu);
    if(/по желанию|необязательно/iu.test(row[2]))continue;
    // Offer the first alternative visibly. Nothing leaves until the
    // participant has seen that choice and explicitly approved it.
    items.push({name:name.split(/ или /iu)[0],...m&&{amount:Number(m[1]),unit:m[2].toLowerCase()}});
  }
  const basket=prepareBasket({store:shop[1],items},text,{});
  return basket?{basket}:{question:clarifyBasket};
}
