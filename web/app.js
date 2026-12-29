'use strict';

const qs = (s, root=document) => root.querySelector(s);
const content = qs('#content');
const errorBox = qs('#errors');
const statusBox = qs('#status');
const statusLabels = {saved:'待投递', submitted:'已投递', waiting:'待反馈', assessment:'笔试／网测', interview:'面试', offer:'Offer', closed:'流程终止'};
const typeLabels = {intern:'实习', graduate:'校招', other:'其他／待核实'};
const providerLabels = {greenhouse:'Greenhouse', greenhouse_eu:'Greenhouse 欧洲', lever:'Lever', lever_eu:'Lever 欧洲', ashby:'Ashby', smartrecruiters:'SmartRecruiters', demo:'演示数据'};
const emptyState = () => ({applications:[],companies:[],sources:[],jobs:[],notifications:[],today:[],profile:{}});
let pendingActions=0, pollActive=false, desktopAlerts=false;
let captureDraft=null, manualJobDraft=null, applicationView='list', applicationSort='updated';
let companySearch='', sourceSearch='', submittedFrom='', submittedTo='', submissionDateMode='';
const applicationPageSize=150;
let applicationLimit=applicationPageSize;
const jobPageSize=120;
let jobLimit=jobPageSize, jobReviewLimit=jobPageSize;
let jobSort='';
// Keep catalogue filter choices in this tab's session storage.
// The local database and personal data are not written by this preference.
const jobLinkFilterKey='jobwork.catalogue.link-filter';
function readJobLinkFilter(){
  try{
    const value=window.sessionStorage.getItem(jobLinkFilterKey);
    return value==='linked'||value==='unlinked'?value:'';
  }catch{return '';}
}
function rememberJobLinkFilter(value){
  try{
    if(value==='linked'||value==='unlinked')window.sessionStorage.setItem(jobLinkFilterKey,value);
    else window.sessionStorage.removeItem(jobLinkFilterKey);
  }catch{/* Filtering still works if browser storage is blocked. */}
}
const jobSourceFilterKey='jobwork.catalogue.source-filter';
let jobSource=readJobSourceFilter();
function readJobSourceFilter(){
  try{
    const value=window.sessionStorage.getItem(jobSourceFilterKey);
    // Match the source instance, not just its reusable numeric ID.
    return value==='manual'||/^[1-9]\d*:[a-f0-9]{32}$/.test(value)?value:'';
  }catch{return '';}
}
function rememberJobSourceFilter(value){
  try{
    if(value)window.sessionStorage.setItem(jobSourceFilterKey,value);
    else window.sessionStorage.removeItem(jobSourceFilterKey);
  }catch{/* Filtering still works if browser storage is blocked. */}
}
let state=emptyState(), tab='dashboard', currentEdit=null, companyEdit=null, sourceEdit=null, search='', statusFilter='', applicationTypeFilter='', jobSearch='', jobRoute='', jobLinkFilter=readJobLinkFilter(), openOnly=true, generation=0;
let resumeSchema, pendingInitialState;
let profileHasChanges=null;
let pendingQueueOpen=false, pendingQueueData=null, pendingQueueSelection=null, pendingQueueEpoch=0, pendingQueueDraft=null, pendingQueuePollEpoch=null, pendingQueueCopyEpoch=null, pendingQueueReadyOnly=false,pendingQueueSearch='',pendingQueueChannel='';
const pages=['dashboard','discovery','tracking','profile'];

