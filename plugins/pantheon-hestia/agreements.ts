import type {Origin} from './contracts.ts';

// Constructed from admitted messages and a versioned proposal by the trusted
// adapter. The proposal revision changes on every edit, including itinerary edits.
export type Proposal = {id:string;revision:number;op:'create'|'move'|'cancel';pair:readonly [string,string];
  requester:string;issued:number;expires:number;now:number;complete:boolean;booking:boolean;alternative?:boolean};
export type Evidence = {origin:Origin;id:string;revision:number;intent:'suggest'|'agree'|'request'|'confirm';
  at:number;original:boolean};
export type Decision = 'allow'|'clarify';

export function authorizePlan(origin:Origin, evidence:Evidence[], plan:Proposal):Decision {
  if (plan.complete !== true || !['create','move','cancel'].includes(plan.op) || typeof plan.booking !== 'boolean' ||
      !plan.id || ![plan.issued,plan.now,plan.expires,plan.revision].every(Number.isSafeInteger) ||
      plan.issued > plan.now || plan.now >= plan.expires || plan.pair.length !== 2 || plan.pair[0] === plan.pair[1] ||
      !plan.pair.includes(plan.requester) || !plan.pair.includes(origin.actor)) return 'clarify';
  const valid = evidence.filter(({origin:o,id,revision,at,original}) => original === true &&
    id === plan.id && revision === plan.revision && Number.isSafeInteger(at) && plan.issued <= at && at <= plan.now &&
    o.account === origin.account && o.forum === origin.forum && o.topic === origin.topic && o.epoch === origin.epoch &&
    plan.pair.includes(o.actor));
  const matches = valid.filter(e => e.origin.message === origin.message);
  if (matches.length !== 1 || matches[0].origin.actor !== origin.actor || matches[0].origin.update !== origin.update)
    return 'clarify';
  const current = matches[0];
  if (plan.op === 'cancel' || plan.booking) {
    return current.intent === 'confirm' && current.at > plan.issued &&
      (plan.op !== 'cancel' || origin.actor === plan.requester) ? 'allow' : 'clarify';
  }
  if (plan.alternative && valid.some(e=>e.intent==='request' && e.origin.actor===plan.requester &&
      e.origin.message!==origin.message)) {
    return current.intent==='confirm' && origin.actor===plan.requester ? 'allow' : 'clarify';
  }
  if (current.intent === 'request' && !plan.alternative) return 'allow';
  return current.intent === 'agree' && valid.some(e => e.intent === 'agree' && e.at <= current.at &&
    e.origin.actor !== origin.actor && e.origin.message !== origin.message) ? 'allow' : 'clarify';
}
