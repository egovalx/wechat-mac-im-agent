"use strict";
// High-craft editorial WeChat-style avatars + authentic 9-grid/6-grid group mosaics + File Transfer Assistant
const singleArt=[
  // 0: Self (知回 — misty emerald mountain dawn)
  '<defs><linearGradient id="g0" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="#c9e4e7"/><stop offset="55%" stop-color="#eef5ee"/><stop offset="100%" stop-color="#d8e7db"/></linearGradient></defs><rect width="64" height="64" fill="url(#g0)"/><circle cx="46" cy="18" r="7.5" fill="#fff7d6"/><path d="M-4 50 22 21l18 20 12-10 16 19v18H-4Z" fill="#5e8780"/><path d="M-4 56 16 37l17 12 16-14 19 21v12H-4Z" fill="#2e5953"/><path d="M0 54q32-9 64 3v7H0Z" fill="#1e3f3b" opacity=".55"/>',
  // 1: 林晓 (warm ceramic tea cup & sunlight portrait)
  '<defs><linearGradient id="g1" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="#f7dfd0"/><stop offset="100%" stop-color="#e9c1a7"/></linearGradient></defs><rect width="64" height="64" fill="url(#g1)"/><circle cx="50" cy="14" r="14" fill="#fff5e6" opacity=".55"/><path d="M10 64c2-14 11-20 22-20s20 6 22 20Z" fill="#597e6e"/><path d="M16 32c0-13 7-21 16-21s16 8 16 21c0 8-2 15-4 18H20c-2-3-4-10-4-18Z" fill="#3a2c27"/><ellipse cx="32" cy="31" rx="12.5" ry="13.5" fill="#fde3ce"/><path d="M18 28c6-1 14-5 19-11 3 6 7 9 10 10-1-10-7-15-15-15-8 0-14 6-14 16Z" fill="#3a2c27"/><circle cx="27" cy="31" r="1.4" fill="#3d2822"/><circle cx="37" cy="31" r="1.4" fill="#3d2822"/><path d="M29.5 36.5q2.5 2.2 5 0" stroke="#9e5a49" stroke-width="1.5" stroke-linecap="round" fill="none"/><circle cx="23.5" cy="34.5" r="2.2" fill="#f2a294" opacity=".55"/><circle cx="40.5" cy="34.5" r="2.2" fill="#f2a294" opacity=".55"/>',
  // 2: 陈屿 (deep twilight mountain ridge & moon)
  '<defs><linearGradient id="g2" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="#2c3e66"/><stop offset="65%" stop-color="#5a76a4"/><stop offset="100%" stop-color="#9cb2cf"/></linearGradient></defs><rect width="64" height="64" fill="url(#g2)"/><circle cx="43" cy="18" r="7" fill="#f7ebd2"/><path d="M-2 52 18 29l15 14 14-18 19 27v14H-2Z" fill="#2c3e5e"/><path d="M-2 57 25 36l16 14 12-9 13 16v9H-2Z" fill="#1a2740"/>',
  // 3: 小橘 (warm ginger tabby cat close-up)
  '<defs><linearGradient id="g3" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="#f4ece2"/><stop offset="100%" stop-color="#e2d4c2"/></linearGradient></defs><rect width="64" height="64" fill="url(#g3)"/><path d="M12 52c-4-9-2-22 2-31l2-11 12 9c3-.8 5-.8 8 0l12-9 2 11c4 9 6 22 2 31-4 8-12 12-20 12s-16-4-20-12Z" fill="#d99455"/><path d="M18 49c0-9 6-14 14-14s14 5 14 14c0 7-6 11-14 11s-14-4-14-11Z" fill="#fff7ee"/><path d="M27 18v7M32 16v9M37 18v7" stroke="#b06c33" stroke-width="2" stroke-linecap="round"/><circle cx="23" cy="34" r="2.6" fill="#2f2219"/><circle cx="41" cy="34" r="2.6" fill="#2f2219"/><circle cx="23.8" cy="33.2" r=".9" fill="#fff"/><circle cx="41.8" cy="33.2" r=".9" fill="#fff"/><path d="m29.5 40 2.5 2.4 2.5-2.4Z" fill="#c97268"/><path d="M32 42.4q-2.5 3.6-5.5 1.8M32 42.4q2.5 3.6 5.5 1.8" fill="none" stroke="#6c4530" stroke-width="1.5" stroke-linecap="round"/>',
  // 4: Group tile / Pottery studio scene (used inside mosaic)
  '<rect width="64" height="64" fill="#d8e4dc"/><path d="M0 44 22 28l18 8 24-16v44H0Z" fill="#6f9c7f"/><path d="M18 38h28v18H18Z" fill="#f7e7ce"/><path d="M14 40 32 25l18 15Z" fill="#b45d44"/><rect x="27" y="45" width="10" height="11" fill="#7c523f"/>',
  // 5: 海边散步 (golden hour sunset over ocean)
  '<defs><linearGradient id="g5" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="#f2b88f"/><stop offset="52%" stop-color="#fae1be"/><stop offset="53%" stop-color="#4e8c96"/><stop offset="100%" stop-color="#2c5968"/></linearGradient></defs><rect width="64" height="64" fill="url(#g5)"/><circle cx="32" cy="31" r="11" fill="#ff8f66"/><path d="M18 37h28M22 41h20M26 45h12" stroke="#ffe7c2" stroke-width="1.8" stroke-linecap="round" opacity=".85"/><path d="M0 64V44l14 10 10 10ZM64 64V47L46 64Z" fill="#203d49"/>',
  // 6: Design studio minimal geometric
  '<defs><linearGradient id="g6" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="#4a6cf7"/><stop offset="100%" stop-color="#7c98ff"/></linearGradient></defs><rect width="64" height="64" fill="url(#g6)"/><circle cx="22" cy="24" r="10" fill="#fff" opacity=".92"/><rect x="28" y="28" width="22" height="22" rx="5" fill="#1d2f6f" opacity=".6"/>',
  // 7: 周一咖啡 (latte art overhead shot)
  '<defs><linearGradient id="g7" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="#ead8cb"/><stop offset="100%" stop-color="#d5b9a5"/></linearGradient></defs><rect width="64" height="64" fill="url(#g7)"/><circle cx="32" cy="32" r="21" fill="#fbf7f2" stroke="#cbb5a2" stroke-width="2"/><circle cx="32" cy="32" r="16.5" fill="#8b5a3c"/><path d="M32 22c-6 4-7 11-2 15 1.5 1.2 2.5 2.8 2 4.5-.5-1.7.5-3.3 2-4.5 5-4 4-11-2-15Z" fill="#f7ecdf" opacity=".92"/>',
  // 8: 文件传输助手 (authentic WeChat green icon!)
  '<rect width="64" height="64" fill="#07c160"/><rect x="12" y="15" width="32" height="24" rx="2.8" fill="none" stroke="#fff" stroke-width="2.8"/><path d="M22 45h12M28 39v6" stroke="#fff" stroke-width="2.8" stroke-linecap="round"/><rect x="37" y="26" width="15" height="23" rx="2.5" fill="#07c160" stroke="#fff" stroke-width="2.6"/><circle cx="44.5" cy="44.5" r="1.3" fill="#fff"/>',
  // 9: 陌生访客 (authentic WeChat default gray-blue silhouette)
  '<rect width="64" height="64" fill="#c9d5e2"/><circle cx="32" cy="24" r="10.5" fill="#eef3f8"/><path d="M12 64c1-14 9-22 20-22s19 8 20 22Z" fill="#eef3f8"/>'
];

