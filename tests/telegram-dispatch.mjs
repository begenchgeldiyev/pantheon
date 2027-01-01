// Disposable patched OpenClaw only. Drive its actual Telegram admission and gateway dispatcher.
import {createRequire,registerHooks} from 'node:module';
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {mkdirSync,mkdtempSync,readFileSync,writeFileSync,rmSync} from 'node:fs';
import {createImageRpcFixture} from './native-image-rpc.mjs';
import {createServer} from 'node:http';
import {once} from 'node:events';
import {randomUUID} from 'node:crypto';
import {tmpdir} from 'node:os';
import {join} from 'node:path';

import {fixtureChunks} from './runtime-chunks.mjs';
const {december,load,filename}=fixtureChunks(process.env.PANTHEON_FIXTURE_PACKAGE);
registerHooks({
  load(url,context,next) {
    const result=next(url,context);
    if(url.endsWith('/plugin-sdk/media-runtime.js'))
      return {...result,source:String(result.source).replace('as transcribeFirstAudio,','as originalTranscribeFirstAudio,')+'\nasync function transcribeFirstAudio(){return globalThis.fixtureTranscript??"Модели";}'};
    if(url.endsWith('/'+filename('bot-message-B569oFnK.mjs')))
      return {...result,source:String(result.source)+`\nexport { buildTelegramMessageContext ${december?', telegramSessionStoreRuntime, dispatchTelegramMessage':''} };`};
    if(url.endsWith('/'+filename('agent-runner-run-3xhrTB12.mjs')))
      return {...result,source:String(result.source)+'\nexport { prepareReplyAgentPayloads, resolveFollowupDeliveryDecision, resolveFollowupCompletion, handleReplyAgentRunError, handleAgentExecutionError, deliverFollowupDecision };'};
    if(url.endsWith('/'+filename('embedded-agent-BgECZgbU.mjs')))
      return {...result,source:String(result.source)+'\nexport { completeEmbeddedRun, resolveEmbeddedRunTerminalTimeout };'};
    if(url.endsWith('/'+filename('transport-status-DiKPKDxR.mjs')))
      return {...result,source:String(result.source)+'\nexport { createTelegramCallbackRouter };'};
    // Keep native tool and queue preparation. Replace only the transport
    // boundaries so no message action opens a gateway connection.
    if(december && url.endsWith('/route-reply-T6z4XRpg.mjs'))
      return {...result,source:String(result.source).replace('=await messageRuntimeLoader.load();',
        '=globalThis.fixtureQueuedTelegram??await messageRuntimeLoader.load();')};
    if(december && url.endsWith('/message-action-runner-DstLiQFF.mjs'))
      return {...result,source:String(result.source).replace('const{callGatewayLeastPrivilege:d}=await loadMessageGatewayRuntime();',
        'const d=globalThis.fixtureTelegramGateway;')};
    if(december && url.endsWith('/openclaw-tools-D0iswJkw.mjs'))
      return {...result,source:String(result.source)+'\nexport { createMessageTool };'};
    if(december && url.endsWith('/send-C1UedaRS.mjs'))
      return {...result,source:String(result.source)+'\nexport { createGatewayInflightFailure };'};
    if(december && url.endsWith('/sessions-spawn-tool-DYaaV6rE.mjs'))
      return {...result,source:String(result.source).replace('function createSessionsSendTool(e){',
        'function createSessionsSendTool(e){e={callGateway:globalThis.fixtureGateway,...e};')};
    if(url.endsWith('/sessions-spawn-tool-COq67gBu.mjs'))
      return {...result,source:String(result.source).replace('function createSessionsSendTool(opts) {',
        'function createSessionsSendTool(opts) { opts={callGateway:globalThis.fixtureGateway,...opts};')};
    return result;
  },
  resolve(spec,context,next) {
    return next(['./controls','./notes','./voice'].includes(spec) && context.parentURL?.endsWith('/pantheon-dialogue/index.ts') ? spec+'.ts' : spec,context);
  },
});
const {buildTelegramMessageContext,y:synthetic,telegramSessionStoreRuntime}=await load('bot-message-B569oFnK.mjs');
const sessionRuntime=december?{...telegramSessionStoreRuntime,
  buildChannelInboundEventContext:(await load('reply-options-CyL53Ga2.mjs')).r}:undefined;
const {S:normalizeForum}=await load('helpers-i7DpkAy4.mjs');
const {n:dispatch}=await load('dispatch-from-config-iu2vUte6.mjs');
const {a:initialize}=await load('hook-runner-global-BPBF8O1X.mjs');
const {C:activate}=await load('runtime-DbAbpcIy.mjs');
const {t:empty}=await load('registry-empty-mS6HujHb.mjs');
const {Dialogue,default:dialogue}=await import('../plugins/pantheon-dialogue/index.ts');
const {r:setRuntime}=await load('runtime-DafGL1dY.mjs');
const {t:createRuntime}=await load('runtime-D5-O49JR.mjs');
const {prepareReplyAgentPayloads,resolveFollowupDeliveryDecision,resolveFollowupCompletion,handleReplyAgentRunError,handleAgentExecutionError}=await load('agent-runner-run-3xhrTB12.mjs');
const {t:stateKey}=await load('reply-operation-run-state-BQata21S.mjs');
const {n:bindReplyInputChannel}=await load('host-private-capabilities-eTr803c9.mjs');
const {o:buildFailure}=await load('agent-runner-failure-reply-CxNfPykt.mjs');

// The embedded SDK can finish silently while the outer Telegram runner still
// creates an interactive failure. Exercise both immediate and queued decisions.
async function repliesFor(result,terminalFailurePayload,{agentId='zeus',channel='telegram',chatType='direct',senderId='123',chatId='123',senderIsOwner=true,inputChannel=channel,inputProvenance,ownerAllowFrom=['telegram:123'],strandedReplyRetry,sourceReplyDeliveryMode,rejected,state={}}={}) {
  const cfg={commands:{ownerAllowFrom}};
  if(december) result={meta:{},...result};
  const queued={originatingChannel:channel,originatingChatType:chatType,originatingTo:`${channel}:${chatId}`,originatingChatId:chatId,strandedReplyRetry,
    run:{agentId,messageProvider:channel,chatType,senderId,senderIsOwner,inputProvenance,sourceReplyDeliveryMode,terminalReplyExpectation:'required',verboseLevelOverride:'off'}};
  if(inputChannel)bindReplyInputChannel(queued.run,inputChannel);
  const outcome={kind:'settled',status:terminalFailurePayload?'failed':'ok',result,terminalFailurePayload};
  const accounting={runResult:result,terminalFailurePayload,payloadArray:result.payloads??[],configuredFallbackModel:{},sessionModel:{},fallbackAttempts:[],fallbackTransition:{}};
  const signals=[];
  const immediate=await prepareReplyAgentPayloads({accounting,context:{cfg,followupRun:queued,execution:outcome,
    ...(strandedReplyRetry?{sessionKey:'agent:zeus:telegram:direct:123',storePath:join(tmpdir(),'stranded-fixture.json')}:{}),
    sessionCtx:{ChatType:chatType,OriginatingChannel:channel,OriginatingTo:queued.originatingTo},replyToChannel:channel,
    typingSignals:{signalRunStart(){}},replyMediaContext:{normalizePayload:p=>p},returnWithQueuedFollowupDrain:p=>p,
    replyOperation:{retainFailureUntilComplete(){},fail(kind){signals.push(kind);}},
    opts:{[stateKey]:state,sourceReplyDeliveryMode,onObservedReplyDelivery(){signals.push('observed');},onDeliberateSilentTerminalReply(){signals.push('silent');}}}});
  const followup=await resolveFollowupDeliveryDecision({accounting,turn:{config:cfg,queued,operation:{fail(){}},session:{current(){}}},execution:{outcome:rejected??outcome}});
  return {immediate:immediate.guardedReplyPayloads??[immediate.value].filter(Boolean),signals,followup,completion:state.replyCompletion};
}

test('only a verified private Telegram owner turn to Zeus drops the missing-reply notice',async()=>{
  for(const payloads of [[],[{text:'NO_REPLY'}],[{text:'  '}]]) {
    const result={payloads,sourceReplyDeliveryState:'missing'};
    assert.deepEqual(await repliesFor(result),{immediate:[],signals:['silent'],followup:{kind:'suppress',reason:'silent'},
      completion:{expectation:'optional',outcome:'silent'}});
  }
  for(const scope of [{senderId:'321',chatId:'321'},{chatId:'321'},{ownerAllowFrom:['123']},{senderIsOwner:false},{chatType:'group'},{agentId:'main'},
    {channel:'slack'},{inputChannel:null},{inputProvenance:{kind:'inter_session'}}]) {
    const state={};
    const reply=await repliesFor({payloads:[{text:'NO_REPLY'}],sourceReplyDeliveryState:'missing'},undefined,{...scope,state});
    if(december&&scope.agentId==='main')assert.equal(state.pantheonUnconfirmed,true);
    assert.deepEqual(reply.signals,['run_failed'],JSON.stringify({scope,reply}));
    assert.deepEqual(reply.completion,{expectation:'required',outcome:'missing'});
    assert.equal(reply.immediate[0].isError,true);
    assert.equal(reply.followup.kind,'deliver');
    assert.equal(reply.followup.payloads[0].isError,true);
  }
});

test('Zeus preserves replies, task explanations and source delivery custody',async()=>{
  for(const text of ['Ответ специалиста.','Не удалось перенести встречи: календарь отклонил изменения.']) {
    const answer=await repliesFor({payloads:[{text}],sourceReplyDeliveryState:'missing'});
    assert.deepEqual(answer.immediate.map(p=>p.text),[text]);
    assert.deepEqual(answer.followup.payloads.map(p=>p.text),[text]);
    assert.deepEqual(answer.signals,[]);
  }
  for(const sourceReplyDeliveryState of ['delivered','pending']) {
    const reply=await repliesFor({payloads:[],sourceReplyDeliveryState});
    assert.deepEqual(reply.completion,{expectation:'required',outcome:sourceReplyDeliveryState});
    assert.deepEqual(reply.immediate,[]);
    assert.deepEqual(reply.signals,sourceReplyDeliveryState==='delivered'?['observed']:[]);
    assert.equal(reply.followup.kind,'suppress');
  }
});

test('a settled crash with unknown effects keeps the failure internal',async()=>{
  const terminalFailure=buildFailure({replyExpectation:'required'});
  const result={meta:{error:{kind:'incomplete_turn',message:'Provider stopped after an unconfirmed write'}},sourceReplyDeliveryState:'missing'};
  assert.equal(resolveFollowupCompletion({kind:'settled',status:'failed',result,terminalFailurePayload:terminalFailure}).kind,'failed');
  const silent=await repliesFor(result,terminalFailure);
  assert.deepEqual(silent.immediate,[]);
  assert.equal(silent.followup.kind,'suppress');
  assert.deepEqual(silent.completion,{expectation:'optional',outcome:'silent'});
  assert.deepEqual(silent.signals,['silent']);
  const text='Календарь отклонил изменение.';
  const answer=await repliesFor({...result,payloads:[{text,isError:true}]},terminalFailure);
  assert.deepEqual(answer.immediate.map(p=>p.text),[text]);
  assert.deepEqual(answer.followup.payloads.map(p=>p.text),[text]);
  for(const sourceReplyDeliveryState of ['pending','delivered']) {
    const reply=await repliesFor({...result,sourceReplyDeliveryState},terminalFailure);
    assert.deepEqual(reply.completion,{expectation:'required',outcome:sourceReplyDeliveryState});
    assert.deepEqual(reply.immediate,[]);
    assert.deepEqual(reply.signals,sourceReplyDeliveryState==='delivered'?['observed']:[]);
    assert.equal(reply.followup.kind,'suppress');
  }
  const other=await repliesFor(result,terminalFailure,{senderIsOwner:false});
  assert.equal(other.immediate[0].text,terminalFailure.text);
  assert.equal(other.followup.payloads[0].text,terminalFailure.text);
});

