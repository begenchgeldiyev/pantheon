import {test,expect} from 'bun:test';
import {prepareMedia,voiceReply,type TrustedMedia,type MediaIO} from './media';
import {authorizePlan} from './agreements';

const origin={account:'fixture',forum:'-100111',topic:'34',epoch:1,actor:'123',message:'12',update:'21'};
const source:TrustedMedia={origin,album:'one',ref:'receipt',created:100,mime:'image/png'};
function fixture(){
  const seen:string[]=[];
  const io:MediaIO={now:120,retention:60,authorized:async()=>true,read:async item=>{
    seen.push(item.ref);
    return {images:[{data:'eA=='}],text:'TICKET',audio:'eQ==',sampled:true};
  },transcribe:async()=> 'Голос',analyze:async()=>({itinerary:{flight:'AB123',bookingCode:'PRIVATE'},
    purchase:{amount:'100',currency:'RUB',card:'PRIVATE'}})};
  return {io,seen};
}

test('same receipt two topics, mismatched albums and expired uploads stay separate',async()=>{
  const {io,seen}=fixture();
  for(const item of [{...source,origin:{...origin,topic:'55'}},{...source,created:60},
    {...source,origin:{...origin,actor:'456'}},{...source,origin:{...origin,epoch:3}}]) {
    expect((await prepareMedia(origin,[item],io)).clarify).toBe(true);
  }
  await prepareMedia(origin,[source,{...source,album:'two',ref:'other'}],io);
  expect(seen).toHaveLength(0);
  const next={...source,origin:{...origin,message:'13',update:'22'},ref:'other'};
  const context=await prepareMedia(origin,[source,next],io);
  expect(seen).toEqual(['receipt','other']);
  expect(context.items[1].transcript).toBe('Голос');
  expect(context.items[0].sampled).toBe(true);
});

test('the first photo expires while the second is analyzed',async()=>{
  const {io}=fixture();
  const next={...source,origin:{...origin,message:'13',update:'22'},created:110,ref:'other'};
  let count=0;
  io.authorized=async(_,expires)=>io.now<expires;
  io.analyze=async()=>{if (++count===2) io.now=165;return {};};
  expect(await prepareMedia(origin,[source,next],io)).toEqual({clarify:true,items:[]});
  expect(count).toBe(2);
});

test('ticket waits for confirmation and never carries booking or card secrets into candidate facts',async()=>{
  const {io}=fixture();
  const item={...source,caption:'запиши',quoted:'да',ownerPhotoIndex:3};
  const context=await prepareMedia(origin,[item],io);
  expect(context.items[0].origin).toEqual(origin);
  expect(context.items[0].expires).toBe(160);
  const facts=context.items[0].candidates;
  expect(facts.itinerary).toEqual({flight:'AB123',tentative:true});
  expect(facts.purchase).toEqual({amount:'100',currency:'RUB'});
  expect(JSON.stringify(context)).not.toMatch(/PRIVATE|ownerPhotoIndex|запиши/);
  expect(authorizePlan(origin,[],{id:'one',op:'create',pair:['123','456'],requester:'123',issued:100,
    expires:180,now:120,complete:true,booking:true,revision:1})).toBe('clarify');
});

test('revocation between extraction and transcription prevents provider calls',async()=>{
  const {io}=fixture();
  const calls:string[]=[];
  let allowed=true;
  io.authorized=async()=>allowed;
  io.read=async()=>{allowed=false;return {images:[],audio:'eQ=='};};
  io.transcribe=async()=>{calls.push('speech');return 'hi';};
  io.analyze=async()=>{calls.push('vision');return {};};
  expect((await prepareMedia(origin,[source],io)).clarify).toBe(true);
  expect(calls).toEqual([]);
});

test('voice plus address and synthesis failure before submission',async()=>{
  const address='Томск, Ленина 1';
  const speech=async()=> 'voice_1';
  expect(await voiceReply(false,'Ответ',address,speech)).toEqual([{kind:'text',text:`Ответ\n${address}`}]);
  expect(await voiceReply(true,'Ответ',address,speech)).toEqual([{kind:'voice',ref:'voice_1'},{kind:'text',text:address}]);
  expect(await voiceReply(true,'Ответ',address,async()=>{throw Error();})).toEqual([{kind:'text',text:`Ответ\n${address}`}]);
  expect(await voiceReply(true,address,address,async()=>{throw Error();})).toEqual([{kind:'text',text:address}]);
});
