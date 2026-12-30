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

test('cashback changes target a purchase and recipient and never add a retry twice',()=>{
  expect(guidance).toMatch(/budget\.list[^.]*покупк[^.]*cashback\[ID получателя\]/iu);
  expect(guidance).toContain('budget.cashback {ref,revision,recipient:ID,expected?,received?,expectedDate?,receivedDate?,final?}');
  expect(guidance).toMatch(/expected[^.]*обещали[^.]*received[^.]*всего[^.]*начислили/iu);
  expect(guidance).toMatch(/повторе[^.]*budget\.list[^.]*дважды/iu);
  expect(guidance).toMatch(/это всё[^.]*received:"150",final:true/iu);
  expect(guidance).toContain('final:false');
});

test('cashback guidance distinguishes discounts, confirmed spending and forecasts',()=>{
  expect(guidance).toMatch(/скидку не [^.]*кешбэк/iu);
  expect(guidance).toMatch(/дата[^.]*не подтверждает начисление/iu);
  expect(guidance).toMatch(/напоминание[^.]*только по прямой просьбе/iu);
  expect(guidance).toMatch(/фактические расходы \(cashback\.net\).*ещё ждём \(cashback\.expected\).*прогноз расходов \(cashback\.forecast\)/iu);
});