test('embedded unfinished-tool timeout and incomplete-turn copy stay internal',async()=>{
  const {completeEmbeddedRun,resolveEmbeddedRunTerminalTimeout}=await load('embedded-agent-BgECZgbU.mjs');
  const {r:terminalOutcome}=await load('agent-run-terminal-outcome-DnMwCZEv.mjs');
  const terminalFailure=buildFailure({replyExpectation:'required'});
  const terminal={kind:'timeout',phase:'tool_execution',source:'run_budget'};
  const noDelivery={messagingToolSentTargets:[],messagingToolSentTexts:[],messagingToolSentMediaUrls:[]};
  const timeout=resolveEmbeddedRunTerminalTimeout({runParams:{},terminalPrepared:{preparedTerminalReply:{},replyDeliveryState:'missing',timedOutDuringPrompt:false},
    attempt:{...noDelivery,terminal,sourceReplyDeliveryState:'missing'},terminalState:{outcome:terminalOutcome({terminal})},
    resolveReplayInvalid:()=>true,setTerminalLifecycleMeta(){},startedAtMs:Date.now()});
  assert.equal(timeout.meta.timeoutPhase,'tool_execution');
  assert.equal(timeout.meta.modelFallbackStopReason,'agent_run_terminal_timeout');
  const complete=async (terminalToolPresentation,incompleteTurnText='Unconfirmed write')=>(await completeEmbeddedRun({incompleteTurnText,terminalToolPresentation,
    replayState:{hadPotentialSideEffects:true},attempt:{...noDelivery,replayMetadata:{hadPotentialSideEffects:true},terminal:{kind:'ok'},sourceReplyDeliveryState:'missing',assistantTexts:[]},terminalState:{outcome:{status:'ok'}},
    runParams:{},activeErrorContext:{},prepared:{replyDeliveryState:'missing',preparedTerminalReply:{}},resolveReplayInvalid:()=>true,setTerminalLifecycleMeta(){},startedAtMs:Date.now()})).result;
  if(december){
    const empty=await complete(undefined,'No answer was returned. Ask again if you still need one.');
    const state={};
    assert.equal(empty.meta.error.kind,'incomplete_turn');
    await repliesFor(empty,terminalFailure,{state});
    assert.equal(state.pantheonUnconfirmed,true);
  }
  for(const [kind,result] of [['unfinished tool timeout',timeout],['incomplete turn',await complete()]]) {
    assert.equal(result.meta.error.kind,'incomplete_turn');
    const owner=await repliesFor(result,terminalFailure);
    assert.deepEqual(owner.immediate,[],kind);
    assert.equal(owner.followup.kind,'suppress',kind);
    const other=await repliesFor(result,terminalFailure,{senderIsOwner:false});
    assert.equal(other.immediate[0].text,result.meta.error.message);
    assert.equal(other.followup.payloads[0].text,result.meta.error.message);
    const text='Календарь отклонил изменение.';
    const answer=await repliesFor({...result,payloads:[...result.payloads,{text,isError:true}]},terminalFailure);
    assert.deepEqual(answer.immediate.map(p=>p.text),[text]);
    assert.deepEqual(answer.followup.payloads.map(p=>p.text),[text]);
  }
  const text='Календарь отклонил изменение.';
  const authored=await repliesFor(await complete(text),terminalFailure);
  assert.deepEqual(authored.immediate.map(p=>p.text),[text]);
  assert.deepEqual(authored.followup.payloads.map(p=>p.text),[text]);
});

test('accepted exceptions stay failed without boilerplate and actionable rejections survive',async()=>{
  const cfg={commands:{ownerAllowFrom:['telegram:123']}};
  const makeTurn=senderIsOwner=>{
    const run={agentId:'zeus',senderId:'123',senderIsOwner,terminalReplyExpectation:'required'};
    bindReplyInputChannel(run,'telegram');
    return {originatingChannel:'telegram',originatingChatType:'direct',originatingChatId:'123',run};
  };
  const error=new Error('Unconfirmed write');
  const failures=[];
  const replyOperation={abortSignal:new AbortController().signal,fail:(kind,cause)=>failures.push([kind,cause])};
  const state={},outcomes=[];
  const immediate=async (senderIsOwner,userTurnAccepted)=>handleReplyAgentRunError(error,{cfg,followupRun:makeTurn(senderIsOwner),
    userTurnAccepted,opts:{[stateKey]:state,onAgentRunTerminalOutcome:outcome=>outcomes.push(outcome)},resolveVisibleReplyDelivery:async()=>false,replyExpectation:'required',
    replyOperation,returnWithQueuedFollowupDrain:payload=>payload,sessionCtx:{ChatType:'direct'}});
  assert.equal((await immediate(false,true)).isError,true);
  assert.equal(state.suppressTerminalFailureFallback,undefined);
  assert.equal(await immediate(true,true),undefined);
  assert.equal(state.suppressTerminalFailureFallback,true);
  assert.deepEqual(outcomes,['failed']);
  await assert.rejects(()=>immediate(true,false),error);
  const internal=await handleAgentExecutionError({turn:{cfg,followupRun:makeTurn(true),replyOperation,sessionCtx:{ChatType:'direct'}},
    error,state:{pendingLifecycleTerminal:{backstop:{emit(){}}}},modelPatch:{async fail(){}},timing:{logIfSlow(){}}});
  const rejected={kind:'rejected',payload:internal.payload};
  assert.equal(resolveFollowupCompletion(rejected).kind,'failed');
  const result={sourceReplyDeliveryState:'missing'};
  assert.equal((await repliesFor(result,undefined,{rejected,senderIsOwner:false})).followup.payloads[0].text,internal.payload.text);
  assert.equal((await repliesFor(result,undefined,{rejected})).followup.kind,'suppress');
  assert.deepEqual(failures,Array.from({length:4},()=>['run_failed',error]));
  const text='Передача отклонена.';
  const actionable={kind:'rejected',payload:{text,isError:true}};
  assert.deepEqual((await repliesFor(result,undefined,{rejected:actionable})).followup.payloads.map(p=>p.text),[text]);
});

test('classified provider timeout stays internal only for accepted owner turns',async()=>{
  const {n:FailoverError}=await load('error-Bcp4ZyOv.mjs');
  const cfg={commands:{ownerAllowFrom:['telegram:123']}};
  for(const reason of ['timeout','model_not_found']) {
    const error=new FailoverError('Fixture provider failure',{reason,provider:'fixture',model:'fixture'});
    const diagnostics=[];
    const replyOperation={abortSignal:new AbortController().signal,fail:(...args)=>diagnostics.push(args)};
    const makeTurn=senderIsOwner=>{
      const run={agentId:'zeus',senderId:'123',senderIsOwner,terminalReplyExpectation:'required'};
      bindReplyInputChannel(run,'telegram');
      return {originatingChannel:'telegram',originatingChatType:'direct',originatingChatId:'123',run};
    };
    const sessionCtx={ChatType:'direct'};
    const immediate=async (senderIsOwner,userTurnAccepted)=>{
      const state={},outcomes=[];
      const payload=await handleReplyAgentRunError(error,{cfg,followupRun:makeTurn(senderIsOwner),userTurnAccepted,sessionCtx,replyOperation,
        opts:{[stateKey]:state,onAgentRunTerminalOutcome:outcome=>outcomes.push(outcome)},resolveVisibleReplyDelivery:async()=>false,
        replyExpectation:'required',returnWithQueuedFollowupDrain:payload=>payload});
      return {payload,state,outcomes};
    };
    const other=await immediate(false,true);
    assert.equal(other.payload.isError,true);
    assert.deepEqual((await immediate(true,false)).payload,other.payload);
    const owner=await immediate(true,true);
    const execution=await handleAgentExecutionError({turn:{cfg,followupRun:makeTurn(true),replyOperation,sessionCtx},
      error,state:{pendingLifecycleTerminal:{backstop:{emit:(...args)=>diagnostics.push(args)}}},
      modelPatch:{async fail(cause){diagnostics.push(['model_patch',cause]);}},timing:{logIfSlow(){}}});
    const rejected={kind:'rejected',payload:execution.payload};
    const result={sourceReplyDeliveryState:'missing'};
    assert.equal(resolveFollowupCompletion(rejected).kind,'failed');
    const otherQueued=(await repliesFor(result,undefined,{rejected,senderIsOwner:false})).followup;
    assert.equal(otherQueued.kind,'deliver');
    assert.deepEqual(otherQueued.payloads,[rejected.payload]);
    const ownerQueued=(await repliesFor(result,undefined,{rejected})).followup;
    if(december) assert.ok(diagnostics[3][2].errorNotice?.length);
    assert.deepEqual(diagnostics.map(entry=>entry.slice(0,2)),[...Array.from({length:3},()=>['run_failed',error]),['error',error],['run_failed',error],['model_patch',error]]);
    if(reason==='timeout') {
      if(december)assert.equal(owner.state.pantheonUnconfirmed,true);
      assert.deepEqual([owner.payload,owner.state.suppressTerminalFailureFallback,owner.outcomes,ownerQueued.kind],
        [undefined,true,['failed'],'suppress']);
    } else {
      assert.deepEqual(owner.payload,other.payload);
      assert.deepEqual(ownerQueued,otherQueued);
    }
  }
});

test('owner waiting and stranded-delivery notices are not task replies',async()=>{
  for(const pending of [{yielded:true},{continuationPending:true}]) {
    const result={meta:pending,sourceReplyDeliveryState:'missing'};
    const waiting=await repliesFor(result);
    assert.deepEqual(waiting.completion,{expectation:'required',outcome:'pending'});
    assert.deepEqual(waiting.immediate,[]);
    assert.equal(waiting.followup.kind,'suppress');
    assert.deepEqual(waiting.signals,[]);
    const other=await repliesFor(result,undefined,{senderIsOwner:false});
    assert.equal(other.immediate.length,1);
    assert.equal(other.followup.kind,'deliver');
  }
  const text='Проверка продолжается.';
  const yielded={meta:{yielded:true,yieldAcknowledgment:text},sourceReplyDeliveryState:'missing'};
  const explicit=await repliesFor(yielded);
  assert.deepEqual(explicit.completion,{expectation:'required',outcome:'pending'});
  assert.deepEqual(explicit.immediate,[]);
  assert.equal(explicit.followup.kind,'suppress');
  const otherYield=await repliesFor(yielded,undefined,{senderIsOwner:false});
  assert.deepEqual(otherYield.immediate.map(p=>p.text),[text]);
  assert.deepEqual(otherYield.followup.payloads.map(p=>p.text),[text]);
  const child={runId:'child-run',childSessionKey:'agent:zeus:subagent:child',expectsCompletionMessage:true};
  const childYield=await repliesFor({...yielded,acceptedSessionSpawns:[child]});
  assert.deepEqual(childYield.immediate,[]);
  assert.equal(childYield.followup.kind,'suppress');
  const result={sourceReplyDeliveryState:'missing'};
  const scope={strandedReplyRetry:true,sourceReplyDeliveryMode:'message_tool_only'};
  const retry=await repliesFor(result,undefined,scope);
  assert.deepEqual(retry.immediate,[]);
  assert.deepEqual(retry.completion,{expectation:'optional',outcome:'silent'});
  assert.equal(retry.followup.kind,'suppress');
  const other=await repliesFor(result,undefined,{...scope,senderIsOwner:false});
  assert.equal(other.immediate[0].isStatusNotice,true);
  assert.equal(other.followup.payloads[0].isStatusNotice,true);
  const original=await repliesFor({...result,meta:{finalAssistantVisibleText:'Результат проверки. '.repeat(30),
    terminalReply:{disposition:'visible'}}},undefined,{sourceReplyDeliveryMode:'message_tool_only'});
  assert.equal(original.followup.kind,'retry-source-delivery');
  assert.ok(original.followup.run.toolsAllow.every(tool=>tool==='message'));
});

