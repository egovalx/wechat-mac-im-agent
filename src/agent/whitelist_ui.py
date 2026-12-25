"""Loopback-only live whitelist manager UI for real WeChat watch (zero restart)."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .whitelist import WhitelistStore

PAGE_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>知回 · 白名单热管理</title>
<style>
*{box-sizing:border-box}
body{margin:0;background:#eff3f4;color:#1c2724;font:14px/1.55 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif}
header{background:#fff;border-bottom:1px solid #dce5e4;padding:14px 24px;display:flex;align-items:center;justify-content:space-between;gap:12px}
h1{margin:0;font-size:17px}
.pill{font-size:12px;padding:3px 10px;border-radius:99px;background:#edf6f1;color:#126245;font-weight:500}
main{max-width:760px;margin:22px auto;padding:0 16px;display:flex;flex-direction:column;gap:16px}
section{background:#fff;border:1px solid #dce6e3;border-radius:14px;padding:18px 20px}
h2{margin:0 0 10px;font-size:15px;display:flex;align-items:center;justify-content:space-between}
small{color:#67756f;font-size:12px;font-weight:400}
form{display:flex;gap:8px;margin-top:8px}
input{flex:1;height:38px;border:1px solid #d5e0db;border-radius:8px;padding:0 12px;font:inherit;outline:none}
input:focus{border-color:#07c160}
button{height:38px;padding:0 14px;border:0;border-radius:8px;cursor:pointer;font:inherit;white-space:nowrap}
.primary{background:#068657;color:#fff;font-weight:550}.primary:hover{background:#05704a}
.ghost{background:#f1f5f3;color:#354740;height:30px;padding:0 10px;font-size:12.5px}.ghost:hover{background:#e3ece8}
.danger{background:#fdeceb;color:#b23a30;height:28px;padding:0 9px;font-size:12px}.danger:hover{background:#fbd9d7}
.chips{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}
.chip{display:inline-flex;align-items:center;gap:8px;padding:6px 10px 6px 12px;border-radius:99px;background:#edf6f1;color:#126245;font-weight:500;font-size:13px}
.chip button{height:20px;width:20px;padding:0;border-radius:50%;background:rgba(18,98,69,.12);color:#126245;font-size:12px;line-height:1}
.chip button:hover{background:#fa5151;color:#fff}
.row{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:10px 0;border-bottom:1px solid #edf1ef}
.row:last-child{border-bottom:none}
.row strong{font-size:14px}.row p{margin:2px 0 0;font-size:12px;color:#67756f}
.empty{color:#83938d;font-size:13px;padding:8px 0}
#msg{margin-top:10px;font-size:12.5px;padding:8px 11px;border-radius:8px;background:#edf6f1;color:#126245;display:none}
#msg.err{background:#fdeceb;color:#b23a30}
</style>
</head>
<body>
<header>
  <h1>知回 · 真实微信白名单热管理</h1>
  <span class="pill">本机回环 · 零重启即时生效</span>
</header>
<main>
  <section>
    <h2>立即加入白名单 <small>填写微信私聊完整备注名，多个可用逗号分隔</small></h2>
    <form id="addForm">
      <input id="nameInput" placeholder="例如：王五、客户-张总" maxlength="200" autocomplete="off">
      <button type="submit" class="primary">+ 加入白名单</button>
    </form>
    <div id="msg"></div>
  </section>

  <section>
    <h2>白名单外新来信（待放行） <button id="clearCand" class="ghost" type="button">清空提示</button></h2>
    <div id="candidates"></div>
  </section>

  <section>
    <h2>当前生效白名单 <small id="count"></small></h2>
    <div id="contacts" class="chips"></div>
  </section>
</main>
<script>
"use strict";
const $=s=>document.querySelector(s);
const headers={"Content-Type":"application/json","X-Whitelist-UI":"1"};
async function api(path,body){
  const res=await fetch(path,body!==undefined?{method:"POST",headers,body:JSON.stringify(body)}:{});
  const data=await res.json().catch(()=>({}));
  if(!res.ok)throw Error(data.detail||"操作失败");
  return data;
}
function note(text,err=false){
  const m=$("#msg");m.textContent=text;m.className=err?"err":"";m.style.display=text?"block":"none";
}
function render(state){
  $("#count").textContent="共 "+state.contacts.length+" 位私聊联系人";
  const box=$("#contacts");box.replaceChildren();
  if(!state.contacts.length){
    const d=document.createElement("div");d.className="empty";d.textContent="当前白名单为空，添加后 watch 会在下一轮轮询自动生效。";box.append(d);
  }else{
    state.contacts.forEach(name=>{
      const chip=document.createElement("span");chip.className="chip";
      chip.append(document.createTextNode(name));
      const del=document.createElement("button");del.type="button";del.title="移出白名单";del.textContent="×";
      del.onclick=async()=>{
        try{const s=await api("/api/whitelist/remove",{name});render(s);note("已将「"+name+"」移出白名单（即时生效）");}
        catch(e){note(e.message,true);}
      };
      chip.append(del);box.append(chip);
    });
  }
  const cbox=$("#candidates");cbox.replaceChildren();
  if(!state.candidates.length){
    const d=document.createElement("div");d.className="empty";d.textContent="暂无新的白名单外私聊来信。运行 watch 时，若有陌生人发来消息会自动出现在这里。";cbox.append(d);
  }else{
    state.candidates.forEach(item=>{
      const row=document.createElement("div");row.className="row";
      const left=document.createElement("div");
      const strong=document.createElement("strong");strong.textContent=item.name;
      const p=document.createElement("p");p.textContent=(item.seen?item.seen+" · ":"")+(item.preview||"白名单外私聊");
      left.append(strong,p);
      const btn=document.createElement("button");btn.type="button";btn.className="primary";btn.style.height="32px";btn.textContent="+ 立即加入白名单";
      btn.onclick=async()=>{
        try{const s=await api("/api/whitelist/add",{name:item.name});render(s);note("已放行「"+item.name+"」，watch 将在 1-3 秒内热生效！");}
        catch(e){note(e.message,true);}
      };
      row.append(left,btn);cbox.append(row);
    });
  }
}
$("#addForm").onsubmit=async e=>{
  e.preventDefault();
  const raw=$("#nameInput").value.trim();if(!raw)return;
  const names=raw.split(/[,，\n]/).map(s=>s.trim()).filter(Boolean);
  try{
    let latest;
    for(const name of names)latest=await api("/api/whitelist/add",{name});
    $("#nameInput").value="";
    render(latest);note("已加入："+names.join("、")+"（零重启即时生效）");
  }catch(err){note(err.message,true);}
};
$("#clearCand").onclick=async()=>{
  try{render(await api("/api/whitelist/clear-candidates",{}));}catch(e){note(e.message,true);}
};
async function refresh(){try{render(await api("/api/whitelist"));}catch{}}
refresh();
setInterval(refresh,2000);
</script>
</body>
</html>"""


class ContactInput(BaseModel):
    name: str = Field(min_length=1, max_length=64)


def whitelist_app(store: WhitelistStore) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.method not in ("GET", "HEAD", "OPTIONS") and (
            request.headers.get("x-whitelist-ui") != "1"
            or request.headers.get("origin") != "http://" + request.headers.get("host", "")
        ):
            return JSONResponse({"detail": "请从本机白名单管理页操作"}, status_code=403)
        res = await call_next(request)
        res.headers["Cache-Control"] = "no-store"
        res.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        )
        return res

    @app.get("/", response_class=HTMLResponse)
    def home():
        return PAGE_HTML

    @app.get("/api/whitelist")
    def get_state():
        return store.snapshot()

    @app.post("/api/whitelist/add")
    def add_contact(data: ContactInput):
        try:
            store.add(data.name)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        return store.snapshot()

    @app.post("/api/whitelist/remove")
    def remove_contact(data: ContactInput):
        store.remove(data.name)
        return store.snapshot()

    @app.post("/api/whitelist/clear-candidates")
    def clear_candidates():
        store.clear_candidates()
        return store.snapshot()

    return app
