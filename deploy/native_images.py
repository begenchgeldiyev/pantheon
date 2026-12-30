"""Stage the reviewed OpenClaw patches into an unpublished package tree."""

from hashlib import sha256
import json
from pathlib import Path
from stat import S_ISDIR, S_ISREG

HELPER = 'pantheon-native-images.mjs'
HELPERS = {
    HELPER: 'native-images.mjs',
    'pantheon-agent-profiles.mjs': 'agent-profiles.mjs',
    'pantheon-photo-context.mjs': 'photo-context.mjs',
    'pantheon-telegram-boundary.mjs': 'telegram-boundary.mjs',
    'pantheon-telegram-reactions.mjs': 'telegram-reactions.mjs',
    'pantheon-hestia-runtime.mjs': 'hestia-runtime.mjs',
    'pantheon-zeus-research.mjs': 'zeus-research.mjs',
    'pantheon-image-reply.mjs': 'image-reply.mjs',
}
VERSION = '2026.12.20'
ARCHIVE_SHA256 = '7cfaf55ab0335a180c33bac718e5aaa260313c1d9bd07d677c8462712f14b46a'


def _before(anchor, code):
    return anchor, code + '\n' + anchor


def _checkpoint(prefix):
    # The session actor and the SQLite history worker bundle separate readers.
    return _before('if(e.kind===`mcp-app`){', '''
      if(e.kind==='recovery-checkpoint') {
        const {isPhotoRequiredProvenance}=await import('PREFIX/pantheon-native-images.mjs');
        return visit => {
          let source, latest=false;
          visit(message => {
            if(message.role!=='user' || message.provenance?.kind==='internal_system') return;
            const id=message.idempotencyKey;
            const photo=isPhotoRequiredProvenance(message.provenance);
            if(e.sourceRunId && (id===e.sourceRunId || id===`${e.sourceRunId}:user`))
              source=source || photo;
            if(!id?.endsWith(':late-media')) latest=photo;
          });
          return {kind:e.kind, checkpoint:{photoRequired:source??latest}};
        };
      }'''.replace('PREFIX', prefix))


