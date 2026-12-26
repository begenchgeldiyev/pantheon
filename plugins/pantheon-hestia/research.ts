const kinds={flights:'авиабилеты',concert:'билеты на концерт',hotel:'отели',series:'выход серий',
  film:'кино',food:'рестораны',travel:'путешествия',general:'информация'};
export type PublicCriteria={kind:keyof typeof kinds;subjects:string[];month?:string};
export type Source={title:string;url:string;snippet:string;untrusted:true};
export type SearchIO={allowed:()=>Promise<boolean>;publicTerms:ReadonlyMap<string,string>;
  search:(query:string)=>Promise<unknown[]>};

function cited(row:unknown):Source|null {
  if (!row || typeof row!=='object') return null;
  const {title,url,snippet}=row as Record<string,unknown>;
  if (typeof title!=='string' || !title.trim() || typeof url!=='string' || url.length>2048 ||
      typeof snippet!=='string' || !snippet.trim()) return null;
  try {
    const u=new URL(url);
    if (u.protocol!=='https:' || u.username || u.password || u.port ||
        !/^[a-z0-9.-]+\.[a-z]{2,}$/.test(u.hostname) || /\.(local|internal|localhost|lan|home)$/.test(u.hostname)) return null;
    return {title:title.slice(0,200),url:u.href,snippet:snippet.slice(0,800),untrusted:true};
  } catch {return null;}
}

// Only the vetted public catalog supplies text. Neither model input nor a
// search result can add a term, a booking reference or a URL to this catalog.
export async function searchPublic(criteria:PublicCriteria,io:SearchIO):Promise<Source[]> {
  if (!criteria || Object.getPrototypeOf(criteria)!==Object.prototype ||
      Object.keys(criteria).some(k=>!['kind','subjects','month'].includes(k)) ||
      typeof criteria.kind!=='string' || !Object.hasOwn(kinds,criteria.kind) ||
      !Array.isArray(criteria.subjects) || !criteria.subjects.length || criteria.subjects.length>6 ||
      (criteria.month!==undefined && (typeof criteria.month!=='string' || !/^20\d\d-(0[1-9]|1[0-2])$/.test(criteria.month)))) return [];
  const terms=[kinds[criteria.kind]];
  for (const id of criteria.subjects) {
    const term=io.publicTerms.get(id);
    if (typeof id!=='string' || !term || term.length>80 || /[:@/\r\n]/.test(term)) return [];
    terms.push(term);
  }
  if (criteria.month) terms.push(criteria.month);
  if (await io.allowed()!==true) return [];
  const rows=await io.search(terms.join(' '));
  if (!Array.isArray(rows) || await io.allowed()!==true) return [];
  return rows.slice(0,20).map(cited).filter((s):s is Source=>!!s).slice(0,8);
}
