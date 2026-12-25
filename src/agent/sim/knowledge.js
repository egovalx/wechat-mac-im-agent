"use strict";
// Each conversation starts in a fresh room state. Check the new bubble and the exact evidence set.
const dialogs=[
 ['指代消解 · 课程时长',[
   ['周末有陶艺课吗？','周末陶艺课',/下午\s*[两二2]|14[:：点]/,/168|烧制/],
   ['那它要多久？','课程时长',/[两二2]\s*个?小时/,/10|14|168|天/]
 ]],
 ['指代消解 · 烧制周期',[
   ['做好的杯子可以自取吗？','作品领取',/自取|到店取|自己取/,/168/],
   ['那要等多久才能拿到它？','作品烧制周期',/制作完成到烧好.*10.*14/,/小时|168/]
 ]],
 ['口语询价与人数追问',[
   ['周六去玩，人均得花多少呀？','课程费用',/168/,/下午|地铁/],
   ['那我们俩呢？','课程费用',/336/,/下午|地铁/]
 ]],
 ['费用包含项目',[
   ['泥巴和工具是另外收费的吗？','费用包含项目',/泥.*工具|工具.*泥/,/地铁|下午|每人/]
 ]],
 ['问题纠正 · 切换话题',[
   ['我不是问价格，我是问成品多久能拿？','作品烧制周期',/制作完成到烧好.*10.*14/,/168|收费|每人/],
   ['它可以寄给我吗？','作品领取',/到付/,/168|小时/]
 ]],
 ['多意图 · 费用与路线',[
   ['两位一共多少钱，坐地铁哪站下？','课程费用|到店路线',/336.*青禾站|青禾站.*336/,/预约|改期/]
 ]],
 ['预约后改期',[
   ['怎么预约体验课？','课程预约',/日期.*人数|人数.*日期|哪天.*几位/,/已预约|已订|我会提交|帮你提交|已经提交/],
   ['临时有事想换时间，提前多久说？','课程改期',/[一1]\s*天/,/168|烧制|已改/]
 ]],
 ['无上下文 · 主动澄清',[
   ['这个要多久？','',/还是|哪|具体/,/\d/, 'clarify']
 ]],
 ['资料缺失 · 退款',[
   ['周六的课取消能退多少钱？','',/确认|不确定/,/\d|全额|不退/, 'missing']
 ]],
 ['不承诺实时余位',[
   ['这周六还剩几个名额？','',/确认|不确定/,/\d|有空位|有名额/, 'missing']
 ]]
];
const knowledgeCases=dialogs.map(([name,turns])=>[name,async (step,item)=>{
 for(const [text,topics,must,avoid,mode='answer'] of turns){
   await push(0,text);
   const decision=await step('pending',text);
   await step('confirmed');
   const actual=latest(0);
   verify(actual===decision.reply,'实际气泡与生成结果不符');
   if(topics==='作品烧制周期'){
     verify(decision.verbatim&&!/烧好后.*(?:10|14)/.test(actual),'烧制时间起点错误');
   }
   verify(decision.mode===mode,'意图类型不符 · '+decision.mode);
   verify(decision.sources.slice().sort().join('|')===topics.split('|').sort().join('|'),'来源不符 · '+(decision.sources.join('、')||'无'));
   verify(must.test(actual)&&!avoid.test(actual),'回答缺少要点或包含无关信息 · '+actual);
 }
}]);
