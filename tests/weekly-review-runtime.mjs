// Offline only. Run with: node tests/weekly-review-runtime.mjs /path/to/openclaw.tgz
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";

assert.equal(process.argv.length, 3, "provide the pristine OpenClaw .tgz path");
const { openclaw } = JSON.parse(readFileSync(new URL("../deploy/releases.json", import.meta.url)));
// Give tar the very same bytes we verified. Never load the package or write its files.
const archive = readFileSync(process.argv[2]);
assert.equal(createHash("sha256").update(archive).digest("hex"), openclaw.sha256, "OpenClaw checksum mismatch");
const chunks = [
  "utf16-slice-DA3Mllbx",
  "agent-run-terminal-reply-CGvb8cOU",
  "sessions-spawn-tool-DYaaV6rE",
  "service-DfzKyWTC",
  "server-cron-CSOf2-r2",
  "isolated-agent-C1isr3sG",
];
const source = execFileSync("tar", ["-xzOf", "-", ...chunks.map(name => `package/dist/${name}.mjs`)], {
  input: archive, encoding: "utf8", env: { PATH: process.env.PATH },
});

// Deliberately pin the minified boundaries. Reinspect them on every release change.
function between(start, end) {
  const i = source.indexOf(start);
  assert.ok(i >= 0 && i === source.lastIndexOf(start), `expected one ${start}`);
  const j = source.indexOf(end, i + start.length);
  assert.ok(j > i, `missing ${end}`);
  return source.slice(i, j);
}
const utf16 = between("function isHighSurrogate(", "export{");
const limit = between("const AGENT_RUN_TERMINAL_REPLY_MAX_CHARS=", ";");
const sanitize = between("function sanitizeAgentRunTerminalReply(", "function filterAgentRunTerminalPayloadsForPresentation(");
const resolve = between("async function resolveSessionsSendReply(", "function resolveSessionDeliveryTargetFromKey(");
const terminal = runInNewContext(`${utf16}\n${limit};\n(${sanitize})`, {
  Buffer,
  stripInternalMetadataForDisplay: text => text, // Plain synthetic JSON has no metadata.
});
const resolveReply = runInNewContext(`(${resolve})`, {
  sanitizeAgentRunTerminalReply: terminal,
  readLatestAssistantReply: async fixture => fixture.latest,
});

const snow = "🌨".repeat(2047);
const exact = JSON.stringify(snow);
assert.equal(exact.length, 4096);
assert.equal(terminal(exact).text, exact);
const over = JSON.stringify(snow + "x");
assert.equal(over.length, 4097);
assert.equal(terminal(over).text, over.slice(0, 4095) + "…");

// A marker must never leave half of a surrogate pair behind.
const split = JSON.stringify("x" + snow);
assert.equal(terminal(split).text, split.slice(0, 4094) + "…");

const raw = JSON.stringify(Array.from({ length: 250 }, (_, i) => ({
  id: `entry-${i}`, at: "2026-12-22T12:00:00+07:00", text: "Прогулка 🌨️",
})));
assert.equal(raw.length, 18391);
const terminalReply = terminal(raw);
assert.equal(terminalReply.disposition, "visible");
assert.equal(terminalReply.text, raw.slice(0, 4095) + "…");
const wait = { terminalReply, replyText: terminalReply.text };
const recovered = await resolveReply(wait, { latest: raw });
assert.equal(recovered.replyText, raw);
assert.equal(recovered.replyTruncated, undefined);
for (const latest of [undefined, "[]"]) {
  const result = await resolveReply(wait, { latest });
  assert.equal(result.replyTruncated, true);
  assert.equal(result.replyText, terminalReply.text);
  assert.throws(() => JSON.parse(result.replyText), SyntaxError);
}
console.log(`OpenClaw ${openclaw.version}: 4096 UTF-16 units intact, 4097 clipped. ` +
  `${raw.length} → ${terminalReply.text.length} including …, matching fallback restored JSON, missing/mismatched fallback left invalid JSON.`);

// Static scheduler contract only. The provenance object alone cannot rule out manual runs.
for (const fragment of [
  "runIsolatedAgentJob({occurrence:n,manualRun:i?.manualRun,",
  "const{job:n}=t;const{agentId:r,cfg:i}=e.resolveCronAgent(n.agentId)",
  'const{runCronIsolatedAgentTurn:o}=await import(`./isolated-agent-C1isr3sG.mjs`);' +
    'return await o({...t,cfg:i,deps:e.deps,cronStorePath:e.storePath,agentId:r,sessionKey:`cron:${n.id}`,trigger:`cron`,',
  "const{baseSessionKey:_,usesDetachedRunSession:v,agentSessionKey:y,sourceSessionKey:b," +
    "permissionSourceSessionKey:x,depthSourceSessionKey:S}=resolveCronRunSessionKeys({job:n.job,sessionKey:n.sessionKey,agentId:f,cfg:h})",
  'const o=v||_.startsWith(`cron:`);',
  "const c=await prepareCronSession({cfg:h,sessionKey:y,",
  'const D=c.sessionEntry.sessionId;const currentRunSessionId=()=>c.sessionEntry.sessionId??D;const O=o?c.resumeKey??`${y}:run:${D}`:y;',
  "runSessionId:D,currentRunSessionId,runSessionKey:O,",
  'const P=n.job.payload.kind===`agentTurn`?{...n.job.payload,toolsAllow:resolveCronRunToolsAllow(n.job)}:null;',
  "isExternalHook:ue,commandBody:de}=await prepareCronAutomationPrompt(",
  'inputProvenance:P&&!ue?{kind:`internal_system`,sourceTool:`cron`,sourcePromptPrefix:le,jobId:n.job.id,runId:D,sourceSessionKey:O}:void 0',
  "const t=randomUUID();const r=s.context.cronSession.sessionEntry.sessionId;",
  "executeAdmittedCronRun=()=>o({...s.context,occurrence:e.occurrence,runId:t,",
]) assert.ok(source.includes(fragment), `review changed cron binding: ${fragment}`);
console.log("Isolated cron source binds job, run session ID and key. Execution UUID and manualRun are separate.");
