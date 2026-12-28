import {test,expect} from 'bun:test';
import {tick,startScheduler,type SchedulerIO} from './scheduler';
import type {Result} from './contracts';

test('revocation after claim settles a refusal before submission',async()=>{
  const scope={account:'fixture',forum:'-100111'};
  const source={scope,job:'price',revision:1,occurrence:31,epoch:1};
  let live=true;
  const steps:string[]=[];
  await tick(31,{scope,authority:()=>live?'a'.repeat(64):null,due:async()=>[{source,text:'Цена',authority:'a'.repeat(64)}],
    grant:async()=>({...scope,pair:['123','456'],bot:'789',verified:true,epoch:1,calendarEnabled:true,membershipPaused:false,ownerPaused:false}),
    resolve:async()=>({...scope,topic:'34',epoch:1,current:true,open:true}),claim:async()=>{live=false;steps.push('claim');return 'claimed'},
    submit:async()=>{steps.push('submit');return true},settle:async(_,i,r)=>{steps.push(r.status)},send:async()=>{steps.push('send');return 'sent'}});
  expect(steps).toEqual(['claim','denied']);
});

test('a saved price requires its original research authority through the last transport check',async()=>{
  const scope={account:'fixture',forum:'-100111'};
  const source={scope,job:'price',revision:1,occurrence:31,epoch:1};
  const authority='a'.repeat(64);
  let live='b'.repeat(64),rotate=false,claims=0,sends=0;
  const io={scope,authority:()=>live,due:async()=>[{source,text:'Цена',authority}],
    grant:async()=>({...scope,pair:['123','456'] as const,bot:'789',verified:true,epoch:1,calendarEnabled:true,
      membershipPaused:false,ownerPaused:false}),
    resolve:async()=>({...scope,topic:'34',epoch:1,current:true,open:true}),claim:async()=>{claims++;return 'claimed' as const},
    submit:async()=>{if(rotate)live='b'.repeat(64);return true},settle:async()=>{},send:async()=>{sends++;return 'sent' as const}};
  await tick(31,io);
  expect(claims).toBe(0);
  live=authority;rotate=true;await tick(31,io);
  expect(claims).toBe(1);expect(sends).toBe(0);
  live=authority;rotate=false;await tick(31,io);
  expect(sends).toBe(1);
});

test('one scheduler per scope, stale worker and timeout never resubmit a reminder',async()=>{
  const scope={account:'fixture',forum:'-100111'};
  const source={scope,job:'job',revision:1,occurrence:31,epoch:1};
  const calls:unknown[]=[];
  let receipt:Result|undefined;
  let current=false;
  const io:SchedulerIO={scope,due:async()=>[{source,text:'Кино в 19:00'}],
    grant:async()=>({...scope,pair:['123','456'],bot:'789',verified:true,epoch:1,calendarEnabled:true,
      membershipPaused:false,ownerPaused:false}),
    resolve:async()=>({...scope,topic:'34',epoch:1,current,open:true}),claim:async()=>receipt??'claimed',
    submit:async()=>{if(receipt)return false;receipt={status:'unknown',data:{}};return true;},
    settle:async(_,i,r)=>{receipt=r;},send:async(target)=>{calls.push(target);throw Error('timeout');}};
  await tick(31,io);
  expect(calls).toHaveLength(0);
  current=true;
  await Promise.all([tick(31,io),tick(31,io)]);
  await tick(32,io);
  expect(calls).toEqual([{...scope,topic:'34'}]);
  const stop=startScheduler(io);
  try { expect(()=>startScheduler({...io})).toThrow(); } finally { stop(); }
  startScheduler(io)();
});
