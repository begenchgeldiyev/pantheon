import {test, expect} from 'bun:test';
import {shoppingList,topicContext} from './context';

const origin = {account:'fixture',forum:'-100111',actor:'123',topic:'34',epoch:2,update:'21',message:'20'};
const common = {...origin,topic:'55',subject:'123',revision:2,ref:'f1',kind:'preference' as const,
  value:'без кинзы',attachment:'secret.jpg',body:'переписка'};

test('food preference travels but transcript stays', () => {
  const context = topicContext(origin,[common,{...common,kind:'turn',value:'рецепт'},
    {...common,kind:'turn',topic:'34',value:'Куда поедем?'},
    {...common,account:'other',value:'чужое'}, {...common,forum:'-100222',value:'другое'},
    {...common,kind:'turn',topic:'34',epoch:1,value:'старое'}]);
  expect(context).toEqual({topic:'34',facts:[{ref:'f1',kind:'preference',subject:'123',revision:2,value:'без кинзы'}],
    turns:[{actor:'123',value:'Куда поедем?'}]});
});

test('a shared joke remains distinct from a plan; private memory is not a fact', () => {
  const context = topicContext(origin,[{...common,kind:'joke'}, {...common,subject:'both',ref:'f2',kind:'plan'},
    {...common,kind:'owner' as never,value:'private'}]);
  expect(context.facts.map(f => [f.kind,f.subject])).toEqual([['joke','123'],['plan','both']]);
});

test('the pasta list reflects stock, package size and a purchase without a price', () => {
  const ingredients = [{name:'макароны'},{name:'томаты'},{name:'сыр'}];
  const stock = {name:'Макароны',covered:true};
  const pack = {name:'сыр',quantity:'маленькая упаковка'};
  const bought = {name:'сыр',covered:true};
  const first = {ingredients,updates:[stock,pack]};
  const expected = {status:'ok',data:{required:[{name:'томаты'},pack],optional:[]}};
  expect(shoppingList(first)).toEqual(expected);
  expect(shoppingList({ingredients,updates:[stock,pack,bought,bought]})).toEqual({
    status:'ok',data:{required:[{name:'томаты'}],optional:[]}});
  expect(shoppingList({ingredients,updates:[stock,pack,bought,{name:'томаты',covered:true}]})).toEqual({
    status:'ok',data:{required:[],optional:[]}});
  expect(shoppingList(first)).toEqual(expected);
  expect(shoppingList({ingredients:[{name:'сыр'},{name:'яйца',quantity:'4 шт.'}]})).toEqual({
    status:'ok',data:{required:[{name:'сыр'},{name:'яйца',quantity:'4 шт.'}],optional:[]}});
});

test('agreed portions, substitutes and optional extras keep only applicable quantities', () => {
  const ingredients = [{name:'рис',quantity:'1 стакан'},{name:'сливки',quantity:'200 мл'},{name:'зелень',optional:true}];
  const replacement = {name:'сливки',replaceWith:'йогурт'};
  const updates = [{name:'рис',quantity:'2 стакана'},{name:'сливки',covered:true},replacement];
  expect(shoppingList({ingredients,updates})).toEqual({status:'ok',data:{
    required:[{name:'рис',quantity:'2 стакана'},{name:'йогурт'}],optional:[{name:'зелень'}]}});
  expect(shoppingList({ingredients,updates:[...updates,{name:'сливки',covered:true},replacement]})).toEqual({
    status:'ok',data:{required:[{name:'рис',quantity:'2 стакана'}],optional:[{name:'зелень'}]}});
});

test('reversing a substitution restores the original stock and quantity', () => {
  const ingredients = [{name:'молоко',quantity:'500 мл'}];
  const reversal = [{name:'молоко',replaceWith:'кефир'},{name:'молоко',replaceWith:'молоко'}];
  expect(shoppingList({ingredients,updates:[{name:'молоко',covered:true},...reversal]})).toEqual({
    status:'ok',data:{required:[],optional:[]}});
  expect(shoppingList({ingredients,updates:reversal})).toEqual({
    status:'ok',data:{required:ingredients,optional:[]}});
});

test('each optional substitute keeps its latest quantity and stock across repeated switches', () => {
  const ingredients = [{name:'молоко',quantity:'500 мл',optional:true}];
  const kefir = {name:'Молоко',replaceWith:'кефир'};
  const milk = {name:'молоко',replaceWith:'молоко'};
  const updates = [kefir,{name:'молоко',quantity:'250 мл',covered:true},milk,
    {name:'молоко',replaceWith:'КЕФИР'},kefir];
  expect(shoppingList({ingredients,updates})).toEqual({status:'ok',data:{required:[],optional:[]}});
  expect(shoppingList({ingredients,updates:[...updates,{name:'молоко',covered:false},milk,kefir]})).toEqual({
    status:'ok',data:{required:[],optional:[{name:'кефир',quantity:'250 мл'}]}});
});

test('unresolved disagreements yield one question and no guessed list', () => {
  const ingredients = [{name:'сыр'},{name:'масло'}];
  const updates = ingredients.map(({name}) => ({name,conflict:true}));
  expect(shoppingList({ingredients,updates})).toEqual({status:'clarify',data:{question:'Что решили по позиции «сыр»?'}});
  expect(shoppingList({ingredients,updates:[...updates,null]}).status).toBe('denied');
});

test('invalid shopping requests fail closed', () => {
  const ingredients = [{name:'сыр'}];
  for (const args of [null,{},{ingredients:[]},{ingredients,topic:'55'},{ingredients,updates:null},
    {ingredients:[...ingredients,{name:'рис'}],updates:[{name:'рис',replaceWith:'сыр'}]},
    ...[null,{name:' '},{name:'хлеб',optional:1},{name:'рис',quantity:''},{name:'лук',covered:true},{name:' СЫР '}]
      .map(row => ({ingredients:[...ingredients,row]})),
    ...[null,{name:'сыр'},{name:'хлеб',covered:true},{name:'сыр',covered:'да'},{name:'сыр',quantity:1},
      {name:'сыр',replaceWith:''},{name:'сыр',conflict:true,covered:true},{name:'сыр',actor:'123'}]
      .map(row => ({ingredients,updates:[row]}))]) {
    expect(shoppingList(args)).toEqual({status:'denied',data:{}});
  }
});
