import {matchedNames,publicQuery,type PublicNames} from './research.ts';

const form='https://alfabank.ru/travel/avia/';
const months='января февраля марта апреля мая июня июля августа сентября октября ноября декабря'.split(' ');
const adults:Record<string,number>={один:1,одного:1,два:2,двое:2,двух:2,двоих:2,три:3,трое:3,трех:3,троих:3};
type City={key:string;term:string;previous?:string};
type Flight={query?:string;link?:string;clarify?:string};

const calendarDate=/(?<![\p{L}\d_.])(?:(20\d\d)-(\d\d)-(\d\d)|(\d{1,2})(?:\.(\d{1,2})\.|(?:-го)? (\p{L}+) )(20\d\d))(?![\p{L}\d_])/gu;
function departure(text:string){
  const dates=[...text.matchAll(calendarDate)];
  if(dates.length!==1)return;
  const before=text.slice(0,dates[0].index);
  if(!/(?:^|\s)(?:на|вылет|вылетом|билеты|авиабилеты|рейс|перелет) $/u.test(before))return;
  const [,y,m,d,day,month,name,year]=dates[0];
  const iso=[y??year,m??month??String(months.indexOf(name)+1),d??day].map(v=>v.padStart(2,'0')).join('-');
  const date=new Date(iso+'T00:00:00Z');
  if(Number.isFinite(+date)&&date.toISOString().startsWith(iso))return iso;
}

const passengers=/(?<![\p{L}\d])(?:(один|одного|два|двое|двух|три|трое|трех|[1-9]) (?:взрослых|взрослого|взрослый|человек[а]?|пассажир[аов]*)|(?:на|для) (двоих|троих))(?!\p{L})/gu;
function party(text:string){
  const matches=[...text.matchAll(passengers)];
  if(matches.length!==1)return;
  const word=matches[0][1]??matches[0][2];
  return adults[word]??Number(word);
}

// After a sentence boundary only accept a list made entirely of fare details.
function fareDetails(text:string){
  return !text.replace(passengers,'').replace(/(?<!\p{L})(?:эконом(?:[- ]?класс)?|без багажа|с багажом|и)(?!\p{L})/gu,'').replace(/[,\s]/gu,'');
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

// Only an explicit flight request can trigger a lookup without a tool call.
// Resolve from the participant's words, even if configured terms hide a city
// under another key. Neither stored trips nor model arguments supply fields.
export function flightRequest(input:string,names:PublicNames):Flight|undefined {
  const words=input.toLowerCase().replaceAll('ё','е').replace(/[\r\n\u2028\u2029]+/gu,';').replace(/\s+/gu,' ');
  if(/(?<!\p{L})(?:отмени поиск|не (?:надо |нужно )?(?:искать|ищи|смотри|проверяй|отправляй|передавай))(?!\p{L})/u.test(words))return;
  const command=/(?<!\p{L})(?:найди|поищи|посмотри|проверь|подбери|ищи|сравни|можешь (?:найти|поискать|посмотреть|проверить))(?!\p{L})/gu;
  const request=[...words.matchAll(command)].find(m=>{
    const [clause]=words.slice(m.index,m.index+120).split(/[,!?;]|\.(?!\d)| (?:и|а|но) /u);
    return /(?<!\p{L})(?:авиабилет|билет|рейс|перелет)/u.test(clause);
  });
  if(!request||/(?<!\p{L})(?:не|нельзя|отмени) $/u.test(words.slice(0,request.index)))return;
  const [first,...rest]=words.slice(request.index).split(/[!?;]|\.(?!\d)/u);
  // Resolve both cities in the route itself. Later clauses can supply only
  // complete fare fields, never a city from another instruction.
  const [route,...clauses]=first.split(/,| (?:и|а|но) /u);
  let sentence=route;
  for(const part of clauses){
    const clause=part.trim();
    const dateOnly=/^(?:на|вылет) #(?: года)?$/u.test(clause.replace(calendarDate,'#'));
    if(!fareDetails(clause)&&!dateOnly&&!/^через альфа[\p{Pd} ]?тр[ае]вел$/u.test(clause))break;
    sentence+=' '+clause;
  }
  if(/(?<!\p{L})(?:не|нельзя|отмени)(?!\p{L})/u.test(sentence))return;
  const matches=[...matchedNames(names,sentence)];
  if(!matches.some(m=>m.key==='alfa_travel'))return;
  if(rest[0]&&fareDetails(rest[0]))sentence+=' '+rest[0];
  const text=sentence.replace(/\S+/gu,t=>/[@_/\\]|:\S/u.test(t)?',':t).replace(/\s+/gu,' ').trim();
  const cities=matches.filter(m=>/^city_[a-z]{3}$/.test(m.key));
  const unclear={clarify:'Уточните, откуда и куда летим через Альфа-Тревел. В одном сообщении укажите маршрут, дату с годом, число взрослых, класс и багаж.'};
  if(cities.length!==2||cities[0].key===cities[1].key)return unclear;
  const [from,to]=cities[1].previous==='из'||cities[0].previous==='в'?cities.reverse():cities;
  if(from.previous==='в'||to.previous==='из')return unclear;
  const base=publicQuery({kind:'flights',subjects:[from.key,to.key,'alfa_travel']},new Map(matches.map(m=>[m.key,m.term])));
  if(!base)return unclear;
  if(/обратно|туда[- ]обратно|ребен|дет[еиья]|младен|бизнес|премиум|первый класс/u.test(first))
    return {clarify:'Для поиска через Альфа-Тревел уточните один перелёт в одну сторону для взрослых в экономклассе.'};
  const date=departure(text),count=party(text);
  const economy=/(?:^|[^\p{L}])эконом(?:класс)?(?!\p{L})/u.test(text);
  const baggage=/без багажа/u.test(text)?'без багажа':/с багажом/u.test(text)?'с багажом':undefined;
  const query=[base,date,count&&`взрослых: ${count}`,economy&&'эконом',baggage].filter(Boolean).join(' ');
  return {query,link:date&&count&&economy?sellerLink(from,to,date,count):undefined};
}

export function flightReply(flight:Flight,answer?:string){
  if(flight.clarify)return flight.clarify;
  const result=answer?`По открытым источникам: ${answer}\nТариф Альфа-Тревел не подтверждён.`:
    'Не удалось проверить цену Альфа-Тревел. Можно сравнить на сайте авиакомпании, в Авиасейлс или Яндекс Путешествиях.';
  return `${flight.query}\n${result}\nПроверить в Альфа-Тревел (багаж уточните в тарифе):\n${flight.link??form}`;
}