// Authentic WeChat group chat mosaic generator (6-grid or 9-grid tiles on #dcdee0)
function mosaicSvg(ids){
  const n=ids.length<=4?2:3;
  const gap=2.4,pad=3;
  const cell=(64-pad*2-gap*(n-1))/n;
  const rows=Math.ceil(ids.length/n);
  const startY=(64-(rows*cell+(rows-1)*gap))/2;
  let inner='<rect width="64" height="64" fill="#dddfe2"/>';
  ids.forEach((aid,i)=>{
    const r=Math.floor(i/n),c=i%n;
    const rowCount=r===rows-1?ids.length-r*n:n;
    const rowW=rowCount*cell+(rowCount-1)*gap;
    const startX=(64-rowW)/2;
    const x=startX+c*(cell+gap),y=startY+r*(cell+gap);
    inner+='<svg x="'+x.toFixed(1)+'" y="'+y.toFixed(1)+'" width="'+cell.toFixed(1)+'" height="'+cell.toFixed(1)+'" viewBox="0 0 64 64">'+singleArt[aid]+'</svg>';
  });
  return inner;
}

const groupMosaics={
  4:[0,1,2,4,7,3],
  6:[6,2,5,0,1,7,3,4,9]
};

function avatarHtml(id){
  const body=groupMosaics[id]?mosaicSvg(groupMosaics[id]):singleArt[id]||singleArt[9];
  return '<svg viewBox="0 0 64 64" aria-hidden="true">'+body+'</svg>';
}
function avatar(parent,id){
  add(parent,'span','avatar').innerHTML=avatarHtml(id);
}
avatar($('#profile'),0);