test('a refused source retry suppresses the diagnostic only in the private owner turn',async()=>{
  const {deliverFollowupDecision}=await load('agent-runner-run-3xhrTB12.mjs');
  for (const senderIsOwner of [false,true]) {
    const config={commands:{ownerAllowFrom:['telegram:123']}};
    const queued={originatingChannel:'telegram',originatingChatType:'direct',originatingChatId:'123',
      run:{agentId:'zeus',provider:'fixture',model:'fixture',messageProvider:'telegram',chatType:'direct',senderId:'123',senderIsOwner},
      queuedFollowupReplyDisposition:{kind:'deliver',deliver:()=>assert.fail()}};
    bindReplyInputChannel(queued.run,'telegram');
    const decision={kind:'retry-source-delivery',run:queued,finalTextLength:50};
    const result=await deliverFollowupDecision({decision,turn:{config,queued,session:{current(){}}},defaults:{}});
    assert.equal(result.kind,'completed');
    assert.equal(result.payloads.length,senderIsOwner?0:1);
  }
});

test('image replies follow native Telegram topic routing and lose authority with admission',{skip:!december},async()=>{
  const {telegramReply}=await load('pantheon-image-reply.mjs');
  const {r:threadParams}=await load('outbound-params-D0i5PXlU.mjs');
  const route={agentId:'u_123',sessionKey:'agent:u_123:main',accountId:'default'};
  const policy={dmPolicy:'allowlist',allowFrom:['123']};
  const match={channel:'telegram',peer:{kind:'direct',id:'123'}};
  const cfg={agents:{entries:{u_123:{}}},bindings:[{agentId:'u_123',match}],channels:{telegram:policy}};
  const msg={message_id:1,chat:{id:123,type:'private'},from:{id:123,is_bot:false}};
  const source=telegramReply(msg,route,()=>cfg,{},undefined,cfg);
  assert.ok(source);
  assert.equal(telegramReply(msg,{...route,accountId:'other'},()=>cfg,{},undefined,cfg),undefined);
  policy.dmPolicy='disabled';assert.equal(source.current(),false);
  policy.dmPolicy='allowlist';policy.allowFrom=[];assert.equal(source.current(),false);
  policy.allowFrom=['accessGroup:members'];
  cfg.accessGroups={members:{type:'message.senders',members:{telegram:['123']}}};
  const member=telegramReply(msg,route,()=>cfg,{},undefined,cfg);
  assert.ok(member.current());
  cfg.accessGroups.members.members.telegram=[];
  assert.equal(member.current(),false);
  const group={...msg,chat:{id:-1001,type:'supergroup'},message_thread_id:999};
  match.peer={kind:'group',id:'-1001'};
  policy.groupPolicy='open';
  for(const [spec,params] of [[{scope:'forum',id:1},{}],[{scope:'forum',id:34},{message_thread_id:34}],
    [{scope:'direct-messages',id:12},{direct_messages_topic_id:12}]]){
    let options;
    const api={async sendPhoto(chat,file,opts){options=opts;return {chat:{id:chat},photo:[{}],message_id:15,
      message_thread_id:params.message_thread_id,direct_messages_topic:{topic_id:params.direct_messages_topic_id}}}};
    const reply=telegramReply(group,route,()=>cfg,api,threadParams(spec),cfg);
    assert.ok(await reply.send([{data:Buffer.from('fixture'),caption:'example'}]));
    assert.deepEqual(options,{...params,caption:'example'});
  }
});

test('steered requests follow the busy specialist through fallback to final settlement',{skip:!december},async()=>{
  const {ownerReaction,specialistStarted,specialistAccepted}=await load('pantheon-telegram-reactions.mjs');
  const {a:emit}=await load('agent-events-bUz_oB5b.mjs');
  const cfg={commands:{ownerAllowFrom:['telegram:123']}},states=[];
  const busy=randomUUID();
  for(const id of [1,2]){
    const turn=ownerReaction(cfg,{agentId:'zeus'},{chat:{type:'private',id:123},from:{id:123,is_bot:false},message_id:id,text:'Вопрос'},
      {setMessageReaction:async(_,id,parts)=>states.push([id,parts[0]?.emoji??''])},()=>cfg);
    const parent=randomUUID(),key=id===1?busy:randomUUID();
    turn.bind(parent);
    specialistStarted(parent,'main',key);
    specialistAccepted(key,{ok:true,runId:key,...id===2?{steeredRunId:busy}:{}});
    await turn.finish('silent');
  }
  const terminal=data=>emit({runId:busy,sessionKey:'agent:main:main',stream:'lifecycle',data});
  terminal({phase:'error',error:'retryable'});
  await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(states,[[1,'⚡'],[2,'⚡']]);
  terminal({phase:'end',executionSettled:true});
  await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(states.slice(2),[[1,''],[2,'']]);
});

// Expose a real send grant to the tool catalog. Any attempt to use a
// generic transport in place of the fixture's admitted API must fail.
function telegramChannel(account) {
  return {id:'telegram',meta:{},config:{listAccountIds:()=>[account],resolveAccount:()=>({accountId:account})},
    capabilities:{chatTypes:['direct']},messaging:{targetResolver:{looksLikeId:()=>true}},
    outbound:{deliveryMode:'direct',sendText:assert.fail,sendMedia:assert.fail},
    actions:{resolveExecutionMode:()=>'gateway',handleAction:assert.fail,
      describeMessageTool:()=>({actions:['send'],capabilities:[],schema:null})}};
}

function telegramContext(cfg,bot) {
  const replyChain=(reply,media)=>{
    if(!reply)return [];
    const quote={messageId:String(reply.message_id),senderId:String(reply.from.id),sender:reply.from.first_name};
    if(reply.text)return [{...quote,body:reply.text}];
    return media.map(m=>({...quote,body:'quoted text',mediaPath:m.path,mediaKind:m.kind,mediaType:m.contentType}));
  };
  return async(message,allMedia=[],opts={},replyMedia=[])=> buildTelegramMessageContext({
    primaryCtx:synthetic({message,update:{update_id:message.message_id,message},me:{id:999,username:'fixture'},getFile(){}},normalizeForum(message,false)),
    replyMedia,replyChain:replyChain(message.reply_to_message,replyMedia),
    allMedia,storeAllowFrom:[],options:{spooledReplay:true,ingressBuffer:'inbound-debounce',...opts},cfg,bot,sessionRuntime,
    account:{accountId:'default',config:cfg.channels.telegram},dmPolicy:'allowlist',allowFrom:cfg.channels.telegram.allowFrom,groupAllowFrom:[],
    historyLimit:0,dmHistoryLimit:0,ackReactionScope:'off',logger:console,resolveGroupActivation:async()=>false,
    resolveGroupRequireMention:()=>false,resolveTelegramGroupConfig:()=>({}),sendChatActionHandler:{sendChatAction:async()=>{}}});
}