function node(tag, cls='', ...children){
  const o=document.createElement(tag);
  if(cls) o.className=cls;
  for(const c of children.flat(Infinity)){
    if(c!==null && c!==undefined && c!==false) o.append(c.nodeType?c:document.createTextNode(String(c)));
  }
  return o;
}
function paragraph(text, cls='muted'){return node('p',cls,text);}
function empty(text){return node('div','empty',text);}
function badge(label,cls=''){return node('span','badge '+cls,label);}
function btn(text,fn,cls=''){
  const o=node('button','btn '+cls,text); o.type='button';
  if(fn) o.addEventListener('click',()=>withBusy(o,fn));
  return o;
}
function submit(text){const o=btn(text,null,'primary');o.type='submit';return o;}
function link(label, url, cls=''){
  if(!url)return null;
  try{const u=new URL(url, location.origin);
    if(!['http:','https:'].includes(u.protocol)||u.username||u.password||(!(String(url).startsWith('/')&&!String(url).startsWith('//'))&&!/^https?:\/\//i.test(url)))return null;
    const o=node('a',cls,label);o.href=u.href;o.target='_blank';o.rel='noopener noreferrer';return o;
  }catch{return null;}
}
function list(items){return node('ul','rows',items);}
function row(main,...actions){return node('li','row',node('div','row-main',main),actions.filter(Boolean).length?node('div','row-actions',actions):null);}
function card(title,...body){return node('section','card',node('h2','',title),body);}
function head(k,title,sub,actions=[]){return node('header','hero',node('div','',node('p','eyebrow',k),node('h1','',title),paragraph(sub)),actions.length?node('div','hero-actions',actions):null);}
function field(formKey,key,label,opts={}){
  const {kind='text', value='', required=false, placeholder='', full=false, options=[], hint='', maxLength=400}=opts;
  const id=formKey+'-'+key;
  const l=node('label','',label);l.htmlFor=id;
  let input;
  if(kind==='textarea'){input=node('textarea');input.rows=3;}
  else if(kind==='select'){
    input=node('select');
    for(const [v,name] of options){const o=node('option','',name);o.value=v;input.append(o);}
  } else {input=node('input'); input.type=kind;}
  input.name=key;input.id=id;input.required=required;input.placeholder=placeholder;
  if(opts.step)input.step=opts.step;
  if(kind==='file') input.accept=opts.accept||'';
  else input.value=value??'';
  if(!['file','select','datetime-local','date','checkbox'].includes(kind)) input.maxLength=maxLength;
  const note=hint?node('span','subtle',hint):null;if(note){note.id=id+'-hint';input.setAttribute('aria-describedby',note.id);}
  return node('div','field'+(full?' full':''),l,input,note);
}
function actualData(form){return Object.fromEntries([...new FormData(form)].filter(([,v])=>typeof v==='string').map(([k,v])=>[k,v.trim()]));}
function form(children, onSubmit, buttonText, extra=[]){
  const f=node('form','',children,node('div','actions',submit(buttonText),extra));
  f.addEventListener('submit',event=>{event.preventDefault();const b=f.querySelector('[type=submit]');withBusy(b,()=>onSubmit(f));});
  return f;
}
function details(title,...children){return node('details','details',node('summary','',title),children);}
function announce(msg, isError=false){
  const el=isError?errorBox:statusBox;
  el.textContent=msg||'';el.hidden=!msg;
}
function clearMessages(){announce('');announce('',true);}
async function withBusy(button,fn,blockPolling=true){
  if(button.disabled) return;
  button.disabled=true;if(blockPolling)pendingActions++;clearMessages();
  try{await fn();}
  catch(e){announce(e instanceof Error?e.message:'操作失败，请稍后再试。',true);}
  finally{button.disabled=false;if(blockPolling)pendingActions--;}
}
async function request(url,body){
  const init=body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)};
  let response;
  try{response=await fetch(url,init);}catch{throw new Error('无法连接本地服务。请检查启动窗口是否仍在运行。');}
  let obj;
  try{obj=await response.json();}catch{throw new Error('本地服务返回无法读取的结果。');}
  if(!response.ok||obj?.error){
    const error=new Error(typeof obj?.error==='string'?obj.error:'服务请求失败（'+response.status+'）。');
    error.status=response.status;throw error;
  }
  return obj;
}
function refresh(){
  const result=loadState();
  if(!resumeSchema)pendingInitialState=result;
  return result;
}
async function loadState(){
  const thisGen=++generation;
  const [next,schema]=await Promise.all([request('/api/state'),resumeSchema||request('/resume-fields.json')]);
  if(thisGen!==generation)return;
  const keepStartupNotice=!resumeSchema&&tab==='tracking';
  resumeSchema=schema;
  state={...emptyState(),...next};
  render({keepStartupNotice,keepPendingDraft:true});
}
async function mutate(path,payload,message,after){
  const r=await request(path,payload);
  if(after)after(r);
  await refresh();
  if(message)announce(typeof message==='function'?message(r):message);
  return r;
}
function niceDate(value){
  if(!value) return '';
  const s=String(value);
  if(/^\d{4}-\d\d-\d\d$/.test(s))return s;
  const d=new Date(s);
  if(Number.isNaN(d.getTime()))return s;
  return new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Hong_Kong',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}).format(d);
}
function fieldDate(value){
  if(!value)return '';
  if(/^\d{4}-\d\d-\d\d$/.test(value))return value;
  const d=new Date(value);
  if(Number.isNaN(d.getTime()))return value;
  const entries=Object.fromEntries(new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Hong_Kong',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).formatToParts(d).map(x=>[x.type,x.value]));
  return entries.year+'-'+entries.month+'-'+entries.day+' '+entries.hour+':'+entries.minute;
}
const captureKeys=['company','title','requisition','location','career_type','deadline','url','eligibility','start','description'];
function captureFromHash(){
  const prefix='#discovery?';
  const route=location.hash;
  if(!route.startsWith(prefix)||!route.slice(prefix.length).startsWith('capture='))return false;
  window.history.replaceState(window.history.state,'','#discovery');
  if(tab==='dashboard')resetPendingQueue();
  tab='discovery';
  try{
    const rest=route.slice(prefix.length);
    if(rest.length>24000)throw new Error();
    const params=new URLSearchParams(rest);
    if(params.size!==1)throw new Error();
    const raw=JSON.parse(params.get('capture'));
    if(!raw||typeof raw!=='object'||Array.isArray(raw))throw new Error();
    const next=Object.fromEntries(captureKeys.map(k=>[k,typeof raw[k]==='string'?raw[k].trim().slice(0,k==='url'?2200:k==='description'?600:400):'']));
    if(!Object.hasOwn(typeLabels,next.career_type))next.career_type='other';
    if(next.url){
      try{
        const u=new URL(next.url);
        if(!['http:','https:'].includes(u.protocol)||u.username||u.password)next.url='';
        else {
          u.hash='';
          // Only retain query keys commonly used for public job identifiers.
          const publicKeys=new Set(['gh_jid','jobid','job_id','positionid','requisitionid','reqid','postingid','id']);
          for(const key of [...u.searchParams.keys()])if(!publicKeys.has(key.toLowerCase()))u.searchParams.delete(key);
          next.url=u.href;
        }
      }catch{next.url='';}
    }
    if(!captureKeys.some(k=>k!=='career_type'&&next[k]))throw new Error();
    captureDraft=next;
    announce('已接收岗位草稿。核对信息后点击「录入岗位」，目前尚未保存。');
  }catch{
    announce('岗位草稿无法读取，请重试浏览器扩展或手动录入。',true);
  }
  return true;
}
function bringCaptureIntoView(){
  const section=qs('#manual-job');
  if(!captureDraft||!section||tab!=='discovery')return;
  section.scrollIntoView({block:'center'});
  qs('#job-company')?.focus({preventScroll:true});
}
function allowProfileExit(){
  if(profileHasChanges?.()&&!window.confirm('资料有未保存的改动。确定放弃草稿并离开？取消可继续编辑。')){
    if(location.hash!=='#profile')location.hash='profile';
    return false;
  }
  profileHasChanges=null;
  return true;
}
function resetPendingQueue(){
  pendingQueueEpoch++;pendingQueueOpen=false;pendingQueueData=null;pendingQueueSelection=null;pendingQueueDraft=null;pendingQueueReadyOnly=false;pendingQueueSearch='';pendingQueueChannel='';
}
function setTab(next, focus=true){
  if(!pages.includes(next))return;
  if(tab==='profile'&&(next==='profile'||!allowProfileExit()))return;
  if(tab==='dashboard'&&next!=='dashboard')resetPendingQueue();
  tab=next;
  if(location.hash!=='#'+next)location.hash=next;
  clearMessages();render();
  if(focus){qs('#main').focus({preventScroll:true});window.scrollTo({top:0});}
}
function goTrack(app){
  currentEdit=app?.id||null;
  setTab('tracking');
  if(app) queueMicrotask(()=>qs('#editor')?.scrollIntoView({block:'start'}));
}
function render({keepStartupNotice=false,keepPendingDraft=false}={}){
  if(tab==='profile'&&profileHasChanges?.())return;
  document.querySelectorAll('[data-tab]').forEach(x=>{
    const selected=x.dataset.tab===tab;
    x.classList.toggle('active',selected);
    if(selected)x.setAttribute('aria-current','page');else x.removeAttribute('aria-current');
  });
  const page=({dashboard,discovery,tracking,profile}[tab])().filter(Boolean);
  const liveGrid=keepStartupNotice&&qs('#tracking-entry-grid',content);
  const liveQueue=keepPendingDraft&&tab==='dashboard'&&pendingQueueOpen&&qs('#dashboard-pending-queue-card',content);
  const queueIndex=liveQueue?page.findIndex(child=>child.id==='dashboard-pending-queue-card'):-1;
  if(liveGrid){
    // Do not detach the notice controls: doing so loses focus/selection
    // and rebuilding a file input loses its browser-managed FileList.
    const [heading,grid,...sections]=page;
    liveGrid.replaceChild(grid.children[0],liveGrid.children[0]);
    for(const child of [...content.children]){
      if(child!==liveGrid)content.removeChild(child);
    }
    content.insertBefore(heading,liveGrid);
    content.append(...sections);
  }else if(liveQueue&&queueIndex>=0){
    // State-only refreshes do not rebuild the queue; its own polling updates
    // the source snapshot separately. Keep editor focus, selection and IME.
    // Explicit queue reads and navigation still replace or remove this card.
    for(const child of [...content.children]){
      if(child!==liveQueue)content.removeChild(child);
    }
    for(const child of page.slice(0,queueIndex))content.insertBefore(child,liveQueue);
    content.append(...page.slice(queueIndex+1));
  }else content.replaceChildren(...page);
  content.removeAttribute('aria-busy');
}
function statusName(x){return statusLabels[x]||'待核实';}
function plain(s){return String(s??'').trim();}
function equalId(a,b){return a!==null&&a!==undefined&&b!==null&&b!==undefined&&String(a)===String(b);}
function shortMeta(...p){return node('div','meta',p.filter(Boolean).join(' · '));}
function precisionLabel(record,key){
  const p=record.date_precision?.[key];
  if(!record[key])return '';
  if(p==='estimated')return '（推算）';
  if(p==='date'||p==='date_only'||/^\d{4}-\d\d-\d\d$/.test(record[key]))return '（未注明时刻）';
  return '';
}
function stamp(record,key,label){return record[key]?label+' '+niceDate(record[key])+precisionLabel(record,key):'';}
function deadlineStamp(a){return a.status==='interview'?stamp(a,'interview_reply_by','面试回复截止'):stamp(a,'deadline','截止');}
function calendarContents(a){
  const l=calendarLink(a);return l?[l,paragraph('导出 .ics 文件，不自动同步；重复导入可能产生重复日程。','subtle')]:[];
}
function hasCalendarDates(a){
  return /^[1-9]\d*$/.test(String(a.id))&&Boolean((['saved','assessment','offer'].includes(a.status)&&a.deadline)||(a.status==='interview'&&(a.interview_at||a.interview_reply_by))||(['submitted','waiting'].includes(a.status)&&a.follow_up_on));
}
function calendarLink(a){
  if(!hasCalendarDates(a))return null;
  const l=link('导出日历 (.ics)','/api/calendar?id='+encodeURIComponent(a.id),'btn small');
  l.removeAttribute('target');l.title='下载文件，不自动同步日历';return l;
}
function bulkCalendarLink(){
  const l=link('导出全部日程 (.ics)','/api/calendar/all','btn small');
  l.removeAttribute('target');l.title='包含个人跟进，重复导入可能产生重复日程';return l;
}
async function enableDesktopAlerts(){
  const granted=Notification.permission==='granted' ? 'granted' : await Notification.requestPermission();
  if(granted!=='granted'){announce('浏览器未允许桌面提醒；不影响工作台内提醒。');return;}
  desktopAlerts=true;announce('已为当前页面开启桌面提醒。关闭页面后只保存工作台内提醒。');render();
}
function focusDashboardTodo(id){
  const replacement=qs('#'+id,content);
  const overflow=qs('#dashboard-more-todos',content);
  if(replacement&&overflow?.contains(replacement))overflow.open=true;
  const target=replacement??qs('#dashboard-todo-heading',content);
  if(!target)return;
  target.focus({preventScroll:true});
  // Open the disclosure before measuring and account for the focus outline.
  const {top,bottom}=target.getBoundingClientRect();
  const ring=6;
  if(top<ring||bottom>document.documentElement.clientHeight-ring){
    target.scrollIntoView({block:'nearest',inline:'nearest',behavior:'instant'});
  }
}
async function pollDashboard(){
  if((tab!=='dashboard'&&!desktopAlerts)||pendingActions||(document.hidden&&!desktopAlerts))return;
  // Both reads have independent in-flight guards. A slow dashboard-state
  // response must not skip later reads of the upstream application queue.
  const queuePoll=pollPendingQueue();
  if(pollActive){await queuePoll;return;}
  pollActive=true;
  const previousGeneration=generation;
  try{
    const data=await request('/api/state');
    if((tab!=='dashboard'&&!desktopAlerts)||pendingActions||previousGeneration!==generation)return;
    const next={...emptyState(),...data};
    if(JSON.stringify(next)===JSON.stringify(state))return;
    const known=new Set(state.notifications.map(n=>n.id));
    const additions=next.notifications.filter(n=>!n.read&&!known.has(n.id));
    // Polling replaces the dashboard DOM, so restore focus by application ID,
    // not list position (a deadline change may reorder the queue).
    const focused=tab==='dashboard'?document.activeElement:null;
    const todoFocus=focused?.dataset?.dashboardTodo ? focused.id : '';
    state=next;
    if(tab==='dashboard'){
      render({keepPendingDraft:true});
      if(todoFocus)focusDashboardTodo(todoFocus);
    }
    if(additions.length&&desktopAlerts&&Notification.permission==='granted'){
      try{new Notification('求职工作台',{body:'有 '+additions.length+' 条新的岗位提醒，打开工作台查看。',tag:'job-workbench'});}catch{ /* In-app reminders are still available. */ }
    }
  }catch{ /* The visible workbench remains usable if a background check fails. */ }
  finally{pollActive=false;await queuePoll;}
}
function updateClock(now=new Date()){
  qs('#clock').textContent='香港时间 '+new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Hong_Kong',month:'long',day:'numeric',weekday:'short',hour:'2-digit',minute:'2-digit',hour12:false}).format(now);
  // Server polling skips unchanged state; the local date can still advance.
  // Refresh only this read-only card, not forms, focus or other disclosures.
  const activity=tab==='dashboard'?qs('#dashboard-submission-activity',content):null;
  if(activity&&activity.dataset.day!==fieldDate(now.toISOString()).slice(0,10)){
    const next=dashboardSubmissionActivity(now);
    activity.dataset.day=next.dataset.day;
    activity.replaceChildren(...Array.from(next.children));
  }
}
// Keep the two dashboard overflow disclosures open across in-page updates.
function dashboardOverflow(id,title,children){
  const box=details(title,children);
  box.id=id;box.open=Boolean(qs('#'+id,content)?.open);
  return box;
}
function dashboardAssessments(a){
  if(a.status!=='assessment')return null;
  const pending=(a.assessment_tasks||[]).filter(t=>!t.completed);
  if(!pending.length)return null;
  const summary=node('div','meta',node('strong','',pending.length+' 项已识别待完成测评'),
    list(pending.map(t=>paragraph(t.id+'：'+(t.deadline?niceDate(t.deadline)+(t.precision==='estimated'?'（推算，请核对）':t.precision==='date'||/^\d{4}-\d\d-\d\d$/.test(t.deadline)?'（未注明时刻）':''):'截止日期待确认'),'meta'))));
  summary.id='dashboard-assessments-'+a.id;
  return summary;
}
function validDay(day){
  return /^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(day)&&!day.startsWith('0000')&&
    Number.isFinite(Date.parse(day+'T00:00:00Z'))&&new Date(day+'T00:00:00Z').toISOString().slice(0,10)===day;
}
function recordedSubmissionDay(a){
  if(a.date_precision?.submitted_at==='estimated')return '';
  const value=fieldDate(a.submitted_at), day=value.slice(0,10);
  return /^\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2})?$/.test(value)&&validDay(day)?day:'';
}
function submissionDateError(){
  if((submittedFrom&&!validDay(submittedFrom))||(submittedTo&&!validDay(submittedTo)))return '请输入有效的实际投递日期。';
  return submittedFrom&&submittedTo&&submittedFrom>submittedTo?'起始日期不能晚于结束日期。':'';
}
// Count recorded submission dates, never inferred from creation/update time.
function submissionActivity(applications, now=new Date()){
  const today=fieldDate(now.toISOString()).slice(0,10);
  const since=days=>new Date(Date.parse(today+'T00:00:00Z')-(days-1)*86400000).toISOString().slice(0,10);
  const week=since(7), month=since(30);
  const result={today,week,month,todayCount:0,weekCount:0,monthCount:0,unknown:0,future:0};
  for(const a of applications){
    const day=recordedSubmissionDay(a);
    if(!day){
      if(a.status!=='saved')result.unknown++;
      continue;
    }
    if(day>today){result.future++;continue;}
    if(day===today)result.todayCount++;
    if(day>=week)result.weekCount++;
    if(day>=month)result.monthCount++;
  }
  return result;
}
function dashboardSubmissionActivity(now=new Date()){
  const a=submissionActivity(state.applications,now);
  const range=(start,end)=>start+' 至 '+end;
  const result=card('近期投递记录（香港日期）',
    paragraph('仅统计填写了实际投递日期的记录，包括已终止流程；不使用录入或更新日期。','meta'),
    node('div','stats',[[a.todayCount,'今天 '+a.today],[a.weekCount,'近 7 天 '+range(a.week,a.today)],[a.monthCount,'近 30 天 '+range(a.month,a.today)]].map(([n,label])=>node('div','stat',node('b','',n),node('span','',label)))),
    paragraph('未填写或需核对实际投递日期：'+a.unknown+' 条（不含待投递）；未来日期：'+a.future+' 条，均不计入以上统计。','meta'));
  result.id='dashboard-submission-activity';result.dataset.day=a.today;return result;
}
// Pending-queue actions are read-only and already own an epoch. An
// abandoned read must not globally block polling in the new pane.
function pendingQueueButton(text,fn,cls='small'){
  const button=btn(text,null,cls);
  button.addEventListener('click',()=>withBusy(button,fn,false));
  return button;
}
// The source remains authoritative: explicit actions and the dashboard
// heartbeat read it. No application save/import request is made from this pane.
async function fetchPendingQueue(){
  try{
    const data=await request('/api/pending-applications');
    if(!Array.isArray(data?.roles)||typeof data.available!=='boolean')throw new Error('invalid queue');
    return data;
  }catch{
    return {available:false,source:'',roles:[],reason:'来源无法读取；已停止办理'};
  }
}
async function pollPendingQueue(){
  const epoch=pendingQueueEpoch;
  if(tab!=='dashboard'||!pendingQueueOpen||pendingQueueData===null||(pendingQueuePollEpoch===epoch||pendingQueueCopyEpoch===epoch))return;
  // Explicit reads and navigation advance the epoch. An abandoned old
  // request can't block this panel, or release a newer poll's ownership.
  pendingQueuePollEpoch=epoch;
  let data;
  try{data=await fetchPendingQueue();}
  finally{if(pendingQueuePollEpoch===epoch)pendingQueuePollEpoch=null;}
  applyPendingQueueSnapshot(data,epoch);
}
function applyPendingQueueSnapshot(data,epoch){
  // A later explicit read, close, navigation or capture wins over this result.
  if(epoch!==pendingQueueEpoch||!pendingQueueOpen||tab!=='dashboard')return;
  if(JSON.stringify(data)===JSON.stringify(pendingQueueData))return;
  const previous=pendingQueueSelection;
  const current=data.available&&data.source===pendingQueueData.source&&
    data.roles.find(r=>r.id===previous?.id&&r.identity===previous?.identity&&r.can_continue===true);
  const revoked=previous&&(!current||JSON.stringify(previous)!==JSON.stringify(current));
  pendingQueueData=data;
  const section=qs('#dashboard-pending-queue-card',content);
  if(revoked){
    pendingQueueSelection=null;pendingQueueDraft=null;
    const hadFocus=section?.contains(document.activeElement);
    if(section)content.replaceChild(dashboardPendingQueue(),section);else render();
    announce('原清单已更新，岗位办理条件或核对信息发生变化；已清除旧选择和未发送草稿，请重新核对。',true);
    if(hadFocus)qs('#pending-queue-heading')?.focus({preventScroll:true});
  }else{
    // Only replace the status list. If the selected role hasn't changed,
    // keep its editable draft (and the actual input nodes) mounted.
    const oldList=section&&qs('#pending-queue-list',section);
    if(oldList){
      const hadFocus=oldList.contains(document.activeElement);
      section.replaceChild(dashboardPendingQueueList(),oldList);
      if(hadFocus)qs('#pending-queue-heading')?.focus({preventScroll:true});
    }else render();
  }
}
async function readPendingQueue(expected=null){
  const epoch=++pendingQueueEpoch;
  pendingQueueOpen=true;pendingQueueData=null;pendingQueueSelection=null;pendingQueueDraft=null;
  render();
  const data=await fetchPendingQueue();
  if(epoch!==pendingQueueEpoch||!pendingQueueOpen||tab!=='dashboard')return;
  pendingQueueData=data;
  if(expected){
    const role=data.available&&data.source===expected.source&&data.roles.find(r=>r.id===expected.id&&r.identity===expected.identity);
    if(role?.can_continue===true){
      pendingQueueSelection=role;
      if(expected.mailFingerprint){
        const mail=role.email_application;
        if(mail?.can_prepare===true&&mail.fingerprint===expected.mailFingerprint){
          pendingQueueDraft={
            subject:'Application for '+role.title,
            body:'Dear Hiring Team,\n\nI am writing to apply for the '+role.title+' position at '+role.company+'. Please find my CV'+(mail.attachments.length>1?' and the requested documents':'')+' attached.\n\nThank you for considering my application.\n\nBest regards,\n[Your name]'
          };
        }else announce('收件人、简历版本或附件核对结果已变化；请重新核对，未生成草稿。',true);
      }
    }else announce('来源、岗位身份或办理条件已变化；未继续办理。',true);
  }
  render();
  // A successful explicit selection or draft request should land on its
  // verified controls, not leave them below the entire original job list.
  const selectedHeading=expected&&pendingQueueSelection&&qs('#pending-queue-selected-heading');
  if(selectedHeading){
    selectedHeading.focus({preventScroll:true});
    selectedHeading.scrollIntoView({block:'start',inline:'nearest'});
  }else qs('#pending-queue-heading')?.focus({preventScroll:true});
}
function closePendingQueue(){
  resetPendingQueue();
  render();qs('#dashboard-pending-queue')?.focus({preventScroll:true});
}
// Each clipboard action is explicitly requested and rechecks the original
// role before copying. Never launch an email client or copy on a poll.
async function copyPendingMailField(source,role,draft,key,label){
  if(!pendingQueueOpen||tab!=='dashboard'||pendingQueueSelection!==role||pendingQueueDraft!==draft||pendingQueueData?.source!==source)return;
  const value=key==='recipient'?role.email_application.recipient:draft[key];
  const epoch=++pendingQueueEpoch;
  pendingQueueCopyEpoch=epoch;
  const isCurrent=()=>epoch===pendingQueueEpoch&&pendingQueueOpen&&tab==='dashboard'&&pendingQueueSelection===role&&pendingQueueDraft===draft;
  try{
    const data=await fetchPendingQueue();
    if(!isCurrent())return;
    // Apply the same revocation and safe list-update logic as the heartbeat;
    // the currently mounted draft survives changes to other roles only.
    applyPendingQueueSnapshot(data,epoch);
    if(!isCurrent())return;
    if(key!=='recipient'&&draft[key]!==value){announce('邮件草稿已编辑，请重新点击复制。',true);return;}
    try{
      if(!navigator.clipboard?.writeText)throw new Error('clipboard unavailable');
      await navigator.clipboard.writeText(value);
      if(isCurrent())announce('已复制'+label+'，仍需在邮件客户端人工核对；未发送。');
    }catch{
      if(isCurrent())announce('剪贴板不可用，请手工复制当前已核对内容。',true);
    }
  }finally{if(pendingQueueCopyEpoch===epoch)pendingQueueCopyEpoch=null;}
}
function pendingEmailPreparation(source, role){
  const mail=role.email_application;
  if(!mail)return paragraph('原方尚未提供邮件申请核对信息；不生成邮件草稿。','meta');
  if(mail.can_prepare!==true)return paragraph(mail.reason||'邮件申请信息待核实；不生成邮件草稿。','meta');
  const fields=[
    paragraph('收件人：'+mail.recipient),
    paragraph('简历版本：'+mail.resume_version+' · '+mail.resume_attachment),
    paragraph('必需附件（原方确认）：'+mail.attachments.join('、')),
    paragraph('仅显示原方的核对结果，工作台不会读取或附加文件。请确认实际收件人及文件后手工发送。','meta')
  ];
  if(!pendingQueueDraft)fields.push(pendingQueueButton('核对并生成英文邮件草稿',()=>readPendingQueue({
    source,id:role.id,identity:role.identity,mailFingerprint:mail.fingerprint
  }),'small'));
  else{
    const draft=pendingQueueDraft;
    const subject=field('pending-mail','subject','英文主题（可编辑）',{value:draft.subject,full:true,maxLength:500});
    const body=field('pending-mail','body','英文正文（可编辑）',{kind:'textarea',value:draft.body,full:true,maxLength:4000});
    qs('input',subject).addEventListener('input',()=>{draft.subject=qs('input',subject).value;});
    qs('textarea',body).addEventListener('input',()=>{draft.body=qs('textarea',body).value;});
    fields.push(paragraph('仅草稿，未发送、未提交。请替换署名并核对实际附件；刷新清单、另选岗位、离开总览或原方撤回/改变本岗核对信息会清除本次草稿。','meta'),subject,body,
      node('div','actions',...([['recipient','收件人'],['subject','主题'],['body','正文']].map(([key,label])=>pendingQueueButton('复制'+label,()=>copyPendingMailField(source,role,draft,key,label),'small')))),
      paragraph('每次复制会重新读取原方岗位；只复制所选字段，不会自动打开邮箱、附加文件或发送。剪贴板需手工粘贴并再次核对。','meta'));
  }
  return node('div','details',node('h3','','邮件申请核对'),fields);
}
function pendingPortalPreparation(source, role){
  const portal=role.portal_application;
  if(!portal)return null;
  if(portal.can_open!==true)return paragraph(portal.reason||'官网入口待核实','meta');
  const query=new URLSearchParams({source,id:role.id,identity:role.identity,fingerprint:portal.fingerprint});
  return node('div','details',node('h3','','官网申请入口核对'),
    paragraph('原方已核地址：'+portal.url,'muted pending-portal-address'),paragraph('目标域名：'+portal.host,'meta'),
    paragraph('主动打开时再次核对原岗位、办理条件和入口。仅打开网页，不自动填表、上传或提交；请在官网人工核对。','meta'),
    link('打开已核官网','/api/pending-applications/open?'+query.toString(),'btn small'));
}
function togglePendingQueueReadyOnly(){
  pendingQueueReadyOnly=!pendingQueueReadyOnly;
  const toggle=qs('#pending-queue-ready-only');
  if(toggle)toggle.setAttribute('aria-pressed',String(pendingQueueReadyOnly));
  renderPendingQueueList();
}
function renderPendingQueueList(){
  const section=qs('#dashboard-pending-queue-card',content);
  const oldList=section&&qs('#pending-queue-list',section);
  // Filtering is only a view of the existing read-only snapshot. Keep the
  // current selection and editable draft mounted; no new request or record.
  if(oldList)section.replaceChild(dashboardPendingQueueList(),oldList);
}
function dashboardPendingQueueList(){
  const data=pendingQueueData;
  const ready=data?.roles.filter(r=>r.can_continue===true)||[];
  const candidates=pendingQueueChannel
    ?ready.filter(role=>pendingQueueChannel==='email'?role.email_application?.can_prepare===true:role.portal_application?.can_open===true)
    :pendingQueueReadyOnly?ready:data?.roles||[];
  const normalize=value=>String(value??'').normalize('NFKC').toLowerCase();
  const terms=normalize(pendingQueueSearch).trim().split(/\s+/).filter(Boolean);
  const visible=terms.length?candidates.filter(role=>{
    const fields=[role.id,role.company,role.title].map(normalize);
    return terms.every(term=>fields.some(value=>value.includes(term)));
  }):candidates;
  const listBody=data===null?[paragraph('正在读取原岗位清单；暂不可办理。','meta')]:
    !data.available?[empty(data.reason||'来源未连接；暂不可办理。')]:
    [paragraph('来源：'+data.source+' · '+data.roles.length+' 个岗位 · '+ready.length+' 个可继续','meta'),
    pendingQueueReadyOnly?paragraph('仅显示可继续的岗位；关闭筛选并恢复全部渠道可查看完整原清单。','meta'):null,
    terms.length||pendingQueueChannel?paragraph('当前显示 '+visible.length+' 个岗位（筛选结果）','meta'):null,
    visible.length?list(visible.map(role=>row([
      node('strong','',role.company||'公司待核实'),' · ',role.title||'岗位待核实',
      shortMeta(data.source+' / '+role.id),badge(role.reason,role.can_continue===true?'active':'closed'),
      role.can_continue===true?shortMeta(
        role.email_application?.can_prepare===true?'邮件已核':'邮件待核',
        role.portal_application?.can_open===true?'官网已核':'官网待核'):null],
      role.can_continue===true?pendingQueueButton('继续办理',()=>readPendingQueue({source:data.source,id:role.id,identity:role.identity}),'small'):null))):empty((terms.length||pendingQueueChannel)&&data.roles.length?'没有匹配的岗位；可清除搜索或恢复全部渠道、全部岗位。':pendingQueueReadyOnly&&data.roles.length?'当前没有可继续的岗位。':'该来源暂无岗位。')];
  const result=node('div','',listBody);result.id='pending-queue-list';return result;
}
function dashboardPendingQueue(){
  const data=pendingQueueData;
  const opened=pendingQueueSelection;
  const body=opened?node('div','details',node('h3','','已核对原岗位'),paragraph(data.source+' / '+opened.id+' · '+opened.company+' · '+opened.title),
      paragraph('可以准备下一步。仍须人工核对材料与投递入口；未新增或更新台账，也没有发送、提交申请。','meta'),pendingEmailPreparation(data.source,opened),pendingPortalPreparation(data.source,opened)):null;
  if(body){
    const selectedHeading=qs('h3',body);selectedHeading.id='pending-queue-selected-heading';selectedHeading.tabIndex=-1;
  }
  const filter=btn('仅看可继续',null,'small view-choice');
  filter.addEventListener('click',togglePendingQueueReadyOnly);
  filter.id='pending-queue-ready-only';
  filter.setAttribute('aria-controls','pending-queue-list');
  filter.setAttribute('aria-pressed',String(pendingQueueReadyOnly));
  const searchField=field('pending-queue','search','搜索原岗位（编号、公司或职位）',{kind:'search',value:pendingQueueSearch,placeholder:'例如 K01 或 AI Intern',maxLength:255,full:true});
  const searchInput=qs('input',searchField);
  searchInput.setAttribute('aria-controls','pending-queue-list');
  searchInput.addEventListener('input',e=>{pendingQueueSearch=e.target.value;renderPendingQueueList();});
  const channelField=field('pending-queue','channel','办理渠道（仅筛选）',{kind:'select',value:pendingQueueChannel,options:[['','全部渠道'],['email','邮件已核'],['portal','官网已核']],hint:'已核渠道只显示可继续的岗位，仍需选择原岗位重新核对。',full:true});
  const channelInput=qs('select',channelField);
  channelInput.setAttribute('aria-controls','pending-queue-list');
  channelInput.addEventListener('change',e=>{pendingQueueChannel=e.target.value;renderPendingQueueList();});
  const section=card('待投递',paragraph('只读查看原清单；页面开启时随工作台轮询自动同步，也可手动刷新。邮件及官网标记为当前来源快照，继续办理时仍会重新核对。','meta'),
    node('div','actions',pendingQueueButton('刷新清单',()=>readPendingQueue(),'small'),filter,btn('返回总览',closePendingQueue,'small')),searchField,channelField,body,dashboardPendingQueueList());
  section.id='dashboard-pending-queue-card';
  const heading=qs('h2',section);heading.id='pending-queue-heading';heading.tabIndex=-1;
  return section;
}
function dashboard(){
  const active=state.applications.filter(a=>!['closed','offer','saved'].includes(a.status)).length;
  const unread=[...state.notifications.filter(n=>!n.read),...(state.older_unread_notifications||[])];
  const unreadCount=state.unread_notification_count??unread.length;
  const alerts=[...unread,...state.notifications.filter(n=>n.read)];
  const latestAlertId=state.notifications[0]?.id;
  const todos=state.today;
  const counts=node('div','stats',[[todos.length,'当前待办'],[active,'推进中的投递'],[unreadCount,'未读开招提醒']].map(([n,name])=>node('div','stat',node('b','',n),node('span','',name))));
  const taskRows=todos.map(a=>{
    const why=typeof a.reason==='string'?a.reason:'';
    const target=(['submitted','waiting'].includes(a.status)?'跟进投递进展':a.next_action)||({assessment:'查看网测要求',interview:a.interview_at?'准备面试':'确认面试安排',saved:'决定是否投递'}[a.status]||'查看进展');
    const open=btn('看记录',()=>goTrack(a),'small');
    open.id='dashboard-todo-open-'+a.id; open.dataset.dashboardTodo='true';
    return row([node('strong','',target),shortMeta(a.company,a.title),shortMeta(why||null,deadlineStamp(a),stamp(a,'interview_at','面试'),stamp(a,'follow_up_on','跟进')),dashboardAssessments(a),badge(statusName(a.status),a.status)],calendarLink(a),open);
  });
  const alertRows=alerts.map(n=>row([node('strong','',n.title||'岗位更新'),n.read?null:' ',n.read?null:badge('新','active'),n.body?paragraph(n.body,'meta'):null,shortMeta(n.created_at?niceDate(n.created_at):'')],link('原始入口',n.url,'btn small'),n.read?null:btn('标为已读',()=>mutate('/api/notifications/read',{id:n.id},'已标为已读。'),'small')));
  // The server already filters out future and inactive personal follow-ups.
  // Point to the existing row without changing the deadline order or duplicating it.
  const hiddenFollowUps=todos.slice(8).filter(a=>['submitted','waiting'].includes(a.status));
  const followUpLink=hiddenFollowUps.length?btn('查看其余 '+hiddenFollowUps.length+' 条跟进提醒',
    ()=>focusDashboardTodo('dashboard-todo-open-'+hiddenFollowUps[0].id),'small'):null;
  if(followUpLink){followUpLink.id='dashboard-hidden-followups';followUpLink.dataset.dashboardTodo='true';}
  const taskCard=card('优先处理',paragraph('根据记录里的日期和当前状态安排，等回复的岗位无需反复翻查。','meta'),followUpLink?node('div','actions',followUpLink):null,taskRows.length?list(taskRows.slice(0,8)):empty('暂无需要处理的事项。添加投递记录，或导入一封网测、面试通知。'),todos.length>8?dashboardOverflow('dashboard-more-todos','其余 '+(todos.length-8)+' 条待办',list(taskRows.slice(8))):null);
  const heading=qs('h2',taskCard);heading.id='dashboard-todo-heading';heading.tabIndex=-1;
  const pendingButton=pendingQueueButton('待投递',()=>readPendingQueue(),'primary');pendingButton.id='dashboard-pending-queue';
  return [head('工作台 / 01','今天先做什么','开招、网测、面试与下一步放在同一个地方。',[pendingButton,btn('+ 记一笔投递',()=>{currentEdit=null;goTrack(null);queueMicrotask(()=>qs('#editor')?.scrollIntoView());},'primary')]),counts,pendingQueueOpen?dashboardPendingQueue():null,node('div','grid',taskCard,card('岗位提醒',paragraph('首次成功检查只建立基线，以后发现新岗位或重新开放时，会在这里提示。启动本机程序后才会轮询。','meta'),typeof Notification!=='undefined'&&!desktopAlerts?btn('开启桌面提醒（本页）',enableDesktopAlerts,'small'):null,alertRows.length?list(alertRows.slice(0,12)):empty('还没有开招提醒。请先在「公司与岗位」添加招聘来源。'),alertRows.length>12?dashboardOverflow('dashboard-more-alerts','其余 '+(alertRows.length-12)+' 条提醒',list(alertRows.slice(12))):null,unreadCount>unread.length?paragraph('还有 '+(unreadCount-unread.length)+' 条较早未读提醒；标记当前未读后可继续查看。','meta'):null,unreadCount&&latestAlertId?node('div','actions',btn('全部标为已读',()=>mutate('/api/notifications/read',{through_id:latestAlertId},'已标记本批提醒为已读。'),'small')):null)),state.applications.length?dashboardSubmissionActivity():null,state.applications.length===0?card('先试用模拟数据',paragraph('不会读取真实邮箱，也不会联系招聘方。'),btn('载入演示记录',()=>mutate('/api/demo',{},'演示记录已加载。'))):null];
}
function inferHK(loc){return /香港|hong\s*kong|\bHKSAR\b|\bHK\b|Kowloon|九龍|九龙/i.test(loc||'');}
function mainlandCandidate(loc){
  const s=plain(loc);
  return !!s&&!inferHK(s)&&/中国大陆|中国内地|中国(?!香港|澳門|澳门|台湾|臺灣)|\bChina\b|mainland|北京|深圳|上海|广州|廣州|杭州|成都|武汉|武漢|珠海|南京|苏州|蘇州|西安|天津|重庆|重慶|长沙|長沙|厦门|廈門|合肥|青岛|青島|宁波|寧波|济南|濟南|北上广深|Beijing|Shenzhen|Shanghai|Guangzhou|Hangzhou|Chengdu|Wuhan|Zhuhai|Nanjing|Suzhou|Tianjin|Chongqing/i.test(s)&&!/澳門|澳门|台湾|臺灣|Macao|Macau|Taiwan/i.test(s);
}
let sourceHealthFilter='';
const companyDrafts=new Map(), sourceDrafts=new Map();
// A numeric SQLite ID can be reused; the instance changes on recreation.
const sourceDraftKey=source=>source.id?String(source.id)+':'+source.source_instance:'';
// Keep catalogue edits in this browser document only.
function catalogueForm({record, key=String(record.id??''), drafts, fields, getEdit, setEdit, path, label, focusId, message}){
  const draft=drafts.get(key);
  const exitLabel=record.id?'取消编辑':'清空'+label+'草稿';
  const clear=btn(exitLabel,()=>{
    if(drafts.has(key)&&!window.confirm('放弃当前'+label+'草稿？'))return;
    drafts.delete(key);
    setEdit(null);
    render();
    qs('#'+focusId)?.focus();
  },'small');
  const f=form([fields({...record,...draft}),paragraph('草稿仅暂留在本页，刷新或关闭浏览器页面后不保留。','subtle')],
    current=>{
      const payload=actualData(current), submittedDraft=drafts.get(key);
      if(record.id)payload.id=record.id;
      if(record.source_instance)payload.expected_instance=record.source_instance;
      return mutate(path,payload,message,()=>{
        // If the user has started another edit, don't clear that newer draft.
        if(drafts.get(key)!==submittedDraft)return;
        drafts.delete(key);
        if(String(getEdit()??'')===key)setEdit(null);
      });
    },(record.id?'保存':'添加')+label,clear);
  const remember=()=>{
    drafts.set(key,Object.fromEntries([...new FormData(f)].filter(([,value])=>typeof value==='string')));
  };
  f.addEventListener('input',remember);
  f.addEventListener('change',remember);
  return f;
}
function discovery(){
  const company=state.companies.find(c=>equalId(c.id,companyEdit))||{};
  const liveSourceKeys=new Set(state.sources.map(sourceDraftKey));
  for(const key of sourceDrafts.keys())if(key&&!liveSourceKeys.has(key))sourceDrafts.delete(key);
  if(sourceEdit&&!liveSourceKeys.has(sourceEdit))sourceEdit=null;
  const source=state.sources.find(s=>sourceDraftKey(s)===sourceEdit)||{};
  const companyForm=catalogueForm({record:company,drafts:companyDrafts,getEdit:()=>companyEdit,setEdit:value=>{companyEdit=value;},
    path:'/api/company',label:'公司',focusId:'company-name',message:'公司记录已保存。',
    fields:d=>node('div','fields',
      field('company','name','公司名称',{value:d.name,required:true}),
      field('company','website','公司官网',{kind:'url',value:d.website,placeholder:'https://…'}),
      field('company','career_url','招聘官网',{kind:'url',value:d.career_url,placeholder:'https://…'}),
      field('company','notes','备注',{value:d.notes,maxLength:800}))});
  const sourceForm=catalogueForm({record:source,key:sourceDraftKey(source),drafts:sourceDrafts,getEdit:()=>sourceEdit,setEdit:value=>{sourceEdit=value;},
    path:'/api/source',label:'来源',focusId:'source-company',message:'招聘来源已保存。',
    fields:d=>node('div','fields',
      field('source','company','显示的公司名称',{value:d.company,required:true}),
      field('source','provider','招聘来源',{kind:'select',value:d.provider||'greenhouse',options:Object.entries(providerLabels)}),
      field('source','board','公开招聘站标识',{value:d.board,required:true,full:true,placeholder:'例如：jobs.lever.co/示例 中的「示例」',hint:'支持 Greenhouse、Lever、Ashby、SmartRecruiters。只填网址中的公司标识，演示来源填 sample。'}))});
  const companyHolder=node('div');companyHolder.id='company-results';
  const sourceHolder=node('div');sourceHolder.id='source-results';
  const companyFilter=field('company-filter','search','搜索公司',{kind:'search',value:companySearch,placeholder:'公司名、备注或网址'});
  const sourceFilter=field('source-filter','search','搜索来源',{kind:'search',value:sourceSearch,placeholder:'公司、来源类型或标识'});
  const healthLabels=[['','全部'],['attention','需核对'],['unchecked','未检查'],['ok','上次未报错']];
  const sourceHealth=field('source-filter','health','来源检查状态',{kind:'select',value:sourceHealthFilter,options:healthLabels,hint:'仅依据上次本地检查记录；需核对包含警告与错误，不等于岗位关闭。'});
  const healthOf=s=>s.last_error?'attention':s.last_checked?'ok':'unchecked';
  const renderCompanies=()=>{
    const matches=state.companies.filter(c=>matchesFields(companySearch,[c.name,c.notes,c.website,c.career_url]));
    const companyRows=matches.map(c=>row([node('strong','',c.name),c.notes?paragraph(c.notes,'meta'):null],link('招聘官网',c.career_url,'btn small'),link('公司官网',c.website,'btn small'),btn('编辑',()=>{companyEdit=c.id;render();qs('#company-name')?.focus();},'small')));
    companyHolder.replaceChildren(shortMeta('匹配 '+matches.length+' / '+state.companies.length+' 家公司'),companyRows.length?list(companyRows):empty(state.companies.length?'没有匹配的公司。':'还没有目标公司。'));
  };
  const renderSources=()=>{
    const candidates=state.sources.filter(s=>matchesFields(sourceSearch,[s.company,s.provider,providerLabels[s.provider],s.board]));
    const counts=new Map();
    for(const source of candidates){const status=healthOf(source);counts.set(status,(counts.get(status)||0)+1);}
    for(const option of qs('select',sourceHealth).children){
      const label=healthLabels.find(([value])=>value===option.value)?.[1]||'';
      option.textContent=label+'（'+(option.value?counts.get(option.value)||0:candidates.length)+'）';
    }
    const matches=candidates.filter(s=>!sourceHealthFilter||healthOf(s)===sourceHealthFilter);
    const sourceRows=matches.map(s=>{
      const paused=s.enabled===0;
      const reference={id:s.id,expected_instance:s.source_instance};
      const toggle=btn(paused?'恢复检查':'暂停检查',async()=>{
        await mutate('/api/source/enabled',{...reference,enabled:paused},
          paused?'已恢复，可立即检查该来源。':'已暂停该来源，已有岗位和投递仍保留。');
        qs('#source-toggle-'+s.id)?.focus();
      },'small');
      toggle.id='source-toggle-'+s.id;
      return row([node('strong','',s.company),' ',badge(providerLabels[s.provider]||s.provider),
        paused?badge('已暂停'):null,shortMeta(s.board,s.last_checked?'上次检查 '+niceDate(s.last_checked):'未检查'),
        paused?paragraph('暂停期间不会检查或发新提醒；保留已有岗位和投递。','meta'):null,
        s.last_error?paragraph(s.last_error,'meta'):null],
        paused?null:btn('检查',()=>mutate('/api/source/check',reference,r=>checkMessage(r)),'small'),
        toggle,
        btn('编辑',()=>{sourceEdit=sourceDraftKey(s);render();qs('#source-company')?.focus();},'small'),
        btn('移除',()=>{if(window.confirm('移除该招聘来源？'))return mutate('/api/source/delete',reference,'已移除来源。',()=>{const key=sourceDraftKey(s);sourceDrafts.delete(key);if(sourceEdit===key)sourceEdit=null;});},'small'));
    });
    sourceHolder.replaceChildren(shortMeta('匹配 '+matches.length+' / '+state.sources.length+' 个来源'),sourceRows.length?list(sourceRows):empty(state.sources.length?'没有匹配的招聘来源。':'添加来源后再点「检查」。'));
  };
  qs('input',companyFilter).addEventListener('input',e=>{companySearch=e.target.value;renderCompanies();});
  qs('input',sourceFilter).addEventListener('input',e=>{sourceSearch=e.target.value;renderSources();});
  qs('select',sourceHealth).addEventListener('change',e=>{sourceHealthFilter=e.target.value;renderSources();});
  renderCompanies();renderSources();
  // Manual entries remain in this document only, separately from imported captures.
  const imported=Boolean(captureDraft);
  const draft=captureDraft||manualJobDraft||{};
  const manual=form(node('div','fields',
    field('job','company','公司',{value:draft.company,required:true}),
    field('job','title','岗位名称',{value:draft.title,required:true}),
    field('job','requisition','岗位编号',{value:draft.requisition,placeholder:'如有就填写'}),
    field('job','location','页面地点标注（保留原文）',{value:draft.location,placeholder:'例如：香港'}),
    field('job','description','地点相关原文与来源（限 600 字）',{kind:'textarea',value:draft.description,full:true,maxLength:600,hint:'保留实习、转正与异地培训安排的原文；缺失或矛盾会列为待复核。'}),
    field('job','career_type','岗位类型',{kind:'select',value:draft.career_type||'other',options:Object.entries(typeLabels)}),
    field('job','deadline','截止时间（香港）',{value:draft.deadline,placeholder:'2026-12-01 或 2026-12-01 18:00'}),
    field('job','eligibility','毕业或资格要求',{value:draft.eligibility,placeholder:'例如：2027 届／硕士在读'}),
    field('job','start','到岗条件',{value:draft.start,placeholder:'例如：12 月起，每周 3 天'}),
    field('job','url','职位原始网址',{kind:'url',value:draft.url,placeholder:'https://…',maxLength:2200,full:true})),
    f=>mutate('/api/job',actualData(f),'岗位已录入。',()=>{if(imported)captureDraft=null;else manualJobDraft=null;}),'录入岗位',imported?[btn('放弃草稿',()=>{
      if(window.confirm('放弃这个尚未保存的岗位草稿？')){captureDraft=null;render();qs('#manual-job summary')?.focus();}
    })]:[btn('清空手动草稿',()=>{
      if(!manualJobDraft||window.confirm('清空这个尚未保存的手动岗位草稿？')){
        manualJobDraft=null;render();qs('#manual-job summary')?.focus();
      }
    })]);
  manual.addEventListener('input',()=>{
    if(imported)captureDraft=actualData(manual);
    else manualJobDraft=Object.fromEntries([...new FormData(manual)].filter(([,v])=>typeof v==='string'));
  });
  const manualDetails=details('手动录入岗位',imported?node('div','notice warn','扩展导入的草稿尚未保存，请核对公司、岗位、截止日期与网页地址。'):null,paragraph('BOSS、企业自建官网等未接入的来源，可以粘贴分享链接，也可由扩展提取公开职位信息。','meta'),!imported?paragraph('手动录入草稿仅暂留当前浏览器文档；工作台内切换页面或更新列表不会清除，整页刷新或关闭后不会保留。','meta'):null,manual);
  manualDetails.id='manual-job';manualDetails.open=Boolean(captureDraft||manualJobDraft);
  const routeField=field('job-filter','route','筛选范围',{kind:'select',value:jobRoute,options:[['','全部范围'],['hk','香港实习'],['cn','内地校招'],['intern','所有地区实习'],['graduate','所有地区校招']]});
  qs('select',routeField).addEventListener('change',e=>{jobRoute=e.target.value;resetJobLimits();renderJobs(jobList,jobCount);});
  const searchField=field('job-filter','search','搜索岗位',{kind:'search',value:jobSearch,placeholder:'输入公司、岗位或地点'});
  qs('input',searchField).addEventListener('input',e=>{jobSearch=e.target.value;resetJobLimits();renderJobs(jobList,jobCount);});
  const linkField=field('job-filter','linked','台账关联',{kind:'select',value:jobLinkFilter,options:[['','全部岗位'],['unlinked','未存台账'],['linked','已存台账']]});
  qs('select',linkField).addEventListener('change',e=>{jobLinkFilter=e.target.value;rememberJobLinkFilter(jobLinkFilter);resetJobLimits();renderJobs(jobList,jobCount);});
  const jobSourceOptions=[['','全部来源'],['manual','手动录入／扩展导入'],
    ...state.sources.map(source=>[sourceDraftKey(source),source.company+' · '+(providerLabels[source.provider]||source.provider)+' · '+source.board])];
  if(jobSource&&!jobSourceOptions.some(([value])=>value===jobSource)){
    jobSourceOptions.push([jobSource,'原选来源已不存在（请重新选择）']);
  }
  const jobSourceField=field('job-filter','source','岗位来源',{kind:'select',value:jobSource,options:jobSourceOptions});
  qs('select',jobSourceField).addEventListener('change',e=>{jobSource=e.target.value;rememberJobSourceFilter(jobSource);resetJobLimits();renderJobs(jobList,jobCount);});
  const sortField=field('job-filter','sort','岗位排序',{kind:'select',value:jobSort,options:[['','默认顺序'],['deadline-asc','截止日期：早到晚']]});
  qs('select',sortField).addEventListener('change',e=>{jobSort=e.target.value;resetJobLimits();renderJobs(jobList,jobCount);});
  const only=node('input');only.type='checkbox';only.checked=openOnly;only.addEventListener('change',()=>{openOnly=only.checked;resetJobLimits();renderJobs(jobList,jobCount);});
  const resetFilters=btn('恢复默认筛选',()=>{
    jobRoute='';jobSearch='';jobLinkFilter='';jobSource='';openOnly=true;
    rememberJobLinkFilter(jobLinkFilter);
    rememberJobSourceFilter(jobSource);
    qs('select',routeField).value='';
    qs('input',searchField).value='';
    qs('select',linkField).value='';
    qs('select',jobSourceField).value='';
    only.checked=true;
    resetJobLimits();
    renderJobs(jobList,jobCount);
    qs('input',searchField).focus();
  },'small');
  resetFilters.title='清空关键词、范围、岗位来源和台账关联，恢复只看开放岗位；保留排序与录入草稿';
  const jobCount=shortMeta();jobCount.id='job-result-status';
  jobCount.setAttribute('role','status');
  jobCount.setAttribute('aria-atomic','true');
  const jobList=node('div');jobList.id='job-result-list';
  const jobHolder=node('div','',jobCount,jobList);jobHolder.id='job-results';
  renderJobs(jobList,jobCount);
  return [head('工作台 / 02','公司与岗位','收藏招聘入口，监测公开职位，把值得投的岗位放进台账。',[btn('检查全部招聘源',()=>mutate('/api/source/check',{},r=>checkMessage(r)),'primary')]),
    node('div','grid equal stack',card('目标公司',paragraph('添加公司官网和校招入口。','meta'),companyForm,companyFilter,companyHolder),card('招聘来源',paragraph('仅检查公开招聘接口，不登录、不绕过站点限制。','meta'),sourceForm,node('div','inline',sourceFilter,sourceHealth),sourceHolder)),
    card('可投岗位',paragraph('公开招聘接口不一定提供毕业或到岗条件；职位详情和资格以原始入口为准。','meta'),node('div','inline',routeField,searchField,jobSourceField,linkField,sortField,node('label','check',only,'只看开放岗位'),resetFilters),jobHolder,manualDetails)];
}
function checkMessage(r){
  const results=r?.results||[];
  if(!results.length)return state.sources.length&&state.sources.every(s=>s.enabled===0)?'所有招聘来源均已暂停。恢复其中一个后再检查。':'还没有可检查的招聘来源。请先添加一个。';
  const paused=results.filter(x=>x.paused);
  const skipped=results.filter(x=>x.skipped&&!x.paused);
  const errors=results.filter(x=>!x.skipped&&x.error);
  const completed=results.filter(x=>!x.skipped&&!x.error);
  const openings=completed.reduce((sum,x)=>sum+Number(x.new||0)+Number(x.reopened||0),0);
  const baseline=completed.filter(x=>x.baseline).length;
  const uncertain=completed.reduce((sum,x)=>sum+Number(x.unverified||0),0);
  const statements=[];
  if(completed.length)statements.push(openings?'发现 '+openings+' 个新开或重新开放岗位':'已完成的检查未发现新开或重新开放岗位');
  else statements.push('本次未完成任何来源检查');
  if(baseline)statements.push(baseline+' 个来源已建立基线');
  if(uncertain)statements.push('有 '+uncertain+' 项暂不可核实，保留最后状态');
  if(paused.length)statements.push(paused.length+' 个来源已暂停，未检查');
  if(skipped.length)statements.push(skipped.length+' 个来源已跳过（来源已删除、重建或请求已过期；旧结果未写入）');
  if(errors.length)statements.push(errors.length+' 个来源失败，具体原因见来源列表');
  if(completed.length)statements.push('可在总览查看提醒');
  return '检查结束：'+statements.join('；')+'。';
}
function matchesFields(query,values){
  const normalize=value=>String(value??'').normalize('NFKC').toLowerCase();
  const terms=normalize(query).trim().split(/\s+/).filter(Boolean);
  const fields=values.map(normalize);
  return terms.every(term=>fields.some(value=>value.includes(term)));
}
function recordSearch(query,includeResume=false){
  const normalize=value=>String(value??'').normalize('NFKC').toLowerCase();
  const terms=normalize(query).trim().split(/\s+/).filter(Boolean);
  return record=>{
    const fields=[record.company,record.title,record.location,record.requisition,...(includeResume?[record.resume_label]:[])].map(normalize);
    return terms.every(term=>fields.some(value=>value.includes(term)));
  };
}
// Canonical display label first. Treat all aliases, including user additions, as literals.
const jobSkillNames=[
  'Python','Java','JavaScript|JS','TypeScript|TS','C++','C#','Golang','Rust','SQL','MySQL','PostgreSQL','SQLite',
  'React','Vue|Vue.js','Node.js|NodeJS','FastAPI','Django','Flask','Spring Boot','REST API|RESTful API|REST APIs',
  'Linux','Git','Docker','Kubernetes|K8s','AWS','Azure','GCP','Redis','Spark','Kafka','CI/CD','GitHub Actions',
  '自动化测试|automated testing|test automation','单元测试|unit testing|unit tests','Playwright','pytest',
  'RAG|检索增强生成|retrieval-augmented generation|retrieval augmented generation','LLM|LLMs|大语言模型|大模型|large language model|large language models',
  'Agent|Agents|智能体','MCP','LangChain','LangGraph','向量数据库|vector database','提示词工程|prompt engineering',
  '机器学习|machine learning','深度学习|deep learning','NLP|自然语言处理','PyTorch','TensorFlow','Pandas','NumPy',
  '数据分析|data analysis','数据可视化|data visualization','Excel','Power BI','Tableau','沟通能力|communication skills','团队协作|teamwork',
];
function jobSkillScanner(extra){
  const aliases=new Map();
  for(const entry of jobSkillNames){
    const [name,...others]=entry.split('|');
    for(const word of [name,...others])aliases.set(word.toLowerCase(),name);
  }
  for(const word of extra.normalize('NFKC').split(/[,、;\n]/).map(v=>v.trim()).filter(Boolean)){
    if(!aliases.has(word.toLowerCase()))aliases.set(word.toLowerCase(),word);
  }
  const terms=[...aliases.keys()].sort((a,b)=>b.length-a.length).map(v=>v.replace(/[.*+?^$(){}|[\]\\]/g,'\\$&'));
  const pattern=new RegExp('(?<![a-z0-9_])(?:'+terms.join('|')+')(?![a-z0-9_])','gi');
  return text=>Array.from(text.normalize('NFKC').matchAll(pattern),m=>aliases.get(m[0].toLowerCase()));
}

