"use strict";
const $ = selector => document.querySelector(selector);
const paths = {
  mark:'M5 17 3 21l5-1.8A9 9 0 1 0 5 17ZM8.5 12l2.3 2.3 5-5',
  chat:'M4 18v3l5-3h9a3 3 0 0 0 3-3V6a3 3 0 0 0-3-3H6a3 3 0 0 0-3 3v9q0 2 1 3M8 9h8M8 13h5',
  book:'M12 6Q8 3 2 5v14q6-2 10 1 4-3 10-1V5q-6-2-10 1v14',
  help:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M9 9a3 3 0 1 1 4 3q-1 .5-1 2M12 17h.01',
  close:'m6 6 12 12M18 6 6 18',
  shield:'M12 2q4 3 9 3v6q-1 7-9 11-8-4-9-11V5q5 0 9-3M8 12l3 3 5-6',
  reset:'M3 5v6h6M4 10a8.5 8.5 0 1 1 1 7',
  send:'M21 3 3 10l8 3 3 8 7-18Zm0 0L11 13',
  pulse:'M2 12h5l3-9 4 18 3-9h5',
  tick:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0m-15 0 3.5 3.5L17 9',
  stop:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M5 5l14 14',
  spark:'m11 3 2.8 6.2L20 12l-6.2 2.8L11 21l-2.8-6.2L2 12l6.2-2.8L11 3Zm8-2v5m-2.5-2.5h5'
};
function icon(key) {
  return '<svg aria-hidden="true" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" fill="none"><path d="'+paths[key]+'"/></svg>';
}
document.querySelectorAll('[data-icon]').forEach(el => el.innerHTML=icon(el.dataset.icon));
const portraits = [
  '<rect width="48" height="48" fill="#f8d6ad"/><circle cx="34" cy="12" r="7" fill="#fff7de"/><path d="M0 32Q15 11 33 33l15-8v23H0" fill="#df8e62"/><path d="M0 41Q28 42 48 24v24H0" fill="#a04b39"/><path d="M11 12q3-1 5 2 1-3 4-3m1-4q2 0 3 2 0-2 3-3" fill="none" stroke="#7a4431" stroke-width="1.4"/>',
  '<rect width="48" height="48" fill="#cbe5f6"/><circle cx="13" cy="12" r="6" fill="#fff"/><path d="M0 40 26 9l22 29v10H0" fill="#6595bc"/><path d="M16 21 26 9l10 13-8-3-4 4-3-4" fill="#f2f7fe"/><path d="M0 26Q26 44 48 28v20H0" fill="#27597b"/><path d="M0 43q30-12 48-2v7H0" fill="#458198"/>',
  '<rect width="48" height="48" fill="#e9e8f2"/><circle cx="24" cy="18" r="9" fill="#9996b1"/><path d="M7 48q0-17 17-17t17 17" fill="#9996b1"/>'
];
let data, selected, busy=false;
let names=[];
function add(parent,tag,cls='',text=''){
  const node=document.createElement(tag);
  node.className=cls;
  node.textContent=text;
  parent.append(node);
  return node;
}
function glyph(parent,key){add(parent,'i').innerHTML=icon(key);}
function avatar(parent,name){
  add(parent,'div','avatar').innerHTML='<svg viewBox="0 0 48 48" aria-hidden="true">'+portraits[names.indexOf(name)]+'</svg>';
}
async function request(path,body){
  const res=await fetch(path,body?{method:"POST",headers:{"Content-Type":"application/json","X-Agent-Demo":"1"},body:JSON.stringify(body)}:{});
  const payload=await res.json();
  if(!res.ok) throw Error(payload.detail || '请求未完成');
  return payload;
}
function info(title){
  const area=$('#modal-body');
  area.replaceChildren();
  $('#modal-title').textContent=title;
  $('#modal').showModal();
  return area;
}
function library(sources=[]){
  const area=info('示例知识库 · 青禾陶艺');
  add(area,'p','','以下均为虚构的演示资料，真实微信使用单独配置的知识库。');
  data.rows.forEach(row=>{
    add(area,'h3','',row.title+(sources.includes(row.title)?' · 本轮引用':''));
    add(area,'p','',row.answer);
  });
}
$('#library').onclick=()=>library();
$('#close').onclick=()=>$('#modal').close();
$('#conversations').onclick=()=>$('textarea').focus();
$('#guide').onclick=()=>{
  const area=info('快速上手');
  [
    ['01   启动本地调试台','在项目目录运行以下命令。演示环境不会操作微信。','.venv/bin/python run_agent.py web'+(data.model?' --llm':'')],
    ['02   模拟一条来信','选择林晓，先发送“以后叫我小满”，再问“我叫什么”。点击消息下方的知识库来源可查看原文。'],
    ['03   检查拦截与隔离','切换到陈屿，问相同问题。陌生访客不在白名单，垃圾消息也会在生成回复前被拦截。'],
    ['04   接入真实微信','配置 .env 后先检查权限。watch 默认只预览，截图识别会调用云端模型。详细步骤见 README。','.venv/bin/python run_agent.py doctor']
  ].forEach(([title,desc,cmd])=>{add(area,'h3','',title);add(area,'p','',desc);if(cmd)add(area,'code','',cmd);});
};
$('#reset').onclick=()=>{
  const area=info('重置会话');
  add(area,'p','','清空与「'+selected+'」的演示记录和记忆？其他会话不会受影响。');
  add(area,'button','','确认重置').onclick=async()=>{
    $('#modal').close();
    try {await request('/clear?chat='+encodeURIComponent(selected),{});data.chats[selected]=[];render();}
    catch(err){$('#error').textContent=err.message;}
  };
  area.lastChild.id='confirm';
};
function bubble(text,me,sources=[]){
  const row=add($('#thread'),'div',me?'bubble-row me':'bubble-row');
  if(me) add(row,'div','brandmark').innerHTML=icon('mark');
  else avatar(row,selected);
  const body=add(row,'div');
  add(body,'div','bubble',text);
  if(sources.some(s=>s!=='系统时钟')){
    const btn=add(body,'button','source');
    glyph(btn,'book');btn.append(sources.join(' · '));btn.onclick=()=>library(sources);
  }
}
function analyze(log,allowed){
  const last=log.at(-1);
  const ctx=log.slice().reverse().find(row=>row.status!=='blocked');
  const stopped=last && !last.reply;
  const result=$('#result');
  result.replaceChildren();result.className=stopped?'warn':'';
  const stat=add(result,'div','stat');
  glyph(stat,stopped?'stop':last?'tick':'chat');
  stat.append(stopped?(last.status==='review'?'转交本人':'已拦截'):last?'已生成回复':'等待来信');
  add(result,'p','',stopped?last.intent:last?'模拟会话 · 未发送到微信':'在左侧选择一个会话开始测试');
  const steps=$('#steps');
  steps.replaceChildren();
  function step(key,title,detail){
    const row=add(steps,'div','step');
    glyph(row,key);
    const content=add(row,'div');
    add(content,'strong','',title);add(content,'small','',detail);
  }
  const ignored=last?.status==='blocked';
  step('shield','消息筛选',!allowed?'白名单外联系人':ignored?last.intent:'白名单内联系人');
  step('spark','意图识别',!last?'等待输入':ignored?'已跳过':last.intent);
  step('book','资料检索',!last?'等待输入':ignored?'已跳过':last.sources.join('、')||'未引用外部资料');
  step('chat','回复生成',!last?'等待输入':ignored?'已跳过':data.model||'离线规则');
  const memory=$('#memory');memory.replaceChildren();
  function metric(label,value){
    const row=add(memory,'div','metric');add(row,'span','',label);add(row,'b','',value);
  }
  metric('本轮参考历史',String(ignored?0:ctx?.turns||0)+' 轮');
  const facts=Object.entries(ctx?.facts||{});
  if(!facts.length) metric('长期记忆','暂无');
  facts.forEach(([label,value])=>metric(label,value));
}
function render(){
  const log=data.chats[selected];
  const allowed=data.contacts.includes(selected);
  $('#contacts').replaceChildren();
  names.forEach((name,index)=>{
    const btn=add($('#contacts'),'button','person'+(name===selected?' selected':''));
    btn.disabled=busy;
    btn.setAttribute('aria-label',name);
    avatar(btn,name);
    const body=add(btn,'div');
    const identity=add(body,'div','identity');
    add(identity,'strong','',name);
    if(data.contacts.includes(name)) glyph(identity,'shield');
    add(body,'small','',data.chats[name].at(-1)?.text||['模拟来信','测试记忆隔离','测试白名单拦截'][index]);
    btn.onclick=()=>{selected=name;$('textarea').value='';$('#error').textContent='';render();};
  });
  $('#name').textContent=selected;
  $('#access').textContent=allowed?'白名单内':'白名单外';
  $('#access').className='pill'+(allowed?'':' warn');
  const thread=$('#thread');
  thread.replaceChildren();
  if(log.length)add(thread,'div','time','今天  '+log[0].time);
  else if(!busy)add(thread,'div','empty',allowed?'发来第一条模拟消息':'此联系人不在白名单内，试试发送一条消息');
  for(const item of log){
    bubble(item.text,false);
    if(item.reply)bubble(item.reply,true,item.sources);
    else add(thread,'div','notice',item.intent+' · 未回复');
  }
  if(busy){bubble($('textarea').value,false);add(thread,'div','time','正在处理来信…');}
  thread.scrollTop=thread.scrollHeight;
  analyze(log,allowed);
  const quick=$('#quick');quick.replaceChildren();
  const examples=allowed?[
    ['记住称呼','以后叫我小满'],['回忆信息','你记得我叫什么吗？'],['到店路线','坐地铁怎么去？'],
    ['垃圾消息','刷单返利，兼职日结'],['查询时间','今天是星期几？']
  ]:[['模拟陌生来信','你好，想约一节课']];
  examples.forEach(([title,text])=>{
    const chip=add(quick,'button','',title);chip.disabled=busy;
    chip.onclick=()=>{$('textarea').value=text;submit();};
  });
  $('#reset').disabled=busy;
  $('textarea').disabled=busy;
  $('#send').disabled=busy||!$('textarea').value.trim();
}
async function submit(){
  const text=$('textarea').value.trim();
  if(!text || busy)return;
  busy=true;$('#error').textContent='';render();
  try{
    const item=await request('/message',{id:crypto.randomUUID(),chat:selected,text});
    data.chats[selected].push(item);$('textarea').value='';
  }catch(err){$('#error').textContent=err.message;}
  finally{busy=false;render();$('textarea').focus();}
}
$('form').onsubmit=e=>{e.preventDefault();submit();};
$('textarea').oninput=()=>$('#send').disabled=busy||!$('textarea').value.trim();
$('textarea').onkeydown=e=>{
  if(e.key==='Enter'&&!e.isComposing&&!e.shiftKey){e.preventDefault();submit();}
};
request('/state').then(state=>{
  data=state;names=Object.keys(data.chats);selected=names[0];
  $('#model').textContent=data.model||'离线规则';
  if(data.model)$('#notice').textContent='输入会发给配置的模型。不会读取或发送微信消息。';
  render();
}).catch(()=>$('#error').textContent='调试服务不可用，请重新启动后刷新。');
