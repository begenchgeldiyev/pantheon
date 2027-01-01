import {expect,test} from 'bun:test';
import {Bridge,type Settings} from './bridge.ts';
import type {Command,TrustedTurn} from './contracts.ts';

async function fixture(offerWalk=true){
  const settings:Settings={account:'test',forum:'-100111',pair:['11','22'],bot:'33',topics:{},terms:{tea:'чай'},watchRules:[]};
  const access={...settings,epoch:1,verified:true,membershipPaused:false,ownerPaused:false,calendarEnabled:true};
  const start=Date.parse('2035-02-15T18:00:00+07:00')/1000,end=start+3600;
  const walk={title:'Прогулка',kind:'other',start,end,zone:'Asia/Tomsk',reminder:{offset:3600}};
  const cinema={title:'Кино',kind:'cinema',start,end,zone:walk.zone};
  const shifted={...walk,start:start+1800,end:end+1800};
  const writes:Command[]=[],queries:string[]=[];
  const bridge=new Bridge(async({action,command,ref})=>{
    if(action==='setup'||action==='grant')return access;
    if(action==='resolve')return {...access,topic:'general',open:true,current:true};
    if(action==='admit'||action==='submit'||action==='settle')return true;
    if(action==='claim')return 'claimed';
    if(action==='event')return {...(ref==='cinema'?cinema:walk),topic:'general',revision:1};
    if(action!=='invoke')throw Error(String(action));
    const cmd=command as Command;
    if(cmd.op==='reminder.list')return {status:'ok',data:{items:[]}};
    writes.push(cmd);
    if(cmd.op==='calendar.create'&&writes.length===1)return {status:'clarify',data:{start,end:end+86400,busy:[[start,start+1800]]}};
    return {status:'ok',data:{ref:cmd.args.ref??'walk',revision:1}};
  },undefined,{'альфа тревел':['alfa_travel','Альфа-Тревел'],'казани':['city_kzn','Казань'],'сочи':['city_aer','Сочи']});
  await bridge.setup(settings);
  let id=10;
  const io=bridge.delivery(async()=>({sent:++id}));
  async function admit(text:string,actor=11,extra={}){
    const turn=await bridge.admit('test',{update_id:++id,message:{message_id:id,date:Math.floor(Date.now()/1000),
      text,from:{id:actor,is_bot:false},chat:{id:-100111,type:'supergroup',is_forum:true},...extra}});
    if(!turn)throw Error('Expected admitted turn');
    return turn;
  }
  const search=(turn:TrustedTurn)=>bridge.search(turn,{kind:'general',subjects:['tea']},
    async query=>{queries.push(query);return null},new AbortController().signal);
  const confirm=(turn:TrustedTurn)=>bridge.plan(turn,'calendar.create',shifted,io);

  await admit('Найди билеты из Казани через Альфа-Тревел на 18 мая 2027, двое взрослых, эконом, без багажа');
  const code=bridge.flight(await admit('В Сочи'))?.clarify?.match(/Подтверждаю поиск [a-f0-9]{8}/u)?.[0];
  if(!code)throw Error('Missing flight code');
  expect((await confirm(await admit('да'))).status).toBe('denied');
  if(offerWalk){
    const request=await admit('Запланируй прогулку завтра с 18:00 до 19:00 и напомни здесь за час');
    expect((await bridge.plan(request,'calendar.create',walk,io)).status).toBe('clarify');
  }
  return {bridge,admit,search,confirm,io,walk,cinema,shifted,code,writes,queries};
}

test.each(['Точно отменяем','Да, отменяем'])('only the proposed calendar cancellation can use “%s”',async text=>{
  const {bridge,admit,search,io,code,writes,queries}=await fixture(false);
  const args={ref:'walk',revision:1};
  const unsolicited=await admit(text);
  expect((await bridge.plan(unsolicited,'calendar.cancel',args,io)).status).toBe('denied');
  expect(bridge.allowed(unsolicited,'budget.add')).toBe(false);
  await search(unsolicited);

  const request=await admit('Отмени прогулку');
  expect(bridge.flight(request)).toBeUndefined();
  expect((await bridge.plan(request,'calendar.cancel',args,io)).status).toBe('clarify');
  await Bun.sleep(2); // Cancellation evidence must be newer than the question.
  const yes=await admit(text);
  expect((await bridge.plan(yes,'calendar.cancel',{...args,ref:'other'},io)).status).toBe('denied');
  expect(bridge.allowed(yes,'budget.add')).toBe(false);
  await search(yes);
  expect((await bridge.plan(yes,'calendar.cancel',args,io)).status).toBe('ok');
  expect(writes.map(c=>[c.op,c.args.ref])).toEqual([['calendar.cancel','walk']]);
  expect(queries).toEqual([]);
  await search(await admit(code));
  expect(queries).toEqual(['авиабилеты Казань Сочи Альфа-Тревел 2027-05-18 взрослых: 2 эконом без багажа']);
});