function resumeEvidence(profile,scan){
  const resume=profile.resume_details||{}, evidence=new Map();
  let hasResume=false;
  function index(source,text,experience){
    if(!text?.trim())return;
    hasResume=true;
    for(const part of text.split(/[\n。；;！？!?]|\.(?=\s|$)|[,，](?=\s*(?:未|没有|不会|不熟悉|从未|尚未|计划学习|never|not|no experience))/i)){
      const quote=part.trim();
      if(/未使用|未接触|未掌握|(?:没有|无).{0,32}(?:经验|使用|接触)|不熟悉|不会|从未|尚未|计划学习|\b(?:not|never|no experience|without)\b/i.test(quote))continue;
      const action=experience&&/开发|设计|实现|编写|搭建|负责|构建|部署|维护|优化|训练|评估|完成|测试了|分析了|集成|\b(?:built|developed|implemented|created|designed|wrote|deployed|maintained|optimized|trained|evaluated|tested|integrated|automated|analyzed)\b/i.test(quote);
      for(const skill of scan(quote)){
        const prev=evidence.get(skill);
        if(!prev||action&&prev.status==='mention')evidence.set(skill,{status:action?'evidence':'mention',source,quote});
      }
    }
  }
  for(const [key,label] of [['projects','项目'],['internships','实习'],['work_experience','工作'],['campus_experience','校园经历']]){
    (resume[key]||[]).forEach((r,i)=>{
      const source=label+' · '+(r.name||r.company||r.organization||'第 '+(i+1)+' 条');
      for(const text of [r.responsibilities,r.description,r.work_content,r.personal_responsibility])index(source,text,true);
    });
  }
  index('项目简介',profile.project_summary,true);
  for(const key of ['skills','skill_technical','skill_software','skill_language','skill_soft'])index('简历技能栏',resume[key],false);
  return {evidence,hasResume};
}

