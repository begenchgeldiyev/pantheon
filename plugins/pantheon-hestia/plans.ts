import {isDeepStrictEqual} from 'node:util';
import {randomUUID} from 'node:crypto';
import {authorizePlan,type Evidence,type Proposal} from './agreements.ts';
import type {Access,Data,Origin,Result} from './contracts.ts';

export type Message = {date:number;text?:string;caption?:string;quote?:unknown;reply_to_message?:unknown;
  document?:unknown;photo?:unknown;video?:unknown;voice?:unknown;media_group_id?:string};
type Pending={proposal:Proposal;args:Data;first:Evidence;after:number};
const clean=(m:Message)=>!m.quote && !m.reply_to_message && !m.document && !m.photo && !m.video && !m.caption;
const affirmative=/^(?:да|подтверждаю|согласен|согласна|точно отменяем|да, отменяем|договорились)[.!]?$/iu;

export class Plans {
  private pending=new Map<string,Pending>();
  private latest=new Map<string,number>();
  private voice=new WeakMap<Origin,Pending>();

  observe(origin:Origin,msg:Message,awaitingVoice=false){
    const key=origin.topic,id=Number(origin.message);
    // Hide the proposal while a voice message could still be a correction.
    // Only that exact, still-latest message can restore it as an affirmation.
    const held=this.voice.get(origin);
    if(held){
      this.voice.delete(origin);
      if(this.latest.get(key)!==id)return;
      if(affirmative.test(msg.text?.trim()??''))this.pending.set(key,held);
    }
    const saved=this.pending.get(key);
    if(saved && (saved.first.origin.epoch!==origin.epoch || saved.proposal.expires<=Date.now()))this.pending.delete(key);
    else if(saved && id>saved.after && (awaitingVoice || !affirmative.test(msg.text?.trim()??''))){
      this.pending.delete(key);
      if(awaitingVoice)this.voice.set(origin,saved);
    }
    this.latest.set(key,Math.max(id,this.latest.get(key)??0));
  }

  context(origin:Origin):Data{
    const saved=this.pending.get(origin.topic);
    if(saved && saved.first.origin.epoch===origin.epoch && saved.proposal.expires>Date.now() &&
       Number(origin.message)>saved.after && this.latest.get(origin.topic)===Number(origin.message))
      return {proposal:{op:`calendar.${saved.proposal.op}`,args:structuredClone(saved.args)}};
    return {};
  }

  async decide(origin:Origin,msg:Message,grant:Access,op:Proposal['op'],args:Data,
      question:(text:string)=>Promise<Result>,describe:(ref:string)=>Promise<Data|undefined>) {
    const now=Date.now();
    const key=origin.topic;
    const text=msg.text?.trim()??'';
    const currentMessage=()=>this.latest.get(key)===Number(origin.message);
    if(!currentMessage())return 'clarify';
    const previous=this.pending.get(key);
    if(previous && (previous.proposal.expires<=now || origin.epoch!==previous.first.origin.epoch))this.pending.delete(key);
    if(!grant.calendarEnabled || msg.quote || msg.reply_to_message || !Number.isSafeInteger(msg.date) ||
       Math.abs(msg.date*1000-now)>600000)return 'denied';
    if(affirmative.test(text) && clean(msg)) {
      const saved=this.pending.get(key);
      if(!saved || saved.proposal.op!==op || !isDeepStrictEqual(saved.args,args) ||
         Number(origin.message)<=saved.after || msg.date<Math.floor(saved.proposal.issued/1000))return 'clarify';
      const plan={...saved.proposal,now};
      const current:Evidence={id:plan.id,origin,original:true,at:now,revision:plan.revision,
        intent:plan.booking || op==='cancel'?'confirm':'agree'};
      const decision=authorizePlan(origin,[saved.first,current],plan);
      if(decision==='allow')this.pending.delete(key);
      return decision;
    }
    const booking=!clean(msg) || /(?:билет|брони|бронь|рейс)/iu.test(text) || args.kind==='flight';
    const request=/^(?:гестия[,! ]+)?(?:пожалуйста[, ]+)?(?:добавь|запиши|внеси|поставь|создай|запланируй)\s/iu;
    const move=/^(?:гестия[,! ]+)?(?:перенеси|передвинь|сдвинь)\s/iu;
    const cancel=/^(?:гестия[,! ]+)?(?:отмени|удали)\s/iu;
    if(op==='cancel' && (!clean(msg)||!cancel.test(text)))return 'denied';
    const explicit=!booking && (op==='create'?request:move).test(text) && !/[?«»"\n]/.test(text);
    const existing=op!=='create'?await describe(String(args.ref)):undefined;
    if(!currentMessage())return 'clarify';
    if(op!=='create' && (!existing || existing.revision!==args.revision || existing.cancelled || existing.fenced))return 'denied';
    const title=existing?.title??args.title;
    if(typeof title!=='string'||!title.trim()||title.length>200||/[\r\n]/.test(title))return 'denied';
    const zone=String(args.zone??existing?.zone);
    const clock=new Intl.DateTimeFormat('ru-RU',{timeZone:zone,dateStyle:'medium',timeStyle:'short'});
    const interval=`${clock.format(Number(args.start??existing?.start)*1000)} — ${clock.format(Number(args.end??existing?.end)*1000)} (${zone})`;
    const plan:Proposal={op,booking,issued:now,now,expires:now+600000,pair:grant.pair,requester:origin.actor,
      id:randomUUID(),revision:1,complete:true};
    const first:Evidence={origin,id:plan.id,revision:1,original:true,at:now,
      intent:explicit?'request':/^(?:давай|идём|идем|согласна|согласен)\s/iu.test(text)?'agree':'suggest'};
    this.pending.delete(key);
    if(authorizePlan(origin,[first],plan)==='allow')return 'allow';
    if(!booking && op!=='cancel' && first.intent!=='agree')return 'clarify';
    const prefix=op==='cancel'?'Точно отменяем?':op==='move'?'Переносим?':'Добавляем в календарь?';
    const sent=await question(`${prefix} ${title} · ${interval}`);
    if(sent.status!=='ok')return sent.status;
    const after=sent.data.messageId;
    if(!currentMessage() || typeof after!=='number' || !Number.isSafeInteger(after) || after<=Number(origin.message))return 'clarify';
    plan.issued=Date.now();first.at=plan.issued;
    this.pending.set(key,{proposal:plan,args:structuredClone(args),first,after});
    return 'clarify';
  }
}
