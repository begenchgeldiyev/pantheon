import {expect,test} from 'bun:test';
import {Bridge} from './bridge.ts';
import type {Command,Data,Result,TrustedTurn} from './contracts.ts';

const start=Date.parse('2035-02-15T18:00:00+07:00')/1000;
const walk={start,end:start+3600,zone:'Asia/Tomsk',title:'Прогулка',kind:'other',reminder:{offset:3600}};
const request='Запланируй прогулку с 18 до 19 и напомни за час';
const shifted=(seconds:number)=>({...walk,start:start+seconds,end:walk.end+seconds});
const conflict=(delay:number):Result=>({status:'clarify',data:{
  start:start+delay,end:walk.end+delay+86400,busy:[[start+delay,start+delay+1800]]}});
const manual={ref:'one',revision:1,topic:'general',text:walk.title,at:start-3600,plan:null};

async function fixture(...outcomes:Result[]){
  const settings={account:'test',forum:'-100111',bot:'33',pair:['11','22'] as [string,string],terms:{},topics:{},watchRules:[]};
  const grant={...settings,epoch:1,verified:true,calendarEnabled:true,ownerPaused:false,membershipPaused:false};
  const questions:string[]=[],writes:Command[]=[],items:Data[]=[];
  let id=10;
  const state:{listAvailable:boolean;effectiveReminder:Data|null}={listAvailable:true,effectiveReminder:walk.reminder};
  const bridge=new Bridge(async({action,command})=>{
    if(action==='setup'||action==='grant')return grant;
    if(action==='resolve')return {...grant,topic:'general',open:true,current:true};
    if(action==='admit'||action==='submit'||action==='settle')return true;
    if(action==='claim')return 'claimed';
    if(action==='event')return {...walk,topic:'general',revision:1,effectiveReminder:state.effectiveReminder};
    if(action!=='invoke')throw Error(String(action));
    const cmd=command as Command;
    if(cmd.op==='context')return {status:'ok',data:{facts:[]}};
    if(cmd.op==='reminder.list')return state.listAvailable?
      {status:'ok',data:{items:structuredClone(items)}}:{status:'failed',data:{}};
    if(cmd.op==='calendar.busy')return {status:'ok',data:{busy:[[start,start+1800]]}};
    if(cmd.op.startsWith('reminder.'))return {status:'ok',data:{ref:'new',revision:1}};
    writes.push(cmd);
    return outcomes.shift()??{status:'ok',data:{ref:'walk',revision:1}};
  });
  await bridge.setup(settings);
  async function admit(text=request,actor=11,date=Math.floor(Date.now()/1000)){
    const turn=await bridge.admit('test',{update_id:++id,message:{message_id:id,from:{id:actor,is_bot:false},text,date,
      chat:{id:-100111,type:'supergroup',is_forum:true}}});
    if(!turn)throw Error('fixture admission failed');
    return turn;
  }
  const io=bridge.delivery(async(_,part)=>{
    if(part.kind==='text')questions.push(part.text);
    return {sent:++id};
  });
  const plan=(turn:TrustedTurn,args:Data=walk)=>bridge.plan(turn,'calendar.create',args,io);
  const proposal=async(turn:TrustedTurn)=>(await bridge.invoke(turn,'context',{})).data.proposal;
  const remind=(turn:TrustedTurn)=>bridge.invoke(turn,'reminder.create',{at:manual.at,text:manual.text});
  return {bridge,admit,io,plan,proposal,remind,questions,writes,items,state};
}

