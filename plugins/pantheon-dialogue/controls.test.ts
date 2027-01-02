import {test, expect, mock} from 'bun:test';
import {mkdtempSync,readFileSync,rmSync,writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {Controls,originalCommand} from './controls';

function fixture(t:()=>void = ()=>{}) {
  const dir=mkdtempSync(join(tmpdir(),'owner-'));
  const file=join(dir,'profiles.json');
  const rows=['GPT Team','GPT Personal','Kimi Pro','OpenCode Go'].map((name,i)=>({name,id:`id${i}`,generation:'g1',
    models:[{provider:'cliproxy-gpt',route:`pantheon-${i}`,model:'gpt-6.3-astra',efforts:['high','medium'],tools:true,images:true}]}));
  const p={connectionId:'id0',generation:'g1',provider:'cliproxy-gpt',model:'gpt-6.3-astra',route:'pantheon-0',effort:'high'};
  writeFileSync(file,JSON.stringify({version:1,revision:1,profiles:{zeus:p,main:p,seneca:p}}),{mode:0o600});
  const read=()=>JSON.parse(readFileSync(file,'utf8'));
  const make=()=>new Controls(file,()=>rows,async(op,subject)=>{
    t();
    if(op==='remove')rows.splice(rows.findIndex(r=>r.id===subject.connectionId),1);
    return true;
  });
  let controls=make(), seq=0;
  const prompts:any[]=[];
  const owner=()=>true;
  const run=(text:string)=>controls.command(text, String(++seq),owner,async (text,buttons)=>{prompts.push({text,buttons}); return '55';},
    async()=>'**Осталось лимитов · 11:15**\n**GPT Team**\nНеделя — осталось 32%\n**Kimi Pro**\nНедоступно · secret\n**Сбросы**\nKimi Pro — 3\nGPT Team — 1',()=>true);
  return {run,read,rows,prompts,owner,make,file,restart(){controls=make();},cleanup(){rmSync(dir,{recursive:true});}};
}

for(const state of ['ready','locked','blocked','switching']) {
  test(`ordinary requests and partial control targets pass through when ${state}`,async()=>{
    let calls=0; const f=fixture(()=>calls++);
    try {
      if(state==='locked')writeFileSync(f.file+'.lock','');
      if(state==='blocked'||state==='switching')writeFileSync(f.file,JSON.stringify({...f.read(),[state]:true}));
      const before=readFileSync(f.file,'utf8');
      for(const text of [
        'Верни встречу на 15:00','Купил билеты, добавь в календарь','Используй то же время',
        'Я купил кофе','Верни Kimi в список гостей','Купил OpenCode Go и билеты',
        'Используй GPT Personal для письма','Используй Astra 6.3 medium для отчёта',
        'Купил подписку на журнал, добавь в расходы','Я купил подписку Nova и запиши в расходы',
        'Купил подписку на журнал запиши расход','Используй подписку Kimi при составлении отчёта',
        'Верни подписку Kimi после отпуска','Верни подписку Kimi завтра',
        'Используй подписку gpt-6.3-astra завтра','Используй подписку на Astra 6.3 for work',
        'Используй подписку medium завтра','Используй подписку на low for work',
        'Купил подписку на «Мой новый тариф» запиши расход',
        'Купил подписку «+»','Используй подписку на "Кино + Спорт" для отчёта',
        'Верни подписку Kimi. Напомни завтра.','Используй подписку GPT Team для отчёта',
        'КУПИЛ ПОДПИСКУ NOVA И БИЛЕТЫ','Купил подписку Nova\nНапомни',
        'Купил подписку на яндекс плюс и ещё одну','Верни подписку Nova в список',
        'Используй подписку на Nova для отчёта','Купил подписку Nova. Запиши',
      ])expect(await f.run(text),text).toBeUndefined();
      expect(readFileSync(f.file,'utf8')).toBe(before);
      expect(f.prompts).toEqual([]);
      expect(calls).toBe(0);
    } finally {f.cleanup();}
  });
}

test('complete names, IDs and model choices retain tracking and verified switching',async()=>{
  let calls=0; const f=fixture(()=>calls++);
  try {
    expect(await f.run('Купил OpenCode Go')).toContain('OpenCode Go');
    expect(await f.run('Я купил id3')).toContain('OpenCode Go');
    expect(f.read().tracking.id3).toBeUndefined();
    await f.run('Верни id3');
    expect(f.read().tracking.id3).toBe('tracked');
    f.rows[2].models[0].model='kimi';
    expect(await f.run('Купил Kimi')).toContain('Kimi Pro');
    expect(await f.run('Верни Kimi')).toContain('Kimi Pro: в лимитах');
    expect(await f.run('Используй Kimi')).toContain('Уточни');
    expect(calls).toBe(0);
    await f.run('Используй id1');
    expect(f.read().profiles.main.connectionId).toBe('id1');
    f.rows[1].models.push({...f.rows[1].models[0],model:'demo-model',route:'pantheon-demo'});
    await f.run('Используй demo-model');
    expect(f.read().profiles.main.model).toBe('demo-model');
    await f.run('Используй Astra 6.3 medium');
    expect(f.read().profiles.main).toMatchObject({connectionId:'id1',model:'gpt-6.3-astra',effort:'medium'});
    expect(calls).toBe(6);
  } finally {f.cleanup();}
});

test('bare use clarifies configured names that also parse as effort or model choices',async()=>{
  let calls=0; const f=fixture(()=>calls++);
  try {
    const before=f.read();
    const others=f.rows.splice(2);
    f.rows[1].name='Nova High.';
    expect(await f.run('Используй Nova High.')).toContain('Уточни');
    f.rows.push(...others);
    f.rows[1].name='Nova High';
    expect(await f.run('Используй Nova High')).toContain('Уточни');
    f.rows[2].name='Nova';
    expect(await f.run('Используй Nova High')).toContain('Уточни');
    f.rows.reverse();
    expect(await f.run('Используй Nova High')).toContain('Уточни');
    f.rows[2].name='Nova High.';
    expect(await f.run('Используй Nova High.')).toContain('Уточни');
    f.rows[0].name='Astra 6.3';
    expect(await f.run('Используй Astra 6.3')).toContain('Уточни');
    expect(await f.run('Используй Astra 6.3 medium')).toContain('Уточни');
    f.rows[0].name='gpt-6.3-astra';
    f.rows[0].models[0].model='demo-model';
    expect(await f.run('Используй Astra 6.3 high')).toContain('Уточни');
    expect(f.read().profiles).toEqual(before.profiles);
    expect(f.read().revision).toBe(before.revision);
    expect(calls).toBe(0);

    await f.run('Используй Nova medium');
    expect(f.read().profiles.main).toMatchObject({connectionId:'id2',effort:'medium'});
    await f.run('Используй high');
    expect(f.read().profiles.main).toMatchObject({connectionId:'id2',effort:'high'});
    expect(calls).toBe(4);
  } finally {f.cleanup();}
});

test('disconnected and explicit unknown subscriptions get guidance without selecting a model',async()=>{
  let calls=0; const f=fixture(()=>calls++);
  try {
    f.rows.splice(2);
    const before=f.read();
    for(const text of ['Купил OpenCode Go','Верни Kimi','Я купил подписку Nova',
      'Верни подписку Nova','Используй подписку gpt-6.3-astra','Используй подписку medium',
      'Используй подписку на Astra 6.3',
      'Купил подписку nova pro plus!','Я купил подписку Яндекс Плюс','Верни подписку',
      'Купил подписку на «Мой новый тариф»','Используй подписку 星云',
      'Купил подписку «Кино + Спорт»','Используй подписку на "Кино + Спорт"',
      'Купил подписку «İstanbul»','Купил подписку на "İstanbul + Spor"','Верни подписку '+'İ'.repeat(48),
      'купил подписку яндекс плюс','Купил подписку на Nova','я купил подписку на яндекс плюс']) {
      const reply=await f.run(text);
      expect(reply,text).toMatch(/подключ|подписк|авторизац/i);
      expect(reply).not.toMatch(/(?:пришли|введи|укажи) (?:ключ|токен|пароль)/i);
    }
    expect(f.read().profiles).toEqual(before.profiles);
    expect(f.read().revision).toBe(before.revision);
    expect(f.prompts).toEqual([]);
    expect(calls).toBe(0);
  } finally {f.cleanup();}
});

test('explicit subscriptions accept the whole configured name even when a shorter name matches',async()=>{
  let calls=0; const f=fixture(()=>calls++);
  try {
    f.rows[1].name='Astra 6.3 for work';
    f.rows[2].name='İstanbul + Spor';
    f.rows[3].name='GPT Team для работы';
    const before=f.read();
    expect(await f.run('Используй подписку GPT Team')).toContain('Уточни');
    expect(await f.run('Используй подписку на GPT Team для работы')).toContain('Уточни');
    expect(await f.run('Используй подписку на Astra 6.3 for work')).toContain('Уточни');
    expect(await f.run('Купил подписку НА İSTANBUL + SPOR')).toContain('Уточни');
    const after=readFileSync(f.file,'utf8');
    expect(await f.run('Используй подписку GPT Team for work')).toBeUndefined();
    expect(await f.run('Используй подписку на GPT Team для работы завтра')).toBeUndefined();
    expect(readFileSync(f.file,'utf8')).toBe(after);
    expect(f.read().profiles).toEqual(before.profiles);
    expect(f.read().revision).toBe(before.revision);
    expect(f.prompts).toEqual([]);
    expect(calls).toBe(0);
  } finally {f.cleanup();}
});

test('a configured subscription name can start with the optional preposition на',async()=>{
  let calls=0; const f=fixture(()=>calls++);
  try {
    f.rows[2].name='На связи';
    f.rows[3].name='На связи без границ';
    const before=f.read();
    for(const text of ['Купил подписку На связи без границ','Верни подписку на На связи без границ',
      'Используй подписку «На связи без границ»','Купил подписку на "На связи без границ"'])
      expect(await f.run(text),text).toContain('Уточни');
    const after=readFileSync(f.file,'utf8');
    for(const text of ['Верни подписку На связи завтра','Купил подписку На связи без границ завтра',
      'Используй подписку на На связи без границ завтра'])
      expect(await f.run(text),text).toBeUndefined();
    expect(readFileSync(f.file,'utf8')).toBe(after);
    expect(f.read().profiles).toEqual(before.profiles);
    expect(f.read().revision).toBe(before.revision);
    expect(f.prompts).toEqual([]);
    expect(calls).toBe(0);
  } finally {f.cleanup();}
});

test('explicit Hestia override survives common change, reserve in use',async()=>{
  const f=fixture();
  try {
    const state=f.read();
    const reserve={...state.profiles.main,connectionId:'id2',route:'pantheon-2'};
    state.shared={mode:'individual',primary:state.profiles.main,reserves:[reserve],paused:false,calendarEnabled:true};
    writeFileSync(f.file,JSON.stringify(state));
    expect(await f.run('Переведи Гестию на GPT Personal')).toContain('Гестия');
    expect(f.read().profiles.zeus.connectionId).toBe('id0');
    await f.run('Переведи всех на OpenCode Go');
    expect(f.read().shared.primary.connectionId).toBe('id1');
    expect(await f.run('Я больше не пользуюсь Kimi')).toContain('Гестия');
    expect(f.prompts).toEqual([]);
    expect(await f.run('Модели')).toContain('Гестия');
    expect(await f.run('Лимиты Гестии')).toContain('GPT Personal');
    expect(await f.run('Резерв Гестии: GPT Team, Kimi')).toContain('Гестия');
    expect(f.read().shared.reserves.map((p:any)=>p.connectionId)).toEqual(['id0','id2']);
    await f.run('Резерв Гестии: Kimi');
    await f.run('Переведи Гестию на общий профиль');
    expect(f.read().shared.mode).toBe('common');
    await f.run('Переведи всех на GPT Team');
    expect(f.read().shared.primary.connectionId).toBe('id0');
  } finally {f.cleanup();}
});

test('owner control denied from forum, permission change needs durable readback',async()=>{
  const f=fixture();
  const key=Symbol.for('pantheon.hestia.controls');
  const calls:unknown[]=[];
  try {
    const s=f.read();
    s.shared={mode:'individual',primary:s.profiles.main,reserves:[],paused:false,calendarEnabled:true};
    writeFileSync(f.file,JSON.stringify(s));
    expect(originalCommand({chat:{id:-100111,type:'supergroup'},from:{id:123},message_id:1,text:'Пауза Гестии'},'123')).toBeUndefined();
    Object.assign(globalThis,{[key]:async(input:unknown)=>{calls.push(input);return true;}});
    await f.run('Пауза Гестии');
    expect(f.read().shared.paused).toBe(true);
    await f.run('Отключи календарь Гестии');
    expect(f.read().shared.calendarEnabled).toBe(false);
    await f.run('Возобнови Гестию');
    expect(f.read().shared.paused).toBe(false);
    expect(calls.at(-1)).toEqual({paused:false,calendarEnabled:false});
    delete (globalThis as any)[key];
    expect(await f.run('Включи календарь Гестии')).toContain('недоступно');
    expect(f.read().shared.calendarEnabled).toBe(false);
  } finally {delete (globalThis as any)[key];f.cleanup();}
});

test('slash commands never read inventory or quotas, prompt, or change profiles',async()=>{
  const f=fixture();
  try {
    const before=f.read();
    const unexpected=mock(():never=>{throw Error('unexpected lookup or action');});
    const controls=new Controls(f.file,unexpected,unexpected);
    for(const alias of ['/limits','/subscriptions','/models']) {
      for(const text of [alias,alias+'@ZeusBot',alias+'@ZeusBot Используй GPT Personal']) {
        expect(await controls.command(text,'1',f.owner,unexpected,unexpected)).toBeUndefined();
      }
    }
    expect(unexpected).not.toHaveBeenCalled();
    expect(f.read()).toEqual(before);
  } finally {f.cleanup();}
});

test('discovery and hiding do not switch models or leak untracked quotas',async()=>{
  let calls=0; const f=fixture(()=>calls++);
  try {
    for(const text of ['Лимиты','Лимиьы','лимиы','Kbvbns','Покажи лимиты']) {
      expect(await f.run(text)).toContain('Kimi Pro');
    }
    expect(await f.run('Подписки')).toContain('OpenCode Go');
    await f.run('Скрой Kimi из лимитов'); f.restart();
    const report=await f.run('Лимиты');
    expect(report).toContain('32%'); expect(report).toContain('GPT Team — 1');
    expect(report).not.toContain('Kimi'); expect(report).not.toContain('secret');
    expect(calls).toBe(0);
    await f.run('Верни Kimi'); expect(await f.run('Лимиты')).toContain('Kimi Pro');
  } finally {f.cleanup();}
});

test('household switch verifies each distinct effort once before and once during publication',async()=>{
  const f=fixture();
  try {
    const checks:string[]=[];
    const controls=new Controls(f.file,()=>f.rows,async(_,p)=>{
      checks.push(`${f.read().switching?'during':'before'}:${p.effort}`);
      return true;
    });
    const switchAll=(id:string)=>controls.command('Переведи всех на GPT Personal',id,f.owner,async()=>'',async()=>'',()=>true);
    await switchAll('10');
    expect(checks).toEqual(['before:high','during:high']);
    await f.run('Зевс, поставь себе medium');
    checks.length=0;
    await switchAll('11');
    expect(checks).toEqual(['before:medium','before:high','during:medium','during:high']);
  } finally {f.cleanup();}
});

test('agent and household switches verify exact connection and roll back failed readback',async()=>{
  let fail=false; const f=fixture(()=>{if(fail && f.read().profiles.main.connectionId==='id0') throw Error('private');});
  try {
    await f.run('Зевс, поставь себе medium');
    expect(f.read().profiles.zeus.effort).toBe('medium'); expect(f.read().profiles.main.effort).toBe('high');
    await f.run('Используй GPT Personal');
    expect(Object.values(f.read().profiles).map((p:any)=>p.connectionId)).toEqual(['id1','id1','id1']);
    fail=true;
    expect(await f.run('Переведи всех на GPT Team')).toContain('не удалось');
    expect(f.read().profiles.main.connectionId).toBe('id1');
    expect(await f.run('Я больше не пользуюсь GPT Personal')).toContain('замен');
    expect(f.prompts).toHaveLength(0);
    f.rows[2].name='GPT Team';
    expect(await f.run('Используй GPT Team')).toContain('Уточни');
    expect(f.read().profiles.main.connectionId).toBe('id1');
  } finally {f.cleanup();}
});

test('only a fresh button for the exact prompt and generation can remove shared authorization',async()=>{
  for(const action of ['delete','cancel','renew','revoked','wrong prompt','timeout']) {
    let attempts=0; const f=fixture(()=>{attempts++; if(action==='timeout')throw Error('timeout');});
    try {
      await f.run('Я больше не пользуюсь Kimi');
      const {buttons,text}=f.prompts[0]; expect(text).toContain('други');
      expect(buttons[0].text).toBe('Удалить полностью');
      const data=buttons[Number(action==='cancel')].callback_data;
      await f.run('да'); expect(attempts).toBe(0);
      if(action==='renew')f.rows[2].generation='g2';
      const click=()=>f.make().click(data,action==='wrong prompt'?'66':'55',()=>action!=='revoked');
      const result=await click(); await click();
      expect(attempts).toBe(['delete','timeout'].includes(action)?1:0);
      if(action==='timeout')expect(result).toContain('не подтверждено');
    } finally {f.cleanup();}
  }
});

test('a concurrent switch and an authorization change cannot race a verified switch',async()=>{
  const f=fixture();
  try {
    let resume!:()=>void;
    const paused=new Promise<void>(resolve=>{resume=resolve;});
    const controls=new Controls(f.file,()=>f.rows,async()=>{await paused;return true;});
    const first=controls.command('Используй GPT Personal','99',f.owner,async()=>'',async()=>'',()=>true);
    expect(await f.run('Зевс, поставь себе medium')).toContain('недоступно');
    f.rows[1].generation='g2';
    resume();
    expect(await first).toContain('не удалось');
    expect(f.read().profiles.zeus.connectionId).toBe('id0');
  } finally {f.cleanup();}
});

test('a proxy alias absent from the gateway registry cannot be reported as effective',async()=>{
  const f=fixture();
  try {
    const controls=new Controls(f.file,()=>f.rows,async()=>true);
    const result=await controls.command('Используй GPT Personal','88',f.owner,async()=>'',async()=>'',()=>false);
    expect(result).toContain('не удалось');
    expect(f.read().profiles.zeus.connectionId).toBe('id0');
  } finally {f.cleanup();}
});

test('a candidate remains fenced until readback; a timed out removal reconciles without retry',async()=>{
  const f=fixture();
  try {
    const observed=[];
    const controls=new Controls(f.file,()=>f.rows,async()=>{observed.push(f.read());return true;});
    await controls.command('Зевс, поставь себе medium','11',f.owner,async()=>'',async()=>'',()=>true);
    expect(observed.at(-1).switching).toBe(true);
    expect(f.read().switching).toBeUndefined();
    await f.run('Я больше не пользуюсь Kimi');
    let reads=0,attempts=0;
    let removing;
    const timedOut=new Controls(f.file,()=>{reads++;return f.rows;},async()=>{attempts++;removing=f.read().removing;throw Error('timeout');});
    const data=f.prompts[0].buttons[0].callback_data;
    expect(await timedOut.click(data,'55',f.owner)).toContain('не подтверждено');
    expect(reads).toBe(2);
    expect(removing).toEqual({connectionId:'id2',generation:'g1'});
    expect(f.read().removing).toBeUndefined();
    await timedOut.click(data,'55',f.owner);
    expect(attempts).toBe(1);
  } finally {f.cleanup();}
});

test('a blocked snapshot cannot report a successful change and a removed account stays visible as unavailable',async()=>{
  const f=fixture();
  try {
    await f.run('Подписки');
    f.rows.splice(2,1);
    expect(await f.run('Лимиты')).toContain('Kimi Pro');
    writeFileSync(f.file,JSON.stringify({...f.read(),blocked:true}));
    expect(await f.run('Используй GPT Personal')).toContain('недоступно');
    expect(f.read().profiles.main.connectionId).toBe('id0');
  } finally {f.cleanup();}
});
