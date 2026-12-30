import type {Origin, Result, Scope} from './contracts.ts';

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

type Ingredient = {name:string; quantity?:string; covered?:boolean};
type RecipeItem = {optional:boolean; current:Ingredient; alternatives:Map<string,Ingredient>};

function fields(value:unknown, allowed:string[]):value is Record<string,unknown> {
  return !!value && typeof value === 'object' && Object.getPrototypeOf(value) === Object.prototype &&
    Object.keys(value).every(key => allowed.includes(key));
}

function label(value:unknown):value is string {
  return typeof value === 'string' && value.length <= 120 && !!value.trim() && !/[\r\n?]/.test(value);
}

// The model resolves portions and meaning from this dinner's turns. Updates
// always address the original ingredient, even after an agreed substitution.
export function shoppingList(args:unknown):Result {
  const denied:Result = {status:'denied',data:{}};
  if (!fields(args,['ingredients','updates'])) return denied;
  const {ingredients,updates=[]} = args;
  if (!Array.isArray(ingredients) || !ingredients.length || !Array.isArray(updates)) return denied;
  const items = new Map<string,RecipeItem>();
  for (const row of ingredients) {
    if (!fields(row,['name','quantity','optional']) || !label(row.name)) return denied;
    const {quantity,optional=false} = row;
    if ((quantity !== undefined && !label(quantity)) || typeof optional !== 'boolean') return denied;
    const name = row.name.trim(), key = name.toLowerCase();
    if (items.has(key)) return denied;
    const current = {name,quantity:quantity?.trim()};
    items.set(key,{optional,current,alternatives:new Map([[key,current]])});
  }
  let question:string|undefined;
  for (const update of updates) {
    if (!fields(update,['name','quantity','replaceWith','covered','conflict']) || !label(update.name) ||
        Object.keys(update).length < 2) return denied;
    const item = items.get(update.name.trim().toLowerCase());
    if (!item) return denied;
    if ('conflict' in update) {
      if (update.conflict !== true || Object.keys(update).length !== 2) return denied;
      question ??= `Что решили по позиции «${item.current.name}»?`;
      continue;
    }
    if ('replaceWith' in update) {
      if (!label(update.replaceWith)) return denied;
      const name = update.replaceWith.trim(), key = name.toLowerCase();
      item.current = item.alternatives.get(key) ?? {name};
      item.alternatives.set(key,item.current);
    }
    if ('quantity' in update) {
      if (!label(update.quantity)) return denied;
      item.current.quantity = update.quantity.trim();
    }
    if ('covered' in update) {
      if (typeof update.covered !== 'boolean') return denied;
      item.current.covered = update.covered;
    }
  }
  if (question) return {status:'clarify',data:{question}};
  const required:Ingredient[] = [], optional:Ingredient[] = [];
  const names = new Set<string>();
  for (const {current:{name,quantity,covered},optional:extra} of items.values()) {
    if (names.has(name.toLowerCase())) return denied;
    names.add(name.toLowerCase());
    if (!covered) (extra ? optional : required).push(quantity ? {name,quantity} : {name});
  }
  return {status:'ok',data:{required,optional}};
}