test('calendar conflict: the original instant survives repeated offers but is never model input',async()=>{
  const f=await fixture(conflict(0),conflict(1800));
  const turn=await f.admit();
  expect((await f.remind(turn)).status).toBe('denied');
  await f.plan(turn);
  expect(f.questions[0]).toMatch(/18:30.*19:30/);
  expect(f.questions[0]).toContain('17:30');
  const other=await f.admit('да',22);
  expect((await f.plan(other,shifted(1800))).status).toBe('clarify');
  const yes=await f.admit('да');
  expect(await f.proposal(yes)).toEqual({op:'calendar.create',args:shifted(1800)});
  expect((await f.plan(yes,shifted(1800))).status).toBe('clarify');
  expect(f.questions[1]).toMatch(/19:00.*20:00/);
  const again=await f.admit('да');
  expect(await f.proposal(again)).toEqual({op:'calendar.create',args:shifted(3600)});
  f.items.push({...manual,plan:'walk',at:start});
  const result=await f.plan(again,shifted(3600));
  expect(result.status).toBe('ok');
  expect(await f.plan(again,shifted(3600))).toEqual(result);
  expect(f.writes.map(c=>c.args.originalAt)).toEqual([undefined,start-3600,start-3600]);
  expect(f.bridge.calendarReply(again)).toMatch(/19:00.*Напоминание.*18:00/);
  const spoofed=await f.admit();
  expect((await f.plan(spoofed,{...walk,originalAt:start-7200})).status).toBe('denied');
  expect(f.writes).toHaveLength(3);
});

test('calendar conflict: a manual reminder at the blocked first offer follows only after fresh agreement',async()=>{
  const f=await fixture(conflict(0),conflict(1800));
  f.items.push({...manual,at:start-1800});
  await f.plan(await f.admit());
  expect(f.questions[0]).toMatch(/уже есть.*17:30.*Второе не нужно/);
  expect((await f.plan(await f.admit('да'),shifted(1800))).status).toBe('clarify');
  expect(f.questions[1]).toMatch(/уже есть.*17:30.*перенесу его.*18:00.*19:00.*20:00/);
  expect(f.writes.map(c=>c.args.originalAt)).toEqual([undefined,manual.at]);
  const yes=await f.admit('да');
  expect(await f.proposal(yes)).toEqual({op:'calendar.create',args:shifted(3600)});
  expect((await f.plan(yes,shifted(3600))).status).toBe('ok');
  expect(f.writes[2].args).toEqual({...shifted(3600),originalAt:start-1800});
});

test('calendar conflict: a repeated offer still requires one unchanged manual match across all three times',async()=>{
  for(const change of ['removed','edited','replaced','initial','target']){
    const f=await fixture(conflict(0),conflict(1800));
    f.items.push({...manual,at:start-1800});
    await f.plan(await f.admit());
    await f.plan(await f.admit('да'),shifted(1800));
    expect(f.questions).toHaveLength(2);
    if(change==='removed')f.items.shift();
    if(change==='edited')f.items[0].revision=2;
    if(change==='replaced')f.items[0].ref='two';
    if(change==='initial'||change==='target')f.items.push({...manual,ref:'two',at:change==='initial'?manual.at:start});
    const yes=await f.admit('да');
    expect((await f.plan(yes,shifted(3600))).status).toBe('clarify');
    expect(f.bridge.calendarReply(yes)).toMatch(change==='initial'||change==='target'?/Какое оставить/:/Уточните/);
    expect(f.writes).toHaveLength(2);
  }
});

test('calendar conflict: only a completely checked equal-duration gap is proposed',async()=>{
  for(const data of [{},{start,end:walk.end,busy:[[start,start+1800]]},
      {start,end:walk.end+86400,busy:[[start,start+1800],[start+1200,start+3600]]},
      {start,end:walk.end+86400,busy:[[start,start+86401]]}]){
    const f=await fixture({status:'clarify',data});
    const turn=await f.admit();
    await f.plan(turn);
    expect(f.questions).toHaveLength(0);
    expect(f.bridge.calendarReply(turn)).toMatch(/Событие.*[Нн]апоминание/);
    expect(await f.proposal(await f.admit('да'))).toBeUndefined();
  }
  const f=await fixture({status:'clarify',data:{start,end:walk.end+86400,busy:[[start,start+1200],
    [start+1800,start+86400]]}});
  await f.plan(await f.admit());
  expect(await f.proposal(await f.admit('да'))).toEqual({op:'calendar.create',args:shifted(86400)});
});

