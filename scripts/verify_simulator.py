"""Verify only the loopback simulator. Uses a new, isolated Chromium context with no desktop access."""

import argparse
import json
import os
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def pixels(page, control, folder):
    """Read title, badges and bubbles from pixels. Drive the window and its focused editor with Playwright."""
    import numpy as np
    from PIL import Image
    from scipy import ndimage
    from wechat_reader.ocr.vision_ocr import VisionOCREngine

    from src.action.chat_title import _title_area, recognize_title
    from src.agent.simulator import TabSession

    window = page.locator("#wechat")
    bounds = window.bounding_box()
    assert bounds
    x, y, w, h = [round(bounds[key]) for key in ("x", "y", "width", "height")]
    image_path = folder / "window.png"
    trace = []

    def grab():
        window.screenshot(path=image_path, animations="disabled")
        with Image.open(image_path) as file:
            image = file.convert("RGB")
        scale = round(image.width / w)
        header = image.crop((0, 0, image.width, 52 * scale))
        title = recognize_title(header, folder / "title.png")
        assert title, "无法在合成截图中识别会话标题"
        return image, scale, title, int(image.width * 0.80) - _title_area(header).width

    def read():
        image, scale, title, boundary = grab()
        elements = VisionOCREngine().recognize(str(image_path))
        array = np.asarray(image)
        rows = []
        for el in elements:
            if el.bbox.x >= boundary or el.text not in ("林晓", "陈屿"):
                continue
            # An avatar's badge appears just to the left of the row title.
            left, top = el.bbox.x, el.bbox.y
            region = array[max(0, top - 22 * scale) : top + 10 * scale, max(0, left - 30 * scale) : left]
            red = (region[:, :, 0] > 228) & (region[:, :, 1] < 107) & (region[:, :, 2] < 107)
            rows.append(
                dict(
                    name=el.text,
                    rect=[left, top, el.bbox.width, el.bbox.height],
                    unread=int(red.sum() > 45 * scale * scale),
                )
            )
        # Locate light-gray incoming and green outgoing connected components in the synthetic light chat pane.
        r, g, b = array.transpose(2, 0, 1)
        masks = [
            (False, (r >= 234) & (r <= 248) & (g >= 234) & (g <= 248) & (b >= 234) & (b <= 248)),
            (True, (g > 210) & (r < 195) & (b < 175)),
        ]
        bubbles = []
        top_cut = 54 * scale
        bottom_cut = max(top_cut, image.height - 158 * scale)
        for mine, mask in masks:
            mask[:, :boundary] = False
            mask[:top_cut, :] = False
            mask[bottom_cut:, :] = False
            labels, _ = ndimage.label(mask)
            for ys, xs in ndimage.find_objects(labels):
                if xs.stop - xs.start < 45 * scale or ys.stop - ys.start < 25 * scale:
                    continue
                lines = [
                    el.text
                    for el in elements
                    if xs.start <= el.center.x < xs.stop and ys.start <= el.center.y < ys.stop
                ]
                if lines:
                    bubbles.append((ys.start, dict(text="".join(lines), kind="text", self=mine)))
        messages = [item for _, item in sorted(bubbles, key=lambda pair: pair[0])]
        trace.append(dict(title=title, rows=[(r["name"], r["unread"]) for r in rows], messages=messages))
        assert messages, trace[-1]
        return dict(name=title, scale=scale, bounds=[x, y, w, h], group=False, rows=rows, messages=messages)

    def driver(op, **args):
        if op in ("read", "recheck"):
            return read()
        if op == "title":
            return grab()[2]
        if op == "bounds":
            return [x, y, w, h]
        if op == "click":
            assert x <= args["x"] < x + w and y <= args["y"] < y + h
            page.mouse.click(args["x"], args["y"])
            return True
        if op == "copy":
            # Copy from the focused browser textbox into the in-memory clipboard only.
            return page.evaluate("document.activeElement.tagName==='TEXTAREA' ? document.activeElement.value : null")
        if op == "paste":
            page.keyboard.insert_text(args["text"])
            return True
        if op == "return":
            page.keyboard.press("Enter")
            return True
        raise AssertionError(op)

    control.locator("#auto").uncheck()
    session = TabSession(driver)
    try:
        assert session.tick()["status"] == "idle"
        control.locator("#from").select_option("1")
        control.locator("#incoming").fill("以后叫我小满")
        control.locator("#inject").click()
        states = []
        for expected in ("switch", "pending", "confirmed"):
            result = session.tick()
            states.append(result["status"])
            assert result["status"] == expected, (expected, result, trace)
        assert trace[-1]["title"] == "陈屿" and trace[-1]["messages"][-1]["self"]
        assert "小满" in trace[-1]["messages"][-1]["text"]
        return dict(reader="Apple Vision / synthetic window pixels", states=states, frames=trace)
    finally:
        session.close()


