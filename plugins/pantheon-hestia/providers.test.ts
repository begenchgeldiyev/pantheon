import {test,expect} from 'bun:test';
import {mkdtempSync,readFileSync,rmSync} from 'node:fs';
import {execFileSync} from 'node:child_process';
import {createServer} from 'node:https';
import {once} from 'node:events';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {Providers} from './providers.ts';

const settings={account:'test',forum:'-100111',bot:'33',pair:['11','22'] as [string,string],terms:{tea:'чай'},topics:{general:'General'},watchRules:[]};
const secrets={telegram:'33:fixture',service:'https://127.0.0.1:8443',token:'a'.repeat(64),voice:'jane/good'};

test('service CA cannot authorize another host, port or path',()=>{
  expect(()=>new Providers(settings,secrets)).toThrow();
  for(const service of ['https://localhost','https://example.org','https://127.0.0.1','https://127.0.0.1:4443',secrets.service+'/redirect'])
    expect(()=>new Providers(settings,{...secrets,service,ca:'fixture'})).toThrow();
});

test('omitting the CA cannot redirect private audio and bearer to a public HTTPS origin',()=>{
  expect(()=>new Providers(settings,{...secrets,service:'https://example.org'},async()=>Response.json({}))).toThrow();
});

test('only the pinned service receives the bearer and typed body; refused responses never redirect',async()=>{
  const dir=mkdtempSync(join(tmpdir(),'provider-'));
  function certificate(ip:string){
    execFileSync('openssl',['req','-x509','-newkey','rsa:2048','-nodes','-days','1','-subj','/CN=fixture',
      '-addext','subjectAltName=IP:'+ip,'-keyout','key','-out','cert'],{cwd:dir,stdio:'ignore'});
    return {key:readFileSync(join(dir,'key'),'utf8'),cert:readFileSync(join(dir,'cert'),'utf8')};
  }
  try{
    const tls=certificate('127.0.0.1'),wrong=certificate('127.0.0.2');
    for(const identity of [tls,wrong]){
      const calls:any[]=[];
      const server=createServer(identity,async(req,res)=>{
        let body='';for await(const chunk of req)body+=chunk;
        calls.push([req.method,req.url,req.headers.authorization,JSON.parse(body)]);
        if(calls.length===2)res.writeHead(307,{location:secrets.service+'/redirect'});
        res.end(calls.length===3?JSON.stringify('x'.repeat(12*1024**2)):'{"amount":"91"}');
      });
      server.listen(8443,'127.0.0.1');await once(server,'listening');
      const rate=(ca:string)=>new Providers(settings,{...secrets,ca},async()=>{throw Error('unexpected fetch')}).rate('USD','2025-01-02');
      try{
        await expect(rate(wrong.cert)).rejects.toThrow();
        expect(calls).toHaveLength(0);
        if(identity===tls){
          expect(await rate(tls.cert)).toEqual({amount:'91'});
          expect(calls).toEqual([['POST','/v1/rate','Bearer '+secrets.token,{currency:'USD',date:'2025-01-02'}]]);
          await expect(rate(tls.cert)).rejects.toThrow();expect(calls).toHaveLength(2);
          await expect(rate(tls.cert)).rejects.toThrow();expect(calls).toHaveLength(3);
        }
      }finally{server.close();await once(server,'close');}
    }
  }finally{rmSync(dir,{recursive:true});}
},15000);