function compareRequirements(jd,profile,extra=''){
  const scan=jobSkillScanner(extra);
  const {evidence,hasResume}=resumeEvidence(profile,scan);
  const requirements=new Map(), unrecognized=[];
  const optional=/加分|优先|非必[须需]|可选|\b(?:preferred|optional|bonus|a plus|nice[- ]to[- ]have)\b/i;
  const required=/必[须需备]|硬性|任职要求|岗位要求|最低要求|^要求|\b(?:required|requirements|must|essential|minimum)\b/i;
  const excluded=/不要求|无需|不需要|\bnot required\b|\bno\b.{0,45}\brequired\b/i;
  const priority=(line,fallback)=>optional.test(line)?2:required.test(line)?0:fallback;
  function addClause(line,level){
    if(excluded.test(line))return;
    const names=[...new Set(scan(line))];
    if(!names.length){unrecognized.push(line);return;}
    // Keep alternatives together so one supported choice doesn't create spurious gaps.
    const groups=/或|任选|至少一种|\bor\b/i.test(line)
      ?line.split(/\band\b|以及|并且|且|和/i).map(part=>[...new Set(scan(part))])
      :names.map(name=>[name]);
    for(const group of groups){
      if(!group.length)continue;
      const skill=group.join(' 或 ');
      if(requirements.has(skill)&&requirements.get(skill).level<=level)continue;
      const hits=group.map(name=>evidence.get(name)).filter(Boolean);
      const best=hits.find(h=>h.status==='evidence')||hits[0]||{status:'missing'};
      requirements.set(skill,{skill,line,level,...best});
    }
  }
  let section=1;
  // Imported summaries can flatten section breaks to spaces.
  for(const raw of jd.split(/[\n。；;•]|\.(?=\s|$)|\s+(?=(?:加分项?|必备技能|必备|岗位要求|任职要求|preferred(?: qualifications)?|required|requirements|nice to have)\s*[:：])/i)){
    const line=raw.trim();
    if(!line)continue;
    if(/^(?:任职要求|岗位要求|要求|加分项?|优先条件|必备技能|岗位职责|职责|preferred qualifications|minimum qualifications|requirements|qualifications|preferred|required|nice[- ]to[- ]have|responsibilities)[:：]?$/i.test(line)){
      section=priority(line,1);
      continue;
    }
    const clauses=line.split(/[,，]/).map(s=>s.trim()).filter(Boolean);
    // A list may share a heading, or change priorities mid-sentence.
    if(clauses.slice(1).some(c=>optional.test(c)||required.test(c)||excluded.test(c))||excluded.test(clauses[0])||/或|\bor\b/i.test(clauses[0])){
      let level=section;
      for(const c of clauses){
        if(!excluded.test(c))level=priority(c,level);
        addClause(c,level);
      }
    }else addClause(line,priority(line,section));
  }
  const rank={missing:0,mention:1,evidence:2};
  const items=[...requirements.values()].sort((a,b)=>a.level-b.level||rank[a.status]-rank[b.status]);
  return {items,hasResume,unrecognized};
}

function gapAdvice(item){
  if(item.status==='mention')return '补项目证据：写明你用 '+item.skill+' 做了什么、如何验证，附真实结果。';
  if(item.status==='evidence')return '核对个人贡献、熟练度和年限是否符合原文。';
  const practice={
    RAG:'做一次带引用的文档问答，记录命中和失败样例。',
    Python:'写一个岗位要求解析脚本，用正常、缺失和冲突输入验证。',
    SQL:'用模拟投递表做连接与分组统计，核对重复记录。',
    Docker:'容器化一个小服务，验证从空环境启动与访问。',
    Agent:'实现一次工具调用，测试失败重试和停止条件。',
  };
  return '先核对是否做过，有则补经历。否则'+(Object.hasOwn(practice,item.skill)?practice[item.skill]:'围绕「'+item.skill+'」做一个符合岗位要求的练习，留下可复现的结果。');
}

function jobGapPanel(job){
  const panel=details('岗位能力差距分析');
  const body=node('div','job-gap');
  panel.append(body);
  let ready=false;
  panel.addEventListener('toggle',()=>{
    if(!panel.open||ready)return;
    ready=true;
    const key='job-gap-'+job.id;
    const jd=field(key,'jd','岗位要求原文',{kind:'textarea',maxLength:16000,value:[job.description,job.eligibility,job.start].filter(Boolean).join('\n'),
      placeholder:'粘贴职位描述中的必备条件和加分项',
      hint:'摘要可能不全，可替换为完整 JD。仅本页临时分析，切换页面或筛选会重置，不改岗位或简历。'});
    const extra=field(key,'extra','补充识别词（可选）',{placeholder:'如 Kotlin、Figma，需出现在上方原文'});
    const output=node('div','gap-result');
    output.setAttribute('aria-live','polite');
    const profile=state.profile||{};
    function analyze(){
      const text=qs('textarea',jd).value;
      const {items,hasResume,unrecognized}=compareRequirements(text,profile,qs('input',extra).value);
      output.replaceChildren();
      if(!items.length)output.append(empty(text.trim()?'未识别出技能。可补充原文中的关键词，资格与到岗条件请单独核对。':'请先粘贴岗位要求。'));
      if(!hasResume){
        output.append(paragraph('未找到已保存的项目、经历或技能，暂不判断缺口。先到「资料与填表」导入或补充简历并保存。','meta'),btn('填写简历资料',()=>setTab('profile'),'small'));
      }
      if(!items.length||!hasResume)return;
      const gaps=items.filter(i=>i.status!=='evidence');
      const next=gaps[0];
      output.append(node('div','gap-next',node('strong','',next?'优先补 · '+next.skill:'先核对项目证据'),
        paragraph(next?gapAdvice(next):'各识别词都有相关经历，请逐条核对岗位要求。','meta')),
        shortMeta('相关经历 '+(items.length-gaps.length)+' 项','待补 '+gaps.length+' 项','必备优先于一般要求和加分项，同级先看未找到的词'));
      output.append(node('ol','gap-list',items.map(i=>node('li','',
        node('strong','',i.skill),' ',badge(['必备','一般','加分'][i.level]),' ',
        badge({missing:'未见证据',mention:'仅提及',evidence:'有相关经历'}[i.status],{missing:'deadline',mention:'offer',evidence:'active'}[i.status]),
        paragraph('岗位原文 · '+i.line,'meta'),
        i.quote?paragraph((i.status==='evidence'?'证据线索 · ':'提及位置 · ')+i.source+' · '+i.quote):null,
        paragraph(gapAdvice(i),'meta')))));
      if(unrecognized.length)output.append(details('未识别技能的原文 · '+unrecognized.length+' 段',unrecognized.map(line=>paragraph(line,'meta'))));
    }
    const review=[job.eligibility,job.start].filter(Boolean).join(' · ');
    const personal=[profile.degree,profile.graduation&&'毕业 '+profile.graduation,profile.available_from&&'到岗 '+profile.available_from].filter(Boolean).join(' · ');
    body.append(jd,extra,btn('重新分析',analyze,'small'),
      paragraph('只读对照本页已保存的简历。按原词和常见别名找线索，未写不等于不会。学历、工签、到岗和年限请人工核实。','meta'));
    if(review)body.append(paragraph('岗位资格与到岗 · '+review,'meta'),
      paragraph('简历学历、毕业与可到岗时间 · '+(personal||'未填写'),'meta'));
    body.append(output);
    for(const input of [qs('textarea',jd),qs('input',extra)])input.addEventListener('input',()=>output.replaceChildren(paragraph('要求已更改，点击「重新分析」更新结果。','meta')));
    analyze();
  });
  return panel;
}

function resetJobLimits(){jobLimit=jobPageSize;jobReviewLimit=jobPageSize;}
function sortJobs(rows){
  if(jobSort!=='deadline-asc')return rows;
  const keys=rows.map(job=>{
    const value=fieldDate(job.deadline);
    const valid=/^\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2})?$/.test(value);
    return {job,day:valid?value.slice(0,10):'',time:valid?value.slice(11):''};
  });
  return keys.sort((a,b)=>{
    if(!a.day||!b.day)return Number(!a.day)-Number(!b.day);
    const day=a.day.localeCompare(b.day);
    if(day)return day;
    // An unconfirmed time belongs after timed deadlines on that day.
    if(!a.time||!b.time)return Number(!a.time)-Number(!b.time);
    return a.time.localeCompare(b.time);
  }).map(x=>x.job);
}
function renderJobs(target,summary,reveal=null){
  const appsById=new Map(state.applications.map(a=>[String(a.id),a]));
  const appFor=j=>j.application_id==null?null:appsById.get(String(j.application_id));
  const source=jobSource&&jobSource!=='manual'?state.sources.find(s=>sourceDraftKey(s)===jobSource):null;
  const pool=state.jobs.filter(j=>!openOnly||j.active!==false&&j.active!==0)
    .filter(j=>!jobSource||(jobSource==='manual'?j.board_id==null:source&&equalId(j.board_id,source.id)))
    .filter(recordSearch(jobSearch))
    .filter(j=>!jobLinkFilter||(jobLinkFilter==='linked'?Boolean(appFor(j)):!appFor(j)));
  const rows=pool.filter(j=>jobRoute==='hk'?j.career_type==='intern'&&j.location_review?.hk_onsite===true:jobRoute==='cn'?j.career_type==='graduate'&&(['mainland','both'].includes(j.region)||!j.region&&mainlandCandidate(j.location)):!jobRoute||j.career_type===jobRoute);
  const review=jobRoute==='hk'?pool.filter(j=>j.career_type==='intern'&&j.location_review?.requires_review):[];
  const visible=sortJobs(rows).slice(0,jobLimit), visibleReview=sortJobs(review).slice(0,jobReviewLimit);
  const count=(jobRoute==='hk'?'正文支持香港实地实习 ':'匹配 ')+rows.length+' 个岗位'
    +(visible.length<rows.length?' · 已显示 '+visible.length+' 个':'')
    +(review.length?' · 地点待复核 '+review.length+' 个'+(visibleReview.length<review.length?'（已显示 '+visibleReview.length+' 个）':''):'');
  // Update an existing live region. Replacing it along with the list can
  // silently lose the count announcement while focus stays in a filter.
  if(summary.textContent!==count)summary.textContent=count;
  target.replaceChildren();
  const renderRow=j=>{
    const app=appFor(j);
    return row([node('strong','',j.title),' ',badge(typeLabels[j.career_type]||typeLabels.other),j.active===false||j.active===0?badge('已下架','closed'):null,
    app?badge('台账：'+statusName(app.status),app.status):null,
    shortMeta(j.company,'原地点：'+(j.location||'未标注'),j.requisition?'编号 '+j.requisition:null,j.deadline?'截止 '+niceDate(j.deadline):null),
    j.source_verification?paragraph(j.source_verification.message,'meta'):null,
    j.source_verification?.closure_evidence?paragraph('关闭核实记录：'+j.source_verification.closure_evidence.reason+' · '+j.source_verification.closure_evidence.confirmed_at,'meta'):null,
    j.source_verification?.close_token?btn('核对原页后确认关闭',()=>{if(window.confirm('请先打开职位详情，确认原页明确说明此岗位已关闭。接口空列表、超时或页面打不开不算关闭证据。确认关闭「'+j.title+'」？'))return mutate('/api/job/confirm-closed',{id:j.id,token:j.source_verification.close_token,reviewed:true,evidence_url:j.url,reason:'用户核对原职位页明确显示岗位已关闭'},'已按人工核实证据关闭岗位；投递记录未改。');},'small'):null,
    j.identity_review?paragraph(j.identity_review,'meta'):null,
    j.location_review?node('div','',badge(j.location_review.requires_review?'地点待复核':j.location_review.hk_onsite?'正文支持香港实习':'地点信息'),paragraph(j.location_review.reason,'meta'),details('地点证据与来源',list(j.location_review.evidence.map(e=>row(paragraph(e.source+'：'+e.quote,'meta')))))):null,
    j.eligibility?shortMeta('毕业要求：'+j.eligibility):null,j.start?shortMeta('到岗条件：'+j.start):null,j.description?details('查看摘要',paragraph(j.description.slice(0,600),'meta')):null,
    jobGapPanel(j)],link('职位详情',j.url,'btn small'),app?btn('查看投递记录',()=>{goTrack(app);qs('#app-company')?.focus({preventScroll:true});},'small'):btn('存到投递台账',async()=>{
      await mutate('/api/job/save',{id:j.id},'已存入投递台账。');
      if(tab==='discovery'&&jobLinkFilter==='unlinked')qs('#job-filter-linked')?.focus({preventScroll:true});
    },'small'));
  };
  const more=(kind,label,visibleCount,total)=>{
    if(visibleCount>=total)return null;
    const button=btn(label,()=>{
      if(kind==='jobs')jobLimit+=jobPageSize;
      else jobReviewLimit+=jobPageSize;
      // Render both lists, but hand keyboard focus to the start of this newly
      // revealed batch. The moved/disappearing button is after the new rows.
      renderJobs(target,summary,{kind,index:visibleCount});
    },'small');
    button.id=kind+'-more';
    return node('div','actions',button);
  };
  target.tabIndex=-1;
  let firstNewRow=null;
  const renderList=(kind,jobs)=>{
    const rendered=jobs.map(renderRow);
    if(reveal?.kind===kind)firstNewRow=rendered[reveal.index]||null;
    return list(rendered);
  };
  if(rows.length){
    target.append(renderList('jobs',visible));
    const additional=more('jobs','显示更多岗位',visible.length,rows.length);
    if(additional)target.append(additional);
  }else target.append(empty('没有符合当前筛选的明确岗位。可查看待复核项、调整条件或点击「恢复默认筛选」。'));
  if(review.length){
    const section=node('section','details',node('h3','','地点待复核（不计入香港实地实习）：'+review.length+' 个'+(visibleReview.length<review.length?' · 已显示 '+visibleReview.length+' 个':'')),paragraph('仍可查看、手动核对和收藏；没有删除或覆盖原地点。','meta'),renderList('review',visibleReview),more('review','显示更多待复核岗位',visibleReview.length,review.length));
    section.id='job-review-results';section.tabIndex=-1;target.append(section);
  }
  if(firstNewRow){
    // Programmatic focus keeps the row out of the ordinary tab order. The
    // next Tab reaches its first interactive child; scroll to the added row.
    firstNewRow.tabIndex=-1;
    firstNewRow.focus();
  }
}

