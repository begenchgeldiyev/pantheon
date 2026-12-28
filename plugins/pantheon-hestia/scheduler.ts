import type {JobRef,Scope} from './contracts.ts';
import {deliver,type DeliveryIO} from './outbound.ts';

export type SchedulerIO = DeliveryIO & {
  scope:Scope;
  due:(scope:Scope,now:number)=>Promise<{source:JobRef;text:string;authority?:string}[]>;
  authority?:()=>string|null;
};

export async function tick(now:number,io:SchedulerIO):Promise<void> {
  const {account,forum}=io.scope;
  for (const {source,text,authority} of await io.due(io.scope,now)) {
    if (source.scope?.account!==account || source.scope?.forum!==forum || source.occurrence>now) continue;
    const current=()=>authority===undefined||typeof authority==='string'&&/^[a-f0-9]{64}$/.test(authority)&&io.authority?.()===authority;
    if(!current())continue;
    await deliver(source,[{kind:'text',text}],{...io,
      submit:async(job,index,part,target)=>{
        if(current())return io.submit(job,index,part,target);
        await io.settle(job,index,{status:'denied',data:{}});
        return false;
      },
      send:(...args)=>current()?io.send(...args):Promise.resolve('failed'),
    });
  }
}

const running = new Set<string>();

export function startScheduler(io:SchedulerIO) {
  const key=JSON.stringify([io.scope.account,io.scope.forum]);
  if (running.has(key)) throw Error('Scheduler already running');
  running.add(key);
  let busy=false,stopped=false;
  const timer=setInterval(async()=>{
    if (busy || stopped) return;
    busy=true;
    try { await tick(Math.floor(Date.now()/1000),io); }
    catch { /* Re-evaluate persisted work next tick. Never log the payload. */ }
    finally { busy=false; }
  },15000);
  timer.unref();
  return ()=>{
    if (stopped) return;
    stopped=true;
    clearInterval(timer);
    running.delete(key);
  };
}