test('calendar conflict: a missing question id, stale date or altered arguments cannot authorize a write',async()=>{
  const f=await fixture(conflict(0),conflict(0));
  await f.bridge.plan(await f.admit(),'calendar.create',walk,{...f.io,send:async()=>'sent'});
  expect(await f.proposal(await f.admit('да'))).toBeUndefined();
  await f.plan(await f.admit());
  await f.plan(await f.admit('да',11,Math.floor(Date.now()/1000)-30),shifted(1800));
  await f.plan(await f.admit('да'),{...shifted(1800),title:'Другое'});
  await f.plan(await f.admit('да'),{...shifted(1800),originalAt:start-3600});
  expect(f.writes).toHaveLength(2);
});

test('calendar conflict: stale or ambiguous manual matches require clarification before writing',async()=>{
  for(const change of ['removed','edited','ambiguous']){
    const f=await fixture(conflict(0));
    f.items.push({...manual},{...manual,topic:'99'},{...manual,text:'Другое'},{...manual,plan:'other'});
    await f.plan(await f.admit());
    expect(f.questions[0]).toMatch(/уже есть.*17:00.*17:30/);
    const yes=await f.admit('да');
    if(change==='removed')f.items.shift();
    if(change==='edited')f.items[0].revision=2;
    if(change==='ambiguous')f.items.push({...manual,ref:'two',at:start-1800});
    expect((await f.plan(yes,shifted(1800))).status).toBe('clarify');
    expect(f.bridge.calendarReply(yes)).toMatch(/Уточните|Какое оставить/);
    expect(f.writes).toHaveLength(1);
  }
});

test('calendar conflict: busy alone, refusal, and later standalone reminders have separate outcomes',async()=>{
  const f=await fixture(conflict(0));
  const turn=await f.admit();
  await f.bridge.invoke(turn,'calendar.busy',{start,end:walk.end});
  expect(f.bridge.calendarReply(turn)).toMatch(/18:00.*19:00.*Занято.*18:30.*Событие.*Напоминание/);
  await f.plan(turn);
  expect(f.bridge.calendarReply(turn)).toBe('');
  const no=await f.admit('Нет, не надо');
  expect((await f.remind(no)).status).toBe('denied');
  expect(f.bridge.calendarReply(no)).toMatch(/Событие.*Напоминание/);
  expect((await f.remind(await f.admit('Поставь напоминание о прогулке'))).status).toBe('ok');
});

test('calendar conflict: a reminder first cannot escape the calendar decision or a refusal',async()=>{
  const f=await fixture(conflict(0));
  const turn=await f.admit('Поставь напоминание за час и запланируй прогулку завтра с 18:00 до 19:00');
  expect((await f.remind(turn)).status).toBe('denied');
  expect((await f.plan(turn)).status).toBe('clarify');
  expect(f.questions[0]).toMatch(/17:30.*18:30/);
  const no=await f.admit('Нет, не надо');
  expect((await f.remind(no)).status).toBe('denied');
  expect(f.bridge.calendarReply(no)).toMatch(/Событие.*Напоминание не меняла/);
  const stale=await f.admit('да');
  expect(await f.proposal(stale)).toBeUndefined();
  expect((await f.plan(stale,shifted(1800))).status).toBe('clarify');
  expect(f.writes).toHaveLength(1);
});

test('calendar conflict: a second sentence naming the reminder belongs to the proposed event',async()=>{
  const f=await fixture(conflict(0));
  const turn=await f.admit('Запланируй прогулку завтра с 18:00 до 19:00. Напоминание за час.');
  expect((await f.remind(turn)).status).toBe('denied');
  await f.bridge.invoke(turn,'calendar.busy',{start,end:walk.end});
  expect(f.bridge.calendarReply(turn)).toMatch(/18:00.*19:00.*Занято.*18:30.*Событие.*Напоминание/);
  expect(f.writes).toHaveLength(0);
  expect((await f.plan(turn)).status).toBe('clarify');
  expect(f.questions[0]).toMatch(/17:30.*18:30.*19:30/);
  expect(f.bridge.calendarReply(turn)).toBe('');
  expect(f.writes.map(c=>c.args)).toEqual([walk]);
  const yes=await f.admit('да');
  expect(await f.proposal(yes)).toEqual({op:'calendar.create',args:shifted(1800)});
  expect((await f.plan(yes,shifted(1800))).status).toBe('ok');
  expect(f.writes[1].args).toEqual({...shifted(1800),originalAt:manual.at});
});

