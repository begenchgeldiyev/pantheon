// December only. Invoked inside telegram-dispatch's disconnected, disposable HOME.
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import {readFileSync,rmSync,writeFileSync} from 'node:fs';
import {homedir} from 'node:os';
import {join} from 'node:path';
import {DatabaseSync} from 'node:sqlite';

const calendar='primary';
const at=(hour,minute='00')=>`2026-12-31T${hour}:${minute}:00+07:00`;
const reading={action:'prepare',calendar,item:'reading',operation:'create',summary:'Чтение',start:at(15),end:at(16)};
const mail={...reading,item:'mail',summary:'Разбор почты',dependsOn:'move'};
const first='Добавь «Чтение» 31 декабря с 15:00 до 16:00.';
const second='Перенеси «Чтение» на 16:00–17:00 и добавь «Разбор почты» с 15:00 до 16:00.';
const labelArgs=(item,label,{id,summary,colorId})=>({action:'verify_label',calendar,item,label,event:{id,summary,colorId}});

// The operator supplies this executable outside the repository. Use a synthetic
// mapping, record its whole input and exercise bad outputs at the process boundary.
function installLabels(t,dir) {
  assert.equal(homedir(),'/tmp/home');
  const file=join(homedir(),'bin','pantheon-plan');
  const log=join(dir,'labels.jsonl'),fault=join(dir,'label-fault');
  writeFileSync(fault,'');
  writeFileSync(file,`#!/usr/bin/python3
import json, sys
from pathlib import Path
data=json.load(sys.stdin)
with open('${log}', 'a') as f:
    print(json.dumps([sys.argv[1:],data]),file=f)
mode=Path('${fault}').read_text()
label,color={'Чтение':('reading','2'),'Разбор почты':('work','9')}[data['event']['summary']]
answer={'status':'verified','label':label,'colorId':color}
if mode=='malformed':
    print('{')
elif mode=='missing':
    print('{"status":"verified"}')
else:
    if mode=='extra': answer['unexpected']='private'
    print(json.dumps(answer))
    if mode=='failed': sys.exit(1)
`,{flag:'wx',mode:0o700});
  t.after(()=>rmSync(file,{force:true}));
  writeFileSync(log,'');
  return {
    fault:mode=>writeFileSync(fault,mode),
    calls:()=>readFileSync(log,'utf8').trim().split('\n').map(line=>JSON.parse(line)),
    remove:()=>rmSync(file),
  };
}

