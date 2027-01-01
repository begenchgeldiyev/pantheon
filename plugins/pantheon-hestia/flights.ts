import {matchedNames,publicQuery,type PublicNames} from './research.ts';

const form='https://alfabank.ru/travel/avia/';
const months='января февраля марта апреля мая июня июля августа сентября октября ноября декабря'.split(' ');
const adults:Record<string,number>={один:1,одного:1,два:2,двое:2,двух:2,двоих:2,три:3,трое:3,трех:3,троих:3};
type City={key:string;term:string;previous?:string};
export type Flight={query?:string;link?:string;clarify?:string};
export type Fields={seller:string;from?:City;to?:City;day?:string;year?:string;count?:number;
  economy?:boolean;baggage?:string;returnTrip?:boolean;children?:boolean;unclear?:boolean;unclearRoute?:boolean;revised?:boolean};

export const normalize=(text:string)=>text.toLowerCase().replaceAll('ё','е').replace(/[\r\n\u2028\u2029]+/gu,';').replace(/\s+/gu,' ').trim();
export const cancelled=/(?<!\p{L})(?:отмени(?:ть)? поиск|отмена поиска|не (?:надо |нужно )?(?:искать|ищи|смотри|проверяй|отправляй|передавай))(?!\p{L})/u;
const dates=/(?<![\p{L}\d_.-])(?:(20\d\d)-(\d\d)-(\d\d)|(\d{1,2})(?:\.(\d{1,2})(?:\.(20\d\d))?|(?:-го)? (января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)(?: (20\d\d))?))(?![\p{L}\d_]|\.\d)/gu;
// Match the whole labelled value even when it cannot supply a count. A
// range, an unsupported word or a second count must revoke an earlier one.
const passengers=/(?<![^\s,;])(?:(?:(?:на|для) )?(\d{1,2}(?:,| ?[\p{Pd}+/−] ?)\d+|[^\s,;]+) (?:взрослых|взрослого|взрослый|человека?|пассажир[аов]*)|(?:на|для) (двоих|троих))(?!\p{L})/gu;
const economy=/(?<!\p{L})эконом(?:[- ]?класс)?(?!\p{L})/gu;
const bags=/(?<!\p{L})(?:без багажа|с багажом)(?!\p{L})/gu;
const alternative=/(?<!\p{L})(?:или|либо)(?: же)?(?!\p{L})/gu;
const otherClass=/(?<!\p{L})(?:бизнес(?:[- ]?класс)?|премиум|первый класс)(?!\p{L})/gu;
const children=/ребен|дет[еиья]|младен/u;
const roundTrip=/обратно|туда[- ]обратно/u;
const yearOnly=/^(20\d\d)(?: год[ау]?)?$/u;
const dayChoice=/^(?:на )?[#~](?: или [#~])+(?: года)?$/u;
const yearChoice=/^(?:на )?#(?: или 20\d\d)+(?: года)?$/u;

// An unlabelled reply can be an attempted count without being a usable
// value. Keep this vocabulary bounded so unrelated words remain independent.
function shortCount(word:string){
  if(Object.hasOwn(adults,word))return {count:adults[word]};
  if(/^[1-9]$/u.test(word))return {count:Number(word)};
  if(yearOnly.test(word))return;
  if(/^(?:[+\p{Pd}−]?\d+(?:, ?\d+)?|\d ?[\p{Pd}+/−] ?\d)$/u.test(word)||
    /^(?:ноль|четыре|четверо|пять|пятеро|шесть|шестеро|семь|семеро|восемь|восьмеро|девять|девятеро|десять|десятеро)$/u.test(word))
    return {count:undefined};
}

// Protect a sign, decimal comma or range from the clause and correction
// separators. Keep the label, but never let a fragment become a valid count.
function flightInput(input:string){
  return normalize(input).replace(passengers,(phrase,value)=>
    value&&/[, \p{Pd}]/u.test(value)?phrase.replace(value,'…'):phrase);
}

// Unwrap choices before checking date prefixes, so every explicit year
// participates. Only a flight label can introduce a value after punctuation.
function flightText(text:string){
  return text.replace(/ ?\( *((?:или|либо) [^()]+?) *\)/gu,' $1')
    .replace(/((?:или|либо) )\( *([^()]+?) *\)/gu,'$1$2')
    .replace(/(^|[,;] ?)(?:дат[ау](?: вылета)?|вылет)(?: ?[:\p{Pd}] ?| )(не |на |(?=[\d|]))/gu,
      (_,start,prefix)=>start+(prefix||'на '));
}

// Only a full date (#) supplies a departure. A bare day (~) can still
// signal a choice or a correction. Keep literal markers out of the grammar.
function dateShape(text:string){
  return text.replace(/[#~]/gu,'?').replace(dates,'#')
    .replace(/(?<![\p{L}\d_.-])\d{1,2}(?:-?(?:го|е))?(?![\p{L}\d_]|\.\d)/gu,'~')
    .replace(/(?<!\p{L})(?:года )?(?:или|либо)(?: же)?(?: лучше)?(?: на)? /gu,'или ');
}

function departure({year,day}:Fields){
  if(!year||!day)return;
  const iso=year+'-'+day;
  const date=new Date(iso+'T00:00:00Z');
  if(Number.isFinite(+date)&&date.toISOString().startsWith(iso))return iso;
}

function fareField(text:string,edge:'start'|'end'){
  const atEdge=(pattern:RegExp)=>edge==='start'?text.search(pattern)===0:
    [...text.matchAll(pattern)].some(m=>m.index+m[0].length===text.length);
  const word=edge==='start'?text.split(' ',1)[0]:text.slice(text.lastIndexOf(' ')+1);
  if(atEdge(passengers)||/^\p{L}/u.test(word)&&shortCount(word))return 'count';
  if(atEdge(bags))return 'baggage';
  if(atEdge(economy)||atEdge(otherClass))return 'economy';
}

// An explicit second option can reach back across unrelated details.
// For shorthand or unknown options ("эконом или комфорт"), use the first.
function choiceField(left:string,right='',countChoice=false){
  const next=revision(right).body;
  const explicit=fareField(next,'start');
  if(explicit)return explicit;
  if(/^(?:(?:на|в) )?20\d\d(?!\d|-\d)/u.test(next))return 'year';
  if(/^(?:на |#)/u.test(dateShape(next)))return 'day';
  if(/^из /u.test(next))return 'from';
  if(/^(?:в|до) /u.test(next))return 'to';
  const text=left.replace(/[, (]+$/u,'');
  const fare=fareField(text,'end');
  if(fare)return fare;
  if(countChoice&&shortCount(text.trim()))return 'count';
  if(/[#~](?: года)?$/u.test(dateShape(text)))return 'day';
  if(/(?:^| )20\d\d(?: года?)?$/u.test(text))return 'year';
  const side=[...text.matchAll(/(?:^| )(из|в|до) /gu)].at(-1);
  if(side&&/^[\p{L}\p{Pd}'’ ]+$/u.test(text.slice(side.index+side[0].length)))return side[1]==='из'?'from':'to';
}

// Missing fields survive an edit. Multiple candidates clear just the affected
// field, including short alternatives such as "18 или 19 мая".
function details(fields:Fields,text:string,initial=false){
  const people=[...text.matchAll(passengers)];
  if(people.length)fields.count=people.length===1?shortCount(people[0][1]??people[0][2])?.count:undefined;
  const departureText=text.replace(passengers,' ');
  const candidates=[...departureText.matchAll(dates)];
  const found=candidates.filter(m=>!initial||
    /(?:^|\s)(?:на|вылет|вылетом|билеты|авиабилеты|рейс|перелет|(?:или|либо)(?: же)?(?: лучше)?) $/u.test(departureText.slice(0,m.index)));
  if(found.length){
    const years=new Set(found.map(m=>m[1]??m[6]??m[8]).filter(Boolean));
    if(years.size)fields.year=years.size===1?[...years][0]:undefined;
    const [, ,month,day,d,m,,name]=found[0];
    // A second date can veto a lookup even without its own flight prefix.
    fields.day=candidates.length===1?
      [month??m??String(months.indexOf(name)+1),day??d].map(v=>v.padStart(2,'0')).join('-'):undefined;
  }
  if(text.match(otherClass))fields.economy=false;
  else if(text.match(economy))fields.economy=true;
  const baggage=text.match(bags);
  if(baggage)fields.baggage=baggage.length===1?baggage[0]:undefined;
  if(children.test(text))fields.children=true;
  if(roundTrip.test(text))fields.returnTrip=true;
  const options=text.split(alternative);
  let countChoice=false;
  for(let i=1;i<options.length;i++){
    const field=choiceField(options[i-1],options[i],countChoice);
    countChoice=field==='count';
    if(field)fields[field]=undefined;
    else fields.unclear=true;
  }
}

function route(fields:Fields,cities:City[]){
  const choices={from:[] as City[],to:[] as City[]};
  const singleSide=cities.slice(1).every(c=>c.previous==='или'||c.previous==='либо');
  let side:'from'|'to'|undefined;
  for(const {key,term,previous} of cities){
    if(previous==='из')side='from';
    else if(previous==='в'||previous==='до')side='to';
    else if(previous!=='или'&&previous!=='либо'){
      // Bare alternatives answer the same gap. A bare pair follows route order.
      if(singleSide)side=fields.from&&!fields.to?'to':fields.to&&!fields.from?'from':undefined;
      else if(!side)side=cities[1].previous==='из'?'to':'from';
      else side=side==='from'?'to':'from';
    }
    if(side)choices[side].push({key,term});
  }
  for(const side of ['from','to'] as const){
    const list=choices[side];
    if(list.length)fields[side]=list.length===1?list[0]:undefined;
  }
  if(fields.from&&fields.from.key===fields.to?.key){
    if(choices.from.length&&!choices.to.length)delete fields.from;
    else delete fields.to;
  }
}

function withoutFare(text:string){
  return text.replace(passengers,' ').replace(economy,' ').replace(otherClass,' ').replace(bags,' ');
}

// In "два или три взрослых" only the second value has the label.
function sharedPassengerLabel(left:string,right:string){
  return /^(?:(?:на|для) )?[^\s,;]+$/u.test(left)&&revision(right).body.search(passengers)===0;
}

function fareDetails(text:string,masked=false){
  const options=text.trim().split(alternative);
  if(options.length===2&&sharedPassengerLabel(options[0].trimEnd(),options[1]))text=options[1];
  // A mask can replace a whole fare item or one of its words. Ignore
  // bounded fragments only for validation, never join them for extraction.
  let rest=withoutFare(text);
  if(masked)rest=rest
    .replace(/(?<![^\s,])(?:(?:на|для) )?([^\s,]+) \|+(?![^\s,])/gu,
      (phrase,word)=>shortCount(word)||/^(?:с|без|на|для)$/u.test(word)?' ':phrase)
    .replace(/(?<![^\s,])\|+(?: (?:багажа|багажом|класс|двоих|троих))?(?![^\s,])/gu,' ');
  return !rest
    .replace(/(?<!\p{L})(?:или|либо) (?:без|20\d\d(?: года)?)(?![\p{L}\d])/gu,' ')
    .replace(/(?<!\p{L})(?:или|либо)(?: же)? ([^\s,;]+)/gu,(phrase,word)=>shortCount(word)?' ':phrase)
    .replace(/(?<!\p{L})(?:и|или|либо)(?!\p{L})|[,\s]/gu,'');
}

// Validate the visible fragments only. Never join them across a mask or
// supply a date from the placeholder used to recognize the clause.
function maskedDeparture(clause:string){
  if(!clause.includes('|'))return false;
  const value=clause.replace(/^(?:на|вылет) /u,'');
  if(value===clause)return false;
  const words=value.match(/^(?:\|+|\d{1,2}(?:-го)?)(?: (\p{L}+|\|+))?(?: (?:20\d\d|\|+))?(?: года)?$/u);
  if(words)return !words[1]||words[1].startsWith('|')||months.includes(words[1]);
  return /^(?:\d{1,2}|\|+)\.(?:\d{1,2}|\|+)(?:\.(?:20\d\d|\|+))?$/u.test(value)||
    /^(?:20\d\d|\|+)-(?:\d\d|\|+)-(?:\d\d|\|+)$/u.test(value);
}

const independent=/^(?:не )?(?:(?:веди|учитывай|записывай|запиши|напомни) |проверь (?:музе|расход|погод))/u;
const filler=/^(?:а|да|ага|ок|окей|ok|хорошо|верно|пожалуйста)(?:[, :\p{Pd}]+|$)/u;
const correction=/^(?:нет|но|однако|если|при условии|только(?! взрослые)|лучше|точнее|поправка|тогда|давай(?:те)?|может(?: быть)?|поменяй|исправь|измени|замени|перенеси)(?:[, :\p{Pd}]+|$)/u;
const option=/^(?:или|либо)(?: же)?(?:[, :\p{Pd}]+|$)/u;

// A correction has the same lead-in in a reply and after a complete request.
// Keep the intent even when the remaining words cannot supply a value.
function revision(text:string){
  let body=text.trimStart(),change=false,choice=false;
  while(body){
    const lead=body.match(filler)??body.match(correction)??body.match(option);
    if(!lead)break;
    choice||=option.test(lead[0]);
    change||=correction.test(lead[0]);
    body=body.slice(lead[0].length);
  }
  change||=/^(?:не|дата(?= вылета| ?[:\p{Pd}]| \d)|вылет)(?!\p{L})/u.test(body);
  if(independent.test(body))change=false;
  return {body,change,choice};
}

// Don't split again inside a lead-in ("да, но, пожалуйста, ...").
function instructions(text:string){
  const unwrapped=text.replace(/ ?\( *([^()]+?) *\)/gu,(group,inner)=>{
    const {change,choice}=revision(inner);
    return choice?' '+inner:change?', '+inner:group;
  });
  return unwrapped.split(/(?:[!?;]|\.(?![\d|]))+/u).flatMap(part=>{
    let until=part.length-revision(part).body.length;
    return part.replace(/(?:[,:]| \p{Pd}| (?=(?:а|но|однако|если) )) ?/gu,(separator,index)=>{
      if(index<until)return separator;
      const next=part.slice(index+separator.length);
      // The first labelled date in a comma-separated list is an initial field.
      if(separator.startsWith(',')&&/^(?:дат[ау]|вылет)(?!\p{L})/u.test(next)&&!part.slice(0,index).match(dates))return separator;
      const {body,change,choice}=revision(next);
      if(!change&&!choice)return separator;
      until=part.length-body.length;
      return ';';
    }).split(';');
  });
}

// Only the participant's flight instruction can start a request. Later
// instructions cannot fill gaps in the route or supply a calendar date.
export function flightFields(input:string,names:PublicNames,masked=false):Fields|undefined {
  const words=flightInput(input);
  if(cancelled.test(words))return;
  const command=/(?<!\p{L})(?:найди|поищи|посмотри|проверь|подбери|ищи|сравни|можешь (?:найти|поискать|посмотреть|проверить))(?!\p{L})/gu;
  const request=[...words.matchAll(command)].find(m=>{
    const [clause]=words.slice(m.index,m.index+120).split(/[,!?;]|\.(?!\d)| (?:и|а|но) /u);
    return /(?<!\p{L})(?:авиабилет|билет|рейс|перелет)/u.test(clause);
  });
  if(!request||/(?<!\p{L})(?:не|нельзя|отмени) $/u.test(words.slice(0,request.index)))return;
  const [first,...rest]=instructions(words.slice(request.index));
  const [path,...clauses]=flightText(first).split(/,| (?:и|а|но) /u);
  // A choice can interrupt a fare list. Validate the surrounding clauses
  // exactly as in the original list, even when separated by punctuation.
  if(rest[0]&&!revision(rest[0]).choice&&fareDetails(rest[0],masked))clauses.push(rest.shift()!);
  while(rest.length&&revision(rest[0]).choice){
    clauses.push(...('или '+revision(rest.shift()!).body).split(','));
  }
  let sentence=path,restrictions=first;
  const choices:{body:string;left:string}[]=[];
  for(const part of clauses){
    const clause=part.trim();
    if(clause==='пожалуйста')continue;
    const shape=dateShape(clause),choice=clause.search(alternative);
    const dateOnly=masked&&maskedDeparture(clause)||
      /^(?:на|вылет) [#~](?: или (?:[#~]|20\d\d))*(?: года)?$/u.test(shape)||
      /^или [#~](?: года)?$/u.test(shape)&&/[#~](?: года)?$/u.test(dateShape(sentence));
    // Keep a passenger alternative attached to its label even after a
    // comma, so a bare number uses the same unit as in "2 взрослых или 3".
    const countOption=choice===0&&fareField(sentence,'end')==='count'&&
      shortCount(revision(clause).body.split(' ',1)[0]);
    if(!dateOnly&&(choice===0&&!countOption||!fareDetails(clause,masked))&&!/^через альфа[\p{Pd} ]?тр[аеэ]вел$/u.test(clause)){
      // An unsupported alternative may veto a field, never contribute names
      // or other details from an unrelated clause.
      const left=clause.slice(0,choice).replace(/[ (]+$/u,'');
      if(choice<0||!fareDetails(left,masked)&&!/^(?:на|вылет) [#~](?: года)?$/u.test(dateShape(left))){
        // Unsupported flight restrictions can veto dispatch. Never read
        // fields or subsequent corrections from a separate instruction.
        if(independent.test(clause))restrictions=sentence;
        rest.length=0;
        break;
      }
      if(left)sentence+=' '+left;
      choices.push({body:revision(clause.slice(choice)).body,left:sentence});
      continue;
    }
    sentence+=' '+clause;
  }
  if(/(?<!\p{L})(?:не|нельзя|отмени)(?!\p{L})/u.test(sentence))return;
  const matches=[...matchedNames(names,sentence)];
  const seller=matches.find(m=>m.key==='alfa_travel');
  if(!seller)return;
  const text=sentence.replace(/\S+/gu,t=>/[@_/\\]|:\S/u.test(t)?',':t).replace(/\s+/gu,' ').trim();
  let fields:Fields={seller:seller.term};
  route(fields,matches.filter(m=>/^city_[a-z]{3}$/.test(m.key)));
  details(fields,text,true);
  // Restrict the same route grammar used in replies to the flight clause.
  const pathChoice=path.match(/(?:^| )((?:из|в|до) .+?)(?= через | на \d| вылет|$)/u)?.[1];
  const endpoints=pathChoice&&routeChoice(pathChoice,names);
  if(endpoints)fields={...fields,...endpoints,revised:true};
  for(const {body,left} of choices)fields=questionOption(fields,body,names,left);
  if(children.test(restrictions))fields.children=true;
  if(roundTrip.test(restrictions))fields.returnTrip=true;
  if(restrictions.match(otherClass))fields.economy=false;
  // An immediate retraction revokes one-shot authority. Do not scan later
  // sentences for replacement dates, cities or other details.
  for(const part of rest){
    const {change,choice}=revision(part);
    if(!change&&!choice)break;
    const edit=reviseFlight(fields,part,names);
    fields={...(edit??{...fields,unclear:true}),revised:true};
  }
  return fields;
}

// Keep dates, clocks, numeric ranges and hyphenated names intact. A
// separator in a correction prefix or departure label belongs to it.
export function replySentences(text:string){
  return text.split(/[!?;…]|\.(?!\d)/u).flatMap(sentence=>{
    const start=sentence.length-revision(sentence).body.length;
    return sentence.replace(/(?<!\b\d{1,2}):|:(?!\d)| \p{Pd} |[–—](?![\p{L}\d])/gu,(separator,index)=>{
      const before=sentence.slice(0,index).trimEnd();
      if(index<=start||/(?:^| )(?:дат[ау]|вылет[а]?)$/u.test(before))return separator;
      if(/\b\d{1,4}$/u.test(before)&&/^ ?\d{1,4}\b/u.test(sentence.slice(index+separator.length)))return separator;
      return ';';
    }).split(';');
  }).map(part=>part.trim()).filter(Boolean);
}

// A sparse edit distinguishes a questioned field (explicit undefined)
// from an omitted one. Conflicting clauses cannot silently pick a winner.
function mergeEdit(fields:Fields,edit:Fields,seen:Set<keyof Fields>){
  const keys=(['from','to','year','day','count','economy','baggage','returnTrip','children','unclearRoute'] as const)
    .filter(key=>Object.hasOwn(edit,key));
  for(const key of keys){
    const same=key==='from'||key==='to'?edit[key]?.key===fields[key]?.key:edit[key]===fields[key];
    if(seen.has(key)&&!same)fields[key]=undefined;
    else Object.assign(fields,{[key]:edit[key]});
    seen.add(key);
  }
  return keys.length;
}

// Parse every sentence against the original questions.
export function reviseFlight(saved:Fields,input:string,names:PublicNames):Fields|undefined {
  const parts=replySentences(normalize(input));
  if(!parts.length)return;
  const fields={...saved};
  delete fields.unclear;
  const seen=new Set<keyof Fields>();
  for(const part of parts){
    const reply=flightInput(part).replace(/^\( *([^()]+?) *\)$/u,'$1');
    const {body,choice}=revision(reply.replace(/[, \p{Pd}]+пожалуйста$/u,''));
    if(choice)return parts.length===1?questionOption(saved,body,names):undefined;
    const edit=sentenceEdit(saved,flightText(body),names,parts.length>1);
    if(!edit)return;
    if(!mergeEdit(fields,edit,seen)&&parts.length>1)return;
  }
  if((seen.has('from')||seen.has('to'))&&!seen.has('unclearRoute'))delete fields.unclearRoute;
  if(fields.from&&fields.from.key===fields.to?.key){
    if(seen.has('from')&&!seen.has('to'))delete fields.from;
    else delete fields.to;
  }
  return fields;
}

function sentenceEdit(saved:Fields,text:string,names:PublicNames,combined:boolean):Fields|undefined {
  const patch={seller:saved.seller};
  // Reject X first. A bare replacement can then fill that particular gap.
  if(text.startsWith('не ')){
    const [rejected,replacement,extra]=text.slice(3).split(/,? а /u);
    if(extra!==undefined)return;
    // A bare rejection can share the unit of the replacement, even in
    // "не 2, а 3 или 4 взрослых". Parse the full replacement below.
    const options=shortCount(rejected.replace(/^(?:на|для) /u,''))?replacement?.split(alternative):undefined;
    const unit=options?.find(value=>!shortCount(value.trim()))??options?.at(-1);
    const field=editField(saved,rejected,names,unit);
    if(field){
      const cleared={...patch,[field]:undefined};
      if(!replacement)return cleared;
      // Other fields can change while the rejected field remains open.
      return parseEdit(cleared,replacement,names,saved)??(combined?undefined:cleared);
    }
    if(combined)return;
    if(/^не (?:на )?(?:#|~(?:,| а |$))/u.test(dateShape(text))||/^не \d{1,2}-?(?:го|е)(?!\p{L})/u.test(text))
      return {...patch,day:undefined};
  }
  const edit=parseEdit(patch,text,names,saved);
  if(edit||combined)return edit;
  // Even a malformed date correction supersedes the previous summary.
  if(/^(?:на |вылет |дата )?20\d\d (?:или|либо) /u.test(text))return {...patch,year:undefined};
  if(/^(?:не )?(?:на \d|\d{1,2}[./-]\d|20\d\d-|\d{1,2} (?:янв|фев|мар|апр|мая|июн|июл|авг|сен|окт|ноя|дек))/u.test(text))
    return {...patch,day:undefined};
}

// A city supplies a validated endpoint. A country or a single unknown
// name (null) can only clear it. Other prose falls outside the grammar.
function endpointName(names:PublicNames,text:string,explicit=true):City|null|undefined {
  const alias=text.replace(/[\p{Pd}'’]+/gu,' ');
  if(Object.hasOwn(names,alias)){
    const [key,term]=names[alias];
    if(/^city_[a-z]{3}$/.test(key))return {key,term};
    if(/^country_[a-z]{2}$/.test(key))return null;
  }
  if(explicit&&/^[\p{L}\p{Pd}]+$/u.test(text))return null;
}

// A bare catalogue name can fill exactly one open endpoint. With both
// filled, keep the route and require a direction before offering a code.
function bareEndpoint(fields:Fields,context:Fields,city:City|null){
  const {from,to}={...context,...fields};
  if(from&&to)fields.unclearRoute=true;
  else if(from||to)fields[from?'to':'from']=city??undefined;
  return fields;
}

function editField(saved:Fields,left:string,names:PublicNames,right=''){
  const city=endpointName(names,left);
  if(city&&city.key===saved.from?.key)return 'from';
  if(city&&city.key===saved.to?.key)return 'to';
  // Bare numbers answer the outstanding passenger question. A labelled
  // alternative ("3 взрослых", "3 мая") supplies its own unit instead.
  if(!saved.count&&shortCount(left)&&(!right||shortCount(revision(right).body.trimEnd())))return 'count';
  if(!sharedPassengerLabel(left,right)&&!/^(?:на )?~$/u.test(dateShape(left))&&!parseOption(saved,left,names))return;
  return choiceField(left,right);
}

// An explicit option can refer back past intervening fare details. It
// questions a field, never supplies a replacement from an untrusted tail.
function questionOption(saved:Fields,body:string,names:PublicNames,left=''){
  const fields={...saved};
  body=flightText(body);
  const field=editField(saved,body,names)??choiceField(left,body);
  if(!field)return {...fields,unclear:true};
  delete fields[field];
  if(field==='day'){
    for(const date of body.matchAll(dates)){
      const year=date[1]??date[6]??date[8];
      if(year&&year!==fields.year)delete fields.year;
    }
  }
  return fields;
}

function parseEdit(saved:Fields,text:string,names:PublicNames,context:Fields):Fields|undefined {
  if(!text.match(alternative))return parseOption(saved,text,names,context);
  // Keep a choice local to its clause. Never skip an unrecognized clause
  // to harvest a city or a date from another instruction.
  const fields={...saved},seen=new Set<keyof Fields>();
  for(const clause of text.replace(/, ?(?=(?:или|либо) )/gu,' ').split(/ *[,;] */u)){
    const edit=parseChoice({seller:saved.seller},clause,names,{...context,...fields});
    if(!edit)return;
    mergeEdit(fields,edit,seen);
  }
  return fields;
}

function routeOption(text:string,names:PublicNames):Pick<Fields,'from'|'to'>|undefined {
  const pair=text.trim().match(/^(из|в|до) (.+?) (из|в|до) (.+)$/u);
  if(!pair||(pair[1]==='из')===(pair[3]==='из'))return;
  const from=endpointName(names,pair[1]==='из'?pair[2]:pair[4]);
  const to=endpointName(names,pair[1]==='из'?pair[4]:pair[2]);
  if(from===undefined||to===undefined||from&&from.key===to?.key)return {};
  return {from:from??undefined,to:to??undefined};
}

function qualifyRoute(options:string[],names:PublicNames){
  // In "из А или Б в В" the first preposition governs both alternatives.
  // Restore it only for a list headed by a single explicit endpoint.
  const first=options[0].match(/^(из|в|до) (.+)$/u);
  const last=options.at(-1)!;
  if(first&&endpointName(names,first[2])!==undefined&&!/^(?:из|в|до) /u.test(last)&&/ (?:из|в|до) /u.test(last))
    options[options.length-1]=first[1]+' '+last;
}

// A common endpoint may be repeated in every pair, or stated once
// before or after a list of alternatives for the other endpoint.
function routeChoice(text:string,names:PublicNames){
  const options=text.split(alternative).map(value=>value.trim());
  if(options.length<2)return;
  qualifyRoute(options,names);
  const routes=options.map(value=>routeOption(value,names));
  const result:Pick<Fields,'from'|'to'>={from:undefined,to:undefined};
  if(routes.every(route=>route!==undefined)){
    for(const side of ['from','to'] as const){
      const city=routes[0][side];
      if(city&&routes.every(route=>route[side]?.key===city.key))result[side]=city;
    }
    return result;
  }
  const prefix=!!routes[0];
  const pair=prefix?routes[0]:routes.at(-1);
  if(!pair)return;
  const startsFrom=(prefix?options[0]:options.at(-1)!).startsWith('из ');
  const shared=prefix===startsFrom?'from':'to';
  for(const value of prefix?options.slice(1):options.slice(0,-1)){
    const side=value.match(/^(из|в|до) (.+)$/u);
    if(side&&(side[1]==='из')===(shared==='from'))return;
    if(!side&&choiceField('',value))return;
    if(endpointName(names,side?.[2]??value)===undefined)return side?result:undefined;
  }
  result[shared]=pair[shared];
  return result;
}

function trimDetails(text:string){
  return text.replace(/ +/gu,' ').trim().replace(/^и | и$/gu,'');
}

function withoutDeparture(value:string){
  return trimDetails(value.replace(/#/gu,'?').replace(dates,'#')
    .replace(/(?:^| )(?:(?:на|вылет) )?#(?: года?)?(?= |$)/gu,' '));
}

function dateChoice(text:string){
  const shape=dateShape(text);
  return dayChoice.test(shape)||yearChoice.test(shape);
}

// A following fare choice can have its own "или". Ignore only complete
// fare options here. details() still sees every alternative as written.
function departureWords(text:string){
  const choices=[...text.matchAll(alternative)];
  while(choices.length>1){
    const last=choices.pop()!;
    const fare=text.slice(last.index+last[0].length).trim();
    if(!fareField(fare,'start')||!fareDetails(fare))break;
    text=text.slice(0,last.index);
  }
  return trimDetails(withoutFare(text));
}

// A date or fare beside a route need not have its own comma.
// Only separate it when every remaining option is a whole endpoint or
// route. A bare word outside the catalogue could be another instruction.
function routeWithDetails(text:string,names:PublicNames){
  // Validate a date choice separately from any accompanying fare. Keep
  // the original words for details(), including the year and fare.
  const tail=text.match(/ (?:и )?((?:на )?\d.*)$/u);
  const dateTail=tail&&dateChoice(departureWords(tail[1]))?tail:undefined;
  const options=text.slice(0,dateTail?.index).split(alternative).map(value=>value.trim());
  const paths=options.map(value=>withoutDeparture(withoutFare(value)));
  if(!dateTail&&paths.every((path,i)=>path===options[i]))return;
  const last=paths.at(-1)!;
  qualifyRoute(paths,names);
  if(paths.at(-1)!==last&&endpointName(names,last.split(/ (?:из|в|до) /u,1)[0],false)===undefined)return;
  for(const path of paths){
    const pair=routeOption(path,names);
    if(pair&&Object.hasOwn(pair,'from'))continue;
    const single=path.match(/^(?:(из|в|до) )?(.+)$/u);
    if(!single||endpointName(names,single[2],!!single[1])===undefined)return;
  }
  return {path:paths.join(' или '),values:options.join(', ')+(dateTail?.[0]??'')};
}

function parseChoice(saved:Fields,text:string,names:PublicNames,context:Fields):Fields|undefined {
  if(!text.match(alternative))return parseOption(saved,text,names,context);
  // The loose passenger matcher also catches unsupported counts to
  // revoke them. It must not turn arbitrary words into a valid clause.
  const validCounts=[...text.matchAll(passengers)].every(m=>shortCount(m[1]??m[2]));
  // Keep the other explicit details beside a date or fare choice too.
  const fares=withoutDeparture(text);
  const departureOnly=departureWords(text);
  const city=departureOnly.match(/^(.+?) (?:и )?((?:из|в|до) (.+))$/u);
  const dateList=city&&endpointName(names,city[3])!==undefined?city[1]:departureOnly;
  const fareChoice=fares!==text&&fares.split(alternative).every(value=>value.trim()&&
    (shortCount(value.trim())||fareDetails(value)))&&fareDetails(fares);
  if(validCounts&&(fareChoice||dateList!==text&&dateChoice(dateList))){
    const fields={...saved};
    details(fields,text);
    return city&&dateList===city[1]?parseOption(fields,city[2],names,context):fields;
  }
  const routeDetails=validCounts&&routeWithDetails(text,names);
  if(routeDetails){
    saved={...saved};
    details(saved,routeDetails.values);
    text=routeDetails.path;
    if(!text.match(alternative))return parseOption(saved,text,names,context);
  }
  const [option,...others]=text.split(alternative);
  const right=others[0];
  // "В Сочи на 19 или 20 мая" has the same boundary without a comma.
  const prefix=option.match(/^(.+?) (?:и )?(?=на \d)/u);
  if(prefix){
    const edit=parseOption(saved,prefix[1],names,context);
    if(!edit)return;
    saved=edit;
    text=text.slice(prefix[0].length);
  }
  const left=option.slice(prefix?.[0].length??0).replace(/[, (]+$/u,'');
  const route=routeChoice(text,names);
  if(route)return {...saved,...route};
  // A bare list answers the open question, even when only the second
  // city is known or has a preposition. It cannot supply a new route.
  const current={...context,...saved};
  if(endpointName(names,left,false)!==undefined&&others.every(value=>endpointName(names,value.trim(),false)!==undefined))
    return bareEndpoint({...saved},context,null);
  const bare=endpointName(names,left);
  if((!current.from||!current.to)&&(bare||
    bare===null&&endpointName(names,right.trim().replace(/^(?:из|в|до) /u,''))))return {...saved};
  const field=editField(current,left,names,right);
  if(!field)return;
  // Keep the new day or opposite endpoint only when the alternatives
  // vary a single field. A second full route can change both endpoints.
  const years=field==='year'&&/^(?:на )?#(?: года)?$/u.test(dateShape(left))&&
    others.every(value=>yearOnly.test(value.trim().replace(/^(?:на|в) /u,'')));
  const cities=(field==='from'||field==='to')&&choiceField(left)===field&&
    others.every(value=>endpointName(names,value.trim().replace(field==='from'?/^из /u:/^(?:в|до) /u,'')));
  const fields=(years||cities?parseOption(saved,left,names,context):undefined)??{...saved};
  if(field==='day'&&dayChoice.test(dateShape(text)))details(fields,text);
  else fields[field]=undefined;
  return fields;
}

function parseOption(saved:Fields,text:string,names:PublicNames,context=saved):Fields|undefined {
  const fields={...saved};
  delete fields.unclear;
  const ordinal=text.match(/^(?:на )?(\d{1,2})-?(?:го|е)$/u);
  if(ordinal)return {...fields,day:context.day&&context.day.slice(0,3)+ordinal[1].padStart(2,'0')};
  const year=text.match(yearOnly);
  if(year)return {...fields,year:year[1]};
  const people=shortCount(text);
  if(people)return {...fields,...people};
  const stripped=withoutFare(text).replace(dates,' ')
    .replace(/(?<!\p{L})(?:туда и обратно|в одну сторону|только взрослые)(?!\p{L})/gu,' ');
  const remaining=stripped.replace(/[,;\s]+/gu,' ').trim();
  const cities:City[]=[];
  let bare:City|null|undefined;
  const unresolved=new Set<'from'|'to'>();
  const endpoint=(prefix:string)=>prefix==='из'?'from':'to';
  for(const part of remaining.split(/(?<!\p{L})(?=(?:из|в|до) )/u)){
    // Keep words such as "и" inside a catalogue name. Elsewhere they
    // can connect route, departure and fare fields.
    const phrase=part.trim();
    const value=Object.hasOwn(names,phrase.replace(/^(?:из|в|до) /u,''))?phrase:
      phrase.replace(/(?<![\p{L}\d])(?:на|для|вылет|года?|и)(?![\p{L}\d])/gu,' ').replace(/ +/gu,' ').trim();
    if(!value)continue;
    const match=value.match(/^(?:(из|в|до) )?(.+)$/u)!;
    const city=endpointName(names,match[2],!!match[1]);
    if(!match[1]&&city!==undefined&&phrase===remaining){
      bare=city;
      break;
    }
    if(!city){
      // An unknown explicit endpoint vetoes that side only. If the rest
      // is unrelated, keep the veto without applying any other changes.
      if(!match[1]||city===undefined)return unresolved.size?fields:undefined;
      const side=endpoint(match[1]);
      unresolved.add(side);
      fields[side]=undefined;
      continue;
    }
    cities.push({...city,previous:match[1]});
  }
  if(bare===undefined&&!cities.length&&!unresolved.size&&stripped===text)return;
  // Do not infer a side for a bare name beside an unresolved endpoint.
  if(unresolved.size&&cities.some(city=>!city.previous))return fields;
  if(bare!==undefined)bareEndpoint(fields,context,bare);
  else route(fields,cities.filter(city=>!city.previous||!unresolved.has(endpoint(city.previous))));
  details(fields,text);
  if(text.includes('в одну сторону'))fields.returnTrip=false;
  if(text.includes('только взрослые'))fields.children=false;
  return fields;
}

// The public form stores base64 of the percent-encoded display names. IATA
// codes alone are silently discarded. Never copy session IDs or login URLs.
function sellerLink(from:City,to:City,date:string,count:number){
  const encoded=(city:City)=>Buffer.from(encodeURIComponent(city.term)).toString('base64');
  const code=(city:City)=>city.key.slice(5).toUpperCase();
  const sd=date.slice(8)+date.slice(5,7)+date.slice(2,4);
  return form+'?'+new URLSearchParams({fc:encoded(from),fia:code(from),tc:encoded(to),tia:code(to),
    a:String(count),c:'0',i:'0',sd,cl:'Y',v:'avia',ov:'1'});
}

export function flightQuestion(fields:Fields){
  const missing=[];
  if(!fields.from)missing.push('откуда летим');
  if(!fields.to)missing.push('куда летим');
  if(fields.from&&fields.to&&fields.unclearRoute)missing.push('какой город меняем — вылета или прилёта');
  if(!departure(fields))missing.push(fields.day&&!fields.year?'год вылета':fields.year?'дата вылета':'дата вылета с годом');
  if(!fields.count)missing.push('сколько взрослых');
  if(!fields.economy)missing.push('класс перелёта (ответьте «Эконом»)');
  if(!fields.baggage)missing.push('с багажом или без багажа');
  if(fields.children)missing.push('только взрослые');
  if(fields.returnTrip)missing.push('в одну сторону');
  if(!missing.length)return fields.unclear?'Какой вариант выбрать?':undefined;
  if(missing.length===1)return missing[0][0].toUpperCase()+missing[0].slice(1)+'?';
  return 'Уточните, пожалуйста, '+missing.join(', ')+'?';
}

export function flightSummary(fields:Fields){
  const {from,to,seller,count,baggage,economy,year,day}=fields;
  const path=from&&to?`${from.term} → ${to.term}`:from?'Вылет — '+from.term:to?'Прибытие — '+to.term:undefined;
  let date=departure(fields);
  if(!date&&year)date=year+' г.';
  if(!year&&day&&departure({...fields,year:'2000'}))date=Number(day.slice(3))+' '+months[Number(day.slice(0,2))-1];
  return [path,seller,date,count&&`взрослых: ${count}`,economy&&'эконом',baggage].filter(Boolean).join(', ');
}

// The standalone parser retains its partial-query contract. The bridge
// requires a complete set of fields before using a query for research.
export function flightResult(fields:Fields):Flight {
  const {from,to,seller,count,economy,baggage}=fields;
  const unclear={clarify:flightQuestion(fields)??'Уточните, откуда и куда летим.'};
  if(!from||!to)return unclear;
  const base=publicQuery({kind:'flights',subjects:[from.key,to.key,'alfa_travel']},
    new Map([[from.key,from.term],[to.key,to.term],['alfa_travel',seller]]));
  if(!base)return unclear;
  if(fields.children||fields.returnTrip||economy===false)
    return {clarify:'Для поиска через Альфа-Тревел уточните один перелёт в одну сторону для взрослых в экономклассе.'};
  const date=departure(fields);
  const query=[base,date,count&&`взрослых: ${count}`,economy&&'эконом',baggage].filter(Boolean).join(' ');
  return {query,link:date&&count&&economy?sellerLink(from,to,date,count):undefined};
}

export function flightRequest(input:string,names:PublicNames){
  const fields=flightFields(input,names);
  return fields?flightResult(fields):undefined;
}

export function flightReply(flight:Flight,answer?:string){
  if(flight.clarify!==undefined)return flight.clarify;
  const result=answer?`По открытым источникам: ${answer}\nТариф Альфа-Тревел не подтверждён.`:
    'Не удалось проверить цену Альфа-Тревел. Можно сравнить на сайте авиакомпании, в Авиасейлс или Яндекс Путешествиях.';
  return `${flight.query}\n${result}\nПроверить в Альфа-Тревел (багаж уточните в тарифе):\n${flight.link??form}`;
}