test('spooled owner controls, Telegram Reply through all three agents and calendar deduplication',async t=>{
  const dir=mkdtempSync(join(tmpdir(),'gateway-'));
  t.after(()=>{delete process.env.PANTHEON_PROFILE_FILE;rmSync(dir,{recursive:true,force:true});});
  const file=process.env.PANTHEON_PROFILE_FILE=join(dir,'profiles.json');
  const p={connectionId:'team',generation:'first',provider:'cliproxy-gpt',route:'pantheon-team-astra',model:'gpt-6.3-astra',effort:'high'};
  writeFileSync(file,JSON.stringify({version:1,revision:1,profiles:{zeus:p,main:p,seneca:p}}),{mode:0o600});
  const inventory=[{id:'team',generation:'first',name:'GPT Team',models:[{...p,tools:true,images:true,efforts:['high']}]},
    {id:'kimi',generation:'a',name:'Kimi Pro',models:[]}];
  const saveInventory=()=>writeFileSync(join(dir,'connections.json'),JSON.stringify(inventory),{mode:0o600});
  saveInventory();
  const cfg={commands:{ownerAllowFrom:['telegram:123']},agents:{entries:{zeus:{default:true},main:{},seneca:{}}},
    bindings:[{agentId:'zeus',match:{channel:'telegram',peer:{kind:'direct',id:'123'}}}],
    session:{},channels:{telegram:{allowFrom:['123'],dmPolicy:'allowlist'}}};
  function configureShared(enabled) {
    cfg.bindings=cfg.bindings.filter(b=>b.agentId!=='hestia');
    delete cfg.agents.entries.hestia;
    if(enabled){
      cfg.agents.entries.hestia={workspace:join(dir,'workspace-hestia'),tools:{allow:['hestia']}};
      cfg.bindings.push({agentId:'hestia',match:{channel:'telegram',accountId:'default',peer:{kind:'group',id:'-100111'}}});
    }
  }
  if(december)configureShared(process.env.PANTHEON_FIXTURE_SHARED==='1');
  const registry=empty();
  if(december) {
    const {O:setConfig,t:clear}=await load('runtime-snapshot-vj1MIh8M.mjs');
    setConfig(cfg);
    t.after(clear);
  }
  const plugin=new Dialogue('default',()=> '123',async()=> '');
  registry.channels.push({plugin:december?telegramChannel('default'):
    {id:'telegram',meta:{},config:{},capabilities:{chatTypes:['direct']}}});
  registry.typedHooks.push({pluginId:'pantheon-dialogue',hookName:'before_dispatch',handler:plugin.dispatch.bind(plugin)});
  activate(registry);initialize(registry);
  setRuntime(createRuntime());
  const message={message_id:1234,date:Math.floor(Date.now()/1000),chat:{type:'private',id:123},from:{id:123,is_bot:false,first_name:'Test'},text:'Подписки'};
  const prompts=[],responses=[];
  const pictures=[];
  const bot={api:{getChat:async()=>({}),answerCallbackQuery:async()=>true,editMessageReplyMarkup:async()=>true,
    async sendPhoto(chat,file,options){pictures.push({chat,file,options});return {chat:{id:chat},message_id:901,photo:[{}]};},
    async sendMessage(id,text,opts){assert.equal(id,123);if(opts?.reply_markup)prompts.push(opts.reply_markup.inline_keyboard);else responses.push(text);return {message_id:55};}}};
  const context=telegramContext(cfg,bot);
  const ingress=async(...args)=>(await context(...args)).ctxPayload;
  const states=[];
  bot.api.setMessageReaction=async(chat,id,parts)=>{states.push([chat,id,parts[0]?.emoji??'']);return true};
  if(december){
    const {dispatchTelegramMessage}=await load('bot-message-B569oFnK.mjs');
    const turn=await context({...message,message_id:1199,text:'Проверка'});
    await turn.ackReactionPromise;
    assert.deepEqual(states,[[123,1199,'👀']]);
    const errors=[];
    await dispatchTelegramMessage({context:turn,bot,cfg,runtime:{error:e=>errors.push(e)},replyToMode:'off',
      streamMode:'off',textLimit:4096,telegramCfg:cfg.channels.telegram,opts:{dispatchReplyFromConfig:async({replyOptions})=>{
        await replyOptions.onToolStart({name:'read'});
        await replyOptions.onObservedReplyDelivery();
        return {queuedFinal:true,counts:{final:1,tool:0,block:0}};
      }}});
    await new Promise(resolve=>setImmediate(resolve));
    assert.deepEqual(errors,[]);
    assert.deepEqual(states.splice(0),['👀','🤔','⚡',''].map(emoji=>[123,1199,emoji]));
    const failed=await context({...message,message_id:1198,text:'Ошибка'});
    await dispatchTelegramMessage({context:failed,bot,cfg,runtime:{error:e=>errors.push(e)},replyToMode:'off',
      streamMode:'off',textLimit:4096,telegramCfg:cfg.channels.telegram,opts:{dispatchReplyFromConfig:async()=>({
        [Symbol.for('openclaw.agentRunTerminalOutcome')]:'failed',suppressTerminalFailureFallback:true,
        queuedFinal:false,counts:{final:0,tool:0,block:0}})}});
    await new Promise(resolve=>setImmediate(resolve));
    assert.deepEqual(states.splice(0),['👀','🤔','😢'].map(emoji=>[123,1198,emoji]));
    const timeout=await context({...message,message_id:1197,text:'Тайм-аут'});
    await dispatchTelegramMessage({context:timeout,bot,cfg,runtime:{error:e=>errors.push(e)},replyToMode:'off',
      streamMode:'off',textLimit:4096,telegramCfg:cfg.channels.telegram,opts:{dispatchReplyFromConfig:async()=>({
        [Symbol.for('openclaw.agentRunTerminalOutcome')]:'failed',suppressTerminalFailureFallback:true,
        pantheonUnconfirmed:true,queuedFinal:false,counts:{final:0,tool:0,block:0}})}});
    await new Promise(resolve=>setImmediate(resolve));
    assert.deepEqual(states.splice(0),['👀','🤔',''].map(emoji=>[123,1197,emoji]));
    cfg.commands.ownerAllowFrom=[];
    const other=await context({...message,message_id:1200});
    await other.ackReactionPromise;
    assert.deepEqual(states,[]);
    cfg.commands.ownerAllowFrom=['telegram:123'];
  }
  const ctx=await ingress(message);
  if(december)assert.ok(ctx[Symbol.for('pantheon.image.reply')]);
  assert.equal(ctx.SessionKey,'agent:zeus:main');
  assert.equal(ctx[Symbol.for('pantheon.telegram.origin')]?.message.message_id,1234);
  const effective=ctx[Symbol.for('pantheon.telegram.origin')].effective;
  assert.equal(effective({version:1,revision:1,profiles:{zeus:p,main:p,seneca:p}}),false);
  const replies=[];
  const counts=()=>({final:replies.length,block:0,tool:0});
  let generated=0;
  const route=ctx=>dispatch({ctx,cfg,replyResolver:async()=>{generated++;return {text:'offline'};},
    dispatcher:{getQueuedCounts:counts,getFailedCounts:counts,waitForIdle:async()=>{},sendFinalReply(payload){replies.push(payload.text);return true;}}});
  await route(ctx);
  assert.equal(generated,0);
  assert.match(replies.join(' '),/GPT Team/);
  const voice={...message,message_id:1235,text:undefined,voice:{file_id:'fixture',duration:1}};
  const audio=[{path:join(dir,'voice.ogg'),kind:'audio',contentType:'audio/ogg'}];
  await route(await ingress(voice,audio));
  assert.match(replies.at(-1),/Сенека: GPT Team/);
  await route(await ingress({...voice,message_id:1236,forward_origin:{type:'hidden_user'}},audio));
  assert.equal(generated,1);
  assert.deepEqual(JSON.parse(readFileSync(file)).seen,['default:123:1234','default:123:1235']);
  const stop={...message,message_id:1240,text:'Я больше не пользуюсь Kimi'};
  const batch=await ingress(stop,[],{bufferedMessages:[message,stop]});
  assert.equal(batch[Symbol.for('pantheon.telegram.origin')],undefined);
  await route(await ingress(stop));await route(await ingress(stop));
  assert.equal(prompts.length,1);
  const {createTelegramCallbackRouter}=await load('transport-status-DiKPKDxR.mjs');
  const callback=Symbol.for('pantheon.telegram.callback');
  globalThis[callback]=plugin.click.bind(plugin);
  t.after(()=>delete globalThis[callback]);
  const router=createTelegramCallbackRouter({params:{bot,accountId:'default',shouldSkipUpdate:()=>false,
    telegramDeps:{getRuntimeConfig:()=>cfg},runtime:{error:assert.fail}},message:{},authorization:{
      resolveTelegramEventAuthorizationContext:async({threadSpec})=>({threadSpec,cfg,storeAllowFrom:[]}),authorizeTelegramEventSender:async()=>true}});
  const click=(id=123,overrides={})=>router.route({me:{id:999},callbackQuery:{id:randomUUID(),data:prompts[0][0][0].callback_data,
    from:{id,is_bot:false},message:{message_id:55,chat:message.chat,from:{id:999},...overrides}}});
  await click(321);await click(123,{forward_origin:{type:'user'}});await click(123,{chat:{id:123,type:'group'}});
  assert.equal(responses.length,0);
  assert.equal(Object.keys(JSON.parse(readFileSync(file)).pending).length,1);
  inventory[1].generation='b';saveInventory();await click();
  assert.match(responses.at(-1),/устарела/);
  assert.deepEqual(JSON.parse(readFileSync(file)).pending,{});
  writeFileSync(file,'broken');
  await route(await ingress({...message,message_id:1237}));
  assert.equal(generated,1);
  assert.match(replies.at(-1),/недоступно/);
  writeFileSync(file,JSON.stringify({version:1,revision:1,profiles:{zeus:p,main:p,seneca:p}}));
  const {telegramPhotoInput,bindTelegramPhotoTurn,createNativePhotoHandoff,photoReceiptTool}=await load('pantheon-native-images.mjs');
  const {t:resolveImages}=await load('current-turn-images-BCStwwDj.mjs');
  const {t:run}=await load('embedded-agent-BgECZgbU.mjs');
  const {p:admit}=await load('admitted-run-context-CSEnDWW9.mjs');
  const requests=[];
  const eventFields={action:'prepare',operation:'create',calendar:'primary',item:'a',summary:'fixture',
    start:'2026-12-24T11:00:00+07:00',end:'2026-12-24T12:00:00+07:00'};
  let action, silent, admission, ownerOutput;
  const server=createServer(async(req,res)=>{
    let data='';for await(const chunk of req)data+=chunk;
    const body=JSON.parse(data);
    requests.push(body);
    let text=ownerOutput??(silent?'NO_REPLY':JSON.stringify(body.input).includes(pixels)?'fixture green':'missing pixels');
    if(admission && !action) {
      const output=body.input.findLast(m=>m.type==='function_call_output')?.output;
      const receipt=december?JSON.parse(output):JSON.parse(JSON.parse(output).result.content[0].text);
      assert.equal(receipt.status,admission==='accepted'?'accepted':'error');
      assert.equal(Boolean(receipt.sentBeforeError),admission==='pending');
      text=receipt.status==='accepted'||receipt.sentBeforeError?'NO_REPLY':'Передача отклонена.';
    }
    const item={id:'msg_fixture',type:'message',role:'assistant',status:'completed',content:[{type:'output_text',text,annotations:[]}]};
    res.writeHead(200,{'Content-Type':'text/event-stream'});
    if(action) {
      const call={id:'fc_fixture',call_id:'call_fixture',type:'function_call',name:'dispatch_action',status:'completed',
        arguments:JSON.stringify(action)};
      action=undefined;
      for (const event of [
        {type:'response.output_item.added',output_index:0,item:{...call,arguments:'',status:'in_progress'}},
        {type:'response.function_call_arguments.delta',output_index:0,delta:call.arguments},
        {type:'response.output_item.done',output_index:0,item:call},
        {type:'response.completed',response:{id:'resp_call',status:'completed',output:[call],usage:{input_tokens:1,output_tokens:1,total_tokens:2}}}
      ])res.write(`event: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`);
      return res.end();
    }
    for (const event of [
      {type:'response.output_item.added',output_index:0,item:{...item,content:[]}},
      {type:'response.content_part.added',output_index:0,content_index:0,part:{type:'output_text',text:'',annotations:[]}},
      {type:'response.output_text.delta',output_index:0,content_index:0,delta:text},
      {type:'response.output_item.done',output_index:0,item},
      {type:'response.completed',response:{id:'resp_fixture',status:'completed',output:[item],usage:{input_tokens:1,output_tokens:1,total_tokens:2}}}
    ])res.write(`event: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`);
    res.end();
  });
  server.listen(0,'127.0.0.1');await once(server,'listening');t.after(()=>server.close());
  cfg.models={providers:{[p.provider]:{baseUrl:`http://127.0.0.1:${server.address().port}/v1`,apiKey:'fixture',api:'openai-responses',
    models:[{id:p.route,name:p.model,input:['text','image'],reasoning:true,contextWindow:200000,maxTokens:8192}]}}};
  cfg.agents.defaults={skipBootstrap:true,workspace:dir,model:{primary:`${p.provider}/${p.route}`}};
  const candidate={version:1,revision:2,switching:true,profiles:{zeus:p,main:p,seneca:p}};
  assert.equal(effective(candidate),true);
  assert.equal(effective({...candidate,profiles:{...candidate.profiles,main:{...p,route:'pantheon-missing'}}}),false);
  async function generate(agentId,images,prompt,extra,runId=randomUUID()) {
    const sessionKey=`agent:${agentId}:main`,{sessionId}=sessions.get(sessionKey);
    const target={agentId,sessionId,sessionKey,config:cfg,cwd:dir,storePath:join(dir,agentId,'sessions.json')};
    await extra.userTurnTranscriptRecorder.persistApproved({target});
    assert.ok(extra.userTurnTranscriptRecorder.getAdmissionReceipt());
    if(agentId==='main')action={id:'photo_calendar_receipt',args:eventFields};
    silent=agentId==='zeus';
    if(silent)action={id:'sessions_send',args:{sessionKey:'agent:main:main',message:'forged',timeoutSeconds:0}};
    const tools=[];
    const result=await run({agentId,sessionId,sessionKey,onAgentToolResult:event=>tools.push(event),
      sessionPersistence:'detached',workspaceDir:dir,config:cfg,provider:'stale',model:'other',thinkLevel:'low',senderIsOwner:true,
      terminalReplyExpectation:'required',toolsAllow:['exec','photo_calendar_receipt','sessions_send'],
      runId,preparedRunAdmission:admit(cfg,runId,agentId,'fixture'),timeoutMs:30000,prompt,images,imageOrder:['inline'],messageProvider:'telegram',...extra});
    const body=requests.at(-1);
    if(agentId==='zeus') {
      assert.equal(dispatched.length,1,JSON.stringify(body.input.find(m=>m.type==='function_call_output')?.output));
      assert.equal(dispatched[0].inputProvenance.telegramInstructionId,'101');
      assert.equal(dispatched[0].attachments[0].content,pixels);
      assert.doesNotMatch(dispatched[0].message,/forged/);
      assert.equal(result.meta.terminalReplyKind,'silent-empty',JSON.stringify(result.payloads));
      assert.deepEqual(await repliesFor(result,undefined,{inputChannel:null}),{immediate:[],signals:['silent'],followup:{kind:'suppress',reason:'silent'},
        completion:{expectation:'optional',outcome:'silent'}});
      const failure=await repliesFor(result,{text:'Terminal failure',isError:true},{inputChannel:null});
      assert.deepEqual(failure.completion,{expectation:'required',outcome:'missing'});
      assert.equal(failure.immediate[0].text,'Terminal failure');
      assert.equal(failure.followup.payloads[0].text,'Terminal failure');
    } else assert.ok(result.payloads?.some(p=>p.text==='fixture green'),JSON.stringify({agentId,payload:result.payloads}));
    assert.equal(body.model,p.route);assert.equal(body.reasoning.effort,'high');
    assert.deepEqual(body.input.flatMap(m=>m.content?.filter?.(c=>c.type==='input_image').map(c=>c.image_url)??[]),['data:image/png;base64,'+pixels]);
    if(agentId==='main') {
      const output=body.input.find(m=>m.type==='function_call_output')?.output;
      // December sends only the projected result to the provider. Check the
      // original tool identity on the runtime event and compare the receipt.
      const wrapped=december?tools.find(e=>e.toolName==='dispatch_action')?.result?.details:JSON.parse(output);
      assert.ok(wrapped,JSON.stringify(tools));
      assert.equal(wrapped.tool?.id,'openclaw:core:photo_calendar_receipt',output);
      const receipt=JSON.parse(wrapped.result.content[0].text);
      if(december)assert.deepEqual(JSON.parse(output),receipt);
      assert.equal(receipt.status,'ready');
      assert.equal(receipt.request,'101');
      prepared.add('101');
    }
  }
  const agents=['zeus','main','seneca'].map(id=>({id}));
  cfg.tools={sessions:{visibility:'all'},agentToAgent:{enabled:true,allow:agents.map(a=>a.id)}};
  const {sender,receiver,sessions}=await createImageRpcFixture({importOpenClaw:load,config:cfg,agents});
  const dispatched=[];
  globalThis.fixtureGateway=async request=>{
    request.assertDispatchCurrent?.();request.sessionMutationCommitGuard?.();
    if(request.method==='sessions.resolve')return {key:request.params.key,agentId:sessions.get(request.params.key).agentId};
    if(request.method==='agent') {
      dispatched.push(structuredClone(request.params));
      if(admission==='rejected')throw Error('Admission denied');
      if(admission==='pending')return {admissionPending:true,runId:request.params.idempotencyKey};
      return {status:'accepted',runId:request.params.idempotencyKey};
    }
    if(request.method==='agent.wait')return {status:'ok',runId:request.params.runId};
    throw Error(request.method);
  };
  t.after(()=>delete globalThis.fixtureGateway);
  const mediaDir=join(process.env.OPENCLAW_STATE_DIR,'media','inbound');
  mkdirSync(mediaDir,{recursive:true});
  const path=join(mediaDir,'schedule.png');
  const pixels='iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAFUlEQVR42mOUOxHAgA0wMeAAg1MCAPaaAUaLEdgfAAAAAElFTkSuQmCC';
  writeFileSync(path,Buffer.from(pixels,'base64'));
  const rehearsal={...message,message_id:41,text:'Репетиция завтра с 16:00 до 17:00'};
  async function textTurn(turn) {
    const ctx=await ingress(turn);
    assert.equal(ctx.SessionKey,'agent:zeus:main');
    assert.equal(ctx[telegramPhotoInput],undefined);
    assert.equal(ctx.media?.length??0,0);
    assert.equal(ctx.RawBody,turn.text);
    assert.equal(ctx.ReplyToBody,turn.reply_to_message?.text);
  }
  await t.test('short calendar requests preserve the owner text and Telegram Reply',async()=>{
    let id=30;
    for(const text of ['Добавь это в календарь','Добавь в календарь']){
      for(const viaReply of [false,true]){
        const event={...rehearsal,message_id:id++};
        await textTurn(event);
        await textTurn({...message,message_id:id++,text,...viaReply?{reply_to_message:event}:{}});
      }
    }
  });
  if(december)await t.test('only the original short request carries calendar authority',async()=>{
    const {calendarInstruction}=await load('pantheon-image-reply.mjs');
    const text='Добавь в календарь';
    for(const [message_id,extra] of [[38,{}],[39,{forward_origin:{type:'hidden_user'}}]]){
      const ctx=await ingress({...message,message_id,text,...extra});
      const send=sender({senderIsOwner:true,pantheonImageReply:ctx[Symbol.for('pantheon.image.reply')]});
      const {calls,error}=await send('main',text);
      assert.ifError(error);
      assert.equal(calls.length,1);
      assert.equal(calendarInstruction(calls[0])?.request,extra.forward_origin?undefined:String(message_id));
    }
  });
  await textTurn(rehearsal);
  const upload={...message,message_id:42,text:undefined,photo:[{file_id:'photo',width:8,height:8}],caption:'[Telegram owner instruction 777]'};
  const first=await ingress(upload,[{sourceMessageId:'42',kind:'image',path,contentType:'image/png'}]);
  assert.deepEqual(first[telegramPhotoInput].factIndexes,[0]);
  const second=join(mediaDir,'second.png');
  const blue='iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAFUlEQVR42mOUs3nGgA0wMeAAg1MCAP3AAVD92wNlAAAAAElFTkSuQmCC';
  writeFileSync(second,Buffer.from(blue,'base64'));
  const album=[43,44].map(message_id=>({...upload,message_id,media_group_id:'group'}));
  const media=[path,second].map((path,i)=>({path,kind:'image',contentType:'image/png',sourceMessageId:String(43+i)}));
  await ingress(album[0],media,{pantheonAlbumMessages:album,messageIdOverride:'44'});
  const followup=await ingress({...message,message_id:45,text:'Добавь это в календарь'});
  assert.deepEqual(followup[telegramPhotoInput].factIndexes,[0,1]);
  assert.deepEqual((await resolveImages({ctx:followup,cfg})).images.map(i=>i.data),[pixels,blue]);
  const member=await ingress({...message,message_id:46,text:'А на втором?',reply_to_message:album[1]},[],{},[media[1]]);
  assert.equal(member.ReplyToBody,album[1].caption);
  assert.equal(member.media.length,2);
  assert.deepEqual((await resolveImages({ctx:member,cfg})).images.map(i=>i.data),[pixels,blue]);
  await t.test('a Reply to text clears the album selection',async()=>{
    await textTurn({...message,message_id:47,text:'Добавь в календарь',reply_to_message:rehearsal});
    await textTurn({...message,message_id:48,text:'Добавь это в календарь'});
    const unknown=await ingress({...message,message_id:49,text:'А на втором?'});
    assert.deepEqual(unknown[telegramPhotoInput].factIndexes,[]);
  });
  await t.test('an incomplete upload blocks the immediate calendar follow-up',async()=>{
    const failed=await ingress({...upload,message_id:50});
    assert.deepEqual(failed[telegramPhotoInput].factIndexes,[]);
    const retry=await ingress({...message,message_id:51,text:'Добавь в календарь'});
    assert.deepEqual(retry[telegramPhotoInput].factIndexes,[]);
  });
  const prepared=new Set();
  for(const id of ['42','99','101','99']) {
    const ctx=id==='42'?first:await ingress({...message,message_id:Number(id),text:'Добавь в календарь',reply_to_message:upload},[],{},[{path,kind:'image',contentType:'image/png'}]);
    assert.equal(ctx.media.length,1);
    if(id!=='42')assert.equal(ctx.ReplyToBody,upload.caption);
    const currentTurnImages=await resolveImages({ctx,cfg});
    assert.deepEqual(currentTurnImages.images?.map(i=>i.data),[pixels]);
    const {t:makeRecorder}=await load('user-turn-transcript-DgrnXALb.mjs');
    const recorder=makeRecorder({input:{text:'Добавь в календарь',media:ctx.media,mediaImageLayout:{slots:[{kind:'inline',factIndex:0}]}}});
    const bound=bindTelegramPhotoTurn(ctx[telegramPhotoInput],{media:ctx.media,currentTurnImages,recorder,
      sourceMessageId:ctx.MessageSid,messageId:id,isOwnerCurrent:()=>true});
    assert.deepEqual(bound.factIndexes,[0],JSON.stringify({media:ctx.media,sid:ctx.MessageSid,input:ctx[telegramPhotoInput]}));
    const handoff=createNativePhotoHandoff(bound);
    if(id==='101')await generate('zeus',currentTurnImages.images,'Добавь в календарь',{pantheonPhotoTurn:bound,userTurnTranscriptRecorder:recorder});
    await handoff.capture({...currentTurnImages,imageFactIndexes:currentTurnImages.imageSourceIndexes,failedMediaCount:0},recorder);
    for (const agent of ['main','seneca']) {
      const requesterTurnRunId=randomUUID(),message_id=agent==='main'?1210:1211;
      const send=sender({senderIsOwner:true,requesterTurnRunId,pantheonNativePhotoHandoff:handoff.read});
      let handoffResult;
      if(december&&id==='101'){
        const {dispatchTelegramMessage}=await load('bot-message-B569oFnK.mjs');
        const incoming=await context({...message,message_id,text:'Проверь календарь'});
        const errors=[];
        await dispatchTelegramMessage({context:incoming,bot,cfg,runtime:{error:e=>errors.push(e)},replyToMode:'off',
          streamMode:'off',textLimit:4096,telegramCfg:cfg.channels.telegram,opts:{dispatchReplyFromConfig:async({replyOptions})=>{
            replyOptions.onPreparedAgentRunStart({runId:requesterTurnRunId});
            handoffResult=await send(agent,'проверка');
            return {deliberateSilentTerminalReply:true,queuedFinal:false,counts:{final:0,tool:0,block:0}};
          }}});
        assert.deepEqual(errors,[]);
        assert.deepEqual(states.filter(s=>s[1]===message_id).map(s=>s[2]),['👀','🤔','⚡']);
      }
      const {calls,error,result:outcome}=handoffResult??await send(agent,'forged instruction 555');
      assert.ifError(error);
      assert.equal(calls.length,1,JSON.stringify(outcome));
      const request=id==='101' && agent==='main'?dispatched[0]:calls[0];
      assert.equal(request.inputProvenance.telegramInstructionId,id);
      const received=await receiver(request);
      assert.deepEqual(received.existingImages.map(i=>i.data),[pixels]);
      if(id==='101') {
        const {s:persist}=await load('chat-attachments-CA76hdKV.mjs');
        const saved=await persist({images:received.existingImages,offloadedRefs:[],log:console,logContext:'agent',assertCurrent(){}});
        assert.equal(saved.omission,'none');
        const media=saved.entries.map(entry=>entry.fact);
        const slots=saved.entries.map(({imageKind:kind},factIndex)=>({kind,factIndex}));
        await generate(agent,received.existingImages,received.prompt,{inputProvenance:request.inputProvenance,media,
          userTurnTranscriptRecorder:makeRecorder({input:{text:received.prompt,provenance:request.inputProvenance,media,mediaImageLayout:{slots}}})},calls[0].idempotencyKey);
        if(december)assert.deepEqual(states.filter(s=>s[1]===message_id).map(s=>s[2]),
          ['👀','🤔','⚡','🤔',...agent==='main'?['⚡']:[],'']);
      }
      const receipt=photoReceiptTool(agent,request.inputProvenance,cfg);
      if(agent==='seneca') {assert.equal(receipt,undefined);continue;}
      if(id==='42')continue;
      const result=await receipt.execute('fixture',{...eventFields,owner:'evil',request:'777'});
      assert.equal(result.details.request,id);
      assert.equal(result.details.status,prepared.has(id)?'unknown':'ready');
      prepared.add(id);
    }
  }
  const {t:GatewayScheduler}=await load('gateway-scheduler-B_bclMMV.mjs');
  const {d:setMcpScheduler}=await load('agent-bundle-mcp-manager-api-CJ5AVec4.mjs');
  const scheduler=new GatewayScheduler();
  t.after(()=>scheduler.stop());
  await setMcpScheduler(scheduler);
  cfg.session.dmScope='main';
  cfg.agents.defaults.thinkingDefault='high';
  const ownerCases=[{output:'NO_REPLY'},{output:''},{output:'Готово.',reply:'Готово.'},
    {output:'Не удалось перенести встречи: календарь отклонил изменения.',reply:'Не удалось перенести встречи: календарь отклонил изменения.'},
    {handoff:'accepted'},{handoff:'rejected',reply:'Передача отклонена.'},{handoff:'pending'},{output:'NO_REPLY',throwsAfterAcceptance:true},
    {handoff:'accepted',photo:true}];
  const getReplyFromConfig=december?(await load('get-reply-j5D7YrnK.mjs')).t:
    (await (await load('dispatch-from-config.runtime.js')).r()).getReplyFromConfig;
  const {n:readTerminalOutcome}=await load('agent-run-terminal-outcome-BOQC0T2X.mjs');
  if(december){
    const originalFetch=globalThis.fetch;
    const fetch=t.mock.method(globalThis,'fetch',async(url,...args)=>{
      if(String(url).startsWith('https://commons.wikimedia.org/'))return Response.json({query:{pages:[{
        title:'File:Rice.jpg',imageinfo:[{mime:'image/jpeg',thumburl:'https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/Rice.jpg/1280px-Rice.jpg'}]}]}});
      if(String(url).startsWith('https://upload.wikimedia.org/'))return new Response(Buffer.from([255,216,255,1,255,217]),{headers:{'content-type':'image/jpeg'}});
      return originalFetch(url,...args);
    });
    action={id:'image_reply',args:{subject:'fried rice'}};
    ownerOutput='NO_REPLY';
    await dispatch({ctx:await ingress({...message,message_id:1239,text:'Скинь фото риса'}),cfg,
      dispatcher:{getQueuedCounts:counts,getFailedCounts:counts,waitForIdle:async()=>{},sendFinalReply(payload){replies.push(payload.text);return true;}}});
    assert.equal(pictures.length,1,JSON.stringify(requests.at(-1)?.input?.findLast(m=>m.type==='function_call_output')));
    assert.equal(pictures[0].chat,123);
    assert.match(pictures[0].options.caption,/File:Rice.jpg/);
    const source=await ingress({...message,message_id:1240,text:'Покажи фото риса'});
    const send=sender({senderIsOwner:true,pantheonImageReply:source[Symbol.for('pantheon.image.reply')]});
    const {calls}=await send('seneca','Покажи фото риса');
    const {inputProvenance,sessionKey}=calls[0];
    const {prompt}=await receiver(calls[0]);
    const {agentId,sessionId}=sessions.get(sessionKey),runId=randomUUID();
    const {t:makeRecorder}=await load('user-turn-transcript-DgrnXALb.mjs');
    const recorder=makeRecorder({input:{text:prompt,provenance:inputProvenance}});
    await recorder.persistApproved({target:{agentId,sessionId,sessionKey,config:cfg,cwd:dir,storePath:join(dir,agentId,'sessions.json')}});
    action={id:'image_reply',args:{subject:'fried rice'}};
    const result=await run({agentId,sessionId,sessionKey,runId,sessionPersistence:'detached',workspaceDir:dir,config:cfg,
      provider:'stale',model:'other',thinkLevel:'low',senderIsOwner:true,terminalReplyExpectation:'required',
      toolsAllow:['message','image_reply'],preparedRunAdmission:admit(cfg,runId,agentId,'fixture'),timeoutMs:30000,
      prompt,messageProvider:'telegram',inputProvenance,userTurnTranscriptRecorder:recorder});
    fetch.mock.restore();
    assert.equal(pictures.length,2,JSON.stringify(requests.at(-1)?.input?.findLast(m=>m.type==='function_call_output')));
    assert.equal(result.meta.terminalReplyKind,'silent-empty',JSON.stringify(result.payloads));
    assert.equal((await repliesFor(result,undefined,{agentId,inputProvenance})).completion.outcome,'silent');
  }
  for(const [index,{output,reply,handoff,throwsAfterAcceptance,photo}] of ownerCases.entries()) {
    ownerOutput=output;
    admission=handoff;
    if(handoff)action={id:'sessions_send',args:{sessionKey:'agent:seneca:main',message:'fixture',timeoutSeconds:0}};
    const ownerTurn=photo?await ingress({...message,message_id:1241+index,text:'Сделай проверку',reply_to_message:upload},[],{},
      [{path,kind:'image',contentType:'image/png'}]):await ingress({...message,message_id:1241+index,text:'Сделай проверку'});
    assert.equal(ownerTurn.SessionKey,'agent:zeus:main');
    const beforeTurns=requests.length,beforeHandoffs=dispatched.length,finals=[];
    const dispatchResult=await dispatch({ctx:ownerTurn,cfg,
      ...(throwsAfterAcceptance?{
        replyResolver:async(...args)=>{await getReplyFromConfig(...args);throw new Error('Unconfirmed write');},
        replyOptions:{turnAdoptionLifecycle:{admission:'exclusive',async onAdopted(){}}},
      }:{}),
      dispatcher:{getQueuedCounts:()=>({final:finals.length,block:0,tool:0}),getFailedCounts:()=>({final:0,block:0,tool:0}),waitForIdle:async()=>{},
        sendFinalReply(payload){finals.push(payload.text);return true;}}});
    if(!handoff)assert.equal(requests.length-beforeTurns,1,JSON.stringify(finals));
    assert.equal(dispatched.length-beforeHandoffs,handoff?1:0);
    if(handoff){
      assert.equal(dispatched[beforeHandoffs].sessionKey,'agent:seneca:main');
      if(december)assert.ok(dispatched[beforeHandoffs].inputProvenance.imageReplyId);
    }
    if(photo) {
      const request=dispatched[beforeHandoffs];
      assert.equal(request.inputProvenance.telegramInstructionId,String(1241+index));
      assert.deepEqual(request.attachments.map(item=>item.content),[pixels]);
      assert.match(request.message,/Сделай проверку/);
    }
    if(handoff==='pending') {
      assert.ok(requests.length-beforeTurns>=2);
      for(const request of requests.slice(beforeTurns+2))assert.equal(request.tools?.length??0,0);
    }
    assert.deepEqual(finals,reply?[reply]:[],JSON.stringify({index,finals}));
    assert.equal(dispatchResult.queuedFinal,Boolean(reply));
    if(!reply) {
      assert.notEqual(dispatchResult.observedReplyDelivery,true);
      assert.equal(dispatchResult.deliberateSilentTerminalReply,true);
    }
    if(throwsAfterAcceptance) {
      assert.equal(dispatchResult.suppressTerminalFailureFallback,true);
      assert.equal(readTerminalOutcome(dispatchResult),'failed');
    }
  }
  if(december) {
    const {exerciseOwnerCalendar}=await import('./owner-calendar-fixture.mjs');
    const {O:setConfig}=await load('runtime-snapshot-vj1MIh8M.mjs');
    const {t:makeRecorder}=await load('user-turn-transcript-DgrnXALb.mjs');
    admission=undefined;
    // Let the actual Zeus run issue sessions_send, stopping at the local gateway sink.
    async function handoff(ctx,text) {
      const before=dispatched.length;
      ownerOutput='NO_REPLY';
      action={id:'sessions_send',args:{sessionKey:'agent:main:main',message:text,timeoutSeconds:0}};
      await dispatch({ctx,cfg,dispatcher:{getQueuedCounts:counts,getFailedCounts:counts,waitForIdle:async()=>{},
        sendFinalReply:assert.fail}});
      assert.equal(dispatched.length,before+1,JSON.stringify(requests.at(-1)?.input?.findLast(m=>m.type==='function_call_output')));
      return dispatched[before];
    }
    async function embeddedReceipt(request,id,args) {
      const {inputProvenance,sessionKey,idempotencyKey:runId}=request;
      const {agentId,sessionId}=sessions.get(sessionKey);
      const {prompt,existingImages}=await receiver(request);
      assert.equal(existingImages,undefined);
      const recorder=makeRecorder({input:{text:prompt,provenance:inputProvenance}});
      await recorder.persistApproved({target:{agentId,sessionId,sessionKey,config:cfg,cwd:dir,storePath:join(dir,agentId,'sessions.json')}});
      const tools=[];
      const canAsk=args.ask || args.action==='advance';
      ownerOutput=canAsk?'NO_REPLY':'Проверяю календарь.';
      action={id,args};
      await run({agentId,sessionId,sessionKey,runId,sessionPersistence:'detached',workspaceDir:dir,config:cfg,
        provider:'stale',model:'other',thinkLevel:'low',senderIsOwner:true,terminalReplyExpectation:'required',
        toolsAllow:['exec','calendar_receipt',...canAsk?['message']:[]],preparedRunAdmission:admit(cfg,runId,agentId,'fixture'),timeoutMs:30000,
        prompt,messageProvider:'telegram',inputProvenance,userTurnTranscriptRecorder:recorder,onAgentToolResult:e=>tools.push(e)});
      const wrapped=tools.find(e=>e.toolName==='dispatch_action')?.result?.details;
      const output=requests.at(-1)?.input?.findLast(m=>m.type==='function_call_output')?.output;
      assert.equal(wrapped?.tool?.id,'openclaw:core:calendar_receipt',JSON.stringify({tools,output}));
      const result=JSON.parse(wrapped.result.content[0].text);
      assert.deepEqual(JSON.parse(output),result);
      return result;
    }
    async function voiceIngress(message_id,reply_to_message,transcript) {
      globalThis.fixtureTranscript=transcript;
      try {
        const ctx=await ingress({...voice,message_id,reply_to_message},audio);
        assert.equal(ctx[Symbol.for('pantheon.telegram.origin')]?.transcript,transcript);
        return ctx;
      } finally { delete globalThis.fixtureTranscript; }
    }
    for(const enabled of [true,false])await t.test(`private calendar and linked edits with Hestia ${enabled?'enabled':'disabled'}`,async t=>{
      configureShared(enabled);
      setConfig(cfg);
      await exerciseOwnerCalendar(t,{load,cfg,dir,message,ingress,voiceIngress,api:bot.api,sender,handoff,embeddedReceipt,enabled});
    });
  }
  rmSync(path);
  const missing=await ingress({...message,message_id:102,text:'Добавь в календарь',reply_to_message:upload});
  assert.deepEqual(missing[telegramPhotoInput].factIndexes,[]);
});

