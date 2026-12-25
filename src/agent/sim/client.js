const area=$('#wechat');
let fault='',running=false,saved=null;
function visible(el,parent){
 const r=el.getBoundingClientRect(),p=parent.getBoundingClientRect();
 return r.height>0&&r.width>0&&r.bottom>p.top&&r.top<p.bottom;
}
function rect(){
 const r=area.getBoundingClientRect();return [r.x,r.y,r.width,r.height].map(Math.round);
}
function snapshot(){
 const bounds=rect(),scale=Math.min(5,Math.max(.5,window.devicePixelRatio));
 const rows=[...document.querySelectorAll('.peer')].filter(row=>visible(row,$('#rows'))).map(row=>{
   const r=row.getBoundingClientRect();
   return {name:row.querySelector('strong').textContent,unread:row.querySelector('.badge')?.textContent||'',
     rect:[r.x-bounds[0],r.y-bounds[1],r.width,r.height].map(v=>Math.round(v*scale))};
 });
 const messages=[...thread.children].filter(row=>row.classList.contains('message')&&visible(row,thread)).map(row=>{
   const m=row.querySelector('.bubble');
   return {self:row.classList.contains('mine'),text:m.dataset.text??m.textContent,kind:m.dataset.kind};
 });
 const name=$('#title').textContent;
 return {name,bounds,scale,rows,messages,group:/[(（]\d+[)）]$/.test(name)};
}
function operate(cmd){
 switch(cmd.op){
 case 'bounds':return rect();
 case 'read':return snapshot();
 case 'recheck':
   if(fault==='switch'){fault='';openChat(1);}
   if(fault==='append'){fault='';push(0,'我再确认一下');}
   return snapshot();
 case 'title':return $('#title').textContent;
 case 'click':{
   const hit=document.elementFromPoint(cmd.x,cmd.y);
   if(!hit || !area.contains(hit))return false;
   const peer=hit.closest('button.peer');
   if(peer){peer.click();return true;}
   if(hit!==draft)return false;
   draft.focus({preventScroll:true});return document.activeElement===draft;
 }
 case 'copy':return document.activeElement===draft?draft.value:null;
 case 'paste':
   if(document.activeElement!==draft||draft.value)return false;
   setDraft(cmd.text);return true;
 case 'return':
   if(document.activeElement!==draft)return false;
   if(fault==='missing'){fault='';setDraft('');return true;}
   draft.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true,cancelable:true}));
   return true;
 default:throw Error('未知的页面操作');
 }
}
for(const kind of ['pointerdown','click','keydown','beforeinput','wheel']){
 area.addEventListener(kind,e=>{
   if(running&&e.isTrusted){e.preventDefault();e.stopImmediatePropagation();}
 },{capture:true,passive:false});
}
function restore(){
 if(!saved)return;
 state=saved.state;$('#filter').value=saved.filter;$('#clearFilter').hidden=!saved.filter;renderClient();
 thread.scrollTop=saved.scroll;$('#rows').scrollTop=saved.top;
 saved=null;running=false;fault='';
}
function command(cmd){
 switch(cmd.op){
 case 'save':
   if(!saved)saved={state,filter:$('#filter').value,scroll:thread.scrollTop,top:$('#rows').scrollTop};
   running=true;$('#popup').close();$('#drawer').hidden=true;closePopovers();return true;
 case 'restore':restore();return true;
 case 'reset':fault='';resetClient();$('#rows').scrollTop=0;return true;
 case 'theme':return area.classList.toggle('dark');
 case 'inject':
   if(!state.items[cmd.id]||typeof cmd.text!=='string'||cmd.text.length>2000)return false;
   push(cmd.id,cmd.text,false,cmd.kind);return true;
 case 'open':openChat(cmd.id);return true;
 case 'fault':fault=cmd.value;return true;
 case 'draft':setDraft(cmd.text);return true;
 case 'whitelist':
   if(Array.isArray(cmd.contacts)){whitelistNames=cmd.contacts;if(!$('#drawer').hidden)renderDrawer();}
   return true;
 case 'mirror_sync':
   syncMirror(cmd.state);return true;
 case 'audit':
   if(!running)return null;
   return {active:state.active,draft:draft.value,
     items:state.items.map(item=>({unread:item.unread,own:item.messages.filter(m=>m.self&&!m.recalled).map(m=>m.text)}))};
 default:return operate(cmd);
 }
}
function attach(){
 const socket=connectPair('client');
 socket.onmessage=e=>{
   const msg=JSON.parse(e.data);
   if('pair' in msg){if(!msg.pair)restore();return;}
   try{socket.send(JSON.stringify({id:msg.id,data:command(msg.cmd)}));}
   catch(error){socket.send(JSON.stringify({id:msg.id,error:'页面操作失败'}));}
 };
 socket.onclose=e=>{
   restore();
   if(e.code===4001)toast('另一模拟窗口正在使用此房间');
   else setTimeout(attach,1500);
 };
}
if(new URLSearchParams(location.search).has('native'))area.classList.add('native');
attach();
