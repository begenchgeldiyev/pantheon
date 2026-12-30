import {test,expect} from 'bun:test';
import {guidance} from './index.ts';

test('an unclear transfer needs only the missing purchase or repayment detail',()=>{
  expect(guidance).toMatch(/неясно[^.]*покупк[^.]*вернуть[^.]*уточни только/iu);
  expect(guidance).toMatch(/не [^.]*перевод[^.]*подарком[^.]*долгом/iu);
});

test('gift corrections and the two spending views use the shared budget',()=>{
  expect(guidance).toMatch(/budget\.correct[^.]*gift:null/);
  expect(guidance).toMatch(/budget\.totals[^.]*продавцу[^.]*payers[^.]*вклад[^.]*contributions/iu);
});
