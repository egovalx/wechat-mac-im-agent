"use strict";
// Nothing in this protocol can operate outside #wechat. The virtual clipboard resides in Python.
const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
let running=false,manual,report=[],polling=false,connected=false,transport,sequence=0,state;
let whitelistContacts=['林晓','陈屿'],whitelistCandidates=[];
let renderedWhitelist;
let mode,knowledgeSelected=false,mirrorVersion=-1,mirrorPaused=false,mirrorLiveSend=false,mirrorLiveSwitch=false,mirrorActiveName='';
const sender=$('#from'),eventsBox=$('#events');
const pending=new Map();
function isGroupSeed(id){return seeds[id][0].endsWith(')')||seeds[id][0]==='文件传输助手';}
function renderSenderSelect(){
 const prev=sender.value||'0';
 sender.replaceChildren();
 seeds.forEach(([name],id)=>{
   const inWl=whitelistContacts.includes(name);
   const tag=name.endsWith(')')?'群聊':name==='文件传输助手'?'系统号':inWl?'白名单内':'白名单外';
   const opt=add(sender,'option','',name+'  ·  '+tag);
   opt.value=String(id);
 });
 sender.value=prev;
 renderWlControls();
}
function renderWlControls(){
 const mirrorOn=Boolean(mode?.mirror);
 const fromWrap=sender.closest('.select');
 const head=sender.closest('form')?.querySelector('.wl-head');
 if(head)head.hidden=mirrorOn;
 if(fromWrap)fromWrap.hidden=mirrorOn;
 const mirrorTarget=$('#mirrorInjectTarget');
 if(mirrorTarget){
   mirrorTarget.hidden=!mirrorOn;
   if(mirrorOn){
     const activeName=mirrorActiveName||state?.items?.[state?.active]?.name||'';
     mirrorTarget.textContent=activeName?'注入到当前镜像会话「'+activeName+'」（只写入模拟机，不发送真机）':'等待真机镜像会话…';
   }
 }
 if(!mirrorOn){
   const id=Number(sender.value||0),name=seeds[id]?.[0]||'';
   const btn=$('#toggleSenderWl');
   const inWl=whitelistContacts.includes(name);
   btn.hidden=isGroupSeed(id);
   btn.textContent=inWl?'移出白名单':'+ 加入白名单';
   btn.className='wl-inline-btn'+(inWl?' remove':'');
 }
 const latest=whitelistCandidates.find(c=>!whitelistContacts.includes(c.name));
 const snapshot=JSON.stringify([whitelistContacts,latest?.name,latest?.preview]);
 // Mirror polling must leave the same buttons in place while the user interacts with them.
 if(snapshot===renderedWhitelist)return;
 renderedWhitelist=snapshot;
 const strip=$('#wlStrip');strip.replaceChildren();
 add(strip,'span','','白名单：');
 if(!whitelistContacts.length){
   add(strip,'span','','（空）');
 }else{
   whitelistContacts.forEach(c=>{
     const chip=add(strip,'span','wl-chip',c);
     const x=add(chip,'button','','×');x.type='button';x.title='将 '+c+' 移出白名单';
     x.setAttribute('aria-label',x.title);
     x.onclick=()=>mutateWhitelist('remove',c);
   });
 }
 const alertBox=$('#wlAlert');
 if(!latest){alertBox.hidden=true;}
 else{
   alertBox.hidden=false;alertBox.replaceChildren();
   add(alertBox,'span','','白名单外私聊「'+latest.name+'」'+(latest.preview?' · '+latest.preview:''));
   const allowBtn=add(alertBox,'button','','+ 立即加入白名单');allowBtn.type='button';
   allowBtn.onclick=()=>mutateWhitelist('add',latest.name);
 }
}
async function syncWhitelistFromServer(){
 try{
   const data=await kbApi('/contacts');
   whitelistContacts=data.contacts||[];
   whitelistCandidates=data.candidates||[];
   renderSenderSelect();
   if(connected)invoke({op:'whitelist',contacts:whitelistContacts}).catch(()=>{});
 }catch{}
}
async function mutateWhitelist(action,name){
 try{
   const data=await kbApi('/contacts/'+action,{name});
   whitelistContacts=data.contacts||[];
   whitelistCandidates=data.candidates||[];
   renderSenderSelect();
   if(connected)await invoke({op:'whitelist',contacts:whitelistContacts}).catch(()=>{});
   log('白名单',(action==='add'?'已即时加入「':'已即时移出「')+name+'」（无需重启）');
   if(mode?.mirror){await pollMirror();}
   else if(action==='add'&&$('#auto').checked){tick(true);}
 }catch(err){log('异常',err.message,'red');}
}
sender.onchange=renderWlControls;
$('#toggleSenderWl').onclick=()=>{
 const name=seeds[Number(sender.value||0)]?.[0];
 if(!name)return;
 mutateWhitelist(whitelistContacts.includes(name)?'remove':'add',name);
};
renderSenderSelect();
const statusNames={switch:'切换',draft:'草稿',stale:'已取消',blocked:'拦截',pending:'待确认',confirmed:'已确认',failed:'停止发送',review:'转人工',idle:'等待'};
function log(label,text,cl=''){
 const row=document.createElement('div');row.className='log '+cl;
 add(row,'time','',new Date().toTimeString().slice(0,8));add(row,'b','',label);add(row,'span','',text);
 eventsBox.prepend(row);if(eventsBox.children.length>50)eventsBox.lastChild.remove();
}
const kbHeaders={'Content-Type':'application/json','X-Sim-Control':'1'};
function connection(offline=false,suite=false){
 const qs=[];
 if(offline)qs.push('offline=1');
 if(suite)qs.push('suite=1');
 const socket=new WebSocket('ws://'+location.host+'/session'+(qs.length?'?'+qs.join('&'):''));
 const link={socket,wait:null};
 link.ready=new Promise((resolve,reject)=>{
   socket.onopen=resolve;socket.onerror=()=>reject(Error('本地连接失败'));
 });
 socket.onclose=()=>{
   link.wait?.reject(Error('模拟服务已断开'));
   if(link===manual){$('#link').classList.remove('ready');$('#link').lastChild.textContent='已断开 · 请刷新页面';lock();}
 };
 socket.onmessage=async event=>{
   const command=JSON.parse(event.data);
   if(command.op==='error'){
     const pending=link.wait;link.wait=null;
     pending.reject(Error(command.error));return;
   }
   if(command.op==='result'){
     const pending=link.wait;link.wait=null;
     pending.resolve(command.result);return;
   }
   try{
     const data=await invoke(command);
     socket.send(JSON.stringify({ack:command.op,data}));
   }catch(err){link.wait?.reject(err);socket.close();}
 };
 link.step=async(reset=false)=>{
   await link.ready;
   if(link.wait || socket.readyState!==WebSocket.OPEN)throw Error('服务不可用或正在执行');
   return new Promise((resolve,reject)=>{
      link.wait={resolve,reject};
      socket.send(JSON.stringify({action:reset?'reset':'step'}));
   });
 };
 return link;
}
function lock(){
 const offline=!connected||!manual||manual.socket.readyState!==WebSocket.OPEN;
 const isMirror=Boolean(mode?.mirror);
 $('#once').disabled=$('#reset').disabled=$('#run').disabled=running||polling||offline||isMirror;
 $('#inject').disabled=running||offline||!$('#incoming').value.trim();
 $('#auto').disabled=running||offline||isMirror;
 $('#theme').disabled=running||offline;$('#open').disabled=connected;
 $('#run').lastChild.textContent=running?'测试中…':knowledgeSelected?'测知识库':'一键测试';
 $('#kbTab').disabled=running;
 $('#suiteTab').disabled=running||isMirror;
}
async function tick(force=false,reset=false){
 if(mode?.mirror)return;
 if(!connected||running||polling||!manual||manual.socket.readyState!==WebSocket.OPEN)return;
 polling=true;lock();
 try{
   const r=await manual.step(reset);
   if(r.query){
     if(mode.cloud)log('模型',r.calls?mode.model+' · '+r.calls+' 次请求 · '+r.tokens+' tokens':'本地规则处理');
     if(r.tools?.length)log('工具',r.tools.join('、'));
     if(r.semantic_hits?.length)log('向量召回',r.semantic_hits.join('、'));
     log('改写',r.query);
     log(r.verbatim?'原文':'资料',r.sources.join('、')||({missing:'资料不足，待确认',clarify:'指代不明，先追问',consult:'软性咨询，自然引导',chat:'非知识库对话'}[r.mode]||'未引用'));
   }
   if(force&&r.status==='idle')log('抓取',r.chat+' · 画面中有 '+r.bubbles+' 条消息');
   if(r.status!=='idle'||force)log(statusNames[r.status]||r.status,r.chat+' · '+r.intent+(r.reply?' · '+r.reply:''),
      ['blocked','stale','failed'].includes(r.status)?'amber':'');
   await syncWhitelistFromServer();
 }catch(err){log('异常',err.message,'red');$('#auto').checked=false;}
 finally{polling=false;lock();}
}
function tab(suite,knowledge=false){
 if(knowledge!==knowledgeSelected){
   knowledgeSelected=knowledge;report=[];showCases();
 }
 $('#suite').hidden=!suite;$('#manual').hidden=suite;
 $('#suiteTab').classList.toggle('selected',suite&&!knowledge);
 $('#kbTab').classList.toggle('selected',knowledge);
 $('#manualTab').classList.toggle('selected',!suite);
 lock();
}
$('#suiteTab').onclick=()=>tab(true);
$('#kbTab').onclick=()=>{if(mode?.mirror){openKbDialog(true);}else{tab(true,true);}};
$('#manualTab').onclick=()=>{if(!running)tab(false);};
$('#once').onclick=()=>tick(true);
$('#clear').onclick=()=>eventsBox.replaceChildren();
$('#incoming').oninput=lock;
$('#auto').onchange=()=>log('轮询',$('#auto').checked?'已开启自动执行':'已暂停，点击单步执行可检查每一轮');
$('#compose').onsubmit=async e=>{
 e.preventDefault();if(running)return;
 const text=$('#incoming').value.trim(),id=Number(sender.value);
 if(!text)return;
 if(mode?.mirror){
   running=true;lock();
   try{
     const res=await kbApi('/mirror/inject',{text});
     if(res.ok===false)log('拦截',res.error||'注入失败','amber');
     else{
       const who=res.chat||'当前会话';
       log('模拟来信',who+' · '+text.slice(0,35));
       if(res.reply)log('模拟回复',who+' · '+(res.intent||'')+' · '+res.reply);
     }
     await pollMirror(true);
   }catch(err){log('异常',err.message,'red');}
   finally{running=false;lock();}
   return;
 }
 const kind=text.startsWith('[文件]')?'file':text.startsWith('[语音]')?'voice':'text';
 await push(id,text,false,kind);log('来信',seeds[id][0]+' · '+text.slice(0,35));
 if($('#auto').checked)tick(true);
};
for(const [label,value] of [
  ['问价格','那多少钱呢？'],
  ['算总价','那我们俩呢？'],
  ['拉坯课','拉坯体验课多少钱？'],
  ['营业时间','你们周几休息，几点关门？'],
  ['带宠物','店里可以带宠物和奶茶吗？'],
  ['停车位','停车位在哪？'],
  ['问打折','两位能打折吗？'],
  ['问余位','这周六还剩几个名额？']
]){
 const btn=add($('#examples'),'button','',label);btn.type='button';
 btn.onclick=()=>{$('#incoming').value=value;lock();};
}
$('#reset').onclick=async()=>{
 await invoke({op:'reset'});$('#incoming').value='那多少钱呢？';
 await kbApi('/contacts/reset',{}).catch(()=>{});
 await syncWhitelistFromServer();
 eventsBox.replaceChildren();report=[];showCases();tab(false);await tick(false,true);log('就绪','已重置会话、角标、白名单和记忆');
};
function verify(value,detail){if(!value)throw Error(detail);}
const own=id=>state.items[id].own;
const latest=id=>own(id).at(-1)||'';
const scenarios=[
 ['启动时跳过历史',async step=>{
   const baseline=own(0).length;await step('idle');verify(own(0).length===baseline,'回复了历史消息');
 }],
 ['询价与发送确认',async step=>{
   await push(0,'那多少钱呢？');await step('pending');await step('confirmed');
   verify(latest(0).includes('168'),'未命中课程费用');
 }],
 ['重复画面不重发',async step=>{
   const n=own(0).length;await push(0,'你好');await step('pending');await step('confirmed');
   await step('idle');await step('idle');verify(own(0).length===n+1,'出现重复回复');
 }],
 ['连续来信合并回复',async step=>{
   const n=own(0).length;await push(0,'请问一下');await push(0,'坐地铁怎么去？');
   await step('pending');await step('confirmed');verify(own(0).length===n+1&&latest(0).includes('青禾站'),'连续来信未合并');
 }],
 ['未读切换与记忆隔离',async step=>{
   await push(0,'以后叫我小满');await step('pending');await step('confirmed');
   await push(1,'你记得我叫什么吗？');await step('switch');
   verify(state.active===1&&!state.items[1].unread,'未正确切换或消除角标');
   await step('pending');await step('confirmed');verify(!latest(1).includes('小满'),'记忆跨联系人泄漏');
   await openChat(0);await push(0,'你记得我叫什么吗？');await step('pending');await step('confirmed');
   verify(latest(0).includes('小满'),'返回原会话时记忆丢失');
 }],
 ['白名单外不切换、不回复',async step=>{
   await push(2,'你好');await step('idle');
   verify(state.active===0&&state.items[2].unread===1,'错误打开陌生会话');
   await openChat(2);await step('idle');await push(2,'在吗');await step('idle');verify(!own(2).length,'回复了陌生人');
 }],
 ['群聊不参与自动回复',async step=>{
   await openChat(3);await step('idle');await push(3,'周末有活动吗？');await step('idle');verify(!own(3).length,'误发群聊');
 }],
 ['垃圾消息与附件拦截',async step=>{
   const n=own(0).length;await push(0,'刷 单 返 利');await step('blocked');
   await push(0,'[文件] 课表.pdf',false,'file');await step('blocked');
   await push(0,'[语音] 12 秒',false,'voice');await step('blocked');verify(n===own(0).length,'拦截失败');
 }],
 ['保留手写草稿',async step=>{
   const n=own(0).length;await setDraft('这是我的手写草稿');await push(0,'周末上课吗？');
   await step('failed');verify(own(0).length===n&&state.draft==='这是我的手写草稿','草稿被修改');
 }],
 ['发送前切换窗口',async step=>{
   const n=own(0).length;await push(0,'在吗？');await invoke({op:'fault',value:'switch'});await step('stale');
   verify(state.active===1&&own(0).length===n&&!latest(1).includes('课程'),'发送到了其他会话');
 }],
 ['生成期间出现新消息',async step=>{
   const n=own(0).length;await push(0,'怎么预约？');await invoke({op:'fault',value:'append'});await step('stale');
   verify(own(0).length===n,'使用了已过时的回复');
 }],
 ['回车未出现气泡时不重试',async step=>{
   const n=own(0).length;await invoke({op:'fault',value:'missing'});await push(0,'你好');await step('pending');await step('pending');
   await step('pending');verify(own(0).length===n,'未确认时错误重发');
 }]
];
$('#count').textContent=scenarios.length;
$('#kbCount').textContent=knowledgeCases.length;
function showCases(){
 $('#cases').replaceChildren();
 (knowledgeSelected?knowledgeCases:scenarios).forEach(([name],i)=>{
   const row=add($('#cases'),'div','case');add(row,'small','',String(i+1).padStart(2,'0'));
   add(row,'span','',name);add(row,'b','','待运行');
 });
 $('#progress').textContent='等待测试';
 $('progress').value=0;$('#report').disabled=true;
 $('#suite-info').textContent=knowledgeSelected
   ?'点击「测知识库」运行 '+dialogs.reduce((n,d)=>n+d[1].length,0)+' 轮。核对来源、关键事实和无关信息，点选结果可查看问答。'
   :'固定离线执行收发测试，结束后恢复手动会话。';
}
async function runSuite(){
 if(running||polling)return;
 running=true;lock();showCases();tab(true,knowledgeSelected);report=[];
 const list=knowledgeSelected?knowledgeCases:scenarios;
 const bridge=connection(!knowledgeSelected,true);
 $('#manualTab').disabled=true;
 try{
   await bridge.ready;await invoke({op:'save'});
   for(const [i,[name,test]] of list.entries()){
     const row=$('#cases').children[i];row.className='case running';row.lastChild.textContent='执行中';
     row.scrollIntoView({block:'nearest'});$('#progress').textContent='正在执行 '+(i+1)+' / '+list.length;
     $('#suite-info').textContent=name;await invoke({op:'reset'});state=await invoke({op:'audit'});
     const item={name,pass:false,steps:[]};const start=performance.now();
     try{
       await bridge.step(true);await pause(220);
       await test(async (expected,question)=>{
         await pause(150);const r=await bridge.step();state=await invoke({op:'audit'});
         item.steps.push({chat:r.chat,status:r.status,intent:r.intent,...(question?
           {question,query:r.query,mode:r.mode,sources:r.sources,reply:r.reply,calls:r.calls,tokens:r.tokens,verbatim:r.verbatim}: {})});
         verify(r.status===expected,'预期 '+expected+'，实际 '+r.status+' · '+r.intent);
         return r;
       });
       item.pass=true;
     }catch(err){item.error=err.message;row.title=item.error;}
     item.ms=Math.round(performance.now()-start);report.push(item);
     row.className='case '+(item.pass?'pass':'fail');row.lastChild.textContent=item.pass?'通过':'失败';
     if(knowledgeSelected){
       row.classList.add('detail');row.tabIndex=0;row.setAttribute('role','button');
       const detail=add(row,'div','transcript');detail.hidden=true;
       for(const turn of item.steps.filter(t=>t.question)){
          add(detail,'strong','',turn.question);
          add(detail,'p','',turn.reply);
          add(detail,'small','','改写 · '+turn.query);
          add(detail,'small','',(turn.verbatim?'引用原文 · ':'来源 · ')+(turn.sources.join('、')||'未引用'));
          if(mode.cloud)add(detail,'small','',turn.calls?turn.calls+' 次模型请求 · '+turn.tokens+' tokens':'本地规则处理');
       }
       if(item.error)add(detail,'p','',item.error);
       row.onclick=()=>{detail.hidden=!detail.hidden;};
       row.onkeydown=e=>{if(e.key==='Enter')row.click();};
     }
     $('progress').value=report.length/list.length;
     if(item.error?.includes('生成失败'))break;
     await pause(280);
   }
 }catch(err){log('异常',err.message,'red');}
 finally{
   bridge.socket.close();if(connected)await invoke({op:'restore'}).catch(()=>{});
   $('#manualTab').disabled=false;$('#report').disabled=!report.length;
   const passed=report.filter(r=>r.pass).length,failed=report.find(r=>!r.pass);
   $('#progress').textContent=passed+' / '+list.length+' 通过';
   $('#suite-info').textContent=failed?failed.name+' · '+failed.error:report.length===list.length?knowledgeSelected?'测试完成，点选上方任一项查看问答与来源。':'测试完成，已恢复手动会话。':'测试中断，请检查本地服务。';
   log('测试',$('#progress').textContent);running=false;lock();
 }
}
$('#run').onclick=runSuite;
$('#report').onclick=()=>{
 const payload={time:new Date().toISOString(),surface:'local-browser',reader:'rendered DOM',model:knowledgeSelected?mode.model:'offline',suite:knowledgeSelected?'knowledge':'transport',view:$('#viewport').textContent,cases:report};
 const link=document.createElement('a');link.download='wechat-simulator.json';
 link.href=URL.createObjectURL(new Blob([JSON.stringify(payload,null,2)],{type:'application/json'}));
 link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
};
function invoke(cmd){
 if(!connected||transport.readyState!==WebSocket.OPEN)return Promise.reject(Error('模拟微信未连接'));
 return new Promise((resolve,reject)=>{
   const id=++sequence;
   const timer=setTimeout(()=>{pending.delete(id);reject(Error('模拟窗口超时'));},8000);
   pending.set(id,{resolve,reject,timer});
   transport.send(JSON.stringify({id,cmd}));
 });
}
function push(id,text,self=false,kind='text'){return invoke({op:'inject',id,text,kind});}
function openChat(id){return invoke({op:'open',id});}
function setDraft(text){return invoke({op:'draft',text});}
function disconnected(){
 connected=false;
 for(const job of pending.values()){clearTimeout(job.timer);job.reject(Error('模拟窗口已断开'));}
 pending.clear();
 $('#link').classList.remove('ready');$('#link').lastChild.textContent='等待模拟微信窗口';$('#viewport').textContent='';
 manual?.socket.close();manual=null;lock();
}
function pair(){
 transport=connectPair('control');
 transport.onmessage=async event=>{
   const m=JSON.parse(event.data);
   if(m.pair===false){disconnected();return;}
   if(m.pair===true){
     manual=connection();
     try{
       await manual.ready;connected=true;await syncWhitelistFromServer();
       if(mode?.mirror){mirrorVersion=-1;await pollMirror();}else{await manual.step(true);}
       $('#link').classList.add('ready');$('#link').lastChild.textContent=mode?.mirror?'真机镜像已连接':'模拟器已连接';
       log('就绪',mode?.mirror?'已连接真机只读镜像（所有回复仅落在模拟机，零风控）':'已识别独立窗口，等待新消息');log('白名单',whitelistContacts.join('、')||'（空）');lock();
     }catch(err){log('错误',err.message,'red');disconnected();}
     return;
   }
   const job=pending.get(m.id);
   if(!job)return;
   pending.delete(m.id);clearTimeout(job.timer);
   if(m.data?.bounds){
     const b=m.data.bounds;$('#viewport').textContent=b[2]+' × '+b[3]+' · '+m.data.scale+'×';
   }
   if(m.error)job.reject(Error(m.error));else job.resolve(m.data);
 };
 transport.onclose=event=>{
   disconnected();
   if(event.code===4001)log('提示','此房间已有控制台，请关闭重复的页面。','amber');
   else setTimeout(pair,1500);
 };
}
$('#theme').onclick=async()=>{$('#theme i').innerHTML=icon(await invoke({op:'theme'})?'sun':'moon');};
$('#open').onclick=()=>window.open('/?room='+encodeURIComponent(room),'wechat-sandbox-'+room,'popup,width=1000,height=750');

