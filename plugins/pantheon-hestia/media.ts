import type {Origin} from './contracts.ts';
import type {Part} from './outbound.ts';

export type TrustedMedia={origin:Origin;album?:string;created:number;ref:string;mime:string};
type Frame={data:string;at?:number;page?:number};
type Decoded={images:Frame[];text?:string;audio?:string;sampled?:boolean};
type Analysis={itinerary?:Record<string,string>;purchase?:Record<string,string>};
export type MediaIO={now:number;retention:number;read:(item:TrustedMedia)=>Promise<Decoded>;
  authorized:(origin:Origin,expires:number)=>Promise<boolean>;
  transcribe:(audio:string)=>Promise<string>;analyze:(item:Decoded,transcript:string)=>Promise<Analysis>};
type Item={origin:Origin;album?:string;expires:number;message:string;images:Frame[];text:string;transcript:string;sampled:boolean;
  candidates:{itinerary?:Record<string,string|boolean>;purchase?:Record<string,string>}};
export type MediaContext={clarify:boolean;items:Item[]};

function pick(value:Record<string,string>,names:string[]) {
  return Object.fromEntries(names.filter(k=>typeof value[k]==='string' && value[k].length<=128).map(k=>[k,value[k]]));
}

export async function prepareMedia(origin:Origin,media:TrustedMedia[],io:MediaIO):Promise<MediaContext> {
  const unavailable={clarify:true,items:[]};
  if (!media.length || media.length>10 || !Number.isSafeInteger(io.now) || !Number.isSafeInteger(io.retention) ||
      io.retention<=0 || io.retention>604800 || !media.some(m=>m.origin.message===origin.message && m.origin.update===origin.update))
    return unavailable;
  const seen=new Set<string>();
  for (const {origin:o,created,album,ref} of media) {
    if (o.account!==origin.account || o.forum!==origin.forum || o.actor!==origin.actor || o.topic!==origin.topic ||
        o.epoch!==origin.epoch || !Number.isSafeInteger(created) || created>io.now || created+io.retention<=io.now ||
        (media.length>1 && (!album || album!==media[0].album)) || !/^[\w-]{1,128}$/.test(ref) || seen.has(ref)) return unavailable;
    seen.add(ref);
  }
  const items:Item[]=[];
  try {
    for (const {origin,created,album,ref,mime} of media) {
      const current=()=>io.authorized(origin,created+io.retention);
      if (await current()!==true) return unavailable;
      const decoded=await io.read({origin,created,album,ref,mime});
      if (await current()!==true) return unavailable;
      const transcript=decoded.audio?await io.transcribe(decoded.audio):'';
      if ((!decoded.images.length && !decoded.text?.trim() && !transcript.trim()) || await current()!==true) return unavailable;
      const {itinerary,purchase}=await io.analyze(decoded,transcript);
      if (await current()!==true) return unavailable;
      const candidates:Item['candidates']={};
      if (itinerary) candidates.itinerary={...pick(itinerary,['flight','from','to','departure','arrival','fromZone','toZone']),tentative:true};
      if (purchase) candidates.purchase=pick(purchase,['amount','currency','date','category']);
      items.push({origin:{...origin},album,expires:created+io.retention,message:origin.message,
        images:decoded.images,text:decoded.text??'',transcript,sampled:decoded.sampled===true,candidates});
    }
    // The album is one context: even the last async check must respect its earliest expiry.
    const deadline=Math.min(...items.map(item=>item.expires));
    for (const item of items) if (await io.authorized(item.origin,deadline)!==true) return unavailable;
    return {clarify:false,items};
  } catch { return unavailable; }
}

export async function voiceReply(voice:boolean,answer:string,details:string,
    synthesize:(text:string)=>Promise<string>):Promise<Part[]> {
  if (voice && answer.trim()) {
    try {
      const ref=await synthesize(answer);
      if (/^[\w-]{1,128}$/.test(ref)) {
        const parts:Part[]=[{kind:'voice',ref}];
        if (details.trim()) parts.push({kind:'text',text:details});
        return parts;
      }
    } catch { /* No submission yet. Text is still safe. */ }
  }
  return [{kind:'text',text:answer===details?answer:[answer,details].filter(Boolean).join('\n')}];
}
