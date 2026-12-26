import {test, expect} from 'bun:test';
import type {Access} from './contracts';
import {admit, membershipChange} from './admission';

const access:Access = {account:'fixture',forum:'-1001234567',pair:['123','456'],bot:'789',epoch:7,
  verified:true,membershipPaused:false,ownerPaused:false,calendarEnabled:false};
const chat = {type:'supergroup',id:-1001234567,is_forum:true};
const from = {id:456,is_bot:false};
const message = {message_id:12,chat,from,text:'ужин?',date:1000};
const turn = (override={}) => ({account:'fixture',update:{update_id:41,message:{...message,...override}}});

test('pause survives outage and restart: require affirmative current access at ingress', () => {
  const expected = {account:'fixture',forum:'-1001234567',topic:'general',actor:'456',message:'12',update:'41',epoch:7};
  expect(admit(turn(),access)).toEqual(expected);
  expect(admit(turn({message_thread_id:1}),access)).toEqual(expected);
  expect(admit(turn({message_thread_id:34,is_topic_message:true,from:{...from,id:123}}),access))
    .toEqual({...expected,actor:'123',topic:'34'});
  for (const change of [{verified:false},{membershipPaused:true},{ownerPaused:true},{account:'other'},
      {forum:'-100999'},{epoch:-1},{pair:['456','456']},{ownerPaused:undefined}]) {
    expect(admit(turn(),{...access,...change} as Access)).toBeNull();
  }
});

test('unknown topic, anonymous author, forward, edit and foreign metadata cannot grant a turn', () => {
  for (const change of [{from:{...from,id:999}}, {from:{...from,is_bot:true}}, {from:{id:123}},
    {sender_chat:chat},{forward_origin:{type:'user'}},{forward_from:from},{via_bot:from},{from:null},
    {chat:{...chat,is_forum:false}},{chat:{...chat,type:'group'}},{is_topic_message:true},
    {message_thread_id:0},{message_thread_id:'34'},{message_thread_id:34,is_topic_message:false},
    {message_id:-1},{message_id:2**53},{migrate_to_chat_id:-100000},{new_chat_members:[from]}]) {
    expect(admit(turn(change),access)).toBeNull();
  }
  expect(admit({...turn(),account:'foreign'},access)).toBeNull();
  expect(admit({...turn(),update:{update_id:42,edited_message:message}},access)).toBeNull();
  expect(admit({...turn(),update:{...turn().update,callback_query:{}}},access)).toBeNull();
  expect(admit(turn({reply_to_message:{from:{id:999}}}),access)?.actor).toBe('456');
});

test('membership changes are fences, never turns or affirmative roster evidence', () => {
  for (const event of [{chat_member:{chat,date:1000}},{my_chat_member:{chat,date:1000}}, {message:{...message,left_chat_member:from}},
    {message:{...message,new_chat_members:[from]}},{message:{...message,migrate_to_chat_id:-122}}]) {
    const update = {account:'fixture', update:{update_id:42,...event}};
    expect(membershipChange(update,access)).toEqual({kind:'change',update:'42',date:1000});
    expect(admit(update,access)).toBeNull();
    expect(membershipChange({...update,account:'foreign'},access)).toBeNull();
  }
  expect(membershipChange(turn(),access)).toBeNull();
});