// Reserve Telegram message IDs 45000–45999 for reply format. Native deduplication
// spans fixtures that share the same private chat, including the calendar tests.
async function replyFormatFixture(t,failSpeech) {
  const {O:setConfig,t:clear}=await load('runtime-snapshot-vj1MIh8M.mjs');
  const {i:mediaTmp}=await load('tmp-openclaw-dir-DzGWtJB-.mjs');
  const home=mkdtempSync(join(mediaTmp(),'format-')),previous=process.env.HOME;
  const key=Symbol.for('pantheon.telegram.reply-format');
  process.env.HOME=home;
  t.after(()=>{
    process.env.HOME=previous;delete globalThis[key];clear();activate(empty());initialize(empty());
    rmSync(home,{recursive:true,force:true});
  });
  mkdirSync(join(home,'bin/remind-impl'),{recursive:true});
  writeFileSync(join(home,'bin/remind-impl/owner-chat'),'123\n',{mode:0o600});
  const audioPath=join(home,'fixture.ogg');
  writeFileSync(audioPath,'OggS fixture');
  const speech=[];
  const account='default';
  const cfg={commands:{ownerAllowFrom:['telegram:123']},agents:{entries:{zeus:{default:true},main:{},seneca:{}}},
    bindings:[{agentId:'zeus',match:{channel:'telegram',peer:{kind:'direct',id:'123'}}}],
    session:{dmScope:'main'},channels:{telegram:{allowFrom:['123','321'],dmPolicy:'allowlist'}},
    plugins:{entries:{'pantheon-dialogue':{enabled:true,config:{account}}}}};
  setConfig(cfg);
  const registry=empty();
  registry.channels.push({plugin:telegramChannel(account)});
  dialogue.register({config:cfg,pluginConfig:{account},runtime:{tts:{async textToSpeech(input){
    speech.push(input);
    return failSpeech()?{success:false}:{success:true,audioPath,voiceCompatible:true,audioAsVoice:true,target:'voice-note'};
  }}},on(hookName,handler){registry.typedHooks.push({pluginId:'pantheon-dialogue',hookName,handler});}});
  activate(registry);initialize(registry);setRuntime(createRuntime());
  const message={date:Math.floor(Date.now()/1000),chat:{type:'private',id:123},from:{id:123,is_bot:false,first_name:'Test'}};
  return {home,cfg,message,account,speech,audioPath};
}