let state,toastTimer,quoting=null,whitelistNames=['林晓','陈屿'];
const nameOf=id=>state?.items?.[id]?.name??seeds[id]?.[0]??'';
const draft=$('#draft'),thread=$('#messages');
function now(){return new Date().toTimeString().slice(0,5);}

function parseSeedMessage(raw,group){
  const self=raw.startsWith('>');
  let body=raw.replace(/^>/,'');
  let sender='';
  if(group&&!self&&body.includes('|')){
    const idx=body.indexOf('|');
    sender=body.slice(0,idx);
    body=body.slice(idx+1);
  }
  const kind=body.startsWith('[文件]')?'file':body.startsWith('[语音]')?'voice':'text';
  return {self,text:body,kind,sender,senderAvatar:sender==='林老师'?4:sender==='阿哲'?6:2};
}

function resetClient(){
  quoting=null;
  $('#quoteBar').hidden=true;
  $('#drawer').hidden=true;
  closePopovers();
  state={
    active:0,
    items:seeds.map(([name,av,time,history])=>{
      const group=name.endsWith(')');
      return {
        name,avatar:av,time,unread:0,draft:'',group,pinned:false,muted:group,
        messages:history.map(t=>parseSeedMessage(t,group))
      };
    })
  };
  $('#filter').value='';$('#clearFilter').hidden=true;
  draft.value='';
  renderClient();
}

function orderedIndices(){
  const idx=state.items.map((_,i)=>i);
  return idx.sort((a,b)=>(state.items[b].pinned?1:0)-(state.items[a].pinned?1:0)||a-b);
}

function renderList(){
  const nav=$('#rows');nav.replaceChildren();
  let totalUnread=0;
  const kw=$('#filter').value.trim().toLowerCase();
  for(const id of orderedIndices()){
    const item=state.items[id];
    if(!item.muted)totalUnread+=item.unread;
    const last=item.messages.at(-1);
    const previewText=last?.recalled?(last.self?'你撤回了一条消息':item.name+'撤回了一条消息'):(last?.text||item.preview||'');
    if(kw&&![item.name,previewText].join(' ').toLowerCase().includes(kw))continue;
    const cls='peer'+(id===state.active?' active':'')+(item.pinned?' pinned':'');
    const row=add(nav,'button',cls);
    row.dataset.id=String(id);
    row.setAttribute('aria-label',item.name);
    row.onclick=()=>openChat(id);
    row.oncontextmenu=e=>{e.preventDefault();showRowMenu(e,id);};
    const portrait=add(row,'div','portrait');
    avatar(portrait,item.avatar);
    if(item.unread){
      const b=add(portrait,'em','badge'+(item.muted?' dot-only':''),item.muted?'':String(item.unread>99?'99+':item.unread));
      if(item.muted)b.setAttribute('aria-label',item.unread+' 条未读');
    }
    const body=add(row,'div'),meta=add(body,'div','meta');
    add(meta,'strong','',item.name);
    add(meta,'time','',item.time);
    const preview=add(body,'div','preview');
    const span=add(preview,'span');
    if(item.draft){
      add(span,'span','draft-tag','[草稿]');
      span.append(item.draft);
    }else if(item.group&&last&&!last.self&&!last.recalled&&last.sender){
      span.textContent=last.sender+'：'+previewText;
    }else{
      span.textContent=previewText;
    }
    if(item.muted)add(preview,'i').innerHTML=icon('mute');
  }
  if(!nav.children.length)add(nav,'div','stamp','没有找到相关聊天');
  $('#unread').textContent=totalUnread?(totalUnread>99?'99+':String(totalUnread)):'';
}

