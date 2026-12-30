import {test,expect} from 'bun:test';
import {authorizePlan,type Proposal,type Evidence} from './agreements';

const origin={account:'fixture',forum:'-100111',topic:'34',epoch:1,actor:'456',message:'102',update:'79'};
const proposal:Proposal={id:'cinema',revision:2,op:'create',pair:['123','456'],requester:'123',
  issued:100,expires:150,now:125,complete:true,booking:false};
const current:Evidence={origin,id:'cinema',revision:2,intent:'agree',at:122,original:true};
const first:Evidence={...current,origin:{...origin,actor:'123',message:'101',update:'78'},at:110};

test('agreement needs two distinct original authors on one exact proposal',()=>{
  expect(authorizePlan(origin,[first,current],proposal)).toBe('allow');
  for(const other of [{...first,original:false},{...first,revision:1},{...first,id:'other'},
      {...first,intent:'suggest' as const},{...first,at:99},...['actor','topic','epoch','account','message'].map(k=>
        ({...first,origin:{...first.origin,[k]:k==='actor'?'456':k==='message'?'102':'99'}}))]) {
    expect(authorizePlan(origin,[other,current],proposal)).toBe('clarify');
  }
  expect(authorizePlan(origin,[first,current],{...proposal,now:150})).toBe('clarify');
  expect(authorizePlan(origin,[first,current],{...proposal,complete:false})).toBe('clarify');
});

test('explicit request suffices, an uploaded or edited booking requires fresh confirmation',()=>{
  for(const op of ['create','move'] as const) {
    const request={...current,intent:'request' as const};
    const plan={...proposal,op};
    expect(authorizePlan(origin,[request],plan)).toBe('allow');
    const booking={...plan,booking:true};
    expect(authorizePlan(origin,[request],booking)).toBe('clarify');
    const confirm={...current,intent:'confirm' as const};
    expect(authorizePlan(origin,[confirm],booking)).toBe('allow');
    expect(authorizePlan(origin,[confirm],{...booking,revision:3})).toBe('clarify');
    expect(authorizePlan(origin,[confirm],{...booking,issued:123})).toBe('clarify');
  }
});

test('cancellation requires the requester answering the fresh question in this topic',()=>{
  const cancel={...proposal,op:'cancel' as const,requester:origin.actor};
  const yes={...current,intent:'confirm' as const};
  expect(authorizePlan(origin,[yes],cancel)).toBe('allow');
  expect(authorizePlan(origin,[yes],{...cancel,requester:'123'})).toBe('clarify');
  for(const change of [{topic:'general'},{account:'other'},{forum:'-100222'},{message:'103'},{epoch:2}])
    expect(authorizePlan({...origin,...change},[yes],cancel)).toBe('clarify');
  for(const change of [{original:false},{revision:1},{intent:'request' as const},{at:100}])
    expect(authorizePlan(origin,[{...yes,...change}],cancel)).toBe('clarify');
});

test('calendar conflict: only the requester can confirm an alternative to an explicit request',()=>{
  const request={...first,intent:'request' as const};
  const confirm={...current,intent:'confirm' as const};
  const plan={...proposal,alternative:true};
  expect(authorizePlan(origin,[request,confirm],plan)).toBe('clarify');
  const requester={...origin,actor:first.origin.actor};
  const yes={...confirm,origin:requester};
  expect(authorizePlan(requester,[request,yes],plan)).toBe('allow');
  expect(authorizePlan(requester,[request,yes],proposal)).toBe('clarify');
  expect(authorizePlan(requester,[{...request,original:false},yes],plan)).toBe('clarify');
});