function tracking(){
  const a=state.applications.find(a=>equalId(a.id,currentEdit))||{};
  const searchField=field('app-filter','search','搜索记录',{kind:'search',value:search,placeholder:'输入公司、岗位、地点、编号或简历版本'});
  const filterField=field('app-filter','status','当前状态',{kind:'select',value:statusFilter,options:[['','全部状态'],...Object.entries(statusLabels)]});
  const typeField=field('app-filter','career_type','岗位类型',{kind:'select',value:applicationTypeFilter,options:[['','全部类型'],...Object.entries(typeLabels)]});
  const fromField=field('app-filter','submitted-from','投递日期起',{kind:'date',value:submittedFrom});
  const toField=field('app-filter','submitted-to','投递日期止',{kind:'date',value:submittedTo});
  const dateModeField=field('app-filter','submission-date','实际投递日期',{kind:'select',value:submissionDateMode,
    options:[['','不限'],['unknown','仅待核对']]});
  const dateMode=qs('select',dateModeField);
  const from=qs('input',fromField), to=qs('input',toField);
  const dateMessage=paragraph('','meta');dateMessage.id='submission-date-feedback';
  dateMessage.setAttribute('aria-live','polite');
  for(const input of [from,to])input.setAttribute('aria-describedby',dateMessage.id);
  const sortField=field('app-filter','sort','显示排序',{kind:'select',value:applicationSort,options:[['updated','最近更新'],['submitted-desc','投递时间：新到旧'],['submitted-asc','投递时间：旧到新'],['schedule-asc','最早日程：早到晚']]});
  const holder=node('div');holder.id='application-results';holder.tabIndex=-1;
  const bulkCalendarActions=node('div');
  function syncBulkCalendar(){
    const available=state.applications.some(hasCalendarDates);
    if(available===Boolean(bulkCalendarActions.children.length))return;
    bulkCalendarActions.replaceChildren(...(available?[node('div','actions',bulkCalendarLink(),
      paragraph('包含全部仍有日程的记录（含过去日期），不受列表筛选影响；仅下载，不自动同步。','subtle'))]:[]));
  }
  // Facets show all keyword/type/date matches (including hidden pages), ignoring the
  // current status filter so users can jump directly to another stage.
  const facets=[['','全部'],...Object.entries(statusLabels)].map(([status,label])=>{
    const button=btn(label,()=>{
      statusFilter=status;
      qs('select',filterField).value=status;
      applicationLimit=applicationPageSize;
      renderResults();
    },'small view-choice');
    button.id='app-facet-'+(status||'all');
    button.setAttribute('aria-controls',holder.id);
    return {status,label,button};
  });
  const facetGroup=node('div','actions',facets.map(f=>f.button));
  facetGroup.setAttribute('role','group');
  facetGroup.setAttribute('aria-label','按状态快速筛选');
  const renderResults=(revealFrom=null)=>{
    const dateError=submissionDateError();
    const unknown=submissionDateMode==='unknown';
    from.disabled=to.disabled=unknown;
    dateMessage.textContent=dateError||(unknown?'仅显示未填写或只有推算日期的流程记录，不含待投递。':'按香港日期筛选，含首尾两天；未填写或仅有推算日期的投递不会计入。');
    for(const input of [from,to]){
      if(dateError)input.setAttribute('aria-invalid','true');else input.removeAttribute('aria-invalid');
    }
    const candidates=applicationCandidates();
    const counts=new Map();
    for(const a of candidates)counts.set(a.status,(counts.get(a.status)||0)+1);
    for(const {status,label,button} of facets){
      button.textContent=label+' '+(status?counts.get(status)||0:candidates.length);
      button.setAttribute('aria-pressed',String(status===statusFilter));
    }
    syncBulkCalendar();
    renderApplications(holder,revealFrom,candidates,renderResults,syncEditorFromBoard,openEditor);
  };
  const switches=['list','board'].map(view=>{
    const b=btn(view==='list'?'列表':'看板',()=>{
      applicationView=view;
      switches.forEach((x,i)=>x.setAttribute('aria-pressed',String((i===0?'list':'board')===view)));
      renderResults();
    },'view-choice');
    b.setAttribute('aria-pressed',String(view===applicationView));
    b.setAttribute('aria-controls',holder.id);
    return b;
  });
  const viewPicker=node('div','view-switch',switches);viewPicker.setAttribute('role','group');viewPicker.setAttribute('aria-label','投递查看方式');
  renderResults();
  qs('input',searchField).addEventListener('input',e=>{search=e.target.value;applicationLimit=applicationPageSize;renderResults();});
  qs('select',filterField).addEventListener('change',e=>{statusFilter=e.target.value;applicationLimit=applicationPageSize;renderResults();});
  qs('select',typeField).addEventListener('change',e=>{applicationTypeFilter=e.target.value;applicationLimit=applicationPageSize;renderResults();});
  qs('select',sortField).addEventListener('change',e=>{applicationSort=e.target.value;applicationLimit=applicationPageSize;renderResults();});
  from.addEventListener('change',()=>{submittedFrom=from.value;applicationLimit=applicationPageSize;renderResults();});
  to.addEventListener('change',()=>{submittedTo=to.value;applicationLimit=applicationPageSize;renderResults();});
  dateMode.addEventListener('change',()=>{
    submissionDateMode=dateMode.value;
    if(submissionDateMode==='unknown'){submittedFrom=submittedTo=from.value=to.value='';}
    applicationLimit=applicationPageSize;
    renderResults();
  });
  const clearFilters=btn('清除筛选',()=>{
    search='';statusFilter='';applicationTypeFilter='';submittedFrom='';submittedTo='';applicationLimit=applicationPageSize;
    qs('input',searchField).value='';
    qs('select',filterField).value='';
    qs('select',typeField).value='';
    submissionDateMode=dateMode.value='';
    from.value='';to.value='';
    renderResults();
    qs('input',searchField).focus();
  },'small');
  clearFilters.title='清空关键词、状态、岗位类型及日期；保留排序、查看方式及编辑草稿';
  const resumeExamples=[state.profile?.resume_zh,state.profile?.resume_en].filter(Boolean)
    .map(x=>String(x).split(/[\\/]/).filter(Boolean).slice(-1)[0]).filter(Boolean);
  const editorCalendar=node('div','calendar-action',calendarContents(a));editorCalendar.id='editor-calendar';
  const editorFields={};
  const estimatedSubmission=a.date_precision?.submitted_at==='estimated'&&Boolean(a.submitted_at);
  const editorForm=form(node('div','fields',
      field('app','company','公司',{value:a.company,required:true}),
      field('app','title','岗位名称',{value:a.title,required:true}),
      field('app','requisition','岗位编号',{value:a.requisition}),
      field('app','location','工作地点',{value:a.location}),
      field('app','career_type','岗位类型',{kind:'select',value:a.career_type||'other',options:Object.entries(typeLabels)}),
      field('app','status','当前状态',{kind:'select',value:a.status||'saved',options:Object.entries(statusLabels)}),
      field('app','submitted_at','实际投递时间（香港，可留空）',{value:fieldDate(a.submitted_at),placeholder:'2026-11-01 10:00',hint:'填写实际提交申请的时间；不是录入时间或面试时间。不确定请留空。'}),
      estimatedSubmission?field('app','confirm-submission-date','确认上方推算值为实际投递时间',{kind:'checkbox',value:'yes',
        hint:'若时间不同，直接改正上方时间。只保存其他字段不会确认推算日期。'}):null,
      field('app','deadline','申请或其他流程截止（香港）',{value:fieldDate(a.deadline),placeholder:'2026-12-01 或 2026-12-01 18:00',hint:a.status==='interview'&&a.deadline?'原截止保留供核对。如果招聘方要求限时回复，请填写面试回复期限。':''}),
      field('app','interview_at','面试时间（香港）',{value:fieldDate(a.interview_at),placeholder:'2026-12-01 18:00'}),
      field('app','interview_reply_by','面试回复期限（香港，可留空）',{value:fieldDate(a.interview_reply_by),placeholder:'2026-12-01 或 2026-12-01 18:00'}),
      field('app','resume_label','实际使用的简历版本',{value:a.resume_label,full:true,placeholder:'例如：英文简历 v3',hint:resumeExamples.length?'资料库版本：'+resumeExamples.join('、'):'只记版本名，不上传文件。'}),
      field('app','follow_up_on','个人跟进日期（香港，可留空）',{kind:'date',value:a.follow_up_on,placeholder:'2026-12-10',hint:'仅已投递、待反馈状态到期时在首页提醒；可修改日期或清空，不影响招聘方截止时间。'}),
      field('app','next_action','下一步',{value:a.next_action,full:true,placeholder:'例如：完成网测；等待回复'}),
      field('app','source_url','来源链接',{kind:'url',value:a.source_url,full:true,placeholder:'https://…'})),
      f=>{
        const d=actualData(f);
        const confirmSubmission=Boolean(f.elements['confirm-submission-date']?.checked);
        delete d['confirm-submission-date'];
        if(a.id){
          const expected={};
          for(const k of Object.keys(editorFields)){
            if(d[k]===editorFields[k].display&&!(k==='submitted_at'&&confirmSubmission))delete d[k];
            else expected[k]=editorFields[k].stored;
          }
          if(!Object.keys(expected).length){announce('没有需要保存的改动。');return;}
          // Status and reply deadline are coupled when an interview ends.
          if(Object.hasOwn(expected,'status')||Object.hasOwn(expected,'interview_reply_by')){
            expected.status=editorFields.status.stored;
            expected.interview_reply_by=editorFields.interview_reply_by.stored;
          }
          d.id=a.id;d.expected_fields=expected;
        }
        return mutate('/api/application',d,'投递记录已保存。',r=>{currentEdit=r.application?.id||r.id||a.id||null;});
      },a.id?'保存修改':'添加记录',
      a.id?[btn('切换到新增',()=>openEditor(null))]:[]);
  for(const [key,display] of Object.entries(actualData(editorForm))){
    if(key!=='confirm-submission-date')editorFields[key]={display,stored:plain(a[key])};
  }
  function openEditor(id){
    if(!equalId(a.id,id)){
      const dirty=Boolean(editorForm.elements['confirm-submission-date']?.checked)||
        Object.entries(actualData(editorForm)).some(([key,value])=>key!=='confirm-submission-date'&&value!==editorFields[key]?.display);
      if(dirty&&!window.confirm('当前投递编辑有未保存的修改。放弃这些修改并切换吗？'))return;
      currentEdit=id;
      render();
    }
    const editor=qs('#editor');
    editor?.scrollIntoView();
    qs('#app-company',editor)?.focus({preventScroll:true});
  }
  function syncEditorFromBoard(before, after){
    if(!after||!equalId(a.id,before.id))return;
    for(const key of ['status','interview_reply_by']){
      const control=editorForm.elements[key], original=editorFields[key];
      if(!original||control.value.trim()!==original.display||original.stored!==plain(before[key]))continue;
      control.value=key==='interview_reply_by'?fieldDate(after[key]):after[key];
      editorFields[key]={display:control.value.trim(),stored:plain(after[key])};
    }
    editorCalendar.replaceChildren(...calendarContents(after));
  }
  const editor=card(a.id?'编辑投递记录':'记录一笔投递',editorForm,editorCalendar,a.id?historyDetails(a):null);
  editor.id='editor';
  const entryGrid=node('div','grid stack',editor,noticeCard(a));
  entryGrid.id='tracking-entry-grid';
  return [head('工作台 / 03','投递追踪','区分每个岗位的状态，改期和延期留在同一条时间线。',[btn('+ 新增记录',()=>openEditor(null),'primary'),link('导出全部投递 CSV','/api/export','btn')]),
    entryGrid,
    card('跨岗位通知回顾',recentNoticeHistory()),
    card('全部投递',node('div','inline',searchField,filterField,typeField,sortField,viewPicker,clearFilters),node('div','inline',dateModeField,fromField,toField),dateMessage,paragraph('按关键词、岗位类型和日期统计各状态（含未展开记录），点击状态快速切换。','subtle'),facetGroup,bulkCalendarActions,holder)];
}
// Use only dates relevant to the current stage, matching calendar scope.
function earliestScheduleDate(a){
  const values=['saved','assessment','offer'].includes(a.status)?[a.deadline]:
    a.status==='interview'?[a.interview_reply_by,a.interview_at]:
    ['submitted','waiting'].includes(a.status)?[a.follow_up_on]:[];
  const dates=values.map(fieldDate).filter(value=>/^\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2})?$/.test(value));
  // Date-only values have no known hour; place after explicitly timed
  // values on the same date without altering any stored date.
  const key=value=>value.length===10?value+' 24:00':value;
  return dates.sort((a,b)=>key(a).localeCompare(key(b)))[0]||'';
}
function sortApplications(rows){
  if(applicationSort==='updated')return rows;
  const direction=applicationSort==='submitted-desc'?-1:1;
  const keys=rows.map(a=>{
    const value=applicationSort==='schedule-asc'?earliestScheduleDate(a):fieldDate(a.submitted_at);
    const valid=/^\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2})?$/.test(value);
    return {a,day:valid?value.slice(0,10):'',time:valid?value.slice(11):''};
  });
  return keys.sort((a,b)=>{
    // Missing dates stay last in both directions. Date-only records have no
    // known time within their local day, so place them after timed entries.
    if(!a.day||!b.day)return Number(!a.day)-Number(!b.day);
    const day=a.day.localeCompare(b.day)*direction;
    if(day)return day;
    if(!a.time||!b.time)return Number(!a.time)-Number(!b.time);
    return a.time.localeCompare(b.time)*direction;
  }).map(x=>x.a);
}
function submissionStamp(a){
  if(a.date_precision?.submitted_at==='estimated')return '投递日期为推算，待核对';
  return stamp(a,'submitted_at','投递')||'投递时间未知';
}
function applicationCandidates(){
  if(submissionDateError())return [];
  return state.applications.filter(a=>!applicationTypeFilter||a.career_type===applicationTypeFilter)
    .filter(recordSearch(search,true)).filter(a=>{
      if(submissionDateMode==='unknown')return a.status!=='saved'&&!recordedSubmissionDay(a);
      if(!submittedFrom&&!submittedTo)return true;
      const day=recordedSubmissionDay(a);
      return day&&(!submittedFrom||day>=submittedFrom)&&(!submittedTo||day<=submittedTo);
    });
}
function renderApplications(target,revealFrom,candidates,renderResults,syncEditorFromBoard,openEditor){
  const rows=sortApplications(candidates.filter(a=>!statusFilter||a.status===statusFilter));
  const visible=rows.slice(0,applicationLimit);
  target.replaceChildren(shortMeta('匹配 '+rows.length+' 条记录'+(visible.length<rows.length?' · 已显示 '+visible.length+' 条':'')));
  if(applicationSort==='schedule-asc')target.append(paragraph('按当前状态相关的最早日程排列（含过去日期、个人跟进；同日未注明时刻置于明确时刻之后，无日程置底）。看板在各状态列内排序。','subtle'));
  if(!rows.length){target.append(empty(state.applications.length?'没有匹配的投递，请调整条件或点击「清除筛选」。':'暂无投递记录。先建立一条投递记录，或导入模拟数据。'));return;}
  if(search.normalize('NFKC').trim()||statusFilter||applicationTypeFilter||submittedFrom||submittedTo||submissionDateMode){
    const params=new URLSearchParams({q:search,status:statusFilter,career_type:applicationTypeFilter});
    if(submissionDateMode)params.set('submission_date',submissionDateMode);
    if(submittedFrom)params.set('submitted_from',submittedFrom);
    if(submittedTo)params.set('submitted_to',submittedTo);
    const url='/api/export?'+params;
    const exportLink=link('导出筛选结果 CSV（'+rows.length+' 条）',url,'btn small');
    exportLink.removeAttribute('target');
    const calendarCount=rows.filter(hasCalendarDates).length;
    const filteredCalendar=calendarCount?link('导出筛选日程 (.ics，'+calendarCount+' 条投递)','/api/calendar/filtered'+url.slice(url.indexOf('?')),'btn small'):null;
    filteredCalendar?.removeAttribute('target');
    if(filteredCalendar)filteredCalendar.title='仅包含匹配投递的现有日程；重复导入可能产生重复日程';
    target.append(node('div','actions',exportLink,filteredCalendar,paragraph('包含全部匹配记录，不限当前显示数量；显示排序不改变导出顺序。'+(calendarCount?' 筛选日程仅包含匹配投递中可导出的日程（含过去日期），不自动同步。':''),'subtle')));
  }
  if(applicationView==='board')target.append(applicationBoard(visible,rows,renderResults,syncEditorFromBoard,openEditor));
  else target.append(list(visible.map(a=>{const item=row([node('strong','',a.title),' ',badge(statusName(a.status),a.status),
    shortMeta(a.company,a.location,a.requisition?'编号 '+a.requisition:null,a.resume_label?'简历 '+a.resume_label:null),
    a.assessment_tasks?.length?details('各测评状态',list(a.assessment_tasks.map(t=>paragraph(t.id+'：'+(t.completed?'已完成，等待结果':'待完成')+(t.deadline?' · '+t.deadline+' · '+(t.precision==='estimated'?'估算':'原记录时间'):''),'meta')))):null,
    shortMeta(submissionStamp(a),a.next_action,deadlineStamp(a),stamp(a,'interview_at','面试'),stamp(a,'follow_up_on','跟进'))],
    link('来源',a.source_url,'btn small'),calendarLink(a),editApplicationButton(a,openEditor));
    item.id='application-row-'+a.id;return item;})));
  if(visible.length<rows.length){
    const more=btn('显示更多投递',()=>{
      applicationLimit+=applicationPageSize;
      renderResults(visible.length);
    },'small');
    more.id='application-more';
    target.append(node('div','actions',more));
  }
  if(revealFrom!==null){
    const added=visible.slice(revealFrom);
    // Board groups reorder records; choose the first added item in actual column/tab order.
    const first=applicationView==='board'?Object.keys(statusLabels).map(status=>added.find(a=>a.status===status)).find(Boolean):added[0];
    const item=first&&qs('#application-row-'+first.id,target);
    if(item){item.tabIndex=-1;item.focus();}
  }
}
function editApplicationButton(a,openEditor){
  return btn('查看／修改',()=>openEditor(a.id),'small');
}
function applicationBoard(applications,matchingApplications,renderResults,syncEditorFromBoard,openEditor){
  const groups=Object.entries(statusLabels).filter(([k])=>!statusFilter||statusFilter===k);
  const totals=new Map();
  for(const a of matchingApplications)totals.set(a.status,(totals.get(a.status)||0)+1);
  const board=node('div','board',groups.map(([status,label])=>{
    const rows=applications.filter(a=>a.status===status);
    const total=totals.get(status)||0;
    const title=node('h3','board-heading',badge(label,status),' ',String(total),rows.length<total?' · 已显示 '+rows.length:'');title.id='board-title-'+status;
    const run=node('section','board-column',title,rows.length?node('ol','board-items',rows.map(a=>{
      const changeStatus=field('board-'+a.id,'status','更新状态',{kind:'select',value:a.status,options:Object.entries(statusLabels)});
      const select=qs('select',changeStatus);
      select.setAttribute('aria-label',a.company+' '+a.title+'：更新状态');
      const update=btn('保存状态',async ()=>{
        const next=select.value;
        if(!Object.hasOwn(statusLabels,next)||next===a.status)return;
        const r=await request('/api/application',{id:a.id,status:next,
          expected_fields:{status:a.status,interview_reply_by:plain(a.interview_reply_by)}});
        const updated=r.application;
        let refreshed=false;
        try{
          const latest=await request('/api/state');
          if(!Array.isArray(latest?.applications))throw new Error('台账列表不可用');
          state={...emptyState(),...latest};
          refreshed=true;
        }catch{
          // The status write was confirmed. A failed secondary read must not
          // impersonate a failed write or discard the rest of the visible ledger.
          state.applications=state.applications
            .map(row=>equalId(row.id,updated.id)?{...row,...updated}:row)
            .sort((left,right)=>right.updated_at.localeCompare(left.updated_at)||right.id-left.id);
        }
        if(tab==='tracking'){
          // Keep unsaved edits in the full editor intact.
          if(equalId(currentEdit,a.id))syncEditorFromBoard(a,updated);
          renderResults();
          (qs('#board-'+a.id+'-status')||qs('#app-filter-status'))?.focus({preventScroll:true});
        }
        announce('已将「'+a.title+'」更新为'+statusName(updated.status)+(refreshed?'。':'；其他记录暂未刷新。'));
      },'small');
      update.disabled=true;
      select.addEventListener('change',()=>{update.disabled=select.value===a.status;});
      const item=node('li','board-item',node('strong','board-title',a.title),shortMeta(a.company,a.location,a.requisition,a.resume_label?'简历 '+a.resume_label:null),
        a.assessment_tasks?.length?details('各测评状态',list(a.assessment_tasks.map(t=>paragraph(t.id+'：'+(t.completed?'已完成，等待结果':'待完成')+(t.deadline?' · '+t.deadline+' · '+(t.precision==='estimated'?'估算':'原记录时间'):''),'meta')))):null,
    shortMeta(submissionStamp(a),a.next_action,deadlineStamp(a),stamp(a,'interview_at','面试'),stamp(a,'follow_up_on','跟进')),
        node('div','actions',editApplicationButton(a,openEditor),calendarLink(a)),node('div','board-update',changeStatus,update));
      item.id='application-row-'+a.id;return item;
    })):paragraph(total?'还有 '+total+' 条记录未展开，请点击显示更多投递。':'暂无记录','board-empty'));
    run.setAttribute('aria-labelledby',title.id);return run;
  }));
  board.tabIndex=0;board.setAttribute('role','region');board.setAttribute('aria-label','按状态组织的投递看板');
  return board;
}
function legacyMidnight(event){
  // Previous versions did not record the precision of sent dates. A stored
  // midnight may mean either date-only or an actual midnight; never guess.
  return event.sent_precision==='legacy'&&/^\d{4}-\d{2}-\d{2}T00:00(?::00(?:\.0+)?)?\+08:00$/.test(event.received_at||'');
}
function historySentLabel(event){
  if(!event.received_at)return '通知发送时间未知';
  if(event.sent_precision==='date'||/^\d{4}-\d{2}-\d{2}$/.test(event.received_at))
    return '通知 '+fieldDate(event.received_at).slice(0,10)+'（未注明时刻）';
  if(legacyMidnight(event))
    return '通知 '+fieldDate(event.received_at).slice(0,10)+'（旧记录，时刻精度未知）';
  return '通知 '+niceDate(event.received_at);
}
function sortHistoryBySent(events){
  const keys=events.map(event=>{
    const raw=String(event.received_at||'');
    const day=fieldDate(raw).slice(0,10);
    const rawDate=/^\d{4}-\d{2}-\d{2}$/.test(raw);
    const dateOnly=rawDate||event.sent_precision==='date'||legacyMidnight(event);
    const time=Date.parse(raw);
    const valid=Number.isFinite(time)&&/^\d{4}-\d{2}-\d{2}$/.test(day)&&
      (rawDate?new Date(time).toISOString().slice(0,10)===raw:/(?:Z|[+-]\d{2}:\d{2})$/i.test(raw));
    return {event,day:valid?day:'',time:valid&&!dateOnly?time:null};
  });
  return keys.sort((a,b)=>{
    if(!a.day||!b.day)return Number(!a.day)-Number(!b.day);
    const day=b.day.localeCompare(a.day);if(day)return day;
    if(a.time===null||b.time===null)return Number(a.time===null)-Number(b.time===null);
    return b.time-a.time;
  }).map(key=>key.event);
}
// Explicit, read-only review of recent confirmed imports. No email body, links
// or edit/session switching, and no implication that historical status is current.
function recentNoticeHistory(){
  const status=paragraph('展开后读取最新确认导入的通知（最多 50 条）。','meta');
  status.setAttribute('role','status');
  status.setAttribute('aria-live','polite');
  const results=node('div');
  // Keep the refresh/retry control and status above the variable-length list.
  // aria-disabled plus the busy guard retains focus while the request is pending.
  const refreshButton=btn('刷新近期通知',null,'small');
  const holder=node('div','',node('div','actions',refreshButton,status),results);
  const box=details('近期确认通知（全部岗位）',holder);
  let busy=false, loaded=false;
  const load=async()=>{
    if(busy)return;
    busy=true;
    refreshButton.setAttribute('aria-disabled','true');
    status.textContent='读取中…';
    try{
      const result=await request('/api/history/recent');
      if(!Array.isArray(result?.events))throw new Error('本地服务没有返回有效的近期通知。');
      results.replaceChildren(node('div','',
        paragraph('按导入时间从新到旧；显示的是通知中的状态，不是岗位当前状态。只含已确认导入的通知，不是完整状态变更记录。','subtle'),
        result.events.length?list(result.events.map(e=>row([
          node('strong','',e.company+' · '+e.title),
          shortMeta(e.requisition?'岗位编号 '+e.requisition:null),
          badge('通知状态：'+statusName(e.status)),' ',badge(e.applied===0?'仅保留历史':'已记录'),
          shortMeta(historySentLabel(e),e.created_at?'导入 '+niceDate(e.created_at):null)
        ]))):empty('尚无已确认导入的通知。'),
        result.has_more?paragraph('仅显示最近 50 条；更早的通知可在单个岗位时间线查看。','meta'):null));
      loaded=true;
      refreshButton.textContent='刷新近期通知';
      status.textContent='已刷新，显示 '+result.events.length+' 条通知'+(result.has_more?'（还有更早的通知）':'')+'。';
    }catch(e){
      status.textContent='读取失败：'+e.message+(loaded?' 仍显示上次读取的结果。':'');
      refreshButton.textContent='重试读取';
    }finally{
      busy=false;
      refreshButton.setAttribute('aria-disabled','false');
    }
  };
  refreshButton.addEventListener('click',load);
  box.addEventListener('toggle',()=>{if(box.open)return load();});
  return box;
}
function historyDetails(application){
  const status=paragraph('展开后读取该岗位的时间线。','meta');
  status.setAttribute('role','status');
  const refreshButton=btn('刷新时间线',null,'small');
  const order=field('history','order','时间线排序',{kind:'select',value:'imported',options:[['imported','导入时间：新到旧'],['sent','通知发送时间：新到旧']],hint:'发送时间未知置于末尾；仅有日期时，不推测具体时刻。'});
  order.hidden=true;
  const select=qs('select',order),content=node('div');
  const box=details('查看时间线',node('div','actions',refreshButton,status),order,content);
  let events=null,busy=false;
  const renderHistory=()=>{
    if(!events)return;
    order.hidden=!events.length;
    if(!events.length){content.replaceChildren(empty('还没有已确认的导入通知。'));return;}
    const sorted=select.value==='sent'?sortHistoryBySent(events):events;
    content.replaceChildren(list(sorted.map(e=>{
      const item=row([node('strong','',statusName(e.status)),' ',badge(e.applied===0||e.applied===false?'仅保留历史':'已记录'),
        shortMeta(historySentLabel(e),e.created_at?'导入 '+niceDate(e.created_at):null),
        e.notes?paragraph(Array.isArray(e.notes)?e.notes.join('；'):e.notes,'meta'):null],link('来源',e.source_url,'btn small'));
      item.id='history-event-'+e.id;return item;
    })));
  };
  const load=async()=>{
    if(busy)return;
    busy=true;
    refreshButton.setAttribute('aria-disabled','true');
    status.textContent='读取中…';
    try{
      const response=await request('/api/history?id='+encodeURIComponent(application.id));
      const rows=Array.isArray(response)?response:response?.events??response?.history;
      if(!Array.isArray(rows))throw new Error('本地服务没有返回有效的时间线。');
      events=rows;renderHistory();
      refreshButton.textContent='刷新时间线';
      status.textContent='已读取 '+events.length+' 条通知。';
    }catch(e){
      status.textContent='读取失败：'+e.message+(events!==null?' 仍显示上次读取的结果。':'');
      refreshButton.textContent='重试读取';
    }finally{
      busy=false;
      refreshButton.setAttribute('aria-disabled','false');
    }
  };
  select.addEventListener('change',renderHistory);
  refreshButton.addEventListener('click',load);
  box.addEventListener('toggle',()=>{if(box.open&&events===null)return load();});
  return box;
}
function readAsBase64(file, max){
  if(file.size>max)throw new Error('文件过大，请换用更小的文件。');
  return new Promise((resolve,reject)=>{
    const r=new FileReader();
    r.onload=()=>{const value=String(r.result);const at=value.indexOf(',');if(at<0)reject(new Error('读取文件失败。'));else resolve(value.slice(at+1));};
    r.onerror=()=>reject(new Error('无法读取文件。'));
    r.readAsDataURL(file);
  });
}
function noticeCard(app){
  const previewHolder=node('div');
  const noticeEntry=form(node('div','fields',
    field('notice','text','粘贴招聘通知',{kind:'textarea',full:true,placeholder:'建议包含主题、公司、岗位和时间；也可以直接选择 .eml 文件。',maxLength:60000}),
    field('notice','eml','或导入邮件文件',{kind:'file',accept:'.eml,message/rfc822',full:true}),
    field('notice','received_at','通知发送时间（香港）',{placeholder:'2026-11-19 10:30',full:true,hint:'用于时序核对和相对日期推算；.eml 默认读取 Date 发送时间，不是本次导入时间。收到后时限需另核对实际收件时间。'}),
    field('notice','source_url','邮件或岗位链接',{kind:'url',placeholder:'https://…',full:true}),
    field('notice','company','公司（可选）',{placeholder:app.company||'不确定可留空'}),
    field('notice','title','岗位名称（可选）',{placeholder:app.title||'不确定可留空'}),
    field('notice','requisition','岗位编号（可选）',{placeholder:app.requisition||'如有就填写',full:true})),
    async f=>{
      previewHolder.replaceChildren();
      const d=actualData(f);const file=f.elements.eml.files[0];
      if(!d.text&&!file)throw new Error('请先粘贴通知内容，或选一个 .eml 文件。');
      if(file)d.eml_base64=await readAsBase64(file,2_000_000);
      const preview=await request('/api/notice/preview',d);
      if(!resumeSchema){
        // A fast preview can finish before the initial ledger load. Never
        // offer confirmation (including creating a new record) on empty startup data.
        while(pendingInitialState&&!resumeSchema){
          const loading=pendingInitialState;
          await loading;
          if(loading===pendingInitialState)break;
        }
        if(!content.contains(f))return;
        if(!resumeSchema)throw new Error('投递列表尚未加载，请加载完成后重新预览。');
      }
      previewHolder.append(renderPreview(preview));
      previewHolder.querySelector('h3')?.focus({preventScroll:true});previewHolder.scrollIntoView({block:'nearest'});
    },'解析并预览');
  return card('导入招聘通知',paragraph('不会连接邮箱或发消息。解析结果可能不准，确认之后才写入台账。','meta'),noticeEntry,previewHolder);
}
function noticeTargetLabel(a){
  return [`#${a.id}`,a.location||'地点未填',statusLabels[a.status]||'状态未知',
    a.company+' / '+a.title,a.requisition].filter(Boolean).join(' · ');
}
function renderPreview({token,notice:n,match:m,retained_reply_deadlines:retained={}}){
  if(!n||!token)throw new Error('没有收到有效的预览结果。');
  if(n.unsent){
    const heading=node('h3','','未发送邮件，不能导入');heading.tabIndex=-1;
    return node('section','details',heading,paragraph('请改用招聘方实际发来的邮件。台账未写入。','meta'));
  }
  const rows=state.applications||[];
  if(n.delivery_report){
    const heading=node('h3','','邮件投递状态报告（仅留存历史）');heading.tabIndex=-1;
    const evidence=[n.company,n.title,n.requisition].filter(Boolean).join(' / ');
    const target=field('review','target','关联已有投递',{kind:'select',required:true,full:true,
      options:[['','请选择对应的已有投递'],...rows.map(a=>[String(a.id),noticeTargetLabel(a)])]});
    const summary=paragraph('','meta');summary.id='review-selected-target';summary.setAttribute('role','status');
    const select=target.querySelector('select');select.setAttribute('aria-describedby',summary.id);target.append(summary);
    const updateSummary=()=>{const a=rows.find(x=>equalId(x.id,select.value));summary.hidden=!a;summary.textContent=a?'已选投递：'+noticeTargetLabel(a):'';};
    select.addEventListener('input',updateSummary);select.addEventListener('change',updateSummary);updateSummary();
    return node('section','details',heading,
      paragraph('这是邮件系统的送达或退信报告，不是招聘结果。不会新建岗位、修改当前状态或日程。','meta'),
      evidence?paragraph('识别到的岗位：'+evidence,'meta'):null,
      n.warnings?.length?node('div','notice warn',n.warnings.join('\n')):null,
      n.evidence?.length?details('判断证据（仅文本）',list(n.evidence.map(e=>row(paragraph(e.source+' / '+e.field+'：'+e.quote))))):null,
      form(node('div','fields',target,
        field('review','review_confirmed','已核对原邮件及所选岗位，仅留存历史',{kind:'checkbox',value:'yes',full:true})),
        f=>{
          if(!f.elements.target.value||!f.elements.review_confirmed.checked)throw new Error('请选择已有投递并勾选已复核。');
          return mutate('/api/notice/apply',{token,application_id:f.elements.target.value,overrides:{review_confirmed:true}},
            r=>r.duplicate?'该通知已导入过，没有重复写入。':'投递状态报告已留存，未变更当前投递或日程。',
            r=>{currentEdit=r.application?.id||f.elements.target.value;});
        },'确认仅留存历史'));
  }
  const options=n.assessment_completion?[['','请选择对应的已有投递']]:[['','请选择对应岗位或新建'],['__new','新建投递记录']];
  options.push(...rows.map(a=>[String(a.id),noticeTargetLabel(a)]));
  const exact=rows.find(a=>equalId(a.id,m?.match_id));
  const selection=exact&&!m?.ambiguous?String(exact.id):'';
  const title=node('h3','','确认本次导入');title.tabIndex=-1;
  const warning=[...(Array.isArray(n.warnings)?n.warnings:[]),m?.ambiguous?(m.reason||'匹配不明确，必须由你复核。'):!selection?'没有自动关联，请核对要写入的岗位。':''].filter(Boolean);
  const oldVals={company:plain(n.company),title:plain(n.title),requisition:plain(n.requisition),status:n.has_explicit_status===false?'':plain(n.status),deadline:fieldDate(n.deadline),interview_at:fieldDate(n.interview_at),interview_reply_by:fieldDate(n.interview_reply_by),next_action:plain(n.next_action)};
  const targetField=field('review','target','写入哪个岗位',{kind:'select',value:selection,required:true,full:true,options});
  const targetSummary=paragraph('','meta');
  targetSummary.id='review-selected-target';targetSummary.setAttribute('role','status');
  targetField.querySelector('select').setAttribute('aria-describedby',targetSummary.id);
  targetField.append(targetSummary);
  function syncTargetSummary(f){
    const chosen=rows.find(a=>equalId(a.id,f.elements.target.value));
    targetSummary.hidden=!chosen;
    targetSummary.textContent=chosen?'已选投递：'+noticeTargetLabel(chosen):'';
  }
  const replyHint=paragraph('','meta');replyHint.id='review-retained-reply';replyHint.setAttribute('role','status');
  const replyChoice=node('div','field full',replyHint,
    field('review','clear_interview_reply','清除旧的面试回复期限',{kind:'checkbox',value:'yes'}));
  const replyCheckbox=replyChoice.querySelector('input');
  replyCheckbox.setAttribute('aria-describedby',replyHint.id);
  function syncReplyChoice(f, reset=false){
    const {target,status,interview_at,interview_reply_by}=f.elements;
    const deadline=Object.hasOwn(retained,target.value)?retained[target.value]:'';
    const show=Boolean(deadline&&status.value===oldVals.status&&interview_at.value.trim()===oldVals.interview_at&&!interview_reply_by.value.trim());
    replyChoice.hidden=!show;replyCheckbox.disabled=!show;
    if(reset||!show)replyCheckbox.checked=false;
    replyHint.textContent=show?'新通知没有回复期限。默认保留台账中的旧期限（香港时间）：'+fieldDate(deadline)+'。仅在确认旧期限不再适用时清除。':'';
  }
  const section=node('section','details',title,
    paragraph(selection?'建议关联：'+noticeTargetLabel(exact):'当前没有自动匹配。','meta'),
    shortMeta(({high:'提取置信度：高',medium:'提取置信度：中',low:'提取置信度：低'})[n.confidence],n.received_at?'通知发送时间 '+niceDate(n.received_at):''),
    n.timing_evidence?paragraph('发送：'+(n.timing_evidence.sent_at||'未知')+'；预约：'+(n.timing_evidence.event_at||'未识别')+'；实际投递：'+n.timing_evidence.applications.map(a=>'#'+a.id+' '+(a.submitted_at||'未知')).join(' / '),'meta'):null,
    warning.length?node('div','notice warn',warning.join('\n')):null,
    n.notes?paragraph(Array.isArray(n.notes)?n.notes.join('；'):n.notes,'meta'):null,
    Array.isArray(n.evidence)&&n.evidence.length?details('判断证据（仅文本，不打开邮件资源）',list(n.evidence.map(e=>row(paragraph(e.source+' / '+({company:'公司',title:'岗位',requisition:'编号',status:'状态'}[e.field]||e.field)+'：'+(e.field==='status'?(statusLabels[e.value]||e.value)+' · ':'')+e.quote))))):null,
    form(node('div','fields',
      targetField,
      field('review','company','提取到的公司',{value:oldVals.company}),
      field('review','title','提取到的岗位',{value:oldVals.title}),
      field('review','requisition','提取到的编号',{value:oldVals.requisition}),
      field('review','status','本次状态',{kind:'select',value:oldVals.status,options:[['','不变更'],...Object.entries(statusLabels)]}),
      field('review','deadline','申请或其他流程截止（香港）',{value:oldVals.deadline,hint:precisionLabel(n,'deadline')}),
      field('review','interview_at','本次面试时间（香港）',{value:oldVals.interview_at,hint:precisionLabel(n,'interview_at')}),
      field('review','interview_reply_by','本次面试回复期限（香港）',{value:oldVals.interview_reply_by,hint:precisionLabel(n,'interview_reply_by')}),
      replyChoice,
      field('review','next_action','本次下一步',{value:oldVals.next_action,full:true}),
      n.assessment_completion_confirmation_required?field('review','assessment_completion_confirmed','确认仅完成测评 '+(n.assessment_id||'（未知，不能清除待办）'),{kind:'checkbox',value:'yes',full:true}):null,
      n.assessment_confirmation_required?field('review','same_assessment_confirmed','已核实来源与发送时间，并确认本通知属于同一测评 '+(n.assessment_id||'（编号未知，不能自动改截止）'),{kind:'checkbox',value:'yes',full:true,hint:'仅推算截止；未知编号或原测评不一致时只能复核留历史。'}):null,
      n.requires_review?field('review','review_confirmed','我已核对正文冲突、身份与所选岗位',{kind:'checkbox',value:'yes',full:true,hint:'默认不变更状态；明确选择新状态后才更新。'}):null),
      f=>{
        const d=actualData(f);const create=d.target==='__new';
        if(!d.target)throw new Error('请指定要写入的投递记录。');
        if(create&&(!d.company||!d.title))throw new Error('新建记录至少需要公司和岗位名称。');
        if(!create&&exact&&!equalId(exact.id,d.target)){
          const chosen=rows.find(a=>equalId(a.id,d.target));
          if(!chosen||!window.confirm('通知建议关联「'+noticeTargetLabel(exact)+'」，你选了「'+noticeTargetLabel(chosen)+'」。确认写入所选记录？'))return;
        }
        syncReplyChoice(f);
        const overrides={};
        if(!replyCheckbox.disabled&&replyCheckbox.checked)overrides.clear_interview_reply=true;
        if(n.assessment_completion_confirmation_required&&f.elements.assessment_completion_confirmed?.checked)overrides.assessment_completion_confirmed=true;
        if(n.assessment_confirmation_required&&f.elements.same_assessment_confirmed?.checked)overrides.same_assessment_confirmed=true;
        if(!create&&exact&&!equalId(exact.id,d.target))overrides.review_confirmed=true;
        if(n.requires_review){
          if(!f.elements.review_confirmed?.checked)throw new Error('请先勾选已复核邮件证据与岗位。');
          overrides.review_confirmed=true;
        }
        for(const key of Object.keys(oldVals)){
          if(d[key]!==oldVals[key])overrides[key]=key==='status'&&!d[key]?(rows.find(a=>equalId(a.id,d.target))?.status||'waiting'):d[key];
        }
        if(create){overrides.company=d.company;overrides.title=d.title;overrides.requisition=d.requisition;}
        return mutate('/api/notice/apply',{token,application_id:create?undefined:d.target,create,overrides},r=>r.duplicate?'该通知已导入过，没有重复写入。':((r.applied===false?'通知已留存，未覆盖当前状态。':'通知已存入台账。')+(Array.isArray(r.warnings)&&r.warnings.length?'\n'+r.warnings.join('\n'):'')),r=>{currentEdit=r.application?.id||r.application_id||(create?null:d.target);});
      },'确认写入'));
  const reviewForm=section.querySelector('form');
  for(const key of ['target','status','interview_at','interview_reply_by']){
    const control=reviewForm.elements[key];
    const sync=()=>{
      if(key==='target')syncTargetSummary(reviewForm);
      syncReplyChoice(reviewForm,true);
    };
    control.addEventListener('input',sync);
    control.addEventListener('change',sync);
  }
  syncTargetSummary(reviewForm);
  syncReplyChoice(reviewForm,true);
  return section;
}
const profileSections=[
  ['基本信息', [
    ['full_name','姓名'],['preferred_name','常用名'],['email','邮箱','email'],['phone','手机号码','tel'],['city','现居城市'],
  ], [['gender','性别'],['political_status','政治面貌'],['student_origin','生源地'],['candidate_status','应届身份']]],
  ['求职意向', [['available_from','可到岗时间']], [
    ['target_position','目标岗位'],['target_industry','期望行业'],['target_city','期望工作城市'],['transfer_preference','是否接受调剂'],
  ]],
  ['最高学历', [['school','学校'],['degree','学历'],['major','专业'],['graduation','预计毕业时间']], []],
];
const profileExtraSections=[
  ['技能与自我评价', [['project_summary','项目简介（填表用）','textarea']], [['skills','技能专长','textarea'],['self_evaluation','自我评价','textarea']]],
  ['简历版本与链接', [
    ['resume_zh','中文简历版本／本地路径'],['resume_en','英文简历版本／本地路径'],
    ['linkedin','LinkedIn','url'],['github','GitHub','url'],['portfolio','作品集','url'],
  ], []],
];
const FILLABLE_PROFILE_RECORDS={
  education:['school','department','major','degree','start','end','grade','description'],
  internships:['company','department','role','start','end','description'],
  work_experience:['company','department','role','start','end','description'],
  projects:['name','role','start','end','description'],
  campus_experience:['organization','role','start','end','description'],
  awards:['name','issuer','date','level'],
  certificates:['name','issuer','date','level'],
  languages:['language','qualification','score','date'],
};
function setProfileInputValue(input,value){
  value=value??'';
  if(input.tagName.toLowerCase()==='select'&&!Array.from(input.children).some(option=>option.value===value)){
    const option=node('option','',value);option.value=value;input.append(option);
  }
  input.value=value;
}
const narrowFullWidthKeys=new Set([
  'diploma_number','degree_certificate_number','patent_number','doi','id_card','project_link',
  'address','household_address','resume_zh','resume_en','phone','emergency_phone','reference_contact','counselor_contact',
]);
function profileInputs(fields, values, prefix=''){
  const group=prefix.split('-')[0];
  const history=state.profile?.resume_details?.[group]||[];
  return fields.map(([key,label,kind])=>{
    const scoped=group+'.'+key;
    const choices=resumeSchema.choices?.[scoped]||resumeSchema.choices?.[key];
    if(choices){
      const options=[['','请选择'],...choices.map(value=>[value,value])];
      const wrapper=field('profile',prefix+key,label,{kind:'select',options});
      setProfileInputValue(wrapper.querySelector('select'),values[key]);
      return wrapper;
    }
    const wrapper=field('profile',prefix+key,label,{
      kind,value:values[key],full:kind==='textarea',maxLength:kind==='textarea'?2800:400,step:kind==='number'?'any':undefined,
    });
    if(['email','url','tel'].includes(kind) || narrowFullWidthKeys.has(key))wrapper.className+=' narrow-full';
    if(kind&&kind!=='text')return wrapper;
    const standard=resumeSchema.suggestions?.find(([keys])=>keys.includes(scoped)||keys.includes(key))?.[1]||[];
    const previous=FILLABLE_PROFILE_RECORDS[group]?.includes(key)?history.map(record=>record[key]).filter(Boolean):[];
    const suggestions=new Set([...standard,...previous]);
    if(suggestions.size){
      const input=wrapper.querySelector('input'),list=node('datalist');
      list.id=input.id+'-choices';input.setAttribute('list',list.id);
      for(const value of suggestions){const option=node('option');option.value=value;list.append(option);}
      wrapper.append(list);
    }
    return wrapper;
  });
}
function profileRecordSection([key,title,item,fields,extra],saved,onEdit){
  const list=node('div','profile-records');
  const allFields=[...fields,...extra];
  const rows=new Set();
  let nextIndex=0;
  function numberRows(){
    Array.from(list.children).forEach((row,i)=>{row.querySelector('legend').textContent=item+' · 第 '+(i+1)+' 条';});
  }
  function append(record){
    const prefix=key+'-'+nextIndex+++'-';
    rows.add(prefix);
    const remove=btn('移除此条'+item,()=>{rows.delete(prefix);row.remove();numberRows();onEdit();add.focus();},'small');
    const more=extra.length?details('更多'+item+'字段',node('div','fields',profileInputs(extra,record,prefix))):null;
    const row=node('fieldset','profile-record',node('legend','',item),
      node('div','fields',profileInputs(fields,record,prefix)),more,remove);
    list.append(row);
    numberRows();
    return row;
  }
  const add=btn('添加'+item,()=>{
    if(rows.size>=20)throw new Error(title+'最多保存 20 条。');
    const row=append({});onEdit();row.querySelector('input, select, textarea')?.focus();
  },'small');
  if(Array.isArray(saved))saved.forEach(append);
  return {
    key, append,
    view:node('section','profile-section',node('div','section-actions',node('h3','',title),add),list),
    read:data=>Array.from(rows,prefix=>Object.fromEntries(allFields.map(([name])=>[name,data[prefix+name]||'']))),
  };
}
function downloadProfile(saved){
  const {resume_zh, resume_en, resume_details, ...shareable}=saved;
  const records={};
  for(const key of ['gender','political_status']){
    if(resume_details?.[key])records[key]=resume_details[key];
  }
  for(const [group,keys] of Object.entries(FILLABLE_PROFILE_RECORDS)){
    const rows=resume_details?.[group];
    if(!Array.isArray(rows))continue;
    const allowed=rows.map(row=>Object.fromEntries(keys.filter(key=>Object.hasOwn(row,key)).map(key=>[key,row[key]])));
    if(allowed.some(row=>Object.keys(row).length))records[group]=allowed;
  }
  if(Object.keys(records).length)shareable.resume_details=records;
  const wrapper={profile:shareable};
  const file=new Blob([JSON.stringify(wrapper,null,2)],{type:'application/json'});
  const url=URL.createObjectURL(file);
  const a=node('a');a.href=url;a.download='job-workbench-profile.json';
  document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),5000);
  announce('资料 JSON 已导出。请保存在只有你能访问的位置。');
}
function profileSuggestion(profileForm,onApply){
  const labels={email:'邮箱',phone:'手机号码',target_position:'目标岗位'};
  const entry=field('suggestion','json','粘贴 Agent 的单字段建议',{
    kind:'textarea',required:true,maxLength:4000,
    placeholder:'{"field":"email","from":"old@example.com","to":"new@example.com"}',
    hint:'支持邮箱（email）、手机号码（phone）和目标岗位（target_position）。from 填当前值，空白填 ""。',
  });
  const input=qs('textarea',entry), preview=node('div','import-preview');
  preview.setAttribute('aria-live','polite');
  input.addEventListener('input',()=>preview.replaceChildren());
  function clear(){input.value='';preview.replaceChildren();}
  const review=form(entry,()=>{
    preview.replaceChildren();
    let proposal;
    try{proposal=JSON.parse(input.value);}catch{throw new Error('请粘贴完整的 JSON 建议。');}
    if(!proposal||typeof proposal!=='object'||Object.keys(proposal).length!==3||
      typeof proposal.field!=='string'||!Object.hasOwn(labels,proposal.field)||
      typeof proposal.from!=='string'||typeof proposal.to!=='string'){
      throw new Error('建议需包含一个支持的 field，以及字符串 from 和 to。');
    }
    const {field:key,from,to}=proposal, control=profileForm.elements[key];
    if(!to.trim()||to!==to.trim()||/[\r\n]/.test(to)||to.length>control.maxLength||to===from){
      throw new Error('新值须与旧值不同，请核对长度、换行和首尾空格。');
    }
    function checkOldValue(){
      if(control.value!==from)throw new Error('建议中的旧值与当前草稿不同，请按最新内容重新生成建议。');
    }
    checkOldValue();
    preview.replaceChildren(node('h3','',labels[key]),
      paragraph('当前值：'+(from||'（空白）')),paragraph('建议值：'+to),
      node('div','actions',btn('采纳到草稿',()=>{
        checkOldValue();
        control.value=to;onApply();clear();
        announce(labels[key]+'已加入草稿。点击「保存资料」后生效。');
      },'primary'),btn('放弃建议',()=>{clear();input.focus();})));
  },'预览建议');
  return details('审阅 Agent 资料建议',review,preview);
}
function resumeImportCard(profileForm, sections, groups, onApply){
  const output=node('div','import-preview');
  output.setAttribute('aria-live','polite');
  const fileField=field('resume-import','file','选择简历文件',{kind:'file',accept:'.pdf,.docx,.txt',required:true});
  const picker=qs('input',fileField);
  picker.addEventListener('change',()=>output.replaceChildren());
  const upload=form(fileField,async ()=>{
    const file=picker.files[0];
    if(!file)throw new Error('请选择简历文件。');
    output.replaceChildren(paragraph('正在本机解析…','meta'));
    let preview;
    try{
      preview=await request('/api/profile/import-preview',{filename:file.name,content_base64:await readAsBase64(file,5*1024*1024)});
    }catch(error){output.replaceChildren();throw error;}
    if(picker.files[0]!==file)return;
    const choices=[], blocks=[];
    const option=(title,body,conflict,apply)=>{
      const check=node('input');check.type='checkbox';check.checked=!conflict;check.disabled=!!conflict;
      choices.push({check,apply});
      return node('label','import-option',check,node('span','',node('strong','',title),body,conflict?node('small','',conflict):null));
    };
    for(const [title,base,extra] of sections){
      const items=[];
      for(const [key,label] of [...base,...extra]){
        const value=Object.hasOwn(preview.fields,key)?preview.fields[key]:preview.details[key];
        if(!value)continue;
        const control=profileForm.elements[key];
        items.push(option(label,node('span','import-value',value),control.value.trim()?'已有值，保留原内容':'',()=>{
          if(control.value.trim())return false;
          setProfileInputValue(control,value);
          return control.value===value;
        }));
      }
      if(items.length)blocks.push(node('fieldset','import-group',node('legend','',title),items));
    }
    for(const [key,title,item,primary,extra] of resumeSchema.records){
      const rows=preview.records[key]||[];
      if(!rows.length)continue;
      const group=groups.find(entry=>entry.key===key);
      const current=()=>group.read(actualData(profileForm));
      const seen=(record,existing)=>existing.some(row=>Object.entries(record).every(([name,value])=>row[name]===value));
      const entries=rows.map((record,index)=>{
        const values=[...primary,...extra].filter(([name])=>record[name]).map(([name,label])=>
          node('span','import-record-field',node('small','',label),record[name]));
        const existing=current();
        const reason=seen(record,existing)?'已有相同记录':existing.length>=20?'此类记录已满':'';
        return option(item+' · 第 '+(index+1)+' 条',node('span','import-record-values',values),reason,()=>{
          const latest=current();
          if(latest.length>=20||seen(record,latest))return false;
          group.append(record);
          return true;
        });
      });
      blocks.push(node('fieldset','import-group',node('legend','',title+'（追加记录）'),entries));
    }
    const apply=btn('将所选内容加入资料草稿',()=>{
      const selected=choices.filter(({check})=>check.checked&&!check.disabled);
      if(!selected.length)throw new Error('请先勾选要加入草稿的内容。');
      const count=selected.filter(entry=>entry.apply()).length;
      onApply();
      const skipped=selected.length-count;
      picker.value='';
      output.replaceChildren(paragraph('已加入 '+count+' 项'+(skipped?'，跳过 '+skipped+' 项已有值、重复或超限的记录':'')+'。请在下方核对，再点击「保存资料」。','notice success'));
    },'primary');
    output.replaceChildren(node('h3','','解析预览'),paragraph(file.name+' · 只勾选要加入草稿的字段或整条经历。','meta'),
      ...preview.warnings.map(warning=>paragraph(warning,'notice warn')),...blocks,
      ...(choices.length?[node('div','actions',choices.some(({check})=>!check.disabled)?apply:null,
        btn('放弃预览',()=>{picker.value='';output.replaceChildren();}))]:[paragraph('未提取到可导入的字段，可在下方手动编辑。','meta')]));
  },'解析并预览');
  upload.className='resume-upload';
  const glyph=node('span','resume-file-icon');glyph.setAttribute('aria-hidden','true');
  return node('section','resume-import-strip',glyph,node('div','resume-import-copy',node('h2','','导入简历'),
    paragraph('Word、文字版 PDF 或 UTF-8 TXT · 最大 5 MiB','meta')),upload,output);
}

