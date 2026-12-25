const pictures=[
 ['#c5e7ef','<circle cx="45" cy="17" r="9" fill="#fff7c1"/><path d="M-5 49 30 10l27 37" fill="#486c85"/><path d="m17 25 13-15 13 18-9-5-6 4-4-7" fill="#fff"/><path d="M0 35 34 50l30-24v38H0" fill="#1f665e"/><path d="M0 52Q36 39 64 55v9H0" fill="#6ea371"/><path d="M26 64q18-8 17-14 9 5-2 14" fill="#f0e5ac"/>'],
 ['#ffdeae','<path d="M8 64q0-19 25-19t23 19" fill="#5a8974"/><path d="M12 38Q6 0 33 6q25-3 20 38l-10 4L18 46Z" fill="#392d2a"/><ellipse cx="32" cy="33" rx="18" ry="19" fill="#ffe8cf"/><path d="M12 28q17-2 25-13 4 10 15 12-2-16-17-17Q13 9 12 28" fill="#392d2a"/><path d="M24 31v3m16-3v3m-11 7q3 3 6 0" stroke="#51322c" stroke-width="2" stroke-linecap="round" fill="none"/><path d="M17 37h5m19 0h5" stroke="#ed9d99" stroke-width="3" stroke-linecap="round"/><circle cx="47" cy="12" r="5" fill="#e77750"/>'],
 ['#c6d5fa','<path d="M0 52 13 24l11 17 20-10 20 21v12H0" fill="#596395"/><circle fill="#f6e4ba" cx="37" cy="20" r="12"/><path d="M16 46 42 13l22 31v20H0" fill="#466899"/><path d="m29 30 13-17 15 21-12-6-6 5-3-9" fill="#f2f3fc"/><path d="M0 37q27 20 64 6v21H0" fill="#263858"/><path d="M14 18q4-3 7 1 2-5 6-3" stroke="#445575" fill="none" stroke-width="2"/>'],
 ['#eee1d4','<path fill="#c09b76" d="M8 49Q-1 39 8 23L8 6l16 11q9-2 16 0L56 6v17q12 23-9 32H18Z"/><path fill="#fff7ea" d="M15 47q0-9 13-10l3-18 5 19q26 0 9 17l6 9H13l5-10Z"/><path d="M18 32v3m28-3v3" stroke="#432f23" stroke-width="5" stroke-linecap="round"/><path d="m28 39 4 4 4-4" fill="#764939"/><path d="M32 43q-3 6-7 2m7-2q3 6 7 2" fill="none" stroke="#593826" stroke-width="2"/>'],
 ['#cee4d9','<path d="M0 40 20 24l17 7 27-18v51H0" fill="#76a581"/><path d="m14 34 14-11 14 11v20H14" fill="#ffebc9"/><path d="m9 36 19-16 20 16" fill="#ad5740"/><path d="M22 52V40h10v12" fill="#805141"/><path d="M0 55Q27 57 64 35v29H0" fill="#38654c"/><circle cx="50" cy="12" r="6" fill="#fffac9"/>'],
 ['#ffefca','<circle fill="#ffa173" cx="32" cy="30" r="17"/><path d="M0 31q35 8 64-1v34H0" fill="#66afaf"/><path d="M18 39h30M10 45h19m-1 5h12" stroke="#fdf0ce" stroke-width="2"/><path d="M0 64V29l10 14 10 1 12 20M64 64V41L42 64" fill="#304f62"/>'],
 ['#abc1e8','<path d="M0 45Q13 8 21 36q17-16 20 2 17-6 23 5v21H0" fill="#f1f4ef"/><path d="M0 64V49l32-11 32 17v9" fill="#3862b6"/><path d="m18 23 32-11-14 19-5-9Z" fill="#fff"/>'],
 ['#f0c9bb','<ellipse cx="33" cy="50" rx="25" ry="7" fill="#bb8469"/><path d="M43 25q22-1 5 13h-6" stroke="#f5e9d7" stroke-width="6" fill="none"/><path d="M11 22h36q0 29-16 29H27Q12 51 11 22" fill="#fff4e3"/><ellipse cx="29" cy="22" rx="18" ry="6" fill="#77452e"/><path d="M25 22q5-6 10 0-5 6-10 0" fill="#efc89b"/>'],
 ['#58b682','<path d="M32 36v14M18 30h28v-16H18Zm0 21h28M11 8h42v30H11Z" stroke="white" stroke-width="3" stroke-linejoin="round" fill="none"/>'],
 ['#c1d4ed','<circle cx="32" cy="22" r="12" fill="#7696bc"/><path d="M9 64q0-25 23-25t23 25" fill="#7696bc"/>']
];
function avatar(parent,id){
 const [color,art]=pictures[id];
 add(parent,'span','avatar').innerHTML='<svg viewBox="0 0 64 64" aria-hidden="true"><rect width="64" height="64" fill="'+color+'"/>'+art+'</svg>';
}
avatar($('#profile'),0);
let state, toastTimer;
const nameOf=id=>seeds[id][0];
const draft=$('#draft'),thread=$('#messages');
function now(){return new Date().toTimeString().slice(0,5);}
function resetClient(){
 state={active:0,items:seeds.map(([name,avatar,time,history])=>({
   name,avatar,time,unread:0,draft:'',group:name.endsWith(')'),
   messages:history.map(text=>({self:text.startsWith('>'),text:text.replace(/^>/,''),kind:'text'}))
 }))};
 $('#filter').value='';draft.value='';renderClient();
}
function renderList(){
 const nav=$('#rows');nav.replaceChildren();
 let count=0;
 state.items.forEach((item,id)=>{
   count+=item.unread;
   const last=item.messages.at(-1);
   if(![item.name,last?.text||''].join(' ').toLowerCase().includes($('#filter').value.trim().toLowerCase()))return;
   const row=add(nav,'button','peer'+(id===state.active?' active':''));
   row.setAttribute('aria-label',item.name);
   row.onclick=()=>openChat(id);
   const portrait=add(row,'div','portrait');
   avatar(portrait,item.avatar);if(item.unread)add(portrait,'em','badge',String(item.unread));
   const body=add(row,'div'),meta=add(body,'div','meta');
   add(meta,'strong','',item.name);add(meta,'time','',item.time);
   const preview=add(body,'div','preview');
   add(preview,'span','',item.draft?'[草稿] '+item.draft:last?.text||'');
   if(item.group)add(preview,'i').innerHTML=icon('mute');
 });
 if(!nav.children.length)add(nav,'div','stamp','没有匹配的会话');
 $('#unread').textContent=count||'';
}
function renderClient(){
 const item=state.items[state.active];
 $('#title').textContent=item.name;
 thread.replaceChildren();add(thread,'div','stamp','10:12');
 for(const [idx,m] of item.messages.entries()){
   if(idx===seeds[state.active][3].length)add(thread,'div','stamp',m.time);
   const row=add(thread,'div','message'+(m.self?' mine':''));
   avatar(row,m.self?0:item.avatar);
   const body=add(row,'div','bubble',m.text);
   body.dataset.kind=m.kind;
   if(m.kind==='file'){body.classList.add('attachment');add(body,'i').innerHTML=icon('folder');}
 }
 draft.value=item.draft;$('#send').hidden=!draft.value.trim();
 thread.scrollTop=thread.scrollHeight;renderList();
}
function openChat(id){
 state.active=id;state.items[id].unread=0;
 renderClient();
}
function push(id,text,self=false,kind='text'){
 const item=state.items[id];item.time=now();
 item.messages.push({self,text,kind,time:item.time});
 if(item.messages.length>100)item.messages.shift();
 if(id!==state.active){item.unread++;renderList();}
 else renderClient();
}
function setDraft(text){
 draft.value=text;draft.dispatchEvent(new Event('input',{bubbles:true}));
}
function sendText(){
 const text=draft.value.trim();if(!text)return;
 setDraft('');push(state.active,text,true);draft.focus();
}
function toast(text){
 const box=$('#toast');box.textContent=text;box.hidden=false;
 clearTimeout(toastTimer);toastTimer=setTimeout(()=>box.hidden=true,2200);
}
function popup(title,text=''){
 const box=$('#popBody');box.replaceChildren();$('#popTitle').textContent=title;
 if(text)add(box,'p','',text);$('#popup').showModal();return box;
}
function choose(){
 const box=popup('选择会话');
 state.items.forEach((item,id)=>{
    const btn=add(box,'button');avatar(btn,item.avatar);btn.append(item.name);
    btn.onclick=()=>{$('#popup').close();$('#filter').value='';openChat(id);};
 });
}
draft.oninput=()=>{state.items[state.active].draft=draft.value;$('#send').hidden=!draft.value.trim();};
draft.onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();sendText();}};
$('#filter').oninput=renderList;
$('#send').onclick=sendText;
$('#close').onclick=()=>$('#popup').close();
$('#chats').onclick=()=>{$('#filter').value='';renderList();$('#rows').scrollTop=0;};
$('#contacts').onclick=choose;$('#plus').onclick=choose;
$('#profile').onclick=()=>popup('我的资料','知回 · 虚构测试账号。所有操作仅在这个页面内生效。');
$('#more').onclick=()=>popup('模拟范围','支持切换会话、搜索、编辑、收发文字、模拟文件和未读消息。按 Enter 发送，Shift + Enter 换行。此窗口不会登录或连接真实微信。');
$('#details').onclick=()=>popup(nameOf(state.active),state.active<2?'已加入模拟白名单，允许自动回复。':'当前会话不参与自动回复。');
$('#history').onclick=()=>{
 const box=popup('聊天记录');
 for(const m of state.items[state.active].messages)add(box,'p','',(m.self?'我　':nameOf(state.active)+'　')+m.text);
};
$('#emoji').onclick=()=>{
 const box=popup('表情');
 for(const e of ['😀','😊','😂','🥰','😎','🤓','😅','👍','🙏','💪','🌻','☕']){
   add(box,'button','face',e).onclick=()=>{$('#popup').close();setDraft(draft.value+e);draft.focus();};
 }
};
$('#file').onclick=()=>push(state.active,'[文件] 课程安排.pdf',true,'file');
$('#files').onclick=()=>openChat(8);
for(const id of ['cut','phone','starred','moments','voice','video']){
 $('#'+id).onclick=()=>toast('模拟窗口未连接此功能');
}
resetClient();
