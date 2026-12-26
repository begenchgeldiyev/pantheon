import {expect, test} from 'bun:test';
import {spawnSync} from 'node:child_process';
import examples from '../../tests/fixtures/hestia/contracts.json';
import {command, result} from './contracts';

test('contract round trip through Python and TypeScript', () => {
  const records = [command(examples.turn), command(examples.scheduled), result(examples.created), result(examples.uncertain)];
  const run = spawnSync('python3', ['-c', `
import json, sys
from hestia_state import command, result
a,b,c,d=json.load(sys.stdin)
for invalid in [dict(a,v=2),dict(b,source=dict(b['source'],actor='123'))]:
    try: command(invalid)
    except ValueError: continue
    raise SystemExit('invalid envelope accepted')
print(json.dumps([command(a),command(b),result(c),result(d)]))`], {
    cwd: `${import.meta.dir}/../../bin/pantheon_ops`, input: JSON.stringify(records), encoding: 'utf8',
  });
  expect(run.status,run.stderr).toBe(0);
  const [a,b,c,d] = JSON.parse(run.stdout);
  expect([command(a),command(b),result(c),result(d)]).toEqual(Object.values(examples));
});

test('rejects ambiguous sources, malformed IDs and unknown envelope fields', () => {
  const {turn, scheduled} = examples;
  for (const change of [{actor:123},{forum:'100'},{topic:'1'},{topic:'03'},{actor:'９'}, {message:'1\n'},
    {update:'0'}, {epoch:2**53}, {scope:scheduled.source.scope}]) {
    expect(() => command({...turn, source:{...turn.source,...change}})).toThrow();
  }
  for (const change of [{v:2},{v:true},{item:''},{revision:-1},{args:[]},{args:{x:Infinity}},{agent:'zeus'},
    {source:{...scheduled.source,scope:{...scheduled.source.scope,actor:'123'}}}]) {
    expect(() => command({...turn,...change})).toThrow();
  }
  for (const change of [{status:'delivered'}, {provider:'private'}, {data:{error:'private'}}]) {
    expect(() => result({...examples.uncertain,...change})).toThrow();
  }
});
