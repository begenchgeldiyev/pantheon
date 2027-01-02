import {randomBytes} from 'node:crypto';
import {isDeepStrictEqual} from 'node:util';
import type {TrustedTurn} from './contracts.ts';
import type {Message} from './plans.ts';
import {matchedNames,type PublicNames} from './research.ts';
import {cancelled,flightFields,flightQuestion,flightResult,flightSummary,normalize,replySentences,reviseFlight,type Fields,type Flight} from './flights.ts';

type Draft={topic:string;fields:Fields;after:number;issued:number;expires:number;code?:string;claimed?:boolean;pending?:Pending};
type Variant={fields:Fields};
type Pending={remaining:number;variants:Variant[];edit?:{draft:Draft;variant:Variant};revision?:Decision;deferred?:Decision};
type Decision={flight:Flight;draft?:Draft;trip?:boolean;consumed?:boolean;choice?:{pending?:Pending;variant?:Variant};photo?:boolean;ending?:boolean};
const silent={clarify:''};
const rejected={clarify:'Что изменить в параметрах перелёта?'};
const lifetime=600000;
const topicKey=({origin:o}:TrustedTurn)=>JSON.stringify([o.account,o.forum,o.topic,o.epoch]);
const key=(turn:TrustedTurn)=>topicKey(turn)+':'+turn.origin.actor;
const explicitTrip=/(?:^|[.!?;,]| и )\s*(?:веди|учитывай|записывай|начни вести|перестань вести|не веди) расходы (?:на |по |для |в )?поездк\p{L}*/iu;
// Apostrophes inside city names are part of the spelling, not quotation.
const quotes=/(?!['’])\p{Quotation_Mark}|[<>`]|(?<![\p{L}\p{M}])['’]|['’](?![\p{L}\p{M}])/gu;
const confirmation=/^подтверждаю поиск ([a-f0-9]{8})$/u;
const approval=/(?<!\p{L})(?:подтверждаю|подтверждаем|подтверди|подтверждение|одобряю|соглас(?:ен|на|ны))(?!\p{L})/u;
const version=/(?<![\p{L}\d])(?:код [a-z0-9]+|[a-f0-9]{8}|(?=[a-z0-9]*\d)[a-z0-9]{8})(?![\p{L}\d])/gu;
const searchWord=/(?:^| )поиск(?:а|у|ом|е)?(?![а-я])/u;
const flightIntent=/(?:билет|рейс|перелет)/u;
const seller=/(?:альфа[\p{Pd} ]?тр[аеэ]вел|alfa travel)/u;
const cancelReply=/^(?:отмена|отменим?|хватит|стоп|не надо|не нужно|уже не надо|передумал[аи]?|забудь)(?: (?:этот )?поиска?| искать)?(?: (?:авиа)?билет(?:ы|ов)?)?$/u;
const assent=/^(?:да|ага|конечно|давай(?:те)?|ок|окей|ok|хорошо|поехали|верно|правильно|договорились|подходит)(?!\p{L})/u;
const cancellationAssent=/(?:^| )точно отменяем(?: |$)/u;
const qualification=/(?:^| )(?:но|однако|только|если|при условии|лучше|точнее|поправка|вместо|кроме)(?: |$)/u;
const objection=/(?:^| )(?:нет|не|против|отклоняю|передумал[аи]?)(?: |$)/u;
const dateHint=/(?:^| )(?:на \d|20\d\d |\d{1,2}(?:$| (?:го|е|янв|фев|мар|апр|мая|июн|июл|авг|сен|окт|ноя|дек|\d)))/u;
const constraint=/(?:^| )(?:дат[ауые]|день|недел[еюи]|завтра|послезавтра|позже|раньше|с багажом|без багажа)(?: |$)/u;
const flightSubject=/(?<!\p{L})(?:авиабилет|билет(?!ы? (?:на концерт|в кино|в театр))|рейс|перелет|вылет|маршрут|аэропорт|багаж|поиск|вариант|параметр|услови)/u;
const lookup=/^(?:ищи|проверь|найди|поищи|посмотри|сравни|покажи)(?: (.*))?$/u;
const separateSubject=/^(?:расход|бюджет|музе|погод|отел|гостиниц|ресторан|кафе|кино|фильм|сериал|концерт|билеты? (?:на концерт|в кино|в театр))/u;
const independent=/^(?:не )?(?:расскажи|напомни|запиши|добавь|веди|сколько|когда|где|что(?! если)|купил[аи]?|потратил[аи]?) /u;
const edit=/^(?:поменяй|измени|исправь|поправь|замени|перенеси|поменяем|изменим) /u;
const field=/^(?:дат[ау](?! встреч)|день|город|пункт|направление|откуда|куда|отправление|прибытие|класс|тариф|эконом|(?:пассажир|взросл|багаж|вылет|маршрут)\p{L}*)(?!\p{L})/u;
const modifier=/^(?:\d|(?:на|в|из|до|через|для|с|без|по|туда|обратно|их|это|его|эти|так|там|пожалуйста|дешевле|подешевле)(?!\p{L}))/u;
const payment=/(?:^| )(?:заплатил|оплатил|потратил|купил|подарил|стоил|обещал|начислил)[аи]?(?: |$)/u;
const amount=/\d *(?:₽|руб(?:ля|лей|ль)?|rub)(?!\p{L})/u;
const credited=/(?:^| )начисл(?:ил[аи]?|ят) (?:только )?\d+(?: \d+)?$/u;
const noCredit=/(?<!\p{L})не начисл(?:ил[аи]?|ят)(?!\p{L})/u;
const cashbackReport=/^(?:что|сколько|покажи) (?:.* )?к[еэ]шб[еэ]к/u;
const shopping=/(?<!\p{L})(?:что (?:в итоге |нужно |надо )?купить|(?:покажи )?список покупок)(?!\p{L})/u;
const shoppingUpdate=/^(?:возьми|купи) только /u;
const removeTicket=/^удали (?:мой |мои |(?:мой )?расходы? (?:за |на )(?:мой )?)билеты?(?!\p{L})/u;
const schedule=/^(?:запланируй|поставь|создай|перенеси|передвинь|сдвинь|отмени|удали) (?:.* )?(?:прогулк|встреч|напоминани|событи|кино|календар)/u;

function startsWithCity(words:string,names:PublicNames){
  const first=matchedNames(names,words).next().value;
  return first&&!first.previous&&first.key.startsWith('city_');
}

// Loose matching can only withhold permission. Never use these words to
// authorize a search or extract a field, even if they contain a valid code.
function replyWords(text:string){
  return (text.match(/[\p{L}\d]+/gu)??[]).filter(w=>w!=='пожалуйста').join(' ')
    .replace(/^(?:гестия |я |все |а )+/u,'');
}

function attemptedConfirmation(words:string,versioned:boolean){
  // With no topic context require a search reference or an approval with
  // just a version. A code in an ordinary message is not a flight reply.
  if(searchWord.test(words))return approval.test(words)||versioned;
  return approval.test(words)&&/^(?:код )?[a-z0-9]{8}$/u.test(words.replace(assent,'').replace(approval,'').trim());
}

function isAssent(words:string){
  return assent.test(words)||approval.test(words)||!!words.match(version)||cancellationAssent.test(words);
}

// observe checks every reference against the initiator's current version.
function isCancellation(words:string){
  return cancelReply.test(words.replace(assent,'').replace(version,'').trim());
}

// Scope weak signals (a qualifier, ticket or time) to the command that
// owns them. Still check every clause for a mixed flight instruction.
function independentTask(text:string,words:string,names:PublicNames,fields:Fields){
  // Keep the object of "отмени, пожалуйста, прогулку" with its verb.
  const grouped=text.replace(/(?<=\b\d{1,4}) ?\p{Pd} ?(?=\d{1,4}\b)/gu,'-')
    .replace(/(?<!\p{L})отмени, ?пожалуйста,? /gu,'отмени ');
  const sentences=replySentences(grouped);
  const clauses=sentences.flatMap(sentence=>sentence.split(/[–—]|(?<!\d),|,(?!\d)| \p{Pd}|\p{Pd} | (?:и|а) /u))
    .map(part=>{
      const body=replyWords(part);
      const financial=payment.test(body)&&amount.test(part)||credited.test(body)||noCredit.test(body)||cashbackReport.test(body);
      return {part,body,financial};
    }).filter(c=>c.body);
  // A complete cancellation clause wins over assent in either order.
  if(clauses.length>1&&clauses.some(({body})=>isAssent(body)||lookup.test(body))&&
    clauses.some(({body})=>isCancellation(body)))return 'cancel';
  const list=clauses.some(({body})=>shopping.test(body));
  if(!list&&!clauses.some(({financial,body})=>financial||
    shoppingUpdate.test(body)||removeTicket.test(body)||schedule.test(body))){
    // A whole edit clause revokes approval even if its neighbours cannot
    // be parsed. Only veto here. A numeric version is never a count.
    if(clauses.length>1&&clauses.some(({part,body})=>!body.match(version)&&reviseFlight(fields,part,names)))return 'reject';
    return;
  }
  let possibleApproval=isAssent(words)||seller.test(words);
  const omitCity=(phrase:string,city:string)=>Object.hasOwn(names,city)&&names[city][0].startsWith('city_')?'':phrase;
  for(const {part,body,financial} of clauses){
    const scheduled=schedule.test(body);
    // A named event owns its date, clock time and relative shift. Keep
    // checking explicit flight fields and every other clause independently.
    let clause=scheduled?body.replace(/(?<!\p{L})на день(?!\p{L})/gu,''):body;
    if(!scheduled&&(constraint.test(clause)||/(?:^| )на \d/u.test(clause)))return 'reject';
    if(shoppingUpdate.test(clause)){
      clause=clause.replace(shoppingUpdate,'');
      if(flightSubject.test(clause)||modifier.test(clause)&&!/^\d+ /u.test(clause))return 'reject';
    }
    if(financial){
      // The place in a ticket price and a negated credit belong to the purchase.
      if(cashbackReport.test(body))clause=clause.replace(/^покажи /u,'').replace(/(?<!\p{L})поездк[уе] в (.{1,70})$/u,omitCity);
      clause=clause.replace(/(?<!\p{L})билет(?:а|ы|ов)? в (.{1,70}?) (?=стоил[аи]? )/u,omitCity)
        .replace(noCredit,'').replace(/(?<!\p{L})билет(?:а|ы|ов)?(?!\p{L})/gu,'')
        .replace(/(?<!\p{L})только (?=\d)/u,'');
    }else if(!scheduled){
      // A short answer like "на двоих" can itself be an edit. Only
      // veto a mixed turn here, never apply part of one.
      if(dateHint.test(clause)||!clause.match(version)&&reviseFlight(fields,clause,names))return 'reject';
    }
    if(list)clause=clause.replace(shopping,'').replace(/^вместо /u,'');
    if(objection.test(clause)||qualification.test(clause)||[...matchedNames(names,clause)].some(m=>m.key.startsWith('city_')))return 'reject';
    const tokens=clause.split(' ');
    // Only the leading verb belongs to the schedule. Keep scanning for a second cancellation.
    if(scheduled&&tokens[0]==='отмени'&&!flightSubject.test(clause))tokens.shift();
    if(tokens.some(word=>field.test(word)||cancelReply.test(word)))return 'reject';
    possibleApproval||=flightSubject.test(clause.replace(removeTicket,''))||tokens.some(word=>assent.test(word)||lookup.test(word));
  }
  return possibleApproval?'assent':'independent';
}

function draftReply(words:string,names:PublicNames){
  if(isCancellation(words))return 'cancel';
  const body=words.replace(assent,'').trim();

  // Look at the command before scanning its arguments for dates or conditions.
  const request=body.replace(/^(?:нет |я |а |но |однако |только |лучше )+/u,'');
  const search=request.match(lookup);
  const subject=search?.[1]??request.replace(edit,'');
  if(independent.test(request)||separateSubject.test(subject)||
    /^(?:дат[ау] |время )?(?:встреч|напоминани|событи)/u.test(subject))return;

  // Objections and proposed constraints supersede a code even when no
  // replacement can be parsed. Plain assent must leave that code usable.
  const flight=flightSubject.test(subject)||seller.test(subject);
  const city=startsWithCity(subject.replace(/^(?:из|в|до) /u,''),names);
  const detail=field.test(subject)||city;
  const related=flight||detail||modifier.test(subject);
  if(qualification.test(body)||objection.test(body)||dateHint.test(body)||constraint.test(body)||
    edit.test(request)&&related)return 'reject';
  if(isAssent(words))return 'assent';
  if(search)return !search[1]||related?'assent':undefined;
  if(detail)return 'reject';
  if(flight)return 'assent';
}

// A separately named trip can coexist with a flight request. Exclude its
// label before parsing, even if the label itself looks like a flight command.
function withoutTripLabel(text:string){
  const trip=explicitTrip.exec(text);
  if(!trip)return text;
  const end=trip.index+trip[0].length;
  return text.slice(0,end)+text.slice(end).replace(/^\s+(?:«[^«»]*»|‹[^‹›]*›|“[^“”]*”|„[^„“]*“|"[^"]*"|‘[^‘’]*’|'[^']*')(?=\s*(?:[.!?;,]|и |$))/u,'');
}

function proposal(draft:Draft,previous?:string):Flight {
  const {fields}=draft,question=flightQuestion(fields);
  if(question)return {clarify:flightSummary(fields)+'. '+question};
  const flight=flightResult(fields);
  if(!flight.query)return {clarify:flight.clarify};
  do {draft.code=randomBytes(4).toString('hex')} while(draft.code===previous);
  return {clarify:`${flightSummary(fields)}. Для поиска ответьте «Подтверждаю поиск ${draft.code}».`};
}

// Numbers can answer the passenger or photo question. Share identical
// outcomes so repeated numbers don't accumulate a history of turns.
function deferChoice(saved:Draft,fields:Fields){
  const pending:Pending=saved.pending??={remaining:0,variants:[]};
  pending.remaining++;
  let variant=pending.variants.find(v=>isDeepStrictEqual(v.fields,fields));
  if(!variant){
    variant={fields};
    pending.variants.push(variant);
  }
  return {pending,variant};
}

export class FlightDrafts {
  private drafts=new Map<string,Draft>();
  private decisions=new WeakMap<TrustedTurn,Decision>();

  // Decide once, when the original message is admitted. Never reinterpret a
  // pending run using a later route, a model argument or a voice transcript.
  observe(turn:TrustedTurn,msg:Message & {entities?:unknown},participant:string,names:PublicNames,
      {verifiedVoice,numberedChoice}:{verifiedVoice?:boolean;numberedChoice?:(text:string)=>boolean}={}){
    const now=Date.now();
    for(const [id,draft] of this.drafts)if(draft.expires<=now)this.drafts.delete(id);
    const id=key(turn),saved=this.drafts.get(id),sequence=Number(turn.origin.message);
    // A Telegram address is outside the instruction. Strip it from both
    // views so the handle supplies no words and every other mask stays put.
    const source=msg.text??msg.caption??'',entities=Array.isArray(msg.entities)?msg.entities:[];
    const mention=source.match(/^(@[a-zA-Z0-9_]+),?\s+/u);
    const start=mention&&entities.some(e=>e?.type==='mention'&&e.offset===0&&e.length===mention[1].length)?mention[0].length:0;
    const raw=source.slice(start),text=normalize(raw);
    participant=participant.slice(start);
    const request=withoutTripLabel(participant);
    const words=replyWords(text),versions=words.match(version),attempted=attemptedConfirmation(words,!!versions);
    const initial=attempted?undefined:flightFields(request,names,participant!==raw);
    // participantText validates mask ranges only. Malformed formatting
    // alongside a valid mask must not make the turn eligible either.
    const plainEntities=entities.every(e=>typeof e?.type==='string'&&e.type&&e.type!=='code'&&e.type!=='pre'&&
      Number.isSafeInteger(e.offset)&&Number.isSafeInteger(e.length)&&e.offset>=0&&e.length>0&&e.offset+e.length<=source.length);
    const quoted=(initial?request:raw).search(quotes)>=0;
    const plain=!!msg.text&&!msg.quote&&!msg.reply_to_message&&!msg.caption&&plainEntities&&
      !msg.photo&&!msg.document&&!msg.video&&!msg.media_group_id&&!quoted;
    const clean=plain&&participant===raw;
    const original=clean&&!msg.voice;
    const fresh=msg.date*1000>now-lifetime&&msg.date*1000<=now+60000;
    const later=!saved||sequence>saved.after&&msg.date>=Math.floor(saved.issued/1000);
    const choice=original&&fresh&&later&&!start&&!initial&&!attempted&&numberedChoice?.(raw);
    const record=(flight:Flight=silent,draft?:Draft,trip=false)=>{
      const decision:Decision={flight,draft,trip};
      if(choice)decision.choice={};
      if(draft&&draft!==saved){
        // A bare number may answer a photo question. Fence dispatch now,
        // but keep the proposed edit separate until the first payload.
        if(decision.choice&&saved){
          decision.choice=deferChoice(saved,draft.fields);
        }else{
          const pending=saved?.pending;
          if(pending&&!initial){
            // Apply this edit at admission to every possible count. This
            // also handles an explicit repeat of the original count.
            if(flight!==rejected)for(const variant of pending.variants){
              const revised=reviseFlight(variant.fields,raw,names);
              variant.fields=revised??{...variant.fields,unclear:true};
            }
            if(pending.variants.some(v=>!isDeepStrictEqual(v.fields,draft.fields))){
              draft.pending=pending;
              pending.revision=decision;
            }
          }
          this.drafts.set(id,draft);
        }
      }
      this.decisions.set(turn,decision);
    };

    const active=saved??[...this.drafts.values()].find(d=>d.topic===topicKey(turn));
    const code=text.match(confirmation)?.[1];
    // Even a malformed attempt in a topic with no draft must stay out of
    // generic tools. Never consult another topic or author for a code.
    if(code){
      if(!start&&original&&fresh&&later&&saved&&code===saved.code)record(flightResult(saved.fields),saved);
      else record();
      return;
    }
    const task=active&&!initial&&independentTask(text,words,names,active.fields);
    const reply=task||active&&draftReply(words,names);
    const alfa=flightIntent.test(text)&&seller.test(text);
    const cancel=cancelled.exec(words);
    // A reference to an obsolete proposal cannot cancel or edit its successor.
    if(!initial&&(cancel||reply)&&versions?.some(token=>token.replace(/^код /u,'')!==saved?.code)){record();return}
    // Any participant can decline a search on this turn. Only the
    // initiator can cancel their version, including a pending confirmation.
    if(reply==='cancel'||cancel&&(active||alfa||searchWord.test(words))){
      const unrelated=cancel&&separateSubject.test(words.slice(cancel.index+cancel[0].length).trim());
      if(original&&fresh&&later&&saved&&!unrelated){
        this.drafts.delete(id);
        record({clarify:'Поиск отменён.'});
      }else record();
      return;
    }
    if(attempted&&reply!=='reject'){record();return}
    if(original&&reply==='independent')return;
    // A verified voice may authorize its own complete one-shot request.
    // Only original text can create, revise or confirm a multi-turn draft.
    const missing=initial&&flightQuestion(initial);
    const spokenRequest=verifiedVoice&&clean&&initial&&!initial.revised&&!missing;
    // participantText masks untrusted spans and returns no text for invalid
    // ranges. Require an unmasked instruction and seller, and whole words.
    // A masked request can only start an incomplete draft.
    const partial=plain&&!msg.voice&&!clean&&missing&&
      !/[\p{L}\p{M}\d]\||\|[\p{L}\p{M}\d]/u.test(participant);
    if((!original&&!spokenRequest&&!partial)||(active&&!saved&&!initial)){
      // Only ask a question once there is a draft to receive the answer.
      if(initial||alfa||reply||active&&reviseFlight(active.fields,raw.replace(quotes,' '),names))record();
      return;
    }
    const fields=initial??(saved&&!versions?reviseFlight(saved.fields,raw,names):undefined);
    if(!fields){
      if(saved&&reply==='reject'&&fresh&&later){
        // Change identity to revoke even an already admitted confirmation.
        // Keep the known fields and original deadline, without issuing a code.
        const draft={topic:saved.topic,fields:saved.fields,expires:saved.expires,after:sequence,issued:now};
        record(rejected,draft);
      }else if(reply||alfa&&/(?:не |нельзя |отмени )/u.test(text))record();
      return;
    }
    if(!fresh||!later){record();return}
    const trip=clean&&!!initial&&explicitTrip.test(participant);
    if(initial&&!fields.revised&&!missing){
      const flight=flightResult(fields);
      if(flight.query){
        this.drafts.delete(id);
        record(flight,undefined,trip);
        return;
      }
    }
    const expires=initial?now+lifetime:saved!.expires;
    const draft:Draft={topic:topicKey(turn),fields,after:sequence,issued:now,expires};
    const summary=proposal(draft,saved?.code);
    record(summary,draft,trip&&!draft.code);
  }

  resolveChoice(turn:TrustedTurn,photo:boolean){
    const decision=this.decisions.get(turn);
    if(!decision?.choice)return;
    const {pending,variant}=decision.choice;
    delete decision.choice;
    if(photo)this.decisions.set(turn,{flight:silent,photo:true});
    const id=key(turn),current=this.drafts.get(id);
    if(!pending||!variant||!decision.draft||current?.pending!==pending||current.expires<=Date.now())return;
    // Payloads can arrive out of order. Only the latest real edit wins,
    // and only if nothing else superseded the original version.
    if(!photo&&(!pending.edit||decision.draft.after>pending.edit.draft.after))pending.edit={draft:decision.draft,variant};
    if(--pending.remaining)return;
    delete current.pending;
    const {edit,revision}=pending;
    if(edit&&(!revision||edit.draft.after>current.after))this.drafts.set(id,edit.draft);
    else if(edit&&revision){
      // Replace the provisional version, so even a previously admitted
      // confirmation cannot refer to a different set of fields.
      const draft={...current,fields:edit.variant.fields,code:undefined};
      if(revision.flight!==rejected)revision.flight=proposal(draft,current.code);
      revision.draft=draft;
      this.drafts.set(id,draft);
    }
    // The winning turn may already have finished without a reply. Only
    // carry its summary, never its permissions, on the last payload.
    const reply=pending.deferred;
    if(reply?.draft&&reply.draft===this.drafts.get(id)){
      this.decisions.set(turn,{flight:reply.flight,draft:reply.draft,photo});
      reply.flight=silent;
    }
  }

  deferReply(turn:TrustedTurn,closing=false){
    const decision=this.decisions.get(turn);
    // Closing a turn after its reply was submitted must not queue it again.
    if(!decision?.flight.clarify||!decision.draft||closing&&decision.ending)return;
    decision.ending=true;
    const current=this.drafts.get(key(turn)),pending=current?.pending;
    if(!pending||decision.draft!==current&&decision.draft!==pending.edit?.draft)return;
    if(!pending.deferred?.draft||decision.draft.after>pending.deferred.draft.after)pending.deferred=decision;
  }

  allows(turn:TrustedTurn,op:string){
    const decision=this.decisions.get(turn);
    if(decision?.photo)return op==='context'||op==='photo';
    return !decision||op==='context'||op==='search'||op==='budget.trip'&&decision.trip===true;
  }

  current(turn:TrustedTurn){
    const draft=this.decisions.get(turn)?.draft;
    return !draft||!draft.pending&&draft.expires>Date.now()&&this.drafts.get(key(turn))===draft;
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
