import { mockedDOM } from './mock_dom.mjs';
import { inspectPage } from '../extension/page.mjs';
import { loadProfile, makePlan } from '../extension/matcher.mjs';
// Lightweight JavaScript UI + real Python HTTP integration test; no browser dependency.
import assert from 'node:assert/strict';
import * as fs from 'node:fs';
import vm from 'node:vm';
import {inspectJobPage,makeCaptureLink} from '../extension/capture.mjs';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';

const project = fileURLToPath(new URL('../', import.meta.url));
const temp = fs.mkdtempSync(join(tmpdir(), 'job-workbench-ui-'));
const python = process.env.PYTHON || (process.platform === 'win32' ? 'python' : 'python3');
const server = spawn(python, ['-u', 'server.py', '--data', join(temp, 'test.sqlite3'),
  '--port', '0', '--interval', '0', '--no-browser'], {cwd:project, stdio:['ignore','pipe','pipe']});
let stderr = '';
server.stderr.on('data', chunk => stderr += chunk.toString());
const exited = once(server, 'exit').catch(() => []);
class Element {
  constructor(tag){this.tagName=tag;this.children=[];this.handlers={};this.attrs={};this.dataset={};this.classList={toggle:()=>{}};this.nodeType=1;this.disabled=false;this.value='';this.files=[];}
  append(...children){this.children.push(...children);}
  replaceChildren(...nodes){this.children=nodes;}
  set textContent(v){this.children=[{nodeType:3,textContent:String(v)}];}
  get textContent(){return this.children.map(c=>c.textContent??'').join('');}
  setAttribute(k,v){this.attrs[k]=v;}
  removeAttribute(k){delete this.attrs[k];}
  addEventListener(k,f){this.handlers[k]=f;}
  focus(){document.activeElement=this;}
  reportValidity(){return true;}
  click(){}
  remove(){}
  scrollIntoView(){}
  scrollTo({top}){this.scrollTop=Math.max(0,top);}
  getBoundingClientRect(){return {top:0,bottom:0};}
  get elements(){return Object.fromEntries(nodes(this).filter(c=>c.name).map(c=>[c.name,c]));}
  querySelector(s){return nodes(this).find(x=>matches(x,s));}
  querySelectorAll(s){return nodes(this).filter(el=>s.split(',').some(selector=>
    selector.endsWith('[name]') ? el.tagName===selector.slice(0,-6)&&el.name : matches(el,selector)));}
}
function nodes(e){return [e,...(e.children??[]).flatMap(nodes)];}
function matches(x,s){if(s.startsWith('#'))return x.id===s.slice(1);if(s==='[type=submit]')return x.type==='submit';if(s==='[data-tab]')return !!x.dataset?.tab;return x.tagName===s;}
let host;
const downloads=[];
class BrowserURL extends URL{
  static createObjectURL(file){downloads.push(file);return 'blob:fixture-profile';}
  static revokeObjectURL(){}
}
const root=new Element('body'), nav=['dashboard','discovery','tracking','profile'].map(id=>{const x=new Element('button');x.dataset.tab=id;return x;});
root.append(...nav);
for(const id of ['content','main','errors','status','clock']){const el=new Element('div');el.id=id;root.append(el);}
const document={createElement:tag=>new Element(tag),createTextNode:s=>({nodeType:3,textContent:String(s)}),querySelector:s=>root.querySelector(s),querySelectorAll:s=>nodes(root).filter(x=>matches(x,s)),body:root,hidden:false};
function makeTabStorage(){
  const values=new Map();
  return {getItem:key=>values.get(key)??null,setItem:(key,value)=>values.set(key,String(value)),removeItem:key=>values.delete(key)};
}
const tabStorage=makeTabStorage();
function init({hash='',storage=tabStorage}={}){
const location={origin:host,hash};
const window={sessionStorage:storage,handlers:{},history:{state:null,replaceState(s,t,hash){this.state=s;location.hash=hash;}},
  addEventListener(event,fn){this.handlers[event]=fn;},scrollTo(){},confirm(){return true;}};
const context={document,location,window, URL:BrowserURL,URLSearchParams,Blob,Date,Intl,FileReader:class{readAsDataURL(file){this.result='data:message/rfc822;base64,'+Buffer.from(file.content).toString('base64');this.onload();}},fetch:(p,i)=>fetch(host+p,i),setInterval(){},setTimeout,queueMicrotask,FormData:class{constructor(f){return Object.entries(f.elements).filter(([,e])=>e.type!=='file').map(([k,e])=>[k,e.value]);}}};
vm.createContext(context);
vm.runInContext(fs.readFileSync(join(project,'web','app.js'),'utf8'),context);
return expr=>vm.runInContext(expr,context);
}
let run;
const click=async(label)=>{const b=nodes(root).find(e=>e.tagName==='button'&&(e.attrs['aria-label']||e.textContent)===label);assert(b,'button '+label);await b.handlers.click();};
const byid=id=>{const e=document.querySelector('#'+id);assert(e,'field '+id);return e;};
const text=()=>byid('content').textContent;
const submit=async(field)=>{const e=byid(field);const form=nodes(root).find(x=>x.tagName==='form'&&nodes(x).includes(e));assert(form,'form for '+field);form.handlers.submit({preventDefault(){}});for(let i=0;i<100;i++){if(!run('pendingActions'))return;await new Promise(r=>setTimeout(r,15));}throw Error('form timeout');};
async function main(){
  await run('refresh()');assert(text().includes('今天先做什么'));
  // An unsent draft gets an explanation, not a write form.
  const draftMail=Buffer.from([
    'From: candidate@example.invalid','Subject: Application update','X-Unsent: 1',
    'Date: Sat, 19 Dec 2026 10:08:00 +0000','',
    'Company: Fictional Harbour Receipt Lab','Role: Software Engineering Intern','Job ID: HK-B18',
    'Your application for Software Engineering Intern was submitted. Thank you for applying.'
  ].join('\r\n')).toString('base64');
  const draftPreview=await run(`request('/api/notice/preview',{eml_base64:${JSON.stringify(draftMail)}})`);
  const blocked=run(`renderPreview(${JSON.stringify(draftPreview)})`);
  assert.match(blocked.querySelector('h3').textContent,/未发送邮件，不能导入/);
  assert.equal(blocked.querySelector('h3').tabIndex,-1);
  assert.match(blocked.textContent,/台账未写入/);
  assert.equal(blocked.querySelector('form'),undefined);
  // The target stays unselected on an ambiguous notice, even when both rows have the same company, title and requisition.
  const optionsPreview=run(`(() => {
    const previous=state.applications;
    state.applications=[
      {id:71,company:'Fictional Branches',title:'Intern',requisition:'SHARED',location:'Hong Kong',status:'interview'},
      {id:72,company:'Fictional Branches',title:'Intern',requisition:'SHARED',location:'Shenzhen',status:'assessment'},
      {id:73,company:'Fictional Branches',title:'Other',location:'Remote',status:'waiting'}
    ];
    try { return renderPreview({token:'fake',notice:{confidence:'medium'},match:{ambiguous:true,matches:[71,72]}}); }
    finally { state.applications=previous; }
  })()`);
  const ambiguousTarget=optionsPreview.querySelector('#review-target');
  assert.equal(ambiguousTarget.value,'');
  const targetOptions=Object.fromEntries(nodes(ambiguousTarget).filter(x=>x.tagName==='option').map(x=>[x.value,x.textContent]));
  assert.match(targetOptions[71], /^#71 · Hong Kong · 面试.*SHARED/);
  assert.match(targetOptions[72], /^#72 · Shenzhen · (测评|笔试).*SHARED/);
  assert.notEqual(targetOptions[71],targetOptions[72]);
  assert.match(targetOptions[73],/Remote/);
  const selectedSummary=optionsPreview.querySelector('#review-selected-target');
  assert.equal(ambiguousTarget.attrs['aria-describedby'],selectedSummary.id);
  assert.equal(selectedSummary.textContent,'');
  ambiguousTarget.value='71';ambiguousTarget.handlers.change();
  assert.match(selectedSummary.textContent,/^已选投递：#71 · Hong Kong · 面试.*Fictional Branches.*Intern.*SHARED/);
  ambiguousTarget.value='72';ambiguousTarget.handlers.input();
  assert.match(selectedSummary.textContent,/^已选投递：#72 · Shenzhen · (测评|笔试)/);
  assert.doesNotMatch(selectedSummary.textContent,/#71|Hong Kong/);
  ambiguousTarget.value='__new';ambiguousTarget.handlers.change();
  assert.equal(selectedSummary.textContent,'');
  ambiguousTarget.value='';ambiguousTarget.handlers.change();
  assert.equal(selectedSummary.textContent,'');
  // Hong Kong midnight and inclusive seven/thirty-day boundaries; explicit dates only.
  const syntheticActivity=[
    {status:'closed',submitted_at:'2026-12-09T16:00:00Z'},
    {status:'waiting',submitted_at:'2026-12-09T15:59:00Z'},
    {status:'interview',submitted_at:'2026-12-04'},
    {status:'closed',submitted_at:'2026-12-03'},
    {status:'offer',submitted_at:'2026-11-11'},
    {status:'closed',submitted_at:'2026-11-10'},
    {status:'waiting',submitted_at:'2026-12-11'},
    {status:'waiting',submitted_at:'2026-02-30'},
    {status:'waiting',submitted_at:'2026-12-10',date_precision:{submitted_at:'estimated'}},
    {status:'submitted',updated_at:'2026-12-10'},
    {status:'saved',created_at:'2026-12-10'}
  ];
  const activity=run(`submissionActivity(${JSON.stringify(syntheticActivity)},new Date('2026-12-09T16:05:00Z'))`);
  assert.deepEqual(JSON.parse(JSON.stringify(activity)),{today:'2026-12-10',week:'2026-12-04',month:'2026-11-11',todayCount:1,weekCount:3,monthCount:5,unknown:3,future:1});
  const beforeActivity=await run("request('/api/state')");
  run(`state.applications=${JSON.stringify(syntheticActivity)};render()`);
  assert(byid('dashboard-submission-activity').textContent.includes('近期投递记录（香港日期）'));
  assert(byid('dashboard-submission-activity').textContent.includes('近 7 天'));
  // The page may remain open across Hong Kong midnight even when the
  // server state has not changed. Only the activity card should refresh.
  const existingCard=byid('dashboard-submission-activity');
  updateClockBeforeAfter();
  function updateClockBeforeAfter(){
    run("updateClock(new Date('2026-12-09T15:59:00Z'))");
    assert(existingCard.textContent.includes('今天 2026-12-09'));
    run("updateClock(new Date('2026-12-09T16:00:00Z'))");
    assert(existingCard.textContent.includes('今天 2026-12-10'));
    assert.equal(byid('dashboard-submission-activity'),existingCard);
    assert(nodes(existingCard).some(e=>e.className==='stat'&&e.textContent==='1今天 2026-12-10'));
  }

  assert.deepEqual((await run("request('/api/state')")).applications,beforeActivity.applications);
  await run('refresh()');

  run(`state.notifications=Array.from({length:250},(_,i)=>({id:300-i,title:'Fictional Recent '+i,read:1}));state.older_unread_notifications=Array.from({length:13},(_,i)=>({id:50-i,title:'Fictional Older '+i,read:0}));state.unread_notification_count=13;render()`);
  const reminderCard=nodes(root).find(e=>e.tagName==='section'&&e.textContent.includes('岗位提醒'));
  assert(reminderCard);
  assert(nodes(root).some(e=>e.className==='stat'&&e.textContent==='13未读开招提醒'));
  assert(reminderCard.textContent.includes('Fictional Older 0'));
  const remainingAlerts=nodes(reminderCard).find(e=>e.tagName==='details'&&e.textContent.includes('条提醒'));
  assert(remainingAlerts?.textContent.includes('Fictional Older 12'));
  remainingAlerts.open=true;
  run("state.notifications=state.notifications.slice(1);render()");
  let currentAlerts=nodes(root).find(e=>e.tagName==='details'&&e.textContent.includes('条提醒'));
  assert.equal(currentAlerts.open,true,'alert overflow must stay expanded after dashboard updates');
  currentAlerts.open=false;
  run('render()');
  currentAlerts=nodes(root).find(e=>e.tagName==='details'&&e.textContent.includes('条提醒'));
  assert.equal(Boolean(currentAlerts.open),false,'manual collapse must be preserved');
  assert(nodes(reminderCard).some(n=>n.tagName==='button'&&n.textContent==='全部标为已读'));
  await run('refresh()');

  // The full server queue drives the count; the first eight stay visible,
  // with every remaining actionable record available without leaving home.
  run(`state.today=Array.from({length:9},(_,i)=>({id:i+1,company:'Fictional Queue',title:'Intern '+(i+1),status:'assessment',next_action:'Queue task '+(i+1)}));render()`);
  const queueCard=nodes(root).find(e=>e.tagName==='section'&&e.textContent.includes('优先处理'));
  assert(queueCard);
  const more=nodes(queueCard).find(e=>e.tagName==='details'&&e.textContent.includes('其余 1 条待办'));
  assert(more && more.textContent.includes('Queue task 9'));
  assert(!more.textContent.includes('Queue task 8'));
  more.open=true;
  run("state.today.push({id:10,company:'Fictional Queue',title:'Intern 10',status:'assessment',next_action:'Queue task 10'});render()");
  const refreshedMore=nodes(root).find(e=>e.tagName==='details'&&e.textContent.includes('其余 2 条待办'));
  assert.equal(refreshedMore.open,true,'an opened task queue must remain open after refresh');
  assert(refreshedMore.textContent.includes('Queue task 10'));
  run("state.today=state.today.slice(0,9);render()");
  assert(nodes(root).some(e=>e.className==='stat'&&e.textContent==='9当前待办'));
  run("state.today[0].assessment_tasks=[{id:'Date only',deadline:'2026-12-10',precision:'date',completed:false},{id:'No date',completed:false},{id:'Completed',deadline:'2026-12-11',completed:true}];render()");
  const missingTimes=byid('dashboard-assessments-1').textContent;
  assert(missingTimes.includes('Date only：2026-12-10（未注明时刻）'));
  assert(missingTimes.includes('No date：截止日期待确认'));
  assert(!missingTimes.includes('Completed'));
  assert(missingTimes.includes('2 项已识别待完成测评'));
  run(`state.today=[
    {id:1,company:'Fictional Rebooking',title:'No appointment',status:'interview',reason:'面试安排待确认'},
    {id:2,company:'Fictional Rebooking',title:'Rebook',status:'interview',reason:'面试安排待确认',next_action:'向招聘方确认是否重新安排面试'}
  ];render()`);
  assert(text().includes('确认面试安排'));
  assert(text().includes('向招聘方确认是否重新安排面试'));
  assert(!text().includes('准备面试'));
  await run('refresh()');

  await click('载入演示记录');assert(text().includes('预留 60 分钟完成网测'));
  run("setTab('discovery')");assert(text().includes('目标公司'));
  // A keyword in a skill list, project name or contact field isn't evidence of work.
  const compare=(jd,profile,extra='')=>run('compareRequirements('+[jd,profile,extra].map(v=>JSON.stringify(v)).join(',')+')');
  const sample={email:'java@example.org',resume_details:{
    projects:[{name:'Blue Inbox',responsibilities:'使用 Python 编写解析器。未使用过 Docker。'},
      {name:'Java',description:'Built a retrieval-augmented generation service.'}],
    internships:[{company:'Example Lab',description:'实现了 SQL 查询。'}],skills:'Docker, JavaScript',
  }};
  const report=compare('Required: Ｐｙｔｈｏｎ, Java, Docker, SQL.\nPreferred: RAG, Kubernetes.\n加分项：Python',sample);
  assert.deepEqual(Array.from(report.items,i=>[i.skill,i.level,i.status]),[
    ['Java',0,'missing'],['Docker',0,'mention'],['Python',0,'evidence'],['SQL',0,'evidence'],
    ['Kubernetes',2,'missing'],['RAG',2,'evidence']]);
  assert.match(report.items[2].source,/Blue Inbox/);
  assert.match(report.items[2].quote,/编写解析器/);
  assert.match(report.items[3].source,/Example Lab/);
  assert(!JSON.stringify(report).includes('example.org'));
  assert.equal(compare('Java、SQL、RAG',{project_summary:'Built a JavaScript MySQL storage engine.'}).items.every(i=>i.status==='missing'),true);
  assert.equal(compare('Python',{project_summary:'I have not used Python.'}).items[0].status,'missing');
  assert.equal(compare('Python',{project_summary:'Python'}).items[0].status,'mention');
  assert.equal(compare('Python',{project_summary:'用 Python 实现了爬虫。'}).items[0].status,'evidence');
  assert.equal(compare('Must know Kotlin',{},'Kotlin, Scala').items.length,1);
  assert.equal(compare('Must know Kotlin',{},'Kotlin').items[0].skill,'Kotlin');
  assert.equal(compare('Python or Java required',sample).items.length,1);
  assert.equal(compare('Python or Java required',sample).items[0].status,'evidence');
  assert.deepEqual(Array.from(compare('Python or Java and SQL',sample).items,i=>i.skill),['Python 或 Java','SQL']);
  assert.deepEqual(Array.from(compare('必须掌握 SQL，熟悉 Docker 优先',sample).items,i=>[i.skill,i.level]),[['SQL',0],['Docker',2]]);
  assert.deepEqual(Array.from(compare('SQL required, Docker preferred, Java not required',sample).items,i=>i.skill),['SQL','Docker']);
  assert.equal(compare('C++',{},'C++').items[0].skill,'C++');
  assert.equal(compare('Figma (UI)',{},'Figma (UI)').items[0].skill,'Figma (UI)');
  assert.equal(compare('SQL\n会写报告',sample).unrecognized[0],'会写报告');
  assert.equal(compare('不要求 Docker 经验',sample).items.length,0);
  assert.equal(compare('要求：\nPython\n加分项：\nSQL',sample).items[1].level,2);
  assert.equal(compare('仅限在校生',sample).items.length,0);
  assert.equal(compare('',sample).items.length,0);
  assert.equal(compare('Python',{}).hasResume,false);
  assert.deepEqual(Array.from(compare('必备：Python 或 Java，SQL 加分项：Docker',sample).items,i=>i.level),[0,0,2]);
  assert.equal(compare('Python',{project_summary:'没有 Python 开发经验'}).items[0].status,'missing');
  const panel=run('jobGapPanel({id:99,description:"必须掌握 Python、SQL、Docker。加分项：RAG"})');
  const original=run('state.profile');
  run('state.profile='+JSON.stringify(sample));
  panel.open=true;
  panel.handlers.toggle();
  assert.match(panel.textContent,/优先补 · Docker/);
  assert.match(panel.textContent,/证据线索 · 项目 · Blue Inbox/);
  const jdInput=panel.querySelector('textarea');
  jdInput.value='Required: Kotlin';
  jdInput.handlers.input();
  assert(!panel.textContent.includes('Blue Inbox'));
  panel.querySelector('input').value='Kotlin';
  await panel.querySelector('button').handlers.click();
  assert.match(panel.textContent,/优先补 · Kotlin/);
  assert.equal(run('JSON.stringify(state.profile)'),JSON.stringify(sample));
  run('state.profile='+JSON.stringify(original));
  assert(byid('source-provider').children.some(x=>x.value==='smartrecruiters'));
  const skippedOnly=run("checkMessage({results:[{id:1,skipped:true,reason:'旧请求'}]})");
  assert.match(skippedOnly,/1 个来源已跳过/);
  assert.match(skippedOnly,/本次未完成任何来源检查/);
  assert.doesNotMatch(skippedOnly,/来源失败|未发现新开|没有新开|来源列表/);
  const mixed=run("checkMessage({results:[{id:1,skipped:true,reason:'旧请求'},{id:2,new:1,baseline:true},{id:3,error:'offline'}]})");
  assert.match(mixed,/发现 1 个新开/);
  assert.match(mixed,/1 个来源已建立基线/);
  assert.match(mixed,/1 个来源已跳过/);
  assert.match(mixed,/1 个来源失败/);
  assert.doesNotMatch(mixed,/2 个来源失败/);

  await click('检查全部招聘源');assert(byid('status').textContent.includes('个来源已建立基线'),byid('status').textContent);
  await click('检查全部招聘源');assert(byid('status').textContent.includes('发现 1 个新开'),byid('status').textContent);
  run("jobRoute='hk'; render()");assert(text().includes('存到投递台账'));
  await click('存到投递台账');
  run(`location.hash='#discovery?capture='+encodeURIComponent(JSON.stringify({
    company:'捕获测试公司', title:'公开职位示例', requisition:'CAPTURE-123', location:'香港', career_type:'intern',
    url:'https://example.com/jobs?gh_jid=123&session=private#fragment', deadline:'2026-12-01',
    eligibility:'硕士在读', start:'每周三天', ignoredField:'ignored'
  })); window.handlers.hashchange()`);
  assert.equal(run('location.hash'),'#discovery');
  assert.equal(byid('manual-job').open,true);
  assert.equal(byid('job-company').value,'捕获测试公司');
  assert.equal(byid('job-url').value,'https://example.com/jobs?gh_jid=123');
  assert(!(await run("request('/api/state')")).jobs.some(j=>j.requisition==='CAPTURE-123'),'capture must not persist without submit');
  await submit('job-company');
  assert((await run("request('/api/state')")).jobs.some(j=>j.requisition==='CAPTURE-123'),'accepted capture must persist');
  assert.equal(byid('manual-job').open,false);
  run("location.hash='#discovery?capture=%7Bbroken'; window.handlers.hashchange()");
  assert.equal(run('location.hash'),'#discovery');
  assert.equal(byid('manual-job').open,false);
  assert(byid('errors').textContent.includes('草稿无法读取'));
  run("setTab('tracking')");assert(text().includes('全部投递'));
  byid('app-company').value='测试公司';byid('app-title').value='自动化实习';byid('app-requisition').value='JR-2234';byid('app-status').value='submitted';byid('app-resume_label').value='英文简历 v4';
  await submit('app-company');assert(byid('status').textContent.includes('投递记录已保存'),byid('errors').textContent);
  byid('notice-company').value='测试公司';byid('notice-title').value='自动化实习';byid('notice-requisition').value='JR-2234';
  byid('notice-text').value='You have been invited to attend an interview on 2026-12-15 at 14:00 (HKT).';byid('notice-received_at').value='2026-11-20 10:00';
  await submit('notice-text');assert(text().includes('确认本次导入'),byid('errors').textContent);
  assert.equal(byid('review-status').value,'interview');
  assert(byid('review-target').value&&!byid('review-target').value.startsWith('__'));
  const current=run('state.applications.find(a => a.requisition === "JR-2234")');
  assert.equal(current.status,'submitted');
  await submit('review-status');assert(byid('status').textContent.includes('通知已存入台账'),byid('errors').textContent);
  assert.equal(run('state.applications.find(a => a.requisition === "JR-2234").status'),'interview');
  const rowBeforeBoard=await run("request('/api/state')");
  assert.equal(rowBeforeBoard.applications.find(a=>a.id===current.id).resume_label,'英文简历 v4');
  const icsLink=nodes(root).find(n=>n.tagName==='a'&&n.href?.endsWith('/api/calendar?id='+current.id));
  assert(icsLink,'calendar link for interview');
  const ics=await fetch(icsLink.href);
  assert(ics.ok);
  assert.match(ics.headers.get('content-type'),/^text\/calendar/);
  assert.match(await ics.text(),/BEGIN:VEVENT/);
  const bulk=nodes(root).find(n=>n.tagName==='a'&&n.href?.endsWith('/api/calendar/all'));
  assert(bulk,'bulk calendar download available with scheduled records');
  const bulkResponse=await fetch(bulk.href);
  assert(bulkResponse.ok);
  assert.match(bulkResponse.headers.get('content-type'),/^text\/calendar/);
  const bulkText=await bulkResponse.text();
  assert.equal((bulkText.match(/BEGIN:VCALENDAR/g)||[]).length,1);
  assert(bulkText.includes('BEGIN:VEVENT'));

  const searchApps=value=>{
    const input=byid('app-filter-search');
    input.value=value;input.handlers.input({target:input});
    return byid('application-results').textContent;
  };
  assert(searchApps('ＪＲ-２２３４   测试公司 自动化').includes('匹配 1 条记录'),'tracking search supports full-width input and reversed cross-field terms');
  assert(searchApps('自动化 不存在').includes('匹配 0 条记录'),'all terms must match the same application');
  const statusInput=byid('app-filter-status');
  statusInput.value='submitted';statusInput.handlers.change({target:statusInput});
  assert(searchApps('自动化 JR-2234').includes('匹配 0 条记录'),'status filter still applies');
  statusInput.value='interview';statusInput.handlers.change({target:statusInput});
  assert(searchApps('JR-2234 测试公司').includes('匹配 1 条记录'));
  const filteredCSV=nodes(root).find(n=>n.tagName==='a'&&n.textContent==='导出筛选结果 CSV（1 条）');
  assert(filteredCSV,'filtered export available when search and status match');
  const scopedCalendar=()=>nodes(byid('application-results')).find(n=>n.tagName==='a'&&n.textContent==='导出筛选日程 (.ics，1 条投递)');
  assert(scopedCalendar(),'separate filtered calendar link');
  assert(scopedCalendar().href.includes('/api/calendar/filtered?'));
  const scopedIcs=await fetch(scopedCalendar().href);
  assert(scopedIcs.ok);
  assert(scopedIcs.headers.get('content-disposition').includes('job-dates-filtered.ics'));
  const scopedText=await scopedIcs.text();
  assert.equal((scopedText.match(/BEGIN:VEVENT/g)||[]).length,1);
  assert(scopedText.includes('JR-2234'));
  assert(nodes(root).some(n=>n.tagName==='a'&&n.href?.endsWith('/api/calendar/all')));
  assert(searchApps('no matching fixture').includes('匹配 0 条记录'));
  assert(!scopedCalendar());
  assert(searchApps('JR-2234 测试公司').includes('匹配 1 条记录'));

  const filteredResponse=await fetch(filteredCSV.href);
  assert(filteredResponse.ok);
  const filteredText=await filteredResponse.text();
  assert(filteredText.includes('JR-2234'));
  assert.equal(filteredText.trim().split(/\r?\n/).length,2);

  await click('看板');
  assert(byid('application-results').textContent.includes('匹配 1 条记录'));
  assert(searchApps('JR-2234 missing').includes('匹配 0 条记录'),'board uses the same search');
  assert(!nodes(root).some(n=>n.tagName==='a'&&n.textContent.startsWith('导出筛选结果 CSV')),'no filtered export link for no matches');
  const typeInput=byid('app-filter-career_type');
  typeInput.value='graduate';typeInput.handlers.change({target:typeInput});
  const sortInput=byid('app-filter-sort');
  sortInput.value='submitted-asc';sortInput.handlers.change({target:sortInput});
  const editorTitle=byid('app-title');
  editorTitle.value='Unsaved fixture draft';
  const beforeReset=await run("request('/api/state')");
  await click('清除筛选');
  assert.equal(byid('app-filter-search').value,'');
  assert.equal(statusInput.value,'');
  assert.equal(typeInput.value,'');
  assert.equal(sortInput.value,'submitted-asc');
  assert.equal(editorTitle.value,'Unsaved fixture draft');
  assert.equal(document.activeElement,byid('app-filter-search'));
  assert.deepEqual((await run("request('/api/state')")).applications,beforeReset.applications);
  assert(!nodes(root).some(n=>n.tagName==='a'&&n.textContent.startsWith('导出筛选')));
  assert(searchApps('    ').includes('自动化实习'),'whitespace clears query');

  const board=nodes(root).find(n=>n.attrs?.['aria-label']==='按状态组织的投递看板');
  assert(board?.textContent?.includes('自动化实习'));
  assert(board?.textContent?.includes('英文简历 v4'));
  const select=byid('board-'+current.id+'-status');
  const update=nodes(board).find(n=>n.className==='board-item'&&nodes(n).includes(select));
  const button=nodes(update).find(n=>n.tagName==='button'&&n.textContent==='保存状态');
  assert(button.disabled,'quick save initially disabled');
  select.value='waiting';select.handlers.change();
  assert(!button.disabled,'quick save enabled after selecting different status');
  assert.equal((await run("request('/api/state')")).applications.find(a=>a.id===current.id).status,'interview');
  const priorInterviewCount=Number(byid('app-facet-interview').textContent.split(' ').at(-1));
  const priorWaitingCount=Number(byid('app-facet-waiting').textContent.split(' ').at(-1));
  run("globalThis.beforeBoardFetch=fetch;globalThis.fetch=(p,i)=>p==='/api/application'&&i.method==='POST'?Promise.resolve({ok:false,status:503,json:async()=>({error:'Synthetic write unavailable'})}):beforeBoardFetch(p,i)");
  await button.handlers.click();
  run("globalThis.fetch=beforeBoardFetch");
  assert.match(byid('errors').textContent,/Synthetic write unavailable/);
  assert(!byid('status').textContent,'a rejected write must not be reported as saved');
  assert.equal((await run("request('/api/state')")).applications.find(a=>a.id===current.id).status,'interview');
  // The write succeeds against real SQLite; only the subsequent read is unavailable.
  run("globalThis.beforeBoardFetch=fetch; globalThis.fetch=(p,i)=>p==='/api/state'?Promise.resolve({ok:false,status:503,json:async()=>({error:'Synthetic state unavailable'})}):beforeBoardFetch(p,i)");
  await button.handlers.click();
  run("globalThis.fetch=beforeBoardFetch");
  assert.equal((await run("request('/api/state')")).applications.find(a=>a.id===current.id).status,'waiting');
  assert.match(byid('status').textContent,/更新为待反馈.*其他记录暂未刷新/);
  assert(!byid('errors').textContent,'an already committed change must not be announced as a failed save');
  assert.equal(byid('board-'+current.id+'-status').value,'waiting');
  assert.equal(byid('app-status').value,'waiting');
  assert.equal(Number(byid('app-facet-interview').textContent.split(' ').at(-1)),priorInterviewCount-1);
  assert.equal(Number(byid('app-facet-waiting').textContent.split(' ').at(-1)),priorWaitingCount+1);
  assert.equal(byid('app-title').value,'Unsaved fixture draft');
  assert.equal(document.activeElement,byid('board-'+current.id+'-status'));
  assert(!nodes(root).find(n=>n.tagName==='a'&&n.href?.endsWith('/api/calendar?id='+current.id)),'waiting has no active calendar item');
  await click('列表');
  const history=await run("request('/api/history?id='+currentEdit)");
  assert(Array.isArray(history)&&history[0].status==='interview');
  const recent=await run("request('/api/history/recent')");
  assert(recent.events.some(e=>e.application_id===current.id&&e.status==='interview'));
  assert(recent.events.every(e=>!('notes' in e)&&!('source_url' in e)&&!('fingerprint' in e)));
  const recentBox=nodes(root).find(e=>e.tagName==='details'&&e.children[0]?.textContent==='近期确认通知（全部岗位）');
  assert(recentBox);
  const beforeRecent=await run("request('/api/state')");
  byid('app-title').value='Keep draft while reading';
  recentBox.open=true;await recentBox.handlers.toggle();
  assert(recentBox.textContent.includes('面试'));
  assert(recentBox.textContent.includes(current.company));
  const refreshRecent=nodes(recentBox).find(n=>n.tagName==='button'&&n.textContent==='刷新近期通知');
  refreshRecent.focus();
  await refreshRecent.handlers.click();
  assert(nodes(recentBox).includes(refreshRecent),'refresh button remains mounted after successful read');
  assert.equal(document.activeElement,refreshRecent);
  assert(recentBox.textContent.includes('已刷新'));
  const recentRows=nodes(recentBox).find(n=>n.tagName==='ul'||n.tagName==='ol');
  assert(recentRows?.textContent.includes(current.company));
  run("globalThis.recentOriginalFetch=fetch; globalThis.fetch=(p,i)=>p==='/api/history/recent'?Promise.resolve({ok:false,status:503,json:async()=>({error:'Synthetic 503'})}):recentOriginalFetch(p,i)");
  await refreshRecent.handlers.click();
  assert(nodes(recentBox).includes(refreshRecent),'retry uses the same mounted button');
  assert.equal(document.activeElement,refreshRecent);
  assert(recentBox.textContent.includes('Synthetic 503'));
  assert.match(recentBox.textContent,/仍显示上次读取的结果/);
  assert(nodes(recentBox).includes(recentRows),'a transient refresh failure keeps the last successful notice list');
  assert.equal(refreshRecent.textContent,'重试读取');
  run("globalThis.fetch=recentOriginalFetch");
  await refreshRecent.handlers.click();
  assert.equal(refreshRecent.textContent,'刷新近期通知');
  assert(recentBox.textContent.includes('已刷新'));
  assert.equal(document.activeElement,refreshRecent);

  assert.equal(byid('app-title').value,'Keep draft while reading');
  assert.deepEqual(await run("request('/api/state')"),beforeRecent);

  // On first failure there is no cached result. A successful empty response,
  // unlike first failure, is a result worth preserving if a later read fails.
  const emptyRecent=run('recentNoticeHistory()');
  const emptyRecentButton=nodes(emptyRecent).find(n=>n.tagName==='button');
  run("globalThis.fetch=(p,i)=>p==='/api/history/recent'?Promise.reject(new Error('Synthetic offline')):recentOriginalFetch(p,i)");
  await emptyRecentButton.handlers.click();
  assert.match(emptyRecent.textContent,/读取失败/);
  assert.doesNotMatch(emptyRecent.textContent,/上次读取|尚无已确认/);
  run("globalThis.fetch=(p,i)=>p==='/api/history/recent'?Promise.resolve({ok:true,json:async()=>({events:[],has_more:false})}):recentOriginalFetch(p,i)");
  await emptyRecentButton.handlers.click();
  assert.match(emptyRecent.textContent,/尚无已确认/);
  run("globalThis.fetch=(p,i)=>p==='/api/history/recent'?Promise.resolve({ok:true,json:async()=>({})}):recentOriginalFetch(p,i)");
  await emptyRecentButton.handlers.click();
  assert.match(emptyRecent.textContent,/没有返回有效的近期通知.*仍显示上次读取/);
  assert.match(emptyRecent.textContent,/尚无已确认/);
  run("globalThis.fetch=recentOriginalFetch");

  run("setTab('profile')");
  assert.equal(byid('profile-coverage-education').textContent,'0/0');
  const basic=byid('resume-section-basic');
  const originalFilled=Number(byid('profile-coverage-basic').textContent.split('/')[0]);
  const hadName=Boolean(byid('profile-full_name').value.trim());
  byid('profile-full_name').value='   ';basic.handlers.input();
  assert.equal(byid('profile-coverage-basic').textContent,(originalFilled-Number(hadName))+'/9');
  byid('profile-full_name').value='许示例';basic.handlers.input();
  assert.equal(byid('profile-coverage-basic').textContent,(originalFilled-Number(hadName)+1)+'/9');
  byid('profile-email').value='fixture@example.invalid';byid('profile-resume_en').value='EnglishResume-v3';
  const demoLink=nodes(root).find(item=>item.tagName==='a'&&item.textContent==='查看分组卡片');
  assert.equal(demoLink.href,host+'/demo-form.html?preview=1');
  const previewModule=await fetch(host+'/review-cards.mjs');
  assert.equal(previewModule.status,200);
  assert.match(previewModule.headers.get('content-type'),/^text\/javascript/);
  byid('profile-answers').value='为什么申请？ = 希望实践测试开发。';
  const gender=byid('profile-gender');
  assert.equal(gender.tagName,'select');
  assert.deepEqual(gender.children.map(option=>option.value),['','男','女']);
  assert.equal(gender.value,'');
  gender.value='女';
  const city=byid('profile-city');
  assert(byid(city.attrs.list).children.some(option=>option.value==='香港'));
  city.value='演示城市';
  run("setProfileInputValue(qs('#profile-political_status'),'演示资料')");
  byid('profile-id_card').value='本地证件号演示标记';
  byid('profile-target_position').value='测试开发';
  await click('添加教育经历');
  byid('profile-education-0-school').value='示例本科院校';
  await click('添加教育经历');
  byid('profile-education-1-school').value='示例研究生院校';
  byid('profile-education-1-start').value='2025-09';
  byid('profile-education-1-gpa').value='3.75';
  byid('profile-education-1-diploma_number').value='本地学历证书演示标记';
  await click('添加教育经历');
  byid('profile-education-2-counselor_contact').value='仅本地联系方式';
  await click('添加实习经历');
  byid('profile-internships-0-company').value='示例实习单位';
  await click('添加工作经历');
  byid('profile-work_experience-0-company').value='示例工作单位';
  byid('profile-work_experience-0-reference_name').value='本地证明人演示标记';
  await click('添加校园经历');
  byid('profile-campus_experience-0-organization').value='示例校园组织';
  await click('添加获奖记录');
  byid('profile-awards-0-name').value='示例奖项';
  await click('添加外语记录');
  byid('profile-languages-0-language').value='英语';
  await click('添加家庭成员');
  byid('profile-family_relations-0-name').value='示例家人';
  await click('添加专利');
  byid('profile-patents-0-title').value='示例专利';
  await click('添加论文');
  byid('profile-publications-0-title').value='示例论文';
  await submit('profile-full_name');assert(byid('status').textContent.includes('资料已保存到本地'),byid('errors').textContent);
  assert.equal(run('state.profile.email'),'fixture@example.invalid');
  assert.equal(run('state.profile.resume_en'),'EnglishResume-v3');
  assert.equal(byid('profile-education-0-school').value,'示例本科院校');
  assert.equal(byid('profile-education-1-start').value,'2025-09');
  assert.equal(byid('profile-education-1-gpa').value,'3.75');
  assert.equal(byid('profile-id_card').value,'本地证件号演示标记');
  assert.equal(byid('profile-internships-0-company').value,'示例实习单位');
  assert.equal(byid('profile-gender').value,'女');
  assert.equal(byid('profile-city').value,'演示城市');
  assert.equal(byid('profile-political_status').value,'演示资料');
  assert(byid('profile-political_status').children.some(option=>option.value==='演示资料'));
  const companies=byid(byid('profile-work_experience-0-company').attrs.list).children.map(option=>option.value);
  assert.deepEqual(companies,['示例工作单位']);
  assert.equal(byid('profile-id_card').attrs.list,undefined);
  assert.equal(byid('profile-work_experience-0-reference_name').attrs.list,undefined);
  assert.equal(byid('profile-family_relations-0-name').value,'示例家人');
  assert.equal(byid('profile-patents-0-title').value,'示例专利');
  assert.equal(byid('profile-publications-0-title').value,'示例论文');
  await click('移除此条教育经历');
  await submit('profile-full_name');
  assert.equal(byid('profile-education-0-school').value,'示例研究生院校');
  assert.equal(run('state.profile.resume_details.education.length'),2);
  await click('导出填表资料 JSON');
  const exportedProfile=JSON.parse(await downloads.at(-1).text()).profile;
  assert.equal(exportedProfile.email,'fixture@example.invalid');
  assert.deepEqual(exportedProfile.resume_details,{
    gender:'女',political_status:'演示资料',
    education:[{school:'示例研究生院校',start:'2025-09'},{}],internships:[{company:'示例实习单位'}],
    work_experience:[{company:'示例工作单位'}],campus_experience:[{organization:'示例校园组织'}],
    awards:[{name:'示例奖项'}],languages:[{language:'英语'}],
  });
  assert(!('resume_en' in exportedProfile));
  byid('profile-email').value='draft@example.invalid';
  nodes(root).find(e=>e.className==='profile-form').handlers.input();
  run('window.confirm=()=>false');
  run("setTab('tracking')");
  assert.equal(run('tab'),'profile');
  assert.equal(byid('profile-email').value,'draft@example.invalid');
  await click('保存并导出填表资料 JSON');
  assert.equal(JSON.parse(await downloads.at(-1).text()).profile.email,'draft@example.invalid');
  assert.equal((await run("request('/api/state')")).profile.email,'draft@example.invalid');
  const downloadCount=downloads.length;
  await run("request('/api/profile',{...state.profile,resume_fields_version:1,profile_revision:state.profile_revision,email:'other-tab@example.invalid'})");
  await click('导出填表资料 JSON');
  assert.equal(downloads.length,downloadCount);
  assert.equal(byid('profile-email').value,'other-tab@example.invalid');
  assert(byid('status').textContent.includes('核对'));
  await click('导出填表资料 JSON');
  assert.equal(JSON.parse(await downloads.at(-1).text()).profile.email,'other-tab@example.invalid');
  run("const profileFetch=fetch;let finishRead;fetch=async (...args)=>{const response=await profileFetch(...args);await new Promise(resolve=>finishRead=resolve);return response;}");
  const pendingExport=click('导出填表资料 JSON');
  for(let i=0;i<100&&!run('finishRead');i++)await new Promise(r=>setTimeout(r,10));
  byid('profile-email').value='during-read@example.invalid';
  run('fetch=profileFetch;finishRead()');
  await pendingExport;
  assert.equal(downloads.length,downloadCount+1);
  assert.equal(byid('profile-email').value,'during-read@example.invalid');
  assert.equal((await run("request('/api/state')")).profile.email,'other-tab@example.invalid');
  run('window.confirm=()=>true');
  // The profile editor keeps one draft across sections. Import has separate review and save actions.
  await click('教育经历');
  assert.equal(run('profileSectionKey'),'education');
  await click('基本信息');
  assert.equal(run('profileSectionKey'),'basic');
  assert(nodes(byid('resume-scroll')).includes(byid('resume-section-education')));
  assert(!byid('resume-section-education').hidden);
  const resumeText='姓名：另一演示姓名\n常用名：演示昵称\n教育经历\n学校：示例研究生院校\n学校：新演示学校 | 专业：电气';
  byid('resume-import-file').files=[{name:'demo.txt',size:Buffer.byteLength(resumeText),content:resumeText}];
  await submit('resume-import-file');
  assert(text().includes('已有相同记录'),byid('errors').textContent);
  assert.equal(byid('profile-preferred_name').value,'');
  assert.equal((await run("request('/api/state')")).profile.resume_details.education.length,2);
  await click('将所选内容加入资料草稿');
  assert.equal(byid('profile-full_name').value,'许示例');
  assert.equal(byid('profile-preferred_name').value,'演示昵称');
  assert.equal(byid('profile-education-2-school').value,'新演示学校');
  assert.equal((await run("request('/api/state')")).profile.resume_details.education.length,2);
  await submit('profile-preferred_name');
  assert.equal((await run("request('/api/state')")).profile.resume_details.education.length,3);
  const readProfile=()=>run("request('/api/state').then(({profile,profile_revision})=>({profile,profile_revision}))");
  const before=await readProfile();
  const suggestion={field:'email',from:before.profile.email,to:'suggested@example.invalid'};
  const previewSuggestion=async value=>{
    byid('suggestion-json').value=JSON.stringify(value);
    await submit('suggestion-json');
  };
  await previewSuggestion(suggestion);
  assert(text().includes(suggestion.from)&&text().includes(suggestion.to));
  await click('放弃建议');
  assert.equal(byid('profile-email').value,suggestion.from);
  assert.deepEqual(await readProfile(),before);
  for(const invalid of [{...suggestion,field:'id_card'},{...suggestion,phone:'123'}]){
    await previewSuggestion(invalid);
    assert(byid('errors').textContent);
    assert(!nodes(root).some(e=>e.tagName==='button'&&e.textContent==='采纳到草稿'));
  }
  await previewSuggestion(suggestion);
  byid('profile-email').value='hand-edited@example.invalid';
  await click('采纳到草稿');
  assert.equal(byid('profile-email').value,'hand-edited@example.invalid');
  assert(byid('errors').textContent.includes('旧值'));
  byid('profile-email').value=suggestion.from;
  await previewSuggestion(suggestion);
  await click('采纳到草稿');
  assert.equal(byid('profile-email').value,suggestion.to);
  assert.deepEqual(await readProfile(),before);
  await submit('profile-email');
  const saved=await readProfile();
  assert.deepEqual(saved.profile,{...before.profile,email:suggestion.to});
  assert.equal(saved.profile_revision,before.profile_revision+1);
  await previewSuggestion({field:'email',from:suggestion.to,to:'stale@example.invalid'});
  await click('采纳到草稿');
  await run("request('/api/profile',{...state.profile,resume_fields_version:1,profile_revision:state.profile_revision,email:'newer@example.invalid'})");
  const newer=await readProfile();
  await submit('profile-email');
  assert(byid('errors').textContent.includes('最新资料'));
  assert.equal(byid('profile-email').value,'stale@example.invalid');
  assert.deepEqual(await readProfile(),newer);
  assert.equal(run('link("bad", "javascript:alert(1)")'),null);
  // Synthetic MIME import through the actual file-selection/preview/confirm UI.
  const mailA=await run("request('/api/application',{submitted_at:'2026-11-01T10:00+08:00',company:'Fictional UI Harbor',title:'Data Intern',requisition:'UI-A1001',status:'submitted'})");
  const mailB=await run("request('/api/application',{submitted_at:'2026-11-01T10:00+08:00',company:'Fictional UI Harbor',title:'Systems Graduate',requisition:'UI-B2002',status:'interview',interview_at:'2026-12-03T14:00+08:00'})");
  await run('refresh()');run(`currentEdit=${mailA.application.id};setTab('tracking');render()`);
  function syntheticMail(plain){
    const content=['Subject: Application update','From: no-reply@example.invalid','Date: Thu, 19 Nov 2026 06:00:00 +0000','MIME-Version: 1.0','Content-Type: multipart/alternative; boundary="fictional-boundary"','','--fictional-boundary','Content-Type: text/plain; charset=utf-8','',plain,'--fictional-boundary','Content-Type: text/html; charset=utf-8','','<p>Company: Fictional UI Harbor</p><p>Role: Data Intern</p><p>Job ID: UI-A1001</p><p>Your application was unsuccessful.</p><script>evil()</script><img src="https://example.invalid/pixel?token=private">','--fictional-boundary--',''].join('\r\n');
    return {content,size:Buffer.byteLength(content)};
  }
  byid('notice-eml').files=[syntheticMail('Please do not reply.')];
  await submit('notice-eml');
  assert.equal(byid('review-target').value,String(mailA.application.id));
  assert.equal(byid('review-status').value,'closed');
  assert(text().includes('判断证据（仅文本，不打开邮件资源）'));
  assert(text().includes('HTML 正文'));assert(text().includes('Your application was unsuccessful.'));
  assert(!text().includes('evil()'));assert(!text().includes('token=private'));
  assert.equal(run(`state.applications.find(a=>a.id===${mailA.application.id}).status`),'submitted');
  await submit('review-status');
  assert.equal(run(`state.applications.find(a=>a.id===${mailA.application.id}).status`),'closed');
  assert.deepEqual((await run("request('/api/state')")).applications.find(a=>a.id===mailB.application.id),mailB.application);
  byid('notice-eml').files=[syntheticMail('Company: Fictional UI Harbor\nRole: Data Intern\nJob ID: UI-A1001\nInterview is confirmed.')];
  await submit('notice-eml');
  assert.equal(byid('review-target').value,'');
  assert.equal(byid('review-status').value,'');
  assert(text().includes('状态冲突'));
  byid('review-target').value=String(mailA.application.id);
  await submit('review-status');
  assert(byid('errors').textContent.includes('请先勾选已复核'));
  byid('review-review_confirmed').checked=true;
  await submit('review-status');
  assert(byid('status').textContent.includes('未覆盖当前状态'));
  assert.equal(run(`state.applications.find(a=>a.id===${mailA.application.id}).status`),'closed');
  assert.deepEqual((await run("request('/api/state')")).applications.find(a=>a.id===mailB.application.id),mailB.application);
  console.log('MIME UI+HTTP passed: file import, inert quoted evidence, preview without writes, only A closed, B unchanged, conflict target/status blank, review checkbox required, no-change history.');
  // Real capture module (synthetic page) -> draft fragment -> UI form -> HTTP/SQLite -> HK filter.
  const locationCases=[
    ['True HK','The internship is based in Hong Kong.','hk_onsite'],
    ['Overseas internship','The internship is based in Singapore. After graduation the permanent role is in Hong Kong.','conflict'],
    ['Overseas headquarters','Our headquarters are in London. The internship is based in Hong Kong.','hk_onsite'],
    ['Mandatory rotation','The internship is based in Hong Kong. Mandatory training in Singapore is required.','rotation'],
    ['Missing evidence','','missing']
  ];
  for(const [fixtureIndex,[name,description,status]] of locationCases.entries()){
    const title='Fixture-location '+name+' Intern';
    const localHTML=fs.readFileSync(join(project,'tests','fixtures',`location-${fixtureIndex}.html`),'utf8');
    const data=JSON.parse(localHTML.match(/<script type="application\/ld\+json">([\s\S]*?)<\/script>/)[1]);
    assert.equal(data.title,title);assert.equal(data.description,description);
    const scan=vm.runInNewContext('('+inspectJobPage.toString()+')()',{
      location:new URL('https://example.invalid/jobs/'+encodeURIComponent(name)),URL,
      document:{querySelector:()=>null,querySelectorAll:()=>[{textContent:JSON.stringify(data)}]},getComputedStyle:()=>({visibility:'visible'})
    });
    const capture=new URL(makeCaptureLink(8765,scan.draft));
    run(`location.hash=${JSON.stringify(capture.hash)};window.handlers.hashchange()`);
    assert.equal(byid('job-location').value,'Hong Kong');
    if(description)assert(byid('job-description').value.includes('[正文:元数据]'));
    assert(!(await run("request('/api/state')")).jobs.some(j=>j.title===title),'draft only before confirmation');
    await submit('job-company');
    const saved=(await run("request('/api/state')")).jobs.find(j=>j.title===title);
    assert.equal(saved.location,'Hong Kong');assert.equal(saved.location_review.status,status);
  }
  run("jobSearch='Fixture-location';jobRoute='hk';render()");
  const results=byid('job-results');
  const jobCountStatus=byid('job-result-status');
  assert.equal(jobCountStatus.attrs.role,'status');
  assert.equal(jobCountStatus.attrs['aria-atomic'],'true');
  assert.match(jobCountStatus.textContent,/正文支持香港实地实习 2 个岗位.*地点待复核 3 个/);
  const reviewSection=byid('job-result-list').children.find(n=>n.tagName==='section');
  const supportedText=[results.children[0],...byid('job-result-list').children.filter(n=>n!==reviewSection)].map(n=>n.textContent||'').join('');
  assert(supportedText.includes('正文支持香港实地实习 2 个岗位'));
  assert(supportedText.includes('True HK'));assert(supportedText.includes('Overseas headquarters'));
  assert(!supportedText.includes('Overseas internship'));assert(!supportedText.includes('Mandatory rotation'));
  assert(reviewSection.textContent.includes('不计入香港实地实习'));assert(reviewSection.textContent.includes('3 个'));
  for(const name of ['Overseas internship','Mandatory rotation','Missing evidence'])assert(reviewSection.textContent.includes(name));
  assert(reviewSection.textContent.includes('JobPosting.description'));
  run("jobRoute='';render()");
  for(const [name] of locationCases)assert(byid('job-results').textContent.includes(name));
  // Search terms may appear in different fields, in any order, with flexible whitespace.
  const searchJobs=(value)=>{
    const input=byid('job-filter-search');
    input.value=value;input.handlers.input({target:input});
    return byid('job-results').textContent;
  };
  assert(searchJobs('Hong Kong   True HK').includes('True HK'),'location and title terms must match regardless of order');
  assert(!byid('job-results').textContent.includes('Overseas headquarters'));
  assert(searchJobs('  ＦＩＸＴＵＲＥ-location   TRUE  HK  ').includes('True HK'),'width, case and whitespace normalization');
  byid('job-filter-search').focus();
  const allRegionsStatus=byid('job-result-status');
  assert(searchJobs('True HK nonexistent-token').includes('匹配 0 个岗位'),'every search term must match the same job');
  assert.equal(byid('job-result-status'),allRegionsStatus,'keep the existing live region mounted while filtering');
  assert.equal(allRegionsStatus.textContent,'匹配 0 个岗位');
  assert.equal(document.activeElement.id,'job-filter-search');
  searchJobs('Hong Kong True HK');
  const route=byid('job-filter-route');
  route.value='hk';route.handlers.change({target:route});
  assert(!byid('job-results').textContent.includes('Overseas internship'),'unmatched title should not appear in location review');
  searchJobs('Hong Kong Fixture-location');
  assert(byid('job-results').textContent.includes('正文支持香港实地实习 2 个岗位'));
  assert(byid('job-results').textContent.includes('地点待复核（不计入香港实地实习）：3 个'));
  route.value='';route.handlers.change({target:route});
  searchJobs('   ');
  for(const [name] of locationCases)assert(byid('job-results').textContent.includes(name));
  console.log('Location capture/UI/HTTP passed: 5 synthetic pages, confirmed save only, raw HK preserved, 2 supported HK and 3 visible review rows, all remain in all-regions view.');
  const identityInputs=[
    {url:'https://example.invalid/identity/A',requisition:'I-1'},
    {url:'https://example.invalid/identity/B',requisition:'I-2'},
    {url:'https://other.invalid/identity/A',requisition:'I-1'},
    {url:'https://example.invalid/identity/C',requisition:''},
    {url:'https://example.invalid/identity/D',requisition:''}
  ];
  for(const [index,item] of identityInputs.entries()){
    const draft={company:'Fictional UI Identity',title:'Same Data Intern',location:'Hong Kong',career_type:'intern',description:'Synthetic responsibility '+index,...item};
    run(`location.hash='#discovery?capture='+encodeURIComponent(${JSON.stringify(JSON.stringify(draft))});window.handlers.hashchange()`);
    assert.equal((await run("request('/api/state')")).jobs.filter(j=>j.company==='Fictional UI Identity').length,index);
    await submit('job-company');
  }
  run("jobSearch='Fictional UI Identity';jobRoute='';render()");
  assert(byid('job-results').textContent.includes('相似岗位或编号重复，已分别保留'));
  assert(searchJobs('I-2 Fictional UI Identity').includes('编号 I-2'));
  assert(!byid('job-results').textContent.includes('编号 I-1'));
  searchJobs('Fictional UI Identity');
  const setCatalogueLinkFilter=value=>{const filter=byid('job-filter-linked');assert(filter,'catalogue needs a linked/unlinked filter');filter.value=value;filter.handlers.change({target:filter});};
  setCatalogueLinkFilter('linked');
  assert(byid('job-results').textContent.includes('匹配 0 个岗位'));
  setCatalogueLinkFilter('unlinked');
  assert(byid('job-results').textContent.includes('匹配 5 个岗位'));
  const firstUnlinked=nodes(byid('job-results')).find(n=>n.tagName==='button'&&n.textContent==='存到投递台账');
  await firstUnlinked.handlers.click();
  assert(byid('job-results').textContent.includes('匹配 4 个岗位'));
  assert.equal(document.activeElement.id,'job-filter-linked');
  setCatalogueLinkFilter('linked');
  assert(byid('job-results').textContent.includes('匹配 1 个岗位'));
  assert.equal(nodes(byid('job-results')).filter(n=>n.tagName==='button'&&n.textContent==='查看投递记录').length,1);
  assert.equal(byid('job-filter-search').value,'Fictional UI Identity');
  setCatalogueLinkFilter('');
  const saveButtons=nodes(byid('job-results')).filter(n=>n.tagName==='button'&&n.textContent==='存到投递台账');
  assert.equal(saveButtons.length,4);
  for(const button of saveButtons)await button.handlers.click();
  let identityState=await run("request('/api/state')");
  let identityApps=identityState.applications.filter(a=>a.company==='Fictional UI Identity');
  assert.equal(identityApps.length,5);
  await run(`request('/api/application',${JSON.stringify({...identityApps[0],status:'interview'})})`);
  await saveButtons[0].handlers.click();
  identityApps=(await run("request('/api/state')")).applications.filter(a=>a.company==='Fictional UI Identity');
  assert.equal(identityApps.length,5);assert.equal(identityApps.filter(a=>a.status==='interview').length,1);assert.equal(identityApps.filter(a=>a.status==='saved').length,4);
  await run('refresh()');run("jobSearch='Fictional UI Identity';render()");
  const linkedRows=nodes(byid('job-results')).filter(n=>n.tagName==='li'&&nodes(n).some(c=>c.tagName==='button'&&c.textContent==='查看投递记录'));
  assert.equal(linkedRows.length,5);
  assert.equal(linkedRows.filter(n=>n.textContent.includes('台账：面试')).length,1);
  const interviewRow=linkedRows.find(n=>n.textContent.includes('台账：面试'));
  await nodes(interviewRow).find(n=>n.tagName==='button'&&n.textContent==='查看投递记录').handlers.click();
  assert.equal(run('tab'),'tracking');assert.equal(run('currentEdit'),identityApps.find(a=>a.status==='interview').id);
  assert.equal(document.activeElement.id,'app-company');
  run("setTab('discovery');render()");
  console.log('Identity UI/HTTP passed: 5 separate confirmed drafts and applications; reused ID and no-ID similarity reviewed; repeated save preserves independent status.');
  // One company/job/application through all three core features; temporary DB only.
  const loopSource=await run("request('/api/source',{company:'Fictional Core Loop',provider:'demo',board:'core-loop'})");
  await run(`request('/api/source/check',{id:${loopSource.source.id}})`);
  const discovered=await run(`request('/api/source/check',{id:${loopSource.source.id}})`);
  assert.equal(discovered.results[0].new,1);
  await run('refresh()');run("jobSearch='Fictional Core Loop';jobRoute='';setTab('discovery');render()");
  assert(!(await run("request('/api/state')")).applications.some(a=>a.company==='Fictional Core Loop'));
  const loopJob=run("state.jobs.find(j=>j.company==='Fictional Core Loop'&&j.requisition==='AGENT-03')");
  run("jobSearch='AGENT-03';render()");
  // Select exact company's row; other demo sources may also have AGENT-03.
  const loopRow=nodes(byid('job-results')).reverse().find(n=>n.textContent?.includes('Fictional Core Loop')&&nodes(n).some(c=>c.tagName==='button'&&c.textContent==='存到投递台账'));
  assert(loopRow);await nodes(loopRow).find(n=>n.tagName==='button'&&n.textContent==='存到投递台账').handlers.click();
  const loopApp=(await run("request('/api/state')")).applications.find(a=>a.company==='Fictional Core Loop');
  assert.equal(loopApp.requisition,loopJob.requisition);
  const practice=await (await fetch(host+'/demo-form.html')).text();assert(practice.includes('method="dialog"'));
  const simulated=mockedDOM();let submissions=0;
  const sampleForm={id:'sample-career-form',getAttribute:()=>'',submit(){submissions++;},requestSubmit(){submissions++;}};
  for(const id of ['fullName','email']){
    const label=practice.match(new RegExp('<label for="'+id+'">([^<]+)'))[1];
    simulated.nodes.push(new simulated.FakeInput(label,{id,type:id==='email'?'email':'text',form:sampleForm}));
  }
  const scan=inspectPage('scan');
  const sampleProfile=loadProfile(JSON.parse(fs.readFileSync(join(project,'extension/demo-profile.json'),'utf8')));
  const plan=makePlan(scan.fields,sampleProfile).filter(r=>r.match);
  assert(simulated.nodes.every(n=>n.value===''),'preview must not fill');assert.equal(submissions,0);
  const confirmed=plan.map(r=>({index:r.field.index,token:r.field.token,value:r.value}));
  assert.equal(inspectPage('fill',confirmed,simulated.url.href,scan.session).filled,2);assert.equal(submissions,0);
  assert.equal(simulated.nodes[1].value,sampleProfile.email);
  await run(`request('/api/application',${JSON.stringify({...loopApp,status:'submitted',submitted_at:'2026-11-01T10:00+08:00'})})`);
  async function loopPreview(name){
    await run('refresh()');run(`currentEdit=${loopApp.id};setTab('tracking');render()`);
    const content=fs.readFileSync(join(project,'tests/fixtures/core-loop',name+'.eml'),'utf8');
    byid('notice-eml').files=[{content,size:Buffer.byteLength(content)}];await submit('notice-eml');
  }
  const loopCurrent=async()=> (await run("request('/api/state')")).applications.find(a=>a.id===loopApp.id);
  await loopPreview('01-invitation');assert.equal((await loopCurrent()).status,'submitted');
  await submit('review-status');assert.equal((await loopCurrent()).deadline,'2026-11-03T18:00+08:00');
  for(const [name,due] of [['02-extension','2026-11-05T10:00+08:00'],['03-extension','2026-11-06T10:00+08:00']]){
    await loopPreview(name);assert(text().includes('LOOP-TEST-1'));assert(text().includes('估算'));
    const before=await loopCurrent();await submit('review-status');assert.equal((await loopCurrent()).deadline,before.deadline,'unchecked must not update');
    byid('review-same_assessment_confirmed').checked=true;await submit('review-status');
    assert.equal((await loopCurrent()).deadline,due);assert.equal((await loopCurrent()).date_precision.deadline,'estimated');
  }
  await loopPreview('03-extension');byid('review-same_assessment_confirmed').checked=true;await submit('review-status');
  assert(byid('status').textContent.includes('已导入过'));
  await loopPreview('02-extension');byid('review-same_assessment_confirmed').checked=true;await submit('review-status');
  assert.equal((await loopCurrent()).deadline,'2026-11-06T10:00+08:00');
  for(const name of ['04-unknown','06-different-test']){
    await loopPreview(name);byid('review-target').value=String(loopApp.id);byid('review-review_confirmed').checked=true;await submit('review-status');
    assert.equal((await loopCurrent()).deadline,'2026-11-06T10:00+08:00');
  }
  await loopPreview('07-second-test');await submit('review-status');
  run("setTab('dashboard')");
  const dashboardAssessment=()=>nodes(byid('content')).find(n=>n.id==='dashboard-assessments-'+loopApp.id);
  assert(dashboardAssessment()?.textContent.includes('2 项已识别待完成测评'));
  assert(dashboardAssessment().textContent.includes('LOOP-TEST-1'));
  assert(dashboardAssessment().textContent.includes('LOOP-TEST-2'));
  assert(dashboardAssessment().textContent.includes('推算'));
  assert(dashboardAssessment().textContent.includes('2026/11/08'));
  await loopPreview('08-completed-first');
  assert.equal(byid('review-status').value,'waiting');
  await submit('review-status');assert.equal((await loopCurrent()).status,'assessment');
  assert(!(await loopCurrent()).assessment_tasks.find(t=>t.id==='LOOP-TEST-1').completed);
  byid('review-assessment_completion_confirmed').checked=true;await submit('review-status');
  assert.equal((await loopCurrent()).deadline,'2026-11-08T12:00+08:00');
  assert((await loopCurrent()).assessment_tasks.find(t=>t.id==='LOOP-TEST-1').completed);
  assert(!(await loopCurrent()).assessment_tasks.find(t=>t.id==='LOOP-TEST-2').completed);
  run("setTab('dashboard')");
  assert(dashboardAssessment()?.textContent.includes('1 项已识别待完成测评'));
  assert(!dashboardAssessment().textContent.includes('LOOP-TEST-1'));
  assert(dashboardAssessment().textContent.includes('LOOP-TEST-2'));
  await loopPreview('09-completed-second');byid('review-assessment_completion_confirmed').checked=true;await submit('review-status');
  assert.equal((await loopCurrent()).status,'waiting');assert.equal((await loopCurrent()).deadline,'');
  run("setTab('dashboard')");assert(!dashboardAssessment());
  await loopPreview('08-completed-first');byid('review-assessment_completion_confirmed').checked=true;await submit('review-status');
  assert(byid('status').textContent.includes('已导入过'));
  await loopPreview('03-extension');byid('review-same_assessment_confirmed').checked=true;await submit('review-status');
  assert.equal((await loopCurrent()).status,'waiting');assert.equal((await loopCurrent()).deadline,'');
  console.log('COMPLETION LOOP PASS: explicit confirmation only; A completed while B remains due; B completion waits for result; duplicate receipt and old extension cannot reopen; evidence retained.');
  await loopPreview('05-interview');await submit('review-status');
  assert.equal((await loopCurrent()).status,'interview');assert.equal((await loopCurrent()).interview_at,'2026-11-10T14:00+08:00');
  const loopHistory=await run(`request('/api/history?id=${loopApp.id}')`);
  assert(JSON.stringify(loopHistory).includes('LOOP-TEST-1'));assert(JSON.stringify(loopHistory).includes('2026-11-03T18:00'));
  // Historical notices imported out of sequence can be reviewed by actual
  // sender date without changing the evidence/import order stored in SQLite.
  await run('refresh()');run(`currentEdit=${loopApp.id};setTab('tracking');render()`);
  const historyBox=nodes(root).find(e=>e.tagName==='details'&&e.children[0]?.textContent==='查看时间线');
  assert(historyBox);
  historyBox.open=true;await historyBox.handlers.toggle();
  const historyOrder=byid('history-order');
  const displayedHistory=()=>nodes(historyBox).filter(n=>n.id?.startsWith('history-event-')).map(n=>Number(n.id.slice('history-event-'.length)));
  assert.deepEqual(displayedHistory(),loopHistory.map(e=>e.id));
  historyOrder.value='sent';historyOrder.handlers.change({target:historyOrder});
  const dateKey=e=>e.received_at?Date.parse(e.received_at):-Infinity;
  const bySent=[...loopHistory].sort((a,b)=>dateKey(b)-dateKey(a));
  assert.deepEqual(displayedHistory(),bySent.map(e=>e.id));
  assert.notDeepEqual(displayedHistory(),loopHistory.map(e=>e.id),'fixture must include a late-imported earlier notice');
  historyOrder.value='imported';historyOrder.handlers.change({target:historyOrder});
  assert.deepEqual(displayedHistory(),loopHistory.map(e=>e.id));
  assert.deepEqual(await run(`request('/api/history?id=${loopApp.id}')`),loopHistory);
  const chronologicalKeys=JSON.parse(run(`JSON.stringify(sortHistoryBySent([
    {id:1,received_at:''},{id:2,received_at:'2026-12-09'},
    {id:3,received_at:'2026-12-09T12:00:01Z'},{id:4,received_at:'2026-12-09T20:00:02+08:00'},
    {id:5,received_at:'2026-12-08T18:00:00Z'},{id:6,received_at:'invalid'},
    {id:7,received_at:'2026-02-30'},{id:8,received_at:'2026-12-08'}
  ]).map(e=>e.id))`));
  assert.deepEqual(chronologicalKeys,[4,3,5,2,8,1,6,7]);
  const oldMidnight={received_at:'2026-12-09T00:00:00+08:00',sent_precision:'legacy'};
  const exactMidnight={received_at:oldMidnight.received_at,sent_precision:'exact'};
  assert.equal(run(`historySentLabel(${JSON.stringify(oldMidnight)})`),'通知 2026-12-09（旧记录，时刻精度未知）');
  assert(run(`historySentLabel(${JSON.stringify(exactMidnight)})`).includes('00:00'));
  const precisionApp=(await run("request('/api/application',{company:'Fictional History Precision',title:'Intern',requisition:'HP-1',status:'submitted'})")).application;
  for(const [ref,when,precision] of [['ALPHA','2026-12-09 00:00','exact'],['BETA','2026-12-09','date']]){
    await run('refresh()');run(`currentEdit=${precisionApp.id};setTab('tracking');render()`);
    byid('notice-text').value='Your application for Intern was submitted. Thank you for applying. Reference: '+ref;
    byid('notice-company').value=precisionApp.company;byid('notice-title').value=precisionApp.title;
    byid('notice-requisition').value=precisionApp.requisition;byid('notice-received_at').value=when;
    await submit('notice-text');await submit('review-status');
  }
  await run('refresh()');run(`currentEdit=${precisionApp.id};setTab('tracking');render()`);
  const precisionBox=nodes(root).find(e=>e.tagName==='details'&&e.children[0]?.textContent==='查看时间线');
  precisionBox.open=true;await precisionBox.handlers.toggle();
  const savedPrecision=await run(`request('/api/history?id=${precisionApp.id}')`);
  assert.deepEqual(savedPrecision.map(e=>e.sent_precision),['date','exact']);
  assert.equal(savedPrecision[0].received_at,savedPrecision[1].received_at);
  const precisionOrder=byid('history-order');precisionOrder.value='sent';precisionOrder.handlers.change({target:precisionOrder});
  const precisionRows=nodes(precisionBox).filter(n=>n.id?.startsWith('history-event-'));
  assert.equal(precisionRows.length,2);
  assert(precisionRows[0].textContent.includes('ALPHA')&&precisionRows[0].textContent.includes('00:00'));
  assert(precisionRows[1].textContent.includes('BETA')&&precisionRows[1].textContent.includes('通知 2026-12-09（未注明时刻）'));
  assert(!precisionRows[1].textContent.includes('通知 2026/12/09 00:00'));
  assert.deepEqual(await run(`request('/api/history?id=${precisionApp.id}')`),savedPrecision);
  // A different tab can confirm another notice while the first tab still has
  // an open, sorted timeline and unsaved changes in the application editor.
  byid('app-title').value='Keep unsaved title through timeline refresh';
  const laterNotice=await run(`request('/api/notice/preview',${JSON.stringify({
    text:'Your application for Intern was submitted. Thank you for applying. Reference: GAMMA',
    company:precisionApp.company,title:precisionApp.title,requisition:precisionApp.requisition,received_at:'2026-12-08 15:00'
  })})`);
  await run(`request('/api/notice/apply',${JSON.stringify({token:laterNotice.token,application_id:precisionApp.id})})`);
  const updatedPrecision=await run(`request('/api/history?id=${precisionApp.id}')`);
  assert.equal(updatedPrecision.length,3,'the independent writer appended a confirmed notice');
  assert(!precisionBox.textContent.includes('GAMMA'));
  const refreshTimeline=nodes(precisionBox).find(n=>n.tagName==='button'&&n.textContent==='刷新时间线');
  assert(refreshTimeline,'the open timeline needs a refresh action rather than discarding the application draft');
  refreshTimeline.focus();
  run(`globalThis.timelineFetch=fetch;
    globalThis.timelineCalls=0;
    globalThis.fetch=(p,i)=>p==='/api/history?id=${precisionApp.id}'
      ?(timelineCalls++,Promise.resolve({ok:false,status:503,json:async()=>({error:'Synthetic timeline 503'})}))
      :timelineFetch(p,i)`);
  await Promise.all([refreshTimeline.handlers.click(),refreshTimeline.handlers.click()]);
  assert.equal(run('timelineCalls'),1,'overlapping refreshes request the timeline only once');
  assert.equal(refreshTimeline.textContent,'重试读取');
  assert(precisionBox.textContent.includes('Synthetic timeline 503'));
  assert(precisionBox.textContent.includes('ALPHA')&&precisionBox.textContent.includes('BETA'),'last successful list stays visible on a failed refresh');
  assert(!precisionBox.textContent.includes('GAMMA'));
  assert.equal(document.activeElement,refreshTimeline);
  run('globalThis.fetch=timelineFetch');
  await refreshTimeline.handlers.click();
  assert.equal(refreshTimeline.textContent,'刷新时间线');
  assert.equal(document.activeElement,refreshTimeline);
  assert.equal(byid('history-order'),precisionOrder);
  assert.equal(precisionOrder.value,'sent');
  assert.deepEqual(nodes(precisionBox).filter(n=>n.id?.startsWith('history-event-')).map(n=>Number(n.id.slice(14))),
    [savedPrecision[1].id,savedPrecision[0].id,updatedPrecision[0].id]);
  assert(precisionBox.textContent.includes('GAMMA'));
  assert.equal(byid('app-title').value,'Keep unsaved title through timeline refresh');
  assert.deepEqual(await run(`request('/api/history?id=${precisionApp.id}')`),updatedPrecision);
  const emptyHistoryApp=(await run("request('/api/application',{company:'Fictional Empty History',title:'Engineer',requisition:'EH-1',status:'submitted'})")).application;
  await run('refresh()');run(`currentEdit=${emptyHistoryApp.id};setTab('tracking');render()`);
  const emptyBox=nodes(root).find(e=>e.tagName==='details'&&e.children[0]?.textContent==='查看时间线');
  emptyBox.open=true;await emptyBox.handlers.toggle();
  assert(emptyBox.textContent.includes('还没有已确认的导入通知。'));
  const inauguralNotice=await run(`request('/api/notice/preview',${JSON.stringify({
    text:'Your application for Engineer was submitted. Thank you for applying. Reference: FIRST NOTICE',
    company:emptyHistoryApp.company,title:emptyHistoryApp.title,requisition:emptyHistoryApp.requisition,received_at:'2026-12-08 16:00'
  })})`);
  await run(`request('/api/notice/apply',${JSON.stringify({token:inauguralNotice.token,application_id:emptyHistoryApp.id})})`);
  await nodes(emptyBox).find(n=>n.tagName==='button'&&n.textContent==='刷新时间线').handlers.click();
  assert(emptyBox.textContent.includes('FIRST NOTICE'));
  assert(!emptyBox.textContent.includes('还没有已确认的导入通知。'));
  assert.equal(byid('history-order').value,'imported');
  console.log('HISTORY REFRESH PASS: isolated same-job imports, sorted refresh, empty to first result, failed retry keeps list, focus, unsaved title, and no writes.');
  console.log('HISTORY ORDER PASS: import and notice chronology can be reviewed without changing stored history.');
  console.log('CORE LOOP PASS: new offline job -> confirmed application -> practice preview/explicit fill/no submit -> same application invitation/two confirmed 48h extensions/interview; original evidence, dedup, old order and unknown/different assessment protected. DOM simulated; HTTP/SQLite real.');
  const ackApp=(await run("request('/api/application',{company:'Fictional UI Receipt',title:'Test Developer',requisition:'ACK-UI',status:'assessment',deadline:'2026-12-01T10:00+08:00',next_action:'Keep original assessment'})")).application;
  await run('refresh()');run(`currentEdit=${ackApp.id};setTab('tracking');render()`);
  byid('notice-text').value='Your application for Test Developer was submitted. Thank you for applying.';
  byid('notice-company').value=ackApp.company;byid('notice-title').value=ackApp.title;byid('notice-requisition').value=ackApp.requisition;byid('notice-received_at').value='2026-11-20 10:00';
  await submit('notice-text');assert.equal(byid('review-status').value,'waiting');assert(text().includes('粘贴通知当前正文'));assert(text().includes('application for Test Developer'));
  await submit('review-status');
  assert(byid('status').textContent.includes('未覆盖当前状态'));
  const ackAfter=(await run("request('/api/state')")).applications.find(a=>a.id===ackApp.id);
  assert.equal(ackAfter.status,'assessment');assert.equal(ackAfter.deadline,ackApp.deadline);assert.equal(ackAfter.next_action,ackApp.next_action);
  console.log('RECEIPT LOOP PASS: pasted ordinary Test Developer acknowledgement previews original text, confirms history only, preserves assessment deadline/action.');
  const tzApp=(await run("request('/api/application',{company:'Fictional Zone Review',title:'Software Intern',requisition:'TZ16-RECHECK',status:'submitted'})")).application;
  const tzCurrent=async()=> (await run("request('/api/state')")).applications.find(a=>a.id===tzApp.id);
  async function tzPreview(textValue,received){
    await run('refresh()');run(`currentEdit=${tzApp.id};setTab('tracking');render()`);
    byid('notice-text').value=textValue;byid('notice-company').value=tzApp.company;
    byid('notice-title').value=tzApp.title;byid('notice-requisition').value=tzApp.requisition;
    byid('notice-received_at').value=received;await submit('notice-text');
  }
  await tzPreview('Interview invitation. Date/Time: 2026-12-02 14:00 HKT.','2026-11-30 08:00');
  await submit('review-status');const tzOriginal=(await tzCurrent()).interview_at;
  assert.equal(tzOriginal,'2026-12-02T14:00+08:00');
  await tzPreview('Interview rescheduled. Date/Time: 2026-12-03T10:00-05:30Z.','2026-11-30 10:00');
  assert.equal(byid('review-interview_at').value,'');
  assert(text().includes('数字时区偏移与 UTC 标记 Z 冲突'));
  assert.equal((await tzCurrent()).interview_at,tzOriginal,'preview has no write');
  await submit('review-status');assert.equal((await tzCurrent()).interview_at,tzOriginal,'confirmation preserves old slot');
  assert(byid("status").textContent.includes('数字时区偏移与 UTC 标记 Z 冲突'));
  await tzPreview('Interview rescheduled. Date/Time: 2026-12-03T10:00-05:30.','2026-11-30 11:00');
  assert.equal(byid('review-interview_at').value,'2026-12-03 23:30');
  await submit('review-status');assert.equal((await tzCurrent()).interview_at,'2026-12-03T23:30+08:00');
  await tzPreview('Interview rescheduled. Date/Time: 2026-12-03T10:00Z.','2026-11-30 12:00');
  assert.equal(byid('review-interview_at').value,'2026-12-03 18:00');
  await submit('review-status');assert.equal((await tzCurrent()).interview_at,'2026-12-03T18:00+08:00');
  console.log('CONFLICTING TIMEZONE UI PASS: warning and blank preview, old slot retained after confirm, valid single offset/Z still confirm.');
  await tzPreview('Interview rescheduled. Date/Time: 2026-12-05 14:00 HKT. Please reply by 2026-12-04 18:00 HKT.','2026-12-04 08:00');
  await submit('review-status');
  await tzPreview('Interview invitation for the second round. Date/Time: 2026-12-07 15:00 HKT.','2026-12-05 10:00');
  const choice=byid('review-clear_interview_reply');
  assert.equal(choice.disabled,false);
  assert.equal(choice.checked,false);
  assert(byid('review-retained-reply').textContent.includes('2026-12-04 18:00'));
  choice.checked=true;
  const target=byid('review-target');
  target.value='__new';target.handlers.change();
  assert.equal(choice.disabled,true);assert.equal(choice.checked,false);
  target.value=String(tzApp.id);target.handlers.change();
  assert.equal(choice.disabled,false);assert.equal(choice.checked,false);
  const newReply=byid('review-interview_reply_by');
  choice.checked=true;
  newReply.value='2026-12-06';newReply.handlers.input();
  assert.equal(choice.disabled,true);assert.equal(choice.checked,false);
  newReply.value='';newReply.handlers.input();
  assert.equal(choice.disabled,false);assert.equal(choice.checked,false);
  choice.checked=true;await submit('review-status');
  assert.equal((await tzCurrent()).interview_at,'2026-12-07T15:00+08:00');
  assert.equal((await tzCurrent()).interview_reply_by,'');
  console.log('REPLY DEADLINE REVIEW PASS: target and typed deadline changes reset confirmation; checked choice clears only the old reply deadline.');
  // Actual submission order must not be changed by subsequent edits or recording time.
  const sortedFixtures=[];
  for(const [title,submitted_at,status] of [
    ['Old','2026-11-01','submitted'],['Unknown','','submitted'],
    ['Evening','2026-12-01T12:00+00:00','submitted'],
    ['Date only','2026-12-01','submitted'],
    ['Morning','2026-12-01T09:00+08:00','submitted'],
    ['Other status','2026-12-02','waiting']
  ]){
    const result=await run(`request('/api/application',${JSON.stringify({company:'Sort Fixture',title,submitted_at,status,resume_label:title==='Morning'||title==='Evening'?'English Resume V3':'',career_type:title==='Date only'?'graduate':title==='Unknown'?'other':'intern'})})`);
    sortedFixtures.push(result.application);
  }
  await run('refresh()');run("statusFilter='submitted';search='Sort Fixture';applicationView='list';render()");
  const sortField=byid('app-filter-sort');
  const sortedTitles=()=>nodes(byid('application-results')).filter(n=>n.id?.startsWith('application-row-')).map(n=>sortedFixtures.find(a=>n.id==='application-row-'+a.id).title);
  const chooseOrder=value=>{sortField.value=value;sortField.handlers.change({target:sortField});};
  chooseOrder('submitted-desc');
  assert.deepEqual(sortedTitles(),['Evening','Morning','Date only','Old','Unknown']);
  assert(byid('application-results').textContent.includes('投递 2026-12-01（未注明时刻）'));
  assert(byid('application-results').textContent.includes('投递时间未知'));
  chooseOrder('submitted-asc');
  assert.deepEqual(sortedTitles(),['Old','Morning','Evening','Date only','Unknown']);
  await click('看板');assert.deepEqual(sortedTitles(),['Old','Morning','Evening','Date only','Unknown']);
  chooseOrder('updated');assert.deepEqual(sortedTitles(),sortedFixtures.filter(a=>a.status==='submitted').reverse().map(a=>a.title));
  // Status facet counts ignore the selected status but respect keyword/type.
  const facet=id=>byid('app-facet-'+id);
  assert.equal(facet('all').textContent,'全部 6');
  assert.equal(facet('submitted').textContent,'已投递 5');
  assert.equal(facet('waiting').textContent,'待反馈 1');
  assert.equal(facet('offer').textContent,'Offer 0');
  assert.equal(facet('submitted').attrs['aria-pressed'],'true');
  const ledgerBeforeFacet=(await run("request('/api/state')")).applications;
  const editBeforeFacet=byid('app-title');
  editBeforeFacet.value='Unsaved synthetic draft';
  await facet('waiting').handlers.click();
  assert.equal(byid('app-filter-status').value,'waiting');
  assert.equal(facet('waiting').attrs['aria-pressed'],'true');
  assert.deepEqual(sortedTitles(),['Other status']);
  const waitingCsv=nodes(byid('application-results')).find(n=>n.tagName==='a'&&n.textContent==='导出筛选结果 CSV（1 条）');
  assert(waitingCsv?.href.includes('status=waiting'));
  const waitingCsvText=await (await fetch(waitingCsv.href)).text();
  assert(waitingCsvText.includes('Other status'));assert(!waitingCsvText.includes('Morning'));
  assert.equal(facet('submitted').textContent,'已投递 5');
  assert.equal(byid('app-title').value,'Unsaved synthetic draft');
  await facet('offer').handlers.click();
  assert.equal(sortedTitles().length,0);
  assert.equal(facet('all').textContent,'全部 6');
  await facet('all').handlers.click();assert.equal(sortedTitles().length,6);
  await facet('submitted').handlers.click();
  assert.deepEqual((await run("request('/api/state')")).applications,ledgerBeforeFacet);
  assert.equal(byid('app-filter-sort').value,'updated');
  await facet('waiting').handlers.click();
  const otherStatusId=ledgerBeforeFacet.find(a=>a.company==='Sort Fixture'&&a.title==='Other status').id;
  const changeBoardStatus=async next=>{
    const select=byid('board-'+otherStatusId+'-status');
    const item=nodes(byid('application-results')).find(n=>n.className==='board-item'&&nodes(n).includes(select));
    select.value=next;select.handlers.change();
    await nodes(item).find(n=>n.tagName==='button'&&n.textContent==='保存状态').handlers.click();
  };
  await changeBoardStatus('interview');
  assert.equal(facet('waiting').textContent,'待反馈 0');
  assert.equal(facet('interview').textContent,'面试 1');
  assert.equal(facet('waiting').attrs['aria-pressed'],'true');
  assert.equal(sortedTitles().length,0);
  assert.equal(document.activeElement,byid('app-filter-status'));
  assert.equal(byid('app-title').value,'Unsaved synthetic draft');
  await facet('interview').handlers.click();
  await changeBoardStatus('waiting');
  assert.equal(facet('waiting').textContent,'待反馈 1');
  assert.equal(facet('interview').textContent,'面试 0');
  await facet('submitted').handlers.click();
  const typeFilter=byid('app-filter-career_type');
  const setType=value=>{typeFilter.value=value;typeFilter.handlers.change({target:typeFilter});};
  setType('intern');assert.deepEqual(sortedTitles(),['Morning','Evening','Old']);
  assert.equal(facet('all').textContent,'全部 4');assert.equal(facet('submitted').textContent,'已投递 3');assert.equal(facet('waiting').textContent,'待反馈 1');
  const typeCsv=nodes(byid('application-results')).find(n=>n.tagName==='a'&&n.textContent==='导出筛选结果 CSV（3 条）');
  assert(typeCsv&&typeCsv.href.includes('career_type=intern'));
  const typeCsvText=await (await fetch(typeCsv.href)).text();
  assert.equal(typeCsvText.trim().split(/\r?\n/).length,4);
  assert(!typeCsvText.includes('Date only'));
  await click('列表');assert.deepEqual(sortedTitles(),['Morning','Evening','Old']);
  setType('graduate');assert.deepEqual(sortedTitles(),['Date only']);
  setType('other');assert.deepEqual(sortedTitles(),['Unknown']);
  setType('');assert.equal(sortedTitles().length,5);
  // Resume version search applies to tracking only, and combines with other filters.
  const resumeSearch=byid('app-filter-search');
  resumeSearch.value='Sort Fixture Ｖ３';resumeSearch.handlers.input({target:resumeSearch});
  assert.deepEqual(new Set(sortedTitles()),new Set(['Morning','Evening']));
  assert.equal(facet('all').textContent,'全部 2');assert.equal(facet('waiting').textContent,'待反馈 0');
  await click('看板');assert.deepEqual(new Set(sortedTitles()),new Set(['Morning','Evening']));
  const resumeCsv=nodes(byid('application-results')).find(n=>n.tagName==='a'&&n.textContent==='导出筛选结果 CSV（2 条）');
  assert(resumeCsv);
  const resumeCsvText=await (await fetch(resumeCsv.href)).text();
  assert.equal(resumeCsvText.trim().split(/\r?\n/).length,3);
  assert(resumeCsvText.includes('English Resume V3'));
  setType('graduate');assert.equal(sortedTitles().length,0);
  setType('');
  assert.equal(run("recordSearch('V3')({company:'Sort Fixture',title:'Morning',resume_label:'English Resume V3'})"),false);
  await click('列表');assert.deepEqual(new Set(sortedTitles()),new Set(['Morning','Evening']));
  run("statusFilter='';search='';applicationView='list';render()");
  // The same range is applied in the visible rows, facets and CSV.
  run("search='Sort Fixture';render()");
  const ledgerBeforeDate=(await run("request('/api/state')")).applications;
  const changeDate=(side,value)=>{
    const input=byid('app-filter-submitted-'+side);
    input.value=value;input.handlers.change({target:input});
  };
  byid('app-title').value='Unsaved date filter draft';
  changeDate('from','2026-12-01');
  changeDate('to','2026-12-01');
  assert.deepEqual(new Set(sortedTitles()),new Set(['Morning','Evening','Date only']));
  assert.equal(facet('all').textContent,'全部 3');
  assert.equal(facet('waiting').textContent,'待反馈 0');
  const dateCsv=nodes(byid('application-results')).find(n=>n.tagName==='a'&&n.textContent==='导出筛选结果 CSV（3 条）');
  assert.equal(new URL(dateCsv.href).searchParams.get('submitted_from'),'2026-12-01');
  const csvDateText=await (await fetch(dateCsv.href)).text();
  assert.equal(csvDateText.trim().split(/\r?\n/).length,4);
  assert(csvDateText.includes('Date only')&&!csvDateText.includes('Unknown'));
  await click('看板');
  assert.deepEqual(new Set(sortedTitles()),new Set(['Morning','Evening','Date only']));
  changeDate('from','2026-12-02');
  assert.equal(byid('app-filter-submitted-from').attrs['aria-invalid'],'true');
  assert.match(byid('submission-date-feedback').textContent,/起始日期不能晚于结束日期/);
  assert.equal(sortedTitles().length,0);
  assert(!nodes(byid('application-results')).some(n=>n.tagName==='a'));
  await click('清除筛选');
  assert.equal(byid('app-filter-submitted-from').value,'');
  assert.equal(byid('app-filter-submitted-to').value,'');
  assert.equal(byid('app-filter-submitted-from').attrs['aria-invalid'],undefined);
  assert.equal(document.activeElement,byid('app-filter-search'));
  assert.equal(byid('app-title').value,'Unsaved date filter draft');
  assert.deepEqual((await run("request('/api/state')")).applications,ledgerBeforeDate);
  run("search='Sort Fixture';render()");
  const dateMode=byid('app-filter-submission-date');
  const afterDateDraft=byid('app-title');
  afterDateDraft.value='Draft remains during completeness filtering';
  dateMode.value='unknown';
  dateMode.handlers.change({target:dateMode});
  assert.deepEqual(sortedTitles(),['Unknown']);
  assert.equal(facet('all').textContent,'全部 1');
  assert.equal(byid('app-filter-submitted-from').disabled,true);
  assert.equal(byid('app-filter-submitted-to').disabled,true);
  const missingCsv=nodes(byid('application-results')).find(n=>n.tagName==='a'&&n.textContent==='导出筛选结果 CSV（1 条）');
  assert.equal(new URL(missingCsv.href).searchParams.get('submission_date'),'unknown');
  const missingText=await (await fetch(missingCsv.href)).text();
  assert(missingText.includes('Unknown')&&!missingText.includes('Morning'));
  await click('列表');
  assert.deepEqual(sortedTitles(),['Unknown']);
  await click('清除筛选');
  assert.equal(dateMode.value,'');
  assert.equal(byid('app-filter-submitted-from').disabled,false);
  assert.equal(afterDateDraft.value,'Draft remains during completeness filtering');
  assert.deepEqual((await run("request('/api/state')")).applications,ledgerBeforeDate);
  const scheduledFixtures=[];
  for(const [title,fields] of [
    ['Closed old',{status:'closed',deadline:'2026-11-01'}],
    ['Waiting stale',{status:'waiting',deadline:'2026-11-02'}],
    ['No event',{status:'submitted'}],
    ['Interview reply',{status:'interview',deadline:'2026-11-01',interview_at:'2026-12-11T10:00+08:00',interview_reply_by:'2026-12-09T12:00+08:00'}],
    ['Assessment date',{status:'assessment',deadline:'2026-12-09'}],
    ['Interview slot',{status:'interview',interview_at:'2026-12-09T09:00+08:00'}],
    ['Followup',{status:'waiting',follow_up_on:'2026-12-08'}],
    ['Offer',{status:'offer',deadline:'2026-12-12'}]
  ]){
    const result=await run(`request('/api/application',${JSON.stringify({company:'Schedule Sort Fixture',title,...fields})})`);
    scheduledFixtures.push(result.application);
  }
  await run('refresh()');run("statusFilter='';applicationTypeFilter='';search='Schedule Sort Fixture';applicationView='list';render()");
  const scheduleSort=byid('app-filter-sort');
  assert(nodes(scheduleSort).some(n=>n.value==='schedule-asc'));
  scheduleSort.value='schedule-asc';scheduleSort.handlers.change({target:scheduleSort});
  const scheduleRows=()=>nodes(byid('application-results')).filter(n=>n.id?.startsWith('application-row-')).map(n=>scheduledFixtures.find(a=>n.id==='application-row-'+a.id).title);
  assert.deepEqual(scheduleRows(),['Followup','Interview slot','Interview reply','Assessment date','Offer','No event','Waiting stale','Closed old']);
  const scheduledSource=await run("request('/api/state')");
  await click('看板');
  assert.deepEqual(scheduleRows().filter(t=>t.startsWith('Interview')),['Interview slot','Interview reply']);
  await click('列表');
  assert.deepEqual((await run("request('/api/state')")).applications,scheduledSource.applications);
  run("statusFilter='';search='';applicationSort='updated';applicationView='list';render()");
  // Moving between records must not silently discard text already in the editor.
  const [draftA,draftB]=scheduledFixtures;
  run("window.confirmCount=0;window.allowDiscard=false;window.confirm=()=>{window.confirmCount++;return window.allowDiscard;};search='Schedule Sort Fixture';render()");
  const openDraftRecord=async record=>nodes(byid('application-row-'+record.id)).find(n=>n.tagName==='button'&&n.textContent==='查看／修改').handlers.click();
  await openDraftRecord(draftA);
  assert.equal(byid('app-title').value,draftA.title);
  byid('app-next_action').value='Unsaved next action A';
  await openDraftRecord(draftA);
  assert.equal(byid('app-next_action').value,'Unsaved next action A');
  assert.equal(run('window.confirmCount'),0,'same record does not discard, reload or prompt');
  await openDraftRecord(draftB);
  assert.equal(run('window.confirmCount'),1);
  assert.equal(byid('app-title').value,draftA.title);
  assert.equal(byid('app-next_action').value,'Unsaved next action A');
  await click('+ 新增记录');
  assert.equal(run('window.confirmCount'),2);
  await click('切换到新增');
  assert.equal(run('window.confirmCount'),3);
  assert.equal(byid('app-next_action').value,'Unsaved next action A');
  await click('看板');
  await openDraftRecord(draftB);
  assert.equal(run('window.confirmCount'),4);
  assert.equal(byid('app-title').value,draftA.title);
  run('window.allowDiscard=true');
  await openDraftRecord(draftB);
  assert.equal(byid('app-title').value,draftB.title);
  assert.equal(document.activeElement.id,'app-company');
  await click('+ 新增记录');
  assert.equal(byid('app-title').value,'');
  assert.equal(run('window.confirmCount'),5,'clean editor does not prompt');
  byid('app-company').value='Unsaved new company';
  run('window.allowDiscard=false');
  await click('+ 新增记录');
  await openDraftRecord(draftB);
  assert.equal(run('window.confirmCount'),7);
  assert.equal(byid('app-company').value,'Unsaved new company');
  assert.deepEqual((await run("request('/api/state')")).applications,scheduledSource.applications);
  run("window.confirm=()=>true;currentEdit=null;statusFilter='';search='';applicationSort='updated';applicationView='list';render()");
  // Large synthetic ledger: the API returns all records, and older rows must remain reachable.
  for(let i=0;i<151;i++)await run(`request('/api/application',{company:'Pagination Fixture',title:'Synthetic pagination ${String(i).padStart(3,'0')}',requisition:'PAGE-${i}',status:'submitted'})`);
  await run('refresh()');run("setTab('tracking');render()");
  const pageSearch=byid('app-filter-search');
  pageSearch.value='Pagination Fixture';pageSearch.handlers.input({target:pageSearch});
  const pageResults=()=>byid('application-results');
  assert(pageResults().textContent.includes('匹配 151 条记录'));
  assert.equal(byid('app-facet-submitted').textContent,'已投递 151');
  assert(!pageResults().textContent.includes('Synthetic pagination 000'));
  await click('显示更多投递');
  assert(pageResults().textContent.includes('Synthetic pagination 000'),'oldest matching application is reachable');
  assert.equal(document.activeElement.tagName,'li','final batch should focus its first newly revealed application, not the list container');
  assert(document.activeElement.textContent.includes('Synthetic pagination 000'));
  assert.equal(document.activeElement.tabIndex,-1);
  assert(!nodes(pageResults()).some(n=>n.tagName==='button'&&n.textContent==='显示更多投递'));
  await click('看板');
  assert(pageResults().textContent.includes('Synthetic pagination 000'),'expanded view is retained on switching');
  const pageStatus=byid('app-filter-status');
  pageStatus.value='waiting';pageStatus.handlers.change({target:pageStatus});
  assert(pageResults().textContent.includes('匹配 0 条记录'));
  assert.equal(byid('app-facet-submitted').textContent,'已投递 151');
  assert.equal(byid('app-facet-waiting').attrs['aria-pressed'],'true');
  pageStatus.value='submitted';pageStatus.handlers.change({target:pageStatus});
  assert(!pageResults().textContent.includes('Synthetic pagination 000'),'changing filters resets the visible limit');
  await click('显示更多投递');
  assert(pageResults().textContent.includes('Synthetic pagination 000'),'board can load the remaining records');
  assert.equal(nodes(pageResults()).filter(n=>n.className==='board-item').length,151);
  assert.equal(document.activeElement.className,'board-item');
  assert(document.activeElement.textContent.includes('Synthetic pagination 000'));
  assert.equal(document.activeElement.tabIndex,-1);
  pageSearch.value='PAGE-0';pageSearch.handlers.input({target:pageSearch});
  assert(pageResults().textContent.includes('匹配 1 条记录'));
  assert(!nodes(pageResults()).some(n=>n.tagName==='button'&&n.textContent==='显示更多投递'));
  // A first expansion with another batch still hidden must focus the new row,
  // and the board must choose the first new item in column order, not API order.
  for(let i=151;i<301;i++)await run(`request('/api/application',{company:'Pagination Fixture',title:'Synthetic pagination ${String(i).padStart(3,'0')}',requisition:'PAGE-${i}',status:'submitted'})`);
  await run('refresh()');run("statusFilter='';search='Pagination Fixture';applicationLimit=150;applicationView='list';render()");
  const currentPageRows=()=>run("state.applications.filter(recordSearch(search))");
  const listed=currentPageRows();
  await click('显示更多投递');
  assert.equal(document.activeElement.id,'application-row-'+listed[150].id);
  assert(nodes(pageResults()).some(n=>n.id==='application-more'),'another batch remains available');
  await click('显示更多投递');
  assert.equal(document.activeElement.id,'application-row-'+listed[300].id);
  // Interleave statuses without changing record order, isolating board column ordering.
  run(`state.applications=state.applications.map(a=>a.id===${listed[152].id}?{...a,status:'saved'}:a);applicationLimit=150;applicationView='board';render()`);
  const boardHeading=status=>byid('board-title-'+status).textContent;
  assert(boardHeading('submitted').includes('300'),'column count must reflect all matching records');
  assert(boardHeading('submitted').includes('已显示 150'));
  assert(boardHeading('saved').includes('1'),'hidden-only column must reflect all matching records');
  assert(boardHeading('saved').includes('已显示 0'));
  assert(pageResults().textContent.includes('还有 1 条记录未展开'));
  const boardBatch=currentPageRows().slice(150,300);
  const firstInColumn=boardBatch.find(a=>a.status==='saved');
  assert(firstInColumn&&firstInColumn.id!==boardBatch[0].id);
  await click('显示更多投递');
  assert.equal(document.activeElement.id,'application-row-'+firstInColumn.id);
  assert(boardHeading('saved').includes('1'));
  assert(!boardHeading('saved').includes('已显示'));
  assert(boardHeading('submitted').includes('已显示 299'));
  assert.equal(document.activeElement.tabIndex,-1);
  await run('refresh()');
  // Large discovery result sets: both the main and the location-review lists remain reachable.
  for(const confirmed of [true,false]){
    for(let i=0;i<121;i++){
      const title='Discovery Pagination '+(confirmed?'Confirmed ':'Review ')+String(i).padStart(3,'0');
      const draft={company:'Fictional Discovery Pagination',title,requisition:(confirmed?'CONF-':'REVIEW-')+i,location:'Hong Kong',
        career_type:'intern',description:confirmed?'The internship is based in Hong Kong.':'',url:'https://example.invalid/pagination/'+encodeURIComponent(title)};
      await run(`request('/api/job',${JSON.stringify(draft)})`);
    }
  }
  await run('refresh()');run("jobSearch='';jobRoute='';setTab('discovery');render()");
  // Search the saved company/source catalogue without changing jobs or drafts.
  await run("request('/api/company',{name:'Fictional Harbor Labs',notes:'Research team',website:'https://example.invalid/harbor'})");
  await run("request('/api/company',{name:'Fictional Summit Labs',notes:'Operations team'})");
  await run("request('/api/source',{company:'Fictional Harbor Labs',provider:'greenhouse',board:'harborfixture'})");
  await run("request('/api/source',{company:'Fictional Summit Labs',provider:'lever',board:'summitfixture'})");
  await run('refresh()');
  byid('company-name').value='Unsaved company draft';
  const cf=byid('company-filter-search'), sf=byid('source-filter-search');
  cf.value='ｈａｒｂｏｒ research';cf.handlers.input({target:cf});
  assert(byid('company-results').textContent.includes('Fictional Harbor Labs'));
  assert(!byid('company-results').textContent.includes('Fictional Summit Labs'));
  assert(byid('source-results').textContent.includes('Fictional Summit Labs'));
  assert.equal(byid('company-name').value,'Unsaved company draft');
  sf.value='ｓｕｍｍｉｔ lever';sf.handlers.input({target:sf});
  assert(byid('source-results').textContent.includes('Fictional Summit Labs'));
  assert(!byid('source-results').textContent.includes('Fictional Harbor Labs'));
  cf.value='nonexistent';cf.handlers.input({target:cf});
  assert(byid('company-results').textContent.includes('没有匹配的公司'));
  cf.value='';cf.handlers.input({target:cf});
  assert(byid('company-results').textContent.includes('Fictional Summit Labs'));
  await run('refresh()');
  assert.equal(byid('source-filter-search').value,'ｓｕｍｍｉｔ lever');
  assert(!byid('source-results').textContent.includes('Fictional Harbor Labs'));
  // Unrelated refresh or tab navigation must not erase a draft or save it.
  function typeCatalogue(id,value,event='input'){
    const input=byid(id); const form=nodes(root).find(n=>n.tagName==='form'&&nodes(n).includes(input));
    input.value=value;form.handlers[event]?.({target:input});
  }
  const catalogueBefore=await run("request('/api/state')");
  typeCatalogue('company-name','Independent unsaved company');
  typeCatalogue('company-notes','  Keep exact draft spacing  ');
  typeCatalogue('source-company','Independent unsaved source');
  typeCatalogue('source-provider','ashby','change');
  typeCatalogue('source-board','fictional-draft-board');
  await run('refresh()');
  assert.equal(byid('company-name').value,'Independent unsaved company');
  assert.equal(byid('company-notes').value,'  Keep exact draft spacing  ');
  assert.equal(byid('source-company').value,'Independent unsaved source');
  assert.equal(byid('source-provider').value,'ashby');
  assert.equal(byid('source-board').value,'fictional-draft-board');
  run("setTab('dashboard');setTab('discovery')");
  assert.equal(byid('company-name').value,'Independent unsaved company');
  assert.equal(byid('source-board').value,'fictional-draft-board');
  const editCatalogue=async (holder,name)=>{
    const item=nodes(byid(holder)).find(n=>n.tagName==='li'&&n.textContent.includes(name));
    await nodes(item).find(n=>n.tagName==='button'&&n.textContent==='编辑').handlers.click();
  };
  await editCatalogue('company-results','Fictional Harbor Labs');
  assert.equal(byid('company-name').value,'Fictional Harbor Labs');
  typeCatalogue('company-notes','Unsaved Harbor edit');
  await editCatalogue('company-results','Fictional Summit Labs');
  assert.equal(byid('company-notes').value,'Operations team');
  await editCatalogue('company-results','Fictional Harbor Labs');
  assert.equal(byid('company-notes').value,'Unsaved Harbor edit');
  await click('取消编辑');
  assert.equal(byid('company-name').value,'Independent unsaved company');
  await editCatalogue('company-results','Fictional Harbor Labs');
  assert.equal(byid('company-notes').value,'Research team');
  await click('取消编辑');
  assert.deepEqual((await run("request('/api/state')")).companies,catalogueBefore.companies);
  assert.deepEqual((await run("request('/api/state')")).sources,catalogueBefore.sources);
  await click('清空公司草稿');
  assert.equal(byid('company-name').value,'');
  assert.equal(byid('source-board').value,'fictional-draft-board');
  // A failed save keeps its draft across server refresh; a successful save
  // clears only the submitted form, and trims the value only on storage.
  typeCatalogue('source-board','invalid board with spaces');
  await submit('source-board');
  await run('refresh()');
  assert.equal(byid('source-board').value,'invalid board with spaces');
  assert.deepEqual((await run("request('/api/state')")).sources,catalogueBefore.sources);
  typeCatalogue('company-name',' Fictional Draft Saved ');
  await submit('company-name');
  assert.equal(byid('company-name').value,'');
  assert.equal(byid('source-board').value,'invalid board with spaces');
  assert((await run("request('/api/state')")).companies.some(c=>c.name==='Fictional Draft Saved'));
  await click('清空来源草稿');
  assert.equal(byid('source-board').value,'');
  const stored=await run("request('/api/state')");
  assert(stored.companies.some(c=>c.name==='Fictional Harbor Labs'));
  assert(stored.sources.some(c=>c.board==='harborfixture'));
  // Another browser tab deletes and recreates the last source, reusing the row ID.
  const sourceApi=(path,payload)=>run(`request('${path}',${JSON.stringify(payload)})`);
  const sourceButton=async (name,label)=>{
    const item=nodes(byid('source-results')).find(n=>n.tagName==='li'&&n.textContent.includes(name));
    assert(item,name);
    await nodes(item).find(n=>n.tagName==='button'&&n.textContent===label).handlers.click();
  };
  run("sourceSearch='';sourceHealthFilter=''");
  const keepSource=(await sourceApi('/api/source',{provider:'demo',board:'keep-draft',company:'Synthetic other source'})).source;
  const sourcePayload={provider:'demo',board:'reused-draft',company:'Synthetic source before deletion'};
  const removedSource=(await sourceApi('/api/source',sourcePayload)).source;
  await run('refresh()');
  const oldInstance=(await run("request('/api/state')")).sources.find(s=>s.id===removedSource.id).source_instance;
  await sourceButton(sourcePayload.company,'编辑');
  typeCatalogue('source-company','Obsolete draft must never rename replacement');
  await sourceButton('Synthetic other source','编辑');
  typeCatalogue('source-company','Other source draft remains');
  await sourceApi('/api/source/delete',{id:removedSource.id});
  const replacement=(await sourceApi('/api/source',{...sourcePayload,company:'Synthetic replacement source'})).source;
  assert.equal(replacement.id,removedSource.id);
  const beforeStaleCheck=await run("request('/api/state')");
  await sourceButton(sourcePayload.company,'检查');
  const afterStaleCheck=await run("request('/api/state')");
  assert.equal(afterStaleCheck.jobs.filter(j=>j.board_id===replacement.id).length,0,'stale check must not initialize the replacement source');
  assert.match(byid('errors').textContent,/已删除或重建.*未检查/);
  assert.deepEqual(afterStaleCheck.sources,beforeStaleCheck.sources);
  assert.deepEqual(afterStaleCheck.jobs,beforeStaleCheck.jobs);
  assert.deepEqual(afterStaleCheck.notifications,beforeStaleCheck.notifications);
  assert.equal(byid('source-company').value,'Other source draft remains');
  await sourceApi('/api/source/check',{id:replacement.id});
  const replacementEntry=(await run("request('/api/state')")).sources.find(s=>s.id===replacement.id);
  assert(oldInstance);assert(replacementEntry.source_instance);
  assert.notEqual(replacementEntry.source_instance,oldInstance);
  await assert.rejects(sourceApi('/api/source',{...sourcePayload,id:removedSource.id,expected_instance:oldInstance}),/已删除或重建/);
  await assert.rejects(sourceApi('/api/source/delete',{id:removedSource.id,expected_instance:oldInstance}),/已删除或重建/);
  await sourceButton('Synthetic other source','检查');
  await sourceButton('Synthetic replacement source','编辑');
  assert.equal(byid('source-company').value,'Synthetic replacement source');
  typeCatalogue('source-company','Confirmed replacement label');
  await submit('source-company');
  const afterReplacement=await run("request('/api/state')");
  assert.equal(afterReplacement.sources.find(s=>s.id===replacement.id).company,'Confirmed replacement label');
  const associated=afterReplacement.jobs.filter(j=>j.board_id===replacement.id);
  assert.equal(associated.length,2);
  assert(associated.every(j=>j.company==='Confirmed replacement label'));
  await sourceButton('Confirmed replacement label','暂停检查');
  const pausedSource=byid('source-results');
  assert(pausedSource.textContent.includes('已暂停'));
  const pausedRow=nodes(pausedSource).find(n=>n.tagName==='li'&&n.textContent.includes('Confirmed replacement label'));
  assert(!nodes(pausedRow).some(n=>n.tagName==='button'&&n.textContent==='检查'));
  assert.equal((await run("request('/api/state')")).sources.find(s=>s.id===replacement.id).enabled,0);
  assert.equal(run(`state.jobs.filter(j=>j.board_id===${replacement.id}).length`),2);
  await run('refresh()');
  await sourceButton('Confirmed replacement label','恢复检查');
  assert.equal((await run("request('/api/state')")).sources.find(s=>s.id===replacement.id).enabled,1);
  await sourceButton('Confirmed replacement label','检查');
  assert.equal((await run("request('/api/state')")).jobs.filter(j=>j.board_id===replacement.id).length,3);
  await sourceButton('Synthetic other source','编辑');
  assert.equal(byid('source-company').value,'Other source draft remains');
  await click('取消编辑');
  const sourceFilterControl=()=>byid('job-filter-source');
  const chooseJobSource=value=>{const select=sourceFilterControl();select.value=value;select.handlers.change({target:select});};
  const optionForBoard=board=>nodes(sourceFilterControl()).find(n=>n.tagName==='option'&&n.textContent.includes(board));
  const replacementOption=optionForBoard(replacement.board);
  assert(replacementOption?.textContent.includes('Confirmed replacement label'));
  assert(optionForBoard(keepSource.board));
  searchJobs('Confirmed replacement label');
  const beforeSourceFilter=await run("request('/api/state')");
  chooseJobSource(replacementOption.value);
  assert(byid('job-results').textContent.includes('匹配 2 个岗位'));
  chooseJobSource(optionForBoard(keepSource.board).value);
  assert(byid('job-results').textContent.includes('匹配 0 个岗位'));
  chooseJobSource('manual');
  searchJobs('Fictional Deadline Sort nonexistent');
  assert(byid('job-results').textContent.includes('匹配 0 个岗位'));
  searchJobs('Fixture-location'); // previously created manual or extension imports
  assert(byid('job-results').textContent.includes('匹配 5 个岗位'));
  await run('refresh()');
  assert.equal(sourceFilterControl().value,'manual');
  assert.deepEqual((await run("request('/api/state')")).jobs,beforeSourceFilter.jobs);
  chooseJobSource(replacementOption.value);
  // A real reload starts a new JS document, not just an API refresh.
  const reloadCatalogue=async(storage=tabStorage)=>{
    run=init({hash:'#discovery',storage});await run('refresh()');
  };
  await reloadCatalogue();
  assert.equal(sourceFilterControl().value,replacementOption.value,'same-tab reload must keep the live source selected');
  assert.match(byid('job-results').textContent,/匹配 2 个岗位/);
  await sourceApi('/api/source/delete',{id:replacement.id});
  const secondReplacement=(await sourceApi('/api/source',{...sourcePayload,company:'Another replacement source'})).source;
  assert.equal(secondReplacement.id,replacement.id);
  await sourceApi('/api/source/check',{id:secondReplacement.id});
  const beforeReloadState=await run("request('/api/state')");
  await run('refresh()');
  searchJobs('Another replacement source');
  assert(byid('job-results').textContent.includes('匹配 0 个岗位'),'stale selection must not match a recreated source');
  assert.match(nodes(sourceFilterControl()).find(n=>n.value===replacementOption.value).textContent,/原选来源已不存在/);
  await reloadCatalogue();
  assert.equal(sourceFilterControl().value,replacementOption.value,'same-tab reload must keep the stale source identity');
  assert.match(byid('job-results').textContent,/匹配 0 个岗位/);
  assert.match(nodes(sourceFilterControl()).find(n=>n.value===replacementOption.value).textContent,/原选来源已不存在/);
  await reloadCatalogue(makeTabStorage());
  assert.equal(sourceFilterControl().value,'','a separate tab starts without a selected source');
  await reloadCatalogue();
  assert.equal(sourceFilterControl().value,replacementOption.value);
  chooseJobSource(optionForBoard(secondReplacement.board).value);
  assert(byid('job-results').textContent.includes('匹配 2 个岗位'));
  await click('恢复默认筛选');
  assert.equal(sourceFilterControl().value,'');
  await reloadCatalogue();
  assert.equal(sourceFilterControl().value,'','reset stays cleared after a reload');
  searchJobs('Another replacement source');
  assert.match(byid('job-results').textContent,/匹配 2 个岗位/);
  chooseJobSource('manual');
  await reloadCatalogue();
  assert.equal(sourceFilterControl().value,'manual','same-tab reload must keep the manual source group');
  await click('恢复默认筛选');
  const afterReloadState=await run("request('/api/state')");
  for(const key of ['sources','jobs','applications'])assert.deepEqual(afterReloadState[key],beforeReloadState[key]);
  console.log('CATALOGUE SOURCE RELOAD PASS: live and retired source identities, independent tab, manual group and persistent reset.');
  await sourceApi('/api/source/delete',{id:secondReplacement.id});
  await sourceApi('/api/source/delete',{id:keepSource.id});
  await run('refresh()');
  // Reproduce source triage with simulated last-check metadata, never contacting real boards.
  run(`state.sources=state.sources.map(s=>s.board==='harborfixture'?{...s,last_checked:'2026-12-10T09:00+08:00',last_error:'模拟部分返回，须核对'}:s.board==='summitfixture'?{...s,last_checked:'2026-12-10T09:00+08:00',last_error:''}:s);sourceSearch='Fictional Labs';render()`);
  const sourceHealth=byid('source-filter-health');
  const chooseHealth=value=>{sourceHealth.value=value;sourceHealth.handlers.change({target:sourceHealth});};
  byid('source-company').value='Unsaved source draft';
  const healthLabels=()=>nodes(sourceHealth).filter(n=>n.tagName==='option').map(n=>n.textContent);
  assert(healthLabels().includes('需核对（1）'));
  assert(healthLabels().includes('上次未报错（1）'));
  chooseHealth('attention');
  assert(byid('source-results').textContent.includes('Fictional Harbor Labs'));
  assert(!byid('source-results').textContent.includes('Fictional Summit Labs'));
  assert(byid('source-results').textContent.includes('模拟部分返回，须核对'));
  assert.equal(byid('source-company').value,'Unsaved source draft');
  chooseHealth('ok');
  assert(byid('source-results').textContent.includes('Fictional Summit Labs'));
  assert(!byid('source-results').textContent.includes('Fictional Harbor Labs'));
  chooseHealth('unchecked');
  assert(!byid('source-results').textContent.includes('Fictional Harbor Labs'));
  assert(!byid('source-results').textContent.includes('Fictional Summit Labs'));
  chooseHealth('attention');
  await run('refresh()');
  assert.equal(byid('source-filter-health').value,'attention');
  assert.deepEqual((await run("request('/api/state')")).sources,stored.sources);
  const freshSourceSearch=byid('source-filter-search');
  freshSourceSearch.value='Fictional Labs';freshSourceSearch.handlers.input({target:freshSourceSearch});
  const currentHealth=byid('source-filter-health');currentHealth.value='unchecked';currentHealth.handlers.change({target:currentHealth});
  assert(byid('source-results').textContent.includes('Fictional Harbor Labs'));
  assert(byid('source-results').textContent.includes('Fictional Summit Labs'));
  currentHealth.value='';currentHealth.handlers.change({target:currentHealth});

  searchJobs('Discovery Pagination');
  const paginationRoute=byid('job-filter-route');paginationRoute.value='hk';paginationRoute.handlers.change({target:paginationRoute});
  const jobResults=()=>byid('job-results');
  const jobList=()=>byid('job-result-list');
  const reviewResults=()=>jobList().children.find(n=>n.tagName==='section');
  const confirmedResults=()=>[jobResults().children[0],...jobList().children.filter(n=>n!==reviewResults())].map(n=>n.textContent||'').join('');
  const visibleJobs=target=>nodes(target).filter(n=>n.className==='row'&&n.children?.some(c=>c.className==='row-actions'));
  const assertNewlyRevealedFocus=(target,previous,title)=>{
    const visible=visibleJobs(target);
    const firstAdded=visible[previous];
    assert(firstAdded,'first newly revealed row exists');
    if(title)assert(firstAdded.textContent.includes(title),'correct newly revealed row');
    assert(document.activeElement===firstAdded,'focus moves to first newly revealed row, not moved button or list container');
    assert.equal(firstAdded.tabIndex,-1,'focus anchor is programmatic only; keyboard continues to its children');
    // The row is focused just before its descendants in sequential focus order.
    const focusable=nodes(firstAdded).slice(1).find(n=>['summary','a','button','input','select','textarea'].includes(n.tagName)&&!n.disabled);
    assert.equal(focusable?.tagName,'summary');
    assert.equal(focusable?.textContent,'地点证据与来源','the next natural Tab target belongs to the first new result');
  };
  const sortRows=[];
  for(const [name,deadline,confirmed] of [
    ['Late','2026-12-15',true],['Unknown','',true],['Early exact','2026-12-10T03:00Z',true],
    ['Early day','2026-12-10',true],['Early later','2026-12-10T12:00+08:00',true],
    ['Review late','2026-12-15',false],['Review early','2026-12-10',false]
  ]){
    const job=(await run(`request('/api/job',${JSON.stringify({company:'Fictional Deadline Sort',title:name,deadline,career_type:'intern',location:'Hong Kong',description:confirmed?'The internship is based in Hong Kong.':'',url:'https://example.invalid/sort/'+encodeURIComponent(name)})})`)).job;
    sortRows.push(job);
  }
  await run('refresh()');
  searchJobs('Fictional Deadline Sort');
  const jobSort=byid('job-filter-sort');
  const chooseJobSort=value=>{jobSort.value=value;jobSort.handlers.change({target:jobSort});};
  const orderedTitles=target=>visibleJobs(target).map(row=>nodes(row).find(n=>n.tagName==='strong').textContent);
  chooseJobSort('deadline-asc');
  assert.deepEqual(orderedTitles(jobList().children.find(n=>n.tagName==='ul')),['Early exact','Early later','Early day','Late','Unknown']);
  assert.deepEqual(orderedTitles(reviewResults()),['Review early','Review late']);
  chooseJobSort('');
  assert.deepEqual(orderedTitles(jobList().children.find(n=>n.tagName==='ul')),['Early later','Early day','Early exact','Unknown','Late']);
  searchJobs('Discovery Pagination');
  assert(confirmedResults().includes('121 个岗位'));
  assert(reviewResults().textContent.includes('121 个'));
  const paginationStatus=byid('job-result-status');
  assert.match(paginationStatus.textContent,/121 个岗位 · 已显示 120 个.*地点待复核 121 个（已显示 120 个）/);
  assert(!confirmedResults().includes('Discovery Pagination Confirmed 000'));
  assert(!reviewResults().textContent.includes('Discovery Pagination Review 000'));
  await click('显示更多岗位');
  assert(confirmedResults().includes('Discovery Pagination Confirmed 000'));
  assert.equal(byid('job-result-status'),paginationStatus);
  assert.equal(paginationStatus.textContent,'正文支持香港实地实习 121 个岗位 · 地点待复核 121 个（已显示 120 个）');
  assertNewlyRevealedFocus(jobList().children.find(n=>n.tagName==='ul'),120,'Discovery Pagination Confirmed 000');
  assert(!reviewResults().textContent.includes('Discovery Pagination Review 000'),'review list remains independently paginated');
  await click('显示更多待复核岗位');
  assert(reviewResults().textContent.includes('Discovery Pagination Review 000'));
  assertNewlyRevealedFocus(reviewResults(),120,'Discovery Pagination Review 000');
  assert(!nodes(jobResults()).some(n=>n.tagName==='button'&&n.textContent.startsWith('显示更多')));
  chooseJobSort('deadline-asc');
  assert.equal(visibleJobs(jobList().children.find(n=>n.tagName==='ul')).length,120);
  assert.equal(visibleJobs(reviewResults()).length,120);
  chooseJobSort('');
  await click('显示更多岗位');await click('显示更多待复核岗位');
  await run('refresh()');
  assert(confirmedResults().includes('Discovery Pagination Confirmed 000'),'refresh retains expanded results');
  assert(reviewResults().textContent.includes('Discovery Pagination Review 000'));
  searchJobs('Discovery Pagination CONF-0');
  assert(jobResults().textContent.includes('Discovery Pagination Confirmed 000'));
  assert(!reviewResults());
  searchJobs('Discovery Pagination');
  assert(!confirmedResults().includes('Discovery Pagination Confirmed 000'),'search reset restores initial page');
  assert(!reviewResults().textContent.includes('Discovery Pagination Review 000'));
  await click('显示更多待复核岗位');
  const lastReviewRow=nodes(reviewResults()).find(n=>n.className==='row'&&n.textContent.includes('Discovery Pagination Review 000'));
  await nodes(lastReviewRow).find(n=>n.tagName==='button'&&n.textContent==='存到投递台账').handlers.click();
  const savedReview=(await run("request('/api/state')")).applications.find(a=>a.requisition==='REVIEW-0');
  assert.equal(savedReview.title,'Discovery Pagination Review 000');
  setCatalogueLinkFilter('linked');
  assert.equal(byid('job-result-status').textContent,'正文支持香港实地实习 0 个岗位 · 地点待复核 1 个');
  assert(reviewResults().textContent.includes('地点待复核（不计入香港实地实习）：1 个'));
  assert(reviewResults().textContent.includes('Discovery Pagination Review 000'));
  await run('refresh()');
  assert.equal(byid('job-filter-linked').value,'linked');
  assert.equal(byid('job-filter-route').value,'hk');
  setCatalogueLinkFilter('unlinked');
  assert(reviewResults().textContent.includes('地点待复核（不计入香港实地实习）：120 个'));
  assert(!reviewResults().textContent.includes('Discovery Pagination Review 000'));
  setCatalogueLinkFilter('');

  const allRegions=byid('job-filter-route');allRegions.value='';allRegions.handlers.change({target:allRegions});
  assert(jobResults().textContent.includes('匹配 242 个岗位'));
  assert(!jobResults().textContent.includes('Discovery Pagination Confirmed 000'),'changing route restores first page');
  await click('显示更多岗位');
  assertNewlyRevealedFocus(jobResults(),120);
  assert(nodes(jobResults()).some(n=>n.tagName==='button'&&n.textContent==='显示更多岗位'),'more button remains for a third page');
  await click('显示更多岗位');
  assertNewlyRevealedFocus(jobResults(),240);
  assert(jobResults().textContent.includes('Discovery Pagination Confirmed 000'),'all-regions list can expand beyond two pages');
  assert.equal(nodes(jobResults()).filter(n=>n.tagName==='button'&&n.textContent==='存到投递台账').length,241);
  assert.equal(nodes(jobResults()).filter(n=>n.tagName==='button'&&n.textContent==='查看投递记录').length,1);
  const openFilter=nodes(byid('content')).find(n=>n.tagName==='input'&&n.type==='checkbox');
  openFilter.checked=false;openFilter.handlers.change();
  assert(!jobResults().textContent.includes('Discovery Pagination Confirmed 000'),'open-only toggle restores first page');
  console.log('DISCOVERY PAGINATION PASS: both lists show older jobs independently, refresh persists expanded results, search resets limits, older review row saves to SQLite.');
  // Exercise the real local API and editor, not just a mocked queue.
  const follow=(await run("request('/api/application',{company:'Fictional Follow-Up',title:'Personal reminder',requisition:'FOLLOW-UI',status:'waiting',deadline:'2030-12-15'})")).application;
  await run('refresh()');
  run(`goTrack(state.applications.find(a=>a.id===${follow.id}))`);
  byid('app-follow_up_on').value='2020-01-01';
  await submit('app-follow_up_on');
  run("setTab('dashboard')");
  assert(text().includes('跟进提醒'));
  assert(text().includes('Fictional Follow-Up'));
  run(`goTrack(state.applications.find(a=>a.id===${follow.id}))`);
  assert.equal(byid('app-follow_up_on').value,'2020-01-01');
  const followLink=nodes(byid('editor-calendar')).find(n=>n.tagName==='a'&&n.href?.endsWith('/api/calendar?id='+follow.id));
  assert(followLink,'personal follow-up has an individual calendar link');
  const followIcs=await (await fetch(followLink.href)).text();
  assert(followIcs.includes('DTSTART;VALUE=DATE:20200101'));
  assert(followIcs.includes('个人跟进'));
  assert(!followIcs.includes('20301215'),'old employer deadline is not exported as follow-up');

  byid('app-follow_up_on').value='';
  await submit('app-follow_up_on');
  assert.equal(run(`state.applications.find(a=>a.id===${follow.id}).deadline`),'2030-12-15');
  assert(!run(`state.today.some(a=>a.id===${follow.id})`));
  assert(!nodes(byid('editor-calendar')).some(n=>n.tagName==='a'&&n.href?.endsWith('/api/calendar?id='+follow.id)));
  const parallel=(await run("request('/api/application',{company:'Fictional two tabs',title:'First title',status:'interview',interview_reply_by:'2026-12-09'})")).application;
  const editParallel=async()=>{
    await run('refresh()');run(`goTrack(state.applications.find(a=>a.id===${parallel.id}))`);
  };
  const parallelRow=async()=> (await run("request('/api/state')")).applications.find(a=>a.id===parallel.id);
  const saveElsewhere=fields=>run(`request('/api/application',${JSON.stringify({id:parallel.id,...fields})})`);
  await editParallel();
  byid('app-next_action').value='Prepare synthetic notes';
  await saveElsewhere({title:'Second tab title',interview_reply_by:'2026-12-10'});
  await submit('app-next_action');
  const combined=await parallelRow();
  assert.equal(combined.title,'Second tab title');
  assert.equal(combined.interview_reply_by,'2026-12-10');
  assert.equal(combined.next_action,'Prepare synthetic notes');
  byid('app-title').value='My unsubmitted title';
  await saveElsewhere({title:'Newest title'});
  await submit('app-title');
  assert(byid('errors').textContent.includes('未覆盖新内容'));
  assert.equal(byid('app-title').value,'My unsubmitted title');
  assert.equal((await parallelRow()).title,'Newest title');
  await editParallel();
  await submit('app-title');
  assert(byid('status').textContent.includes('没有需要保存'));
  console.log('CONCURRENT APP EDITOR PASS: unrelated updates survive, competing updates are blocked without discarding the current draft.');
  console.log('UI+HTTP smoke passed: tabs, demo baseline and notification, filter/save, create, preview only until explicit confirmation, history, profile, resume label, draft review and fragment removal, board status change, actual calendar download, safe URL rejection.');
}
try{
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
  run=init();
  await main();
  // Recreate the whole JS VM to simulate a document reload, retaining only
  // this browser tab's sessionStorage and URL; HTTP and SQLite stay real.
  const fixture={company:'Fictional Reload',title:'Same role',requisition:'RELOAD-X',location:'Hong Kong',career_type:'intern'};
  const first=(await run(`request('/api/job',${JSON.stringify({...fixture,url:'https://example.invalid/reload/a'})})`)).job;
  await run(`request('/api/job',${JSON.stringify({...fixture,url:'https://example.invalid/reload/b'})})`);
  await run(`request('/api/job/save',{id:${first.id}})`);
  const getResults=()=>byid('job-results').textContent;
  const searchReload=()=>{const q=byid('job-filter-search');q.value='Fictional Reload';q.handlers.input({target:q});};
  const checkReload=async(value,count)=>{
    const filter=byid('job-filter-linked');filter.value=value;filter.handlers.change({target:filter});
    assert(getResults().includes('匹配 '+count+' 个岗位'));
    run=init({hash:'#discovery'});await run('refresh()');
    assert.equal(byid('job-filter-linked').value,value,'same-tab reload must preserve selection');
    searchReload();assert(getResults().includes('匹配 '+count+' 个岗位'));
  };
  run=init({hash:'#discovery'});await run('refresh()');searchReload();
  await checkReload('linked',1);
  await checkReload('unlinked',1);
  await checkReload('',2);
  // Reset the catalogue after a combination of filters, without losing sort or form input.
  const linked=byid('job-filter-linked');linked.value='linked';linked.handlers.change({target:linked});
  const route=byid('job-filter-route');route.value='graduate';route.handlers.change({target:route});
  const sort=byid('job-filter-sort');sort.value='deadline-asc';sort.handlers.change({target:sort});
  const only=nodes(root).find(n=>n.tagName==='input'&&n.type==='checkbox');assert(only);only.checked=false;only.handlers.change({target:only});
  byid('manual-job').open=true;
  byid('job-title').value='Unsaved fictional job';
  run('jobLimit=240;jobReviewLimit=240');
  const beforeReset=await run("request('/api/state')");
  assert(getResults().includes('匹配 0 个岗位'));
  await click('恢复默认筛选');
  assert.equal(byid('job-filter-search').value,'');
  assert.equal(byid('job-filter-route').value,'');
  assert.equal(byid('job-filter-linked').value,'');
  assert.equal(only.checked,true);
  assert.equal(byid('job-filter-sort').value,'deadline-asc');
  assert.equal(byid('job-title').value,'Unsaved fictional job');
  assert.equal(byid('manual-job').open,true);
  assert.equal(document.activeElement,byid('job-filter-search'));
  assert.equal(tabStorage.getItem('jobwork.catalogue.link-filter'),null);
  assert.equal(run('jobLimit'),120);
  assert.equal(run('jobReviewLimit'),120);
  const afterReset=await run("request('/api/state')");
  assert.deepEqual(afterReset.jobs,beforeReset.jobs);
  assert.deepEqual(afterReset.applications,beforeReset.applications);
  searchReload();assert(getResults().includes('匹配 2 个岗位'));
  run=init({hash:'#discovery'});await run('refresh()');
  assert.equal(byid('job-filter-linked').value,'');

  // An unrelated refresh/tab switch should not discard manually entered job fields.
  const fillManual=(key,value)=>{
    const input=byid('job-'+key);
    input.value=value;
    const form=nodes(byid('manual-job')).find(n=>n.tagName==='form');
    form.handlers.input?.({target:input});
  };
  const beforeManual=await run("request('/api/state')");
  byid('manual-job').open=true;
  fillManual('company','Fictional draft company');
  fillManual('title','Unsubmitted role');
  fillManual('description','  First line\nSecond line  ');
  fillManual('career_type','intern');
  run("setTab('dashboard');setTab('discovery')");
  assert.equal(byid('job-company').value,'Fictional draft company');
  assert.equal(byid('job-title').value,'Unsubmitted role');
  assert.equal(byid('job-description').value,'  First line\nSecond line  ');
  assert.equal(byid('job-career_type').value,'intern');
  assert(byid('manual-job').open);
  await run('refresh()');
  assert.equal(byid('job-title').value,'Unsubmitted role');
  assert.deepEqual((await run("request('/api/state')")).jobs,beforeManual.jobs);
  // New imported capture remains separate from the unsubmitted manual draft.
  const capture={company:'Fictional Captured',title:'Imported role',career_type:'intern',url:'https://example.invalid/draft/import'};
  run(`location.hash='#discovery?capture='+encodeURIComponent(${JSON.stringify(JSON.stringify(capture))});window.handlers.hashchange()`);
  assert.equal(byid('job-title').value,'Imported role');
  await click('放弃草稿');
  assert.equal(byid('job-title').value,'Unsubmitted role');
  await click('清空手动草稿');
  assert.equal(byid('job-company').value,'');
  assert.equal(byid('job-title').value,'');
  assert.deepEqual((await run("request('/api/state')")).jobs,beforeManual.jobs);
  fillManual('company','Fictional Manual Save');fillManual('title','Saved role');
  await submit('job-company');
  assert.equal(byid('job-title').value,'Saved role','invalid missing URL leaves draft intact');
  assert(byid('errors').textContent.includes('HTTPS'));
  await run('refresh()');
  assert.equal(byid('job-title').value,'Saved role');
  fillManual('url','https://example.invalid/draft/manual-save');
  await submit('job-company');
  assert.equal(byid('job-title').value,'');
  assert.equal((await run("request('/api/state')")).jobs.filter(j=>j.company==='Fictional Manual Save').length,1);
  const stateAfterReload=await run("request('/api/state')");
  assert.equal(stateAfterReload.applications.filter(a=>a.company==='Fictional Reload').length,1);
  const otherTab=makeTabStorage();
  run=init({hash:'#discovery',storage:otherTab});await run('refresh()');
  assert.equal(byid('job-filter-linked').value,'');
  otherTab.setItem('jobwork.catalogue.link-filter','invalid');
  otherTab.setItem('jobwork.catalogue.source-filter','6');
  run=init({hash:'#discovery',storage:otherTab});await run('refresh()');
  assert.equal(byid('job-filter-linked').value,'');
  assert.equal(byid('job-filter-source').value,'','a stored number alone is not a source identity');
  run=init({hash:'#discovery',storage:{getItem:()=>{throw new Error('blocked');},setItem:()=>{throw new Error('blocked');},removeItem:()=>{throw new Error('blocked');}}});
  await run('refresh()');searchReload();
  assert.equal(byid('job-filter-linked').value,'');
  const blockedFilter=byid('job-filter-linked');blockedFilter.value='linked';blockedFilter.handlers.change({target:blockedFilter});
  assert(getResults().includes('匹配 1 个岗位'));
  const blockedSource=byid('job-filter-source');blockedSource.value='manual';blockedSource.handlers.change({target:blockedSource});
  assert(getResults().includes('匹配 1 个岗位'));
  await click('恢复默认筛选');searchReload();
  assert.equal(byid('job-filter-source').value,'');
  assert(getResults().includes('匹配 2 个岗位'),'reset works with blocked session storage');
  console.log('CATALOGUE RESET PASS: combined filters reset, sort and unsaved entry preserved, no writes, reload and blocked storage.');
  console.log('CATALOGUE RELOAD PASS: linked/unlinked/all selections restored across fresh JS contexts; storage-disabled mode stays usable.');

  // Switching the only dated record into or out of an active stage in the
  // board must update bulk downloads without discarding the full editor.
  for(const id of run('state.applications.filter(hasCalendarDates).map(a=>a.id)')){
    await run(`request('/api/application',{id:${id},status:'closed'})`);
  }
  const soloCalendar=(await run("request('/api/application',{company:'Fictional Solo Calendar',title:'Practice Role',status:'waiting',interview_at:'2027-02-03T10:00+08:00'})")).application;
  await run('refresh()');
  run(`currentEdit=${soloCalendar.id};applicationView='board';setTab('tracking')`);
  const bulkLink=()=>nodes(root).find(n=>n.tagName==='a'&&n.href?.endsWith('/api/calendar/all'));
  const calendarEditor=byid('app-title');
  calendarEditor.value='Unsaved title stays';
  const boardCalendarStage=async value=>{
    const select=byid('board-'+soloCalendar.id+'-status');
    select.value=value;select.handlers.change();
    const card=byid('application-row-'+soloCalendar.id);
    await nodes(card).find(n=>n.tagName==='button'&&n.textContent==='保存状态').handlers.click();
  };
  assert(!bulkLink(),'waiting with no follow-up has no exportable dates');
  await boardCalendarStage('interview');
  assert(bulkLink(),'first scheduled interview makes bulk export available without reloading');
  const sameBulkLink=bulkLink();
  const exported=await fetch(sameBulkLink.href);
  assert.equal(exported.status,200);
  assert.match(await exported.text(),/DTSTART:20270203T020000Z/);
  const calendarSearch=byid('app-filter-search');
  calendarSearch.value='Not a matching record';calendarSearch.handlers.input({target:calendarSearch});
  assert.equal(bulkLink(),sameBulkLink,'the bulk link is unaffected by matching results');
  calendarSearch.value='';calendarSearch.handlers.input({target:calendarSearch});
  await boardCalendarStage('waiting');
  assert(!bulkLink(),'bulk link is removed when there are no longer any calendar events');
  assert.equal(byid('app-title'),calendarEditor);
  assert.equal(calendarEditor.value,'Unsaved title stays');
  assert.equal(await (await fetch(host+'/api/calendar/all')).status,400);
  console.log('BULK CALENDAR BOARD PASS: available after first dated state, hidden after last, independent of filters, editor preserved.');
  // Delivery reports disclose the detected identity but allow only an
  // explicitly confirmed existing application/history, never a status edit.
  const deliveryA=(await run("request('/api/application',{company:'Fictional Report UI',title:'Software Intern',requisition:'HK-A',status:'interview',submitted_at:'2026-12-01T09:00+08:00',interview_at:'2027-02-04T10:00+08:00'})")).application;
  const deliveryB=(await run("request('/api/application',{company:'Fictional Report UI',title:'Software Intern',requisition:'HK-B',status:'submitted',submitted_at:'2026-12-01T09:00+08:00'})")).application;
  await run('refresh()');
  const dsn=Buffer.from([
    'From: system@example.invalid','Subject: Delivery report','Date: Sat, 19 Dec 2026 10:08:00 +0000',
    'MIME-Version: 1.0','Content-Type: multipart/report; report-type=delivery-status; boundary=dsn','',
    '--dsn','Content-Type: text/plain','','Company: Fictional Report UI','Role: Software Intern',
    'Job ID: HK-A','Delivery was unsuccessful.','--dsn','Content-Type: message/delivery-status','',
    'Reporting-MTA: dns; example.invalid','','Final-Recipient: rfc822; hiring@example.invalid',
    'Action: failed','Status: 5.1.1','','--dsn--',''
  ].join('\r\n')).toString('base64');
  const beforeReport=await run("request('/api/state')");
  const readReport=()=>run(`request('/api/notice/preview',{eml_base64:${JSON.stringify(dsn)}})`);
  const prepareReport=async()=>run(`renderPreview(${JSON.stringify(await readReport())})`);
  const report=await prepareReport();
  assert.match(report.querySelector('h3').textContent,/投递状态报告/);
  assert.match(report.textContent,/HK-A/);
  assert.match(report.textContent,/不会新建岗位、修改当前状态或日程/);
  const reportForm=report.querySelector('form');
  assert.equal(reportForm.elements.target.value,'');
  assert(!nodes(reportForm.elements.target).some(o=>o.value==='__new'));
  for(const field of ['status','deadline','interview_at','interview_reply_by','next_action'])assert.equal(reportForm.elements[field],undefined);
  const sendReport=async f=>{
    f.handlers.submit({preventDefault(){}});
    for(let i=0;i<100;i++){if(!run('pendingActions'))return;await new Promise(r=>setTimeout(r,15));}
    throw Error('report form timeout');
  };
  await sendReport(reportForm);
  assert.match(byid('errors').textContent,/请选择已有投递/);
  reportForm.elements.target.value=String(deliveryA.id);
  reportForm.elements.target.handlers.change();
  assert.match(report.querySelector('#review-selected-target').textContent,/HK-A/);
  await sendReport(reportForm);
  assert.match(byid('errors').textContent,/勾选已复核/);
  assert.deepEqual((await run("request('/api/state')")).applications,beforeReport.applications);
  reportForm.elements.review_confirmed.checked=true;
  await sendReport(reportForm);
  assert.match(byid('status').textContent,/已留存/);
  const historyA=()=>run(`request('/api/history?id=${deliveryA.id}')`);
  const historyB=()=>run(`request('/api/history?id=${deliveryB.id}')`);
  const countResult=r=>Array.isArray(r)?r.length:r.history.length;
  assert.equal(countResult(await historyA()),1);
  assert.equal(countResult(await historyB()),0);
  const afterReport=await run("request('/api/state')");
  assert.deepEqual(afterReport.applications,beforeReport.applications);
  assert.deepEqual(afterReport.today,beforeReport.today);
  assert.deepEqual(afterReport.notifications,beforeReport.notifications);
  const again=await prepareReport(), againForm=again.querySelector('form');
  againForm.elements.target.value=String(deliveryA.id);againForm.elements.review_confirmed.checked=true;
  await sendReport(againForm);assert.match(byid('status').textContent,/没有重复写入/);
  assert.equal(countResult(await historyA()),1);
  assert.equal(countResult(await historyB()),0);
  console.log('DELIVERY REPORT PASS: manual existing target and review, no status/date/new-record controls, history only and no duplicate.');
}finally{
  server.kill();
  await exited;
  fs.rmSync(temp,{recursive:true,force:true});
}
