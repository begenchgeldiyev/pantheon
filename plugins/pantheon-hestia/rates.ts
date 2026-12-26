export type Quote={currency:string;date:string;nominal:number;amount:string;source:string};
type Provider=(currency:string,date:string)=>Promise<unknown>;

// Bind once to the configured provider. The provider never receives purchase data.
export function historicalRate(provider:Provider) {
  return async (currency:string,date:string):Promise<Quote|null>=>{
    if (typeof currency!=='string' || !/^[A-Z]{3}$/.test(currency) || currency==='RUB' ||
        typeof date!=='string' || !/^\d{4}-\d{2}-\d{2}$/.test(date)) return null;
    try {
      if (new Date(date).toISOString().slice(0,10)!==date) return null;
      const q=await provider(currency,date) as Quote;
      if (q.currency!==currency || q.date!==date || !Number.isSafeInteger(q.nominal) || q.nominal<1 ||
          q.nominal>1000000 || typeof q.amount!=='string' || !/^\d{1,9}(\.\d{1,12})?$/.test(q.amount) ||
          Number(q.amount)<=0 || typeof q.source!=='string' || !/^[A-Za-z0-9_-]{1,64}$/.test(q.source)) return null;
      return {currency,date,nominal:q.nominal,amount:q.amount,source:q.source};
    } catch {return null;}
  };
}
