import type {TrustedTurn} from './contracts.ts';
import type {Evidence} from './research.ts';

// Editorial suggestions only. No provider, rating, venue or availability data.
const films=[
  {title:'Я шагаю по Москве',reason:'для лёгкой прогулки по летнему городу',domestic:true},
  {title:'Достать ножи',reason:'можно наперегонки вычислять убийцу'},
  {title:'Курьер',reason:'если хочется иронии и разговоров после титров',domestic:true},
  {title:'Амели',reason:'для уютного вечера с маленькими парижскими чудесами'},
  {title:'Марсианин',reason:'если интересно, как выжить на одной изобретательности'},
  {title:'Отель „Гранд Будапешт“',reason:'ради абсурдных погонь и ярких декораций'},
  {title:'Невероятная жизнь Уолтера Митти',reason:'за путешествия и смелость начать заново'},
  {title:'Прибытие',reason:'для неспешной загадки о языке и времени'},
  {title:'Повар на колёсах',reason:'за добрый юмор и аппетитное путешествие'},
  {title:'Форд против Феррари',reason:'ради азарта гонок и дружбы двух упрямцев'},
  {title:'Патерсон',reason:'чтобы заметить поэзию в повседневных мелочах'},
  {title:'Шарада',reason:'если хочется парижской интриги с юмором'},
];

export type Selection={foreign:boolean;cinema:boolean;evening:boolean;after?:string;day?:string;excluded:Set<string>;shown:string[]};
type Topic=Selection & {epoch:number;message:number;expires:number};
const localDate=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Tomsk'});
const open=/^(?:(?:подбери|посоветуй|предложи) (?:нам |мне )?(?:что посмотреть|фильмы?|кино)|что посмотреть|какой фильм посмотреть)(?: (?:сегодня|завтра))?(?: (?:вечером|на вечер))?$/u;
const more=/^(?:эти (?:тоже )?не нравятся|(?:давай |только )?(?:еще(?: варианты)?|другие(?: варианты)?|что-нибудь другое|(?:еще |что-нибудь )?зарубежное|зарубежные фильмы))$/u;
const only=/(?:^| )только в (?:кинотеатре|кино)(?: после ((?:[01]\d|2[0-3]):[0-5]\d))?$/u;

// One gateway owns exactly one account and forum. Keep only the active
// selection per topic, and never persist an inferred preference.
export class FilmDialogues {
  private topics=new Map<string,Topic>();
  begin({origin,sessionKey}:TrustedTurn,input:string,date:number):Selection|undefined {
    const message=Number(origin.message),now=Date.now();
    const last=this.topics.get(sessionKey);
    if(last && last.epoch===origin.epoch && last.message>=message)return;
    const prior=last && last.epoch===origin.epoch && last.expires>now?last:undefined;
    this.topics.delete(sessionKey);
    const text=input.toLowerCase().replaceAll('ё','е').trim().replace(/[.!?]+$/u,'')
      .replace(/^гестия[, ]+/u,'').replace(/[,\s]+/gu,' ');
    const cinema=text.match(only);
    const request=text.slice(0,cinema?.index).replace(/[.!?]+$/u,'');
    const first=open.test(request);
    const refine=request.replace(/^эти (?:тоже )?не нравятся /u,'');
    if(!first&&!(cinema&&!request)&&!(prior&&more.test(refine)))return;
    const previous=first?undefined:prior;
    const day=first&&/завтра|сегодня/u.test(text)?
      localDate.format((date+(text.includes('завтра')?86400:0))*1000):previous?.day;
    const excluded=new Set(previous?.excluded);
    // Narrowing the schedule alone does not reject a film that still fits.
    if(previous&&request)for(const title of previous.shown)excluded.add(title);
    const selection:Topic={epoch:origin.epoch,message,expires:now+30*60*1000,day,
      cinema:!!cinema||!!previous?.cinema,after:cinema?.[1]??previous?.after,
      evening:request.includes('вечер')||!!previous?.evening,
      foreign:refine.includes('зарубеж')||!!previous?.foreign,excluded,shown:[]};
    this.topics.set(sessionKey,selection);
    return selection;
  }
}

const normalize=(s:string)=>s.toLowerCase().replaceAll('ё','е').replace(/\s+/gu,' ').trim();
const numericDate=(day:string)=>day.split('-').reverse().join('.');

function listing({day,after,evening,foreign,excluded}:Selection,evidence?:Evidence){
  if(!evidence)return;
  // A citation identifies a page, not every detail in the model's summary.
  // Use a whole matching line so a time cannot migrate to a different film.
  for(const line of evidence.answer.split('\n')){
    const text=normalize(line);
    const titles=[...text.matchAll(/(?<!кинотеатр[ае]? )«([^»]+)»/gu)];
    if(titles.length!==1)continue;
    const title=titles[0][1];
    if(excluded.has(title))continue;
    if(foreign&&!films.some(f=>!f.domestic&&normalize(f.title)===title))continue;
    const times=text.match(/(?<!\d)(?:[01]?\d|2[0-3]):[0-5]\d(?!\d)/gu)?.map(t=>t.padStart(5,'0'));
    if(!times?.length||times.some(t=>after&&t<=after||evening&&t<'18:00'))continue;
    const dates=text.match(/\d{4}-\d\d-\d\d|\d\d\.\d\d\.\d{4}/gu);
    if(day&&(!dates?.length||dates.some(d=>d!==day&&d!==numericDate(day))))continue;
    const source=evidence.sources.find(s=>s.snippet.split('\n').some(row=>normalize(row)===text));
    if(source)return {line:line.trim(),title,source};
  }
}

export function filmReply(request:Selection,evidence:Evidence|undefined,failed:boolean){
  const session=listing(request,evidence);
  const day=request.day?' на '+numericDate(request.day):'';
  const time=request.after?' после '+request.after:'';
  const notice=session?'По афише\n'+session.line:
    (failed?'Не удалось проверить афишу. ':'')+'Не могу подтвердить сеансы'+day+time+'.';
  const picks=request.cinema?[]:films.filter(f=>!(request.foreign&&f.domestic)&&
    !request.excluded.has(normalize(f.title))).slice(0,3);
  const ideas=picks.length?[request.foreign?'Зарубежные фильмы для дома':'Идеи для дома',
    ...picks.map(f=>'«'+f.title+'» — '+f.reason+'.')].join('\n'):request.cinema?'':'Новых вариантов в этой подборке не осталось. Какой жанр попробовать дальше?';
  const titles=picks.map(f=>normalize(f.title));
  if(session)titles.push(session.title);
  return {text:[ideas,notice].filter(Boolean).join('\n\n'),sources:session?[session.source]:[],titles};
}
