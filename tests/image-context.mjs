import {test} from 'node:test';
import assert from 'node:assert/strict';
import {mkdirSync,mkdtempSync,readdirSync,readFileSync,renameSync,rmdirSync,writeFileSync,rmSync} from 'node:fs';
import {join} from 'node:path';
import {tmpdir} from 'node:os';
import {photoContext} from '../deploy/photo-context.mjs';

const rehearsal = {message_id:40,chat:{id:12},text:'Репетиция завтра с 16:00 до 17:00'};
const photoReply = id => ({reply_to_message:{message_id:id,chat:{id:12},photo:[{}]}});

function fixture(t) {
  const dir = mkdtempSync(join(tmpdir(),'photos-'));
  t.after(()=>rmSync(dir,{recursive:true}));
  const turn = (id, text, fields={}, options={}) => photoContext({dir,account:'default',owner:'12',
    message:{message_id:id, text, ...fields}, messageId:String(id), media:[], ...options});
  const current = {captions:['one','two'], messageIds:['42','43'], factIndexes:[0,1]};
  const media = current.messageIds.map(messageId => {
    const path = join(dir,messageId);
    writeFileSync(path,messageId);
    return {messageId,path,kind:'image',contentType:'image/png'};
  });
  return {dir,turn,media,upload:()=>turn(43,'',{},{current,media})};
}

const indexPath = dir => join(dir,readdirSync(dir).find(file=>file.endsWith('.json')));

function hideIndex(dir) {
  const index = indexPath(dir);
  renameSync(index,index+'.offline');
  return index;
}

function unavailable(result) {
  assert.deepEqual(result?.photos.factIndexes,[]);
  assert.deepEqual(result.media,[]);
}

const requests = ['Добавь это в календарь','Добавь в календарь'];
for (const request of requests) {
  for (const reply of [false,true]) {
    test(`“${request}” after text stays on the text route ${reply?'with':'without'} Reply`, t => {
      const {turn} = fixture(t);
      assert.equal(turn(40,rehearsal.text),undefined);
      assert.equal(turn(41,request,reply?{reply_to_message:rehearsal}:{}),undefined);
    });
  }

  test(`“${request}” uses a fresh album in order`, t => {
    const {turn,upload,media} = fixture(t);
    upload();
    const followup = turn(44,request);
    assert.deepEqual(followup.media,media);
    assert.deepEqual(followup.photos.factIndexes,[0,1]);
    assert.equal(followup.photos.instruction,request);
  });

  test(`“${request}” stays blocked when the active album index disappears`, t => {
    const {dir,turn,upload,media} = fixture(t);
    assert.deepEqual(upload().media,media);
    hideIndex(dir);
    unavailable(turn(44,request));
  });

  test(`“${request}” requires an explicit Reply to use a restored older album`, t => {
    const {dir,turn,upload,media} = fixture(t);
    assert.deepEqual(upload().media,media);
    const index = hideIndex(dir);
    const current = {captions:['three','four'],messageIds:['44','45'],factIndexes:[0,1]};
    const newer = current.messageIds.map((messageId,i) => {
      const path = join(dir,messageId);
      writeFileSync(path,messageId);
      return {...media[i],messageId,path};
    });
    assert.deepEqual(turn(45,'',{},{current,media:newer}).media,newer);
    renameSync(index,index+'.newer');
    renameSync(index+'.offline',index);
    unavailable(turn(46,request));
    assert.deepEqual(turn(47,request,photoReply(42)).media,media);
    assert.deepEqual(turn(48,request).media,media);
  });

  test(`“${request}” replying to text ignores and clears the active album`, t => {
    const {turn,upload} = fixture(t);
    turn(40,rehearsal.text);
    upload();
    assert.equal(turn(44,request,{reply_to_message:rehearsal}),undefined);
    assert.equal(turn(45,request),undefined);
  });

  test(`“${request}” replying to text takes priority over a stale photo message ID`, t => {
    const {dir,turn,upload,media} = fixture(t);
    assert.equal(turn(40,rehearsal.text),undefined);
    assert.deepEqual(upload().media,media);
    const index = indexPath(dir);
    const state = JSON.parse(readFileSync(index,'utf8'));
    state.groups[0].photos.messageIds[0] = String(rehearsal.message_id);
    writeFileSync(index,JSON.stringify(state));
    assert.equal(turn(44,request,{reply_to_message:rehearsal}),undefined);
    assert.equal(turn(45,request),undefined);
  });

  for (const olderAlbum of [false,true]) {
    test(`“${request}” stays blocked after an index outage ${olderAlbum?'with':'without'} an older album`, t => {
      const {dir,turn,upload,media} = fixture(t);
      if (olderAlbum) assert.deepEqual(upload().media,media);
      const current = {captions:[''],messageIds:['50'],factIndexes:[]};
      renameSync(dir,dir+'.offline');
      try {
        unavailable(turn(50,'',{},{current}));
      } finally {
        renameSync(dir+'.offline',dir);
      }
      unavailable(turn(51,request));
      assert.equal(turn(52,request,{},{account:'other'}),undefined);
      unavailable(turn(53,request));
      assert.equal(turn(54,rehearsal.text),undefined);
      assert.equal(turn(55,request),undefined);
    });
  }
}

