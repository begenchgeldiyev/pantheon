import {test} from 'node:test';
import assert from 'node:assert/strict';
import {voiceReply} from '../plugins/pantheon-hestia/media.ts';
import {deliver} from '../plugins/pantheon-hestia/outbound.ts';

test('an uncertain voice submission cannot turn into a second spoken or text reply',async()=>{
  const source={account:'fixture',forum:'-100111',topic:'34',epoch:1,actor:'123',message:'12',update:'21'};
  const calls=[];
  let receipt;
  const io={grant:async()=>({...source,verified:true,membershipPaused:false,ownerPaused:false,pair:['123','456'],bot:'789'}),
    resolve:async()=>({...source,current:true,open:true}),claim:async()=>receipt??'claimed',
    submit:async()=>{receipt={status:'unknown',data:{}};return true;},settle:async()=>{},
    send:async(_,part)=>{calls.push(part);throw Error('timeout');}};
  const parts=await voiceReply(true,'Ответ','Адрес',async()=> 'voice');
  for(let i=0;i<2;i++)assert.equal((await deliver(source,parts,io)).status,'unknown');
  assert.deepEqual(calls,[{kind:'voice',ref:'voice'}]);
});
