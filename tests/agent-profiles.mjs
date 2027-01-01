import assert from 'node:assert/strict';
import {test} from 'node:test';
import {mkdtempSync, readFileSync, writeFileSync, chmodSync, rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {profileFor, pinRun, verifyAttempt, profileOptions, sharedQuotaSource} from '../deploy/agent-profiles.mjs';
import * as profiles from '../deploy/agent-profiles.mjs';

test('quota failover returns to primary; invalid routes, permissions and generations never fail over',async t=>{
  const dir=mkdtempSync(join(tmpdir(),'shared-profiles-'));
  t.after(()=>{delete process.env.PANTHEON_PROFILE_FILE;rmSync(dir,{recursive:true});});
  const file=process.env.PANTHEON_PROFILE_FILE=join(dir,'profiles.json');
  const p={connectionId:'team',generation:'v1',model:'gpt-6.3-astra',route:'pantheon-team',provider:'proxy',effort:'high'};
  const reserve={...p,connectionId:'backup',generation:'v2',route:'pantheon-backup'};
  const state={version:1,revision:1,profiles:{zeus:p,main:p,seneca:p}};
  const save=()=>writeFileSync(file,JSON.stringify(state),{mode:0o600});
  const rows=[p,reserve].map(m=>({id:m.connectionId,generation:m.generation,models:[{...m,tools:true,images:true,efforts:['high']}]}));
  rows[0].name='GPT Team';
  rows[1].name='GPT Personal';
  rows[1].quotaName='Personal (backup)';
  const inventory=()=>writeFileSync(join(dir,'connections.json'),JSON.stringify(rows),{mode:0o600});
  const models=[p,reserve].map(m=>({id:m.route,provider:'proxy',api:'openai-responses',reasoning:true,input:['text','image']}));
  const registry={proxy:{api:'openai-responses',models}};
  const cfg={models:{providers:registry}};
  const run=()=>pinRun({agentId:'hestia',sessionKey:'agent:hestia:telegram:group:-100111:topic:34'},cfg);
  inventory();save();
  assert.throws(run);
  assert.equal(sharedQuotaSource(cfg),null);
  state.shared={mode:'individual',primary:p,reserves:[reserve],paused:false,calendarEnabled:true};save();
  const health={[p.route]:{reason:'quota',until:20,generation:'v1'}};
  assert.equal(profiles.selectSharedProfile(state,registry,health,10).route,reserve.route);
  assert.equal(profiles.selectSharedProfile(state,registry,health,20).route,p.route);
  assert.throws(()=>profiles.selectSharedProfile(state,{},health,10));
  const first=run();
  assert.equal(first.model,p.route);
  assert.deepEqual(first.fallbacksOverride,[]);
  const observed=[];
  const hook=Symbol.for('pantheon.hestia.payload');
  globalThis[hook]=async()=>true;
  t.after(()=>delete globalThis[hook]);
  const options=profileOptions({...first,runId:'shared-run'},'hestia',models[0],{onResponse:r=>observed.push(r.status)});
  await options.onResponse({status:429},models[0]); // No verified payload yet.
  await options.onPayload({model:p.route,reasoning:{effort:'high'}},models[0]);
  await options.onResponse({status:429},models[1]);
  await options.onResponse({status:401},models[0]);
  await options.onResponse({status:503},models[0]); // May mean no authorized proxy account.
  const native={...first,sessionKey:'agent:hestia:telegram:group:-100111:topic:34',runId:'shared-run'};
  const payload=()=>profileOptions(native,'hestia',models[0],{}).onPayload({model:p.route,reasoning:{effort:'high'},input:[]},models[0]);
  delete globalThis[hook];
  await assert.rejects(payload());
  globalThis[hook]=async(ctx,body)=>{assert.equal(ctx.runId,'shared-run');body.input.push({role:'user'});return true};
  try {assert.deepEqual((await payload()).input,[{role:'user'}])} finally {delete globalThis[hook]}
  assert.equal(run().model,p.route);
  assert.deepEqual(sharedQuotaSource(cfg),{key:'GPT Team',connectionId:'team',generation:'v1',route:p.route,revision:1});
  await options.onResponse({status:504},models[0]);
  assert.deepEqual(observed,[429,429,401,503,504]);
  const next=run();
  assert.equal(next.model,reserve.route);
  assert.deepEqual(sharedQuotaSource(cfg),{key:'Personal (backup)',connectionId:'backup',generation:'v2',route:reserve.route,revision:1});
  state.tracking={team:'tracked',backup:'hidden'};save();
  assert.equal(sharedQuotaSource(cfg),null);
  delete state.tracking;save();
  assert.equal(pinRun({agentId:'zeus'},cfg).model,p.route);
  verifyAttempt(next.pantheonProfile,models[1],{model:reserve.route,reasoning:{effort:'high'}});
  rows[0].generation='revoked';inventory();
  assert.throws(run);
  assert.equal(sharedQuotaSource(cfg),null);
  rows[0].generation='v1';rows[1].generation='revoked';inventory();
  assert.equal(sharedQuotaSource(cfg),null);
  assert.throws(()=>verifyAttempt(next.pantheonProfile,models[1],{model:reserve.route,reasoning:{effort:'high'}}));
  rows[1].generation='v2';inventory();state.shared.paused=true;save();
  assert.throws(run);
  assert.equal(sharedQuotaSource(cfg),null);
});

function quotaFixture(t) {
  const dir=mkdtempSync(join(tmpdir(),'shared-quota-'));
  t.after(()=>{delete process.env.PANTHEON_PROFILE_FILE;rmSync(dir,{recursive:true});});
  const file=process.env.PANTHEON_PROFILE_FILE=join(dir,'profiles.json');
  const inventory=join(dir,'connections.json');
  const p={connectionId:'kimi',generation:'v3',model:'kimi',route:'pantheon-kimi',provider:'proxy',effort:'high'};
  const state={version:1,revision:7,profiles:{zeus:p,main:p,seneca:p},
    shared:{mode:'individual',primary:p,reserves:[],paused:false,calendarEnabled:true}};
  const row={id:'kimi',generation:'v3',name:'Kimi Pro',quotaName:'Kimi',models:[{...p,tools:true,images:true,efforts:['high']}]};
  const rows=[row,{id:'other',generation:'v4',name:'Other',models:[]}];
  const cfg={models:{providers:{proxy:{api:'openai-responses',models:[{id:p.route,reasoning:true,input:['text','image']}]}}}};
  const save=()=>{
    writeFileSync(file,JSON.stringify(state),{mode:0o600});
    writeFileSync(inventory,JSON.stringify(rows),{mode:0o600});
  };
  const expected={key:'Kimi',connectionId:'kimi',generation:'v3',route:p.route,revision:7};
  return {file,inventory,p,state,row,rows,cfg,save,expected};
}

test('shared quota checks display names and effective helper labels separately, even for missing connections', t=>{
  const {state,row,rows,cfg,save,expected}=quotaFixture(t);
  row.quotaName='Owner private';
  const source={...expected,key:row.quotaName};
  for (const [name,quotaName] of [
    [' KIMI   pro ','Different'],
    ['Hidden','OWNER  PRIVATE'],
    [' Owner   Private ',undefined],
  ]) {
    delete state.labels;
    delete state.quotaLabels;
    rows[1]={id:'other',generation:'v4',name,quotaName,models:[]};
    state.tracking={kimi:'tracked',other:'hidden'};
    save();
    assert.equal(sharedQuotaSource(cfg),null);
    delete state.tracking.other;
    save();
    assert.equal(sharedQuotaSource(cfg),null);
    rows.pop();
    state.labels={other:name};
    state.quotaLabels={other:quotaName};
    save();
    assert.equal(sharedQuotaSource(cfg),null);
  }
  delete state.labels;
  state.quotaLabels={other:'OWNER  PRIVATE'};
  save();
  assert.equal(sharedQuotaSource(cfg),null);
  // An explicit alias replaces the display name for helper matching only.
  state.labels={other:'Owner private'};
  state.quotaLabels={other:'Kimi Pro'};
  save();
  assert.deepEqual(sharedQuotaSource(cfg),source);
  state.labels.other='Kimi Pro';
  state.quotaLabels.other='Owner private';
  rows.push({id:'other',generation:'v4',name:'Owner private',quotaName:'Kimi Pro',models:[]});
  save();
  assert.deepEqual(sharedQuotaSource(cfg),source);
});

test('shared quota trims valid labels and rejects unsafe slash names before matching', t=>{
  const {state,row,rows,cfg,save,expected}=quotaFixture(t);
  state.tracking={kimi:'tracked'};
  for (const key of ['/tmp/private-file','GPT/../private-file','private-host.test/path',
    'GPT/Team2.0','GPT//Team','GPT/Team/','  Сбросы  ','\tGPT/Team',' '.repeat(72)+'A']) {
    row.quotaName=key;save();
    assert.equal(sharedQuotaSource(cfg),null,key);
  }
  row.quotaName='  GPT/Team 2.0  ';save();
  assert.deepEqual(sharedQuotaSource(cfg),{...expected,key:'GPT/Team 2.0'});
  rows[1].quotaName='gpt/team  2.0';save();
  assert.equal(sharedQuotaSource(cfg),null);
  delete rows[1].quotaName;
  row.name='/tmp/private-file';save();
  assert.equal(sharedQuotaSource(cfg),null);
  delete row.quotaName;
  row.name='  Kimi Pro  ';save();
  assert.deepEqual(sharedQuotaSource(cfg),{...expected,key:'Kimi Pro'});
});

test('shared quota reads one private snapshot and respects tracking, identity and fences', t=>{
  const {file,inventory,p,state,row,rows,cfg,save,expected}=quotaFixture(t);
  save();
  assert.deepEqual(sharedQuotaSource(cfg),expected);
  assert.equal(readFileSync(file,'utf8'),JSON.stringify(state));
  assert.equal(readFileSync(inventory,'utf8'),JSON.stringify(rows));
  for (const invalid of [undefined,{}, {models:{providers:{}}}]) assert.equal(sharedQuotaSource(invalid),null);
  for (const tracking of [{},{kimi:'hidden'},{kimi:'ignored'},{kimi:'stopped'}]) {
    state.tracking=tracking;save();
    assert.equal(sharedQuotaSource(cfg),null);
  }
  delete state.tracking;row.name='New plan';save();
  assert.equal(sharedQuotaSource(cfg),null);
  state.tracking={kimi:'tracked',other:'hidden'};save();
  assert.deepEqual(sharedQuotaSource(cfg),expected);
  delete row.name;save();
  assert.equal(sharedQuotaSource(cfg),null);
  row.name='New plan';
  p.generation=row.generation=3;save();
  assert.equal(sharedQuotaSource(cfg),null);
  p.generation=row.generation='v3';
  for (const key of ['Other','','  ','Kimi\nOther','**Kimi**','Сбросы','Осталось лимитов',17]) {
    row.quotaName=key;save();
    assert.equal(sharedQuotaSource(cfg),null);
  }
  row.quotaName='Kimi';
  for (const fence of ['blocked','switching','removing']) {
    state[fence]=true;save();
    assert.equal(sharedQuotaSource(cfg),null);
    delete state[fence];
  }
  save();
  writeFileSync(file+'.lock','',{mode:0o600});
  assert.equal(sharedQuotaSource(cfg),null);
  assert.equal(profileFor('hestia',cfg).route,p.route);
  rmSync(file+'.lock');
  assert.deepEqual(sharedQuotaSource(cfg),expected);
  chmodSync(inventory,0o644);
  assert.equal(sharedQuotaSource(cfg),null);
});

test('outgoing projection omits unrelated history and denies tools on incomplete media',async()=>{
  const image={type:'input_image',image_url:'data:image/png;base64,fixture'};
  const body={input:[{role:'user',content:[image]}, {role:'user',content:[image]},
    {role:'user',content:[{type:'input_text',text:'runtime context'}]},
    {type:'function_call_output',output:[image,{type:'input_text',text:'kept'}]}],tools:[{}]};
  const project = handoff => profileOptions({pantheonPhotoHandoff:handoff,pantheonImages:[{mimeType:'image/png',data:'fixture'}]},'zeus',{},{}).onPayload(structuredClone(body));
  const ok=await project({photoUnavailable:false,readOnly:false});
  assert.deepEqual(ok.input[0].content,[]);
  assert.deepEqual(ok.input[1].content,[image]);
  assert.deepEqual(ok.input[3].output,[{type:'input_text',text:'kept'}]);
  const missing=await project({photoUnavailable:true,readOnly:true});
  assert.deepEqual(missing.input[1].content,[]);
  assert.deepEqual(missing.tools,[]);
});

test('existing session and fork use the verified route, even with stale session overrides', t => {
  const dir = mkdtempSync(join(tmpdir(),'profiles-'));
  t.after(() => { delete process.env.PANTHEON_PROFILE_FILE; rmSync(dir,{recursive:true}); });
  const file = process.env.PANTHEON_PROFILE_FILE = join(dir,'profiles.json');
  const p = {connectionId:'team', generation:'v1', model:'gpt-6.3-astra', route:'pantheon-team-astra',provider:'cliproxy-gpt',effort:'high'};
  const state = {version:1, revision:1, profiles:{zeus:p,main:p,seneca:p}};
  const save = () => writeFileSync(file, JSON.stringify(state), {mode:0o600});
  const inventory = (generation) => writeFileSync(join(dir,'connections.json'), JSON.stringify([
    {id:'team',generation,models:[{...p,tools:true,images:true,efforts:['high']}]}
  ]), {mode:0o600});
  inventory('v1');
  save();
  const model = {id:p.route,provider:p.provider,api:'openai-responses',input:['text','image'],reasoning:true};
  const cfg = {agents:{entries:{zeus:{},main:{},seneca:{}}}, models:{providers:{[p.provider]:{api:model.api,models:[model]}}}};
  for (const agentId of ['main','zeus','seneca',undefined]) {
    const run = pinRun({agentId,sessionKey:`agent:${agentId ?? 'zeus'}:main`,model:'other',thinkLevel:'low'},cfg);
    assert.equal(run.model,p.route);
    assert.equal(run.thinkLevel,'high');
    assert.equal(run.provider,p.provider);
    assert.deepEqual(run.fallbacksOverride,[]);
  }
  assert.equal(profileFor('u_123',cfg),undefined);
  const profile = profileFor('zeus',cfg);
  const body = {model:p.route,reasoning:{effort:'high'}};
  verifyAttempt(profile, model, body);
  inventory('v2');
  assert.throws(()=>pinRun({agentId:'zeus'},cfg));
  assert.throws(()=>verifyAttempt(profile,model,body));
  inventory('v1');
  state.switching=true; save();
  assert.throws(()=>pinRun({agentId:'zeus'},cfg));
  delete state.switching; save();
  for(const request of [{...body,model:'other'}, {...body,reasoning:{effort:'low'}}])
    assert.throws(()=>verifyAttempt(profile, model, request));
  state.revision++; save();
  assert.throws(()=>verifyAttempt(profile, model, body));
  delete state.profiles.main; save();
  assert.throws(()=>profileFor('zeus',cfg));
  state.profiles.main=p; save(); chmodSync(file,0o644);
  assert.throws(()=>profileFor('zeus',cfg));
});
