"""Offline managed series through real Telegram admission and the local receipt CLI."""
import os
import sqlite3
import subprocess
import unittest

if __package__:
    from . import calendar_receipt_runtime_test as runtime
else:
    import calendar_receipt_runtime_test as runtime


class CalendarReceiptTest(unittest.TestCase):
    def setUp(self):
        runtime.CalendarReceiptRuntimeTest.setUp(self)

    def exercise(self, scenario):
        (self.home / 'series.mjs').write_text(FIXTURE + scenario)
        result = subprocess.run(
            [self.engine, 'series.mjs'], cwd=self.home, text=True, capture_output=True, timeout=60,
            env=dict(HOME=str(self.home), TMPDIR=str(self.home), PATH=os.defpath,
                     PYTHONDONTWRITEBYTECODE='1', PANTHEON_PROFILE_FILE=str(self.home / 'profile')))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_only_admitted_instructions_can_request_a_schedule_or_cancel_one_weekday(self):
        self.exercise(ADMISSION)
        self.assertFalse((self.home / 'calendar').exists())

    def test_named_weekday_cancellation_can_ask_once_about_a_standalone_event(self):
        self.exercise(STANDALONE)

    def test_question_and_readbacks(self):
        self.exercise(WORKFLOW)
        db = sqlite3.connect(self.home / 'calendar/calendar.sqlite')
        self.addCleanup(db.close)
        self.assertEqual(db.execute(
            "SELECT owner,calendar,request,item,status FROM operations ORDER BY request,item"
        ).fetchall(), [
            ('123', 'primary', '101', 'mon', 'verified'),
            ('123', 'primary', '101', 'rest', 'verified'),
            ('123', 'primary', '105', 'skip', 'verified'),
            ('123', 'personal', '106', 'single', 'confirm'),
        ])

    def test_lost_question_and_changed_conflicts_never_grant_a_write(self):
        self.exercise(UNCERTAIN)

    def test_schedule_conflicts_require_fresh_same_calendar_evidence_for_all_rules(self):
        self.exercise(CONFLICTS)

    def test_oversized_schedule_question_is_visibly_unsent_and_never_retried(self):
        self.exercise(OVERSIZED)

    def test_long_schedule_refuses_before_helper_output_overflows_on_first_call_and_replay(self):
        self.exercise(LONG_SCHEDULE)
        db = sqlite3.connect(self.home / 'calendar/calendar.sqlite')
        self.addCleanup(db.close)
        self.assertEqual(db.execute('SELECT count(*) FROM questions').fetchone()[0], 0)
        self.assertEqual(db.execute('SELECT calendar,request,item FROM operations').fetchall(),
                         [('primary', '10', 'mon')])


