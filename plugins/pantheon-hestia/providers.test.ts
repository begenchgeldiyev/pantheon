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

test('photos are uploaded in one request, preserve topic and reject partial albums',async()=>{
  const photo={data:Buffer.from([255,216,255,1,255,217]),caption:'Пример · источник'};
  const target={account:'test',forum:'-100111',topic:'34',message:'11'};
  const part={kind:'photo' as const,ref:'fixture'};
  const calls:any[]=[];
  let replies:any;
  const provider=new Providers(settings,{...secrets,ca:'-----BEGIN CERTIFICATE-----'},async(url,options)=>{
    calls.push([String(url).split('/').at(-1),options?.body]);return Response.json({ok:true,result:replies});
  });
  replies={chat:{id:-100111},message_id:12,message_thread_id:34,photo:[{}]};
  expect(await provider.send(target,part,undefined,[photo])).toEqual({sent:12});
  expect(calls[0][0]).toBe('sendPhoto');
  expect(calls[0][1].get('photo').size).toBe(6);
  expect(calls[0][1].get('caption')).toBe(photo.caption);
  replies=[replies,{...replies,message_id:13}];
  expect(await provider.send(target,part,undefined,[photo,photo])).toEqual({sent:12});
  expect(calls[1][0]).toBe('sendMediaGroup');
  const form=calls[1][1];
  expect(form.get('message_thread_id')).toBe('34');
  expect(form.get('chat_id')).toBe('-100111');
  for(const item of JSON.parse(form.get('media')))expect(form.get(item.media.slice(9)).size).toBe(6);
  replies.pop();
  expect(await provider.send(target,part,undefined,[photo,photo])).toBe('unknown');
  expect(calls).toHaveLength(3);
});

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