function renderBubbleContent(body,m){
  body.dataset.kind=m.kind;
  body.dataset.text=m.text;
  if(m.kind==='file'){
    body.classList.add('attachment');
    const fname=m.text.replace(/^\[文件\]\s*/,'')||'未命名文件.pdf';
    const ext=(fname.split('.').pop()||'PDF').slice(0,4).toUpperCase();
    const main=add(body,'div','file-main');
    const info=add(main,'div','file-info');
    add(info,'div','file-name',fname);
    add(info,'div','file-size','248 KB');
    add(main,'div','file-badge',ext);
    add(body,'div','file-foot','微信电脑版');
  }else if(m.kind==='voice'){
    body.classList.add('voice-msg');
    const sec=(m.text.match(/\d+/)||['8'])[0];
    add(body,'i').innerHTML=icon('wave');
    add(body,'span','voice-dur',sec+'"');
    body.onclick=()=>toast('模拟语音消息（'+sec+' 秒）');
  }else{
    body.textContent=m.text;
  }
}

function renderClient(preserveScroll=false){
  const prevTop=thread.scrollTop;
  const item=state.items[state.active];
  $('#title').textContent=item.name;
  thread.replaceChildren();
  if(!state.mirror){
    add(thread,'div','stamp','10:12');
  }else if(item.messages.length&&item.messages[0].time){
    add(thread,'div','stamp',item.messages[0].time);
  }
  const baseLen=state.mirror?-1:(seeds[state.active]?.[3]?.length??-1);
  for(const [idx,m] of item.messages.entries()){
    if(baseLen>=0&&idx===baseLen&&m.time)add(thread,'div','stamp',m.time);
    if(m.recalled){
      add(thread,'div','sys-tip',m.self?'你撤回了一条消息':item.name+'撤回了一条消息');
      continue;
    }
    const row=add(thread,'div','message'+(m.self?' mine':''));
    avatar(row,m.self?0:(item.group&&m.senderAvatar!=null?m.senderAvatar:item.avatar));
    const col=add(row,'div','msg-col');
    if(item.group&&!m.self&&m.sender)add(col,'span','sender-name',m.sender);
    const body=add(col,'div','bubble');
    renderBubbleContent(body,m);
    body.oncontextmenu=e=>{e.preventDefault();showMsgMenu(e,idx,m);};
    if(m.quote)add(col,'div','quote-pill',m.quote);
    if(m.simReply)add(col,'div','sim-reply-tag','模拟自动回复 · 未发往真机');
  }
  draft.value=item.draft;
  $('#send').disabled=!draft.value.trim();
  thread.scrollTop=preserveScroll?prevTop:thread.scrollHeight;
  renderList();
  if(!$('#drawer').hidden)renderDrawer();
}

function avatarIdForName(name,group){
  if(name==='文件传输助手')return 8;
  if(group)return (name.length%2===0)?4:6;
  const known={'林晓':1,'陈屿':2,'小橘':3,'海边散步':5,'周一咖啡':7,'陌生访客':9};
  if(name in known)return known[name];
  let h=0;for(const ch of name)h=(h*31+ch.charCodeAt(0))%7;
  return [1,2,3,5,7,9,1][h];
}