FIXTURE = r"""
import assert from 'node:assert/strict';
import {homedir} from 'node:os';
import {calendarReceiptTool,photoReceiptTool,photoCaptionStart,registerCalendarQuestion,intentionalSilence} from './native-images.mjs';
import {telegramReply,delegateReply,invalidateCalendarInstruction} from './pantheon-image-reply.mjs';

assert.equal(homedir(),process.cwd());
const body='До конца марта по понедельникам созвон с 11 до 11:30, со вторника по пятницу с 11:15 до 11:30. Праздники пропусти, ориентируйся на российский производственный календарь';
const cancel='Отмени только ближайший вторник';
const cfg={commands:{ownerAllowFrom:['telegram:123']},channels:{telegram:{}},agents:{entries:{zeus:{},main:{}}},
  bindings:[{agentId:'zeus',match:{channel:'telegram',accountId:'*'}}]};
const origin={kind:'inter_session',sourceSessionKey:'agent:zeus:main',sourceChannel:'telegram',sourceTool:'sessions_send'};
const chat={id:123,type:'private'}, owner={id:123,is_bot:false}, bot={id:456,is_bot:true};
const questions=[];
function ingress(id,text,{accountId='default',reply,extra,forwarded=text,canMessage=true,lost=false,questionId=id+1}={}) {
  const message={message_id:id,text,chat,from:owner,reply_to_message:reply,...extra};
  const api={async sendMessage(target,question,options){
    assert.equal(target,chat.id);
    assert.deepEqual(options.reply_parameters,{message_id:id,allow_sending_without_reply:false});
    const result={message_id:questionId,text:question,chat,from:bot,reply_to_message:message};
    questions.push(result);
    if(lost)throw Error('uncertain submission');
    return result;
  }};
  const route={agentId:'zeus',sessionKey:origin.sourceSessionKey,accountId};
  const source=telegramReply(message,route,()=>cfg,api,{},cfg,true,bot.id,undefined,registerCalendarQuestion);
  const sessionKey='agent:main:main';
  const turn={sessionKey,inputProvenance:{...origin,imageReplyId:delegateReply(source,sessionKey,forwarded)}};
  return {tool:calendarReceiptTool('main',turn,()=>canMessage),turn,message};
}
const text=(...args)=>ingress(...args).tool;
const photo=photoReceiptTool('main',{...origin,sourcePromptPrefix:photoCaptionStart,telegramInstructionId:'101'},cfg);
const calendar='primary';
const rules=[{item:'mon',days:['MO'],start:'11:00',end:'11:30'},
  {item:'rest',days:['TU','WE','TH','FR'],start:'11:15',end:'11:30'}];
const schedule={action:'schedule',calendar,summary:'Созвон',timeZone:'Asia/Tomsk',startDate:'2026-12-28',
  through:'2027-03-31',rules,conflicts:[],years:{
    2026:{source:'fixture-2026',verified:true,daysOff:['2026-12-31'],workingDays:[]},
    2027:{source:'fixture-2027',verified:true,daysOff:['2027-01-05'],workingDays:['2027-01-02']}}};
const occurrence={action:'prepare_occurrence',operation:'delete',scope:'occurrence',calendar,item:'skip',
  seriesRef:'parent',asOf:'2026-12-30T12:00:00+07:00',weekday:'TU',event:{}};
const reference=({item,receiptRef})=>({calendar,item,receiptRef});
const confirm=rule=>({action:'confirm_rule',...reference(rule),conflicts:[]});
const reject=(tool,args)=>assert.rejects(tool.execute('fixture',args),/Invalid calendar arguments|Unsupported calendar action/);
async function call(tool,args) {
  const {details,content}=await tool.execute('fixture',args);
  assert.deepEqual(JSON.parse(content[0].text),details);
  return details;
}
function silent(details,args=schedule,native=true){
  const final={role:'assistant',stopReason:'stop',content:[{type:'text',text:'NO_REPLY'}]};
  const call={type:'toolCall',id:'1',name:'calendar_receipt',arguments:args};
  const result={role:'toolResult',toolCallId:call.id,toolName:call.name,isError:false,
    content:[{type:'text',text:JSON.stringify(details)}],details:native?details:undefined};
  return intentionalSilence({terminal:{kind:'ok'},currentAttemptAssistant:final,
    itemLifecycle:{startedCount:1,completedCount:1},toolMetas:[result],
    messagesSnapshot:[{role:'user'},{role:'assistant',stopReason:'toolUse',content:[call]},result,final]});
}
"""


