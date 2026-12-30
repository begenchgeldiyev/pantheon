import {randomBytes} from 'node:crypto';
import type {TrustedTurn} from './contracts.ts';
import type {Message} from './plans.ts';
import type {PublicNames} from './research.ts';
import {cancelled,flightFields,flightQuestion,flightResult,flightSummary,normalize,reviseFlight,type Fields,type Flight} from './flights.ts';

type Draft={topic:string;fields:Fields;after:number;issued:number;expires:number;code?:string;claimed?:boolean};
type Decision={flight:Flight;draft?:Draft;trip?:boolean;consumed?:boolean};
const silent={clarify:''};
const lifetime=600000;
const topicKey=({origin:o}:TrustedTurn)=>JSON.stringify([o.account,o.forum,o.topic,o.epoch]);
const key=(turn:TrustedTurn)=>topicKey(turn)+':'+turn.origin.actor;
const explicitTrip=/(?:^|[.!?;,]| и )\s*(?:веди|учитывай|записывай|начни вести|перестань вести|не веди) расходы (?:на |по |для |в )?поездк/iu;
const confirmation=/^подтверждаю поиск ([a-f0-9]{8})$/u;
const attempted=/(?:подтверждаю|подтверди|подтверждение)\s+поиск/iu;
const flightIntent=/(?:билет|рейс|перелет)/u;
const seller=/(?:альфа[\p{Pd} ]?тр[аеэ]вел|alfa travel)/u;
const cancelReply=/^(?:отмена|отмени|хватит|стоп|не надо|не нужно|уже не надо|передумал[аи]?|забудь)(?: поиск| искать)?[.!]?$/u;
const assent=/^(?:да|ага|конечно|подтверждаю|соглас(?:ен|на)|давай(?:те)?|ищи|ок|окей|ok|поехали|верно|правильно|договорились)$/u;
const replyWord=/^(?:я|все|и|пожалуйста|искать|поищем|поиск|билеты|код|этот|вариант)$/u;

// Only the exact command above can authorize a lookup. Recognize whole
// replies here so "Да, подтверждаю" is guarded but "Да, проверь музей" is not.
function confirmationReply(text:string){
  const words=text.match(/[\p{L}\d]+/gu)??[];
  const labelled=words.some(word=>/^(?:подтверждаю|код)$/u.test(word));
  const code=labelled?/^[a-z0-9]+$/u:/^(?:[a-f0-9]{8}|(?=[a-z0-9]*\d)[a-z0-9]{8})$/u;
  return words.some(word=>assent.test(word)||code.test(word))&&
    words.every(word=>assent.test(word)||replyWord.test(word)||code.test(word));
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
    const formatted=Array.isArray(msg.entities)&&msg.entities.some(e=>e?.type==='code'||e?.type==='pre');
    const clean=!!msg.text&&participant===raw&&!msg.quote&&!msg.reply_to_message&&!msg.caption&&!formatted&&
      !msg.photo&&!msg.document&&!msg.video&&!msg.media_group_id&&!/[«»“”"<>]/u.test(raw);
    const original=clean&&!msg.voice;
    const fresh=msg.date*1000>now-lifetime&&msg.date*1000<=now+60000;
    const later=!saved||sequence>saved.after&&msg.date>=Math.floor(saved.issued/1000);
    const record=(flight:Flight=silent,draft?:Draft,trip=false)=>this.decisions.set(turn,{flight,draft,trip});

    if(attempted.test(raw)){
      const code=text.match(confirmation)?.[1];
      if(original&&fresh&&later&&saved&&code&&code===saved.code)record(flightResult(saved.fields),saved);
      else record();
      return;
    }
    if(confirmationReply(text)&&[...this.drafts.values()].some(d=>d.topic===topicKey(turn))){
      record();
      return;
    }
    const alfa=flightIntent.test(text)&&seller.test(text);
    if(saved&&cancelReply.test(text)||cancelled.test(text)&&(saved||alfa||text.includes('поиск'))){
      if(original&&fresh&&later&&saved){
        this.drafts.delete(id);
        record({clarify:'Поиск отменён.'});
      }else record();
      return;
    }
    const initial=flightFields(participant,names);
    // A verified voice may authorize its own complete one-shot request.
    // Only original text can create, revise or confirm a multi-turn draft.
    const spokenRequest=verifiedVoice&&clean&&initial&&!flightQuestion(initial);
    if(!original&&!spokenRequest){
      // A masked city can justify a question, never a lookup or an edit.
      if(initial)record({clarify:flightQuestion(initial)?flightSummary(initial)+'. '+flightQuestion(initial):''});
      else if(alfa||saved&&reviseFlight(saved.fields,raw.replace(/[«»“”"<>]/gu,''),names))record();
      return;
    }
    const fields=initial??(saved&&reviseFlight(saved.fields,raw,names));
    if(!fields){
      if(alfa&&/(?:не |нельзя |отмени )/u.test(text))record();
      return;
    }
    if(!fresh||!later){record();return}
    const trip=!!initial&&explicitTrip.test(participant);
    const question=flightQuestion(fields);
    const flight=flightResult(fields);
    if(initial&&!question&&flight.query){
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