const textRoute = result => assert.equal(result,undefined);
for (const [name,text,fields,check] of [
  ['ordinary text',rehearsal.text,{},textRoute],
  ['a text Reply','Добавь это в календарь',{reply_to_message:rehearsal},textRoute],
  ['an unrelated photo Reply','Добавь в календарь',photoReply(39),unavailable],
]) {
  for (const failure of ['missing','unreadable','null','{}','{"groups":false}','{"groups":[null]}',
    '{"groups":[{"photos":{"messageIds":"140"}}]}']) {
    test(`${name} supersedes the active album while the index is ${failure}`, t => {
      for (const request of requests) {
        const {dir,turn,upload,media} = fixture(t);
        assert.deepEqual(upload().media,media);
        const index = hideIndex(dir);
        if (failure==='unreadable') mkdirSync(index); // EISDIR even as root
        else if (failure!=='missing') writeFileSync(index,failure);
        check(turn(44,text,fields));
        if (failure==='unreadable') {
          check(turn(45,request));
          rmdirSync(index);
        }
        renameSync(index+'.offline',index);
        check(turn(46,request));
      }
    });
  }
}

test('only retained DM facts can supply pixels to the current instruction', t => {
  const {turn,upload,media} = fixture(t);
  upload();
  assert.deepEqual(turn(44,'А что внизу?').media,media);
  assert.equal(turn(45,'А на втором?').photos.instructionId,'45');
  assert.equal(turn(46,'File: '+media[0].path),undefined);
  unavailable(turn(47,'А что внизу?'));
  unavailable(turn(48,'добавь',photoReply(42),{account:'other'}));
  const reply=turn(99,'Добавь в календарь',photoReply(42));
  assert.equal(reply.photos.instructionId,'99');
  assert.equal(reply.photos.instruction,'Добавь в календарь');
  assert.deepEqual(reply.media,media);
  assert.equal(turn(100,'Добавь в календарь новый созвон завтра в 15:00'),undefined);
});

test('a changed or lost album member blocks both follow-up and direct Reply', t => {
  const {turn,upload,media} = fixture(t);
  upload();
  writeFileSync(media[1].path,'other');
  unavailable(turn(44,'Добавь в календарь'));
  unavailable(turn(45,'Добавь',photoReply(43)));
  rmSync(media[1].path);
  unavailable(turn(46,'Добавь в календарь',photoReply(42)));
});

test('a forwarded calendar request stays blocked with or without an album', t => {
  const {turn,upload} = fixture(t);
  unavailable(turn(41,'Добавь в календарь',{forward_origin:{type:'hidden_user'}}));
  upload();
  unavailable(turn(44,'Добавь это в календарь',{forward_date:1700000000}));
});

for (const [failure,factIndexes] of [['incomplete',[]],['partial',[0]],['unreadable',[0,1]]]) {
  test(`${failure} upload blocks the next calendar request even with an older album`, t => {
    const {turn,upload,media} = fixture(t);
    upload();
    const current = {captions:['',''],messageIds:['50','51'],factIndexes};
    const facts = [{...media[0],messageId:'50'}];
    if (failure==='unreadable') facts.push({...media[1],messageId:'51',path:media[1].path+'.missing'});
    unavailable(turn(51,'',{},{current,media:facts}));
    unavailable(turn(52,'Добавь это в календарь'));
  });
}