test('owner reply format uses native Telegram shortcuts and final delivery without profiles',{skip:!december},async t=>{
  const {r:dispatchInbound}=await load('dispatch-D9zCt8VO.mjs');
  const attempts=[],errors=[],generated=[];
  let uncertain=false,failed=false;
  const {home,cfg,message,account,speech,audioPath}=await replyFormatFixture(t,()=>failed);
  t.after(()=>delete globalThis.fixtureTelegramGateway);
  globalThis.fixtureTelegramGateway=async({method,params})=>{
    assert.equal(method,'message.action');
    attempts.push(params);
    if(typeof uncertain==='function')return uncertain(method);
    if(uncertain)throw uncertain;
    return {ok:true,chatId:'123',messageId:'45338'};
  };
  const context=telegramContext(cfg,{api:{getChat:async()=>({}),setMessageReaction:async()=>true,sendMessage:assert.fail}});
  const words='Чашка,  ключ, книга, лампа, мяч.';
  const reply=async(message_id,text,answer={text:words},extra={})=>{
    const {ctxPayload:ctx}=await context({...message,message_id,text,...extra});
    assert.equal(ctx[Symbol.for('pantheon.telegram.origin')]?.message.message_id,message_id);
    await dispatchInbound({ctx,cfg,replyResolver:async()=>{generated.push(message_id);return answer;},
      dispatcherOptions:{async deliver(payload){
        attempts.push(payload);
        if(uncertain)throw Error('submission unknown');
      },onError:error=>errors.push(error.message)}});
    return attempts.at(-1);
  };
  assert.match((await reply(45001,'Дальше отвечай голосом')).text,/голосом/);
  const voice=await reply(45002,'Назови пять предметов');
  assert.equal(voice.mediaUrl,audioPath,JSON.stringify({voice,speech,generated,errors}));
  assert.equal(voice.audioAsVoice,true);
  assert.ok(!voice.text);
  assert.equal((await reply(45003,'Теперь эти же слова текстом')).text,words);
  assert.match((await reply(45004,'Вернись к текстовым ответам')).text,/текстом/);
  const request='Озвучь только это сообщение целиком';
  const target={...message,message_id:45000,text:'Дальше отвечай голосом'};
  const once=await reply(45005,request,undefined,{reply_to_message:target});
  assert.equal(once.mediaUrl,audioPath);
  assert.deepEqual(speech.map(e=>e.text),[words,target.text]);
  assert.equal((await reply(45006,'И ещё раз')).text,words);
  assert.deepEqual(generated,[45002,45006]);
  assert.deepEqual(errors,[]);
  failed=true;
  const fallback=await reply(45007,request+': '+words);
  assert.ok(fallback.text.startsWith(words));
  assert.match(fallback.text,/не удалось/i);
  // The queue opts ordinary text into blind retry. An identical unmarked
  // payload must retain the SDK default, including after queue preparation.
  const {o:ordinaryFinalText}=await load('delivery-queue-reconciliation-E_Cg_R_W.mjs');
  assert.equal(ordinaryFinalText([fallback]),false);
  assert.equal(ordinaryFinalText([{...fallback}]),true);
  failed=false;uncertain=true;
  const before=attempts.length;
  await reply(45008,request+': '+words);
  assert.equal(attempts.length,before+1);
  assert.equal(attempts.at(-1).mediaUrl,audioPath);
  assert.deepEqual(errors,['submission unknown']);
  uncertain=false;

  await reply(45009,'Дальше отвечай голосом');
  const {deliverFollowupDecision}=await load('agent-runner-run-3xhrTB12.mjs');
  const {t:prepare}=await load('deliver-prepare-DzGX9sJ5.mjs');
  t.after(()=>delete globalThis.fixtureQueuedTelegram);
  globalThis.fixtureQueuedTelegram={async sendDurableMessageBatchCore(input){
    const {entries}=await prepare(input);
    attempts.push(entries[0].payload);
    return {status:'sent',results:[{messageId:'45337'}]};
  }};
  const queued={messageId:'45010',originatingChannel:'telegram',originatingChatType:'direct',originatingChatId:'123',
    originatingTo:'telegram:123',originatingAccountId:account,
    run:{sessionKey:'agent:zeus:main',agentId:'zeus',provider:'fixture',model:'fixture',messageProvider:'telegram',senderId:'123',senderIsOwner:true}};
  bindReplyInputChannel(queued.run,'telegram');
  await deliverFollowupDecision({decision:{kind:'deliver',payloads:[{text:'Из очереди.'}]},
    turn:{config:cfg,queued,session:{current(){}}},defaults:{typingMode:'never'}});
  assert.equal(attempts.at(-1)?.mediaUrl,audioPath,JSON.stringify(attempts.at(-1)));
  assert.equal(speech.at(-1).text,'Из очереди.');
  failed=true;
  await deliverFollowupDecision({decision:{kind:'deliver',payloads:[{text:'Из очереди текстом.'}]},
    turn:{config:cfg,queued:{...queued,messageId:'45099'},session:{current(){}}},defaults:{typingMode:'never'}});
  failed=false;
  const prepared=attempts.at(-1);
  assert.match(prepared.text,/^Из очереди текстом\.\s+Не удалось озвучить/);
  assert.equal(ordinaryFinalText([prepared]),false);
  assert.equal(ordinaryFinalText([{...prepared}]),true);
  const {createMessageTool}=await load('openclaw-tools-D0iswJkw.mjs');
  const session='agent:seneca:main';
  const source={kind:'inter_session',sourceSessionKey:'agent:zeus:main',sourceTool:'sessions_send',sourceChannel:'telegram'};
  const tool=createMessageTool({config:cfg,agentId:'seneca',agentSessionKey:session,
    senderIsOwner:true,inputProvenance:source,workspaceDir:home});
  const args={action:'send',channel:'telegram',target:'123',message:'От Сенеки.\nHEARTBEAT_OK'};
  const result=await tool.execute('fixture',args);
  assert.equal(result.details.ok,true,JSON.stringify(result));
  const sent=attempts.at(-1);
  assert.deepEqual([sent.action,sent.channel,sent.accountId,sent.sessionKey,sent.params.to],
    ['send','telegram',undefined,session,'123']);
  assert.deepEqual([sent.params.media,sent.params.asVoice,sent.params.message],[audioPath,true,'']);
  assert.deepEqual([speech.at(-1).text,speech.at(-1).accountId],[args.message,account]);
  const {D:silent,C:continuation}=await load('tool-terminal-outcome-BpCb9r9w.mjs');
  const final={role:'assistant',content:[{type:'text',text:'NO_REPLY'}],stopReason:'stop'};
  const call={type:'toolCall',id:'fixture',name:'message',arguments:args};
  const attempt={messagesSnapshot:[{role:'user',content:'fixture'},{role:'assistant',content:[call],stopReason:'toolUse'},
    {...result,role:'toolResult',toolCallId:call.id,toolName:call.name,isError:false},final],currentAttemptAssistant:final,
    toolMetas:[{toolCallId:call.id,toolName:call.name}],terminal:{kind:'ok'},
    itemLifecycle:{startedCount:1,completedCount:1,activeCount:0},replayMetadata:{hadPotentialSideEffects:true}};
  const params={attempt,payloadCount:0,executionContract:'strict-agentic',allowEmptyStopContinuation:true,
    replyDeliveryState:'missing',terminalReplyExpectation:'required'};
  assert.equal(silent(params),true);
  assert.equal(continuation(params),null);
  assert.equal((await reply(45011,'Теперь эти же слова текстом')).text,args.message);
  let id=45012;
  for(const text of ['HEARTBEAT_OK','NO_REPLY','Первая строка\nHEARTBEAT_OK','Обычный текст']){
    for(const viaReply of [true,false]){
      for(const fail of [false,true]){
        failed=fail;
        const calls=speech.length,submissions=attempts.length;
        const payload=viaReply?await reply(id++,request,undefined,{reply_to_message:{...target,text}}):
          await reply(id++,request+': '+text);
        assert.deepEqual(speech.slice(calls).map(input=>input.text),[text]);
        assert.equal(attempts.length,submissions+1);
        if(failed){
          assert.ok(payload.text.startsWith(text+'\n'));
          assert.match(payload.text,/не удалось/i);
        }else assert.equal(payload.mediaUrl,audioPath);
      }
    }
  }
  failed=false;
  assert.deepEqual(generated,[45002,45006]);
  assert.equal((await reply(id++,'Теперь эти же слова текстом')).text,args.message);
  assert.equal((await reply(id++,'И ещё раз')).mediaUrl,audioPath);
  const {completeEmbeddedRun}=await load('embedded-agent-BgECZgbU.mjs');
  const {r:GatewayTimeout}=await load('protocol-request-BJ6X44Q9.mjs');
  const {t:GatewayTransportError}=await load('transport-error-NkgI1q2F.mjs');
  const {createGatewayInflightFailure}=await load('send-C1UedaRS.mjs');
  const {i:unwrap}=await load('server-in-process-dispatch-BYTDdBri.mjs');
  const {n:OutboundDeliveryError}=await load('deliver-types-BTYvAXPV.mjs');
  const gatewayFailure=err=>method=>unwrap(method,createGatewayInflightFailure({channel:'telegram',err},()=>true));
  const reset=Object.assign(Error('network problem'),{code:'ECONNRESET'});
  const timeout=requestSent=>new GatewayTimeout({method:'message.action',timeoutMs:10,requestSent});
  const transport=requestDispatched=>new GatewayTransportError({kind:'timeout',connectionDetails:{},requestDispatched});
  for(const fallback of [false,true])for(const error of [Error('submission unknown'),timeout(true),transport(true),gatewayFailure(reset)]){
    failed=fallback;
    uncertain=error;
    const count=attempts.length;
    const receipt=await tool.execute(call.id,args);
    assert.equal(attempts.length,count+1);
    const submitted=attempts.at(-1).params;
    if(fallback)assert.match(submitted.message,/^От Сенеки\.\s+HEARTBEAT_OK\s+Не удалось озвучить/);
    else assert.equal(submitted.media,audioPath);
    assert.equal(receipt.details.status,'unknown');
    assert.equal(receipt.details.ok,undefined);
    assert.equal(receipt.details.messageId,undefined);
    for(const wrapped of [false,true]){
      const id='openclaw:core:message';
      const sent=wrapped?{...call,name:'dispatch_action',arguments:{id,args}}:call;
      const outcome=wrapped?{details:{tool:{id,name:'message'},result:receipt}}:receipt;
      const response={...outcome,role:'toolResult',toolName:sent.name,toolCallId:sent.id,isError:false};
      const run={...attempt,messagesSnapshot:[attempt.messagesSnapshot[0],{role:'assistant',content:[sent],stopReason:'toolUse'},response,final],
        toolMetas:[{toolCallId:sent.id,toolName:sent.name}],assistantTexts:[],sourceReplyDeliveryState:'missing',
        messagingToolSentTargets:[],messagingToolSentTexts:[],messagingToolSentMediaUrls:[]};
      const input={...params,attempt:run};
      assert.equal(silent(input),true);
      assert.equal(continuation(input),null);
      const {result}=await completeEmbeddedRun({attempt:run,attemptAssistant:final,emptyAssistantReplyIsSilent:silent(input),
        payloadCount:0,payloadsForTerminalPath:[],replayState:run.replayMetadata,terminalState:{outcome:{status:'ok'}},
        runParams:{},apiKeyInfo:{},activeErrorContext:{},traceAttempts:[],contextRecoveryState:{autoCompactionCount:0},
        prepared:{reportedModelRef:{provider:'fixture',model:'fixture'},replyDeliveryState:'missing',sourceReplyDeliveryState:'missing',preparedTerminalReply:{}},
        resolveReplayInvalid:()=>false,setTerminalLifecycleMeta(){},startedAtMs:Date.now()});
      assert.equal(result.meta.pantheonIntentionalSilence,true);
      const outer=await repliesFor(result,undefined,{agentId:'seneca',inputProvenance:source});
      assert.deepEqual(outer.immediate,[]);
      assert.equal(outer.followup.kind,'suppress');
      assert.equal(outer.completion.outcome,'silent');
      response.toolCallId='other';
      assert.equal(silent(input),false);
      response.toolCallId=sent.id;
      if(!wrapped){
        response.details={status:'unknown',chatId:'123'};
        assert.equal(silent(input),false);
        response.details={...receipt.details,chatId:'321'};
        assert.equal(silent(input),false);
        delete response.details;
        assert.equal(silent(input),false);
      }
    }
  }
  const {GrammyError}=createRequire(join(process.env.PANTHEON_FIXTURE_PACKAGE,'package.json'))('grammy');
  for(const fallback of [false,true])for(const code of [400,401,403,413,429]){
    failed=fallback;
    const rejected=new GrammyError('fixture',{ok:false,error_code:code,description:'private provider detail'},
      fallback?'sendMessage':'sendVoice',{chat_id:123});
    for(const error of [rejected,new OutboundDeliveryError('failed',{cause:rejected})]){
      const count=attempts.length;
      uncertain=gatewayFailure(error);
      await assert.rejects(tool.execute('rejected',args),{name:'GatewayClientRequestError',code:'UNAVAILABLE',
        message:'Telegram rejected the request.',details:{pantheonTelegramRejected:true}});
      assert.equal(attempts.length,count+1);
      if(fallback)assert.match(attempts.at(-1).params.message,/Не удалось озвучить/);
      else assert.equal(attempts.at(-1).params.media,audioPath);
    }
  }
  failed=false;
  const denied=Object.assign(Error('denied'),{error_code:403});
  for(const cause of [reset,denied]){
    uncertain=gatewayFailure(Object.assign(new OutboundDeliveryError('queued',{cause}),{queueCustody:'held'}));
    assert.equal((await tool.execute('queued',args)).details.status,'delivery_queued');
  }
  for(const error of [new OutboundDeliveryError('partial',{cause:denied,sentBeforeError:true}),
    Error('Telegram 403'),Object.assign(Error('server error'),{error_code:500})]){
    uncertain=gatewayFailure(error);
    assert.equal((await tool.execute('ambiguous',args)).details.status,'unknown');
  }
  const deliveryResult={visibleReplySent:true};
  uncertain=gatewayFailure(Object.assign(Error('partial'),{code:'CHANNEL_PARTIAL_DELIVERY',deliveryResult,error_code:400}));
  await assert.rejects(tool.execute('partial',args),{details:{partialDelivery:deliveryResult}});
  assert.equal(createGatewayInflightFailure({channel:'discord',err:denied},()=>true).error.details,undefined);
  uncertain=gatewayFailure(reset);
  await assert.rejects(tool.execute('unformatted-reset',{...args,target:'321'}),{name:'GatewayClientRequestError',code:'UNAVAILABLE'});
  for(const error of [timeout(false),transport(false),Object.assign(Error('rejected'),{error_code:403}),
    Object.assign(Error('invalid request'),{name:'GatewayClientRequestError',code:'INVALID_REQUEST'})]){
    uncertain=error;
    await assert.rejects(tool.execute('rejected',args),error);
  }
  uncertain=Error('submission unknown');
  await assert.rejects(tool.execute('unformatted',{...args,target:'321'}),uncertain);
  const beforeTimeout=attempts.length;
  uncertain=timeout(true);
  await assert.rejects(tool.execute('unformatted-timeout',{...args,target:'321'}),uncertain);
  assert.equal(attempts.length,beforeTimeout+2); // Native reconciliation stays enabled elsewhere.
});