ADMISSION = r"""
const first=text(101,body), next=text(105,cancel);
assert.deepEqual(first.parameters.required,['action','calendar']);
assert.deepEqual(photo.parameters.properties.action.enum,['prepare','status','resolve']);
assert.deepEqual(photo.parameters.required,['action','calendar','item']);
const ref={calendar,item:'rest',receiptRef:'ref'};
const status={action:'status',...ref}, resolve={action:'resolve',...ref};
const ordinary={action:'prepare',operation:'create',calendar,item:'other',summary:'Other'};
for(const args of [schedule,confirm(ref),occurrence,status,{...resolve,events:[{}]}])await reject(photo,args);
for(const field of ['receiptRef','seriesRef','asOf','weekday','events','rules','years','timeZone','startDate','through']){
  assert.ok(field in first.parameters.properties);
  assert.ok(!(field in photo.parameters.properties));
  await reject(text(2,'Добавь встречу завтра'),{...ordinary,[field]:'extra'});
}
for(const args of [ordinary,{action:'remember',calendar,item:'other',ambiguous:true}]) {
  await reject(first,args);
  await reject(next,args);
}
for(const extra of [{forward_origin:{}},{forward_date:2},{entities:[{type:'blockquote'}]},{edit_date:5}]){
  for(const words of [body,cancel])assert.equal(text(5,words,{extra}),undefined);
}
assert.equal(text(5,'Нет',{forwarded:body}),undefined);
for(const words of ['Нет','Да','Добавь встречу завтра','Отмени встречу завтра','Пропусти','Ответ: '+body,
  '«'+body+'»',body+'. Нет',body+', я против',body+'\nДа',body+'?','Не '+cancel,cancel+' и среду',
  cancel+', отбой','Отмени все вторники','Отмени ближайший вторник?','Перенеси ближайший вторник']){
  const tool=text(10,words);
  await reject(tool,schedule);
  await reject(tool,occurrence);
}
for(const words of [body,'Гермес, '+body+'!', 'Запланируй созвоны по понедельникам с 11 до 11:30 до 31 марта. Пропускай праздники по производственному календарю РФ.',
  'Поставь встречу по понедельникам и средам с 11 до 12 до конца мая.',
  'До конца марта встреча по вторникам 11:15–11:30']){
  await assert.rejects(text(1,words,{canMessage:false}).execute('fixture',schedule),/question unavailable/);
}
const blocked=text(6,body,{canMessage:false});
for(const [years,missing] of [
  [{},[2026,2027]],
  [{2026:schedule.years[2026]},[2027]],
  [{...schedule.years,2026:{...schedule.years[2026],verified:false}},[2026]],
]){
  assert.deepEqual(await call(blocked,{...schedule,years}),{request:'6',ask:'source',years:missing});
}
await assert.rejects(blocked.execute('fixture',schedule),/question unavailable/);
const reply={message_id:1,chat,from:owner,text:'Привет'};
await reject(text(10,cancel,{reply}),occurrence);
await reject(text(10,body,{reply}),schedule);
await reject(text(10,'Да',{reply}),status);
for(const args of [{...schedule,item:'extra'},{...schedule,rules:[{}]},{...schedule,telegram:{}},
  {...schedule,owner:'456'},{...schedule,request:'5'}, {...schedule,action:'bind_schedule'},
  {...resolve,event:{}},{...resolve,events:[{}],rejected:true},{...resolve,events:[{},{}]},
  {...resolve,error:'timeout',rejected:true},{...resolve,receiptRef:''},confirm(ref),occurrence])await reject(first,args);
for(const args of [{...occurrence,weekday:'WE'},{...occurrence,operation:'update'},
  {...occurrence,scope:'series'},{...occurrence,seriesRef:''},schedule])await reject(next,args);
await reject(text(10,'Отмени ближайшую среду'),occurrence);
const stale=ingress(5,body);
invalidateCalendarInstruction(stale.turn);
await assert.rejects(stale.tool.execute('fixture',schedule),/instruction expired/);
assert.equal(questions.length,0);
"""

STANDALONE = r"""
const words='Отмени встречу в ближайший вторник';
const tool=text(10,words);
const event={id:'single',summary:'Встреча',start:'2027-01-12T10:00:00+07:00',end:'2027-01-12T11:00:00+07:00'};
const direct={action:'prepare',operation:'delete',calendar,item:'single',event};
const ask={...direct,ask:true,conflicts:[]};
assert.ok(!('weekdayCancellation' in tool.parameters.properties));
await reject(text(10,cancel),ask);
await reject(text(10,'Удали ближайший вторник'),ask);
await reject(text(10,'Отмени встречу завтра'),{...ask,weekdayCancellation:true});
for(const args of [direct,{...direct,ask:false},{...direct,ask:true},{...ask,operation:'create'},{...ask,operation:'update'},
  {...ask,weekdayCancellation:false},{...ask,event:{...event,recurrence:[]}},
  {...ask,event:{...event,recurringEventId:'parent'}},{...ask,event:{...event,originalStartTime:event.start}},
  {action:'remember',calendar,item:'rule',ambiguous:true},schedule]){
  await reject(tool,args);
}
assert.deepEqual(await call(tool,ask),{request:'10',status:'confirm',questionStatus:'accepted'});
const [reply]=questions;
assert.match(reply.text,/Удалить «Встреча» 12\.01\.2027 10:00–11:00/);
await call(text(10,words),ask);
for(const other of [calendar,'personal']){
  await call(text(10,words),{...ask,calendar:other,item:'other',event:{...event,id:'other'}});
}
assert.equal(questions.length,1);
const answer=text(12,'Да',{reply});
const confirmDelete={action:'confirm',calendar,event,conflicts:[]};
assert.deepEqual((await call(answer,confirmDelete)).fields,{eventId:event.id});
assert.equal((await call(answer,confirmDelete)).status,'unknown');
"""


