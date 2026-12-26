import {test, expect} from 'bun:test';
import {deliver, nativeOutbound, type Part, type DeliveryIO} from './outbound';
import type {Access, Origin, Result} from './contracts';

const origin:Origin = {account:'fixture',forum:'-1001234567',topic:'34',actor:'123',message:'101',update:'47',epoch:7};
const text:Part = {kind:'text',text:'Привет'};
function fixture() {
  const grant:Access = {account:origin.account,forum:origin.forum,pair:['123','456'],bot:'789',epoch:7,
    verified:true,membershipPaused:false,ownerPaused:false,calendarEnabled:true};
  const route = {account:grant.account,forum:grant.forum,topic:'34',open:true,current:true,epoch:7};
  const calls:unknown[] = [];
  const receipts = new Map<number,Result>();
  const io:DeliveryIO = {
    grant:async()=>({...grant}),resolve:async()=>({...route}),
    claim:async(_,index)=>receipts.get(index) ?? 'claimed',
    submit:async(_,index)=>{receipts.set(index,{status:'unknown',data:{}});return true;},
    settle:async(_,index,outcome)=>{receipts.set(index,outcome);},
    send:async(target,part)=>{calls.push({target,part});return 'sent';},
  };
  return {grant,route,calls,receipts,io};
}

test('pause after enqueue, deleted source, stale epoch and closed topic stop output', async () => {
  for (const change of [{membershipPaused:true},{ownerPaused:true},{epoch:8},{verified:false},{pair:['456','999']}]) {
    const {io,grant,calls} = fixture();
    io.claim = async()=>{Object.assign(grant,change);return 'claimed';};
    expect((await deliver(origin,[text],io)).status).toBe('denied');
    expect(calls).toHaveLength(0);
  }
  for (const change of [{open:false},{current:false},{epoch:9}]) {
    const {io,route,calls} = fixture();
    Object.assign(route,change);
    expect((await deliver(origin,[text],io)).status).toBe('denied');
    expect(calls).toHaveLength(0);
  }
});

test('destination substitution and hidden transport fields never reach Telegram', async () => {
  for (const change of [{topic:'general'},{topic:'78'},{account:'other'},{forum:'123'}]) {
    const {io,route,calls} = fixture();
    Object.assign(route,change);
    await deliver(origin,[text],io);
    expect(calls).toHaveLength(0);
  }
  for (const extra of [{to:'123'},{replyTo:'9'},{threadId:44},{mediaUrl:'file:///private'}]) {
    const {io,calls} = fixture();
    await deliver(origin,[text,{...text,...extra}],io);
    expect(calls).toHaveLength(0);
  }
});

test('reply and reaction follow immutable topic id, silence produces no double answer', async () => {
  for (const part of [text,{kind:'reaction' as const,emoji:'👍'}]) {
    const {io,calls,route} = fixture();
    Object.assign(route,{name:'новое название'});
    await deliver(origin,[],io);
    expect(calls).toHaveLength(0);
    expect(await deliver(origin,[part],io)).toEqual({status:'ok',data:{sent:1}});
    await deliver(origin,[part],io);
    expect(calls).toEqual([{target:{account:'fixture',forum:'-1001234567',topic:'34',message:'101'},part}]);
  }
});

test('partial output is durable, unknown submission stops the next part and replay', async () => {
  const {io,calls,receipts} = fixture();
  io.send = async(_,part)=>{calls.push(part);if(calls.length===2) throw Error('timeout');return 'sent';};
  for (let i=0;i<2;i++) expect(await deliver(origin,[text,{kind:'voice',ref:'v1'},text],io))
    .toEqual({status:'unknown',data:{}});
  expect(calls).toHaveLength(2);
  expect(receipts.get(0)?.data).toEqual({sent:1});
  expect(receipts.get(1)?.status).toBe('unknown');
});

test('jobs resolve stored topic and recheck after each part',async()=>{
  const {io,calls,grant,route} = fixture();
  const job = {scope:{account:origin.account,forum:origin.forum},job:'digest',revision:2,occurrence:1234,epoch:7};
  route.topic='general';
  io.send = async target=>{calls.push(target);grant.ownerPaused=true;return 'sent';};
  expect((await deliver(job,[text,text],io)).status).toBe('denied');
  expect(calls).toEqual([{...job.scope,topic:'general'}]);
});

test('native final and queued output use only the trusted delivery lane',async()=>{
  const {io,calls} = fixture();
  const sessionKey='agent:hestia:telegram:group:-1001234567:topic:34';
  const input={sessionKey,accountId:'fixture',to:origin.forum,threadId:34,payload:{text:'Привет'}};
  const guard=nativeOutbound(async()=>({origin,sessionKey}),io);
  for (const stage of ['reply','message'] as const) {
    for (const change of [{threadId:35},{to:'123'},{sessionKey:'agent:zeus:main'},
        {payload:{text:'NO_REPLY'}},{payload:{text:'hello',mediaUrl:'file:///private'}}]) {
      expect(await guard(stage,{...input,...change})).toBe(false);
    }
    expect(calls).toHaveLength(stage==='reply'?0:1);
    expect(await guard(stage,input)).toBe(false);
  }
  expect(calls).toHaveLength(1);
});

test('conflicting native metadata and ambiguous sources do not authorize a send',async()=>{
  const {io,calls}=fixture();
  const sessionKey='agent:hestia:telegram:group:-1001234567:topic:34';
  const guard=nativeOutbound(async()=>({origin,sessionKey}),io);
  for (const context of [{sessionKey:'agent:zeus:main'},{accountId:'other'},{conversationId:'123'}]) {
    await guard('reply',{sessionKey,accountId:'fixture',to:origin.forum,payload:{text:'Привет'},context});
    expect(calls).toHaveLength(0);
  }
  const ambiguous={...origin,scope:{account:origin.account,forum:origin.forum},job:'job',occurrence:4,revision:1};
  await deliver(ambiguous,[text],io);
  expect(calls).toHaveLength(0);
});

test('access lost after a claim releases a definite refusal instead of stranding the claim',async()=>{
  const {io,grant,receipts,calls}=fixture();
  io.claim=async()=>{grant.ownerPaused=true;return 'claimed';};
  expect((await deliver(origin,[text],io)).status).toBe('denied');
  expect(receipts.get(0)?.status).toBe('denied');
  expect(calls).toHaveLength(0);
});
