// December only. Invoked inside telegram-dispatch's disconnected, disposable HOME.
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import {readFileSync,rmSync,writeFileSync} from 'node:fs';
import {homedir} from 'node:os';
import {join} from 'node:path';
import {DatabaseSync} from 'node:sqlite';

const calendar='primary';
const at=hour=>`2026-12-31T${hour}:00:00+07:00`;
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

export async function exerciseOwnerCalendar(t,{load,cfg,dir,message,ingress,sender,handoff,embeddedPrepare,enabled}) {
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
  const events=new Map(),writes=[];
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
  const create=google('create-event',({calendarId,...fields})=>{
    const id='event-'+base+'-'+(events.size+1);
    assert.ok(fields.extendedProperties.private.pantheonRequest);
    events.set(id,{id,...fields});
    writes.push(['create',id]);
    return {id};
  });
  let failure;
  const update=google('update-event',({eventId,start,end})=>{
    assert.ok(events.has(eventId));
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
  const plan=await embeddedPrepare(one,'calendar_receipt',reading);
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
  const shift=await embeddedPrepare(two,'openclaw:core:calendar_receipt',move);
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
  for(const extra of [{owner:'456'},{request:'777'},{command:'id'},{dependsOn:'move'}])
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
}
