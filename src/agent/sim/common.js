"use strict";
const $=s=>document.querySelector(s);
const icons={
 shield:'M12 2Q7 5 3 5v6q1 7 9 11 8-4 9-11V5q-4 0-9-3M8 12l3 3 5-6',
 chat:'M21.5 11.3C21.5 6.3 17 3 12 3S2.5 6.3 2.5 11.3c0 3 1.6 5.2 4 6.8L5.5 21l4.2-1.8 2.3.2c5 0 9.5-3.4 9.5-8.1Z',
 contacts:'M4 4h16v16H4zM2 8h3m-3 4h3m-3 4h3M14.8 10a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0M8 17q0-3 4.3-3t4.2 3',
 box:'M3 4h18v4H3zM5 8v12h14V8M10 12h4',
 circle:'M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0M8 4l7 6m.5-6.5-1 10M21 10l-9 5m6 4-9-5M9 21l1-10m-7 4 9-6',
 folder:'M3 6a1.5 1.5 0 0 1 1.5-1.5H10l2 2h7.5A1.5 1.5 0 0 1 21 8v10a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 18ZM4 9h16',
 phone:'M7 4q0-2 2-2h6q2 0 2 2v16q0 2-2 2H9q-2 0-2-2ZM11 19h2',
 menu:'M4 6h16M4 12h16M4 18h16',
 moon:'M21 14A9 9 0 0 1 10 3a9 9 0 1 0 11 11Z',
 sun:'M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5',
 refresh:'M3 4v6h6M4 10a8.5 8.5 0 1 1 1 7',
 play:'M6 4q0-2 2-1l13 8q1 1 0 2L8 21q-2 1-2-1Z',
 search:'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0m-2 5 6 6',
 plus:'M12 4v16M4 12h16',
 dots:'M5 12h.1m6.9 0h.1m6.9 0h.1',
 smile:'M21.6 12A9.6 9.6 0 1 1 2.4 12a9.6 9.6 0 1 1 19.2 0M8.5 9v1m7-1v1M8 14q4 5 8 0',
 cut:'M9 7a3 3 0 1 1-6 0 3 3 0 0 1 6 0m0 10a3 3 0 1 1-6 0 3 3 0 0 1 6 0M8 9l13 10M8 15 21 5',
 history:'M21 11.5a9 8.5 0 1 0-14.5 6.8L6 21l4.4-1.3a9 8.5 0 0 0 10.6-8.2ZM8 10h8m-8 4h5',
 call:'M4.5 3.5q2-1 3 .5l2 4q.4 1.3-2 3 2 4 5.5 5.5 2-2.7 3-2l4 2q1.5 1.2 0 3.5-2 3-8-1Q4 14 3 7.5q-.6-2.7 1.5-4Z',
 camera:'M2 7q0-1.5 2-1.5h10q1.5 0 1.5 1.5v10q0 1.5-1.5 1.5H4q-2 0-2-1.5ZM16 10l6-3.5v11L16 14',
 down:'m6 9 6 6 6-6',close:'M5 5l14 14M5 19 19 5',
 mute:'M5 16l1-2V9a6 6 0 0 1 9-5m3 5v5l2 3H8m2 3h4M3 3l18 18',
 download:'M12 2v13m-5-5 5 5 5-5M4 15v5h16v-5',
 send:'M21 3 3 10l8 3 3 8 7-18ZM21 3 11 13'
};
function icon(key) {
 return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="'+(key==='dots'?3:1.65)+'" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="'+icons[key]+'"/></svg>';
}
document.querySelectorAll('[data-icon]').forEach(i=>i.innerHTML=icon(i.dataset.icon));
function add(parent,tag,cl='',text=''){
 const el=document.createElement(tag);el.className=cl;el.textContent=text;parent.append(el);return el;
}
const seeds=[
 ['林晓',1,'10:24',['你好呀～ 我想了解一下陶艺体验课','>你好！你想工作日来，还是周末来？','周末有空，下午有课吗？','>有的，周六和周日下午 2 点都有课。','太好了，我和朋友一起过来 😊']],
 ['陈屿',2,'10:18',['在吗？','>在的，怎么啦？','周六我也有空']],
 ['陌生访客',9,'10:06',['你好，请问可以咨询一下吗？']],
 ['青禾工作室 (6)',4,'09:56',['本周的排课表已经发到群里啦']],
 ['小橘',3,'09:48',['[动画表情]']],
 ['海边散步',5,'昨天',['那就下周见！']],
 ['设计小组 (12)',6,'昨天',['新版本已经更新了']],
 ['周一咖啡',7,'星期二',['明天见 ☕']],
 ['文件传输助手',8,'星期一',['>[文件] 课程安排.pdf']]
];
const room=new URLSearchParams(location.search).get('room')||'main';
function connectPair(role){
 return new WebSocket('ws://'+location.host+'/pair/'+role+'/'+encodeURIComponent(room));
}