test('calendar conflict: guard checks every calendar instruction regardless of order and punctuation',async()=>{
  const f=await fixture();
  for(const text of [
    'Напомни за час, добавь в календарь прогулку в 18:00',
    'Создай нам напоминание за час. Запиши прогулку на завтра',
    'Поставь напоминание за час; внеси прогулку в календарь',
    'Напомни за час — поставь прогулку на 18:00',
    'Напомни за час, а затем создай встречу в 18:00',
    'Поставь напоминание за час и ещё запланируй, пожалуйста, прогулку',
    'Напомни за час: перенеси встречу на 18:00',
    'Поставь на 17:00 напоминание;запланируй прогулку в 18:00',
    'Напомни за час\nПеренеси прогулку на завтра',
    'Поставь напоминание за час! Перенеси прогулку на завтра',
    'Напомни про прогулку и передвинь её на 18:00',
    'Сдвинь прогулку на час и поставь на 17:00 напоминание',
    'Перенеси прогулку с напоминанием на завтра',
    'Запланируй прогулку и напоминание за час',
    'Запланируй прогулку завтра с 18:00 до 19:00! Напоминание за час.',
    'Перенеси прогулку на 18:00; напоминание в 17:00',
    'Запиши прогулку на 15.02.2035 в 18:00… Напоминание за час.',
    'Добавь прогулку завтра в 18:00\nНапоминание за час',
  ]){
    const turn=await f.admit(text);
    for(const op of ['reminder.create','reminder.change','reminder.cancel','reminder.rules'] as const)
      expect((await f.bridge.invoke(turn,op,{})).status,text).toBe('denied');
    await f.bridge.invoke(turn,'calendar.busy',{start,end:walk.end});
    expect(f.bridge.calendarReply(turn),text).toMatch(/Занято.*Событие.*Напоминание/);
  }
});

test('calendar conflict: punctuation within a reminder instruction cannot authorize a calendar write',async()=>{
  const f=await fixture();
  for(const text of [
    'Поставь на 15.02.2035 в 17:00 напоминание о прогулке.',
    'Поставь на 15 февраля 2035 г. в 17:00 напоминание о прогулке.',
    'Поставь на завтра в 17 ч. напоминание о прогулке.',
    'Поставь, пожалуйста, на завтра, 15 февраля, напоминание о прогулке!',
    'Поставь на завтра в 17:00 — напоминание о прогулке.',
    'Запиши расход на чай. Напоминание купить молоко в 17:00.',
    'Напоминание о прогулке в 17:00. За час до начала.',
  ]){
    const turn=await f.admit(text);
    await f.bridge.invoke(turn,'calendar.busy',{start,end:walk.end});
    expect(f.bridge.calendarReply(turn),text).toBeUndefined();
    expect((await f.remind(turn)).status,text).toBe('ok');
    expect((await f.plan(turn)).status,text).toBe('denied');
  }
  expect(f.writes).toHaveLength(0);
});

test('calendar conflict: standalone reminder instructions keep their own reply and invalidate pending offers',async()=>{
  for(const before of ['none','offer','refusal']){
    const f=await fixture(conflict(0));
    if(before!=='none')await f.plan(await f.admit());
    if(before==='refusal')await f.admit('Нет, не надо');
    for(const [op,text] of [
      ['reminder.create','Поставь на завтра в 17:00 напоминание о прогулке'],
      ['reminder.change','Перенеси на 17:30 напоминание о прогулке'],
      ['reminder.cancel','Отмени на завтра все напоминания о прогулке'],
      ['reminder.rules','Гестия, пожалуйста, поставь для прогулки напоминания за час и за полчаса'],
      ['reminder.create','Поставь нам на завтра, 15 февраля, напоминание о встрече'],
      ['reminder.create','Запиши расход на чай и напомни купить молоко'],
      ['reminder.create','Давай напомни завтра о встрече'],
    ] as const){
      const turn=await f.admit(text);
      expect(await f.proposal(turn)).toBeUndefined();
      await f.bridge.invoke(turn,'calendar.busy',{start,end:walk.end});
      expect(f.bridge.calendarReply(turn),text).toBeUndefined();
      expect((await f.bridge.invoke(turn,op,{})).status,text).toBe('ok');
    }
    const stale=await f.admit('да');
    expect(await f.proposal(stale)).toBeUndefined();
    expect((await f.plan(stale,shifted(1800))).status).toBe('clarify');
  }
});