export async function exerciseOwnerCalendar(t,{load,cfg,dir,message,ingress,sender,handoff,embeddedReceipt,enabled}) {
  const {calendarReceiptTool}=await load('pantheon-native-images.mjs');
  const {invalidateCalendarInstruction}=await load('pantheon-image-reply.mjs');
  const {s:wrap}=await load('agent-tools.before-tool-call.wrapper-DYnQlrMz.mjs');
  const {O:setConfig}=await load('runtime-snapshot-vj1MIh8M.mjs');
  const labels=installLabels(t,dir);
  const base=enabled?2000:3000;
  const ctx={agentId:'main',sessionKey:'agent:main:main',config:cfg};
  const source=async(id,text,extra={})=>ingress({...message,message_id:id,text,...extra});
  async function send(ctx,text,{senderIsOwner=true,...args}={}) {
    const route=sender({senderIsOwner,pantheonImageReply:ctx[Symbol.for('pantheon.image.reply')]});
    const {calls,error}=await route('main',text,args);
    assert.ifError(error);
    assert.equal(calls.length,1);
    return calls[0];
  }
  function bind(request,id) {
    assert.equal(request.sessionKey,ctx.sessionKey);
    assert.equal(request.attachments,undefined);
    const {inputProvenance}=request;
    assert.ok(inputProvenance.imageReplyId);
    const tool=calendarReceiptTool('main',{...ctx,inputProvenance});
    assert.equal(tool?.name,'calendar_receipt');
    const wrapped=wrap(tool,ctx);
    return async args=>{
      const {details,content}=await wrapped.execute(randomUUID(),args);
      assert.deepEqual(JSON.parse(content[0].text),details);
      assert.equal(details.request,String(id));
      return details;
    };
  }

  // Wrap the simulated calendar exactly like a private tool. Writes use only
  // prepared fields. Read-back comes from a separate snapshot of provider state.
  const events=new Map(),writes=[],attempts=[];
  function google(name,operation) {
    const tool=wrap({name:'google-calendar__'+name,description:'fixture',parameters:{type:'object'},
      async execute(_,args){
        assert.equal(args.calendarId,calendar);
        const details=structuredClone(operation(args));
        return {details,content:[{type:'text',text:JSON.stringify(details)}]};
      }},ctx);
    return async args=>(await tool.execute(randomUUID(),{calendarId:calendar,...args})).details;
  }
  const list=google('list-events',()=>[...events.values()]);
  const get=google('get-event',({eventId})=>events.get(eventId));
  let created=0,failure;
  const create=google('create-event',({calendarId,...fields})=>{
    const id='event-'+base+'-'+(++created);
    attempts.push(['create',id]);
    assert.ok(fields.extendedProperties.private.pantheonRequest);
    if(failure)return failure;
    events.set(id,{id,...fields});
    writes.push(['create',id]);
    return {id};
  });
  const update=google('update-event',({eventId,start,end})=>{
    assert.ok(events.has(eventId));
    attempts.push(['update',eventId]);
    if(failure)return failure;
    events.set(eventId,{...events.get(eventId),start,end});
    writes.push(['update',eventId]);
    return {id:eventId};
  });
  async function verify(receipt,item,id,label) {
    const event=await get({eventId:id});
    assert.equal((await receipt({action:'resolve',calendar,item,event})).status,'verified');
    const args=labelArgs(item,label,event);
    const result=await receipt(args);
    assert.deepEqual([result.status,result.label,result.colorId],['verified',label,event.colorId]);
    return event;
  }

  const one=await handoff(await source(base,first),first);
  assert.ok(one.message.endsWith(first));
  const initial=bind(one,base);
  assert.deepEqual(await list(),[]);
  const plan=await embeddedReceipt(one,'calendar_receipt',reading);
  assert.deepEqual([plan.status,plan.request],['ready',String(base)]);
  const {id}=await create({...plan.fields,colorId:'2'});
  const original=await verify(initial,'reading',id,'reading');
  assert.deepEqual([original.summary,original.start,original.end],['Чтение',at(15),at(16)]);

  // No dependent write is permitted after a rejection or a lost response,
  // even if the same message is processed again.
  const [target]=await list();
  const move={action:'prepare',calendar,item:'move',operation:'update',event:target,change:'move',minutes:60};
  async function failedMove(offset,event,evidence,status){
    const attempt={...move,event};
    const receipt=bind(await send(await source(base+offset,second),second),base+offset);
    const prepared=await receipt(attempt);
    assert.equal(prepared.status,'ready');
    assert.equal(prepared.fields.eventId,event.id);
    failure=evidence;
    const result=await update(prepared.fields);
    failure=undefined;
    const outcome=await receipt({action:'resolve',calendar,item:'move',...result});
    const dependent=await receipt(mail);
    assert.deepEqual([outcome.status,dependent.status,dependent.reason],[status,'skipped','unverified_dependency']);
    assert.equal(dependent.fields,undefined);
    assert.equal((await receipt({action:'status',calendar,item:'move'})).status,status);
    assert.equal((await receipt(attempt)).fields,undefined);
    assert.equal((await receipt(mail)).status,'skipped');
    assert.deepEqual(writes,[['create',id]]);
  }
  await failedMove(2,target,{rejected:true},'failed');
  assert.deepEqual(await list(),[original]);

  // A timed-out move blocks further moves of that marked event. Give this
  // branch its own provider event and leave its receipt unresolved.
  const timeout={...target,id:id+'-timeout',extendedProperties:{private:{pantheonRequest:randomUUID()}}};
  events.set(timeout.id,structuredClone(timeout));
  await failedMove(3,timeout,{error:'timeout'},'unknown');
  assert.deepEqual(await list(),[original,timeout]);
  events.delete(timeout.id);

  // The quoted message is not the authority for the second request.
  const reply_to_message={...message,message_id:base,text:first};
  const two=await handoff(await source(base+1,second,{reply_to_message}),second);
  assert.ok(two.message.endsWith(second));
  assert.notEqual(two.inputProvenance.imageReplyId,one.inputProvenance.imageReplyId);
  const next=bind(two,base+1);
  assert.deepEqual(await list(),[target]);
  const shift=await embeddedReceipt(two,'openclaw:core:calendar_receipt',move);
  assert.deepEqual([shift.status,shift.request],['ready',String(base+1)]);
  assert.deepEqual(shift.fields,{eventId:id,start:at(16),end:at(17)});
  assert.equal((await next(mail)).status,'skipped');
  await update(shift.fields);
  const moved=await verify(next,'move',id,'reading');
  assert.ok((await list()).every(e=>e.start>=mail.end || e.end<=mail.start));
  const freed=await next(mail);
  assert.equal(freed.status,'ready');
  const added=await create({...freed.fields,colorId:'9'});
  const inbox=await verify(next,'mail',added.id,'work');
  assert.deepEqual(labels.calls(),[original,moved,inbox].map(({id,summary,colorId},i)=>
    [['verify-label'],{calendar,label:i===2?'work':'reading',event:{id,summary,colorId}}]));

  // New ingress and sessions_send tickets, same Telegram IDs and SQLite keys.
  for(const [offset,text,items] of [[0,first,[reading]],[1,second,[move,mail]]]){
    const replay=bind(await send(await source(base+offset,text),text),base+offset);
    for(const item of items){
      const result=await replay(item);
      assert.equal(result.status,'verified');
      assert.equal(result.fields,undefined);
    }
  }
  assert.deepEqual(attempts,[['create',id],['update',id],['update',timeout.id],['update',id],['create',added.id]]);
  assert.deepEqual(writes,[['create',id],['update',id],['create',added.id]]);
  assert.deepEqual((await list()).map(({summary,start,end,colorId})=>[summary,start,end,colorId]),[
    ['Чтение',at(16),at(17),'2'],['Разбор почты',at(15),at(16),'9']]);

  const db=new DatabaseSync(join(dir,'calendar','calendar.sqlite'),{readOnly:true});
  try {
    const rows=db.prepare('SELECT owner,calendar,request,item,status FROM operations WHERE CAST(request AS INTEGER) BETWEEN ? AND ? ORDER BY request,item')
      .all(base,base+3);
    assert.deepEqual(rows.map(row=>Object.values(row)),[
      [0,'reading','verified'],[1,'mail','verified'],[1,'move','verified'],[2,'move','failed'],[3,'move','unknown'],
    ].map(([offset,item,status])=>['123',calendar,String(base+offset),item,status]));
  } finally { db.close(); }

  const valid=labelArgs('mail','work',inbox);
  for(const mode of ['missing','malformed','failed','extra']){
    labels.fault(mode);
    assert.equal((await next(valid)).status,'unknown',mode);
  }
  labels.fault('');
  for(const args of [{...valid,label:'reading'},labelArgs('mail','work',{...inbox,colorId:'2'}),{...valid,event:{id:added.id}}])
    assert.equal((await next(args)).status,'unknown');
  const ref={request:String(base),item:'reading'};
  for(const extra of [{owner:'456'},{request:'777'},{command:'id'},{dependsOn:'move'},
    {related:ref},{replaces:ref},{revision:1},{approved:true},{events:[]}])
    await assert.rejects(next({...move,...extra}),/invalid calendar arguments/i);

  const turn={...ctx,inputProvenance:two.inputProvenance};
  for(const agent of ['zeus','seneca','hestia','u_123'])assert.equal(calendarReceiptTool(agent,turn),undefined);
  for(const override of [{sourceTool:'exec'},{sourceChannel:'slack'},{kind:'external_user'},{sourceSessionKey:'agent:hestia:main'},
    {imageReplyId:randomUUID()},{telegramInstructionId:'777'}])
    assert.equal(calendarReceiptTool('main',{...ctx,inputProvenance:{...two.inputProvenance,...override}}),undefined);
  assert.equal(calendarReceiptTool('main',{...turn,sessionKey:'agent:main:other'}),undefined);
  const forwarded=await send(await source(base+4,first,{forward_origin:{type:'hidden_user'}}),first);
  const untrusted=await send(await source(base+5,first),first,{senderIsOwner:false});
  for(const {inputProvenance} of [forwarded,untrusted])
    assert.equal(calendarReceiptTool('main',{...ctx,inputProvenance}),undefined);

  // Only the owner's exact words without a separate description carry calendar authority.
  const readOnly='Проверь календарь, ничего не добавляй';
  const substitute='Добавь Чтение на 15:00–16:00';
  const ownerTurn=await source(base+6,readOnly);
  for(const [text,args] of [[substitute,{}],[readOnly,{description:substitute}]]){
    const request=await send(ownerTurn,text,args);
    assert.ok(request.message.endsWith(text));
    assert.equal(calendarReceiptTool('main',{...ctx,inputProvenance:request.inputProvenance}),undefined);
  }
  const exact=bind(await send(ownerTurn,readOnly),base+6);
  assert.equal((await exact({action:'status',calendar,item:'reading'})).status,'unknown');

  const before=labels.calls();
  // Steering the recipient must also revoke an already-created tool closure.
  invalidateCalendarInstruction({...ctx,inputProvenance:one.inputProvenance});
  assert.equal(calendarReceiptTool('main',{...ctx,inputProvenance:one.inputProvenance}),undefined);
  await assert.rejects(initial(labelArgs('reading','reading',original)),/instruction expired/i);
  assert.ok(calendarReceiptTool('main',turn));
  setConfig({...cfg,commands:{ownerAllowFrom:['telegram:456']}});
  try {
    assert.equal(calendarReceiptTool('main',turn),undefined);
    await assert.rejects(next(valid),/instruction expired/i);
  } finally { setConfig(cfg); }
  assert.deepEqual(labels.calls(),before);
  labels.remove();
  assert.equal((await next(valid)).status,'unknown');
  const expired=Date.now()+11*60_000;
  const clock=t.mock.method(Date,'now',()=>expired);
  try { assert.equal(calendarReceiptTool('main',turn),undefined); }
  finally { clock.mock.restore(); }

  // Each branch starts from the same timetable with distinct Telegram and event
  // IDs. Keep the same durable helper store across turns and replay admissions.
  async function linkedEdits(offset,{call=false,late=false,fault,lostCreate=false,route=send}={}) {
    const start=base+offset;
    const book={id:'book-'+start,summary:'Чтение',start:at(12),end:at(13)};
    const meeting={id:'call-'+start,summary:'Звонок',start:at(13),end:at(14)};
    events.clear();
    events.set(book.id,book);
    if(call)events.set(meeting.id,meeting);
    const count=attempts.length;
    const calls=()=>attempts.slice(count);
    const correction='нет, обед до 1310';
    const half=at(12,30),ten=at(13,10);
    async function admit(index,text,route=send) {
      const id=start+index;
      const request=await route(await source(id,text),text);
      assert.ok(request.message.endsWith(text));
      return {request,receipt:bind(request,id)};
    }
    function noWrite(result) {
      assert.notEqual(result.status,'ready');
      assert.equal(result.fields,undefined);
    }
    const shorten=await admit(0,'Чтение до 1230',route);
    const cut=await shorten.receipt({action:'stage',calendar,item:'shorten',operation:'update',
      event:await get({eventId:book.id}),start:at(12),end:half,events:await list()});
    noWrite(cut);
    const cutRef={request:cut.request,item:'shorten'};
    const lunch=await admit(1,'с 1230до1300 обед',route);
    const add={action:'stage',calendar,item:'lunch',operation:'create',summary:'Обед',
      start:half,end:at(13),related:cutRef,revision:cut.revision,events:await list()};
    if(route===handoff){
      for(const extra of [{owner:'456'},{calendar:'other'},{scope:'occurrence'}])
        await assert.rejects(lunch.receipt({...add,related:{...cutRef,...extra}}),/invalid calendar arguments/i);
    }
    const pair=await lunch.receipt(add);
    noWrite(pair);
    assert.deepEqual(pair.conflicts,[]);
    const lunchRef={request:pair.request,item:add.item};
    let current=lunch,related=lunchRef,plan=pair;
    const extend={calendar,item:'extend',operation:'create',summary:'Обед',start:half,end:ten};
    const revise={action:'stage',...extend,replaces:lunchRef,revision:pair.revision,events:await list()};
    if(!late){
      current=await admit(2,correction,route);
      plan=route===handoff?await embeddedReceipt(current.request,'calendar_receipt',revise):await current.receipt(revise);
      noWrite(plan);
      assert.equal(plan.request,String(start+2));
      assert.ok(plan.revision>pair.revision);
      assert.deepEqual(plan.conflicts,call?[{start:at(13),end:ten}]:[]);
      assert.equal(plan.summary.split('?').length-1,Number(call));
      related={request:plan.request,item:revise.item};
    }
    const advance=async(revision,extra={})=>current.receipt({action:'advance',calendar,item:related.item,
      related,revision,events:await list(),...extra});
    if(call){
      noWrite(await advance(plan.revision));
      current=await admit(3,'Да, оставь пересечение со звонком');
      noWrite(await advance(pair.revision,{approved:true}));
    }
    assert.deepEqual(calls(),[]);
    const firstWrite=await advance(plan.revision,call?{approved:true}:{});
    assert.deepEqual([firstWrite.status,firstWrite.write,firstWrite.operation],['ready',cutRef,'update']);
    assert.deepEqual(firstWrite.fields,{eventId:book.id,start:at(12),end:half});
    failure=fault;
    const response=await update(firstWrite.fields);
    failure=undefined;
    const settle=(write,evidence)=>current.receipt({action:'settle',calendar,item:related.item,related:write,...evidence});
    noWrite(await settle(firstWrite.write,fault?response:{event:await get({eventId:response.id})}));
    const inspect=()=>current.receipt({action:'inspect',calendar,item:related.item,related});
    const state=await inspect();
    noWrite(state);
    const secondWrite=await advance(state.revision);
    if(fault){
      noWrite(secondWrite);
      assert.equal(state.status,fault.rejected?'failed':'unknown');
      assert.equal(secondWrite.status,state.status);
      assert.deepEqual(calls(),[['update',book.id]]);
      assert.deepEqual(await list(),[book]);
      return;
    }
    assert.deepEqual([secondWrite.status,secondWrite.write,secondWrite.operation],['ready',related,'create']);
    if(lostCreate)failure={error:'timeout'};
    const added=await create(secondWrite.fields);
    failure=undefined;
    if(lostCreate){
      const timedOut=await settle(secondWrite.write,added);
      noWrite(timedOut);
      assert.deepEqual(timedOut.write,lunchRef);
      current=await admit(2,correction);
      const unresolved=await current.receipt({...revise,revision:timedOut.revision,events:await list()});
      noWrite(unresolved);
      assert.equal(unresolved.status,'unknown');
      assert.deepEqual(unresolved.write,lunchRef);
      assert.match(unresolved.summary,/12:00–12:30/);
      noWrite(await advance(unresolved.revision));

      // Dropping the link must not turn this same correction into a fresh create.
      noWrite(await current.receipt({action:'prepare',...extend}));
      const standalone=await current.receipt({action:'stage',...extend,events:await list()});
      noWrite(standalone);
      const correctionRef={request:unresolved.request,item:extend.item};
      noWrite(await advance(standalone.revision??1,{item:extend.item,related:correctionRef,approved:true}));
      assert.ok(!['staged','confirm'].includes(standalone.status));
      const pending=await inspect();
      assert.equal(pending.status,'unknown');
      assert.deepEqual(pending.write,lunchRef);
      assert.deepEqual(pending.lookup,secondWrite.fields.extendedProperties.private);
      assert.deepEqual(calls().map(([op])=>op),['update','create']);
      return;
    }
    const meal=await get({eventId:added.id});
    assert.deepEqual([meal.summary,meal.start,meal.end],['Обед',half,late?at(13):ten]);
    noWrite(await settle(secondWrite.write,{event:meal}));
    const done=await inspect();
    noWrite(done);
    assert.equal(done.status,'verified');
    assert.match(done.summary,/12:00–12:30/);
    assert.ok(done.summary.includes(late?'12:30–13:00':'12:30–13:10'));
    assert.deepEqual(calls(),[['update',book.id],['create',meal.id]]);
    if(call)assert.deepEqual(await get({eventId:meeting.id}),meeting);

    current=await admit(2,correction);
    if(late){
      // A verified lunch cannot be replaced with another create. Read it back
      // and use its actual provider ID for the new instruction.
      const refused=await current.receipt({...revise,revision:done.revision,events:await list()});
      noWrite(refused);
      assert.equal(refused.status,'stale');
      const change={action:'stage',calendar,item:'extend',operation:'update',replaces:lunchRef,
        revision:refused.revision,events:await list(),event:await get({eventId:meal.id}),start:half,end:ten};
      const revised=await current.receipt(change);
      noWrite(revised);
      assert.equal(revised.status,'staged');
      assert.ok(revised.revision>refused.revision);
      related={request:revised.request,item:change.item};
      const stale=await advance(refused.revision,{approved:true});
      noWrite(stale);
      assert.equal(stale.status,'stale');
      const targeted=await advance(revised.revision);
      assert.equal(targeted.status,'ready');
      assert.deepEqual(targeted.write,related);
      assert.deepEqual(targeted.fields,{eventId:meal.id,start:half,end:ten});
      await update(targeted.fields);
      const settled=await settle(targeted.write,{event:await get({eventId:meal.id})});
      assert.equal(settled.status,'verified');
      assert.match(settled.summary,/12:30–13:10/);
      assert.deepEqual(calls(),[['update',book.id],['create',meal.id],['update',meal.id]]);
    }else{
      const replay=await current.receipt({...revise,events:await list()});
      noWrite(replay);
      assert.equal(replay.status,'verified');
      noWrite(await advance(done.revision));
      assert.deepEqual(calls(),[['update',book.id],['create',meal.id]]);
    }
  }
  await linkedEdits(10,{route:handoff});
  await linkedEdits(20,{call:true});
  await linkedEdits(30,{fault:{error:'timeout'}});
  await linkedEdits(40,{fault:{rejected:true}});
  await linkedEdits(50,{late:true});
  await linkedEdits(60,{late:true,lostCreate:true});
}
