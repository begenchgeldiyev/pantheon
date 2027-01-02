import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class TelegramCommandsTest(unittest.TestCase):
    def test_admission_without_native_runtime(self):
        # Supply only the imported names. No config, shared adapter or provider
        # should be consulted for a command, even with no forum configured.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = Path(__file__).resolve().parents[1]
            # Compare the independently packaged filters without adding production exports.
            portfolio = repo / 'plugins/pantheon-portfolio'
            shutil.copy(portfolio / 'queries.ts', root)
            for src, names in [(repo / 'deploy/telegram-boundary.mjs', 'commandAliases'),
                               (portfolio / 'index.ts', 'commandAliases,hasCommand')]:
                (root / src.name).write_text(src.read_text() + '\nexport {' + names + '};\n')
            (root / 'chat-commands-YWJsqdRG.mjs').write_text('export const t=()=>{};')
            (root / 'refresh-state-DQEO5OFV.mjs').write_text('export const s=()=>{};')
            (root / 'runtime-snapshot-CHOx-IX-.mjs').write_text('export const a=null;')
            (root / 'targets-CsXx-Ab0.mjs').write_text('export const o=null,s=null;')
            (root / 'account-selection-UmyVcX3v.mjs').write_text('export const n=null;')
            (root / 'reply-payload-ZGNrJSsP.mjs').write_text('export const c=null,j=null,m=null,o=null,x=null;')
            (root / 'pantheon-zeus-research.mjs').write_text('export const researchAuthority=null,zeusResearch=null;')
            (root / 'pantheon-github-issue.mjs').write_text('export const issueRequest=()=>{throw Error("unexpected issue request")};')
            (root / 'pantheon-agent-profiles.mjs').write_text('export const sharedQuotaSource=null;')
            (root / 'command-source-DRJinArP.mjs').write_text('export const r=source=>source.text;')
            subprocess.run(['bun', '--no-install', '-e', r"""
                import assert from 'node:assert/strict';
                import {admitTelegram,commandAliases} from './telegram-boundary.mjs';
                import {hasCommand,commandAliases as webhookAliases} from './index.ts';
                assert.deepEqual(commandAliases,webhookAliases);
                // The transport supplies the renderer. The boundary must load without Telegram helpers.
                function getTelegramTextParts({rich_message}) {
                  const text = rich_message.blocks.map(block => block.text).join('\n');
                  return {text, commandSource:{text, ranges:[]}};
                }
                async function admit(update) {
                  const before = structuredClone(update);
                  const allowed = await admitTelegram({},'fixture',update,getTelegramTextParts);
                  const [key, message] = Object.entries(update)[0];
                  if (key !== 'callback_query') assert.equal(!hasCommand(message),allowed,JSON.stringify(update));
                  assert.deepEqual(update,before);
                  return allowed;
                }
                const chat = {id:123,type:'private'};
                const chats = [chat,{id:-100,type:'supergroup'}];
                const rich = text => ({rich_message:{blocks:[{type:'paragraph',text}]}});
                const contents = text => [{text},{caption:text,photo:[{file_id:'fixture'}]},rich(text),
                  {text,entities:[{type:'code',offset:0,length:text.length}]}];
                // U+FEFF belongs to both ECMAScript whitespace and Unicode Cf.
                const whitespace = Array.from({length:65536},(_,i)=>String.fromCharCode(i)).filter(c=>/\s/u.test(c));
                for (const space of whitespace) for (const mark of ['','\u200b','\u200e','\u2060','\u{e0001}']) {
                  const delimiter = mark+space+mark;
                  for (const text of ['/new'+delimiter+'/tmp','/reset'+delimiter+'/var/log',
                      '/status'+delimiter+'/tmp, статистика сайта','/unknown-name'+delimiter+'./file',
                      '/копировать a.txt'+delimiter+'/tmp/b.txt','/unknown-name a.txt'+delimiter+'«report.pdf»']) {
                    for (const content of contents(text))
                      assert.equal(await admit({message:{chat,...content}}),false,JSON.stringify(text));
                  }
                }
                const addresses = ['.','. ','...','... ',' .… ',' ...',', ',':',' — ','–','💬️：','，','… ','! ','\u200b:\ufeff'];
                const targets = ['C:/Temp/b.txt','c:\\Temp\\b.txt','\\\\server\\share\\b.txt',
                  '.\\b.txt','..\\b.txt','~\\b.txt','\\root\\b.txt','\\b.txt','C:b.txt',
                  'https://example.org/b','FtP://example.org/b','git+ssh://example.org/b',
                  'file:/tmp/b.txt','mailto:admin@example.org','urn:example:doc','git+ssh:repo','a.b-c:part'];
                for (const text of [...addresses.map(mark=>'@fixture_bot'+mark+'/reset'),
                    ...targets.flatMap(target=>['/копировать a.txt '+target,'/выгрузить a.txt '+target+', статистика сайта'])]) {
                  for (const key of ['message','edited_message']) for (const chat of chats)
                    for (const content of contents(text))
                      assert.equal(await admit({[key]:{chat,...content}}),false,text);
                }
                // Include OpenClaw's abort punctuation, both alone and before arguments.
                const punctuated = [...".!?！？…,，。;；:：'\"’”`)]}"].flatMap(mark =>
                  ['/stop'+mark, '/stop@fixture_bot'+mark, '/status@имя_бота'+mark+' статистика сайта']);
                for (const text of ['/limits',' /status@имя_бота','/unknown-name:42','@fixture_bot /help','/reset\ntext',
                    '/помощь','/лимиты@имя_бота','/статус@имя_бота, статистика сайта','/हिंदी-२','/cafe\u0301_7!',
                    '/status, статистика сайта','/status! статистика сайта','/status! /lost+found/report.txt',
                    '/stop@fixture_bot… /notes[1].txt','/custom-name:/C++/guide.pdf','/status@имя_бота:notes.txt',
                    '/status /tmp','/new file.txt','/status file.txt','/unknown-name /tmp/file','/unknown-name ./file',
                    '/unknown-name ../file','/unknown-name --path=report.pdf','/unknown-name --path report.pdf',
                    '/unknown-name "relative/file.txt"','/unknown-name \'file.txt\'',
                    '/unknown-name get "report.pdf"','/unknown-name get "report.pdf", статистика сайта',
                    '/unknown-name! get two \'relative/file.txt\'','/unknown-name get \u200b"my report.pdf"',
                    '/копировать a.txt /tmp/b.txt','/unknown-name copy a.txt ./b.txt',
                    '/unknown-name copy README /tmp/b.txt','/unknown-name copy a.txt /tmp/b.txt, статистика сайта',
                    ...['/','./','../','~/'].map(base=>'/unknown-name copy a.txt '+base+'b.txt'),
                    '/unknown-name copy a.txt /tmp','/unknown-name copy dir/a.txt /status/b.txt',
                    '/unknown-name copy dir/a.txt ../b.txt','/unknown-name a.txt --format pdf',
                    ...['«»','“”','‘’','„“','‹›','「」','＂＂','``'].flatMap(([open,close])=>
                      ['get','copy dir/a.txt'].map(args=>'/unknown-name '+args+' '+open+'my report.pdf'+close)),
                    '/unknown-name get «report.pdf», статистика сайта','/unknown-name get “report.pdf”',
                    '/unknown-name copy draft.txt "report.pdf"','/unknown-name get v1.2 --path=report.pdf',
                    '/unknown-name get --path=report.pdf','/unknown-name get -f report.pdf',
                    '/unknown-name get --path "my report.pdf"','/unknown-name get --path=./file',
                    ...['/','./','../','~/'].map(base=>'/unknown-name get '+base+'file'),
                    '/status (2026)/report.pdf','/custom@fixture_bot [final]/map.png',
                    '/unknown-name ~/tmp/file','/unknown-name "/tmp/file"','/unknown-name --path /tmp/file',
                    '/custom@fixture_bot file.txt','/unknown-name https://example.org/file.txt',
                    ...['\u200b','\u200e','\u2060','\u{e0001}'].flatMap(c=>[
                      c+'/status','/'+c+'status','/st'+c+'atus file.txt','/status'+c+', статистика сайта',
                      '/unknown-name'+c,'@bot '+c+'/unknown-name','/reset'+c+'@fixture_bot file.txt']),
                    ...punctuated]) {
                  for (const key of ['message','edited_message','channel_post','edited_channel_post']) {
                    for (const chat of chats) for (const content of contents(text))
                      assert.equal(await admit({[key]:{chat,...content}}),false,text);
                  }
                }
                const mention = {type:'text_mention',offset:0,length:4,user:{id:456,is_bot:true,first_name:'Zeus'}};
                for (const [text,entities,allowed] of [
                  ['Zeus /new',[mention],false],
                  ...addresses.map(mark=>['Zeus'+mark+'/new',[mention],false]),
                  ['Zeus, /custom file.txt',[mention,{type:'bot_command',offset:6,length:7}],false],
                  ['Zeus, поясни /status',[mention],true],
                  ['Zeus: /My Report.pdf',[mention],true],
                  ['Zeus, «./src» — это каталог?',[mention],true],
                  ['@fixture_bot: "../README" существует?',[{type:'mention',offset:0,length:12}],true],
                  ['— /status Zeus',[{...mention,offset:10}],true],
                  ['Zeus /unknown-name get "report.pdf"',[mention],false],
                  ['Zeus /unknown-name get «report.pdf»',[mention],false],
                  ['Zeus /копировать a.txt /tmp/b.txt',[mention],false],
                  ['  💬 Зевс /reset',[{...mention,offset:2,length:7}],false],
                  ['@alice @fixture_bot /stop…',[],false],
                  ['Zeus 💬 Зевс /reset',[{...mention,offset:5,length:7},mention],false],
                  ['@alice Zeus /stop…',[{...mention,offset:7}],false],
                  ['@alice/stop…',[{type:'mention',offset:0,length:6}],false],
                  ['Zeus @fixture_bot /status',[mention],false],
                  ['/newАнна',[{...mention,offset:4}],false],
                  ['/newАнна/tmp',[{...mention,offset:4}],false],
                  ['/newАнна.pdf',[{...mention,offset:4}],false],
                  ['/resetАнна/var/log',[{...mention,offset:6}],false],
                  ['\u200b💬 /n\u2060ewАнна/tmp',[{...mention,offset:1,length:2},{...mention,offset:9}],false],
                  ['/status\u200b, статистика сайта',[{type:'bot_command',offset:0,length:7}],false],
                  ['\u{e0001}/custom file.txt',[{type:'bot_command',offset:2,length:7}],false],
                  ['/custom file.txt',[{type:'bot_command',offset:0,length:99}],true],
                  ['/Trip [final]/map.png',[{type:'bot_command',offset:0,length:5}],false],
                  ['/Program Files/Docs/report.pdf',[{type:'code',offset:0,length:30}],true],
                  ['/new',[mention],false],
                  ['/stop.Анна',[{...mention,offset:6}],false],
                  ['Zeus /stop.Анна',[{...mention,offset:11},mention],false],
                  ['💬 /stop.Анна',[{...mention,offset:9,length:3},{...mention,length:2},
                    {...mention,offset:10,length:3}],false],
                  ['/stop.Анна',[{...mention,offset:6,length:5}],true],
                  ['/stop.Анна',[{...mention,offset:6.5,length:3}],true],
                  ['/stop.Анна',[{...mention,offset:6,type:'bold'}],true],
                  ['/docs/@alice/file',[{type:'mention',offset:6,length:6}],true],
                  ['/My Files/@alice/file',[{type:'mention',offset:10,length:6}],true],
                  ['/отчёт.Анна.pdf',[{...mention,offset:7}],true],
                  ['/docs@alice/file',[{type:'mention',offset:5,length:6}],true],
                  ['Что значит /статусАнна?',[{...mention,offset:18}],true],
                  ['Что значит /status?',[{type:'bot_command',offset:11,length:7}],true],
                  ['Zeus что значит /new?',[mention],true],
                  ['Zeus /notes[1].txt',[mention],true],
                  ['Zeus https://example.org/status',[mention],true],
                  ['Zeus /new',[{...mention,type:'bold'}],true],
                  ['Zeus /new',[{...mention,offset:-1,length:5}],true],
                  ['Zeus /new',[{...mention,length:4.5}],true],
                  ['Zeus /new',[{...mention,length:42}],true],
                ]) {
                  for (const content of [{text,entities},{caption:text,caption_entities:entities}])
                    assert.equal(await admit({edited_message:{chat,...content}}),allowed,text);
                }
                const parent = {chat,text:'Zeus /new',entities:[mention]};
                assert.equal(await admit({message:{chat,text:'Лимиты',reply_to_message:parent}}),true);
                assert.equal(await admit({callback_query:{message:parent,data:'/approve fixture deny'}}),true);
                const punctuatedNames = ['Reports (2026)','C++ Files','Trip [final]','A & B','R&D (Q1) [final]',
                  'Team’s notes – v2','Trip 2026 -- final','Архив [май]','Trip\\ [final]','C++\\ Files\\ (x86)',
                  'Music 🎵','Music\\ 🎵','Счета ₽','Art &','Draft (...)','Notes !'];
                for (const text of [...punctuatedNames.flatMap(name=>['/'+name+'/report.pdf','/'+name+'.pdf']),
                    '/Music 🎵/song.mp3','/Music\\ 🎵/song.mp3','/Счета ₽/июнь.pdf','/unknown-name get report.pdf',
                    '/lost+found/report.txt','/C++/guide.pdf','/notes[1].txt','/a,b/README','/draft(2).отчёт',
                    '/new/file','/Program Files/Docs/report.pdf','/Program\\ Files/Docs/report.pdf',
                    '/Program Files (x86)/Docs/report.pdf','/Мои документы/отчёт.pdf','/My Report.pdf',
                    '/фото/отчёт.pdf','/отчёт.данные','/日本語/目次','/cafe\u0301.txt']) {
                  for (const key of ['message','edited_message']) {
                    for (const chat of chats) for (const content of contents(text))
                      assert.equal(await admit({[key]:{chat,...content}}),true,text);
                  }
                }
                for (const text of ['Лимиты','поясни /status','https://example.org/help','/var/log/test','/notes.txt',
                    '💬 /status','— /new','Анна, /reset','/My Report.pdf note: поясни /status',
                    '@fixture_bot ./file','@fixture_bot ../file','@fixture_bot ~/file','@fixture_bot .\\file',
                    '@fixture_bot: поясни /status','@fixture_bot, /tmp/example.txt',
                    ...['""',"''",'«»','“”','„“','‹›','「」','``','()','[]','{}','<>','【】'].flatMap(([open,close])=>
                      ['./src','../README'].map(path=>'@fixture_bot: '+open+path+close+' существует?')),
                    ...targets.flatMap(target=>[target,'Пример /копировать a.txt '+target,'/tmp/a.txt '+target]),
                    '/file.ext','/tmp/name','/stop@fixture_bot.txt','/custom-name/file','/file.отчёт поясни /stop…',
                    '/tmp/name "report.pdf"','/file.txt --path=report.pdf','/tmp/a.txt сравни с /tmp/b.txt',
                    '/notes.txt поясни «/status»','/My Report.pdf поясни /stop…','/Program Files/Docs/report.pdf /status'])
                  for (const content of contents(text))
                    assert.equal(await admit({message:{chat,...content,reply_to_message:rich('/help')}}),true,text);
                assert.equal(await admit({message:{chat,rich_message:{}}}),false);
                assert.equal(await admit({callback_query:{message:{chat,...rich('/help')}}}),true);
            """], cwd=root, env={'HOME': directory, 'TMPDIR': directory, 'PATH': os.environ['PATH']}, check=True, timeout=30)