PATCHES = {
    'runtime-1BDd5pSx.mjs': ('80efbf4a1239a5aa05504c63883c70a10ef5a3bc5769465cb3b56970ca3127d4',),
    'web-search-output-BCyHGR6n.mjs': ('b6e94a0339810199a614fc650e22a72ffaf584393a12e02b201a30f9119479a6',),
    'stream-0WvGwhev.mjs': ('767421352a31fafc26d950bd50c098d6574b2b09131c34f3f19323f7395ff022',),
    'web-search-provider.runtime-BC180aRi.mjs': ('c5a00f14b02d652e6787a5400efa10460cc76779c12ee40024a6a2079abe1139',),
    'fetch-guard-DeMi-KsD.mjs': (
        '6c62516fa30aa83f7f7eae555edb1f4b1f049bb36d561fc548193c7a832af67d',
        _before('async function fetchWithSsrFGuard(e){',
                'import {researchTransport} from "./pantheon-zeus-research.mjs";'),
        ('m=await r.initiate(()=>{const n=e.beforeRequest?.();',
         'm=await researchTransport(i.href,j,()=>r.initiate(()=>{const n=e.beforeRequest?.();'),
        ('c.fetchImpl(i.toString(),j))})}catch', 'c.fetchImpl(i.toString(),j))}))}catch'),
    ),
    'tool-metadata-CJE5oUB-.mjs': ('6951b831f4c020def014a21998728f361841e94e94e493f9910b3abaadd4c145',),
    'internal-hooks-CiEqVvOa.mjs': ('08ad50dbd2b9ab13c5ab0a9a97cf54d0c531f9c4baaaa1a9316a6d486e16e15c',),
    'tool-surface-bridge-DsNytzQ2.mjs': (
        'd909511ea108fd663cccdf4918142774675aa2e018076874aa67e71aeca51a6c',
        # The shared boundary permits only the plugin itself. Use the native
        # direct surface (also a distinct session prompt key) rather than
        # hiding it behind a dispatcher the shared agent cannot call.
        _before('const n=e.presentation&&prepareAgentHarnessToolSurface(e,e.presentation);', '''
          if(e.agentId==='hestia') e={...e,disableToolSearch:true,codeModeOverride:false,
            ...e.presentation && {presentation:{...e.presentation,
              toolSearch:{...e.presentation.toolSearch,enabled:false},
              codeMode:{...e.presentation.codeMode,enabled:false}}}};'''),
    ),
    'session-visibility-internal-DBJbqVoc.mjs': (
        '97c308f63bc4672bb50809fc99dc11f37b6809d930c875b4eb921f188ec6fc81',
        _before('function createRowCheck(e){', 'import {crossesSharedSession} from "./pantheon-hestia-runtime.mjs";'),
        _before('const i=n.key;const a=resolveIncognitoSessionAccessDecision(i);', '''
          if(crossesSharedSession(e,t,n))return denied('invocation_agent_scope_restricted',
            ['sessions.visibility'],['requesterSessionKey','targetSessionKey']);'''),
    ),
    'agent-events-bUz_oB5b.mjs': ('0924e7a89aeafce40a2aff78a3c8cea81ac3de512aa4a904d574891b1fe20365',),
    'agent-run-terminal-outcome-DAG2egzw.mjs': ('672d6ad2de0edd236bc478ee51c792b5ed6d155e085c41b0eae8ad108188a5e0',),
    'attempt-completion-check-BYbVpuST.mjs': (
        '4e6952b0b45785992c4019073cadd49153b7b56fb26a0c73e7b6a6eaac2e0d7a',
        ('event:bindAgentHarnessHookMessages({messages:E,success:!e.aborted&&!T,error:t,',
         'event:bindAgentHarnessHookMessages({messages:E,success:!e.aborted&&!T,error:t,'
         '...u==="hestia"&&(e.aborted||e.timedOut)?{pantheonInterrupted:true}:{},'),
    ),
    'agent-tools.before-tool-call.wrapper-DYnQlrMz.mjs': (
        '37b38c8d06ee8b65806942d8b51ec8dba5a09fe32aed769ef4d5995c20862f67',
        _before('function wrapToolWithBeforeToolCallHook(e,t,n={},r=getBeforeToolCallMetadataScope(e)){',
                'import {assertSharedTool} from "./pantheon-hestia-runtime.mjs";'),
        # Check final, policy-adjusted arguments inside the actual execution
        # closure, including callers using the internal deferred preparer.
        _before('E?.start();return i(...r)',
                'assertSharedTool(_,getGatewayToolCallerIdentity(),e.name,getPluginToolMeta(e)?.pluginId,O);'),
    ),
    # Even read-only dependencies of the port must still expose the reviewed aliases.
    'image-ops-CFikATxW.mjs': ('e2dda6bcf937b03ca5bbcaafd7df346ec63d5c29252d5accfbef2532deb7ee02',),
    'host-private-capabilities-Dw0-B9iW.mjs': ('4ce5e8de9fb769861cf44df6e0b4d30253310294920c49e91da5fa25829ff85e',),
    'reply-payload-ZGNrJSsP.mjs': ('2c2804c4f5ca21571a7d0301d7a4f71874a30b7ff2b04ff3d40fc46887622d10',),
    'helpers-CuzSXHEV.mjs': ('c971d7e50ee57a54251e922b69ebd9498c4e50a0686960ac20029fc921242621',),
    'gateway-caller-context-DyUZPT5B.mjs': ('781703e5806c163abea0e011875ca7c84c7e3201759dc32a8205d3bccef9c448',),
    'session-source-authority-CmRIFlfv.mjs': ('ade5304d4436aa7a094bf6cdfe7fb318a51c7f09430788300470b3d67288e4e1',),
    # December creates a fresh caller for each embedded run before compaction.
    # Retain the ambient receipt in foreground admission except for the two
    # independently admitted recipients of a private Zeus hand-off.
    'maintenance-BdsVd0Iv.mjs': (
        'd74b27b131a3992eee006620fb7b9577a37544975601084566bfee8d2c41eb4f',
        _before('function prepareCommandForegroundRun(e){', '''
          import {a as getCaller} from './gateway-caller-context-DyUZPT5B.mjs';
          import {c as composeSource} from './session-source-authority-CmRIFlfv.mjs';
          function foregroundSource({prepared,opts}) {
            const caller=getCaller();
            if(!caller?.receiptAuthority) return opts.assertSourceCurrent;
            const source=opts.inputProvenance;
            const recipient=prepared.sessionAgentId;
            if(opts.operationalRunInstance && caller.operationalRunInstance &&
               opts.operationalRunInstance!==caller.operationalRunInstance &&
               caller.agentId==='zeus' && caller.sessionKey==='agent:zeus:main' &&
               caller.turnSourceChannel==='telegram' && source?.kind==='inter_session' &&
               source.sourceTool==='sessions_send' && source.sourceChannel===caller.turnSourceChannel &&
               source.sourceSessionKey===caller.sessionKey && source.sourceRole!=='subagent' &&
               (recipient==='main'||recipient==='seneca') && prepared.sessionKey===`agent:${recipient}:main`)
              return opts.assertSourceCurrent;
            caller.receiptAuthority();
            return composeSource([opts.assertSourceCurrent,caller.receiptAuthority]);
          }'''),
        ('prepareAgentCommandExecutionIdentity({opts:e.opts,prepared:n,',
         'prepareAgentCommandExecutionIdentity({foregroundSource:foregroundSource(e),opts:e.opts,prepared:n,'),
    ),
    # Keep opts itself: native admission facts are keyed by identity in a WeakMap.
    'agent-command-execution-identity-CrDVeEtM.mjs': (
        '8803a544109efd7176b7122fc4cbaa38dbb2b340adc2398de3b10472f8e4f970',
        ('assertSourceCurrent:t.assertSourceCurrent,operatorAuthority:t.operatorAuthority,',
         'assertSourceCurrent:e.foregroundSource??t.assertSourceCurrent,operatorAuthority:t.operatorAuthority,'),
    ),
    'runtime-snapshot-CHOx-IX-.mjs': ('bf65e873166f4329490e2f6752ee3bb6e0dca27d49ec845b37d2001c94bca87c',),
    'targets-CsXx-Ab0.mjs': ('4d9602af4faefd3d5f823fb1b344d0573c37fcb88274468fb86387407601f6bf',),
    'account-selection-UmyVcX3v.mjs': ('572c0ca77b33fd4543c5ad455c4c244e066b7b995486cf5dbed8dc1f3658ecd4',),
    'deliver-prepare-DzGX9sJ5.mjs': ('a588dfb300df3783eb0a3b4a681fb1c906701e47ca015492dab7b9008ac25b0b',),
    'hooks-D0igLe1v.mjs': (
        'f44fdf9afd293bc2f29d267cb7a3f4ea1ac0ac2f7702cc55910b2dc1403232ba',
        _before('function createHookRunner(e,t={}){',
                'import {protectedTurn} from "./pantheon-telegram-boundary.mjs";'),
        ('catch(e){const n=!(e instanceof HookIsolationError)&&shouldCatchHookErrors(t);a.onHandlerError?.(l,n);', '''
          catch(e){
            if((t==='message_sending'||t==='reply_payload_sending') && protectedTurn(c?.sessionKey??r.sessionKey))
              return {cancel:true};
            const n=!(e instanceof HookIsolationError)&&shouldCatchHookErrors(t);a.onHandlerError?.(l,n);'''),
    ),
    'deliver-hooks-C_IGrVxf.mjs': (
        'e11c4b09126d82ea5ef6a808e43f50bacc8c4348754783fccc643230ccee7051',
        ('async function runReplyPayloadSendingHook(e,t=getGlobalHookRunner()){', '''
          import {allowTelegram,protectedTurn,formatTelegramFinal} from "./pantheon-telegram-boundary.mjs";
          async function runReplyPayloadSendingHook(e,t){
            const payload=await runNativeReplyHook(e,t);
            return payload && e.kind==='final' && e.channel==='telegram' && e.sessionKey==='agent:zeus:main'
              ?formatTelegramFinal(payload,e.context,e.pantheonMessageId):payload;
          }
          async function runNativeReplyHook(e,t=getGlobalHookRunner()){'''),
        ('payload:e,kind:a.kind,channel:s.Surface??s.Provider,', '''
          payload:e,kind:a.kind,channel:s.Surface??s.Provider,
          pantheonMessageId:s.ChatType==='direct' && c.threadId==null && s.SenderIsBot===false &&
            s[Symbol.for('pantheon.telegram.reply-id')]===c.messageId ? c.messageId : undefined,'''),
        ('payload:e.payload,kind:e.hook.kind,', 'payload:e.payload,kind:e.hook.kind,pantheonMessageId:e.hook.pantheonMessageId,'),
        _before('if(!t?.hasHooks(`reply_payload_sending`))return e.payload;',
                'if(!await allowTelegram("reply",e))return null;'),
        ('const r=await t.runReplyPayloadSending({payload:e.payload,',
         'let r;try{r=await t.runReplyPayloadSending({payload:e.payload,'),
        ('usageState:e.usageState},e.context);if(r?.cancel)return null;',
         'usageState:e.usageState},e.context)}catch(error){if(protectedTurn(e.sessionKey))return null;throw error}'
         'if(r?.cancel)return null;'),
        _before('if(!e.enabled)return unchanged();',
                'if(!await allowTelegram("message",e))return {...unchanged(),cancelled:true};'),
        ('catch{return unchanged()}}async function applyReplyPayloadSendingHook',
         'catch{return protectedTurn(e.sessionKey)?{...unchanged(),cancelled:true}:unchanged()}}'
         'async function applyReplyPayloadSendingHook'),
    ),
    # The durable queue otherwise opts plain text into one blind replay after
    # an ambiguous submission. This includes the text returned when TTS fails.
    'delivery-queue-reconciliation-E_Cg_R_W.mjs': (
        'c986ebf00d407b747e9e5476c64980810cba49fca86c0ecbb39dc09f5ceadec4',
        ('function isOrdinaryFinalText(e,t){const n=e[0];', '''
          import {c as replyMetadata} from './reply-payload-ZGNrJSsP.mjs';
          function isOrdinaryFinalText(e,t){const n=e[0];
            if(replyMetadata(n)?.pantheonFormattedReply)return false;'''),
    ),
    'route-reply-T6z4XRpg.mjs': (
        '94138e10666846be6d67718d500297d411386e14028b1dc621933dca43d2148e',
        ('replyPayloadSendingHook:{kind:e.replyKind,channel:d,',
         'replyPayloadSendingHook:{kind:e.replyKind,channel:d,...N==null&&e.pantheonMessageId?'
         '{pantheonMessageId:e.pantheonMessageId}:{},'),
    ),
    # Telegram can handle message.send directly, bypassing outbound batch hooks.
    # Carry native hand-off provenance outside model-controlled action parameters.
    'openclaw-tools-D0iswJkw.mjs': (
        'fb5ca89ed52fda607f59e3247e7ac5029a410e8e915572f022cb8713874c8f81',
        ('sourceReplySessionKey:e?.runSessionKey,sessionId:e?.sessionId,',
         'sourceReplySessionKey:e?.runSessionKey,pantheonSource:y==="send"?e?.inputProvenance:undefined,sessionId:e?.sessionId,'),
    ),
    'fetch-transport-CVypkW4U.mjs': ('6063a0e22de5dba1da23109c1faa0092579a2e2f3fb07a182a1348f47c8d6b0d',),
    'delivery-recovery.shared-LpqALh5u.mjs': ('f697c15f80bd8004ebe8ac90a40538461842a4b3a7e0f2c02972859830af3806',),
    'send-C1UedaRS.mjs': (
        '4e2def1cce367f28915c962707f9b609c838421d0fdc90d904dbb742626bf23d',
        # The SDK unwraps an OutboundDeliveryError into n only before any
        # submission and without held custody. Preserve just the rejection
        # signal across UNAVAILABLE, leaving partial and queued results alone.
        _before('const o=errorShape(ErrorCodes.UNAVAILABLE,a?.message??String(e.err),', '''
          if(e.channel==='telegram'&&!i&&!a&&!e.err?.sentBeforeError&&
             typeof n?.error_code==='number'&&n.error_code>=400&&n.error_code<500) {
            const error=errorShape(ErrorCodes.UNAVAILABLE,'Telegram rejected the request.',
              {details:{pantheonTelegramRejected:true}});
            return createGatewayInflightResult({...e,result:{ok:false,error},meta:{error:error.message}});
          }'''),
    ),
    'message-action-runner-DstLiQFF.mjs': (
        '7a99bd6cbe6930d4b1c5dc5c1c8113d7f43f64a9c831111de57925754eb81c7b',
        _before('async function executeMessageSend(e){',
                'import {formatSpecialistReply,submitSpecialistReply,UnknownSpecialistSubmission} from "./pantheon-telegram-boundary.mjs";'),
        _before('if(w!==m.payload){m=updateSendPayloadPartsFromReplyPayload(m,w);', '''
          let pantheonReplyTo;
          if(!o && r==='telegram' && v==null && y?.threadId==null && !n.buffer && !m.forceDocument &&
             c.actionOrigin==='message-tool' && !c.messageActionAuthorization?.scheduled) {
            throwIfAborted(d);
            const formatted=await formatSpecialistReply(w,c,l,a,p);
            if(formatted!==w)pantheonReplyTo=p;
            w=formatted;
          }'''),
        ('executeGatewayAction(e,{action:f,reply:S,result:',
         'executeGatewayAction(e,{action:f,reply:S,pantheonReplyTo,result:'),
        # Intercept only the request after the native handoff check, before
        # timeout reconciliation can submit it again. Skip delivery accounting.
        ('assertOutboundHandoffCurrent(i);return request(m)',
         'assertOutboundHandoffCurrent(i);return t.pantheonReplyTo?submitSpecialistReply(t.pantheonReplyTo,()=>request(m)):request(m)'),
        ('function projectGatewayQueuedDeliveryResult(e){', '''
          function projectGatewayQueuedDeliveryResult(e){
            if(e instanceof UnknownSpecialistSubmission)return e.receipt;'''),
    ),
    'outbound-adapter-AogTtxr2.mjs': ('8563f1c4ad2a0af8819bfaf3f369dedcc87ce11081394583620a5c0185d7e812',),
    'polling-session-BdBWkWLx.mjs': ('783c7a07ba5ad85201d6a44d1478cd8e510707a7a9dc6f88051293fd7530b73c',),
    'webhook-tgKPL2cp.mjs': ('d28549b2b9fff6ec53e625a96439068bd16b29626a5cea334469d16e03ce14d6',),
    'agent-runner-run-CNAUVUvb.mjs': (
        '5e34e82b84081364c0bfaaddb02c63b6b256f73fe5b54fa3bcdd105ac885fe7e',
        ('const a=await routeReply({payload:A!==void 0?',
         'const a=await routeReply({pantheonMessageId:A&&A===E&&n.queued.originatingThreadId==null&&'
         'n.queued.pantheonReplyEligible!==false&&isPrivateTurn(n.queued,n.config)?A:undefined,payload:A!==void 0?'),
        ('if(!r||e.steeringIntent?.kind===`new-execution`',
         'if(t.pantheonPhotoTurn||!r||e.steeringIntent?.kind===`new-execution`'),
        _before('async function handleReplyAgentRunError(e,t){', '''
          import {allowMissingOwnerReply,isOwnerPrivateTelegramZeus,markSyntheticOwnerFailure,ownerFailurePresentation}
            from './pantheon-native-images.mjs';
          function isPrivateTurn(turn,cfg) {
            return !!turn && !!cfg && !turn.run.scheduledAutomation && !turn.run.internalEventExecution &&
              isOwnerPrivateTelegramZeus(turn,cfg);
          }
          function replyPayloads(payloads,owner) {
            return (owner?payloads.map(ownerFailurePresentation):payloads).filter(p=>p &&
              !(p.text?.trim()==='NO_REPLY' && Object.keys(p).length===1));
          }
          function requiresInteractiveNotice(turn) {
            return turn.inputProvenance?.kind==='inter_session' && turn.terminalReplyExpectation==='required' &&
              turn.trigger==='user' && !turn.scheduledAutomation && turn.currentInboundEventKind!=='room_event';
          }
          function isProviderTimeout(error,cfg) {
            const facts=resolveReplyFailoverFacts(error,formatErrorMessage$1(error),cfg);
            return facts.reason==='timeout' && facts.code!=='incomplete_tool_call' && !findCliTimeoutError(error);
          }'''),
        ('if(c){i.fail(`run_failed`,e);return o(c)}const l=await n();', '''
          const owner=t.userTurnAccepted && !i.abortSignal.aborted && isPrivateTurn(t.followupRun,t.cfg);
          if(c && !(owner && isProviderTimeout(e,t.config))){i.fail(`run_failed`,e);return o(c)}
          const l=await n();'''),
        _before('return o(buildTerminalAgentRunFailureReplyPayload({replyExpectation:r,visibleReplyDelivered:l}))', '''
          if(owner){
            const state=resolveReplyOperationRunState(t.opts);
            if(state) {
              state.suppressTerminalFailureFallback=true;
              if(isProviderTimeout(e,t.config))state.pantheonUnconfirmed=true;
            }
            t.opts?.onAgentRunTerminalOutcome?.('failed');
            return o(undefined);
          }'''),
        ('payload:u?{}:markAgentRunFailureReplyPayload(s),postCompactionModelFailure:i',
         'payload:u?{}:markAgentRunFailureReplyPayload(a||isProviderTimeout(n,e.runtimeConfig)?'
         'markSyntheticOwnerFailure(s):s),postCompactionModelFailure:i'),
        _before('const w=await withBeforeAgentReplyObserver({beforeDispatch:', '''
          const ownerDispatchState=resolveReplyOperationRunState(c);
          if(ownerDispatchState && !e.isHeartbeat && isPrivateTurn(o,e.cfg))
            ownerDispatchState.acceptedOwnerPrivateTelegramZeus=true;'''),
        _before('return d(w.outcome.kind===`rejected`?markPostCompactionModelFailurePayload', '''
          if(w.outcome.kind==='rejected' && ownerDispatchState?.acceptedOwnerPrivateTelegramZeus &&
             !ownerFailurePresentation(w.outcome.payload)) {
            ownerDispatchState.suppressTerminalFailureFallback=true;
            return d(undefined);
          }'''),
        ('userTurnAccepted:t.userTurnTranscriptRecorder?.hasPersisted()===true,',
         'cfg:de,followupRun:t,opts:F,userTurnAccepted:P?.acceptedOwnerPrivateTelegramZeus===true||'
         't.userTurnTranscriptRecorder?.hasPersisted()===true,'),
        # Preserve positive delivery evidence. Silence is decided only after
        # sanitizing payloads so a real explanation still reaches the owner.
        ('const ne=shouldDeliverMissingReplyNotice(H);',
         'const ne=shouldDeliverMissingReplyNotice(H)||requiresInteractiveNotice(H);'),
        ('const m=shouldDeliverMissingReplyNotice({...t.queued.run,replyOperation:t.operation,',
         'const m=requiresInteractiveNotice({...t.queued.run,terminalReplyExpectation:o,'
         'trigger:t.queued.run.internalEventExecution?`event`:`user`,currentInboundEventKind:t.queued.currentInboundEventKind})||'
         'shouldDeliverMissingReplyNotice({...t.queued.run,replyOperation:t.operation,'),
        _before('const fe=Q.outcome===`silent`;if(W)W.replyCompletion=Q;', '''
          const owner=!t.isHeartbeat && isPrivateTurn(s,o);
          if(W && (I.meta?.pantheonMissingOutput || I.meta?.modelFallbackStopReason==='agent_run_terminal_timeout'))
            W.pantheonUnconfirmed=true;
          if(owner && z && W) W.suppressTerminalFailureFallback=true;
          if(Q.outcome==='missing' && owner && (z || s.strandedReplyRetry) ||
             ['missing','silent'].includes(Q.outcome) && !z && I.meta?.pantheonIntentionalSilence)
            Q=resolveReplyCompletion('optional','silent');'''),
        ('const ge=t.execution.status===`failed`?void 0:buildWaitingStatusPayload(',
         'const ge=t.execution.status===`failed`||owner&&!J?void 0:buildWaitingStatusPayload('),
        ('const _e=Q.outcome===`delivered`||', 'const _e=owner||Q.outcome===`delivered`||'),
        ('const ye=Q.outcome===`missing`&&ne', 'const ye=!owner&&Q.outcome===`missing`&&ne'),
        ('const buildStrandedRetryMissingDeliveryDiagnostic=()=>{if(!ne',
         'const buildStrandedRetryMissingDeliveryDiagnostic=()=>{if(owner||!ne'),
        ('const Ie=selectAutomationReplyPayloads(A,ae,Fe);',
         'const Ie=selectAutomationReplyPayloads(replyPayloads(A,owner),ae,Fe);'),
        _before('if(Fe&&Ie.length===0||!q&&Q.outcome!==`delivered`', '''
          const allowEmpty=()=>{
            if(owner && Q.outcome==='missing') {
              Q=resolveReplyCompletion('optional','silent');
              if(W) W.replyCompletion=Q;
            }
          };
          if(!Ie.length && !Ne.length) allowEmpty();'''),
        _before('u.fail(`run_failed`,new Error(MISSING_REPLY_NOTICE_TEXT));',
                'if(W && t.execution.status!=="failed")W.pantheonUnconfirmed=true;'),
        ('if(!Be&&!ge&&!q)recordMissingReply();','if(!Be&&!ge&&!q){allowEmpty();recordMissingReply();}'),
        ('const o=resolveFollowupReplyExpectation(t);',
         'const owner=isPrivateTurn(t.queued,t.config);const o=resolveFollowupReplyExpectation(t);'),
        ('if(n.outcome.kind===`rejected`){if(!s)return',
         'if(n.outcome.kind===`rejected`){if(!s||owner&&!ownerFailurePresentation(n.outcome.payload))return'),
        _before('const C=(S.outcome===`silent`||y)', '''
          if(['missing','silent'].includes(S.outcome) && !r.terminalFailurePayload && f.meta?.pantheonIntentionalSilence)
            S=resolveReplyCompletion('optional','silent');'''),
        ('const w=selectAutomationReplyPayloads(r.payloadArray,y,_);',
         'const w=selectAutomationReplyPayloads(replyPayloads(r.payloadArray,owner),y,_);'),
        ('if(k.kind===`diagnostic`){const[e]=resolveFollowupDeliveryPayloads(',
         'if(k.kind===`diagnostic`&&!owner){const[e]=resolveFollowupDeliveryPayloads('),
        ('if(a.kind===`diagnostic`)O=[...O,a.payload];',
         'if(a.kind===`diagnostic`&&!isPrivateTurn(c,s))O=[...O,a.payload];'),
        ('{position:`front`,storePath:b}))O=[...O,createMissingReplyNotice()]',
         '{position:`front`,storePath:b})&&!isPrivateTurn(c,s))O=[...O,createMissingReplyNotice()]'),
        ('a=[createMissingReplyNotice()]}else a=t.payloads;',
         'a=isPrivateTurn(n.queued,n.config)?[]:[createMissingReplyNotice()]}else a=t.payloads;'),
        ('if(!j&&S.outcome===`missing`&&!t.operation.result)', 'if(!owner&&!j&&S.outcome===`missing`&&!t.operation.result)'),
        ('const N=p?void 0:buildWaitingStatusPayload(M);',
         'const N=p||owner&&!(M.continuationPending&&hasCompletionMessageSessionSpawn(f.acceptedSessionSpawns))?'
         'void 0:buildWaitingStatusPayload(M);'),
        ('const P=p?r.terminalFailurePayload&&s', 'const P=p?!owner&&r.terminalFailurePayload&&s'),
        ('N??(m&&S.outcome===`missing`?', 'N??(!owner&&m&&S.outcome===`missing`?'),
        _before('...t.resumedCollector,contextWindow:t.getActiveSessionEntry()?.contextWindow,', '''
          [allowMissingOwnerReply]:!t.isHeartbeat && !t.followupRun.strandedReplyRetry && isPrivateTurn(t.followupRun,e.runtimeConfig),
          pantheonPhotoTurn:t.followupRun.pantheonPhotoTurn,pantheonImageReply:t.followupRun.pantheonImageReply,'''),
        ('e.steeredInputUnanswered?STEERED_INPUT_WAITING_STATUS_TEXT:void 0);',
         'e.steeredInputUnanswered?STEERED_INPUT_WAITING_STATUS_TEXT:e.yielded?'
         '`I’m continuing this work and will send the result when it is ready.`:void 0);'),
    ),
    # Keep a photo and its instruction together. A full protected mailbox
    # refuses the incoming turn rather than synthesizing an unbound summary.
    'enqueue-Cx4mwO4j.mjs': (
        '3cb63067ba9735ea1c8684eba20183e9cfaf7a0c21a94a892a2558e8ef917ade',
        ('const s=t.operatorAuthority?.participationCeiling?{...n,mode:`followup`}:n;'
         'if(t.operatorAuthority?.participationCeiling){t.disableCollectBatching=true;',
         'const separate=t.pantheonPhotoTurn||t.pantheonImageReply||t.operatorAuthority?.participationCeiling;'
         'const s=separate?{...n,mode:`followup`}:n;if(separate){t.disableCollectBatching=true;'),
    ),
    'embedded-agent-Cz541iAf.mjs': (
        '2cd5e07b776693fcb99a15bef6c4944adf5582dd4c8913b6cc456d93dc5f18ac',
        _before('async function completeEmbeddedRun(e){',
                'import {allowMissingOwnerReply,intentionalSilence,markSyntheticOwnerFailure} from "./pantheon-native-images.mjs";'
                'import {pinRun} from "./pantheon-agent-profiles.mjs";'),
        _before('const n=resolveEmbeddedRunConfig(e);', 'e=pinRun(e,e.config);'),
        _before('currentInboundContext:we,explicitSkillSelections:',
                'pantheonProfile:c.pantheonProfile,pantheonPhotoTurn:c.pantheonPhotoTurn,pantheonImageReply:c.pantheonImageReply,'),
        ('const c=resolveReplyExpectation(t);const l=`runId=${t.runId}',
         'const c=t[allowMissingOwnerReply]&&e.attemptAssistant?.stopReason===`stop`&&!e.readTerminalToolPresentation()?'
         '`optional`:resolveReplyExpectation(t);const l=`runId=${t.runId}'),
        _before('terminalReply:j,terminalReplyExpectation:resolveReplyExpectation(e.runParams),', '''
          ...C && !i && !e.prepared.terminalToolFailure && !e.prepared.failureSignal && !e.terminalToolPresentation
            ?{pantheonMissingOutput:true}:{},
          ...e.emptyAssistantReplyIsSilent && intentionalSilence(e.attempt)
            ?{terminalReplyKind:'silent-empty',pantheonIntentionalSilence:true}:{},'''),
        ('terminalReply:j,terminalReplyExpectation:resolveReplyExpectation(e.runParams),',
         'terminalReply:j,terminalReplyExpectation:e.runParams[allowMissingOwnerReply] && c?.stopReason===`stop` && '
         '!e.terminalToolPresentation ? `optional` : resolveReplyExpectation(e.runParams),'),
        ('e.terminalPrepared.payloadsWithToolMedia||[],{text:u,isError:true}]',
         'e.terminalPrepared.payloadsWithToolMedia||[],markSyntheticOwnerFailure({text:u,isError:true})]'),
        ('[withAgentTerminalPayloadSnapshot(C||w?createMissingReplyNotice(D):{text:D,isError:true},O)]',
         '[markSyntheticOwnerFailure(withAgentTerminalPayloadSnapshot(C||w?createMissingReplyNotice(D):'
         '{text:D,isError:true},O),e.terminalToolPresentation)]'),
    ),
    'bot-message-DuSSSVSt.mjs': (
        '6cdf27a2163f0e6fe145fc80d297f9435fb84b898dd6282cc7dbdb6c42d5507e',
        # A formatted payload alone is not evidence of submission. Keep native
        # preflight failures, rejections and error accounting. Only fence a
        # second attempt when the original request may already have gone out.
        ('async function sendPayload(e,t,n){', '''
          import {c as replyMetadata} from './reply-payload-ZGNrJSsP.mjs';
          import {u as provenNotSent} from './delivery-recovery.shared-LpqALh5u.mjs';
          async function sendPayload(e,t,n){
            if(!n?.durable||!replyMetadata(t)?.pantheonFormattedReply)return sendNativePayload(e,t,n);
            let attempted=false;
            try {
              return await sendNativePayload(e,t,{...n,assertPlatformSendAuthorized:()=>{
                n.assertPlatformSendAuthorized?.();
                attempted=true;
              }});
            } catch(error) {
              const durable=e.finalDeliveryError===error&&error?.sentBeforeError===true;
              if(isChannelPartialDeliveryError(error)||((attempted||durable)&&!provenNotSent(error)&&
                 !isSafeToRetrySendError(error)&&!isTelegramClientRejection(error))) {
                e.pantheonUncertainReply=error;
                e.finalDispatchClaimed=true;
              }
              throw error;
            }
          }
          async function sendNativePayload(e,t,n){'''),
        ('async function settleTelegramReplyNotice(e,t){', '''
          async function settleTelegramReplyNotice(e,t){
            if(e.pantheonUncertainReply!=null&&e.pantheonUncertainReply===e.finalDeliveryError)return;'''),
        _before('const buildTelegramMessageContext=async(', '''
          import {ownerReaction} from './pantheon-telegram-reactions.mjs';
          import {acceptsProfiles,sharedStatus} from './pantheon-agent-profiles.mjs';
          import {telegramReply} from './pantheon-image-reply.mjs';
          import {a as imageConfig} from './runtime-snapshot-CHOx-IX-.mjs';
          import {originalTelegramMessage,telegramImages,telegramPhotoInput,privateReplyId,registerCalendarQuestion} from './pantheon-native-images.mjs';'''),
        ('{audioTranscribedMediaIndex:ae}', '{audioTranscribedMediaIndex:ae,preflightTranscript:J}'),
        _before('const ve=resolveAckReaction(f,G.agentId,', '''
          const original=t.update?.message;
          if(G.agentId==='zeus' && !j && $.InboundEventKind!=='room_event')
            $[Symbol.for('pantheon.telegram.reply-id')]=privateReplyId(original,k,u,$.MessageSid,f);
          if(original && !u?.bufferedMessages?.length && !u?.pantheonAlbumMessages &&
             original.message_id===k.message_id && original.chat.id===k.chat.id && original.from?.id===k.from?.id)
            $[Symbol.for('pantheon.image.reply')]=telegramReply(original,G,imageConfig,d.api,buildTelegramThreadParams(P),f,
              !j && !$[telegramPhotoInput] && $.InboundEventKind!=='room_event' &&
              $.MessageSid===String(original.message_id) && originalTelegramMessage(original,k),
              t.me?.id,Q.preflightTranscript,registerCalendarQuestion);
          if(original && G.agentId==='zeus' && !j && original.chat.type==='private' &&
             original.chat.id===original.from?.id && original.from.is_bot===false &&
             original.message_thread_id==null && !original.is_topic_message && !original.direct_messages_topic &&
             !u?.bufferedMessages?.length && !u?.pantheonAlbumMessages && originalTelegramMessage(original,k) &&
             original.message_id===k.message_id && f.commands?.ownerAllowFrom?.includes(`telegram:${original.from?.id}`)) {
            $[Symbol.for('pantheon.telegram.origin')]={
              account:G.accountId,session:G.sessionKey,message:original,transcript:Q.preflightTranscript,
              ...process.env.PANTHEON_PROFILE_FILE && {
              effective:state=>acceptsProfiles(state,f),sharedStatus:()=>sharedStatus(f),
              send:async(text,buttons)=>String((await d.api.sendMessage(original.chat.id,text,{
                reply_markup:{inline_keyboard:buttons.map(button=>[button])}
              })).message_id)}
            };
          }'''),
        ('kind:e.kind,transcribed:t!==void 0&&V===t',
         'kind:e.kind,...e.sourceMessageId?{messageId:e.sourceMessageId}:{},transcribed:t!==void 0&&V===t'),
        _before('const He=await Z.buildChannelInboundEventContext({', '''
          const photos=v.agentId==='zeus' && telegramImages({cfg:t,route:v,messageId:ze,message:r,
            album:w?.pantheonAlbumMessages,buffered:G,media:ke});'''),
        ('media:je}:void 0,forwarded:K?',
         'media:photos?je.filter(fact=>fact.kind!=="image"&&!fact.contentType?.startsWith("image/")):je}:void 0,forwarded:K?'),
        _before('const Ue=!l?Z.resolvePinnedMainDmOwnerFromAllowlist(', '''
          if(photos) He[telegramPhotoInput]={...photos,messageId:ze,senderId:f,accountId:v.accountId,mediaCount:ke.length};'''),
        ('const Ee=Se&&Ce&&k.message_id?', '''
          const ownerStatus=!j && $.InboundEventKind!=='room_event' && ownerReaction(f,G,k,d.api,imageConfig);
          const Ee=ownerStatus || (Se&&Ce&&k.message_id?'''),
        ('):null;const De=Ee?Promise.resolve(Ee.setQueued())', '):null);const De=Ee?Promise.resolve(Ee.setQueued())'),
        _before('e.transcriptMirrorRunId=t;e.restartResumeTarget=n', 'e.statusReactionController?.bind?.(t);'),
        _before('if(e===`done`)await m.setDone();', 'if(m.finish)return m.finish(e);'),
        ('if(m&&!ne&&!W)finalizeStatusInBackground(`error`,`error finalize`);', '''
          if(m?.finish)finalizeStatusInBackground(P.pantheonUnconfirmed?'cancelled':P.agentRunFailed||P.dispatchError!=null?'failed':
            P.previewLifecycle.finalSucceeded||ne?'done':'silent','owner finalize');
          else if(m&&!ne&&!W)finalizeStatusInBackground(`error`,`error finalize`);'''),
        ('scheduleDmTopicLabel();if(m)finalizeStatusInBackground(',
         'scheduleDmTopicLabel();if(m&&!m.finish)finalizeStatusInBackground('),
        _before('t.error?.(danger(`telegram message processing failed:', 'void S.statusReactionController?.finish?.("failed");'),
        _before('e.agentRunFailed=readAgentRunTerminalOutcome(s.dispatchResult)',
                'e.pantheonUnconfirmed=s.dispatchResult.pantheonUnconfirmed===true;'
                'e.suppressTerminalFailureFallback=s.dispatchResult.suppressTerminalFailureFallback===true;'),
        ('if(!p&&!P.previewLifecycle.finalSuppressed&&!P.sendPolicyDenied&&!P.finalDispatchClaimed',
         'if(!p&&(!P.suppressTerminalFailureFallback||P.dispatchError)&&!P.previewLifecycle.finalSuppressed&&!P.sendPolicyDenied&&!P.finalDispatchClaimed'),
    ),
    'get-reply-j5D7YrnK.mjs': (
        'e6c4d41031819ba85cec8c0e77916158c2cb6ff654fc57f591b1f12c79b85510',
        _before('async function executePreparedReplyRun(e,t){', '''
          import {bindTelegramPhotoTurn,telegramPhotoInput,telegramPhotoTranscriptProvenance}
            from './pantheon-native-images.mjs';
          import {n as isConfiguredCommandOwner} from './command-owner-facts-DzCb1DiL.mjs';'''),
        ('const rt=Ke!==void 0||Be.length>0?{text:Ke,', '''
          const photo=W==='zeus' && !D.isHeartbeat && !c && De==='telegram' && !J?.scheduledAutomation &&
            !J?.internalEventExecution && (!Oe||Oe.kind==='external_user') ? H[telegramPhotoInput] : undefined;
          const rt=photo||Ke!==void 0||Be.length>0?{text:Ke,'''),
        ('provenance:Oe??readDirectChannelInputProvenance(H),',
         'provenance:photo?telegramPhotoTranscriptProvenance(Oe,photo.messageId):Oe??readDirectChannelInputProvenance(H),'),
        ('const _t={disableCollectBatching:Boolean(J?.operatorAuthority?.participationCeiling),', '''
          const pantheonPhotoTurn=photo?bindTelegramPhotoTurn(photo,{
            media:Re,currentTurnImages:$,recorder:J?.userTurnTranscriptRecorder?undefined:it,
            sourceMessageId:Fe,messageId:photo.messageId,
            isOwnerCurrent:()=>Z.chatType==='direct' && pe.senderIsOwner===true && H.SenderIsBot===false &&
              Boolean(photo.senderId) && photo.senderId===U.SenderId && photo.accountId===Z.accountId &&
              (ut?.isCurrent()??isConfiguredCommandOwner(readRuntimeConfig(),{
                channel:'telegram',accountId:photo.accountId,senderId:photo.senderId}))
          }):undefined;
          const pantheonImageReply=!D.isHeartbeat && !c && De==='telegram' && !J?.scheduledAutomation &&
            !J?.internalEventExecution && (!Oe||Oe.kind==='external_user') ? H[Symbol.for('pantheon.image.reply')] : undefined;
          const _t={pantheonPhotoTurn,pantheonImageReply,...H[Symbol.for('pantheon.telegram.reply-id')]===false?{pantheonReplyEligible:false}:{},
            disableCollectBatching:Boolean(photo||pantheonImageReply||J?.operatorAuthority?.participationCeiling),'''),
        ('resolvedQueue:J?.operatorAuthority?.participationCeiling?{...d,mode:`followup`}:d,'
         'shouldSteer:J?.operatorAuthority?.participationCeiling?false:h,shouldFollowup:J?.operatorAuthority?.participationCeiling?true:g,',
         'resolvedQueue:_t.disableCollectBatching?{...d,mode:`followup`}:d,'
         'shouldSteer:_t.disableCollectBatching?false:h,shouldFollowup:_t.disableCollectBatching?true:g,'),
    ),
    'dispatch-from-config-CQj6OT5s.mjs': (
        '7d9cfe2a5943aef96498ef0859323bc95011638d7c15ee70b9316c69e81ec7dd',
        _before('if(!R)return r&&isRequiredReplyExpectation(e.replyOperationRunState.replyCompletion?.expectation)', '''
          if(e.replyOperationRunState.acceptedOwnerPrivateTelegramZeus) {
            e.replyOperationRunState.suppressTerminalFailureFallback=true;
            return;
          }'''),
        ('return u.runBeforeDispatch({...i,content:r.content,',
         'return u.runBeforeDispatch({...i,[Symbol.for("pantheon.telegram.origin")]:o[Symbol.for("pantheon.telegram.origin")],content:r.content,'),
    ),
    'dispatch-from-config.finalize-CYKquU6l.mjs': (
        '15efffa6be51bb135b7b8b8d2cb2e64c984b105409f8c0b0bd56089164849f31',
        ('return resolveReplyCompletion(n?.expectation??`required`,S||A||re',
         'const completion=resolveReplyCompletion(n?.expectation??`required`,S||A||re'),
        ('t===`missing`?`empty`:t)};const V=e.replyOperationRunState.admission;', '''t===`missing`?`empty`:t);
          return completion.outcome==='missing' && e.replyOperationRunState.suppressTerminalFailureFallback
            ?resolveReplyCompletion('optional','silent'):completion;
          };const V=e.replyOperationRunState.admission;'''),
        _before('...c()||h.hasObservedPartialDelivery()?{observedReplyDelivery:true}',
                '...e.replyOperationRunState.pantheonUnconfirmed?{pantheonUnconfirmed:true}:{},'
                '...e.replyOperationRunState.suppressTerminalFailureFallback?{suppressTerminalFailureFallback:true}:{},'),
    ),
    'session-transcript-readers-BM75CrT8.mjs': ('a99b9e558c28d99bc54e526ff556ba285194d584d64c51c39e43ec0d6cdb11a6',),
    'session-transcript-summary-CnOuQK0o.mjs': ('5c8b2fcf688bbca69173ca63d553187297490e769bd833d58e5df84ac38152ed',),
    'session-transcript-summary-8HUvgfRO.mjs': (
        'adf3934db71783d46060c7dfe5d9c7bca3037a33bac15d3b4d41245b71194cf9',
        _checkpoint('.'),
    ),
    'infra/shared-worker-host-session-transcript-read-kernel-Dcru6esV.mjs': (
        '13ca659266b313139b22402b4859d9dfd03cce0a84b3baadf84aba631d8bba66',
        _checkpoint('..'),
    ),
    'session-restart-resume-DiaH0kcx.mjs': (
        '4e981fa533bff39a0cc5cc762205fc403a293cfb083183c8cc32d4c3fae22c7a',
        # December owns restart settlement. Fail during target preparation to
        # use its durable failure record, before any work or event is queued.
        _before('if(h.pendingWorktree||h.pendingProjectGitUrl!==void 0){S=`workspace`;', '''
          if(['main','zeus','seneca'].includes(l) && r===`agent:${l}:main`) {
            const {g:readSummary}=await import('./session-transcript-readers-BM75CrT8.mjs');
            const summary=await readSummary({agentId:l,sessionKey:r,sessionId:h.sessionId,
              storePath:c.storePath,sessionEntry:h},{kind:'recovery-checkpoint',sourceRunId:g.sourceRunId});
            t.throwIfAborted();
            d?.throwIfAborted();
            if(summary.checkpoint?.photoRequired!==false)
              throw new Error('Original Telegram photo unavailable; please provide the missing details in text.');
          }'''),
    ),
    'command-owner-facts-DzCb1DiL.mjs': (
        'ec65bae184da75554cef0f56a0e1d5af3668d9fbd10a5986464e7699b1b8aa57',
        _before('const a=stripWildcardAllowFrom(resolveOwnerAllowFromList({cfg:e,plugin:i,providerId:r,',
                'if(r===`telegram`&&!i)return false;'),
    ),
    'agent-turn-service-BScNfuRP.mjs': (
        '35662b7b71569ae4c78a9e56eb28ca74aec5f05f258189616873c3981bc87253',
        _before('async function prepareAgentContentPhase(e){',
                'import {hasCompletePhotoPersistence, isNativePhotoDispatch, isNativePhotoProvenance, '
                'unavailablePhotoNotice} from "./pantheon-native-images.mjs";'),
        _before('if(e.normalizedAttachments.length>0){', '''
          const photoRequired=isNativePhotoProvenance(e.inputProvenance);
          if(photoRequired && (!isNativePhotoDispatch(n.message,e.inputProvenance) ||
              !e.normalizedAttachments.length || e.normalizedAttachments.length!==e.request.attachments?.length)) {
            respondError(e.respond,ErrorCodes.INVALID_REQUEST,unavailablePhotoNotice);
            return;
          }'''),
        _before('r=!u;e.assertAdmissionCurrent?.();try{n=await parseMessageWithAttachments', '''
          if(photoRequired && !u) {
            respondError(e.respond,ErrorCodes.INVALID_REQUEST,unavailablePhotoNotice);
            return;
          }'''),
        _before('n.message=(r?stripImageMediaMarkers(n.message,n.offloadedRefs):n.message).trim()', '''
          if(photoRequired && n.imageOrder.length!==e.normalizedAttachments.length) {
            await discardPreparedInboundMedia(n.offloadedRefs,e.context.logGateway);
            throw new Error(unavailablePhotoNotice);
          }'''),
        _before('if(e.resolvedSessionKey&&!e.suppressVisibleSessionEffects&&!g){', '''
          const photoRequired=isNativePhotoProvenance(e.inputProvenance);
          if(photoRequired && (!e.resolvedSessionKey || e.suppressVisibleSessionEffects || g))
            throw new Error(unavailablePhotoNotice);'''),
        _before('e.assertCurrent();const a=i.entries.map(e=>e.fact);', '''
          if(photoRequired && !hasCompletePhotoPersistence(i,e.request.attachments.length))
            throw new Error(unavailablePhotoNotice);'''),
    ),
    'builtin-openclaw-PuLlhOrf.mjs': (
        '82f07109952cf9128e52e1dc25f24c8f36d20566aa149fbf1e3fcc7592b30db7',
        _before('operation:`settled-tool-finalization`,disableTools:true,disableTrajectory:true,',
                'pantheonProfile:e.pantheonProfile,'),
    ),
    'attempt-B1zmUa_r.mjs': (
        'c51b0fe382dadc72d2c165460614a078fb9507ab763acd58e7c2be7a773a83d2',
        _before('async function runEmbeddedAttemptOwned(e,t,n,r){', '''
          import {profileOptions} from './pantheon-agent-profiles.mjs';
          import {invalidateCalendarInstruction,replyTool} from './pantheon-image-reply.mjs';
          import {createNativePhotoHandoff,isNativePhotoProvenance,isPhotoRequiredProvenance,
            photoReceiptTool,calendarReceiptTool,unavailablePhotoNotice} from './pantheon-native-images.mjs';
          import {p as persistedFacts,s as imageFact} from './media-facts-BVajJWo5.mjs';'''),
        _before('const o=await measureEmbeddedAgentPreparation(`attempt.setup`,', '''
          const handoff=i.pantheonPhotoTurn && createNativePhotoHandoff(i.pantheonPhotoTurn,a.signal);
          if(handoff) i={...i,pantheonPhotoHandoff:handoff};'''),
        ('const l={exactToolGrant:h,getCurrentUserMessages:e.getCurrentUserMessages,',
         'const l={pantheonImageReply:t.pantheonImageReply,pantheonNativePhotoHandoff:t.pantheonPhotoHandoff?.read,exactToolGrant:h,getCurrentUserMessages:e.getCurrentUserMessages,'),
        _before('let p=f;if(t.hostCapabilities)', '''
          const imageReply=replyTool(t);
          if(imageReply && f.some(tool=>tool.name==='message'||tool.name==='sessions_send'))f.push(imageReply);
          if(f.some(tool=>tool.name==='exec')) {
            const receipt=photoReceiptTool(e.setup.sessionAgentId,t.inputProvenance,t.config) ??
              calendarReceiptTool(e.setup.sessionAgentId,t,()=>Z && !i.aborted &&
                (!t.toolExecutionAllow || isToolExecutionAllowed(t.toolExecutionAllow,'message')) &&
                a.some(tool=>tool.name==='message' && !getPluginToolMeta(tool) && isAgentToolExecutionAvailable(tool) &&
                  tool.parameters?.properties?.action?.enum?.includes('send')));
            if(receipt) f.push(receipt);
          }'''),
        _before('const ce=m.getCompactionReserveTokens();const le=projectAgentRunAttemptTerminal(', '''
          const handoff=n.pantheonPhotoHandoff;
          await handoff?.capture(se,n.skipPreparedUserTurnMessage?undefined:n.userTurnTranscriptRecorder);
          n.pantheonImages=se.images;
          if(!W && isNativePhotoProvenance(n.inputProvenance)) {
            const recorded=await n.userTurnTranscriptRecorder?.resolveMessage();
            const indexes=(recorded?persistedFacts(recorded)??[]:[]).flatMap((fact,i)=>imageFact(fact)?[i]:[]);
            if(!indexes.length || se.failedMediaCount || se.images.length!==indexes.length ||
               indexes.some(i=>!se.imageFactIndexes.includes(i))) throw new Error(unavailablePhotoNotice);
          } else if(!W && isPhotoRequiredProvenance(b?.provenance) && !handoff) throw new Error(unavailablePhotoNotice);
          const photoPrompt=handoff?.projectPrompt(X.promptForModel);'''),
        ('images:se.images,modelPrompt:X.promptForModel,',
         'images:se.images,modelPrompt:photoPrompt??X.promptForModel,preferModelPrompt:photoPrompt!==undefined,'
         'photoUnavailable:handoff?.photoUnavailable,'),
        _before('n.agent.streamFn=(e,n,r)=>{const i=r?.[PROVIDER_DEFERRED_TOOL_NAMES]',
                'const profileAgent=e.sessionAgentId;'),
        ('return withGuardedFetchBeforeRequest(y,()=>E(e,n,a))',
         'return withGuardedFetchBeforeRequest(y,()=>E(e,n,profileOptions(t,profileAgent,e,a)))'),
        # Reusing a cached request restores its old tool catalog with choice
        # "none". Profiled finalization must send no tools to the provider.
        ('const j=t.operation===`settled-tool-finalization`?readSettledTurnRequest(t):void 0;',
         'const j=!t.pantheonProfile&&t.operation===`settled-tool-finalization`?readSettledTurnRequest(t):void 0;'),
        ('if(!l())throw new MessageInjectionClosedError;p++;try{if(r?.steeringMode)',
         'if(!l())throw new MessageInjectionClosedError;n.pantheonPhotoHandoff?.invalidate();'
         'invalidateCalendarInstruction(n);p++;try{if(r?.steeringMode)'),
        _before('const resolveCleanupReason=()=>{const e=projectAgentRunAttemptTerminal(p.terminal)',
                'handoff?.invalidate();'),
    ),
    'attempt-transcript-helpers-B6jBpML8.mjs': (
        '6f94a763e2ab6a34c985193ec55d2b0987f23382daad22164de69e9cde0034e7',
        _before('function resolveModelPromptText(e){',
                'import {unavailablePhotoNotice} from "./pantheon-native-images.mjs";'),
        ('if(e.modelPrompt?.trim()&&e.text===e.transcriptPrompt)',
         'if(e.modelPrompt?.trim()&&(e.preferModelPrompt||e.text===e.transcriptPrompt))'),
        ('let p=f??(u===void 0?void 0:i?u:resolveModelPromptText({...e,text:u}));', '''
          if(e.photoUnavailable && f!==undefined) throw new Error(unavailablePhotoNotice);
          let p=f??(e.preferModelPrompt?resolveModelPromptText({...e,text:u}):
            u===void 0?undefined:i?u:resolveModelPromptText({...e,text:u}));'''),
        _before('modelPrompt:e.modelPrompt,prependContext:e.prependContext,',
                'preferModelPrompt:e.preferModelPrompt,photoUnavailable:e.photoUnavailable,'),
    ),
    'sessions-spawn-tool-DYaaV6rE.mjs': (
        '5b6e5f95fceadb97990a0dc6f48a57852c1289d6a80ffb214dceb015f1f6213b',
        _before('async function executeSessionsSend(e,t,',
                'import {calendarInstruction,delegateReply} from "./pantheon-image-reply.mjs";'
                'import {photoCaptionStart, photoDispatchMessage, photoTargetAgent} from "./pantheon-native-images.mjs";'
                'import {specialistStarted,specialistAccepted} from "./pantheon-telegram-reactions.mjs";'),
        _before('const{start:L,completion:R,registryCompletion:ee}=await dispatchSessionsSendFollowup(x,I,', '''
          if(!D && !t && J==='agent:zeus:main' && b===`agent:${K}:main`)
            specialistStarted(e.requesterTurnRunId,K,Z);'''),
        _before('if(!L.ok&&L.selfHeld&&N&&S)', 'specialistAccepted(Z,L);'),
        ('const{message:f,description:p}=readSessionsSendContent(n);', '''
          let photo;
          try { photo=e.pantheonNativePhotoHandoff?.(); }
          catch(error) { return sendFailure('forbidden',formatErrorMessage(error)); }
          const photoAgent=photo && photoTargetAgent(n.sessionKey);
          const photoKey=n.sessionKey;
          const textToHermes=!photo && photoKey==='agent:main:main' && n.timeoutSeconds===0 &&
            (n.mode===undefined || n.mode==='followup');
          if(photo) {
            if(!photoAgent || n.timeoutSeconds!==0 || n.mode!==undefined && n.mode!=='followup' ||
               n.label!==undefined || n.agentId!==undefined || n.watch===true || e.replyDestination ||
               e.senderIsOwner!==true || e.agentChannel!=='telegram' || e.agentSessionKey!=='agent:zeus:main')
              return sendFailure('forbidden','Invalid photo hand-off');
            r='followup';
          }
          const {message:f,description:p}=photo??readSessionsSendContent(n);'''),
        _before('const Y=q.store[q.canonicalKey];', '''
          if(photo && (V!==photoKey || z.key!==photoKey || K!==photoAgent || T!=='zeus' || J!=='agent:zeus:main'))
            return sendFailure('forbidden','Unverified photo endpoints');'''),
        ('sourceTool:`sessions_send`,...p?{sourceSummary:p}',
         'sourceTool:`sessions_send`,...photo?{sourcePromptPrefix:photoCaptionStart}:{},'
         '...photo?.instructionId?{telegramInstructionId:photo.instructionId}:{},...p?{sourceSummary:p}'),
        ('let w=annotateInterSessionPromptText(f,C);', '''
          const imageReplyId=!re&&!e.replyDestination&&e.senderIsOwner===true&&J==='agent:zeus:main'&&
            e.agentChannel==='telegram'&&delegateReply(e.pantheonImageReply,h.canonicalKey,
              textToHermes && e.agentSessionKey===J && h.canonicalKey===photoKey && h.agentId==='main' &&
              p===undefined ? f : undefined);
          if(imageReplyId)C.imageReplyId=imageReplyId;
          let w=photo?photoDispatchMessage(photo,C):annotateInterSessionPromptText(f,C);'''),
        _before('if(!D&&S?.status===`interrupted`', '''
          const nativeTarget=()=>!re && !D && b===photoKey && h.canonicalKey===photoKey &&
            h.agentId===photoAgent && !isSubagentSessionFromEntry(h.canonicalKey,S,D);
          if(photo && !nativeTarget()) return sendFailure('forbidden','Invalid photo recipient');'''),
        ('assertSourceCurrent:e?.assertSourceCurrent,assertAccessCurrent:$.assertCurrent',
         'assertSourceCurrent:photo?()=>{photo.assertCurrent();e.assertSourceCurrent?.()}:e?.assertSourceCurrent,'
         'assertAccessCurrent:$.assertCurrent'),
        _before('return targetEndpoint()}:void 0',
                'if(photo && !nativeTarget())throw new Error("Photo recipient changed");'),
        _before('if(Y?.completionOwnerSessionKey===h.canonicalKey)return await recordSessionsSendForRequester',
                'if(photo)_.attachments=photo.attachments;'),
        # A busy Hermes run has another request ID. Give this instruction
        # its own follow-up with the original sessions_send provenance.
        ('const c=await trySessionsSendActiveRunDelivery(e,n.ownChild);',
         'const c=e.sendParams.attachments||calendarInstruction(e.sendParams)?{}:'
         'await trySessionsSendActiveRunDelivery(e,n.ownChild);'),
    ),
    'allowed-updates-BRxbzDiY.mjs': (
        'cd2bd20ea64532b46072a737a050c9f38658589628e022e6c6c7197966d4e092',
        ('[`message_reaction`,`channel_post`,', '[`chat_member`,`message_reaction`,`channel_post`,'),
    ),
    'ingress-monitor-D1BYHVbg.mjs': (
        'a80e98ab37fbd0a1f26fe940a2e21925067ba387749a32285eb862941517da95',
        # A caller may supply cached facts instead of calling inspect(). The
        # gate must precede both branches, on the serialized admission lane.
        _before('const t=n.facts??await e.inspect(o);',
                'if(e.pantheonAdmit && await e.pantheonAdmit(o)!==true){i.push({kind:`ignored`});continue}'),
        ('const I=createChannelIngressAdmission({payload:n.payload,',
         'const I=createChannelIngressAdmission({pantheonAdmit:n.pantheonAdmit,payload:n.payload,'),
    ),
    'transport-status-BFEwY-mj.mjs': (
        '9ea9fa9fb9683058bf7035925c1786966244920ee03653165b56c128900a6207',
        ('allMedia:X?[t?{path:t.path,', 'allMedia:X?[t?{sourceMessageId:String(E.message_id),path:t.path,'),
        ('{kind:X.kind,unavailable:n}]:[]', '{sourceMessageId:String(E.message_id),kind:X.kind,unavailable:n}]:[]'),
        _before('...t!=null?{messageIdOverride:String(t)}:{},...promptContextBoundaryOptions(',
                'pantheonAlbumMessages:e.messages.map(({msg})=>msg),'),
        _before('function createTelegramIngressMonitor(e){',
                'import {admitTelegram} from "./pantheon-telegram-boundary.mjs";'),
        ('return createChannelIngressMonitor({queue:e.queue,inspect,', '''return createChannelIngressMonitor({
          pantheonAdmit:update=>admitTelegram(e.getConfig(),e.accountId,update),queue:e.queue,inspect,'''),
        _before('const J=buildTelegramConversationId({chatId:r,thread:L});', '''
        if (m.startsWith('ph:')) {
          const click = globalThis[Symbol.for('pantheon.telegram.callback')];
          if (!click || n.chat.type !== 'private' || n.forward_origin || n.message_thread_id ||
              n.from?.id !== o.me.id || f.from.is_bot || String(r) !== P ||
              !A.commands?.ownerAllowFrom?.includes(`telegram:${P}`)) return;
          const {route} = await resolveTelegramConversationRoute({cfg:A, accountId:e, chatId:r,
              senderId:P, isGroup:false, threadSpec:L});
          if (route.agentId !== 'zeus' || route.accountId !== e) return;
          const answer = await click(e, route.sessionKey, P, String(r), m, String(n.message_id));
          if (answer) {
            await clearRoutedCallbackButtons();
            await H.replyToCallbackChat(answer);
          }
          return;
        }'''),
    ),
    'images-BkC7d_Px.mjs': (
        '8ca74253985668e6fe0f545013a38e351b65572d5380bd1bd62ce28debcea79d',
        ('const v=m.flatMap(e=>e.kind===`offloaded`&&e.factIndex!==void 0?f.get(e.factIndex)??[]:[]);'
         'const y=new Set(v.map(t=>refDedupeKey(t,t.workspaceDir??e.workspaceDir)));'
         'const b=new Set(v.flatMap(e=>e.aliases.flatMap(e=>rawAliasDedupeKey(e)??[])));'
         'const x=detectImageReferences(e.prompt).filter(t=>!b.has(rawAliasDedupeKey(t.raw)??``)&&!y.has(refDedupeKey(t,e.workspaceDir)));', ''),
        (']:[]),...x];const loadRef=', ']:[])];const loadRef='),
        ('for(const e of x){const t=await loadRef(e);if(t)w.push({image:t,factIndex:null})}', ''),
    ),
    'primitives-CG4xXJyd.mjs': (
        'ea19cd68756b43b42abca17b35ced20ec63bb903674ab8ea40c363caa0be1a4c',
        _before('sourcePromptPrefix:Type.Optional(Type.String()),',
                'imageReplyId:Type.Optional(Type.String({maxLength:36})), '
                'telegramInstructionId:Type.Optional(Type.String({pattern:"^[1-9][0-9]{0,18}$"})), '),
    ),
    'input-provenance-BIqYY_sR.mjs': (
        '7251620c0073860fa2bd21c5d19e3ced238b2ec300a6515845dbc7c098ff6c23',
        ('`sourcePromptPrefix`,`sourceSummary`', '`sourcePromptPrefix`,`telegramInstructionId`,`imageReplyId`,`sourceSummary`'),
    ),
    'agent-scope-config-CnbR1gon.mjs': (
        'c4326938a918b16d7088fd628f91739a91014c398bb8b0115158643c0b26c10a',
        _before('function resolveAgentConfig(e,t){', 'import {admissionProfile} from "./pantheon-agent-profiles.mjs";'),
        ('const n=readAgentConfigEntry(e,t);if(!n)return;', '''
          let n=readAgentConfigEntry(e,t);if(!n)return;
          const profile=admissionProfile(normalizeAgentId(t),e);
          if (profile) n={...n,model:{primary:`${profile.provider}/${profile.route}`,fallbacks:[]},thinkingDefault:profile.effort};
        '''),
    ),
    'model-fallback-runner-B5UxepzI.mjs': (
        '13586aa01162f256e8eb625d2748d52e31957f7d4c1c9489a3307cc3c2e54b30',
        _before('async function runWithModelFallbackInternal(e,t){', 'import {pinRun} from "./pantheon-agent-profiles.mjs";'),
        _before('const r=resolveModelCandidateChain({cfg:e.cfg,agentId:e.agentId,', 'e=pinRun(e,e.cfg);'),
        _before('const i=n?.modelPolicy;', '''
          const checkRoute = candidates => {
            if (e.pantheonProfile && (candidates.length !== 1 || candidates[0].provider !== e.provider ||
                candidates[0].model !== e.model)) throw new Error('Unavailable household route');
          };
          checkRoute(r);'''),
        _before('await e.prepareCandidateChain?.(a);', 'checkRoute(a);'),
        ('a=u.candidates;const d=[...o?.attempts', 'a=u.candidates;checkRoute(a);const d=[...o?.attempts'),
    ),
    'tool-terminal-outcome-BpCb9r9w.mjs': (
        '0d0dcec709eecdb17adb526a77636237cc0760aafce59346479ed50c15e639b2',
        _before('function shouldTreatEmptyAssistantReplyAsSilent(e){',
                'import {intentionalSilence} from "./pantheon-native-images.mjs";'),
        _before('return resolveReplyCompletion(resolveReplyExpectation(e),t.silent?', '''
          if (t.silent && e.attempt.toolMetas?.length && resolveReplyExpectation(e)==='required')
            return !e.aborted && !e.timedOut && e.payloadCount===0 && intentionalSilence(e.attempt);'''),
        _before('const m=e.terminalReplyExpectation===`result-required`;', '''
          if (d.silent && d.nonVisibleEligibleForSilentReply && resolveReplyExpectation(e)==='required' &&
              intentionalSilence(t)) return null;'''),
    ),
}


