import {randomBytes} from 'node:crypto';
import type {TrustedTurn} from './contracts.ts';
import type {Message} from './plans.ts';
import {matchedNames,type PublicNames} from './research.ts';
import {cancelled,flightFields,flightQuestion,flightResult,flightSummary,normalize,reviseFlight,type Fields,type Flight} from './flights.ts';

type Draft={topic:string;fields:Fields;after:number;issued:number;expires:number;code?:string;claimed?:boolean};
type Decision={flight:Flight;draft?:Draft;trip?:boolean;consumed?:boolean};
const silent={clarify:''};
const lifetime=600000;
const topicKey=({origin:o}:TrustedTurn)=>JSON.stringify([o.account,o.forum,o.topic,o.epoch]);
const key=(turn:TrustedTurn)=>topicKey(turn)+':'+turn.origin.actor;
const explicitTrip=/(?:^|[.!?;,]| и )\s*(?:веди|учитывай|записывай|начни вести|перестань вести|не веди) расходы (?:на |по |для |в )?поездк\p{L}*/iu;
// Apostrophes inside city names are part of the spelling, not quotation.
const quotes=/(?!['’])\p{Quotation_Mark}|[<>`]|(?<![\p{L}\p{M}])['’]|['’](?![\p{L}\p{M}])/gu;
const confirmation=/^подтверждаю поиск ([a-f0-9]{8})$/u;
const attempted=/(?:подтверждаю|подтверди|подтверждение)\s+поиск/iu;
const flightIntent=/(?:билет|рейс|перелет)/u;
const seller=/(?:альфа[\p{Pd} ]?тр[аеэ]вел|alfa travel)/u;
const cancelReply=/^(?:отмена|отмени|хватит|стоп|не надо|не нужно|уже не надо|передумал[аи]?|забудь)(?: поиск| искать)?[.!]?$/u;
const assent=/^(?:да|ага|конечно|давай(?:те)?|ок|окей|ok|хорошо|поехали|верно|правильно|договорились|подходит)(?!\p{L})/u;
const approval=/(?<![\p{L}\d])(?:подтверждаю|подтверждаем|одобряю|соглас(?:ен|на|ны)|код [a-z0-9]+|[a-f0-9]{8}|(?=[a-z0-9]*\d)[a-z0-9]{8})(?![\p{L}\d])/u;
const flightSubject=/(?<!\p{L})(?:авиабилет|билет(?!ы? (?:на концерт|в кино|в театр))|рейс|перелет|вылет|маршрут|аэропорт|багаж|поиск|вариант|параметр|услови)/u;
const lookup=/^(?:ищи|проверь|найди|поищи|посмотри|сравни|покажи)(?: (.*))?$/u;
const separateSubject=/^(?:расход|бюджет|музе|погод|отел|гостиниц|ресторан|кафе|кино|фильм|сериал|концерт|билеты? (?:на концерт|в кино|в театр))/u;
const independent=/^(?:расскажи|напомни|запиши|добавь|веди|сколько|когда|где|что|купил[аи]?|потратил[аи]?) /u;
const edit=/^(?:поменяй|измени|исправь|поправь|замени|перенеси|поменяем|изменим) /u;
const field=/^(?:дат[ау](?! встреч)|день|город|пункт|направление|откуда|куда|отправление|прибытие|класс|тариф|эконом|(?:пассажир|взросл|багаж|вылет|маршрут)\p{L}*)(?!\p{L})/u;
const modifier=/^(?:\d|(?:на|в|из|до|через|для|с|без|по|туда|обратно|их|это|его|эти|так|там|пожалуйста|дешевле|подешевле)(?!\p{L}))/u;

function startsWithCity(words:string,names:PublicNames){
  const first=matchedNames(names,words).next().value;
  return first&&!first.previous&&first.key.startsWith('city_');
}

// Assent followed by a search still refers to the draft unless it names
// a separate task. Without assent, guard flight subjects and constraints.
function draftReply(text:string,names:PublicNames){
  const words=(text.match(/[\p{L}\d]+/gu)??[]).join(' ').replace(/^(?:гестия |пожалуйста |я |все )+/u,'');
  // Check a qualification for a separate command before treating it as
  // an objection. Only reviseFlight may extract replacement fields.
  const [lead,condition]=words.split(/ (?:но|однако|только)(?: |$)/u,2);
  const qualified=condition!==undefined&&(lead.split(' ').every(word=>assent.test(word))||approval.test(lead));
  const request=(qualified?condition:words.replace(assent,'')).replace(/^нет(?!\p{L})/u,'').trim().replace(/^(?:пожалуйста |я )+/u,'');
  const flight=flightSubject.test(request);
  const search=request.match(lookup),confirm=approval.test(words);
  if(qualified){
    const subject=search?.[1]??(edit.test(request)?request.replace(edit,''):'');
    if(independent.test(request)||separateSubject.test(subject)||
      /^(?:дат[ау] |время )?(?:встреч|напоминани|событи)/u.test(subject))return;
    return 'reject';
  }
  if(!confirm){
    if(search){
      const subject=search[1]??'';
      if(separateSubject.test(subject))return;
      if(assent.test(words)||!subject||flight||seller.test(subject)||field.test(subject)||
        modifier.test(subject)||startsWithCity(subject,names))return 'assent';
      return;
    }
    if(independent.test(request))return;
  }
  if(/^(?:нет|отклоняю|передумал[аи]?|не подходит|не согласен|не согласна|не подтверждаю)(?!\p{L})/u.test(words)||
    flight&&/(?:^не | не (?:подходит|устраивает|тот|та|верн))/u.test(words))return 'reject';
  if(edit.test(request)){
    const subject=request.replace(edit,'');
    if(flight||field.test(subject)||modifier.test(subject)||startsWithCity(subject,names))return 'reject';
    return;
  }
  if(confirm||assent.test(words))return 'assent';
  // An unsupported correction must revoke the old code even if no new
  // field can be parsed. Never infer a replacement from this fallback.
  if(field.test(request)||startsWithCity(request.replace(/^(?:из|в|до) /u,''),names))return 'reject';
  if(flight||seller.test(request))return 'assent';
}

// A separately named trip can coexist with a flight request. Exclude its
// label before parsing, even if the label itself looks like a flight command.
function withoutTripLabel(text:string){
  const trip=explicitTrip.exec(text);
  if(!trip)return text;
  const end=trip.index+trip[0].length;
  return text.slice(0,end)+text.slice(end).replace(/^\s+(?:«[^«»]*»|‹[^‹›]*›|“[^“”]*”|„[^„“]*“|"[^"]*"|‘[^‘’]*’|'[^']*')(?=\s*(?:[.!?;,]|и |$))/u,'');
}

export class FlightDrafts {
  private drafts=new Map<string,Draft>();
  private decisions=new WeakMap<TrustedTurn,Decision>();

  // Decide once, when the original message is admitted. Never reinterpret a
  // pending run using a later route, a model argument or a voice transcript.
  observe(turn:TrustedTurn,msg:Message & {entities?:unknown},participant:string,names:PublicNames,verifiedVoice=false){
    const now=Date.now();
    for(const [id,draft] of this.drafts)if(draft.expires<=now)this.drafts.delete(id);
    const id=key(turn),saved=this.drafts.get(id),sequence=Number(turn.origin.message);
    const raw=msg.text??msg.caption??'',text=normalize(raw);
    const request=withoutTripLabel(participant);
    const initial=flightFields(request,names);
    const formatted=Array.isArray(msg.entities)&&msg.entities.some(e=>e?.type==='code'||e?.type==='pre');
    const quoted=(initial?request:raw).search(quotes)>=0;
    const clean=!!msg.text&&participant===raw&&!msg.quote&&!msg.reply_to_message&&!msg.caption&&!formatted&&
      !msg.photo&&!msg.document&&!msg.video&&!msg.media_group_id&&!quoted;
    const original=clean&&!msg.voice;
    const fresh=msg.date*1000>now-lifetime&&msg.date*1000<=now+60000;
    const later=!saved||sequence>saved.after&&msg.date>=Math.floor(saved.issued/1000);
    const record=(flight:Flight=silent,draft?:Draft,trip=false)=>this.decisions.set(turn,{flight,draft,trip});

    const active=saved??[...this.drafts.values()].find(d=>d.topic===topicKey(turn));
    const reply=active&&draftReply(text,names);
    if(attempted.test(raw)&&reply!=='reject'){
      const code=text.match(confirmation)?.[1];
      if(original&&fresh&&later&&saved&&code&&code===saved.code)record(flightResult(saved.fields),saved);
      else record();
      return;
    }
    const alfa=flightIntent.test(text)&&seller.test(text);
    // Any participant can decline a search on this turn. Only the
    // initiator can cancel their version, including a pending confirmation.
    const cancel=cancelled.exec(text);
    if(active&&cancelReply.test(text)||cancel&&(active||alfa||text.includes('поиск'))){
      const unrelated=cancel&&separateSubject.test(text.slice(cancel.index+cancel[0].length).trim());
      if(original&&fresh&&later&&saved&&!unrelated){
        this.drafts.delete(id);
        record({clarify:'Поиск отменён.'});
      }else record();
      return;
    }
    // A verified voice may authorize its own complete one-shot request.
    // Only original text can create, revise or confirm a multi-turn draft.
    const spokenRequest=verifiedVoice&&clean&&initial&&!initial.revised&&!flightQuestion(initial);
    if((!original&&!spokenRequest)||(active&&!saved&&!initial)){
      // A foreign continuation can only veto tool use on that turn.
      // A masked city can justify a question, never a lookup or an edit.
      if(initial)record({clarify:!quoted&&flightQuestion(initial)?flightSummary(initial)+'. '+flightQuestion(initial):''});
      else if(alfa||reply||active&&reviseFlight(active.fields,raw.replace(quotes,' '),names))record();
      return;
    }
    const fields=initial??(saved&&reviseFlight(saved.fields,raw,names));
    if(!fields){
      if(saved&&reply==='reject'&&fresh&&later){
        // Change identity to revoke even an already admitted confirmation.
        // Keep the known fields and original deadline, without issuing a code.
        const draft={topic:saved.topic,fields:saved.fields,expires:saved.expires,after:sequence,issued:now};
        this.drafts.set(id,draft);
        record({clarify:'Что изменить в параметрах перелёта?'},draft);
      }else if(reply||alfa&&/(?:не |нельзя |отмени )/u.test(text))record();
      return;
    }
    if(!fresh||!later){record();return}
    const trip=!!initial&&explicitTrip.test(participant);
    const question=flightQuestion(fields);
    const flight=flightResult(fields);
    if(initial&&!fields.revised&&!question&&flight.query){
      this.drafts.delete(id);
      record(flight,undefined,trip);
      return;
    }
    const expires=initial?now+lifetime:saved!.expires;
    const draft:Draft={topic:topicKey(turn),fields,after:sequence,issued:now,expires};
    this.drafts.set(id,draft);
    if(question||!flight.query){
      record({clarify:question?flightSummary(fields)+'. '+question:flight.clarify},draft,trip);
      return;
    }
    do {draft.code=randomBytes(4).toString('hex')} while(draft.code===saved?.code);
    record({clarify:`${flightSummary(fields)}. Для поиска ответьте «Подтверждаю поиск ${draft.code}».`},draft);
  }

  allows(turn:TrustedTurn,op:string){
    const decision=this.decisions.get(turn);
    return !decision||op==='context'||op==='search'||op==='budget.trip'&&decision.trip===true;
  }

  current(turn:TrustedTurn){
    const draft=this.decisions.get(turn)?.draft;
    return !draft||draft.expires>Date.now()&&this.drafts.get(key(turn))===draft;
  }

  // The provider can await further access checks before making its request.
  // Keep the claimed version observable until those checks have finished.
  finish(turn:TrustedTurn){
    const decision=this.decisions.get(turn);
    if(!decision?.draft||!decision.consumed)return true;
    if(!this.current(turn))return false;
    this.drafts.delete(key(turn));
    delete decision.draft;
    return true;
  }

  // A stale turn stays a flight turn so it cannot fall through to generic
  // research. Keep the winner's result available for the automatic reply.
  flight(turn:TrustedTurn,consume=false){
    const decision=this.decisions.get(turn);
    if(!decision)return;
    const {flight,draft,consumed}=decision;
    if(!this.current(turn)||draft?.claimed&&!consumed)return silent;
    if(consumed)return consume?silent:flight;
    if(consume&&flight.query){
      decision.consumed=true;
      if(draft)draft.claimed=true;
    }
    return flight;
  }
}
