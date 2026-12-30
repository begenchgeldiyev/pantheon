import {afterEach,expect,test} from 'bun:test';
import {mkdtempSync,readFileSync,readdirSync,rmSync,writeFileSync} from 'node:fs';
import {join} from 'node:path';
import {tmpdir} from 'node:os';
import {issueRequest} from '../../deploy/github-issue.mjs';

const roots:string[]=[];
afterEach(()=>{for(const root of roots.splice(0))rmSync(root,{recursive:true,force:true})});
const repo='begenchgeldiyev/pantheon';
const task='добавить исправление плательщика после покупки';
const message={chat:{type:'private',id:123},from:{id:123,is_bot:false},message_id:18,text:'Зевс, создай GitHub Issue: '+task};
const draft={title:'Исправление плательщика',body:'Разрешить менять плательщика после записи покупки.'};
const receipt={number:27,html_url:'https://github.com/'+repo+'/issues/27'};
function fixture(){
  const dir=mkdtempSync(join(tmpdir(),'issues-'));roots.push(dir);
  const tokenFile=join(dir,'token');
  writeFileSync(tokenFile,'fixture-token',{mode:0o600});
  const config={commands:{ownerAllowFrom:['telegram:123']},agents:{entries:{zeus:{}}}};
  const calls:any[]=[],inputs:string[]=[];
  const options={tokenFile,profileFile:join(dir,'profile.json'),
    draft:async(subject:string)=>{inputs.push(subject);return draft},
    post:async(url:string,init:RequestInit)=>{calls.push({url,init});return Response.json(receipt,{status:201})}};
  const bind=(m:any=message)=>issueRequest(m,'default',()=>config,options);
  return {dir,config,options,bind,calls,inputs};
}

test('one durable attempt per Telegram instruction, including simultaneous requests and restart',async()=>{
  const {bind,calls,inputs,dir}=fixture();
  const request=bind({...message,reply_to_message:{text:'private example'}});
  const results=await Promise.all([request(),bind()()]);
  expect(results.some(r=>r.status==='created')).toBe(true);
  expect(await bind()()).toMatchObject({status:'created',number:27,url:receipt.html_url});
  expect(calls).toHaveLength(1);
  expect(inputs.every(t=>t===task)).toBe(true);
  expect(calls[0].url).toBe('https://api.github.com/repos/'+repo+'/issues');
  expect(calls[0].init).toMatchObject({method:'POST',redirect:'error',body:JSON.stringify(draft)});
  expect(new Headers(calls[0].init.headers).get('authorization')).toBe('Bearer fixture-token');
  const files=readdirSync(join(dir,'github-issues'));
  expect(files).toHaveLength(1);
  expect(readFileSync(join(dir,'github-issues',files[0]),'utf8')).not.toMatch(/fixture-token|123|покупки/);
  expect((await bind({...message,message_id:19})()).status).toBe('created');
  expect(calls).toHaveLength(2);
});

test('only original owner instructions authorize creation',async()=>{
  const {bind,inputs,calls}=fixture();
  for(const extra of [{text:'Не создавай issue: ошибка'},{text:'Было бы здорово завести issue'},
    {text:'Как создать Issue?'},{text:'Сообщение',reply_to_message:message},{forward_origin:{}},
    {entities:[{type:'blockquote'}]},{edit_date:1},{via_bot:{}},{sender_chat:{}},{from:{id:42,is_bot:false}},
    {from:{id:123,is_bot:true}},{message_id:0},{chat:{id:-42,type:'group'}}])
    expect(bind({...message,...extra})).toBeUndefined();
  for(const body of ['', 'это','отправить на user@example.org','токен ghp_ABC','ссылка https://example.com','телефон +79123456789'])
    expect((await bind({...message,text:'Заведи issue: '+body})()).status).toBe('clarify');
  expect(calls).toHaveLength(0);expect(inputs).toHaveLength(0);
});

test('revocation during drafting and unsafe model output prevent the write',async()=>{
  const {bind,config,options,calls}=fixture();
  options.draft=async()=>({...draft,body:'Контакт @private'});
  expect((await bind()()).status).toBe('clarify');
  options.draft=async()=>{config.commands.ownerAllowFrom=[];return draft};
  expect((await bind()()).status).toBe('denied');
  expect(calls).toHaveLength(0);
});

test('uncertain and rejected attempts survive replay without disclosing provider errors',async()=>{
  for(const [code,expected] of [[0,'unknown'],[201,'unknown'],[403,'rejected'],[503,'unknown'],[302,'unknown']] as const){
    const {bind,options}=fixture();let count=0;
    options.post=async()=>{count++;if(!code)throw Error('private');
      return Response.json({...receipt,html_url:'https://evil.example/issues/27',message:'private'},{status:code})};
    for(let i=0;i<2;i++){
      const result=await bind()();
      expect(result.status).toBe(expected);expect(JSON.stringify(result)).not.toContain('private');
    }
    expect(count).toBe(1);
  }
});