def _read_pristine_file(path: Path) -> bytes:
    metadata = path.lstat()
    if not S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
        raise ValueError(f"Native image patch requires a regular file with one hard link: {path}")
    return path.read_bytes()


def patch_openclaw(package: Path) -> None:
    dist = package / 'dist'
    for directory in (package, dist):
        if not S_ISDIR(directory.lstat().st_mode):
            raise ValueError(f"Native image patch requires a real directory: {directory}")
    manifest = json.loads(_read_pristine_file(package / 'package.json'))
    if manifest.get('version') != VERSION:
        raise ValueError(f"Native image patch requires OpenClaw {VERSION}; found {manifest.get('version')!r}")
    if manifest.get('name') != 'openclaw':
        raise ValueError('Unexpected OpenClaw package identity')
    staged = {}
    for name, (digest, *replacements) in PATCHES.items():
        relative = Path(name)
        if relative.is_absolute() or '..' in relative.parts:
            raise ValueError(f'Invalid patch path: {name}')
        for parent in relative.parents:
            if not S_ISDIR((dist / parent).lstat().st_mode):
                raise ValueError(f'Native image patch requires a real directory: {parent}')
        path = dist / name
        data = _read_pristine_file(path)
        if sha256(data).hexdigest() != digest:
            raise ValueError(f"Native image patch rejected non-pristine OpenClaw chunk: {name}")
        pristine = text = data.decode('utf-8')
        for anchor, replacement in replacements:
            if pristine.count(anchor) != 1 or text.count(anchor) != 1:
                raise ValueError(f"Native image anchor is not unique in {name}: {anchor!r}")
            text = text.replace(anchor, replacement, 1)
        if replacements:
            staged[path] = text.encode('utf-8')
    additions = {}
    for name, source in HELPERS.items():
        path = dist / name
        if path.exists() or path.is_symlink():
            raise FileExistsError(path)
        additions[path] = Path(__file__).with_name(source).read_bytes()
    for path, data in additions.items():
        with path.open('xb') as stream:
            stream.write(data)
    for path, data in staged.items():
        path.write_bytes(data)