test('calendar conflict: replay in either order leaves the standalone reminder and its reply alone',async()=>{
  for(const text of ['Поставь на завтра в 17:00 напоминание о прогулке','Напомни завтра в 17:00 про прогулку']){
    for(const first of [true,false]){
      const f=await fixture(conflict(0));
      await f.plan(await f.admit());
      const turn=await f.admit(text);
      expect(await f.proposal(turn)).toBeUndefined();
      const replay=()=>f.plan(turn,shifted(1800));
      if(first)expect((await replay()).status).toBe('denied');
      expect((await f.remind(turn)).status).toBe('ok');
      if(!first)expect((await replay()).status).toBe('denied');
      expect(f.bridge.calendarReply(turn)).toBeUndefined();
      expect(f.writes).toHaveLength(1);
    }
  }
});

test('calendar conflict: cancellation wording withdraws create and move offers even on a later yes',async()=>{
  for(const op of ['calendar.create','calendar.move'] as const){
    const f=await fixture(conflict(0));
    const args=op==='calendar.create'?walk:{ref:'walk',revision:1,start,end:walk.end,zone:walk.zone};
    const offer={...args,start:start+1800,end:walk.end+1800};
    const turn=await f.admit(op==='calendar.create'?request:'Перенеси прогулку на 18:00');
    await f.bridge.plan(turn,op,args,f.io);
    expect(f.questions[0]).toContain('18:30');
    const withdraw=await f.admit(op==='calendar.create'?'Да, отменяем':'Точно отменяем!');
    expect(await f.proposal(withdraw)).toBeUndefined();
    expect(f.bridge.calendarReply(withdraw)).toMatch(/Событие.*без изменений.*Напоминание не меняла/);
    expect((await f.remind(withdraw)).status).toBe('denied');
    await f.bridge.plan(withdraw,op,offer,f.io);
    const yes=await f.admit('да');
    expect(await f.proposal(yes)).toBeUndefined();
    await f.bridge.plan(yes,op,offer,f.io);
    expect(f.writes).toHaveLength(1);
  }
});

test('calendar conflict: cancellation wording confirms an actual cancellation',async()=>{
  const f=await fixture(),args={ref:'walk',revision:1};
  await f.bridge.plan(await f.admit('Отмени прогулку'),'calendar.cancel',args,f.io);
  await Bun.sleep(2); // Cancellation evidence must be newer than the question.
  const yes=await f.admit('Да, отменяем');
  expect((await f.bridge.plan(yes,'calendar.cancel',args,f.io)).status).toBe('ok');
  expect(f.writes.map(c=>c.op)).toEqual(['calendar.cancel']);
});

test('calendar conflict: reactions leave room for scheduling before any calendar tool runs',async()=>{
  const f=await fixture();
  for(const text of ['Запланируй кино завтра в 18:00','Перенеси прогулку на завтра','Отмени прогулку']){
    const turn=await f.admit(text);
    expect(f.bridge.calendarReply(turn)).toBeUndefined();
    expect(f.bridge.blocksReaction(turn)).toBe(true);
  }
  for(const text of ['Спасибо','да','Нет','Напомни про прогулку','Запиши расход на чай'])
    expect(f.bridge.blocksReaction(await f.admit(text))).toBe(false);
  await f.plan(await f.admit('Билеты в кино'));
  expect(f.bridge.blocksReaction(await f.admit('да'))).toBe(true);
});

