"""Exercise a fresh local web demo, verify the results and record its real browser window."""

import argparse
import os
import subprocess
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def record(port: int):
    output = ROOT / "deliverables"
    output.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as temp, sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, executable_path=os.getenv("PLAYWRIGHT_CHROME"))
        size = {"width": 1440, "height": 900}
        page = browser.new_page(viewport=size, record_video_dir=temp, record_video_size=size)
        page.set_default_timeout(60000)
        errors = []
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.goto(f"http://127.0.0.1:{port}", wait_until="networkidle")
        expect(page.locator("#name")).to_have_text("林晓")
        page.evaluate("""() => {
          const step=document.createElement('div');
          step.id='record-step';
          Object.assign(step.style,{marginLeft:'auto',padding:'7px 16px',background:'#e5f5ef',color:'#087965',
                      borderRadius:'20px',fontSize:'15px',fontWeight:'600'});
          document.querySelector('#guide').before(step);
        }""")

        def label(text):
            page.locator("#record-step").evaluate("(el,value)=>el.textContent=value", text)
            page.wait_for_timeout(650)

        def click(name):
            target = page.get_by_role("button", name=name, exact=True)
            target.hover()
            page.wait_for_timeout(420)
            target.click()

        def incoming(text):
            box = page.get_by_role("textbox", name="模拟来信")
            box.click()
            for character in text:
                page.keyboard.insert_text(character)
                page.wait_for_timeout(95)
            with page.expect_response(lambda res: res.url.endswith("/message")) as response:
                click("模拟发送")
            assert response.value.ok, response.value.status
            expect(box).to_be_enabled()
            expect(page.locator("#error")).to_be_empty()
            page.wait_for_timeout(2400)
            return response.value.json()

        label("01    启动调试台  ·  使用虚构联系人测试")
        click("使用指南")
        page.wait_for_timeout(4500)
        click("关闭")
        label("02    记录称呼  ·  观察右侧会话记忆")
        result = incoming("以后叫我小满")
        assert result["facts"] == {"称呼": "小满"}
        label("03    查询课程  ·  打开回复引用的知识库原文")
        assert "周末陶艺课" in incoming("周末有陶艺课吗？")["sources"]
        click("周末陶艺课")
        page.wait_for_timeout(2700)
        click("关闭")
        label("04    连续追问  ·  结合前文和价格资料作答")
        result = incoming("那多少钱呢？")
        assert "168" in result["reply"] and result["turns"] >= 2
        page.screenshot(path=output / "agent-preview.png")
        label("05    拦截垃圾消息  ·  不调用回复模型")
        assert incoming("刷单返利，兼职日结")["intent"] == "垃圾消息"
        label("06    切换联系人  ·  检查记忆隔离")
        click("陈屿")
        result = incoming("你记得我叫什么吗？")
        assert not result["facts"] and "小满" not in result["reply"]
        label("07    白名单外来信  ·  不生成回复")
        click("陌生访客")
        assert incoming("你好，我想预约周末的课")["intent"] == "不在白名单"
        label("08    回到原会话  ·  验证称呼仍然保留")
        click("林晓")
        assert "小满" in incoming("还记得我叫什么吗？")["reply"]
        label("测试完成  ·  全程未连接真实微信")
        page.wait_for_timeout(2200)
        assert not errors, errors
        video = page.video
        page.close()
        browser.close()
        subprocess.run(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(video.path()),
                "-an",
                "-c:v",
                "libx264",
                "-crf",
                "17",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(output / "agent-demo.mp4"),
            ],
            check=True,
        )
        print("Browser assertions passed. Saved deliverables/agent-demo.mp4")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8766)
    record(parser.parse_args().port)
