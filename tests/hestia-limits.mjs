import assert from 'node:assert/strict';
import {copyFileSync,mkdirSync,mkdtempSync,readFileSync,rmSync,writeFileSync} from 'node:fs';
import {registerHooks} from 'node:module';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {test} from 'node:test';
import {pathToFileURL} from 'node:url';

test('forum limits use the live shared subscription and the admitted topic only',async t=>{
  const home=mkdtempSync(join(tmpdir(),'hestia-limits-'));
  const file=join(home,'profiles.json');
  const saved={HOME:process.env.HOME,PANTHEON_PROFILE_FILE:process.env.PANTHEON_PROFILE_FILE};
  Object.assign(process.env,{HOME:home,PANTHEON_PROFILE_FILE:file});
  t.after(()=>{
    for(const [key,value] of Object.entries(saved))if(value===undefined)delete process.env[key];else process.env[key]=value;
    rmSync(home,{recursive:true,force:true});
  });

  // Stage the real boundary and its profile cache. Stub only unrelated SDK imports.
  for(const name of ['telegram-boundary','agent-profiles','zeus-research','telegram-reactions','image-reply'])
    copyFileSync(new URL('../deploy/'+name+'.mjs',import.meta.url),join(home,'pantheon-'+name+'.mjs'));
  const sdk=pathToFileURL(join(home,'sdk.mjs'));
  writeFileSync(sdk,'export const cfg={},a=()=>cfg,t=()=>{},o=0,s=()=>{},n=0,c=0,j=0,m=0,x=0,h=0,u=0,i=0,r=0;');
  const hooks=registerHooks({resolve(id,ctx,next){
    if(id.endsWith('/pantheon-telegram-boundary.mjs')||/^\.\/pantheon-(image-reply|telegram-reactions)\.mjs$/.test(id))
      return {url:pathToFileURL(join(home,id.split('/').at(-1))).href,shortCircuit:true};
    if(/^\.\/(chat-commands|refresh-state|runtime-snapshot|targets|account-selection|reply-payload|agent-events|agent-run-terminal-outcome|command-source)-/.test(id))
      return {url:sdk.href,shortCircuit:true};
    return next(id,ctx);
  }});
  t.after(()=>hooks.deregister());
  const {cfg}=await import(sdk);
  const {admitTelegram}=await import(join(home,'pantheon-telegram-boundary.mjs'));
  const {start}=await import('../plugins/pantheon-hestia/index.ts');
  const {Bridge}=await import('../plugins/pantheon-hestia/bridge.ts');
  const {limitsUnavailable}=await import('../plugins/pantheon-hestia/limits.ts');
  const account='fixture',forum='-100111',pair=['11','22'],bot='33';
  const settings={account,forum,pair,bot,watchRules:[],terms:{},topics:{34:'Еда'}};
  const p={connectionId:'team',generation:'one',provider:'fixture',route:'pantheon-team',model:'sol',effort:'high'};
  const state={version:1,revision:1,profiles:{zeus:p,main:p,seneca:p},
    shared:{mode:'individual',primary:p,reserves:[],paused:false,calendarEnabled:true}};
  const publish=()=>writeFileSync(file,JSON.stringify(state),{mode:0o600});
  publish();
  writeFileSync(join(home,'connections.json'),JSON.stringify([{id:'team',generation:'one',name:'GPT Team',
    quotaName:'Private',models:[{...p,images:true,tools:true,efforts:['high']}]}]),{mode:0o600});
  cfg.agents={entries:{hestia:{}}};
  cfg.bindings=[{agentId:'hestia',match:{channel:'telegram',accountId:account,peer:{kind:'group',id:forum}}}];
  cfg.models={providers:{fixture:{api:'openai-responses',models:[{id:p.route,reasoning:true,input:['text','image']}]}}};
  mkdirSync(join(home,'bin'));
  const helper=join(home,'bin/ai-limits');
  const install=(extra='')=>writeFileSync(helper,`#!/bin/sh
set -eu
echo read >> "$HOME/reads"
${extra}
printf '%s\\n' '**Осталось лимитов · 11:11**' '**Private**' 'Неделя — осталось 72% · сброс в 13:00' '**Other**' 'День — осталось 51%'
`,{mode:0o700});
  install();
  const reads=()=>readFileSync(join(home,'reads'),'utf8').trim().split('\n').length;
  const access={account,forum,pair,bot,verified:true,epoch:1,ownerPaused:false,membershipPaused:false};
  const sent=[],runs=[],claims=[],actions=[];
  let submitted=false,duringFinalCheck;
  const bridge=new Bridge(async({action,source,command})=>{
    actions.push(action);
    switch(action){
      case 'setup': case 'observe': case 'grant': return {...access};
      case 'begin': case 'topic': case 'discover': return;
      case 'admit': return true;
      case 'resolve': return access.membershipPaused?null:{...source,open:true,current:true};
      case 'claim': claims.push(command);return 'claimed';
      case 'submit': submitted=true;return true;
      case 'settle': submitted=false;return;
      default: throw Error(action);
    }
  });
  // Revoke inside the last asynchronous guard, after deliver has checked the destination.
  const current=bridge.current.bind(bridge);
  bridge.current=async(...args)=>{
    if(submitted)duringFinalCheck?.();
    return current(...args);
  };
  const gateway=await start({run:async input=>{
    runs.push(JSON.parse(input.message));return {runId:input.idempotencyKey,sessionKey:input.sessionKey};
  }},{settings,ready:async()=>true,check:async()=>({count:3,members:[...pair,bot]}),status:async()=>{actions.push('status')},
    send:async(target,part)=>{sent.push({target,part});return 'sent'}},bridge,cfg);
  t.after(()=>gateway.stop());
  let id=100;
  async function ask(actor,text,extra={}){
    const message={message_id:++id,date:Math.floor(Date.now()/1000),from:{id:actor,is_bot:false},text,
      chat:{id:Number(forum),type:'supergroup',is_forum:true},message_thread_id:34,is_topic_message:true,...extra};
    assert.equal(await admitTelegram(cfg,account,{update_id:id+1000,message}),false);
    await gateway.idle();
  }
  const header={message_id:34,forum_topic_created:{name:'Еда',icon_color:7322096}};
  const entity=type=>({type,offset:0,length:6});
  const questions=[
    ['Лимиты'],['Сколько токенов осталось?'],['Когда обновится лимит?'],
    ['Лимиты',{reply_to_message:header}],
    ['Лимиты',{entities:[entity('bold')]}],
    ['Когда обновится лимит?',{reply_to_message:{...header,chat:{id:Number(forum)},message_thread_id:34},
      entities:['italic','underline','strikethrough','spoiler'].map(entity)}],
  ];
  for(const actor of [11,22])for(const [question,extra] of questions){
    await ask(actor,question,extra);
    assert.equal(sent.length,1);
    const {target,part}=sent.pop();
    assert.deepEqual(target,{account,forum,topic:'34',message:String(id)});
    assert.equal(part.kind,'text');
    assert.match(part.text,/72%.*13:00/);
    assert.match(part.text,/Томск/);
    assert.doesNotMatch(part.text,/Private|Other|GPT Team|51%|\/status/);
  }
  assert.equal(readFileSync(file,'utf8'),JSON.stringify(state));
  const direct=2*questions.length;
  // Both the forum handler and the command filter return false. A command
  // must stop before even the first bridge call for an admitted participant.
  actions.length=0;
  for(const actor of [11,22])for(const text of ['/status','/status@имя_бота','/limits','/limits@fixture_bot']){
    await ask(actor,text);
    assert.deepEqual(actions,[],text);
    assert.equal(runs.length,0,text);
    assert.equal(reads(),direct,text);
    assert.equal(sent.length,0,text);
  }
  await ask(99,'Лимиты');
  for(const actor of [11,22])await ask(actor,'Лимиты',{reply_to_message:header,forward_origin:{}});
  access.membershipPaused=true;
  await ask(11,'Лимиты');
  access.membershipPaused=false;
  assert.equal(sent.length,0);
  assert.equal(runs.length,0);
  const ordinary=['Лимиты бюджета','Переведи Гестию на GPT Personal','Что значит /status?'];
  for(const text of ordinary)await ask(22,text);
  assert.deepEqual(runs.map(r=>r.text),ordinary);
  const excluded=[
    {reply_to_message:{message_id:34,text:'Расходы'}},
    {reply_to_message:{...header,text:'Расходы'}},
    {reply_to_message:{...header,message_id:35}},
    {reply_to_message:{...header,message_thread_id:35}},
    {reply_to_message:{...header,chat:{id:-100222}}},
    {reply_to_message:header,quote:{text:'Лимиты'}},
    {external_reply:{}},{audio:{file_id:'fixture'}},
    {entities:[{...entity('bold'),length:7}]},
    ...['blockquote','expandable_blockquote','text_link','url','code','pre'].map(type=>({
      entities:[entity('bold'),entity(type)]})),
  ];
  for(const actor of [11,22])for(const extra of excluded){
    await ask(actor,'Лимиты',extra);
    const run=runs.pop();
    assert.equal(run.actor,String(actor));
    assert.equal(run.text,'Лимиты');
    assert.equal(sent.length,0);
  }
  assert.equal(runs.length,ordinary.length);
  assert.equal(reads(),direct);

  rmSync(file);
  await ask(22,'Лимиты');
  assert.equal(sent.pop().part.text,limitsUnavailable);
  assert.equal(reads(),direct);
  publish();
  rmSync(helper);
  await ask(11,'Лимиты');
  assert.equal(sent.pop().part.text,limitsUnavailable);

  // A new revision during lookup invalidates even an otherwise identical selection.
  install(`printf '%s' '${JSON.stringify({...state,revision:2})}' > "$HOME/profiles.json"`);
  await ask(11,'Лимиты');
  assert.equal(claims.length,direct+2);
  assert.doesNotMatch(JSON.stringify(claims),/Private|Other|GPT Team|51%/);
  assert.equal(reads(),direct+1);
  publish();
  install();
  for(const revoke of [()=>{state.revision++;publish()},()=>{access.membershipPaused=true},
    ()=>{cfg.models.providers.fixture.models=[]},()=>gateway.stop()]){
    access.membershipPaused=false;
    cfg.models.providers.fixture.models=[{id:p.route,reasoning:true,input:['text','image']}];
    let reached=false;
    duringFinalCheck=()=>{reached=true;revoke()};
    await ask(22,'Лимиты');
    assert.ok(reached);
    assert.equal(sent.length,0);
  }
  assert.equal(runs.length,ordinary.length);
});