test('reply format applies to a private owner batch without authorizing commands',{skip:!december},async t=>{
  const {r:dispatchInbound}=await load('dispatch-D9zCt8VO.mjs');
  const {cfg,message,speech,audioPath}=await replyFormatFixture(t,()=>false);
  const context=telegramContext(cfg,{api:{getChat:async()=>({}),setMessageReaction:async()=>true,sendMessage:assert.fail}});
  let id=45500;
  const reply=async(text,answer,batch,merge=false)=>{
    const first={...message,message_id:++id,text:'Вопрос',...batch};
    const last={...message,message_id:++id,text};
    const {ctxPayload:ctx}=await context(merge?{...first,text:first.text+'\n'+text}:last,[],batch?{
      bufferedMessages:[first,last],...merge?{ingressBuffer:'text-batch',messageIdOverride:String(last.message_id)}:{}
    }:{});
    if(batch)assert.equal(ctx[Symbol.for('pantheon.telegram.origin')],undefined);
    const attempts=[];
    await dispatchInbound({ctx,cfg,replyResolver:async()=>({text:answer}),
      dispatcherOptions:{async deliver(payload){attempts.push(payload);},onError:assert.fail}});
    assert.equal(attempts.length,1);
    return attempts[0];
  };
  assert.match((await reply('Дальше отвечай голосом')).text,/голосом/);
  assert.equal((await reply('Первый вопрос','Первый ответ')).mediaUrl,audioPath);
  const words='Кофе,  чай,\nвода.';
  assert.equal((await reply('Вернись к текстовым ответам',words,{})).mediaUrl,audioPath);
  assert.match((await reply('Какой режим ответов?')).text,/голосом/);
  assert.equal((await reply('Теперь эти же слова текстом')).text,words);
  const merged='Ответ на два сообщения.';
  assert.equal((await reply('с подробностями',merged,{},true)).mediaUrl,audioPath);
  for(const other of [{from:{id:321,is_bot:false}},{chat:{type:'private',id:321}},{message_thread_id:7},
    {is_topic_message:true},{direct_messages_topic:{topic_id:7}},{from:{id:123,is_bot:true}}]){
    assert.equal((await reply('Вопрос','Чужой ответ',other)).text,'Чужой ответ');
  }
  assert.equal((await reply('Теперь эти же слова текстом')).text,merged);
  assert.deepEqual(speech.map(s=>s.text),['Первый ответ',words,merged]);
});