def check(args):
    target = f"http://127.0.0.1:{args.port}/"
    output = ROOT / "deliverables"
    output.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, executable_path=os.getenv("PLAYWRIGHT_CHROME"))
        size = {"width": args.width, "height": args.height}
        context = browser.new_context(
            viewport=size,
            device_scale_factor=args.scale,
            record_video_dir=tmp if args.video else None,
            record_video_size=size if args.video else None,
        )
        context.route(
            "**/*", lambda route: route.continue_() if route.request.url.startswith(target) else route.abort()
        )
        start = time.monotonic()
        page = context.new_page()
        control_context = browser.new_context(viewport={"width": 438, "height": 828})
        control_context.route(
            "**/*", lambda route: route.continue_() if route.request.url.startswith(target) else route.abort()
        )
        control = control_context.new_page()
        room = uuid.uuid4().hex

        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            control.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(target + "?room=" + room, wait_until="networkidle")
            control.goto(target + "control?room=" + room, wait_until="networkidle")
            expect(page.locator("#run, #events, aside, .bar")).to_have_count(0)
            expect(control.locator("#wechat")).to_have_count(0)

            expect(control.locator("#link")).to_contain_text("模拟器已连接")
            if control.locator("#warning").is_visible() != args.cloud:
                raise ValueError("测试模式与服务器不一致。云端测试需要显式指定 --cloud")
            if args.knowledge:
                name = "kb-cloud" if args.cloud else "kb"
                control.locator("#kbTab").click()
                control.locator("#run").click()
                control.wait_for_function(
                    "() => document.querySelector('#progress').textContent.endsWith('通过')", timeout=540000
                )
                with control.expect_download() as download:
                    control.locator("#report").click()
                path = output / (name + "-report.json")
                download.value.save_as(path)
                report = json.loads(path.read_text("utf-8"))
                cases = report["cases"]
                control.screenshot(path=output / (name + "-results.png"))
                control.locator(".case").nth(min(len(cases) - 1, 2)).click()
                control.locator(".transcript:visible").first.scroll_into_view_if_needed()
                control.screenshot(path=output / (name + "-example.png"))
                print(report["model"], [(it["name"], it.get("error", "通过")) for it in cases], flush=True)
                assert len(cases) == 18 and all(it["pass"] for it in cases)
                assert sum(1 for case in cases for s in case["steps"] if "question" in s) == 30
            elif args.ocr:
                result = pixels(page, control, Path(tmp))
                (output / "sim-ocr.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), "utf-8")
                print("Apple Vision", result["states"])
                page.screenshot(path=output / "sim-ocr.png")
            else:
                if args.dark:
                    control.locator("#theme").click()
                    page.wait_for_function("() => document.querySelector('#wechat').classList.contains('dark')")
                page.screenshot(path=output / (args.name + "-window.png"))
                page.wait_for_timeout(900)
                control.locator("#inject").click()
                expect(control.locator("#events")).to_contain_text("已确认", timeout=8000)
                expect(page.locator("#messages .mine").last).to_contain_text("168")
                page.wait_for_timeout(1300)
                if args.video:
                    for text, keyword in [("烧好之后可以寄送吗？", "快递到付"), ("谢谢你！", "不客气")]:
                        control.locator("#incoming").fill(text)
                        control.locator("#inject").click()
                        expect(page.locator("#messages .mine").last).to_contain_text(keyword, timeout=6000)
                        page.wait_for_timeout(2850)
                    control.locator("#from").select_option("3")
                    control.locator("#incoming").fill("下午的材料已经备好了")
                    control.locator("#inject").click()
                    page.wait_for_timeout(1600)
                control.locator("#from").select_option("1")
                control.locator("#incoming").fill("坐地铁怎么去？")
                control.locator("#inject").click()
                expect(page.locator("#title")).to_have_text("陈屿", timeout=6000)
                expect(page.locator("#messages .mine").last).to_contain_text("青禾站", timeout=7000)
                page.wait_for_timeout(2200)
                if args.video:
                    control.locator("#incoming").fill("好，到时候见，谢谢！")
                    control.locator("#inject").click()
                    expect(page.locator("#messages .mine").last).to_contain_text("不客气")
                    page.wait_for_timeout(3000)
                    duration = time.monotonic() - start - 0.7
                    page.wait_for_timeout(2000)
                page.locator("#draft").fill("暂时不发的草稿")
                control.locator("#run").click()
                control.wait_for_function(
                    "() => document.querySelector('#progress').textContent.endsWith('通过')", timeout=60000
                )
                expect(page.locator("#draft")).to_have_value("暂时不发的草稿")
                control.screenshot(path=output / (args.name + "-results.png"))
                with control.expect_download() as download:
                    control.locator("#report").click()
                path = output / (args.name + "-report.json")
                download.value.save_as(path)
                cases = json.loads(path.read_text("utf-8"))["cases"]
                print([(it["name"], it.get("error", "通过")) for it in cases], flush=True)
                assert len(cases) == 12 and all(it["pass"] for it in cases)
                page.wait_for_timeout(2200)
            assert not errors, errors
        finally:
            video = page.video
            control_context.close()
            context.close()
            browser.close()
        if video and not args.ocr:
            subprocess.run(
                [
                    "ffmpeg",
                    "-loglevel",
                    "error",
                    "-y",
                    "-i",
                    str(video.path()),
                    "-t",
                    str(duration),
                    "-an",
                    "-c:v",
                    "libx264",
                    "-crf",
                    "17",
                    "-pix_fmt",
                    "yuv420p",
                    "-movflags",
                    "+faststart",
                    str(output / (args.name + ".mp4")),
                ],
                check=True,
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8767)
    parser.add_argument("--width", type=int, default=1024)
    parser.add_argument("--height", type=int, default=768)
    parser.add_argument("--scale", type=int, default=1, choices=[1, 2])
    parser.add_argument("--video", action="store_true")
    parser.add_argument("--knowledge", action="store_true", help="Run the 15-turn knowledge suite")
    parser.add_argument(
        "--cloud", action="store_true", help="Explicitly allow the configured cloud model for this test"
    )
    parser.add_argument("--ocr", action="store_true", help="Run local Apple Vision pixel test against the light window")
    parser.add_argument("--dark", action="store_true")
    parser.add_argument("--name", choices=["sim", "sim-dark", "sim-compact"], default="sim")
    args = parser.parse_args()
    if sum([args.video, args.ocr, args.knowledge]) > 1:
        parser.error("请单独运行知识库、录像或 OCR 测试")
    check(args)