function syncMirror(snap){
  if(!snap||!Array.isArray(snap.items))return;
  if(Array.isArray(snap.contacts))whitelistNames=snap.contacts;
  if(!snap.items.length){
    state={active:0,mirror:true,items:[{name:'等待真机微信…',avatar:9,time:now(),unread:0,draft:'',group:false,pinned:false,muted:false,messages:[]}]};
    renderClient();
    return;
  }
  const prevActive=state?.items?.[state.active];
  const prevByName=new Map((state?.items||[]).map(it=>[it.name,it]));
  const wasNearBottom=thread.scrollHeight-thread.scrollTop-thread.clientHeight<60;
  const items=snap.items.map(it=>{
    const prev=prevByName.get(it.name);
    return {
      name:it.name,
      avatar:avatarIdForName(it.name,it.group),
      time:it.time||now(),
      unread:it.unread||0,
      draft:prev?.draft||'',
      group:Boolean(it.group),
      pinned:Boolean(prev?.pinned),
      muted:prev?Boolean(prev.muted):Boolean(it.group),
      preview:it.preview||'',
      messages:(it.messages||[]).map(m=>({
        self:Boolean(m.self),
        text:m.text||'',
        kind:m.kind||'text',
        sender:m.sender||'',
        senderAvatar:m.sender?avatarIdForName(m.sender,false):2,
        simReply:Boolean(m.simReply),
        time:m.time||''
      }))
    };
  });
  let activeIdx=items.findIndex(it=>it.name===snap.active);
  if(activeIdx<0)activeIdx=0;
  const nextActive=items[activeIdx];
  const sameThread=Boolean(prevActive&&nextActive&&prevActive.name===nextActive.name&&prevActive.messages.length===nextActive.messages.length);
  state={active:activeIdx,mirror:true,items};
  renderClient(sameThread&&!wasNearBottom);
}
function openChat(id){
  state.active=id;
  state.items[id].unread=0;
  quoting=null;$('#quoteBar').hidden=true;
  closePopovers();
  renderClient();
}

function push(id,text,self=false,kind='text',quote=''){
  const item=state.items[id];item.time=now();
  const msg={self,text,kind,time:item.time};
  if(quote)msg.quote=quote;
  if(item.group&&!self){msg.sender='林老师';msg.senderAvatar=4;}
  item.messages.push(msg);
  if(item.messages.length>100)item.messages.shift();
  if(id!==state.active){item.unread++;renderList();}
  else renderClient();
}

function setDraft(text){
  draft.value=text;draft.dispatchEvent(new Event('input',{bubbles:true}));
}

function sendText(){
  const text=draft.value.trim();if(!text)return;
  const q=quoting||'';
  quoting=null;$('#quoteBar').hidden=true;
  setDraft('');
  push(state.active,text,true,'text',q);
  draft.focus();
}

function toast(text){
  const box=$('#toast');box.textContent=text;box.hidden=false;
  clearTimeout(toastTimer);toastTimer=setTimeout(()=>box.hidden=true,2200);
}

function closePopovers(){
  $('#emojiPop').hidden=true;
  $('#profilePop').hidden=true;
  $('#ctxMenu').hidden=true;
}

function showMenuAt(x,y,entries){
  const menu=$('#ctxMenu');menu.replaceChildren();
  entries.forEach(entry=>{
    if(entry==='---'){add(menu,'div','ctx-sep');return;}
    const [label,fn,danger]=entry;
    const btn=add(menu,'button',danger?'danger':'',label);
    btn.onclick=()=>{menu.hidden=true;fn();};
  });
  menu.hidden=false;
  const rect=menu.getBoundingClientRect();
  const left=Math.min(x,window.innerWidth-rect.width-8);
  const top=Math.min(y,window.innerHeight-rect.height-8);
  menu.style.left=Math.max(8,left)+'px';
  menu.style.top=Math.max(8,top)+'px';
}

function showRowMenu(e,id){
  const item=state.items[id];
  showMenuAt(e.clientX,e.clientY,[
    [item.pinned?'取消置顶':'置顶',()=>{item.pinned=!item.pinned;renderList();}],
    [item.unread?'标为已读':'标为未读',()=>{item.unread=item.unread?0:1;renderList();}],
    [item.muted?'取消消息免打扰':'消息免打扰',()=>{item.muted=!item.muted;renderList();}],
    '---',
    ['清空聊天记录',()=>{item.messages=[];if(state.active===id)renderClient();else renderList();},true]
  ]);
}