WORKFLOW = r"""
// The provider acknowledges only an ID. Verification uses a separate read.
const events=new Map();
function create({status,fields},id){
  assert.equal(status,'ready');
  assert.ok(!events.has(id));
  events.set(id,structuredClone({id,...fields}));
  return id;
}
const read=id=>structuredClone(events.get(id));
const first=text(101,body);
const {years,conflicts,...missing}=schedule;
assert.deepEqual(await call(text(101,body,{canMessage:false}),missing),{request:'101',ask:'source',years:[2026,2027]});
assert.deepEqual(await call(first,{...missing,years:{2026:years[2026]}}),{request:'101',ask:'source',years:[2027]});
assert.equal((await call(first,{...missing,years})).ask,'confirmation');
assert.equal(questions.length,0);
const proposal=await call(first,schedule);
assert.equal(proposal.questionStatus,'accepted');
assert.equal(proposal.status,'confirm');
assert.equal(silent(proposal),true);
assert.equal(silent(proposal,schedule,false),false);
assert.equal(silent(proposal,{action:'confirm_rule'}),false);
const [reply]=questions;
for(const value of ['Созвон','2026-12-28','2027-03-31','Asia/Tomsk','11:00','11:15','11:30',
  '2026-12-31','2027-01-05','fixture-2026','fixture-2027','Пересеч']){
  assert.ok(reply.text.includes(value),reply.text);
}
const replay=await call(first,schedule);
assert.deepEqual(replay.preview,proposal.preview);
assert.equal(silent(replay),false);
const otherCalendar={...schedule,calendar:'personal'};
assert.deepEqual(await call(text(101,body,{questionId:103}),otherCalendar),{request:'101',ask:'schedule'});
assert.equal(questions.length,1);
const [mon,rest]=proposal.preview.rules.map(reference);
assert.notEqual(mon.receiptRef,rest.receiptRef);
const approve=confirm(rest);
for(const words of ['Нет','Не надо','Да, но позже','Ответ: Да',reply.text]){
  await reject(text(103,words,{reply}),approve);
}
await reject(text(103,'Да'),approve);
const answer=text(103,'Да',{reply});
for(const args of [{...approve,owner:'123'},{...approve,telegram:{}},{...approve,request:'101'},
  {...rest,action:'confirm_rule'},{...approve,action:'confirm'},{...approve,receiptRef:''}])await reject(answer,args);
for(const wrong of [text(100,'Да',{reply}),text(103,'Да',{reply,accountId:'other'}),
  text(103,'Да',{reply:{...reply,message_id:99}}),text(103,'Да',{reply:{...reply,text:'Другое?'}})]){
  assert.ok((await call(wrong,approve)).ask);
}
assert.ok((await call(answer,{action:'confirm',calendar,conflicts:[]})).ask);
const context=await call(answer,{action:'context',calendar});
assert.equal(context.request,'101');
assert.deepEqual(context.preview,proposal.preview);
const ready=await call(answer,approve);
assert.equal(ready.request,'101');
assert.equal(ready.status,'ready');
assert.equal((await call(answer,approve)).status,'unknown');
const master=read(create(ready,'series-rest'));
assert.match(master.recurrence[0],/BYDAY=TU,WE,TH,FR;/);
assert.match(master.recurrence[1],/^EXDATE:20261231T041500Z,20270105T041500Z$/);
const resolve={action:'resolve',...rest};
assert.equal((await call(answer,{...resolve,error:'timeout'})).status,'unknown');
const monday=await call(answer,confirm(mon));
assert.equal(monday.status,'ready');
const mondayMaster=read(create(monday,'series-mon'));
assert.equal((await call(answer,{action:'resolve',...mon,events:[mondayMaster]})).status,'verified');
const partial=await call(first,schedule);
assert.equal(partial.status,'partial');
assert.deepEqual(partial.preview.rules.map(rule=>rule.status),['verified','unknown']);
const resumed=text(104,'Проверь расписание');
const status={action:'status',...rest};
assert.deepEqual((await call(resumed,status)).lookup,master.extendedProperties.private);
const wrong=text(104,'Проверь расписание',{accountId:'other'});
assert.equal((await call(wrong,status)).lookup,undefined);
assert.notEqual((await call(wrong,{...resolve,events:[master]})).status,'verified');
for(const change of [{recurrence:master.recurrence.slice(0,1)},{start:{...master.start,timeZone:'Europe/Moscow'}}]){
  assert.equal((await call(resumed,{...resolve,events:[{...master,...change}]})).status,'unknown');
}
assert.equal((await call(resumed,{...resolve,events:[master]})).status,'verified');
assert.equal((await call(answer,approve)).fields,undefined);
const before=await call(first,schedule);
assert.equal(before.status,'verified');

function instance(day){
  const at=time=>({dateTime:'2027-01-'+day+'T'+time+':00+07:00',timeZone:'Asia/Tomsk'});
  return {id:'instance-'+day,recurringEventId:master.id,originalStartTime:at('11:15'),start:at('11:15'),end:at('11:30')};
}
for(const day of ['12','13','19'])events.set(instance(day).id,instance(day));
const event=read('instance-12'), deletion={...occurrence,seriesRef:rest.receiptRef,event};
const named='Отмени встречу в ближайший вторник';
const standalone={id:'single',summary:'Встреча',start:event.start,end:event.end};
const ask={action:'prepare',operation:'delete',calendar,item:'single',event:standalone,ask:true,conflicts:[]};
for(const target of [{...standalone,id:master.id},{...standalone,extendedProperties:master.extendedProperties}]){
  assert.equal((await call(text(105,named),{...ask,event:target})).ask,'scope');
}
assert.equal(questions.length,1);
for(const [words,weekday] of [['Удали только ближайший созвон во вторник','TU'],['Отмени ближайшую среду','WE']]){
  assert.equal((await call(text(105,words),{...deletion,weekday,seriesRef:'missing'})).ask,'target');
}
const next=ingress(105,cancel);
next.message.text='Отмени только ближайшую среду';
await reject(next.tool,{...deletion,weekday:'WE'});
assert.equal((await call(text(105,cancel,{accountId:'other'}),deletion)).fields,undefined);
assert.equal((await call(next.tool,{...deletion,event:instance('05')})).fields,undefined);
const removed=await call(next.tool,deletion);
assert.equal(removed.status,'ready');
// Changing paths and calendars cannot spend the same instruction twice.
await call(text(105,named),{...ask,calendar:'personal'});
assert.deepEqual(removed.fields,{eventId:event.id});
assert.notEqual(removed.receiptRef,rest.receiptRef);
const readback={action:'resolve',calendar,item:'skip',receiptRef:removed.receiptRef};
assert.equal((await call(next.tool,{...readback,events:[event]})).status,'unknown');
events.get(removed.fields.eventId).status='cancelled';
assert.equal((await call(next.tool,{...readback,events:[read(event.id)]})).status,'verified');
const renamed={...deletion,item:'another',event:instance('19'),asOf:'2027-01-13T10:00:00+07:00'};
assert.equal((await call(text(105,'Гермес, отмени созвон в ближайший вторник!'),renamed)).fields,undefined);
assert.deepEqual(await call(first,schedule),before);
assert.deepEqual([...events.values()],[master,mondayMaster,{...event,status:'cancelled'},instance('13'),instance('19')]);
assert.equal(questions.length,1);
const other=text(106,named);
assert.equal((await call(other,{...ask,calendar:'personal'})).questionStatus,'accepted');
assert.equal((await call(other,renamed)).fields,undefined);
"""