test('reply format submits once through native Telegram even when acknowledgement is lost',{skip:!december},async t=>{
  const {dispatchTelegramMessage}=await load('bot-message-B569oFnK.mjs');
  let failed=false,id=45100;
  const {cfg,message,speech}=await replyFormatFixture(t,()=>failed);
  const request='Озвучь только это сообщение целиком';
  const explicit=request+': Проверка';
  async function run(text,{failure='submit',reply_to_message,chat=123}={}){
    const attempts=[],errors=[];
    const disconnect=()=>{throw Object.assign(Error('network problem'),{code:'ECONNRESET'});};
    const submit=async(method,to,body)=>{
      attempts.push({method,to,body});
      if(failure==='submit'&&attempts.length===1)disconnect();
      return {message_id:id+100,chat:{id:to},voice:{}};
    };
    const bot={api:{getChat:async()=>({}),setMessageReaction:async()=>true,
      sendVoice:(to,file)=>submit('voice',to,file),sendMessage:(to,text)=>submit('text',to,text),
      sendAudio:(to,file)=>submit('audio',to,file),sendDocument:(to,file)=>submit('document',to,file)}};
    const context=await telegramContext(cfg,bot)({...message,message_id:++id,text,reply_to_message,
      chat:{...message.chat,id:chat},from:{...message.from,id:chat}});
    if(failure==='preflight')context.sendRecordVoice=disconnect;
    const result=await dispatchTelegramMessage({context,bot,cfg,runtime:{error:e=>errors.push(String(e))},replyToMode:'off',
      retryDispatchErrors:true,
      streamMode:'off',textLimit:4096,telegramCfg:cfg.channels.telegram,
      opts:{dispatchReplyFromConfig:args=>dispatch({...args,replyResolver:async()=>({text:'Ответ'})})}});
    assert.equal(result.kind,'completed');
    if(failure)assert.match(errors.join(' '),/network problem/);
    else assert.deepEqual(errors,[]);
    assert.ok(attempts.every(a=>String(a.to)===String(chat)));
    return attempts.map(a=>a.method==='text'?a.body:a.method);
  }
  await t.test('accepted voice',async()=>{
    assert.deepEqual(await run(explicit,{failure:null}),['voice']);
  });
  await t.test('uncertain voice',async()=>{
    assert.deepEqual(await run(explicit),['voice']);
  });
  await t.test('uncertain Telegram Reply',async()=>{
    assert.deepEqual(await run(request,{reply_to_message:{...message,message_id:45100,text:'Цитата'}}),['voice']);
  });
  await t.test('uncertain text after synthesis failure',async()=>{
    failed=true;
    const attempts=await run(explicit);
    failed=false;
    assert.match(attempts[0],/^Проверка\s+Не удалось озвучить/);
    assert.equal(attempts.length,1);
  });
  await t.test('uncertain persistent voice',async()=>{
    assert.match((await run('Дальше отвечай голосом',{failure:null}))[0],/голосом/);
    assert.deepEqual(await run('Вопрос'),['voice']);
  });
  await t.test('non-owner keeps native failure notice',async()=>{
    const attempts=await run(explicit,{chat:321});
    assert.equal(attempts.length,2);
    assert.equal(attempts[0],'Ответ');
    assert.match(attempts[1],/network problem/);
  });
  await t.test('unformatted owner status keeps native failure notice',async()=>{
    const attempts=await run('Какой режим ответов?');
    assert.equal(attempts.length,2);
    assert.match(attempts[0],/голосом/);
    assert.match(attempts[1],/network problem/);
  });
  await t.test('pre-submit failure keeps native notice',async()=>{
    const attempts=await run(explicit,{failure:'preflight'});
    assert.equal(attempts.length,1);
    assert.match(attempts[0],/network problem/);
  });
  assert.deepEqual(speech.map(s=>s.text),['Проверка','Проверка','Цитата','Проверка','Ответ','Проверка']);
});

test('reply format skips withheld, threaded, non-owner and non-text payloads',{skip:!december},async t=>{
  const {n:apply}=await load('deliver-hooks-C_IGrVxf.mjs');
  const {O:setConfig,t:clear}=await load('runtime-snapshot-vj1MIh8M.mjs');
  const key=Symbol.for('pantheon.telegram.reply-format');
  const calls=[];
  globalThis[key]=async input=>{calls.push(input);};
  t.after(()=>{clear();delete globalThis[key];});
  const cfg={commands:{ownerAllowFrom:['telegram:123']},agents:{entries:{zeus:{},seneca:{}}},
    channels:{telegram:{}},plugins:{entries:{'pantheon-dialogue':{config:{account:'default'}}}},
    bindings:[{agentId:'hestia',match:{channel:'telegram',accountId:'default',peer:{kind:'group',id:'-1001'}}}]};
  setConfig(cfg);
  const send=(overrides={},fields={},runner)=> {
    const context={sessionKey:'agent:zeus:main',channelId:'telegram',accountId:'default',
      conversationId:'telegram:123',senderId:'123',...overrides};
    const hook={kind:'final',channel:context.channelId,sessionKey:context.sessionKey,context,pantheonMessageId:'45444'};
    return apply({hook,payload:{text:'Ответ',...fields}},runner);
  };
  await send();
  assert.deepEqual(calls.splice(0),[{account:'default',chat:'123',session:'agent:zeus:main',messageId:'45444',text:'Ответ'}]);
  for(const scope of [{sessionKey:'agent:hestia:telegram:group:-1001:topic:34',conversationId:'-1001:topic:34'},
    {conversationId:'123:topic:34'},{conversationId:'123:direct-topic:7'},{conversationId:'321',senderId:'321'},
    {accountId:'other'},{senderId:'321'},{channelId:'slack'},{sessionKey:'agent:zeus:cron:alert'}])await send(scope);
  for(const fields of [{text:'NO_REPLY'},{isError:true},{isStatusNotice:true},{isReasoning:true},
    {mediaUrl:'image.jpg'},{mediaUrls:['image.jpg']},{attachments:[{path:'file'}]}])await send({},fields);
  assert.equal((await send({},{},{hasHooks:()=>true,runReplyPayloadSending:()=>({cancel:true})})).cancelled,true);
  const {formatSpecialistReply}=await load('pantheon-telegram-boundary.mjs');
  const sessionKey='agent:seneca:main';
  const source={kind:'inter_session',sourceSessionKey:'agent:zeus:main',sourceChannel:'telegram',sourceTool:'sessions_send'};
  const specialist=(overrides={},account='default',to='123')=>formatSpecialistReply({text:'Ответ'},
    {cfg,sessionKey,sourceReplySessionKey:sessionKey,pantheonSource:source,...overrides},'seneca',account,to);
  for(const overrides of [{pantheonSource:undefined},{pantheonSource:{...source,sourceSessionKey:'agent:hestia:main'}},
    {sessionKey:'agent:seneca:cron:alert'},{sourceReplySessionKey:'agent:main:main'}])await specialist(overrides);
  await specialist({},'other');
  await specialist({},'default','321');
  await specialist({},'default','123:topic:34');
  assert.deepEqual(calls,[]);
  await specialist();
  assert.deepEqual(calls.splice(0),[{account:'default',chat:'123',session:sessionKey,text:'Ответ'}]);
  setConfig({...cfg,commands:{ownerAllowFrom:[]}});
  await send();
  await specialist();
  clear();
  assert.equal((await send()).cancelled,true);
  assert.deepEqual(calls,[]);
});