function showMsgMenu(e,idx,m){
  const item=state.items[state.active];
  const entries=[
    ['复制',()=>{navigator.clipboard?.writeText(m.text).catch(()=>{});toast('已复制消息文本');}],
    ['引用',()=>{
      const who=m.self?'我':(m.sender||item.name);
      quoting=who+'：'+m.text.slice(0,48);
      $('#quoteText').textContent=quoting;
      $('#quoteBar').hidden=false;
      draft.focus();
    }],
    ['转发',()=>toast('模拟窗口不支持转发到其他账号')]
  ];
  if(m.self){
    entries.push('---',['撤回',()=>{item.messages[idx]={self:true,recalled:true,text:'',kind:'text'};renderClient();},true]);
  }
  showMenuAt(e.clientX,e.clientY,entries);
}

function renderDrawer(){
  const item=state.items[state.active];
  const box=$('#drawerBody');box.replaceChildren();
  const grid=add(box,'div','member-grid');
  const members=item.group
    ?[['知回',0],['林老师',4],['林晓',1],['陈屿',2]]
    :[[item.name,item.avatar]];
  members.forEach(([label,aid])=>{
    const cell=add(grid,'div','member-cell');
    avatar(cell,aid);add(cell,'span','',label);
  });
  const addCell=add(grid,'div','member-cell');
  const plusBtn=add(addCell,'button','member-add');plusBtn.innerHTML=icon('plus');
  plusBtn.onclick=()=>toast('模拟窗口不支持拉群');
  add(addCell,'span','','添加');

  const card=add(box,'div','drawer-card');
  const wl=add(card,'div','drawer-row');
  add(wl,'span','','自动回复状态');
  const inWl=!item.group&&whitelistNames.includes(item.name);
  add(wl,'span','drawer-pill'+(inWl?'':' muted'),inWl?'白名单内':'不自动回复');

  const muteRow=add(card,'label','drawer-row toggle');
  add(muteRow,'span','','消息免打扰');
  const muteIn=add(muteRow,'input');muteIn.type='checkbox';muteIn.checked=item.muted;
  muteIn.onchange=()=>{item.muted=muteIn.checked;renderList();};

  const pinRow=add(card,'label','drawer-row toggle');
  add(pinRow,'span','','置顶聊天');
  const pinIn=add(pinRow,'input');pinIn.type='checkbox';pinIn.checked=item.pinned;
  pinIn.onchange=()=>{item.pinned=pinIn.checked;renderList();};

  const clearBtn=add(box,'button','drawer-danger','清空聊天记录');
  clearBtn.onclick=()=>{item.messages=[];renderClient();toast('已清空当前模拟记录');};
}

function renderEmojiPop(tab='classic'){
  const pop=$('#emojiPop');pop.replaceChildren();
  const tabs=add(pop,'div','emoji-tabs');
  [['classic','默认表情'],['gesture','手势与互动']].forEach(([k,label])=>{
    const b=add(tabs,'button',tab===k?'on':'',label);
    b.onclick=()=>renderEmojiPop(k);
  });
  const grid=add(pop,'div','emoji-grid');
  const list=tab==='classic'
    ?['😀','😄','😁','😆','😅','😂','🤣','😊','🥰','😍','😎','🤓','🤔','😳','🥺','😭','😤','🥳','😴','🤗','🤭','🤫','🫡','🫠']
    :['👍','👏','🙏','🤝','👌','✌️','💪','❤️','✨','🎉','🌻','☕','🍵','🏺','🎨','🎲','✊','✋','✌️','🍀','🌟','🔥','💡','📌'];
  list.forEach(e=>{
    add(grid,'button','',e).onclick=()=>{
      pop.hidden=true;setDraft(draft.value+e);draft.focus();
    };
  });
}

function renderProfilePop(){
  const pop=$('#profilePop');pop.replaceChildren();
  const top=add(pop,'div','profile-top');
  avatar(top,0);
  const meta=add(top,'div','profile-meta');
  add(meta,'strong','','知回');
  add(meta,'small','','微信号：zhihui_pottery');
  add(meta,'small','','地区：杭州 · 青禾陶艺');
  add(pop,'div','profile-note','虚构测试账号，所有聊天与自动回复操作均在本机隔离页面内完成，不连接真实微信。');
}