test('a calendar cancellation cannot mask a flight cancellation in the same turn',async()=>{
  const {bridge,admit,search,code,queries}=await fixture(false);
  const combined=await admit('Отмени прогулку. Точно отменяем');
  expect(bridge.allowed(combined,'calendar.cancel')).toBe(false);
  expect(bridge.allowed(combined,'budget.add')).toBe(false);
  await search(combined);
  const mixed=await admit('Отмени прогулку и отмени поиск');
  expect(bridge.allowed(mixed,'calendar.cancel')).toBe(false);
  expect(bridge.flight(mixed)?.clarify).toBe('Поиск отменён.');
  await search(await admit(code));
  expect(queries).toEqual([]);
});

test.each([
  'Трое взрослых. Отмени прогулку','Отмени прогулку. Трое взрослых',
  'С багажом. Перенеси кино на час позже','Перенеси кино на час позже. С багажом',
])('mixed flight edit blocks writes and revokes pending and repeated approval: %s',async text=>{
  const {bridge,admit,search,code,writes,queries}=await fixture(false);
  const pending=await admit(code);
  const mixed=await admit(text);
  const expense=await bridge.invoke(mixed,'budget.add',{purpose:'чай',amount:'5000',date:'2026-12-24',
    currency:'RUB',category:'еда',completed:true,payer:'11'});
  await search(mixed);
  expect(bridge.allowed(mixed,'calendar.cancel')).toBe(false);
  expect(bridge.allowed(mixed,'calendar.move')).toBe(false);
  await search(pending);
  await search(await admit(code));
  expect(queries).toEqual([]);
  expect(writes).toEqual([]);
  expect(expense.status).toBe('denied');
});

test.each([11,22])('participant %i can move the cinema event without changing the flight code',async actor=>{
  const {bridge,admit,search,io,cinema,code,writes,queries}=await fixture(false);
  const move=await admit('Перенеси кино на час позже',actor);
  const args={ref:'cinema',revision:1,start:cinema.start+3600,end:cinema.end+3600,zone:cinema.zone};
  expect((await bridge.plan(move,'calendar.move',args,io)).status).toBe('ok');
  expect(writes.map(c=>[c.op,c.args.ref,c.args.start])).toEqual([['calendar.move','cinema',args.start]]);
  await search(await admit(code));
  expect(queries).toEqual(['авиабилеты Казань Сочи Альфа-Тревел 2027-05-18 взрослых: 2 эконом без багажа']);
});

test('calendar assent while a flight is pending can only confirm the offered slot',async()=>{
  const {bridge,admit,search,confirm,io,walk,shifted,code,writes,queries}=await fixture();
  expect((await confirm(await admit('да',22))).status).not.toBe('ok');
  expect((await confirm(await admit('да',11,{entities:[{type:'blockquote',offset:0,length:2}]}))).status).toBe('denied');
  const yes=await admit('да');
  expect((await bridge.plan(yes,'calendar.move',shifted,io)).status).toBe('denied');
  expect((await bridge.plan(yes,'calendar.create',walk,io)).status).toBe('denied');
  expect((await bridge.invoke(yes,'budget.add',{})).status).toBe('denied');
  await search(yes);
  expect((await confirm(yes)).status).toBe('ok');
  expect((await confirm(yes)).status).toBe('ok');
  expect((await bridge.invoke(yes,'reminder.list',{})).status).toBe('ok');
  expect((await bridge.invoke(yes,'reminder.create',{})).status).toBe('denied');
  await search(yes);
  expect(queries).toEqual([]);
  expect(writes.map(c=>[c.op,c.args.start])).toEqual([['calendar.create',walk.start],['calendar.create',shifted.start]]);
  await search(await admit(code));
  expect(queries).toEqual(['авиабилеты Казань Сочи Альфа-Тревел 2027-05-18 взрослых: 2 эконом без багажа']);
});

test('declining a calendar offer with a flight correction keeps the new flight code visible',async()=>{
  const {bridge,admit,search,confirm,code,writes,queries}=await fixture();
  const edit=await admit('Нет, на 19 мая');
  expect((await confirm(edit)).status).toBe('denied');
  const reply=bridge.calendarReply(edit);
  expect(reply).toContain('без изменений');
  const updated=reply?.match(/Подтверждаю поиск [a-f0-9]{8}/u)?.[0];
  if(!updated)throw Error('Missing revised flight code');
  expect((await confirm(await admit('да'))).status).toBe('denied');
  expect(writes).toHaveLength(1);
  await search(await admit(code));
  expect(queries).toEqual([]);
  await search(await admit(updated));
  expect(queries).toEqual(['авиабилеты Казань Сочи Альфа-Тревел 2027-05-19 взрослых: 2 эконом без багажа']);
});
