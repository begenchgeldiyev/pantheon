import {test,expect} from 'bun:test';
import {tick,startScheduler,type SchedulerIO} from './scheduler';
import type {Result} from './contracts';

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