test('calendar conflict: a flight reminder must precede departure before booking confirmation',async()=>{
  for(const reminder of [{offset:0},{at:start},{at:start+300}]){
    const f=await fixture();
    const turn=await f.admit('Запланируй рейс на 18:00 и напомни о нём');
    expect((await f.plan(turn,{...walk,title:'Рейс',kind:'flight',reminder})).status).toBe('clarify');
    expect(f.questions).toHaveLength(0);
    expect(f.bridge.calendarReply(turn)).toMatch(/Событие.*без изменений.*Напоминание не меняла.*до вылета/);
    expect(await f.proposal(await f.admit('да'))).toBeUndefined();
    expect(f.writes).toHaveLength(0);
  }
});

test('calendar conflict: simple create defaults follow the offer without changing public arguments',async()=>{
  for(const [kind,offset,original,next] of [
    ['cinema',3600,'17:00','17:30'],['restaurant',7200,'16:00','16:30'],['task',0,'18:00','18:30'],
  ] as const){
    const f=await fixture(conflict(0));
    const args={kind,title:walk.title,start,end:walk.end,zone:walk.zone};
    const moved={...args,start:start+1800,end:walk.end+1800};
    f.items.push({...manual,at:start-offset});
    await f.plan(await f.admit('Запланируй прогулку в 18:00'),args);
    expect(f.questions[0]).toContain('Напоминание уже есть');
    expect(f.questions[0]).toContain(original);
    expect(f.questions[0]).toContain('перенесу его');
    expect(f.questions[0]).toContain(next);
    const yes=await f.admit('да');
    expect(await f.proposal(yes)).toEqual({op:'calendar.create',args:moved});
    expect((await f.plan(yes,moved)).status).toBe('ok');
    expect(f.writes.map(c=>c.args)).toEqual([args,{...moved,originalAt:start-offset}]);
  }
});

test('calendar conflict: a default reminder match must still be current and an explicit rule overrides it',async()=>{
  const f=await fixture(conflict(0),conflict(0));
  const args={kind:'cinema',title:walk.title,start,end:walk.end,zone:walk.zone};
  const moved={...args,start:start+1800,end:walk.end+1800};
  f.items.push({...manual});
  await f.plan(await f.admit(),args);
  f.items[0].revision=2;
  expect((await f.plan(await f.admit('да'),moved)).status).toBe('clarify');
  expect(f.writes).toHaveLength(1);
  const reminder={at:start-7200};
  await f.plan(await f.admit(),{...args,reminder});
  expect(f.questions[1]).toMatch(/поставлю его.*16:00/);
  expect((await f.plan(await f.admit('да'),{...moved,reminder})).status).toBe('ok');
  expect(f.writes[2].args).toEqual({...moved,reminder});
});

test('calendar conflict: standalone reminder writes are blocked before and after calendar calls',async()=>{
  const f=await fixture(conflict(0));
  const args={ref:'walk',revision:1,start,end:walk.end,zone:walk.zone};
  async function guarded(turn:TrustedTurn){
    for(const op of ['reminder.create','reminder.change','reminder.cancel','reminder.rules'] as const)
      expect((await f.bridge.invoke(turn,op,{})).status).toBe('denied');
    expect((await f.bridge.invoke(turn,'reminder.list',{})).status).toBe('ok');
  }
  const move=await f.admit('Перенеси прогулку на 18:00');
  await guarded(move);
  await f.bridge.plan(move,'calendar.move',args,f.io);
  await guarded(move);
  const yes=await f.admit('да');
  await guarded(yes);
  await f.bridge.plan(yes,'calendar.move',{...args,start:start+1800,end:walk.end+1800},f.io);
  await guarded(yes);
  expect(f.writes.map(c=>c.args.originalAt)).toEqual([undefined,start-3600]);
  for(const cmd of f.writes){
    expect(cmd.args).not.toHaveProperty('reminder');
    expect(cmd.args).not.toHaveProperty('effectiveReminder');
  }
});

