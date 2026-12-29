// Lightweight JavaScript UI + real Python HTTP integration test; no browser dependency.
import assert from 'node:assert/strict';
import * as fs from 'node:fs';
import vm from 'node:vm';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';

const project = fileURLToPath(new URL('../', import.meta.url));
const temp = fs.mkdtempSync(join(tmpdir(), 'job-workbench-ui-'));
const python = process.env.PYTHON || (process.platform === 'win32' ? 'python' : 'python3');
const queuePath = join(temp,'pending.json');
const server = spawn(python, ['-u', 'server.py', '--data', join(temp, 'test.sqlite3'), '--pending-queue', queuePath,
  '--port', '0', '--interval', '0', '--no-browser'], {cwd:project, stdio:['ignore','pipe','pipe']});
let stderr = '';
server.stderr.on('data', chunk => stderr += chunk.toString());
const exited = once(server, 'exit').catch(() => []);
const rectangles=new Map(), scrolls=[];
class Element {
  constructor(tag){this.tagName=tag;this.children=[];this.handlers={};this.attrs={};this.dataset={};this.classList={toggle:()=>{}};this.nodeType=1;this.disabled=false;this.value='';this.files=[];}
  append(...children){this.children.push(...children);}
  replaceChildren(...items){if(this===contentNode&&document.activeElement&&nodes(this).includes(document.activeElement))document.activeElement=document.body;this.children=items;}
  insertBefore(item,anchor){this.children.splice(this.children.indexOf(anchor),0,item);}
  replaceChild(item,old){this.removeChild(old,item);}
  removeChild(old,replacement){
    if(nodes(contentNode).includes(old)&&nodes(old).includes(document.activeElement))document.activeElement=document.body;
    this.children.splice(this.children.indexOf(old),1,...(replacement?[replacement]:[]));
  }
  set textContent(v){this.children=[{nodeType:3,textContent:String(v)}];}
  get textContent(){return this.children.map(c=>c.textContent??'').join('');}
  setAttribute(k,v){this.attrs[k]=v;}
  removeAttribute(k){delete this.attrs[k];}
  addEventListener(k,f){this.handlers[k]=f;}
  focus(){document.activeElement=this;}
  contains(other){return nodes(this).includes(other);}
  reportValidity(){return true;}
  click(){}
  remove(){}
  scrollIntoView(options){scrolls.push({target:this,options});}
  scrollTo({top}){this.scrollTop=Math.max(0,top);}
  getBoundingClientRect(){return rectangles.get(this.id)??{top:20,bottom:50};}
  get elements(){return Object.fromEntries(nodes(this).filter(c=>c.name).map(c=>[c.name,c]));}
  querySelector(s){return nodes(this).find(x=>matches(x,s));}
  querySelectorAll(s){return nodes(this).filter(el=>s.split(',').some(selector=>
    selector.endsWith('[name]') ? el.tagName===selector.slice(0,-6)&&el.name : matches(el,selector)));}
}
function nodes(e){return [e,...(e.children??[]).flatMap(nodes)];}
function matches(x,s){if(s.startsWith('#'))return x.id===s.slice(1);if(s==='[type=submit]')return x.type==='submit';if(s==='[data-tab]')return !!x.dataset?.tab;return x.tagName===s;}
let host;
const clipboardWrites=[];let clipboardReject=false;
const downloads=[];
class BrowserURL extends URL{
  static createObjectURL(file){downloads.push(file);return 'blob:fixture-profile';}
  static revokeObjectURL(){}
}
const root=new Element('body'), nav=['dashboard','discovery','tracking','profile'].map(id=>{const x=new Element('button');x.dataset.tab=id;return x;});
root.append(...nav);
for(const id of ['content','main','errors','status','clock']){const el=new Element('div');el.id=id;root.append(el);}
const contentNode=root.querySelector('#content');
const document={documentElement:{clientHeight:850},createElement:tag=>new Element(tag),createTextNode:s=>({nodeType:3,textContent:String(s)}),querySelector:s=>root.querySelector(s),querySelectorAll:s=>nodes(root).filter(x=>matches(x,s)),body:root,hidden:false};
function makeTabStorage(){
  const values=new Map();
  return {getItem:key=>values.get(key)??null,setItem:(key,value)=>values.set(key,String(value)),removeItem:key=>values.delete(key)};
}
const tabStorage=makeTabStorage();
function init({hash='',storage=tabStorage,fetchRequest=(p,i)=>fetch(host+p,i)}={}){
const location={origin:host,hash};
const window={sessionStorage:storage,handlers:{},history:{state:null,replaceState(s,t,hash){this.state=s;location.hash=hash;}},
  addEventListener(event,fn){this.handlers[event]=fn;},scrollTo(){},confirm(){return true;}};
const context={document,location,window,navigator:{clipboard:{writeText:async text=>{if(clipboardReject)throw Error("denied");clipboardWrites.push(text);}}}, URL:BrowserURL,URLSearchParams,Blob,Date,Intl,FileReader:class{readAsDataURL(file){this.result='data:message/rfc822;base64,'+Buffer.from(file.content).toString('base64');this.onload();}},fetch:fetchRequest,setInterval(){},setTimeout,queueMicrotask,FormData:class{constructor(f){return Object.entries(f.elements).filter(([,e])=>e.type!=='file').map(([k,e])=>[k,e.value]);}}};
vm.createContext(context);
vm.runInContext(fs.readFileSync(join(project,'web','app.js'),'utf8'),context);
return expr=>vm.runInContext(expr,context);
}
let run;
const byid=id=>{const e=document.querySelector('#'+id);assert(e,'field '+id);return e;};
try {
  host=await new Promise((resolve,reject)=>{
    let output='';
    const timer=setTimeout(()=>reject(new Error('Local test server startup timed out: '+stderr)),10000);
    server.stdout.on('data',chunk=>{
      output+=chunk.toString();
      const m=output.match(/http:\/\/127\.0\.0\.1:\d+/);
      if(m){clearTimeout(timer);resolve(m[0]);}
    });
    server.once('error',e=>{clearTimeout(timer);reject(e);});
    server.once('exit',status=>{clearTimeout(timer);reject(new Error('Local test server stopped ('+status+'): '+stderr));});
  });
  let holdNextQueue=false, capturedQueue, releaseQueue, queueGets=0;
  let holdNextState=false, capturedState, releaseState, stateGets=0;
  run=init({fetchRequest:async(p,i)=>{
    const response=await fetch(host+p,i);
    if(p==='/api/pending-applications')queueGets++;
    if(p==='/api/state')stateGets++;
    if(p==='/api/state'&&holdNextState){
      holdNextState=false;
      const gate=new Promise(resolve=>{releaseState=resolve;});capturedState();
      await gate;
    }
    if(p==='/api/pending-applications'&&holdNextQueue){
      holdNextQueue=false;
      const gate=new Promise(resolve=>{releaseQueue=resolve;});capturedQueue();
      await gate;
    }
    return response;
  }});

  await run('refresh()');
  const request=(path,data)=>run(`request('${path}',${JSON.stringify(data)})`);
  // The dashboard button reads the original source, without copying a row to
  // the application ledger. An unavailable source never falls back to demo.
  const queueButton=label=>nodes(contentNode).find(e=>e.tagName==='button'&&e.textContent===label);
  const queueClick=async label=>{const button=queueButton(label);assert(button,label);await button.handlers.click();};
  await queueClick('待投递');
  assert.match(contentNode.textContent,/来源断开/);
  assert.equal(queueButton('继续办理'),undefined);
  const queue={version:1,source:'DEMO',roles:[
    ['K01','ready',true],['K02','in_progress',true],['K03','done',true],['K04','ready',false]
  ].map(([id,status,materials_ready])=>({id,status,materials_ready,identity:'fixture-'+id,company:'Fictional Lab',title:'Intern '+id,source_valid:true}))};
  const writeQueue=()=>fs.writeFileSync(queuePath,JSON.stringify(queue));
  queue.roles[0].email_application={recipient:'hiring@example.invalid',recipient_verified:true,
    resume_version:'English CV v2',resume_attachment:'CV-v2.pdf',
    required_attachments:[{filename:'CV-v2.pdf',verified:true},{filename:'Transcript.pdf',verified:true}]};
  queue.roles[0].portal_application={url:'https://careers.example.invalid/jobs/K01?jobId=123#apply',url_verified:true};
  queue.roles[1].portal_application={url:'https://careers.example.invalid/jobs/K02',url_verified:true};
  writeQueue();
  await queueClick('刷新清单');
  assert.match(contentNode.textContent,/4 个岗位 · 1 个可继续/);
  assert.equal(nodes(contentNode).filter(e=>e.tagName==='button'&&e.textContent==='继续办理').length,1);
  await queueClick('继续办理');
  assert.match(contentNode.textContent,/已核对原岗位/);
  assert.match(contentNode.textContent,/DEMO \/ K01/);
  assert.match(contentNode.textContent,/hiring@example.invalid/);
  assert.match(contentNode.textContent,/English CV v2/);
  assert.match(contentNode.textContent,/Transcript.pdf/);
  const portalLink=()=>nodes(contentNode).find(e=>e.tagName==='a'&&e.textContent==='打开已核官网');
  const portal=portalLink();
  assert(portal,'verified original job must expose one portal entry');
  assert.match(contentNode.textContent,/careers\.example\.invalid/);
  assert.equal(portal.target,'_blank');assert.equal(portal.rel,'noopener noreferrer');
  const handoff=new URL(portal.href,host);
  assert.equal(handoff.origin,host);assert.equal(handoff.pathname,'/api/pending-applications/open');
  assert.equal(handoff.searchParams.get('source'),'DEMO');assert.equal(handoff.searchParams.get('id'),'K01');
  assert.match(handoff.searchParams.get('identity'),/^[a-f0-9]{64}$/);
  assert.match(handoff.searchParams.get('fingerprint'),/^[a-f0-9]{64}$/);
  assert.equal(handoff.searchParams.has('url'),false);
  // The local Edge repro uses an encoded job title whose unbroken path
  // overflows both desktop and narrow cards without the scoped wrap rule.
  const longPortalUrl='https://careers.example.invalid/jobs/%E4%BA%A7%E5%93%81%E8%AE%BE%E8%AE%A1%E5%AE%9E%E4%B9%A0%E7%94%9F%E9%A6%99%E6%B8%AF%E5%8A%9E%E5%85%AC%E5%AE%A4%E6%9A%91%E6%9C%9F%E6%8B%9B%E8%81%98/J004?jobId=123#apply';
  queue.roles[0].portal_application.url=longPortalUrl;writeQueue();
  await queueClick('刷新清单');
  await queueClick('继续办理');
  const longAddress=nodes(contentNode).find(e=>e.tagName==='p'&&e.textContent.startsWith('原方已核地址：'));
  assert(longAddress,'complete original address must be visible');
  assert.equal(longAddress.textContent,'原方已核地址：'+longPortalUrl,'no elision or rewrite of the URL');
  assert(longAddress.className.split(/\s+/).includes('pending-portal-address'),'long portal address needs scoped wrapping');
  const cssResponse=await fetch(host+'/style.css');
  assert.equal(cssResponse.status,200);
  const css=await cssResponse.text();
  assert.match(css,/\.pending-portal-address\s*\{[^}]*overflow-wrap\s*:\s*anywhere\s*[;}]/,'served stylesheet must wrap the address itself');
  const longLink=portalLink();
  assert(longLink);
  assert.equal(longLink.target,'_blank');assert.equal(longLink.rel,'noopener noreferrer');
  const longHandoff=new URL(longLink.href,host);
  assert.equal(longHandoff.origin,host);assert.equal(longHandoff.pathname,handoff.pathname);
  assert.equal(longHandoff.searchParams.get('source'),'DEMO');assert.equal(longHandoff.searchParams.get('id'),'K01');
  assert.equal(longHandoff.searchParams.get('identity'),handoff.searchParams.get('identity'));
  assert.notEqual(longHandoff.searchParams.get('fingerprint'),handoff.searchParams.get('fingerprint'),'changed URL must retain fresh-check fingerprinting');
  assert.equal(longHandoff.searchParams.has('url'),false);
  // Nothing opens automatically; when the role is withdrawn, polling removes its entry.
  queue.roles[0].portal_application.url_verified=false;writeQueue();
  await run('pollDashboard()');
  assert.equal(portalLink(),undefined);
  await queueClick('继续办理');
  assert.equal(portalLink(),undefined);
  queue.roles[0].portal_application.url_verified=true;writeQueue();
  await run('pollDashboard()');
  await queueClick('继续办理');
  assert(portalLink());
  await queueClick('核对并生成英文邮件草稿');
  assert.match(contentNode.textContent,/未发送/);
  assert.match(byid('pending-mail-subject').value,/Intern K01/);
  assert.match(byid('pending-mail-body').value,/Fictional Lab/);
  byid('pending-mail-body').value='Edited fictional email';
  byid('pending-mail-body').handlers.input();
  await run('refresh()');
  assert.equal(byid('pending-mail-body').value,'Edited fictional email');
  assert.equal((await run("request('/api/state')")).applications.length,0);
  // Copy exactly one current field per explicit click, with a fresh original
  // queue check. Clipboard is simulated; the service and ledger are real.
  const copyLabels=['复制收件人','复制主题','复制正文'];
  const draftEditor=byid('pending-mail-body');
  const subjectEditor=byid('pending-mail-subject');
  subjectEditor.value='Edited fictional subject';subjectEditor.handlers.input();
  const beforeCopyGets=queueGets;
  for(const label of copyLabels)await queueClick(label);
  assert.deepEqual(clipboardWrites,['hiring@example.invalid','Edited fictional subject','Edited fictional email']);
  assert.equal(queueGets-beforeCopyGets,3,'all copies must re-read source');
  assert.equal(byid('pending-mail-body'),draftEditor,'copy must not rebuild current draft');
  clipboardReject=true;await queueClick('复制正文');clipboardReject=false;
  assert.equal(clipboardWrites.length,3);assert.match(document.querySelector('#errors').textContent,/剪贴板/);
  assert.equal(byid('pending-mail-body'),draftEditor);
  // Status changes BEFORE the next heartbeat must reject a copied old draft.
  queue.roles[0].status='done';writeQueue();await queueClick('复制正文');
  assert.equal(clipboardWrites.length,3);assert.equal(document.querySelector('#pending-mail-body'),undefined);
  assert.match(contentNode.textContent,/4 个岗位 · 0 个可继续/);
  queue.roles[0].status='ready';writeQueue();await queueClick('刷新清单');
  await queueClick('继续办理');await queueClick('核对并生成英文邮件草稿');
  queue.roles[0].email_application.recipient='changed@example.invalid';writeQueue();await queueClick('复制收件人');
  assert.equal(clipboardWrites.length,3);assert.equal(document.querySelector('#pending-mail-body'),undefined);
  queue.roles[0].email_application.recipient='hiring@example.invalid';writeQueue();await queueClick('刷新清单');
  await queueClick('继续办理');await queueClick('核对并生成英文邮件草稿');
  // A delayed copy must not survive a source/selection reset.
  const copyCaptured=new Promise(resolve=>{capturedQueue=resolve;});holdNextQueue=true;
  const delayedCopy=queueClick('复制正文');await copyCaptured;
  await queueClick('返回总览');await queueClick('待投递');await queueClick('继续办理');
  await queueClick('核对并生成英文邮件草稿');releaseQueue();await delayedCopy;
  assert.equal(clipboardWrites.length,3,'stale copy must have no side effect');
  // Editing during the fresh check cancels the old click. No silent copy
  // of the previous string, and the user can repeat the click on new text.
  const editCaptured=new Promise(resolve=>{capturedQueue=resolve;});holdNextQueue=true;
  const editCopy=queueClick('复制主题');await editCaptured;
  byid('pending-mail-subject').value='Subject changed in flight';byid('pending-mail-subject').handlers.input();
  releaseQueue();await editCopy;
  assert.equal(clipboardWrites.length,3);assert.match(document.querySelector('#errors').textContent,/已编辑/);
  assert.equal(byid('pending-mail-subject').value,'Subject changed in flight');
  await queueClick('复制主题');assert.equal(clipboardWrites.at(-1),'Subject changed in flight');
  // Withdrawing an attachment rejects copy before the next heartbeat.
  const copyCount=clipboardWrites.length;
  queue.roles[0].email_application.required_attachments[1].verified=false;writeQueue();
  await queueClick('复制主题');assert.equal(clipboardWrites.length,copyCount);
  assert.equal(document.querySelector('#pending-mail-body'),undefined);
  queue.roles[0].email_application.required_attachments[1].verified=true;writeQueue();
  await queueClick('刷新清单');await queueClick('继续办理');await queueClick('核对并生成英文邮件草稿');
  // Source failure rejects both the copy and the old selection.
  fs.unlinkSync(queuePath);await queueClick('复制收件人');assert.equal(clipboardWrites.length,copyCount);
  assert.equal(document.querySelector('#pending-mail-subject'),undefined);assert.match(contentNode.textContent,/来源断开/);
  writeQueue();await queueClick('刷新清单');await queueClick('继续办理');await queueClick('核对并生成英文邮件草稿');
  // Immediate copy recheck must retain current edited draft and show changed
  // unrelated original status, without any mutation of the upstream ledger.
  byid('pending-mail-body').value='Edited current body';byid('pending-mail-body').handlers.input();
  queue.roles[2].status='paused';writeQueue();const upstreamCopy=fs.readFileSync(queuePath,'utf8');
  await queueClick('复制正文');assert.equal(clipboardWrites.at(-1),'Edited current body');
  assert.match(contentNode.textContent,/暂缓/);assert.equal(fs.readFileSync(queuePath,'utf8'),upstreamCopy);
  assert.equal((await run("request('/api/state')")).applications.length,0);
  queue.roles[2].status='done';writeQueue();await run('pollDashboard()');
  // Actual polling must preserve the mounted editors, not only their strings.
  // A different client changes unrelated state, then the user keeps typing.
  for(const id of ['pending-mail-subject','pending-mail-body']){
    const editor=byid(id);
    editor.value='ABC XYZ';editor.handlers.input();
    editor.selectionStart=3;editor.selectionEnd=5;editor.selectionDirection='backward';editor.focus();
    await request('/api/company',{name:'Fictional Poll '+id});
    await run('pollDashboard()');
    assert.match(contentNode.textContent,/未发送/);
    assert.equal(document.activeElement,editor,id+' focus must survive polling');
    assert.equal(byid(id),editor,id+' must remain mounted');
    assert.equal(editor.selectionStart,3);assert.equal(editor.selectionEnd,5);
    assert.equal(editor.selectionDirection,'backward');
    editor.value=editor.value.slice(0,editor.selectionStart)+'T'+editor.value.slice(editor.selectionEnd);
    editor.handlers.input();
    assert.equal(byid(id).value,'ABCTYZ');
    await run('refresh()');
    assert.equal(byid(id),editor,'ordinary state reload must also keep the editor mounted');
    assert.equal(byid(id).value,'ABCTYZ');
  }
  const bodyEditor=byid('pending-mail-body');
  bodyEditor.focus();
  const discoveryNav=nav.find(x=>x.dataset.tab==='discovery');
  await request('/api/company',{name:'Fictional Poll Moved'});
  const stateCaptured=new Promise(resolve=>{capturedState=resolve;});
  holdNextState=true;
  const deferredPoll=run('pollDashboard()');
  await stateCaptured;
  discoveryNav.focus();
  releaseState();await deferredPoll;
  assert.equal(document.activeElement,discoveryNav,'poll must not steal deliberately moved focus');
  assert.equal(run("state.companies.some(c=>c.name==='Fictional Poll Moved')"),true,'delayed poll actually applied data');
  byid('pending-mail-subject').focus();
  await request('/api/company',{name:'Fictional Poll Focus Switch'});
  await run('pollDashboard()');
  assert.equal(document.activeElement,byid('pending-mail-subject'),'poll must keep the newly focused editor');
  assert.equal(byid('pending-mail-body').value,'ABCTYZ');

  // The original ledger alone changes: no workbench mutation, no explicit
  // refresh. The existing dashboard heartbeat must reflect the source.
  const liveBody=byid('pending-mail-body');
  liveBody.focus();
  liveBody.selectionStart=1;liveBody.selectionEnd=4;
  queue.roles[2].status='paused';writeQueue();
  await run('pollDashboard()');
  assert.match(contentNode.textContent,/暂缓/,'independent upstream status must sync during poll');
  assert.equal(byid('pending-mail-body'),liveBody,'unrelated source change must keep editor mounted');
  assert.equal(document.activeElement,liveBody);
  assert.equal(liveBody.selectionStart,1);assert.equal(liveBody.selectionEnd,4);
  assert.equal(liveBody.value,'ABCTYZ');
  queue.roles[2].status='done';
  queue.roles[0].status='done';writeQueue();
  await run('pollDashboard()');
  assert.match(contentNode.textContent,/4 个岗位 · 0 个可继续/);
  assert.equal(queueButton('继续办理'),undefined);
  assert.equal(document.querySelector('#pending-mail-body'),undefined,'done role must invalidate stale draft');
  assert.doesNotMatch(contentNode.textContent,/已核对原岗位/);
  await run('pollDashboard()');
  assert.match(contentNode.textContent,/4 个岗位 · 0 个可继续/);
  assert.equal((await run("request('/api/state')")).applications.length,0);
  queue.roles[0].status='ready';writeQueue();
  await run('pollDashboard()');
  assert.match(contentNode.textContent,/4 个岗位 · 1 个可继续/);
  await queueClick('继续办理');
  await queueClick('核对并生成英文邮件草稿');
  // The reverse direction matters too: a slow ordinary dashboard response
  // cannot prevent a subsequent source heartbeat. The old state response
  // remains pending, while the already-completed first source read is stale.
  await request('/api/company',{name:'Fictional Delayed State With Queue'});
  const stateHeld=new Promise(resolve=>{capturedState=resolve;});holdNextState=true;
  const slowState=run('pollDashboard()');
  await stateHeld;
  const awaitSourceIdle=async()=>{
    const limit=Date.now()+5000;
    while(run('pendingQueuePollEpoch!==null')){
      if(Date.now()>limit)throw Error('source poll failed to finish');
      await new Promise(resolve=>setImmediate(resolve));
    }
  };
  try{
    await awaitSourceIdle();
    const beforeStateHeldQueue=queueGets,beforeStateHeldState=stateGets;
    queue.roles[0].status='done';writeQueue();
    const beforeHeldBytes=fs.readFileSync(queuePath,'utf8');
    await run('pollDashboard()');
    assert.equal(queueGets,beforeStateHeldQueue+1,'source heartbeat must continue while ordinary dashboard state is held');
    assert.equal(stateGets,beforeStateHeldState,'do not start overlapping ordinary state requests');
    assert.match(contentNode.textContent,/4 个岗位 · 0 个可继续/);
    assert.equal(document.querySelector('#pending-mail-body'),undefined);
    assert.equal(portalLink(),undefined);
    assert.equal(queueButton('继续办理'),undefined);
    assert.equal(fs.readFileSync(queuePath,'utf8'),beforeHeldBytes);
    // Each later heartbeat follows the same independent rule; closing the
    // panel still suppresses source reads while the state response is pending.
    const queueHeld=new Promise(resolve=>{capturedQueue=resolve;});holdNextQueue=true;
    const secondSource=run('pollDashboard()');
    await queueHeld;
    const releaseSecondSource=releaseQueue;
    try{
      await run('pollDashboard()');
      assert.equal(queueGets,beforeStateHeldQueue+2,'no duplicate source read while its latest request is held');
      assert.equal(stateGets,beforeStateHeldState);
    }finally{releaseSecondSource();await secondSource;}
    await queueClick('返回总览');
    await run('pollDashboard()');
    assert.equal(queueGets,beforeStateHeldQueue+2);
    assert.equal(stateGets,beforeStateHeldState);
    await queueClick('待投递');
    assert.match(contentNode.textContent,/4 个岗位 · 0 个可继续/);
  }finally{releaseState();await slowState;}
  assert.equal(run("state.companies.some(c=>c.name==='Fictional Delayed State With Queue')"),true,'late state response applies unrelated state without reverting queue');
  assert.match(contentNode.textContent,/4 个岗位 · 0 个可继续/);
  assert.equal(document.querySelector('#pending-mail-body'),undefined);
  assert.equal((await run("request('/api/state')")).applications.length,0);
  queue.roles[0].status='ready';writeQueue();
  await run('pollDashboard()');
  assert.match(contentNode.textContent,/4 个岗位 · 1 个可继续/);
  await queueClick('继续办理');
  await queueClick('核对并生成英文邮件草稿');
  // Changes to the selected role's confirmed metadata revoke the old draft.
  const originalRecipient=queue.roles[0].email_application.recipient;
  queue.roles[0].email_application.recipient='new@example.invalid';writeQueue();
  await run('pollDashboard()');
  assert.equal(document.querySelector('#pending-mail-body'),undefined);
  assert.doesNotMatch(contentNode.textContent,/已核对原岗位/);
  queue.roles[0].email_application.recipient=originalRecipient;writeQueue();
  await run('pollDashboard()');
  await queueClick('继续办理');
  await queueClick('核对并生成英文邮件草稿');
  fs.unlinkSync(queuePath);
  await run('pollDashboard()');
  assert.match(contentNode.textContent,/来源断开/);
  assert.equal(document.querySelector('#pending-mail-body'),undefined);
  assert.equal(queueButton('继续办理'),undefined);
  writeQueue();
  await run('pollDashboard()');
  assert.match(contentNode.textContent,/4 个岗位 · 1 个可继续/);
  // An older background result may not overwrite a newer explicit read.
  const backgroundCaptured=new Promise(resolve=>{capturedQueue=resolve;});
  holdNextQueue=true;
  const slowBackground=run('pollDashboard()');
  await backgroundCaptured;
  // A held source request must not hold the normal state refresh; use a
  // second heartbeat if the first state request already finished.
  await request('/api/company',{name:'Fictional While Queue Held'});
  // State and source polls are independent; wait on the real prior state
  // request completion rather than relying on a time delay.
  while(run('pollActive'))await new Promise(resolve=>setImmediate(resolve));
  await run('pollDashboard()');
  assert.equal(run("state.companies.some(c=>c.name==='Fictional While Queue Held')"),true);
  queue.roles[0].status='done';writeQueue();
  await queueClick('刷新清单');
  releaseQueue();await slowBackground;
  assert.match(contentNode.textContent,/4 个岗位 · 0 个可继续/);
  queue.roles[0].status='ready';writeQueue();
  await run('pollDashboard()');
  await queueClick('继续办理');
  await queueClick('核对并生成英文邮件草稿');
  assert.match(byid('pending-mail-body').value,/Fictional Lab/);
  // A later close and reopen also wins over an in-flight background result.
  const closeCaptured=new Promise(resolve=>{capturedQueue=resolve;});
  holdNextQueue=true;
  const closingPoll=run('pollDashboard()');
  await closeCaptured;
  await queueClick('返回总览');
  queue.roles[0].status='done';writeQueue();
  await queueClick('待投递');
  releaseQueue();await closingPoll;
  assert.match(contentNode.textContent,/4 个岗位 · 0 个可继续/);
  await queueClick('返回总览');
  const closedGets=queueGets;
  await run('pollDashboard()');
  assert.equal(queueGets,closedGets,'closed panel must not read the external source');
  queue.roles[0].status='ready';writeQueue();
  await queueClick('待投递');
  await queueClick('继续办理');
  await queueClick('核对并生成英文邮件草稿');
  byid('pending-mail-body').value='Edited current body';byid('pending-mail-body').handlers.input();
  // A held, abandoned explicit read must not block the new pane's heartbeat.
  // Actual HTTP service + controlled response delivery (no real mail).
  for(const [mode,label] of [['copy','复制正文'],['refresh','刷新清单'],['select','继续办理'],['draft','核对并生成英文邮件草稿']]){
    if(mode==='draft')await queueClick('继续办理');
    const captured=new Promise(resolve=>{capturedQueue=resolve;});holdNextQueue=true;
    const abandoned=queueClick(label);await captured;
    const releaseAbandoned=releaseQueue;
    const beforeAbandonedCopy=clipboardWrites.length;
    try{
      await queueClick('返回总览');await queueClick('待投递');await queueClick('继续办理');
      await queueClick('核对并生成英文邮件草稿');
      byid('pending-mail-body').value='New fictional draft';byid('pending-mail-body').handlers.input();
      queue.roles[0].status='done';writeQueue();
      const reads=queueGets;
      await run('pollDashboard()');
      assert.equal(queueGets,reads+1,mode+': abandoned explicit action must not block new panel sync');
      assert.match(contentNode.textContent,/4 个岗位 · 0 个可继续/);
      assert.equal(document.querySelector('#pending-mail-body'),undefined);
      assert.equal(portalLink(),undefined);
    }finally{releaseAbandoned();await abandoned;}
    assert.match(contentNode.textContent,/4 个岗位 · 0 个可继续/,'abandoned response must not restore original state');
    assert.equal(clipboardWrites.length,beforeAbandonedCopy,'abandoned copy cannot write clipboard');
    assert.equal((await run("request('/api/state')")).applications.length,0);
    assert.deepEqual(JSON.parse(fs.readFileSync(queuePath,'utf8')),queue);
    queue.roles[0].status='ready';writeQueue();await run('pollDashboard()');
    await queueClick('继续办理');await queueClick('核对并生成英文邮件草稿');
  }

  // A stale copy's completion must not release the newer copy's own guard.
  const copyAWithhold=new Promise(resolve=>{capturedQueue=resolve;});holdNextQueue=true;
  const copyA=queueClick('复制正文');await copyAWithhold;const releaseCopyA=releaseQueue;
  let copyB,releaseCopyB;
  try{
    await queueClick('返回总览');await queueClick('待投递');await queueClick('继续办理');
    await queueClick('核对并生成英文邮件草稿');
    const copyBWithhold=new Promise(resolve=>{capturedQueue=resolve;});holdNextQueue=true;
    copyB=queueClick('复制主题');await copyBWithhold;releaseCopyB=releaseQueue;
    releaseCopyA();await copyA;
    const reads=queueGets;
    await run('pollDashboard()');
    assert.equal(queueGets,reads,'older copy cannot release newer copy guard');
    releaseCopyB();await copyB;
    assert.equal(clipboardWrites.at(-1),byid('pending-mail-subject').value);
    queue.roles[0].status='done';writeQueue();await run('pollDashboard()');
    assert.equal(queueGets,reads+1,'current copy completion must release its guard');
    assert.match(contentNode.textContent,/4 个岗位 · 0 个可继续/);
    assert.equal(document.querySelector('#pending-mail-body'),undefined);
  }finally{releaseCopyA();await copyA;if(copyB){releaseCopyB();await copyB;}}
  queue.roles[0].status='ready';writeQueue();await run('pollDashboard()');
  await queueClick('继续办理');await queueClick('核对并生成英文邮件草稿');

  // Native acceptance: an abandoned old-panel poll must not prevent the
  // new panel from synchronizing independently, or release its newer guard.
  async function holdQueuePoll(){
    const captured=new Promise(resolve=>{capturedQueue=resolve;});
    holdNextQueue=true;
    const pending=run('pollDashboard()');
    const started=await Promise.race([captured.then(()=>true),pending.then(()=>false)]);
    assert.equal(started,true,'current generation must issue its own queue GET');
    const release=releaseQueue;
    while(run('pollActive'))await new Promise(resolve=>setImmediate(resolve));
    return {pending,release};
  }
  async function reopenDraft(mode){
    if(mode==='reopen'){
      await queueClick('返回总览');
      await queueClick('待投递');
    }else await queueClick('刷新清单');
    await queueClick('继续办理');
    await queueClick('核对并生成英文邮件草稿');
    byid('pending-mail-body').value='Edited fictional old draft';
    byid('pending-mail-body').handlers.input();
  }
  for(const mode of ['refresh','reopen']){
    // A remains blocked even as current B finishes and revokes the draft.
    let old=await holdQueuePoll();
    try{
      await reopenDraft(mode);
      queue.roles[0].status='done';writeQueue();
      const getsBefore=queueGets;
      await run('pollDashboard()');
      assert.equal(queueGets,getsBefore+1,mode+': old poll must not block a current read');
      assert.match(contentNode.textContent,/4 个岗位 · 0 个可继续/);
      assert.equal(document.querySelector('#pending-mail-body'),undefined);
      assert.equal(queueButton('继续办理'),undefined);
      assert.match(byid('errors').textContent,/重新核对/);
      await run('pollDashboard()');
      assert.match(contentNode.textContent,/4 个岗位 · 0 个可继续/);
    }finally{old.release();await old.pending;}
    assert.match(contentNode.textContent,/4 个岗位 · 0 个可继续/,'late old result must not roll back new result');
    assert.equal(document.querySelector('#pending-mail-body'),undefined);
    queue.roles[0].status='ready';writeQueue();
    await run('pollDashboard()');
    await reopenDraft('refresh');

    // Separate ordering: finish A while B is still waiting. Its finally
    // must not allow duplicate current-generation reads, and B can still
    // revoke the edited draft when it completes.
    old=await holdQueuePoll();
    let current;
    try{
      await reopenDraft(mode);
      queue.roles[0].status='done';writeQueue();
      current=await holdQueuePoll();
      const getsBefore=queueGets;
      old.release();await old.pending;
      assert.equal(byid('pending-mail-body').value,'Edited fictional old draft');
      await run('pollDashboard()');
      assert.equal(queueGets,getsBefore,mode+': old completion must not release the current guard');
      current.release();await current.pending;
      assert.match(contentNode.textContent,/4 个岗位 · 0 个可继续/);
      assert.equal(document.querySelector('#pending-mail-body'),undefined);
      assert.equal(queueButton('继续办理'),undefined);
      assert.match(byid('errors').textContent,/重新核对/);
      await run('pollDashboard()');
      assert.equal(queueGets,getsBefore+1,'current owner must release its guard after finishing');
      assert.equal((await run("request('/api/state')")).applications.length,0);
    }finally{
      old.release();await old.pending;
      if(current){current.release();await current.pending;}
      // A failed start may leave the test hook armed, not an actual request.
      holdNextQueue=false;
    }
    queue.roles[0].status='ready';writeQueue();
    await run('pollDashboard()');
    await reopenDraft('refresh');
  }

  // Same-document capture is a real hash-change route, not a direct call to
  // the cleanup helper. Both a visible draft and an in-flight generation
  // must be invalidated, and a subsequent explicit read is authoritative.
  const captureOther=()=>run("location.hash='#discovery?capture='+encodeURIComponent(JSON.stringify({company:'Second Fictional Company',title:'Different Role'}));window.handlers.hashchange()");
  const dashboardNav=nav.find(x=>x.dataset.tab==='dashboard');
  byid('pending-mail-body').value='FICTIONAL K01 MESSAGE';
  byid('pending-mail-body').handlers.input();
  captureOther();
  assert.equal(byid('job-company').value,'Second Fictional Company');
  queue.roles[0].status='done';writeQueue();
  dashboardNav.handlers.click();
  assert.equal(document.querySelector('#pending-mail-body'),undefined,'capture route must discard old draft');
  assert.equal(queueButton('继续办理'),undefined,'capture route must discard stale queue');
  assert.equal(queueButton('刷新清单'),undefined);
  await queueClick('待投递');
  assert.match(contentNode.textContent,/4 个岗位 · 0 个可继续/);
  queue.roles[0].status='ready';writeQueue();
  await queueClick('刷新清单');
  await queueClick('继续办理');
  const pendingCaptured=new Promise(resolve=>{capturedQueue=resolve;});
  holdNextQueue=true;
  const lateDraft=queueClick('核对并生成英文邮件草稿');
  await pendingCaptured;
  captureOther();
  queue.roles[0].status='done';writeQueue();
  dashboardNav.handlers.click();
  releaseQueue();await lateDraft;
  assert.equal(document.querySelector('#pending-mail-body'),undefined,'late original response must not restore draft');
  assert.equal(queueButton('继续办理'),undefined);
  await queueClick('待投递');
  assert.match(contentNode.textContent,/4 个岗位 · 0 个可继续/);
  queue.roles[0].status='ready';writeQueue();
  await queueClick('刷新清单');
  await queueClick('继续办理');
  await queueClick('核对并生成英文邮件草稿');
  assert.match(byid('pending-mail-body').value,/Fictional Lab/);
  assert.doesNotMatch(byid('pending-mail-body').value,/FICTIONAL K01 MESSAGE/);
  // A second late response must not overwrite the fresh queue, even when
  // the user reopens the pane before it arrives.
  await queueClick('继续办理');
  const secondCaptured=new Promise(resolve=>{capturedQueue=resolve;});
  holdNextQueue=true;
  const secondLate=queueClick('核对并生成英文邮件草稿');
  await secondCaptured;
  captureOther();
  queue.roles[0].status='done';writeQueue();
  dashboardNav.handlers.click();
  await queueClick('待投递');
  assert.match(contentNode.textContent,/4 个岗位 · 0 个可继续/);
  releaseQueue();await secondLate;
  assert.equal(document.querySelector('#pending-mail-body'),undefined);
  assert.match(contentNode.textContent,/4 个岗位 · 0 个可继续/);
  queue.roles[0].status='ready';writeQueue();
  await queueClick('刷新清单');
  await queueClick('继续办理');
  await queueClick('核对并生成英文邮件草稿');
  nav.find(x=>x.dataset.tab==='tracking').handlers.click();
  dashboardNav.handlers.click();
  assert.equal(document.querySelector('#pending-mail-body'),undefined,'ordinary navigation still discards draft');
  await queueClick('待投递');
  await queueClick('继续办理');
  await queueClick('核对并生成英文邮件草稿');
  assert.equal((await run("request('/api/state')")).applications.length,0);
  scrolls.length=0; // Capture intentionally scrolls to its own draft.
  // Changing the recipient before generation must not silently substitute it.
  await queueClick('继续办理');
  queue.roles[0].email_application.recipient='different@example.invalid';writeQueue();
  await queueClick('核对并生成英文邮件草稿');
  assert.equal(document.querySelector('#pending-mail-body'),undefined);
  assert.match(contentNode.textContent,/different@example.invalid/);
  queue.roles[0].email_application.resume_version='English CV v3';writeQueue();
  await queueClick('核对并生成英文邮件草稿');
  assert.equal(document.querySelector('#pending-mail-body'),undefined);
  assert.match(contentNode.textContent,/English CV v3/);
  await queueClick('核对并生成英文邮件草稿');
  assert.match(byid('pending-mail-body').value,/Fictional Lab/);
  await queueClick('继续办理');
  queue.roles[0].email_application.required_attachments[1].verified=false;writeQueue();
  await queueClick('核对并生成英文邮件草稿');
  assert.equal(document.querySelector('#pending-mail-body'),undefined);
  assert.equal(queueButton('核对并生成英文邮件草稿'),undefined);
  assert.match(contentNode.textContent,/附件/);
  // A new selection with no email metadata cannot retain a previous draft.
  delete queue.roles[0].email_application;writeQueue();
  await queueClick('继续办理');
  assert.match(contentNode.textContent,/尚未提供邮件申请核对信息/);
  assert.equal(document.querySelector('#pending-mail-body'),undefined);
  queue.roles[0].status='done';writeQueue();
  // A still-visible continue button must recheck current upstream status.
  await queueClick('继续办理');
  assert.match(contentNode.textContent,/4 个岗位 · 0 个可继续/);
  assert.doesNotMatch(contentNode.textContent,/已核对原岗位/);
  await queueClick('刷新清单');
  await queueClick('刷新清单');
  assert.match(contentNode.textContent,/4 个岗位 · 0 个可继续/);
  assert.equal((await run("request('/api/state')")).applications.length,0);
  queue.roles[0].status='ready';writeQueue();
  const captured=new Promise(resolve=>{capturedQueue=resolve;});
  holdNextQueue=true;
  const oldRead=queueClick('刷新清单');
  await captured;
  queue.roles[0].status='done';writeQueue();
  await queueClick('刷新清单');
  releaseQueue();
  await oldRead;
  assert.match(contentNode.textContent,/4 个岗位 · 0 个可继续/);
  assert.equal(queueButton('继续办理'),undefined);
  queue.roles[0].status='ready';queue.roles[0].identity='replacement';writeQueue();
  await queueClick('刷新清单');
  assert.match(contentNode.textContent,/身份冲突/);
  assert.equal(queueButton('继续办理'),undefined);
  // The previously completed K01 cannot reappear as ready under a new ID.
  queue.roles[0].identity='fixture-K01';queue.roles[0].id='K05';writeQueue();
  await queueClick('刷新清单');
  assert.match(contentNode.textContent,/4 个岗位 · 0 个可继续/);
  assert.match(contentNode.textContent,/身份冲突/);
  assert.equal(queueButton('继续办理'),undefined);
  await queueClick('刷新清单');
  assert.equal(queueButton('继续办理'),undefined);
  assert.equal((await run("request('/api/state')")).applications.length,0);
  fs.unlinkSync(queuePath);
  await queueClick('刷新清单');
  assert.match(contentNode.textContent,/来源断开/);
  assert.equal(queueButton('继续办理'),undefined);
  await queueClick('返回总览');
  assert.equal(queueButton('刷新清单'),undefined);

  // A long original queue must let the user get straight to actionable
  // rows without changing the source, the eligibility rules or the draft.
  const largeQueue={version:1,source:'FILTER-DEMO',roles:Array.from({length:240},(_,i)=>({
    id:'L'+String(i+1).padStart(3,'0'),identity:'filter-fixture-'+i,company:'Fictional Queue Lab',
    title:'Intern '+String(i+1).padStart(3,'0'),status:i%3===0?'done':i%3===1?'in_progress':'paused',
    materials_ready:true,source_valid:true
  }))};
  const firstReady=largeQueue.roles[238], secondReady=largeQueue.roles[239];
  firstReady.status=secondReady.status='ready';
  largeQueue.roles[10].status='ready';largeQueue.roles[10].source_valid=false;
  largeQueue.roles[11].status='ready';largeQueue.roles[11].materials_ready=false;
  largeQueue.roles[12].status='ready';largeQueue.roles[12].identity='';
  firstReady.email_application={recipient:'fixture@example.invalid',recipient_verified:true,
    resume_version:'CV v1',resume_attachment:'CV.pdf',required_attachments:[{filename:'CV.pdf',verified:true}]};
  firstReady.portal_application={url:'https://careers.example.invalid/L239',url_verified:true};
  secondReady.portal_application={url:'https://careers.example.invalid/L240',url_verified:true};
  largeQueue.roles[10].email_application=structuredClone(firstReady.email_application);
  largeQueue.roles[10].portal_application=structuredClone(firstReady.portal_application);
  const writeLarge=()=>fs.writeFileSync(queuePath,JSON.stringify(largeQueue));
  writeLarge();
  await queueClick('待投递');
  const visibleRows=()=>nodes(byid('pending-queue-list')).filter(e=>e.tagName==='li');
  assert.equal(visibleRows().length,240,'baseline exposes 238 blocked rows ahead of actionable jobs');
  assert.match(contentNode.textContent,/240 个岗位 · 2 个可继续/);
  assert.match(visibleRows()[238].textContent,/邮件已核 · 官网已核/,'both channels visible before opening a role');
  assert.match(visibleRows()[239].textContent,/邮件待核 · 官网已核/,'portal-only role is distinguishable before selection');
  assert.doesNotMatch(visibleRows()[10].textContent,/邮件已核|官网已核/,'blocked row never advertises a channel');
  assert.equal(nodes(byid('pending-queue-list')).filter(e=>e.tagName==='a').length,0,'no direct links in snapshot');
  const filter=()=>byid('pending-queue-ready-only');
  assert.equal(filter().attrs['aria-pressed'],'false');
  assert.equal(filter().attrs['aria-controls'],'pending-queue-list');
  assert.match(filter().className,/view-choice/);
  const sourceBefore=fs.readFileSync(queuePath);
  const getsBeforeFilter=queueGets;
  const channel=()=>byid('pending-queue-channel');
  const chooseChannel=value=>{const input=channel();input.value=value;input.handlers.change({target:input});};
  assert.equal(channel().value,'','all original roles remain visible by default');
  channel().focus();
  chooseChannel('email');
  assert.equal(visibleRows().length,1,'one click should show just roles with verified mail preparation');
  assert.match(visibleRows()[0].textContent,/L239/);
  assert.equal(document.activeElement,channel());
  assert.match(contentNode.textContent,/240 个岗位 · 2 个可继续/);
  assert.match(contentNode.textContent,/当前显示 1 个岗位/);
  chooseChannel('portal');
  assert.equal(visibleRows().length,2);
  assert.match(visibleRows()[1].textContent,/L240/);
  chooseChannel('');
  assert.equal(visibleRows().length,240);
  assert.equal(queueGets,getsBeforeFilter,'channel filtering must not read the source or authorize navigation');
  const queueSearch=()=>byid('pending-queue-search');
  const searchQueue=value=>{const input=queueSearch();input.value=value;input.handlers.input({target:input});};
  queueSearch().focus();
  searchQueue('Ｌ２３９');
  assert.equal(document.activeElement,queueSearch());
  assert.equal(visibleRows().length,1,'find original stable number without scanning 240 rows');
  assert.match(visibleRows()[0].textContent,/L239/);
  assert.match(contentNode.textContent,/240 个岗位 · 2 个可继续/);
  assert.match(contentNode.textContent,/当前显示 1 个岗位/);
  assert.equal(queueGets,getsBeforeFilter,'search only filters current snapshot');
  searchQueue('fictional  240');
  assert.equal(visibleRows().length,1);
  assert.match(visibleRows()[0].textContent,/L240/);
  searchQueue('L011');
  assert.equal(visibleRows().length,1);
  assert.match(visibleRows()[0].textContent,/来源失效/);
  assert.equal(queueButton('继续办理'),undefined);
  await filter().handlers.click();
  assert.equal(visibleRows().length,0,'text search and readiness intersect');
  assert.match(contentNode.textContent,/没有匹配/);
  await filter().handlers.click();
  searchQueue('');
  assert.equal(visibleRows().length,240);
  assert.equal(queueGets,getsBeforeFilter);
  filter().focus();await filter().handlers.click();
  assert.equal(filter().attrs['aria-pressed'],'true');
  assert.equal(document.activeElement,filter());
  assert.equal(queueGets,getsBeforeFilter,'filter only changes the existing view');
  assert.equal(visibleRows().length,2);
  assert.match(visibleRows()[0].textContent,/L239/);
  assert.match(visibleRows()[1].textContent,/L240/);
  assert.match(contentNode.textContent,/240 个岗位 · 2 个可继续/);
  assert.deepEqual(fs.readFileSync(queuePath),sourceBefore);
  // The long queue must not require scrolling through the original list to
  // reach the selected role's mail and portal controls.
  await filter().handlers.click();
  assert.equal(visibleRows().length,240);
  const beforeOpenScroll=scrolls.length;
  await queueClick('继续办理');
  const selectedHeading=()=>nodes(contentNode).find(e=>e.tagName==='h3'&&e.textContent==='已核对原岗位');
  assert(selectedHeading());
  assert.equal(document.activeElement,selectedHeading(),'explicit selection must land at the verified role');
  assert.equal(scrolls.length,beforeOpenScroll+1,'explicit selection must reveal the verified role');
  assert.equal(scrolls.at(-1).target,selectedHeading());
  assert.ok(nodes(contentNode).indexOf(selectedHeading())<nodes(contentNode).indexOf(byid('pending-queue-list')),
    'verified role actions must precede the 240 row list');
  await filter().handlers.click();
  assert.equal(filter().attrs['aria-pressed'],'true');
  const beforeDraftScroll=scrolls.length;
  await queueClick('核对并生成英文邮件草稿');
  assert.equal(document.activeElement,selectedHeading(),'explicit draft preparation must return to the verified role');
  assert.equal(scrolls.length,beforeDraftScroll+1);
  assert.equal(scrolls.at(-1).target,selectedHeading());
  const afterDraftScroll=scrolls.length;
  const filterEditor=byid('pending-mail-body');
  filterEditor.value='Fictional edited message';filterEditor.handlers.input();
  await filter().handlers.click();
  assert.equal(visibleRows().length,240);
  assert.equal(byid('pending-mail-body'),filterEditor);
  assert.equal(filterEditor.value,'Fictional edited message');
  chooseChannel('email');
  assert.equal(visibleRows().length,1);
  assert.equal(byid('pending-mail-body'),filterEditor);
  searchQueue('l240');
  assert.equal(visibleRows().length,0,'channel and search must intersect');
  assert.match(contentNode.textContent,/没有匹配/);
  chooseChannel('portal');
  assert.equal(visibleRows().length,1);
  assert.match(visibleRows()[0].textContent,/L240/);
  assert.equal(byid('pending-mail-body'),filterEditor,'search never swaps the selected original role');
  assert.match(contentNode.textContent,/FILTER-DEMO \/ L239/);
  assert.equal(filterEditor.value,'Fictional edited message');
  const searchInput=queueSearch();
  searchQueue('L239');
  searchInput.focus();
  largeQueue.roles[0].status='in_progress';
  chooseChannel('email');
  secondReady.email_application=structuredClone(firstReady.email_application);
  secondReady.portal_application.url_verified=false;writeLarge();
  await run('pollDashboard()');
  assert.equal(queueSearch(),searchInput);
  assert.equal(channel().value,'email','background changes preserve channel filter');
  assert.equal(document.activeElement,searchInput);
  assert.equal(scrolls.length,afterDraftScroll,'filters and background updates must not scroll');
  searchQueue('');
  await filter().handlers.click();
  assert.equal(visibleRows().length,2);
  assert.match(visibleRows()[1].textContent,/邮件已核 · 官网待核/,'unrelated channel changes sync without switching or clearing draft');
  chooseChannel('portal');
  assert.equal(visibleRows().length,1,'the role with a revoked portal no longer matches');
  assert.match(visibleRows()[0].textContent,/L239/);
  chooseChannel('email');
  assert.equal(visibleRows().length,2);
  assert.equal(byid('pending-mail-body'),filterEditor);
  assert(portalLink());
  secondReady.status='done';writeLarge();
  await run('pollDashboard()');
  assert.equal(visibleRows().length,1);
  assert.equal(byid('pending-mail-body'),filterEditor);
  assert.match(visibleRows()[0].textContent,/L239/);
  searchQueue('L239');
  firstReady.status='done';writeLarge();
  await run('pollDashboard()');
  assert.equal(filter().attrs['aria-pressed'],'true');
  assert.equal(visibleRows().length,0);
  assert.match(contentNode.textContent,/240 个岗位 · 0 个可继续/);
  assert.equal(queueSearch().value,'L239');
  assert.match(contentNode.textContent,/没有匹配/);
  searchQueue('');
  assert.match(contentNode.textContent,/没有匹配/);
  chooseChannel('');
  assert.match(contentNode.textContent,/当前没有可继续的岗位/);
  assert.equal(document.querySelector('#pending-mail-body'),undefined);
  assert.equal(portalLink(),undefined);
  assert.equal(queueButton('继续办理'),undefined);
  await filter().handlers.click();
  assert.equal(visibleRows().length,240);
  assert.match(contentNode.textContent,/已办/);
  assert.match(contentNode.textContent,/来源失效|待核实/);
  assert.match(contentNode.textContent,/材料不齐/);
  assert.match(contentNode.textContent,/身份不明/);
  await filter().handlers.click();
  largeQueue.roles[0].status='ready';writeLarge();
  await run('pollDashboard()');
  assert.equal(visibleRows().length,1);
  assert.match(visibleRows()[0].textContent,/L001/);
  assert.match(visibleRows()[0].textContent,/邮件待核 · 官网待核/,'no channel must not look verified');
  chooseChannel('email');
  assert.equal(visibleRows().length,0,'ready without verified channel is not a channel match');
  await queueClick('刷新清单');
  assert.equal(channel().value,'email');
  assert.equal(visibleRows().length,0);
  assert.equal(filter().attrs['aria-pressed'],'true');
  fs.unlinkSync(queuePath);
  await run('pollDashboard()');
  assert.match(contentNode.textContent,/来源断开/);
  assert.equal(channel().value,'email');
  assert.equal(visibleRows().length,0);
  assert.equal(queueButton('继续办理'),undefined);
  writeLarge();await run('pollDashboard()');
  assert.equal(visibleRows().length,0,'source recovery respects the selected channel');
  chooseChannel('');
  assert.equal(visibleRows().length,1);
  assert.equal((await run("request('/api/state')")).applications.length,0);
  assert.deepEqual(JSON.parse(fs.readFileSync(queuePath,'utf8')),largeQueue);
  chooseChannel('portal');
  assert.equal(visibleRows().length,0);
  await queueClick('返回总览');
  await queueClick('待投递');
  assert.equal(channel().value,'','reopen restores all channels');
  assert.equal(filter().attrs['aria-pressed'],'false');
  assert.equal(visibleRows().length,240);
  searchQueue('L001');
  await queueClick('刷新清单');
  assert.equal(queueSearch().value,'L001');
  assert.equal(visibleRows().length,1);
  await queueClick('返回总览');
  await queueClick('待投递');
  assert.equal(queueSearch().value,'');
  assert.equal(visibleRows().length,240);
  await queueClick('返回总览');
  assert.equal(document.querySelector('#pending-mail-body'),undefined);
  fs.unlinkSync(queuePath);
  scrolls.length=0; // Start the unrelated dashboard overflow scroll assertions fresh.

  const company='Fictional Overflow Lab', title='Intern';
  const basics={company,title,submitted_at:'2026-12-01 09:00'};
  for(let i=1;i<=8;i++) await request('/api/application',{...basics,requisition:'VISIBLE-'+i,status:'assessment',deadline:'2099-01-01 08:00'});
  const extra=(await request('/api/application',{...basics,requisition:'OVERFLOW-1',status:'submitted'})).application;
  const preview=(task,text,sent)=>request('/api/notice/preview',{company,title,requisition:extra.requisition,received_at:sent,
    text:'Company: '+company+'\nRole: '+title+'\nJob ID: '+extra.requisition+'\nAssessment ID: '+task+'\n'+text});
  const apply=(p,overrides={})=>request('/api/notice/apply',{token:p.token,application_id:extra.id,overrides});
  for(const [id,date] of [['EXTRA-A','2099-01-02 10:00 HKT'],['EXTRA-B','2099-01-03']]){
    const notice=await preview(id,'Online assessment. Deadline: '+date+'.','2026-12-04 12:00');
    assert((await apply(notice)).applied);
  }
  await run('refresh()');
  const overflow=()=>byid('dashboard-more-todos');
  const details=()=>byid('dashboard-assessments-'+extra.id);
  assert.equal(overflow().open,false);
  assert.match(overflow().textContent,/其余 1 条待办/);
  assert(nodes(overflow()).includes(details()));
  overflow().open=true;
  assert.match(details().textContent,/2 项已识别待完成测评/);
  assert.match(details().textContent,/EXTRA-A：.*10:00/);
  assert.match(details().textContent,/EXTRA-B：.*未注明时刻/);
  function focusTarget(){return nodes(overflow()).find(n=>n.tagName==='button'&&n.textContent==='看记录');}
  focusTarget().focus();
  assert.equal(document.activeElement,focusTarget());
  await request('/api/application',{id:extra.id,next_action:'Changed by another tab'});
  await run('pollDashboard()');
  assert.match(overflow().textContent,/Changed by another tab/);
  assert.equal(overflow().open,true);
  assert.equal(document.activeElement===focusTarget(),true,'keyboard focus must remain on the same application after poll');
  assert.equal(scrolls.length,0,'updating a visible item must not scroll');
  await document.activeElement.handlers.click();
  assert.equal(byid('app-requisition').value,extra.requisition);
  scrolls.length=0; // Opening the editor intentionally scrolls to it.
  run("setTab('dashboard')");
  const listId='dashboard-todo-open-';
  const first=(await request('/api/state')).today[0];
  const firstId=listId+first.id;
  // First -> ninth starts with the overflow collapsed; the new button is below.
  overflow().open=false;
  byid(firstId).focus();
  rectangles.set(firstId,{top:1311,bottom:1345});
  await request('/api/application',{id:first.id,deadline:'2099-01-28 12:00'});
  await run('pollDashboard()');
  assert.equal(document.activeElement,byid(firstId));
  assert(overflow().open&&nodes(overflow()).includes(byid(firstId)));
  // Ninth -> first, now above the viewport.
  rectangles.set(firstId,{top:-145,bottom:-111});
  await request('/api/application',{id:first.id,deadline:'2099-01-01 08:00'});
  await run('pollDashboard()');
  assert.equal(document.activeElement,byid(firstId));
  assert(!nodes(overflow()).includes(byid(firstId)));
  // Ninth removed: fallback heading is also above the viewport.
  overflow().open=true;
  focusTarget().focus();
  rectangles.set('dashboard-todo-heading',{top:-220,bottom:-190});
  await request('/api/application',{id:extra.id,status:'closed'});
  await run('pollDashboard()');
  assert.equal(document.activeElement.id,'dashboard-todo-heading','if focused task disappears, focus remains in the queue');
  // A visible button's box can still clip the 6px focus outline.
  byid(firstId).focus();
  rectangles.set(firstId,{top:2,bottom:40});
  await request('/api/application',{id:first.id,next_action:'Another tab changed the next action'});
  await run('pollDashboard()');
  assert.equal(document.activeElement,byid(firstId));
  nav[0].focus();
  await request('/api/application',{id:extra.id,status:'assessment'});
  await run('pollDashboard()');
  assert.equal(document.activeElement,nav[0],'do not move focus from navigation');
  assert.deepEqual(scrolls.map(({target,options})=>[target.id,options.block,options.inline]),
    [[firstId,'nearest','nearest'],[firstId,'nearest','nearest'],['dashboard-todo-heading','nearest','nearest'],[firstId,'nearest','nearest']],
    'scroll only the clipped targets and outline, preserving already visible and navigation focus');


  // The isolated HTTP regression seeds real legacy precision. Inject the
  // equivalent renderer snapshot here to test the editor's submitted fields.
  const confirmed = (await request('/api/application', {...basics, requisition:'LEGACY-DATE',
    status:'closed', submitted_at:'2026-12-10'})).application;
  await run('refresh()');
  run(`state.applications.find(x=>x.id===${confirmed.id}).date_precision={submitted_at:'estimated'};goTrack({id:${confirmed.id}})`);
  const checkbox = byid('app-confirm-submission-date');
  const editor = byid('editor').querySelector('form');
  const button = editor.querySelector('[type=submit]');
  assert.equal(checkbox.type,'checkbox');
  checkbox.checked=true;
  editor.handlers.submit({preventDefault(){}});
  for(let i=0;i<200&&button.disabled;i++)await new Promise(r=>setTimeout(r,10));
  assert.equal(button.disabled,false);
  assert.equal(run(`state.applications.find(x=>x.id===${confirmed.id}).date_precision.submitted_at`),'date');
  assert.equal(document.querySelector('#app-confirm-submission-date'),undefined);

  // The actual startup render must not consume a draft pasted while /api/state is in flight.
  const draft={company:'虚构海湾信息科技有限公司',title:'软件开发实习生',
    text:'  Interview invitation. Date/Time: 2027-01-07 10:00 HKT.\n',received_at:'2026-12-19 09:00'};
  const rows=[];
  for(const requisition of ['HK1','SZ2']){
    rows.push((await request('/api/application',{company:draft.company,title:draft.title,
      status:'submitted',requisition})).application);
  }
  const before=await (await fetch(host+'/api/state')).json();
  const readDraft=()=>Object.fromEntries(Object.keys(draft).map(k=>[k,byid('notice-'+k).value]));
  const fillDraft=()=>{for(const [k,v] of Object.entries(draft))byid('notice-'+k).value=v;};
  for(const mode of ['early','late','continue','eml','moved']){
    const calls=[];
    let release;
    const gate=new Promise(resolve=>{release=resolve;});
    run=init({storage:makeTabStorage(),fetchRequest:async(p,i)=>{
      calls.push([p,i]);
      if(p==='/api/state')await gate;
      return fetch(host+p,i);
    }});
    nav.find(x=>x.dataset.tab==='tracking').handlers.click();
    assert(Object.values(readDraft()).every(v=>v===''));
    const textField=byid('notice-text'), fileField=byid('notice-eml');
    const fileContent='From: fixture@example.invalid\r\nTo: reviewer@example.invalid\r\n'+
      'Subject: Interview invitation\r\nDate: Sat, 19 Dec 2026 09:00:00 +0800\r\n'+
      'Content-Type: text/plain; charset=UTF-8\r\n\r\n'+
      'Interview invitation. Date/Time: 2027-01-07 10:30 HKT.\r\n';
    const expected={...draft};
    if(mode!=='late')fillDraft();
    if(mode==='continue'){
      textField.value='Interview invitation. Date/Time: 2027-01-07 10:xx';
      textField.selectionStart=textField.value.length-2;
      textField.selectionEnd=textField.value.length;
      textField.focus();
      expected.text='Interview invitation. Date/Time: 2027-01-07 10:30 HKT.';
    }
    if(mode==='eml'){
      expected.text='Interview invitation. Date/Time: 2027-01-07 09:00 HKT.';
      textField.value=expected.text;
      fileField.files=[{name:'synthetic.eml',size:Buffer.byteLength(fileContent),content:fileContent}];
    }
    if(mode==='moved'){textField.focus();byid('notice-received_at').focus();}
    release();
    for(let i=0;i<200&&!run('state.applications.length');i++)await new Promise(r=>setTimeout(r,10));
    assert.equal(run('state.applications.length'),before.applications.length,'startup data rendered');
    if(mode==='late')fillDraft();
    if(mode==='continue'){
      assert.equal(document.activeElement,textField,'the active editor was not detached');
      assert.equal(byid('notice-text'),textField);
      assert.equal(textField.selectionStart,textField.value.length-2);
      assert.equal(textField.selectionEnd,textField.value.length);
      textField.value=textField.value.slice(0,textField.selectionStart)+'30 HKT.'+textField.value.slice(textField.selectionEnd);
    }
    if(mode==='eml'){
      assert.equal(byid('notice-eml').files.length,1,'the selected file survives startup');
      assert.equal(byid('notice-eml'),fileField);
    }
    if(mode==='moved')assert.equal(document.activeElement,byid('notice-received_at'));
    assert.deepEqual(readDraft(),expected,`draft case: ${mode}`);
    assert.equal(calls.filter(([,i])=>i.method==='POST').length,0,'loading never submits');
    const noticeForm=nodes(contentNode).find(f=>f.tagName==='form'&&f.elements.text===byid('notice-text'));
    const submitButton=noticeForm.querySelector('[type=submit]');
    noticeForm.handlers.submit({preventDefault(){}});
    for(let i=0;i<200&&submitButton.disabled;i++)await new Promise(r=>setTimeout(r,10));
    assert.equal(submitButton.disabled,false);
    const posts=calls.filter(([,i])=>i.method==='POST');
    assert.deepEqual(posts.map(([p])=>p),['/api/notice/preview']);
    const sent=JSON.parse(posts[0][1].body);
    for(const [k,v] of Object.entries(expected))assert.equal(sent[k],v.trim());
    if(mode==='eml')assert.equal(Buffer.from(sent.eml_base64,'base64').toString(),fileContent);
    else assert.equal(sent.eml_base64,undefined);
    if(mode==='continue')assert.equal(byid('review-interview_at').value,'2027-01-07 10:30');
    if(mode==='eml'){
      assert.match(contentNode.textContent,/预约：2027-01-07T10:30\+08:00/);
      assert.doesNotMatch(contentNode.textContent,/预约：2027-01-07T09:00/);
    }
    const target=byid('review-target');
    assert.equal(target.value,'','same-name applications need an explicit selection');
    for(const row of rows)assert(nodes(target).some(x=>x.tagName==='option'&&x.value===String(row.id)));
    const after=await (await fetch(host+'/api/state')).json();
    assert.deepEqual(after.applications,before.applications,'neither loading nor preview writes to the ledger');
  }

  // Pass the preview and state responses through independently controlled gates.
  const deferred=()=>{
    let release;
    const promise=new Promise(resolve=>{release=resolve;});
    return {release,promise};
  };
  for(const previewFirst of [true,false]){
    for(const unique of [false,true]){
      const stateGate=deferred(), previewGate=deferred(), previewReady=deferred(), previewRead=deferred();
      const posts=[];
      run=init({storage:makeTabStorage(),fetchRequest:async(p,i)=>{
        if(i.method==='POST')posts.push(p);
        if(p==='/api/state')await stateGate.promise;
        const response=await fetch(host+p,i);
        if(p!=='/api/notice/preview')return response;
        const parsed=await response.json();
        previewReady.release(parsed);
        await previewGate.promise;
        return {ok:response.ok,status:response.status,json:async()=>{previewRead.release();return parsed;}};
      }});
      nav.find(x=>x.dataset.tab==='tracking').handlers.click();
      fillDraft();
      if(unique)byid('notice-requisition').value='HK1';
      const form=nodes(contentNode).find(f=>f.tagName==='form'&&f.elements.text===byid('notice-text'));
      const submitButton=form.querySelector('[type=submit]');
      assert.deepEqual(posts,[]);
      form.handlers.submit({preventDefault(){}});
      const result=await previewReady.promise;
      assert.equal(Boolean(result.match.ambiguous),!unique);
      if(unique)assert.equal(String(result.match.match_id),String(rows[0].id));
      let prematureConfirmation=false;
      if(previewFirst){
        previewGate.release();
        await previewRead.promise;
        await new Promise(resolve=>setImmediate(resolve));
        prematureConfirmation=Boolean(document.querySelector('#review-target'));
      }
      stateGate.release();
      for(let i=0;i<200&&!run('state.applications.length');i++)await new Promise(r=>setTimeout(r,10));
      assert.equal(run('state.applications.length'),before.applications.length);
      if(!previewFirst)previewGate.release();
      for(let i=0;i<200&&submitButton.disabled;i++)await new Promise(r=>setTimeout(r,10));
      assert.equal(submitButton.disabled,false);
      assert.deepEqual(posts,['/api/notice/preview']);
      const target=byid('review-target');
      for(const row of rows)assert(nodes(target).some(x=>x.tagName==='option'&&x.value===String(row.id)),
        `existing ${row.requisition} selectable; preview first=${previewFirst}; unique=${unique}`);
      assert.equal(target.value,unique?String(rows[0].id):'');
      assert.equal(prematureConfirmation,false,'cannot confirm while the ledger is still loading');
      assert.deepEqual((await (await fetch(host+'/api/state')).json()).applications,before.applications);
    }
  }

  // Seed a busy dashboard via real HTTP; do not promote personal reminders over hard dates.
  run=init({storage:makeTabStorage()});
  const busyRequest=(path,data)=>run(`request('${path}',${JSON.stringify(data)})`);
  const busyBasics={company:'Fictional Busy Dashboard',title:'Same Name Intern'};
  for(let i=1;i<=16;i++)await busyRequest('/api/application',{...busyBasics,requisition:'FUTURE-'+i,status:'assessment',deadline:'2099-01-01 08:00'});
  const late=(await busyRequest('/api/application',{...busyBasics,requisition:'LATE',status:'waiting',follow_up_on:'2020-01-01'})).application;
  const today=(await busyRequest('/api/application',{...busyBasics,requisition:'TODAY',status:'submitted',follow_up_on:new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Hong_Kong'}).format(new Date())})).application;
  const future=(await busyRequest('/api/application',{...busyBasics,requisition:'FUTURE-FOLLOW',status:'waiting',follow_up_on:'2099-01-01'})).application;
  const closed=(await busyRequest('/api/application',{...busyBasics,requisition:'CLOSED',status:'closed',follow_up_on:'2020-01-01'})).application;
  await run('refresh()');
  const snapshot=await busyRequest('/api/state');
  assert(snapshot.today.length>=18);
  assert.deepEqual(snapshot.today.slice(-2).map(a=>a.id),[late.id,today.id]);
  const busyOverflow=byid('dashboard-more-todos');
  assert.equal(busyOverflow.open,false);
  assert.match(busyOverflow.querySelector('summary').textContent,/其余 \d+ 条待办/);
  assert(nodes(busyOverflow).includes(byid('dashboard-todo-open-'+today.id)));
  assert.equal(document.querySelector('#dashboard-todo-open-'+future.id),undefined);
  assert.equal(document.querySelector('#dashboard-todo-open-'+closed.id),undefined);
  const overdueButton=byid('dashboard-todo-open-'+late.id);
  const shortcut=byid('dashboard-hidden-followups');
  assert.equal(shortcut.textContent,'查看其余 2 条跟进提醒');
  const listBefore=nodes(contentNode).filter(n=>n.dataset?.dashboardTodo&&n.id.startsWith('dashboard-todo-open-')).map(n=>n.id);
  await shortcut.handlers.click();
  assert.equal(busyOverflow.open,true);
  assert.equal(document.activeElement,overdueButton);
  assert.deepEqual(nodes(contentNode).filter(n=>n.dataset?.dashboardTodo&&n.id.startsWith('dashboard-todo-open-')).map(n=>n.id),listBefore);
  assert.deepEqual(await busyRequest('/api/state'),snapshot,'opening follow-ups does not write anything');
  await busyRequest('/api/application',{id:late.id,follow_up_on:''});
  await run('pollDashboard()');
  assert.equal(document.activeElement.id,'dashboard-todo-heading');
  assert.equal(byid('dashboard-hidden-followups').textContent,'查看其余 1 条跟进提醒');
  await busyRequest('/api/application',{id:today.id,status:'closed'});
  await run('pollDashboard()');
  assert.equal(document.querySelector('#dashboard-hidden-followups'),undefined);

}finally{
  server.kill();
  await exited;
  fs.rmSync(temp,{recursive:true,force:true});
}