LONG_SCHEDULE = r"""
// Weekend skips in both the question and preview used to exceed the 64 KiB CLI buffer.
const years={};
for(let year=2027;year<=2042;year++)
  years[year]={source:'fixture-'+year,verified:true,daysOff:[],workingDays:[]};
const long={...schedule,startDate:'2027-01-01',through:'2042-12-31',years,
  rules:[{...rules[0],days:['MO','SA','SU']}]};
const tool=text(10,body);
for(let attempt=0;attempt<2;attempt++){
  const result=await call(tool,long);
  assert.deepEqual(result,{request:'10',status:'confirm',questionStatus:'not_submitted',reason:'question_too_long'});
  assert.equal(silent(result,long),false);
}
assert.deepEqual(await call(tool,schedule),{request:'10',ask:'schedule'});
assert.deepEqual(await call(tool,{...schedule,calendar:'personal'}),{request:'10',ask:'schedule'});
assert.equal(questions.length,0);
"""


OVERSIZED = r"""
const conflicts=Array.from({length:18},(_,i)=>({id:'event-'+i,summary:'Д'.repeat(211),
  start:'2026-12-28T11:10:00+07:00',end:'2026-12-28T11:20:00+07:00'}));
const tool=text(10,body), oversized={...schedule,conflicts};
const result=await call(tool,oversized);
assert.equal(result.questionStatus,'not_submitted');
assert.equal(result.reason,'question_too_long');
assert.equal(silent(result,oversized),false);
assert.equal(result.fields,undefined);
assert.equal(result.question,undefined);
const replay=await call(tool,oversized);
assert.deepEqual(replay,result);
assert.deepEqual(await call(tool,schedule),result);
assert.equal(silent(replay,oversized),false);
assert.equal(replay.fields,undefined);
assert.equal(questions.length,0);

const shorter={...schedule,conflicts:conflicts.slice(0,15)};
const control=text(20,body);
const accepted=await call(control,shorter);
assert.equal(accepted.questionStatus,'accepted');
assert.equal(silent(accepted,shorter),true);
assert.ok(questions[0].text.length<=4096);
assert.equal(questions[0].text.split(conflicts[0].summary).length-1,shorter.conflicts.length);
await call(control,shorter);
assert.equal(questions.length,1);

// Fill the remaining UTF-16 units exactly, then exceed the limit by one unit.
const padding='x'.repeat(4096-questions[0].text.length-2);
const exact={...shorter,summary:shorter.summary+padding+'📅'};
assert.equal((await call(text(30,body),exact)).questionStatus,'accepted');
assert.equal(questions[1].text.length,4096);
const over={...exact,summary:exact.summary+'x'};
const edge=text(40,body);
assert.equal((await call(edge,over)).reason,'question_too_long');
assert.equal((await call(edge,over)).reason,'question_too_long');
assert.equal(questions.length,2);
"""


