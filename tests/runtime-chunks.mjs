// Only used by the disconnected replay. Keep the October fixture names so
// the same behavioral assertions run on both distributions.
import {join} from 'node:path';
import {readFileSync} from 'node:fs';

const chunks = {
  'images-BCeXIEbB.mjs':['images-BkC7d_Px.mjs'],
  'local-roots-DAf_qitH.mjs':['local-roots-BoNQTs5d.mjs'],
  'media-note-YyltUgNU.mjs':['media-note-CCtgV139.mjs'],
  'input-provenance-D1LHo5Qj.mjs':['input-provenance-BIqYY_sR.mjs',{a:'s',s:'l',h:'S'}],
  'sessions-spawn-tool-COq67gBu.mjs':['sessions-spawn-tool-DYaaV6rE.mjs',{o:'a'}],
  'session-participant-recording-Wq6KUm57.mjs':['session-participant-recording-D1lehhbv.mjs'],
  'session-store-runtime-DrlYbn_f.mjs':['session-store-runtime-5yNAVEq8.mjs',{w:'D'}],
  'session-transcript-runtime-C-wtXHOI.mjs':['session-transcript-runtime-DzkBua3b.mjs'],
  'gateway-caller-context-4PMKhr4G.mjs':['gateway-caller-context-DyUZPT5B.mjs',{f:'m',o:'a'}],
  'agent-run-registry-Dvv4_0by.mjs':['agent-run-registry-state-mhcs8jF8.mjs',{f:'a'}],
  'session-create-root-BJquoCws.mjs':['attachment-normalize-CWoRzQa2.mjs',{_:'t'}],
  'chat-attachments-CA76hdKV.mjs':['chat-attachments-D72HAfGT.mjs'],
  'runtime-snapshot-vj1MIh8M.mjs':['runtime-snapshot-CHOx-IX-.mjs'],
  'media-facts-rQp1pjHH.mjs':['media-facts-BVajJWo5.mjs',{l:'d'}],
  'current-turn-images-BCStwwDj.mjs':['current-turn-images-JnotObsR.mjs'],
  'user-turn-transcript-DgrnXALb.mjs':['user-turn-transcript-BmuuhEhJ.mjs',{t:'n'}],
  'source-turn-id-Dx7zQJ9W.mjs':['source-turn-id-Bf7Eiy7X.mjs'],
  'helpers-i7DpkAy4.mjs':['helpers-CuzSXHEV.mjs',{M:'A',z:'I',S:'x'}],
  'attempt-system-prompt-prepare-BFRZxKas.mjs':['attempt-transcript-helpers-B6jBpML8.mjs',{h:'x'}],
  'session-actor-memory-owner-C3pnd6d2.mjs':['session-pending-input-value-APMSumoT.mjs'],
  'session-transcript-summary-DzHZunuW.mjs':['session-transcript-summary-8HUvgfRO.mjs'],
  'user-turn-transcript.metadata-CtXLmxDa.mjs':['user-turn-transcript.metadata-CK4WY9yk.mjs'],
  'store-BSH_8q1Q.mjs':['store-DKbP-apa.mjs',{i:'a'}],
  'bot-message-B569oFnK.mjs':['bot-message-DuSSSVSt.mjs',{y:'w'}],
  'dispatch-from-config-iu2vUte6.mjs':['dispatch-from-config-CQj6OT5s.mjs'],
  'hook-runner-global-BPBF8O1X.mjs':['hook-runner-global-YRRt-fIR.mjs',{a:'o'}],
  'runtime-DbAbpcIy.mjs':['runtime-Dn2DfHFr.mjs'],
  'registry-empty-mS6HujHb.mjs':['registry-empty-zFwjoaX9.mjs'],
  'runtime-DafGL1dY.mjs':['runtime-f0I8QO6W.mjs'],
  'runtime-D5-O49JR.mjs':['runtime-CbrGwB_E.mjs'],
  'agent-runner-run-3xhrTB12.mjs':['agent-runner-run-CNAUVUvb.mjs'],
  'reply-operation-run-state-BQata21S.mjs':['reply-operation-run-state-4qmC7_rA.mjs'],
  'host-private-capabilities-eTr803c9.mjs':['host-private-capabilities-Dw0-B9iW.mjs'],
  'agent-runner-failure-reply-CxNfPykt.mjs':['agent-runner-failure-reply-DJ-iUa8l.mjs',{o:'a'}],
  'embedded-agent-BgECZgbU.mjs':['embedded-agent-Cz541iAf.mjs',{t:'n'}],
  'agent-run-terminal-outcome-DnMwCZEv.mjs':['agent-run-terminal-outcome-i6dkQ2ft.mjs'],
  'error-Bcp4ZyOv.mjs':['error-CmGjnyNm.mjs',{n:'o'}],
  'transport-status-DiKPKDxR.mjs':['transport-status-BFEwY-mj.mjs'],
  'admitted-run-context-CSEnDWW9.mjs':['admitted-run-context-CnRuZsDT.mjs',{c:'D'}],
  'gateway-scheduler-B_bclMMV.mjs':['gateway-scheduler-BDtkCQWh.mjs'],
  'agent-bundle-mcp-manager-api-CJ5AVec4.mjs':['agent-bundle-mcp-manager-api-fr_Sz6HY.mjs',{d:'u'}],
  'agent-run-terminal-outcome-BOQC0T2X.mjs':['agent-run-terminal-outcome-BTombmEJ.mjs',{n:'r'}],
};

export function fixtureChunks(runtime) {
  const {version} = JSON.parse(readFileSync(join(runtime,'package.json')));
  if (!['2026.10.10','2026.12.20'].includes(version)) throw new Error('Unsupported runtime fixture');
  const december = version === '2026.12.20';
  const entry = chunk => (december && chunks[chunk]) || [chunk];
  const load = async chunk => {
    const [name, aliases] = entry(chunk);
    const mod = await import(join(runtime,'dist',name));
    if (!aliases) return mod;
    const result = {...mod};
    for (const [key,id] of Object.entries(aliases)) {
      if (!(id in mod)) throw new Error(`Missing export ${id} in ${name}`);
      result[key] = mod[id];
    }
    return result;
  };
  return {december,load,filename:chunk => entry(chunk)[0]};
}
