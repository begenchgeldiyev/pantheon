import {test, expect} from 'bun:test';
import {topicContext} from './context';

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