/* ==================== Knowledge Upload & Management UI ==================== */
let kbRows=[],previewRows=[],selectedFile=null,editingIndex=-1;
async function kbApi(path,body){
  const res=await fetch(path,body?{method:'POST',headers:kbHeaders,body:JSON.stringify(body)}:{});
  const data=await res.json().catch(()=>({}));
  if(!res.ok)throw Error(data.detail||'操作失败');
  return data;
}
function showKbNotice(text,kind=''){
  const box=$('#kbNotice');
  if(!text){box.hidden=true;return;}
  box.textContent=text;
  box.className='kb-notice'+(kind?' '+kind:'');
  box.hidden=false;
}
function switchKbModalTab(browse){
  $('#kbPaneImport').hidden=browse;
  $('#kbPaneBrowse').hidden=!browse;
  $('#kbTabImport').classList.toggle('selected',!browse);
  $('#kbTabBrowse').classList.toggle('selected',browse);
  if(browse)renderKbBrowse();
}
function syncKbBadges(){
  $('#kbTotalBadge').textContent=String(kbRows.length);
  $('#kbDialogTitle').textContent='知识库导入与管理';
  const pill=$('#kbEngineBadge');
  if(mode?.cloud){
    pill.textContent='云端智能整理 · '+mode.model;
    pill.className='kb-engine-pill';
    $('#kbUseLlm').disabled=false;
    $('#kbLlmText').textContent='使用云端大模型智能整理（'+mode.model+'）';
  }else{
    pill.textContent='当前离线 · 本地规则拆分';
    pill.className='kb-engine-pill offline';
    $('#kbUseLlm').checked=false;
    $('#kbUseLlm').disabled=true;
    $('#kbLlmText').textContent='当前为离线模拟（本地规则拆分；启动云端模拟微信即可用大模型智能整理）';
  }
}
function buildRowEditor(row,onSave,onCancel,saveLabel='保存'){
  const card=document.createElement('div');card.className='kb-edit-card';
  const grid=add(card,'div','kb-edit-grid');
  const titleL=add(grid,'label','','标题（唯一）');
  const titleIn=add(titleL,'input');titleIn.type='text';titleIn.value=row.title||'';
  const priceL=add(grid,'label','','单价（元，选填）');
  const priceIn=add(priceL,'input');priceIn.type='number';priceIn.min='1';priceIn.value=row.unit_price||'';
  const qL=add(card,'label','','标准问句（供云端检索区分场景）');
  const qIn=add(qL,'input');qIn.type='text';qIn.value=row.question||'';
  const kwL=add(card,'label','','关键词（中文逗号或英文逗号分隔）');
  const kwIn=add(kwL,'input');kwIn.type='text';kwIn.value=(row.keywords||[]).join('，');
  const aL=add(card,'label','','标准回复内容');
  const aIn=add(aL,'textarea');aIn.value=row.answer||'';
  const foot=add(card,'div','kb-edit-foot');
  const verbL=add(foot,'label','kb-check');
  const verbIn=add(verbL,'input');verbIn.type='checkbox';verbIn.checked=Boolean(row.verbatim);
  add(verbL,'span','','严格保留原文（不让模型改写条款）');
  const btns=add(foot,'div','kb-edit-btns');
  if(onCancel){const cBtn=add(btns,'button','','取消');cBtn.type='button';cBtn.onclick=onCancel;}
  const sBtn=add(btns,'button','primary',saveLabel);sBtn.type='button';
  sBtn.onclick=()=>{
    const next={...row,
      title:titleIn.value.trim(),
      question:qIn.value.trim(),
      keywords:kwIn.value.split(/[,，、\n]/).map(s=>s.trim()).filter(Boolean),
      answer:aIn.value.trim()
    };
    const p=Number(priceIn.value);
    if(Number.isInteger(p)&&p>0)next.unit_price=p;else delete next.unit_price;
    if(verbIn.checked)next.verbatim=true;else delete next.verbatim;
    onSave(next);
  };
  return card;
}
function renderPreview(){
  const wrap=$('#kbPreviewWrap'),list=$('#kbPreviewList');
  list.replaceChildren();
  wrap.hidden=!previewRows.length;
  if(!previewRows.length)return;
  previewRows.forEach((row,idx)=>{
    const card=add(list,'div','kb-edit-card');
    const head=add(card,'div','kb-head');
    add(head,'strong','','#'+String(idx+1).padStart(2,'0')+' 预览条目');
    const acts=add(head,'div','kb-head-actions');
    const del=add(acts,'button','danger','移除');del.type='button';
    del.onclick=()=>{previewRows.splice(idx,1);renderPreview();};

    const grid=add(card,'div','kb-edit-grid');
    const tL=add(grid,'label','','标题');
    const tIn=add(tL,'input');tIn.type='text';tIn.value=row.title||'';tIn.oninput=()=>{row.title=tIn.value.trim();};
    const pL=add(grid,'label','','单价（选填）');
    const pIn=add(pL,'input');pIn.type='number';pIn.min='1';pIn.value=row.unit_price||'';
    pIn.oninput=()=>{const n=Number(pIn.value);if(Number.isInteger(n)&&n>0)row.unit_price=n;else delete row.unit_price;};
    const qL=add(card,'label','','标准问句');
    const qIn=add(qL,'input');qIn.type='text';qIn.value=row.question||'';qIn.oninput=()=>{row.question=qIn.value.trim();};
    const kL=add(card,'label','','关键词');
    const kIn=add(kL,'input');kIn.type='text';kIn.value=(row.keywords||[]).join('，');
    kIn.oninput=()=>{row.keywords=kIn.value.split(/[,，、\n]/).map(s=>s.trim()).filter(Boolean);};
    const aL=add(card,'label','','回复内容');
    const aIn=add(aL,'textarea');aIn.value=row.answer||'';aIn.oninput=()=>{row.answer=aIn.value.trim();};
    const vL=add(card,'label','kb-check');
    const vIn=add(vL,'input');vIn.type='checkbox';vIn.checked=Boolean(row.verbatim);
    vIn.onchange=()=>{if(vIn.checked)row.verbatim=true;else delete row.verbatim;};
    add(vL,'span','','保留原文');
  });
}
function renderKbBrowse(){
  const box=$('#kbDialogBody');box.replaceChildren();
  const q=($('#kbSearch').value||'').trim().toLowerCase();
  kbRows.forEach((row,idx)=>{
    const hay=[row.title,row.question||'',(row.keywords||[]).join(' '),row.answer].join(' ').toLowerCase();
    if(q&&!hay.includes(q))return;
    if(editingIndex===idx){
      box.append(buildRowEditor(row,async updated=>{
        const next=kbRows.map((r,i)=>i===idx?updated:r);
        try{
          const res=await kbApi('/knowledge/apply',{rows:next,mode:'replace'});
          kbRows=res.rows;editingIndex=-1;syncKbBadges();renderKbBrowse();
          log('知识库','已更新条目「'+updated.title+'」并热生效');
        }catch(err){alert(err.message);}
      },()=>{editingIndex=-1;renderKbBrowse();},'保存并生效'));
      return;
    }
    const item=add(box,'div','kb-item');
    const head=add(item,'div','kb-head');
    add(head,'strong','',String(idx+1).padStart(2,'0')+'  '+row.title);
    if(row.unit_price)add(head,'span','kb-tag','单价 '+row.unit_price+' 元');
    if(row.verbatim)add(head,'span','kb-tag','保留原文');
    const acts=add(head,'div','kb-head-actions');
    const editBtn=add(acts,'button','','编辑');editBtn.type='button';
    editBtn.onclick=()=>{editingIndex=idx;renderKbBrowse();};
    const delBtn=add(acts,'button','danger','删除');delBtn.type='button';
    delBtn.onclick=async()=>{
      const next=kbRows.filter((_,i)=>i!==idx);
      try{
        const res=await kbApi('/knowledge/apply',{rows:next,mode:'replace'});
        kbRows=res.rows;syncKbBadges();renderKbBrowse();
        log('知识库','已删除「'+row.title+'」，剩余 '+kbRows.length+' 条');
      }catch(err){alert(err.message);}
    };
    if(row.question)add(item,'div','kb-q','标准问：'+row.question);
    if(row.keywords?.length)add(item,'div','kb-kw','关键词：'+row.keywords.slice(0,8).join('、'));
    add(item,'div','kb-a',row.answer);
  });
  if(!box.children.length)add(box,'div','stamp','没有匹配的知识条目');
}
function pickFile(file){
  if(!file)return;
  if(file.size>5*1024*1024){showKbNotice('文件超过 5 MB 限制，请拆分后再上传','err');return;}
  selectedFile=file;
  const kb=Math.max(1,Math.round(file.size/1024));
  $('#kbFileName').textContent='已选择文件：'+file.name+'（'+kb+' KB）';
  $('#kbFileBadge').hidden=false;
  showKbNotice('');
}
function fileToBase64(file){
  return new Promise((resolve,reject)=>{
    const reader=new FileReader();
    reader.onload=()=>{
      const raw=String(reader.result||'');
      const idx=raw.indexOf(',');
      resolve(idx>=0?raw.slice(idx+1):raw);
    };
    reader.onerror=()=>reject(Error('读取本地文件失败'));
    reader.readAsDataURL(file);
  });
}
$('#closeKb').onclick=()=>$('#kbDialog').close();
$('#kbTabImport').onclick=()=>switchKbModalTab(false);
$('#kbTabBrowse').onclick=()=>switchKbModalTab(true);
$('#kbSearch').oninput=renderKbBrowse;
$('#kbDrop').onclick=()=>$('#kbFileInput').click();
$('#kbDrop').onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();$('#kbFileInput').click();}};
$('#kbDrop').ondragover=e=>{e.preventDefault();$('#kbDrop').classList.add('over');};
$('#kbDrop').ondragleave=()=>$('#kbDrop').classList.remove('over');
$('#kbDrop').ondrop=e=>{e.preventDefault();$('#kbDrop').classList.remove('over');pickFile(e.dataTransfer?.files?.[0]);};
$('#kbFileInput').onchange=e=>pickFile(e.target.files?.[0]);
$('#kbFileClear').onclick=()=>{selectedFile=null;$('#kbFileInput').value='';$('#kbFileBadge').hidden=true;};
$('#kbFillSample').onclick=()=>{
  $('#kbPaste').value='【无线网络】店内提供免费 WiFi，名称为 QingHe-Studio，密码请到前台扫码获取。\n\n【企业发票说明】体验课消费满 500 元可开具增值税电子普通发票，需要提供公司抬头、税号和接收邮箱，开票后 3 个工作日内发送。\n\n【暑期陶艺夏令营】7 月至 8 月每周二、周四上午 9:30 开班，适合 8 到 14 岁学生，每人 360 元，含 3 件作品烧制。';
  showKbNotice('');
};
$('#kbParseBtn').onclick=async()=>{
  const btn=$('#kbParseBtn');
  const paste=$('#kbPaste').value.trim();
  if(!selectedFile&&!paste){showKbNotice('请先上传 .docx / .pdf / .txt / .md / .json 文件，或在下方粘贴一段文字','warn');return;}
  btn.disabled=true;
  const oldLabel=btn.lastChild.textContent;
  btn.lastChild.textContent=mode?.cloud&&$('#kbUseLlm').checked?'云端大模型整理中…':'正在解析…';
  showKbNotice('');
  try{
    const payload={use_llm:Boolean(mode?.cloud&&$('#kbUseLlm').checked)};
    if(selectedFile){
      payload.filename=selectedFile.name;
      payload.content_b64=await fileToBase64(selectedFile);
    }else{
      payload.text=paste;
    }
    const res=await kbApi('/knowledge/parse',payload);
    previewRows=res.rows;
    const detail=res.calls?' · '+res.engine+' · '+res.calls+' 次请求 · '+res.tokens+' tokens':' · '+res.engine;
    $('#kbPreviewMeta').textContent='已解析 '+previewRows.length+' 条（来源：'+res.source+detail+'），可直接微调后导入';
    renderPreview();
    showKbNotice('解析成功！确认下方条目无误后点击「追加」或「替换」即可热更新生效。');
  }catch(err){showKbNotice(err.message,'err');}
  finally{btn.disabled=false;btn.lastChild.textContent=oldLabel;}
};
$('#kbClearPreview').onclick=()=>{previewRows=[];renderPreview();showKbNotice('');};
async function applyPreview(applyMode){
  if(!previewRows.length)return;
  try{
    const res=await kbApi('/knowledge/apply',{rows:previewRows,mode:applyMode});
    kbRows=res.rows;previewRows=[];renderPreview();syncKbBadges();
    const summary=(applyMode==='replace'
      ?'已替换知识库，共 '+res.total+' 条并热更新生效！现在就可以回到「模拟来信」测试。'
      :'已追加 '+res.added+' 条（更新 '+res.updated+' 条），当前共 '+res.total+' 条并热更新生效！')
      +(res.saved?'（已保存到 '+res.saved+'，重启后仍然生效）':'');
    showKbNotice(summary);
    log('知识库',summary);
  }catch(err){showKbNotice(err.message,'err');}
}
$('#kbApplyAppend').onclick=()=>applyPreview('append');
$('#kbApplyReplace').onclick=()=>applyPreview('replace');
$('#kbAddManual').onclick=()=>{
  const host=$('#kbManualForm');host.replaceChildren();host.hidden=false;
  host.append(buildRowEditor({title:'',question:'',keywords:[],answer:''},async created=>{
    try{
      const res=await kbApi('/knowledge/apply',{rows:[created],mode:'append'});
      kbRows=res.rows;host.hidden=true;syncKbBadges();renderKbBrowse();
      log('知识库','已新增条目「'+created.title+'」并热生效');
    }catch(err){alert(err.message);}
  },()=>{host.hidden=true;},'新增并生效'));
};
$('#kbExport').onclick=()=>{
  const link=document.createElement('a');
  link.download='knowledge.json';
  link.href=URL.createObjectURL(new Blob([JSON.stringify(kbRows,null,2)+'\n'],{type:'application/json'}));
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),1000);
};
$('#kbResetBtn').onclick=async()=>{
  try{
    const res=await kbApi('/knowledge/reset',{});
    kbRows=res.rows;editingIndex=-1;syncKbBadges();renderKbBrowse();
    log('知识库','已恢复默认示例知识库（'+kbRows.length+' 条）');
  }catch(err){alert(err.message);}
};
async function openKbDialog(browse){
  try{kbRows=await kbApi('/knowledge');}
  catch{log('异常','读取知识库条目失败','red');return;}
  syncKbBadges();showKbNotice('');editingIndex=-1;$('#kbManualForm').hidden=true;
  switchKbModalTab(Boolean(browse));
  $('#kbDialog').showModal();
}
$('#viewKb').onclick=()=>openKbDialog(false);
function applyMirrorModeUI(snap){
  mirrorLiveSend=Boolean(snap.live_send);
  mirrorLiveSwitch=Boolean(snap.live_switch);
  const accMissing=Boolean(snap.accessibility_missing)&&!mirrorLiveSend;
  $('#mirrorBar').classList.toggle('live-armed',mirrorLiveSend);
  $('#modeMirrorBtn').classList.toggle('selected',!mirrorLiveSend);
  $('#modeLiveBtn').classList.toggle('selected',mirrorLiveSend);
  $('#mirrorSwitchWrap').hidden=!mirrorLiveSend;
  $('#mirrorSwitchCheck').checked=mirrorLiveSwitch;
  $('#mirrorAccBtn').hidden=!accMissing;
  $('#mirrorAccBanner').hidden=!accMissing;
  const pill=$('#isolationPill');
  pill.classList.toggle('live-armed',mirrorLiveSend);
  if(mirrorLiveSend){
    pill.innerHTML=icon('shield')+'真机自动回复已开启 · 仅白名单私聊';
    $('#warning').textContent='真机自动回复已开启：白名单内私聊新消息经二次复核后将直接发送到真机微信。随时点击上方「安全镜像（仅模拟机）」立即停发。';
  }else{
    pill.innerHTML=icon('shield')+'真机只读镜像 · 回复仅落在模拟机（零风控）';
    $('#warning').textContent='真机镜像模式仅做只读截图识别，绝不点击或发送真机微信；所有自动回复只出现在左侧模拟微信窗口。如需真机发送，可直接在下方切换到「真机自动回复」。';
  }
}
async function openAccessibilitySettings(){
  try{
    await kbApi('/mirror/open-accessibility',{});
    log('权限','已打开系统「系统与App保护覆盖 / 辅助功能」设置，允许「终端」后再点击「重新检测并开启」即可');
  }catch(err){log('异常',err.message,'red');}
}
async function setMirrorSendMode(enabled,allowSwitch){
  try{
    const payload={enabled};
    if(allowSwitch!==undefined)payload.allow_switch=allowSwitch;
    const res=await kbApi('/mirror/send-mode',payload);
    applyMirrorModeUI(res);
    await pollMirror(true);
    return res;
  }catch(err){
    log('异常',err.message,'red');
    return {ok:false,detail:err.message};
  }
}
async function pollMirror(forceSync=false){
  if(!mode?.mirror)return;
  try{
    const snap=await kbApi('/mirror/state');
    mirrorPaused=Boolean(snap.paused);
    mirrorActiveName=snap.active||'';
    $('#mirrorStatus').textContent=snap.error||snap.status||(snap.live_send?'真机自动回复运行中':'真机只读镜像运行中');
    $('#mirrorPermBtn').hidden=!snap.permission_missing;
    $('#mirrorPause').textContent=mirrorPaused?'恢复同步':'暂停同步';
    applyMirrorModeUI(snap);
    whitelistContacts=snap.contacts||[];
    whitelistCandidates=snap.candidates||[];
    renderWlControls();
    if(forceSync||snap.version!==mirrorVersion){
      mirrorVersion=snap.version;
      if(connected)await invoke({op:'mirror_sync',state:snap}).catch(()=>{});
      if(Array.isArray(snap.events)&&snap.events.length){
        eventsBox.replaceChildren();
        snap.events.forEach(ev=>{
          const row=document.createElement('div');row.className='log '+(ev.tone||'');
          add(row,'time','',ev.time||'');add(row,'b','',ev.label||'');add(row,'span','',ev.text||'');
          if(ev.reply){
            const cp=add(row,'button','log-copy','复制回复');cp.type='button';
            cp.onclick=()=>{navigator.clipboard?.writeText(ev.reply).catch(()=>{});cp.textContent='已复制';setTimeout(()=>cp.textContent='复制回复',1500);};
          }
          eventsBox.append(row);
        });
      }
    }
  }catch{}
}
$('#mirrorPause').onclick=async()=>{
  try{await kbApi('/mirror/pause',{paused:!mirrorPaused});await pollMirror();}catch(err){log('异常',err.message,'red');}
};
$('#mirrorPermBtn').onclick=async()=>{
  try{
    await kbApi('/mirror/open-permission',{});
    log('权限','已打开系统「屏幕录制」设置，勾选终端后重开即可生效');
  }catch(err){log('异常',err.message,'red');}
};
$('#mirrorAccBtn').onclick=openAccessibilitySettings;
$('#mirrorAccOpen2').onclick=openAccessibilitySettings;
$('#liveConfirmOpenAcc').onclick=openAccessibilitySettings;
$('#mirrorAccRetry').onclick=async()=>{
  const res=await setMirrorSendMode(true,false);
  if(!res.ok&&res.accessibility_missing){
    $('#liveConfirmErrText').textContent='仍未检测到控制权限：请在「系统设置 → 隐私与安全性 → 系统与App保护覆盖」（旧版叫「辅助功能」，非「无障碍」）添加「终端」，在 macOS 27 弹窗中依次点完 4 个红色「好」后再点左下角「允许系统与App保护覆盖」；如刚设置完未生效，按 ⌘Q 退出后重开即可。';
    $('#liveConfirmOpenAcc').hidden=false;
    $('#liveConfirmError').hidden=false;
    $('#confirmLiveSend').textContent='我已开启，重新检测并启用';
    $('#liveConfirmDialog').showModal();
  }
};
$('#modeMirrorBtn').onclick=()=>{if(mirrorLiveSend)setMirrorSendMode(false);};
$('#modeLiveBtn').onclick=()=>{
  if(mirrorLiveSend)return;
  $('#liveConfirmError').hidden=true;
  $('#liveConfirmOpenAcc').hidden=true;
  $('#confirmLiveSend').textContent='确认开启真机自动回复';
  $('#liveConfirmDialog').showModal();
};
$('#closeLiveConfirm').onclick=()=>$('#liveConfirmDialog').close();
$('#cancelLiveConfirm').onclick=()=>$('#liveConfirmDialog').close();
$('#confirmLiveSend').onclick=async()=>{
  const btn=$('#confirmLiveSend');
  btn.disabled=true;
  try{
    const res=await setMirrorSendMode(true,false);
    if(res.ok&&res.live_send){
      $('#liveConfirmDialog').close();
      return;
    }
    $('#liveConfirmErrText').textContent=res.accessibility_missing
      ?'尚未授予控制权限，当前无法向真机微信发送消息。请点下方按钮直达「隐私与安全性 → 系统与App保护覆盖」（旧版叫「辅助功能」，非「无障碍」）添加「终端」；macOS 27 弹出 4 项风险确认时，依次点完 4 个红色「好」，左下角「允许系统与App保护覆盖」就会亮起，确认后再点重试（若未立即生效，按 ⌘Q 重开即可）。'
      :(res.detail||'开启真机自动回复失败，请检查权限与配置。');
    $('#liveConfirmOpenAcc').hidden=!res.accessibility_missing;
    $('#liveConfirmError').hidden=false;
    btn.textContent='我已开启，重新检测并启用';
  }finally{btn.disabled=false;}
};
$('#mirrorSwitchCheck').onchange=()=>{
  if(mirrorLiveSend)setMirrorSendMode(true,$('#mirrorSwitchCheck').checked);
};
$('#mirrorAddWl').onsubmit=async e=>{
  e.preventDefault();
  const raw=$('#mirrorWlInput').value.trim();if(!raw)return;
  const names=raw.split(/[,，\n]/).map(s=>s.trim()).filter(Boolean);
  for(const name of names)await mutateWhitelist('add',name);
  $('#mirrorWlInput').value='';
  await pollMirror();
};
showCases();lock();
fetch('/mode').then(r=>r.json()).then(config=>{
 mode=config;
 if(mode.mirror){
   $('#isolationPill').innerHTML=icon('shield')+'真机只读镜像 · 回复仅落在模拟机（零风控）';
   $('#model').textContent='真机镜像 · '+(mode.cloud?mode.model:'离线规则');
   $('#mirrorBar').hidden=false;
   $('#warning').hidden=false;
   $('#warning').textContent='真机镜像模式仅做只读截图识别，绝不点击或发送真机微信；所有自动回复只出现在左侧模拟微信窗口。';
 }else{
   $('#model').textContent=mode.cloud?'云端 · '+mode.model:'离线 · 本地知识库';
   $('#warning').hidden=!mode.cloud;
 }
 pair();
}).catch(()=>log('异常','读取模型配置失败，请重新启动模拟器','red'));
setInterval(()=>{if(mode?.mirror)pollMirror();else if($('#auto').checked)tick();},1200);