CONFLICTS = r"""
const event={id:'a',summary:'Other',start:'2027-01-12T11:15:00+07:00',end:'2027-01-12T11:25:00+07:00'};
const conflict={...event,calendarId:calendar};
const invalid=[{calendarId:'personal'},{calendar:'personal'},{error:'timeout'},{rejected:true},
               {failed:true},{status:'failed'},{endTimeUnspecified:true},{recurrence:[]}]
    .map(change=>({...conflict,...change}));
let id=10;
for(const current of invalid){
  assert.equal((await call(text(id,body),{...schedule,conflicts:[current]})).ask,'confirmation');
  id+=10;
}
assert.equal(questions.length,0);
for(const current of [...invalid,event]){
  const proposal=await call(text(id,body),{...schedule,conflicts:[conflict]});
  const answer=text(id+2,'Да',{reply:questions.at(-1)});
  const [mon,rest]=proposal.preview.rules;
  assert.equal((await call(answer,{...confirm(rest),conflicts:[current]})).ask,'confirmation');
  for(const rule of [mon,rest]){
    assert.equal((await call(answer,{...confirm(rule),conflicts:[conflict]})).status,'stale');
  }
  id+=10;
}
const conflicts=[{...conflict,calendar,status:'confirmed'}];
const proposal=await call(text(id,body),{...schedule,conflicts});
const answer=text(id+2,'Да',{reply:questions.at(-1)});
for(const rule of proposal.preview.rules){
  assert.equal((await call(answer,{...confirm(rule),conflicts})).status,'ready');
}
"""


UNCERTAIN = r"""
const lost=text(10,body,{lost:true});
const result=await call(lost,schedule);
assert.equal(result.questionStatus,'unknown');
assert.equal(silent(result),true);
assert.equal((await call(lost,schedule)).questionStatus,undefined);
assert.deepEqual(await call(text(10,body,{lost:true}),{...schedule,calendar:'personal'}),{request:'10',ask:'schedule'});
assert.equal(questions.length,1);
const unbound=text(12,'Да',{reply:questions[0]});
assert.ok((await call(unbound,confirm(result.preview.rules[0]))).ask);

const conflict={id:'event',summary:'Демо',start:'2026-12-28T11:10:00+07:00',end:'2026-12-28T11:20:00+07:00'};
const proposal=await call(text(20,body),{...schedule,conflicts:[conflict]});
const reply=questions[1];
assert.ok(reply.text.includes(conflict.summary));
const answer=text(22,'Да, оставь пересечение',{reply});
const [mon,rest]=proposal.preview.rules;
assert.ok((await call(answer,confirm(mon))).ask);
for(const rule of [mon,rest]){
  const retry=await call(answer,{...confirm(rule),conflicts:[conflict]});
  assert.equal(retry.fields,undefined);
}
const other=await call(text(30,body),schedule);
const ref=reference(other.preview.rules[0]);
const oldQuestion=text(32,'Да',{reply});
assert.equal((await call(oldQuestion,confirm(ref))).fields,undefined);
const approved=text(33,'Да',{reply:questions[2]});
assert.equal((await call(approved,confirm(ref))).status,'ready');
const rejectWrite={action:'resolve',...ref,rejected:true};
assert.notEqual((await call(oldQuestion,rejectWrite)).status,'failed');
assert.equal((await call(approved,rejectWrite)).status,'failed');
"""
