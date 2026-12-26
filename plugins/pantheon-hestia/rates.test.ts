import {test,expect} from 'bun:test';
import {historicalRate} from './rates';

test('historical quote only, no fallback to another date or disclosure of purchase details',async()=>{
  const calls:string[][]=[];
  const quote={date:'2026-07-12',currency:'LKR',nominal:100,amount:'24.051',source:'fixture'};
  const lookup=historicalRate(async(...args)=>{calls.push(args);return quote;});
  expect(await lookup('LKR',quote.date)).toEqual(quote);
  expect(await lookup('LKR','2026-07-11')).toBeNull();
  expect(await lookup('USD',quote.date)).toBeNull();
  expect(await lookup('USD','2026-02-29')).toBeNull();
  expect(await lookup('USD private',quote.date)).toBeNull();
  expect(calls).toEqual([['LKR',quote.date],['LKR','2026-07-11'],['USD',quote.date]]);
  for(const invalid of [{nominal:0},{amount:'NaN'},{amount:'-1'},{amount:24.1},{source:'https://private'}])
    expect(await historicalRate(async()=>({...quote,...invalid}))('LKR',quote.date)).toBeNull();
  expect(await historicalRate(async()=>{throw Error('offline');})('LKR',quote.date)).toBeNull();
});