function popup(title,text=''){
  const box=$('#popBody');box.replaceChildren();$('#popTitle').textContent=title;
  if(text)add(box,'p','',text);$('#popup').showModal();return box;
}

function choose(){
  const box=popup('发起聊天 · 选择模拟会话');
  state.items.forEach((item,id)=>{
    const btn=add(box,'button');avatar(btn,item.avatar);btn.append(item.name);
    btn.onclick=()=>{$('#popup').close();$('#filter').value='';$('#clearFilter').hidden=true;openChat(id);};
  });
}

// Resizable composer splitter (authentic Mac WeChat behavior)
let dragging=false,startY=0,startH=152;
$('#splitter').onpointerdown=e=>{
  dragging=true;startY=e.clientY;startH=$('#editor').getBoundingClientRect().height;
  $('#splitter').setPointerCapture(e.pointerId);
};
$('#splitter').onpointermove=e=>{
  if(!dragging)return;
  const next=Math.max(124,Math.min(300,Math.round(startH+(startY-e.clientY))));
  $('#editor').style.height=next+'px';
};
$('#splitter').onpointerup=()=>{dragging=false;};

$('#expandEditor').onclick=()=>{
  $('#editor').style.height='';
  $('#editor').classList.toggle('expanded');
  draft.focus();
};

draft.oninput=()=>{state.items[state.active].draft=draft.value;$('#send').disabled=!draft.value.trim();renderList();};
draft.onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();sendText();}};
$('#filter').oninput=()=>{$('#clearFilter').hidden=!$('#filter').value;renderList();};
$('#clearFilter').onclick=()=>{$('#filter').value='';$('#clearFilter').hidden=true;renderList();$('#filter').focus();};
$('#send').onclick=sendText;
$('#cancelQuote').onclick=()=>{quoting=null;$('#quoteBar').hidden=true;};
$('#close').onclick=()=>$('#popup').close();
$('#closeDrawer').onclick=()=>{$('#drawer').hidden=true;};
$('#chats').onclick=()=>{$('#filter').value='';$('#clearFilter').hidden=true;renderList();$('#rows').scrollTop=0;};
$('#contacts').onclick=choose;$('#plus').onclick=choose;
$('#profile').onclick=e=>{
  e.stopPropagation();
  const pop=$('#profilePop'),show=pop.hidden;
  closePopovers();
  if(show){renderProfilePop();pop.hidden=false;}
};
$('#emoji').onclick=e=>{
  e.stopPropagation();
  const pop=$('#emojiPop'),show=pop.hidden;
  closePopovers();
  if(show){renderEmojiPop();pop.hidden=false;}
};
$('#details').onclick=()=>{
  const d=$('#drawer');d.hidden=!d.hidden;
  if(!d.hidden)renderDrawer();
};
$('#more').onclick=()=>popup('模拟范围','1:1 模拟 macOS 微信 4.x 桌面端外观与交互：支持切换会话、搜索、右键置顶/免打扰/引用/撤回、拖动调整输入区、收发文字与模拟文件。按 Enter 发送，Shift + Enter 换行。此窗口不会登录或连接真实微信。');
function showHistory(){
  const box=popup('聊天记录 · '+nameOf(state.active));
  for(const m of state.items[state.active].messages){
    if(m.recalled)continue;
    add(box,'p','',(m.self?'我　':(m.sender||nameOf(state.active))+'　')+m.text);
  }
}
$('#history').onclick=showHistory;
$('#headSearch').onclick=showHistory;
$('#file').onclick=()=>push(state.active,'[文件] 课程安排.pdf',true,'file');
$('#files').onclick=()=>openChat(8);
for(const id of ['cut','phone','starred','moments','channels','miniprograms','editorFav','mic','voice','video']){
  const el=$('#'+id);
  if(el)el.onclick=()=>toast('模拟窗口未连接此功能');
}
document.addEventListener('click',e=>{
  if(!e.target.closest('.popover,.ctx-menu,#emoji,#profile'))closePopovers();
});
resetClient();
