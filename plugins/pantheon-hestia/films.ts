import type {TrustedTurn} from './contracts.ts';
import type {Evidence,Source} from './research.ts';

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

export type Selection={foreign:boolean;cinema:boolean;evening:boolean;after?:string;day?:string;requestedAt:string;excluded:Set<string>;shown:string[]};
type Topic=Selection & {epoch:number;message:number;expires:number};
// Compare local YYYY-MM-DD HH:mm values at the precision of a listing.
const localClock=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Tomsk',year:'numeric',month:'2-digit',
  day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
const open=/^(?:(?:подбери|посоветуй|предложи) (?:нам |мне )?(?:что посмотреть|фильмы?|кино)|что посмотреть|какой фильм посмотреть)(?: (?:сегодня|завтра))?(?: (?:вечером|на вечер))?$/u;
const refusal=/^эти (?:фильмы )?(?:тоже )?не (?:нравятся|понравились)(?: |$)/u;
const more=/^(?:(?:еще|другие)(?: варианты| фильмы)?|что нибудь другое)$/u;
const foreign=/^(?:(?:еще|что нибудь|что то) )?(?:зарубежн|иностранн)(?:ое(?: кино)?|ые(?: фильмы)?|ый фильм)$/u;
const only=/(?:^| )(?:давай(?:те)? )?только (?:в кинотеатре?|в кино|кинотеатр)(?: после ([01]?\d|2[0-3])(?::([0-5]\d))?)?$/u;

const normalize=(s:string)=>s.toLowerCase().replaceAll('ё','е').replace(/\s+/gu,' ').trim();
function dialogueText(input:string){
  return normalize(input.normalize('NFKC').replace(/[,.;!?…\p{Pd}]|:(?!\d)/gu,' '))
    .replace(/(?:^| )(?:пожалуйста|плиз|если можно|будь добра|будьте добры)(?= |$)/gu,'')
    .trim().replace(/^гестия /u,'');
}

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
    const text=dialogueText(input);
    const cinema=text.match(only);
    const request=text.slice(0,cinema?.index);
    const first=open.test(request);
    const refine=request.replace(refusal,'').replace(/^давай(?:те)? /u,'').replace(/^только /u,'');
    const abroad=foreign.test(refine);
    const followUp=abroad||more.test(refine)||(!refine&&refusal.test(request));
    if(!first&&!(cinema&&!request)&&!(prior&&followUp))return;
    const previous=first?undefined:prior;
    const requestedAt=localClock.format(date*1000);
    const day=first&&/завтра|сегодня/u.test(text)?
      localClock.format((date+(text.includes('завтра')?86400:0))*1000).slice(0,10):previous?.day;
    const excluded=new Set(previous?.excluded);
    // Schedule changes keep the shown picks available for a later refusal,
    // even if the narrowed search returns no screenings.
    const shown=previous&&!request?[...previous.shown]:[];
    if(previous&&request)for(const title of previous.shown)excluded.add(title);
    const after=cinema?.[1]?cinema[1].padStart(2,'0')+':'+(cinema[2]??'00'):previous?.after;
    const selection:Topic={epoch:origin.epoch,message,expires:now+30*60*1000,day,requestedAt,after,
      cinema:!!cinema||!!previous?.cinema,
      evening:request.includes('вечер')||!!previous?.evening,
      foreign:abroad||!!previous?.foreign,excluded,shown};
    this.topics.set(sessionKey,selection);
    return selection;
  }
}

const numericDate=(day:string)=>day.split('-').reverse().join('.');

const screening=/^(\d{4}-\d\d-\d\d|\d\d\.\d\d\.\d{4}) «([^«»]+)» в кинотеатре(?: «([^«»]+)»)? в ((?:[01]?\d|2[0-3]):[0-5]\d)\.?$/u;

// A title or a separate line can qualify the entire schedule. Only neutral
// labels can be discarded without changing what the rows say.
const heading=/^(?:киноафиша|афиша(?: кино)?|кино|кинотеатр(?: «[^«»]+»)?|сеансы|расписание(?: сеансов)?):?$/u;
function rows(text:string){
  const result:string[]=[];
  for(const line of text.split('\n')){
    if(!line.trim()||heading.test(normalize(line)))continue;
    // Extraction can flatten a neutral heading and several rows onto one line.
    const parts=line.trim().split(/\s+(?=(?:\d{4}-\d\d-\d\d|\d\d\.\d\d\.\d{4})\s+«)/u);
    if(parts.length>1&&heading.test(normalize(parts[0])))parts.shift();
    if(!parts.every(part=>screening.test(normalize(part))))return [];
    result.push(...parts);
  }
  return result;
}

// Keep the full batch local to this lookup. Tool JSON exposes only Zeus's citations.
const openedPages=Symbol('opened film pages');
type FilmEvidence=Evidence & {[openedPages]?:Set<Source>};
export function filmEvidence(evidence:Evidence,opened:Set<Source>):FilmEvidence{
  return {...evidence,[openedPages]:opened};
}

// A qualified page can only veto. Read the dated, quoted fields and start
// even with intervening punctuation or prose, without crossing another date.
const possibleScreening=/(\d{4}-\d\d-\d\d|\d\d\.\d\d\.\d{4})[^«»\d]*«([^«»]+)»[^«»\d]*(?:«([^«»]+)»[^«»\d]*)?((?:[01]?\d|2[0-3]):[0-5]\d)/gu;
function identity([,date,name,venue,start]:RegExpMatchArray){
  const iso=date.includes('.')?date.split('.').reverse().join('-'):date;
  return {iso,title:name.trim(),venue:venue?.trim(),time:start.padStart(5,'0')};
}

function listing({day,after,evening,foreign,excluded,requestedAt}:Selection,evidence?:FilmEvidence){
  if(!evidence)return;
  const pages:{source:Source;lines:string[]}[]=[],uncertain:ReturnType<typeof identity>[]=[];
  for(const source of evidence[openedPages]??evidence.sources){
    // research.cited slices without a truncation flag. Even an uncited page
    // could have lost a cancellation for any screening in this batch.
    if(source.title.length>=200||source.snippet.length>=800)return;
    const lines=heading.test(normalize(source.title))?rows(source.snippet):[];
    // Groq can put all or part of the first row in the page title.
    if(!lines.length)uncertain.push(...Array.from(normalize(source.title+' '+source.snippet).matchAll(possibleScreening),identity));
    else if(evidence.sources.includes(source))pages.push({source,lines:lines.map(normalize)});
  }
  // Require the same complete cinema listing in the answer and a cited page.
  for(const line of rows(evidence.answer)){
    const text=normalize(line);
    const match=text.match(screening);
    if(!match)continue;
    const {iso,title,venue,time}=identity(match);
    if(!title||excluded.has(title))continue;
    if(foreign&&!films.some(f=>!f.domestic&&normalize(f.title)===title))continue;
    if(after&&time<=after||evening&&time<'18:00')continue;
    // Round-trip to reject impossible dates that Date rolls into the next month.
    if(new Date(iso).toJSON()?.slice(0,10)!==iso)continue;
    if((day&&iso!==day)||iso+' '+time<=requestedAt)continue;
    // Another opened copy may qualify this exact row even when Zeus omitted
    // it from the citations. Such a copy can veto a match, never establish one.
    if(uncertain.some(other=>other.iso===iso&&other.title===title&&other.time===time&&
      (!venue||!other.venue||other.venue===venue)))continue;
    const page=pages.find(p=>p.lines.includes(text));
    if(page)return {line:line.trim(),title,source:page.source};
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
