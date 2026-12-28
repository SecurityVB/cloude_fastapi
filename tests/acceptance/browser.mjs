// Real Chromium UI test, no external dependencies. Loopback-only target enforced.
import { spawn } from 'node:child_process';
import { mkdtemp, writeFile, rm, mkdir, readFile }  from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import net from 'node:net';
import assert from 'node:assert/strict';

const [base, chrome] = process.argv.slice(2);
const screenshots=process.env.QA_SCREENSHOTS; if(screenshots)await mkdir(screenshots,{recursive:true});
assert.ok(/^http:\/\/127\.0\.0\.1:\d+$/.test(base), 'Only isolated loopback URL is accepted');
const dir = await mkdtemp(join(tmpdir(),'cloudqa-browser-'));
const port = await new Promise(resolve => {
  const server=net.createServer(); server.listen(0,'127.0.0.1',()=>{const p=server.address().port;server.close(()=>resolve(p));});
});
const browser=spawn(chrome,['--headless=new','--disable-gpu','--no-first-run','--disable-background-networking','--disable-component-update','--disable-sync',`--user-data-dir=${dir}`,`--remote-debugging-port=${port}`,'--remote-debugging-address=127.0.0.1','about:blank'],{stdio:'ignore'});
let ws;
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
const awaitUntil=async(fn,label,timeout=12000)=>{
  const stop=Date.now()+timeout; let last;
  while(Date.now()<stop){try{last=await fn();if(last)return last;}catch(e){last=e;}await sleep(100);}
  throw Error(`Timed out: ${label}; ${last}`);
};
try {
  const page=await awaitUntil(async()=>{let x=await fetch(`http://127.0.0.1:${port}/json/list`);return (await x.json()).find(t=>t.type==='page');},'Chromium startup');
  ws=new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((resolve,reject)=>{ws.addEventListener('open',resolve,{once:true});ws.addEventListener('error',reject,{once:true});});
  const pending=new Map();let seq=0; const jsErrors=[];let logoutPosts=0;
  ws.addEventListener('message',e=>{let m=JSON.parse(e.data);if(m.method==='Network.requestWillBeSent' && m.params.request.method==='POST' && m.params.request.url===base+'/users/logout')logoutPosts++;if(m.id){let p=pending.get(m.id);pending.delete(m.id);m.error?p.reject(Error(m.error.message)):p.resolve(m.result);} else if(m.method==='Runtime.exceptionThrown'){jsErrors.push(m.params.exceptionDetails.text);} });
  const call=(method,params={})=>new Promise((resolve,reject)=>{let id=++seq;pending.set(id,{resolve,reject});ws.send(JSON.stringify({id,method,params}));});
  const evaluate=async(expression)=>{let result=await call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(result.exceptionDetails)throw Error(result.exceptionDetails.text);return result.result.value;};
  const visible=id=>evaluate(`Boolean(document.querySelector(${JSON.stringify(id)})?.getClientRects().length)`);
  const click=id=>evaluate(`document.querySelector(${JSON.stringify(id)}).click()`);
  const fill=(id,value)=>evaluate(`(()=>{const e=document.querySelector(${JSON.stringify(id)});e.value=${JSON.stringify(value)};e.dispatchEvent(new Event('input',{bubbles:true}));})()`);
  const textPresent=t=>evaluate(`document.body.innerText.includes(${JSON.stringify(t)})`);
  const snap=async(name)=>{if(!screenshots)return;let r=await call('Page.captureScreenshot',{format:'png'});await writeFile(join(screenshots,name+'.png'),Buffer.from(r.data,'base64'));};
  const menu=async(name,action)=>{await click(`[aria-label="Действия: ${name}"]`);await awaitUntil(()=>visible('#item-menu'),'item action menu');await evaluate(`Array.from(document.querySelectorAll('#item-menu button')).find(e=>e.textContent===${JSON.stringify(action)}).click()`);};
  const mouse=async(x,y)=>{await call('Input.dispatchMouseEvent',{type:'mousePressed',x,y,button:'left',clickCount:1});await call('Input.dispatchMouseEvent',{type:'mouseReleased',x,y,button:'left',clickCount:1});};
  const openLogout=async()=>{await click('#logout');await awaitUntil(()=>evaluate(`document.getElementById('logout-dialog').open`),'logout confirmation opens');await awaitUntil(()=>evaluate(`document.activeElement.id==='logout-cancel'`),'safe cancel autofocus');const bounds=await evaluate(`(()=>{const r=document.getElementById('logout-dialog').getBoundingClientRect();return {x:r.x,y:r.y,w:r.width,h:r.height,vw:innerWidth,vh:innerHeight};})()`);assert.ok(Math.abs(bounds.x+bounds.w/2-bounds.vw/2)<3&&Math.abs(bounds.y+bounds.h/2-bounds.vh/2)<3,JSON.stringify(bounds));assert.ok(bounds.x>=0&&bounds.y>=0&&bounds.x+bounds.w<=bounds.vw+1&&bounds.y+bounds.h<=bounds.vh+1,'dialog fits viewport');};
  const awaitCancelled=async(expectedPosts)=>{await awaitUntil(()=>evaluate(`!document.getElementById('logout-dialog').open`),'logout dismissed');await awaitUntil(()=>evaluate(`document.activeElement.id==='logout'`),'logout focus restored');assert.equal(await evaluate(`fetch('/users/me').then(r=>r.status)`),200,'cancel retains real session');assert.equal(logoutPosts,expectedPosts,'cancel must not post logout');};
  const confirmLogout=async()=>{const before=logoutPosts;const cookie=(await call('Network.getAllCookies')).cookies.find(c=>c.name==='access_token');assert.ok(cookie);await click('#logout-confirm');await awaitUntil(()=>visible('#auth'),'confirmed logout returns to auth');assert.equal(logoutPosts,before+1,'confirm emits precisely one logout POST');assert.equal((await fetch(base+'/catalogs/quota',{headers:{Cookie:'access_token='+cookie.value}})).status,401,'revoked cookie replay denied');};
  await call('Network.enable');await call('Runtime.enable');await call('Page.enable');await call('DOM.enable');
  await call('Emulation.setDeviceMetricsOverride',{width:1440,height:900,deviceScaleFactor:1,mobile:false});
  await call('Page.navigate',{url:base+'/'});
  await awaitUntil(()=>visible('#auth'),'auth screen');await snap('desktop-login');
  const username='browser'+Date.now().toString(36);
  await click('#register-tab');await fill('#username',username);await fill('#email',username+'@example.com');await fill('#password','QA-123456789-test');await click('#auth-submit');
  await awaitUntil(()=>visible('#workspace'),'registration and workspace');
  await awaitUntil(()=>textPresent(username),'profile identity');
  await click('#mkdir');await awaitUntil(()=>visible('#action-dialog'),'create folder dialog');await fill('#dialog-input','qa-browser-folder');await click('#dialog-submit');
  await awaitUntil(()=>textPresent('qa-browser-folder'),'new folder appears');
  // Use real DOM file selection, not direct HTTP. The hidden file input is managed by UI.
  const fixture=join(dir,'qa-browser.txt');await writeFile(fixture,'QA browser fixture data');
  const {root}=await call('DOM.getDocument');const {nodeId}=await call('DOM.querySelector',{nodeId:root.nodeId,selector:'#upload-input'});
  await call('DOM.setFileInputFiles',{files:[fixture],nodeId});
  await awaitUntil(()=>textPresent('qa-browser.txt'),'uploaded file visible');await snap('desktop-list');
  await call('Page.setDownloadBehavior',{behavior:'allow',downloadPath:dir});
  await menu('qa-browser.txt','Скачать');
  // The download can overwrite original fixture; rename source before verifying the resulting artifact.
  await menu('qa-browser.txt','Переименовать');await fill('#dialog-input','renamed-qa.txt');await click('#dialog-submit');await awaitUntil(()=>textPresent('renamed-qa.txt'),'file renamed');
  await menu('renamed-qa.txt','Переместить');await fill('#dialog-input','qa-browser-folder');await click('#dialog-submit');await awaitUntil(async()=>!(await textPresent('renamed-qa.txt')),'move removes from root');
  await click('[title="qa-browser-folder"]');await awaitUntil(()=>textPresent('renamed-qa.txt'),'navigate to moved file');
  await call('Page.setDownloadBehavior',{behavior:'allow',downloadPath:dir});await menu('renamed-qa.txt','Скачать');
  await awaitUntil(async()=>String(await readFile(join(dir,'renamed-qa.txt')))==='QA browser fixture data','browser downloaded exact bytes');
  await menu('renamed-qa.txt','Удалить');await click('#dialog-submit');await awaitUntil(async()=>!(await textPresent('renamed-qa.txt')),'delete removes moved file');
  await click('#breadcrumbs button');await awaitUntil(()=>evaluate(`document.querySelectorAll('#breadcrumbs button').length===1 && document.getElementById('loading').hidden`),'root breadcrumb settled');
  const fixture2=join(dir,'qa-second.txt');await writeFile(fixture2,'QA browser fixture data');
  const input2=await call('DOM.querySelector',{nodeId:(await call('DOM.getDocument')).root.nodeId,selector:'#upload-input'});await call('DOM.setFileInputFiles',{files:[fixture2],nodeId:input2.nodeId});await awaitUntil(()=>textPresent('qa-second.txt'),'re-upload visible');
  await click('#grid-view');await awaitUntil(()=>evaluate(`document.querySelector('#grid-view').getAttribute('aria-pressed')==='true'`),'grid view switch');await snap('desktop-grid');
  await click('#list-view');await fill('#search','no_such_file_qa');await awaitUntil(async()=>!(await textPresent('qa-second.txt')),'filter hides file');await fill('#search','');await awaitUntil(()=>textPresent('qa-second.txt'),'filter restored');
  await call('Page.reload');await awaitUntil(()=>textPresent('qa-second.txt'),'browser reload retains authenticated file');
  await click('#nav-share');await awaitUntil(()=>visible('#share-select'),'authenticated share screen');
  const shareNode=await call('DOM.querySelector',{nodeId:(await call('DOM.getDocument')).root.nodeId,selector:'#share-input'});await call('DOM.setFileInputFiles',{files:[fixture2],nodeId:shareNode.nodeId});await awaitUntil(()=>evaluate(`!document.getElementById('share-upload').disabled`),'share fixture selected');await click('#share-upload');await awaitUntil(()=>visible('#share-result'),'share link displayed');await snap('desktop-sharing');
  const shareUrl=await evaluate(`document.getElementById('share-url').value`);assert.ok(shareUrl.startsWith(base+'/sharing/download/'));assert.equal(await (await fetch(shareUrl)).text(),'QA browser fixture data');
  await click('#revoke-link');await awaitUntil(async()=> (await fetch(shareUrl)).status===404,'revoked link fails');
  // New lifetime choices are exercised through the actual radio elements (not an API shortcut).
  assert.equal(await evaluate(`document.querySelector('input[name="share-lifetime"]:checked').value`),'24h');
  for(const mode of ['10m','1h','5h','24h','once']) {
    await click(`input[name="share-lifetime"][value="${mode}"]`);
    assert.equal(await evaluate(`document.querySelector('input[name="share-lifetime"]:checked').value`),mode);
  }
  assert.ok(await evaluate(`document.querySelector('.lifetime-once').innerText.includes('3 часов')`),'one-time selector displays three-hour waiting time');
  assert.ok(await evaluate(`document.querySelector('#share-mode-note').innerText.includes('3 часов')`),'selected waiting description shows 3h');
  await snap('share-lifetime-once-selected');
  await call('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});
  await sleep(350);await snap('share-lifetime-once-mobile');
  assert.ok(await evaluate(`document.documentElement.scrollWidth<=innerWidth+2`),'mobile lifetime picker width');
  await call('Emulation.setDeviceMetricsOverride',{width:1440,height:900,deviceScaleFactor:1,mobile:false});await sleep(350);
  const oneFixture=join(dir,'qa-once-fixture.txt');await writeFile(oneFixture,'actual one-time browser bytes');
  const onceNode=await call('DOM.querySelector',{nodeId:(await call('DOM.getDocument')).root.nodeId,selector:'#share-input'});
  await call('DOM.setFileInputFiles',{files:[oneFixture],nodeId:onceNode.nodeId});await awaitUntil(()=>evaluate(`!document.getElementById('share-upload').disabled`),'one-time file selected');
  await click('#share-upload');await awaitUntil(()=>visible('#share-result'),'one-time link created');
  const oneUrl=await evaluate(`document.getElementById('share-url').value`);assert.ok(oneUrl.startsWith(base+'/sharing/download/'));
  assert.notEqual(oneUrl,shareUrl);assert.ok(await evaluate(`document.querySelector('#share-mode-badge').innerText.includes('Одноразовая') && [-60000,0,60000].some(delta=>document.querySelector('#share-expiry').innerText.includes(new Intl.DateTimeFormat('ru-RU',{dateStyle:'medium',timeStyle:'short'}).format(new Date(Date.now()+10800000+delta))))`),'created once result displays actual expiry 3h from creation');await snap('share-once-result');
  const landing=await fetch(oneUrl);assert.equal(landing.status,200);assert.ok(landing.headers.get('content-type').includes('text/html'));
  assert.equal((await fetch(oneUrl,{method:'HEAD'})).status,200);
  // Anonymous recipient: log out before navigating. Download destination is separate from original fixture.
  const priorPosts=logoutPosts;await openLogout();await snap('desktop-logout-dialog');await click('#logout-cancel');await awaitCancelled(priorPosts);
  await openLogout();await call('Input.dispatchKeyEvent',{type:'keyDown',key:'Escape',code:'Escape',windowsVirtualKeyCode:27});await call('Input.dispatchKeyEvent',{type:'keyUp',key:'Escape',code:'Escape',windowsVirtualKeyCode:27});await awaitCancelled(priorPosts);
  await openLogout();await mouse(10,10);await awaitCancelled(priorPosts);
  await openLogout();await confirmLogout();
  const downloads=join(dir,'downloads');await mkdir(downloads);await call('Page.setDownloadBehavior',{behavior:'allow',downloadPath:downloads});
  await call('Page.navigate',{url:oneUrl});await awaitUntil(()=>evaluate(`document.querySelector('form[method="post" i] button')?.getClientRects().length`),'one-time landing explicit download');
  assert.ok(await evaluate(`Math.abs(Date.parse(document.querySelector('time').dateTime)-Date.now()-10800000)<15000`),'recipient landing displays actual server expiry 3h from creation');
  await snap('share-once-landing');
  // Opening the page did not consume it; the actual button initiates a browser attachment transfer.
  assert.equal((await fetch(oneUrl)).status,200);
  const downloadButton=await evaluate(`(()=>{const r=document.querySelector('form[method="post" i] button').getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2};})()`);
  await call('Input.dispatchMouseEvent',{type:'mousePressed',...downloadButton,button:'left',clickCount:1});
  await call('Input.dispatchMouseEvent',{type:'mouseReleased',...downloadButton,button:'left',clickCount:1});
  await awaitUntil(async()=>String(await readFile(join(downloads,'qa-once-fixture.txt')))==='actual one-time browser bytes','anonymous real browser one-time downloaded bytes');
  await awaitUntil(async()=>[404,410].includes((await fetch(oneUrl)).status),'consumed one-time link invalid');
  await call('Page.navigate',{url:base+'/'});await awaitUntil(()=>visible('#auth'),'recipient returns to login');
  await fill('#username',username);await fill('#password','QA-123456789-test');await click('#auth-submit');await awaitUntil(()=>textPresent('qa-second.txt'),'original personal file unchanged after share consumption');
  await click('#nav-drive');
  // Responsive screen must fit viewport and reveal workspace navigation.
  await call('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});
  await awaitUntil(()=>visible('#mobile-nav'),'mobile navigation visible');await awaitUntil(()=>evaluate(`document.getElementById('sidebar').getBoundingClientRect().right<=1`),'mobile sidebar settled');await snap('mobile-workspace');
  const dimensions=await evaluate(`({w:document.documentElement.scrollWidth, viewport:innerWidth})`);assert.ok(dimensions.w<=dimensions.viewport+2,JSON.stringify(dimensions));
  await click('#mobile-nav');await awaitUntil(()=>visible('#logout'),'mobile logout visible');await openLogout();await snap('mobile-logout-dialog');const mobilePosts=logoutPosts;await click('#logout-cancel');await awaitCancelled(mobilePosts);await openLogout();await confirmLogout();await snap('mobile-login');
  await fill('#username',username);await fill('#password','wrong-password');await click('#auth-submit');await awaitUntil(()=>visible('#auth-error'),'wrong credentials shown');
  await fill('#password','QA-123456789-test');await click('#auth-submit');await awaitUntil(()=>textPresent('qa-second.txt'),'login restores file');
  // A real server-side revoke while modal is open simulates an in-flight API 401.
  await click('#mobile-nav');await awaitUntil(()=>visible('#logout'),'mobile logout visible again');await openLogout();const beforeForced=logoutPosts;
  const expired=(await call('Network.getAllCookies')).cookies.find(c=>c.name==='access_token');assert.ok(expired);
  assert.equal((await fetch(base+'/users/logout',{method:'POST',headers:{Origin:base,Cookie:'access_token='+expired.value}})).status,200);
  await click('#refresh');await awaitUntil(()=>visible('#auth'),'forced 401 signs out without confirmation');
  assert.ok(await evaluate(`!document.getElementById('logout-dialog').open`),'forced 401 closes confirmation');assert.equal(logoutPosts,beforeForced,'forced 401 did not submit logout');
  assert.deepEqual(jsErrors,[],'Uncaught browser runtime errors');
  console.log('Browser E2E PASS: registration, profile, folder, upload, rename, move, download bytes, delete, grid/list/filter, reload, share lifetime choices / anonymous one-time real browser download / link invalidation, mobile width, centered logout confirmation / Cancel Escape backdrop focus / one POST and revoked replay / forced 401, failed/correct re-login');
} finally {
  ws?.close();browser.kill();await sleep(300);await rm(dir,{recursive:true,force:true});
}