test('calendar conflict: confirmation rechecks the trusted move rule, including later overrides',async()=>{
  const args={ref:'walk',revision:1,start,end:walk.end,zone:walk.zone};
  const moved={...args,start:start+1800,end:walk.end+1800};
  for(const rule of [{offset:1800},{at:start-1800},null]){
    const f=await fixture(conflict(0));
    f.state.effectiveReminder=rule;
    const move=await f.admit('Перенеси прогулку на 18:00');
    await f.bridge.plan(move,'calendar.move',args,f.io);
    if(rule)expect(f.questions[0]).toMatch('offset' in rule?/поставлю его.*18:00/:/поставлю его.*17:30/);
    else expect(f.questions[0]).toContain('сохраню их настройки');
    const yes=await f.admit('да');
    expect(await f.proposal(yes)).toEqual({op:'calendar.move',args:moved});
    f.state.effectiveReminder=walk.reminder;
    expect((await f.bridge.plan(yes,'calendar.move',moved,f.io)).status).toBe('clarify');
    expect(f.bridge.calendarReply(yes)).toMatch(/Напоминание не меняла.*Уточните/);
    expect(f.writes).toHaveLength(1);
  }
  const f=await fixture();
  const spoof=await f.admit('Перенеси прогулку на 18:00');
  expect((await f.bridge.plan(spoof,'calendar.move',{...args,effectiveReminder:walk.reminder},f.io)).status).toBe('denied');
  expect(f.writes).toHaveLength(0);
});

test('calendar conflict: move preserves ref, revision and fixed instant',async()=>{
  const f=await fixture(conflict(0));
  const args={ref:'walk',revision:1,start,end:walk.end,zone:walk.zone,reminder:{at:start-3600}};
  await f.bridge.plan(await f.admit('Перенеси прогулку и напомни в 17:00'),'calendar.move',args,f.io);
  const yes=await f.admit('да');
  const moved={...args,start:start+1800,end:walk.end+1800};
  expect(await f.proposal(yes)).toEqual({op:'calendar.move',args:moved});
  await f.bridge.plan(yes,'calendar.move',moved,f.io);
  expect(f.writes[1].args.originalAt).toBeUndefined();
  expect(f.writes[1].revision).toBe(1);
});

test('calendar conflict: unknown write and elapsed reminder do not claim a scheduled reminder',async()=>{
  const f=await fixture({status:'unknown',data:{}});
  const turn=await f.admit();
  await f.plan(turn);
  expect(f.bridge.calendarReply(turn)).toMatch(/Не удалось подтвердить.*напоминания.*неизвестен/);
  const next=await f.admit();
  await f.plan(next,{...walk,reminder:{at:1}});
  expect(f.bridge.calendarReply(next)).toMatch(/добавлено.*Напоминание не поставлено.*прошло/);
});

test('calendar conflict: changed time needs both participants to agree again on a joint proposal',async()=>{
  const f=await fixture(conflict(0));
  expect((await f.plan(await f.admit('Давай погуляем в шесть'))).status).toBe('clarify');
  expect(f.writes).toHaveLength(0);
  await f.plan(await f.admit('да',22));
  expect(f.questions).toHaveLength(2);
  const revised=shifted(1800);
  for(let i=0;i<2;i++)expect((await f.plan(await f.admit('да',22),revised)).status).toBe('clarify');
  expect(f.writes).toHaveLength(1);
  expect((await f.plan(await f.admit('да',11),revised)).status).toBe('ok');
  expect(f.writes).toHaveLength(2);
});

test('calendar conflict: failed reminder reads preserve a known event outcome and block unsafe changes',async()=>{
  const f=await fixture();
  f.state.listAvailable=false;
  const combined=await f.admit();
  expect((await f.plan(combined)).status).toBe('clarify');
  expect(f.writes).toHaveLength(0);
  const other=await f.admit('Добавь прогулку в 18:00');
  const {reminder,...event}=walk;
  expect((await f.plan(other,event)).status).toBe('ok');
  expect(f.bridge.calendarReply(other)).toMatch(/добавлено.*Не удалось проверить напоминание/);
});
