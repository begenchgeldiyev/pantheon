import type {Origin, Scope} from './contracts.ts';

const kinds = ['preference','date','place','film','plan','expense','joke','summary'] as const;
type Shared = {ref:string; revision:number; subject:string; kind:typeof kinds[number]; value:string};
export type Fact = (Scope & Shared) | (Origin & {kind:'turn'; value:string});
export type TopicContext = {topic:string; facts:Shared[]; turns:{actor:string; value:string}[]};

// Facts come from the scoped store. Only transient native turns can carry raw text.
export function topicContext(origin:Origin, facts:Fact[]):TopicContext {
  const context:TopicContext = {topic:origin.topic,facts:[],turns:[]};
  for (const row of facts) {
    if (row.account !== origin.account || row.forum !== origin.forum || typeof row.value !== 'string') continue;
    if (row.kind === 'turn') {
      if (row.topic === origin.topic && row.epoch === origin.epoch) {
        context.turns.push({actor:row.actor,value:row.value});
      }
    } else if (kinds.includes(row.kind)) {
      const {ref,revision,subject,kind,value} = row;
      context.facts.push({ref,revision,subject,kind,value});
    }
  }
  return context;
}
