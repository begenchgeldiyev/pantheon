import {createHash} from 'node:crypto';
import {publicQuery,sourcesFor,type PublicCriteria,type Source} from './research.ts';
import type {Observation,Rule} from './providers.ts';

export type WatchRow={criteria:PublicCriteria;rule:Rule;offer?:{url:string;layout:string}};
export type PriceResearch={
  (query:string,guard:{current:()=>Promise<boolean>;signal:AbortSignal;sourcesFor:typeof sourcesFor;
    citedAnswer:(raw:unknown,sources:Source[])=>Observation|null}):Promise<Observation|null>;
  current:()=>boolean;
  authority:()=>string|null;
};
const units={flight:'за перелёт',ticket:'за билеты',night:'за ночь',stay:'за всё проживание'};
const fields=['subject','terms','unit','party','price','stock','updated'];
const escape=(s:string)=>s.replace(/[.*+?^${}()|[\]\\]/g,'\\$&');

// The seller's literal layout is operator-reviewed, not a regular expression
// or a prompt. Only three captures can vary between checks of the same offer.
export function priceOffer({criteria,rule,offer}:WatchRow,terms:Record<string,string>){
  const catalog=new Map(Object.entries(terms));
  const base=publicQuery(criteria,catalog);
  const {subject,unit,party,host}=rule;
  if(!offer||!base||unit==='episode'||!Object.hasOwn(units,unit)||
      criteria.kind!==(unit==='ticket'?'concert':unit==='flight'?'flights':'hotel')||
      !publicQuery({kind:'general',subjects:[subject,rule.terms]},catalog)||
      rule.currency!=='RUB'||!Number.isSafeInteger(party)||party<1)return null;
  const identity=terms[subject];
  if(!criteria.subjects.every(key=>identity.includes(terms[key]))||
      (criteria.month&&!identity.includes(criteria.month)))return null;
  const {url,layout}=offer;
  if(typeof url!=='string'||url.length>240||!url.startsWith(`https://${host}/`)||url.includes('#')||
      sourcesFor([{url,title:'offer',snippet:'offer'}])[0]?.url!==url||
      typeof layout!=='string'||layout.length>500||!/(?:₽|руб\.|RUB)/u.test(layout)||
      /[\r\n]|\}\{/.test(layout)||layout.match(/[{}]/g)?.length!==fields.length*2||
      fields.some(key=>layout.split(`{${key}}`).length!==2))return null;
  const query=[base,...(criteria.subjects.includes(subject)?[]:[terms[subject]]),terms[rule.terms],party,'чел.',units[unit],'RUB',`site:${host}`].join(' ');
  const digest=createHash('sha256').update(JSON.stringify([query,url,layout,terms[subject],terms[rule.terms]])).digest('hex');
  const saved={...rule,offerDigest:digest};
  const parts:Record<string,string>={subject:escape(terms[subject]),terms:escape(terms[rule.terms]),unit:units[unit],party:String(party),
    price:'(?<price>[1-9]\\d{0,11}|[1-9]\\d{0,2}(?:[ \\u00a0\\u202f]\\d{3}){1,3})',stock:'(?<stock>[1-9]\\d{0,7})',
    updated:'(?<updated>20\\d\\d-\\d\\d-\\d\\dT\\d\\d:\\d\\d:\\d\\dZ)'};
  // Only an explicit admission statement next to the zero total is proof.
  const total=unit==='ticket'?/\{price\} (₽|руб\.|RUB)/u.exec(layout):null;
  const template=total?layout.replace(total[0],'{ticketTotal}'):layout;
  if(total){
    const currency=escape(total[1]);
    parts.ticketTotal=`(?:${parts.price} ${currency}|(?<free>0 ${currency} \\(вход бесплатный\\)))`;
  }
  const pattern=new RegExp('^'+template.split(/\{(\w+)\}/).map((text,i)=>i%2?parts[text]:escape(text)).join('')+'$');
  function parse(line:string){
    const match=pattern.exec(line)?.groups;
    if(!match||Number(match.stock)<party)return null;
    const stamp=Date.parse(match.updated);
    if(!Number.isFinite(stamp)||new Date(stamp).toISOString()!==match.updated.replace('Z','.000Z'))return null;
    return {asOf:stamp/1000,value:match.free?0:Number(match.price.replace(/\s/g,''))};
  }
  function opened(rows:unknown):Source[]{
    if(!Array.isArray(rows))return [];
    const pages=rows.filter(r=>r?.url===url);
    if(pages.length!==1||!sourcesFor(pages).length)return [];
    // Groq wraps paragraphs at word boundaries. Never skip a qualifier or
    // join across a blank line, even if the remaining fields would match.
    const blocks=(pages[0].snippet as string).split(/\n{2,}/).filter(s=>s.length<=800)
      .map(s=>s.trim().replaceAll('\n',' ')).filter(s=>pattern.test(s));
    if(blocks.length!==1||!parse(blocks[0]))return [];
    return sourcesFor([{...pages[0],snippet:blocks[0]}]);
  }
  function observation(raw:unknown,sources:Source[],now:number):Observation|null{
    if(!raw||typeof raw!=='object'||Object.keys(raw).length!==2||!('citation' in raw)||raw.citation!==0||
        !('value' in raw)||sources.length!==1||sources[0].url!==url)return null;
    const quote=parse(sources[0].snippet);
    if(!quote||raw.value!==quote.value||quote.asOf>now||now-quote.asOf>=rule.maxAge)return null;
    return {...quote,url,rule:saved,available:true,proof:quote.value===0?'free':'price'};
  }
  return {query,rule:saved,sourcesFor:opened,observation};
}