let profileSectionKey='basic';
function profileNavigator(panels){
  const nav=node('nav','profile-nav');
  nav.setAttribute('aria-label','资料内容导航');
  const compact=node('select','profile-jump');compact.setAttribute('aria-label','跳转到资料栏目');
  const rows=new Map();
  const filledText=node('p','progress-total'),percentText=node('span'),remainingText=node('span','progress-remaining');
  const meter=node('progress','profile-meter');meter.setAttribute('aria-label','资料完成度');
  const missingView=node('section','profile-missing');
  missingView.hidden=true;missingView.tabIndex=-1;missingView.id='profile-missing-items';
  const previousOffset=qs('#resume-scroll')?.scrollTop;
  const viewport=node('div','profile-scroll',missingView,panels.map(panel=>panel.view));
  viewport.id='resume-scroll';viewport.tabIndex=0;
  viewport.setAttribute('role','region');viewport.setAttribute('aria-label','简历资料编辑区');
  let lastField=null,missingOffset=0;
  const toggle=btn('查看空白字段',()=>{
    if(!missingView.hidden){jump(profileSectionKey);return;}
    missingView.hidden=false;
    toggle.setAttribute('aria-expanded','true');toggle.textContent='返回编辑';
    renderMissing();
    const maxOffset=Math.max(0,missingView.offsetHeight-viewport.clientHeight);
    scrollToTarget(missingView,missingView,Math.min(missingOffset,maxOffset));
  },'progress-toggle');
  toggle.setAttribute('aria-controls',missingView.id);toggle.setAttribute('aria-expanded','false');
  const controls=panel=>Array.from(panel.view.querySelectorAll('input[name],select[name],textarea[name]'));
  const isEmpty=control=>!control.value.trim();
  const nextMissing=btn('下一缺项',()=>{
    const section=panels.findIndex(panel=>panel.key===profileSectionKey);
    const ordered=panels.slice(section).concat(panels.slice(0,section));
    const fields=ordered.flatMap(panel=>controls(panel).map(control=>({key:panel.key,control})));
    const start=fields.findIndex(field=>field.control===lastField)+1;
    const next=fields.slice(start).concat(fields.slice(0,start)).find(field=>isEmpty(field.control));
    if(next)jump(next.key,next.control);
  },'next-missing');
  function renderMissing(){
    const openGroups=new Map(Array.from(missingView.querySelectorAll('details'),group=>[group.dataset.key,group.open]));
    const sections=[];
    for(const panel of panels){
      const missing=controls(panel).filter(isEmpty);
      if(!missing.length)continue;
      const items=missing.map(control=>{
        const ordinal=control.closest('fieldset')?.querySelector('legend')?.textContent;
        const label=control.labels[0].textContent;
        return btn(ordinal?ordinal+' · '+label:label,()=>jump(panel.key,control),'missing-link');
      });
      const group=details(panel.title+' · '+missing.length+' 项',node('div','missing-fields',items));
      group.dataset.key=panel.key;
      group.open=openGroups.get(panel.key)??(panel.key===profileSectionKey);
      sections.push(group);
    }
    if(!openGroups.size && sections.length && !sections.some(section=>section.open))sections[0].open=true;
    missingView.replaceChildren(node('div','section-actions',node('h2','','资料库空白字段'),
      btn('返回当前栏目',()=>jump(profileSectionKey),'small')),
      paragraph(sections.length?'点击字段名即可编辑。尚未添加的经历不计入空白数。':'当前资料中的字段已全部填写。','meta'),...sections);
  }
  function refresh(key){
    let filled=0,total=0;
    for(const panel of panels){
      const row=rows.get(panel.key);
      if(!key || key===panel.key){
        const fields=controls(panel);
        row.total=fields.length;
        row.filled=fields.filter(control=>!isEmpty(control)).length;
        const remaining=row.total-row.filled;
        const complete=row.total>0 && !remaining;
        row.button.dataset.progress=complete?'complete':row.total?'partial':'empty';
        row.count.textContent=row.filled+'/'+row.total;
        row.note.textContent=row.total?(complete?'已全部填写':'空白 '+remaining+' 项'):'尚未新增内容';
        row.line.hidden=complete;
        row.bar.hidden=!remaining;
        row.bar.max=row.total||1;row.bar.value=row.filled;
        row.mark.textContent=complete?'✓':'';
        row.option.textContent=panel.title+'　'+row.count.textContent;
      }
      filled+=row.filled;total+=row.total;
    }
    filledText.textContent='已填写 '+filled+' / '+total+' 个字段';
    const percent=total?Math.round(filled/total*100):0;
    percentText.textContent='完成度 '+(filled<total?Math.min(99,percent):percent)+'%';
    remainingText.textContent='空白 '+(total-filled)+' 项';
    nextMissing.disabled=filled===total;
    meter.max=total||1;meter.value=filled;
    meter.dataset.complete=String(total>0 && filled===total);
    if(!missingView.hidden)renderMissing();
  }
  function markCurrent(key){
    profileSectionKey=key;
    for(const [name,{button}] of rows){
      if(name===key)button.setAttribute('aria-current','location');else button.removeAttribute('aria-current');
    }
    compact.value=key;
    const button=rows.get(key).button;
    if(nav.clientHeight){
      const bounds=nav.getBoundingClientRect(),item=button.getBoundingClientRect();
      if(item.top<bounds.top)nav.scrollTop+=item.top-bounds.top;
      else if(item.bottom>bounds.bottom)nav.scrollTop+=item.bottom-bounds.bottom;
    }
  }
  function offsetOf(target){
    return viewport.scrollTop+target.getBoundingClientRect().top-viewport.getBoundingClientRect().top-8;
  }
  function scrollToTarget(target,anchor=target,top){
    target.focus({preventScroll:true});
    const bounds=viewport.getBoundingClientRect();
    if(bounds.top<0 || bounds.top>window.innerHeight*0.6)viewport.scrollIntoView({block:'start',behavior:'instant'});
    viewport.scrollTo({top:top??offsetOf(anchor)});
  }
  function jump(key,control){
    if(!missingView.hidden)missingOffset=viewport.scrollTop;
    lastField=control||null;
    missingView.hidden=true;toggle.setAttribute('aria-expanded','false');toggle.textContent='查看空白字段';
    const target=control||rows.get(key).view;
    const more=control?.closest('details');if(more)more.open=true;
    markCurrent(key);
    scrollToTarget(target,control?.closest('.field')||target);
  }
  function syncWithScroll(){
    if(!missingView.hidden && missingView.getBoundingClientRect().bottom>viewport.getBoundingClientRect().top+12)return;
    const edge=viewport.getBoundingClientRect().top+12;
    const active=panels.findLast(panel=>panel.view.getBoundingClientRect().top<=edge)||panels[0];
    if(active.key!==profileSectionKey)markCurrent(active.key);
  }
  for(const panel of panels){
    const count=node('span','progress-count'),mark=node('span','progress-mark');
    mark.setAttribute('aria-hidden','true');
    const bar=node('progress','profile-meter');bar.setAttribute('aria-hidden','true');
    const note=node('span'),line=node('span','progress-row-detail',note,bar);
    const button=btn('',()=>jump(panel.key),'profile-nav-item');
    button.append(node('span','progress-row-head',node('span','progress-title',panel.title),count,mark),line);
    button.setAttribute('aria-label',panel.title);
    count.id='profile-coverage-'+panel.key;button.setAttribute('aria-describedby',count.id);
    const targetId='resume-section-'+panel.key;
    panel.view.id=targetId;panel.view.tabIndex=-1;
    button.setAttribute('aria-controls',targetId);
    const option=node('option','',panel.title);option.value=panel.key;compact.append(option);
    rows.set(panel.key,{button,count,mark,bar,note,line,option,view:panel.view});
    nav.append(button);
    panel.view.addEventListener('focusin',e=>{if(e.target.name)lastField=e.target;});
    for(const event of ['input','change'])panel.view.addEventListener(event,()=>refresh(panel.key));
    panel.view.addEventListener('invalid',e=>{
      if(e.target.form.querySelector(':invalid')!==e.target)return;
      jump(panel.key,e.target);
    },true);
  }
  compact.addEventListener('change',()=>jump(compact.value));
  viewport.addEventListener('scroll',syncWithScroll,{passive:true});
  markCurrent(rows.has(profileSectionKey)?profileSectionKey:panels[0].key);
  queueMicrotask(()=>{
    if(!viewport.isConnected)return;
    viewport.scrollTo({top:previousOffset??offsetOf(rows.get(profileSectionKey).view),behavior:'instant'});
    syncWithScroll();
  });
  refresh();
  const summary=node('div','profile-progress-summary',node('h2','','内容导航'),filledText,
    node('div','progress-overview',percentText,remainingText),meter,
    paragraph('资料库可按需填写。网申必填项以招聘方表单为准。','progress-hint'),toggle);
  return {view:node('aside','profile-contents',summary,compact,nav),viewport,refresh,nextMissing};
}
function profile(){
  if(!resumeSchema)return [card('资料与填表',paragraph('正在读取资料字段…'))];
  const p=state.profile||{};
  const resume=p.resume_details||{};
  const additional=resumeSchema.sections.map(([title,fields])=>[title,[],fields.filter(([key])=>key!=='gender')]);
  const sections=[...profileSections,...profileExtraSections,...additional];
  const groups=resumeSchema.records.map(definition=>profileRecordSection(definition,resume[definition[0]],()=>{
    navigation.refresh(definition[0]);updateExportLabel();
  }));
  const section=([title,baseFields,resumeFields])=>node('section','profile-section',node('h3','',title),
    node('div','fields',profileInputs(baseFields,p),profileInputs(resumeFields,resume)));
  const answerObject=p.answers&&typeof p.answers==='object'&&!Array.isArray(p.answers)?p.answers:{};
  const answerText=Object.entries(answerObject).map(([q,a])=>q+' = '+a).join('\n');
  const answerField=field('profile','answers','问题与答案',{kind:'textarea',full:true,value:answerText,
    placeholder:'为什么申请这个岗位？ = 我对…',hint:'每行一组，使用「问题 = 答案」。',maxLength:8000});
  const scalarPanel=(key,definition)=>({key,title:definition[0],view:section(definition)});
  const panels=[
    ...profileSections.map((definition,i)=>scalarPanel(['basic','intent','degree'][i],definition)),
    ...groups.map((group,i)=>({key:group.key,title:resumeSchema.records[i][1],view:group.view})),
    ...additional.map(definition=>scalarPanel(definition[2][0][0],definition)),
    ...profileExtraSections.map(definition=>scalarPanel(definition[1][0][0],definition)),
    {key:'answers',title:'常见问题',view:node('section','profile-section',node('h3','','常见问题'),answerField)},
  ];
  const navigation=profileNavigator(panels);
  let revision=state.profile_revision, saving=false;
  const conflict=node('div','notice warn',
    paragraph('另一页已保存资料。本页草稿仍在。打开最新版，对照两页，把需要保留的改动填到新页，再在那里保存。'),
    link('在新标签页打开最新资料','/#profile','btn'));
  conflict.hidden=true;conflict.tabIndex=-1;
  async function saveProfile(exportAfter=false){
    if(!conflict.hidden){conflict.focus();return;}
    if(saving)return;
    if(!profileForm.reportValidity())return;
    const d=actualData(profileForm);const answers=Object.create(null);
    for(const l of d.answers.split('\n').map(x=>x.trim()).filter(Boolean)){
      const i=l.indexOf('=');if(i<1||!l.slice(i+1).trim())throw new Error('常见问题格式不正确。请使用「问题 = 答案」，一行一项。');
      const k=l.slice(0,i).trim();if(!k)throw new Error('常见问题不能为空。');
      answers[k]=l.slice(i+1).trim();
    }
    const base=Object.fromEntries(sections.flatMap(([,fields])=>fields.map(([key])=>[key,d[key]])));
    const resumeDetails=Object.fromEntries(sections.flatMap(([, ,fields])=>fields.map(([key])=>[key,d[key]])));
    for(const group of groups)resumeDetails[group.key]=group.read(d);
    saving=true;
    try{
      const saved=await request('/api/profile',{...base,answers,resume_fields_version:1,resume_details:resumeDetails,profile_revision:revision});
      revision=saved.profile_revision;
      baseline=JSON.stringify(d);
      if(state.profile_revision<=revision){
        state.profile=saved.profile;state.profile_revision=revision;
      }
      if(profileHasChanges!==hasChanges)return;
      if(hasChanges()){
        updateExportLabel();
        announce('已保存提交时的资料。刚输入的改动仍在草稿中，请再次保存。');return;
      }
      render();
      if(exportAfter)downloadProfile(saved.profile);
      else announce('资料已保存到本地。');
    }catch(error){
      if(error.status!==409)throw error;
      conflict.hidden=false;conflict.focus();
      announce(error.message,true);
    }finally{saving=false;}
  }
  const profileForm=form(navigation.viewport,()=>saveProfile(),'保存资料',navigation.nextMissing);
  profileForm.className='profile-form';
  let baseline=JSON.stringify(actualData(profileForm));
  const hasChanges=()=>JSON.stringify(actualData(profileForm))!==baseline;
  profileHasChanges=hasChanges;
  const exportButton=btn('导出填表资料 JSON',async ()=>{
    if(!conflict.hidden){conflict.focus();return;}
    if(hasChanges()){
      if(exportButton.textContent==='导出填表资料 JSON'&&!window.confirm('资料有未保存的改动。保存并导出当前资料？'))return;
      return saveProfile(true);
    }
    const latest=await request('/api/state');
    if(profileHasChanges!==hasChanges)return;
    if(hasChanges()){updateExportLabel();announce('资料有新改动，请点击「保存并导出填表资料 JSON」。');return;}
    if(latest.profile_revision!==revision){
      state.profile=latest.profile;state.profile_revision=latest.profile_revision;
      render();announce('资料已在另一页更新。已显示最新内容，请核对后再次点击导出。');return;
    }
    downloadProfile(latest.profile);
  });
  function updateExportLabel(){exportButton.textContent=hasChanges()?'保存并导出填表资料 JSON':'导出填表资料 JSON';}
  function refreshDraft(){navigation.refresh();updateExportLabel();}
  profileForm.addEventListener('input',updateExportLabel);
  profileForm.addEventListener('change',updateExportLabel);
  const header=node('header','resume-page-heading',node('div','',node('h1','','我的简历'),paragraph('在本机整理网申资料，按栏目编辑与保存。','meta')),
    node('div','actions',link('预览下拉选项','/demo-form.html?preview=select','btn'),exportButton));
  return [header,conflict,
    resumeImportCard(profileForm,sections,groups,refreshDraft),
    profileSuggestion(profileForm,refreshDraft),
    node('div','profile-editor',navigation.view,node('section','card resume-sheet',profileForm)),
    node('div','grid equal',
      card('分条填表预览',paragraph('导出的资料可在浏览器扩展中逐条预览。证件、家庭和证明人资料留在本机。','meta'),
        link('查看分组卡片','/demo-form.html?preview=1','btn')),
      node('div','stack',
        card('Chrome / Edge 辅助填表',node('ol','',
          node('li','','打开扩展程序管理页，启用开发者模式。'),
          node('li','','选择「加载解压缩的扩展程序」，选中软件包里的 extension 文件夹。'),
          node('li','','在想填写的页面，打开扩展图标，导入上方导出的 JSON。'),
          node('li','','扫描整张表单或先点击要识别的输入框，再核对预览后填入。附件、资格承诺和提交仍由你操作。')),
          link('打开本地练习表单','/demo-form.html','btn'),paragraph('练习使用模拟资料，不会提交到招聘平台。','meta')),
        ocrCard()))];
}
function ocrCard(){
  const output=field('ocr-result','text','识别结果（可编辑）',{kind:'textarea',full:true,maxLength:24000});
  const dest=qs('textarea',output);
  return card('图片文字识别（可选）',paragraph('仅在电脑安装本地 Tesseract 后使用，不把图片发给第三方。可以复制识别出的字段标签，按扩展里的文字提示手动校对。','meta'),
    form(node('div','fields',field('ocr','image','表单截图',{kind:'file',accept:'image/png,image/jpeg',full:true,required:true}),
      field('ocr','language','识别语言',{kind:'select',full:true,value:'chi_sim+eng',options:[['chi_sim+eng','简体中文＋英文（需语言包）'],['eng','英文'],['chi_tra+eng','繁体中文＋英文（需语言包）']]})),async f=>{
      const file=f.elements.image.files[0];if(!file)throw new Error('请选择一张截图。');
      const r=await request('/api/ocr',{image_base64:await readAsBase64(file,3_000_000),language:f.elements.language.value});
      dest.value=r.text||'';dest.focus();
    },'识别文字'),output);
}
for(const b of document.querySelectorAll('[data-tab]'))b.addEventListener('click',()=>setTab(b.dataset.tab));
window.addEventListener('hashchange',()=>{
  if(tab==='profile'&&location.hash.startsWith('#discovery?capture=')&&!allowProfileExit())return;
  if(captureFromHash()){render();bringCaptureIntoView();return;}
  const next=location.hash.slice(1);if(pages.includes(next)&&next!==tab)setTab(next);
});
window.addEventListener('beforeunload',event=>{
  if(profileHasChanges?.()){event.preventDefault();event.returnValue='';}
});
const startupCapture=captureFromHash();
updateClock();setInterval(updateClock,60_000);setInterval(pollDashboard,25_000);
if(!startupCapture&&pages.includes(location.hash.slice(1)))tab=location.hash.slice(1);
refresh().then(()=>{if(startupCapture)bringCaptureIntoView();}).catch(e=>{announce(e.message,true);content.removeAttribute('aria-busy');content.replaceChildren(btn('重新连接',refresh,'primary'));});
