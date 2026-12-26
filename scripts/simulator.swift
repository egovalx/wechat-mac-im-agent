// Two native macOS windows, both restricted to the private loopback server.
import AppKit
import WebKit
import UniformTypeIdentifiers

final class Windows: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKDownloadDelegate, WKUIDelegate {
    private let origin = "http://127.0.0.1:\(CommandLine.arguments[1])"
    private var chat: NSWindow!
    private var desk: NSWindow!
    private let check = CommandLine.arguments.contains("--verify")
    private var attempts = 0

    private func make(_ frame: NSRect, _ client: Bool) -> NSWindow {
        var style: NSWindow.StyleMask = [.titled,.closable,.miniaturizable,.resizable]
        if client { style.insert(.fullSizeContentView) }
        let window = NSWindow(contentRect: frame,styleMask: style,backing:.buffered,defer:false)
        window.isReleasedWhenClosed = false
        window.title = client ? "微信 · 本地模拟" : "知回 · 抓取控制台"
        window.minSize = client ? NSSize(width:800,height:600) : NSSize(width:380,height:670)
        if client {
            window.titlebarAppearsTransparent = true
            window.titleVisibility = .hidden
            window.titlebarSeparatorStyle = .none
        }
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        let web = WKWebView(frame:.zero,configuration:config)
        web.navigationDelegate = self
        web.uiDelegate = self
        window.contentView = web
        let path = client ? "/?native=1" : "/control"
        web.load(URLRequest(url: URL(string:origin+path)!))
        window.makeKeyAndOrderFront(nil)
        return window
    }

    private func menu() {
        let root=NSMenu()
        func group(_ label:String)->NSMenu {
            let item=NSMenuItem()
            root.addItem(item)
            let m=NSMenu(title:label)
            item.submenu=m
            return m
        }
        let main=group("知回模拟器")
        main.addItem(withTitle:"退出模拟器",action:#selector(NSApplication.terminate(_:)),keyEquivalent:"q")
        let edit=group("编辑")
        for (label,selector,key) in [("撤销","undo:","z"),("剪切","cut:","x"),("复制","copy:","c"),
                                     ("粘贴","paste:","v"),("全选","selectAll:","a")] {
            edit.addItem(withTitle:label,action:Selector(selector),keyEquivalent:key)
        }
        let windows=group("窗口")
        windows.addItem(withTitle:"恢复全部窗口",action:#selector(showAll),keyEquivalent:"0").target=self
        windows.addItem(withTitle:"显示模拟微信",action:#selector(showChat),keyEquivalent:"1").target=self
        windows.addItem(withTitle:"显示抓取控制台",action:#selector(showDesk),keyEquivalent:"2").target=self
        windows.addItem(withTitle:"隐藏抓取控制台",action:#selector(hideDesk),keyEquivalent:"3").target=self
        windows.addItem(.separator())
        NSApp.windowsMenu=windows
        NSApp.mainMenu=root
    }
    private func restore(_ w:NSWindow){
        if w.isMiniaturized { w.deminiaturize(nil) }
        w.makeKeyAndOrderFront(nil)
    }
    @objc func showAll(){
        restore(desk)
        restore(chat)
        NSApp.activate(ignoringOtherApps:true)
    }
    @objc func showChat(){restore(chat);NSApp.activate(ignoringOtherApps:true)}
    @objc func showDesk(){restore(desk);NSApp.activate(ignoringOtherApps:true)}
    @objc func hideDesk(){desk.orderOut(nil);restore(chat)}

    func applicationShouldHandleReopen(_ sender:NSApplication, hasVisibleWindows flag:Bool)->Bool {
        if !flag || chat.isMiniaturized || desk.isMiniaturized {
            restore(desk)
            restore(chat)
        } else {
            chat.makeKeyAndOrderFront(nil)
        }
        NSApp.activate(ignoringOtherApps:true)
        return true
    }

    func applicationDidFinishLaunching(_ note:Notification) {
        menu()
        let screen = NSScreen.main!.visibleFrame
        let h=min(800,screen.height-68),w=min(1060,max(800,screen.width-482))
        let offset=max(8,(screen.width-w-438)/2)
        desk=make(NSRect(x:screen.maxX-offset-418,y:screen.midY-h/2,width:418,height:h-24),false)
        chat=make(NSRect(x:screen.minX+offset,y:screen.midY-h/2,width:w,height:h),true)
        NSApp.activate(ignoringOtherApps:true)
        if check { DispatchQueue.main.asyncAfter(deadline:.now()+1){self.verify()} }
    }
    private func verify(){
        attempts+=1
        let web=desk.contentView as! WKWebView
        let verify = """
            (() => {
              const run=document.querySelector('#run');
              if(!run) return 'loading';
              if(!window.started && !run.disabled){window.started=true;run.click();}
              const progress=document.querySelector('#progress').textContent;
              if(!window.testingKnowledge && progress==='12 / 12 通过'){
                window.testingKnowledge=true;
                document.querySelector('#kbTab').click();
                run.click();
                return 'running'
              }
              return window.testingKnowledge ? '收发 12 / 12 通过 · 知识库 '+progress : progress
            })()
            """
        web.evaluateJavaScript(verify){ value,error in
            let message=value as? String ?? "loading"
            if message.hasSuffix("通过") || self.attempts>160 {
                print("WKWebView \(message)")
                if message != "收发 12 / 12 通过 · 知识库 18 / 18 通过" { exit(1) }
                NSApp.terminate(nil)
            } else { DispatchQueue.main.asyncAfter(deadline:.now()+1){self.verify()} }
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender:NSApplication)->Bool { true }
    func webView(_ webView:WKWebView, runOpenPanelWith parameters:WKOpenPanelParameters,
                 initiatedByFrame frame:WKFrameInfo, completionHandler:@escaping ([URL]?)->Void) {
        let panel=NSOpenPanel()
        panel.canChooseFiles=true
        panel.canChooseDirectories=false
        panel.allowsMultipleSelection=parameters.allowsMultipleSelection
        let types=["docx","pdf","txt","md","markdown","json"].compactMap { UTType(filenameExtension:$0) }
        if !types.isEmpty { panel.allowedContentTypes=types }
        panel.message="选择 Word、PDF、TXT、Markdown 或 JSON 文件（最大 5 MB）"
        if let window=webView.window {
            panel.beginSheetModal(for:window) { response in
                completionHandler(response == .OK ? panel.urls : nil)
            }
        } else {
            panel.begin { response in completionHandler(response == .OK ? panel.urls : nil) }
        }
    }
    func webView(_ webView:WKWebView, decidePolicyFor action:WKNavigationAction,
                 decisionHandler:@escaping (WKNavigationActionPolicy)->Void) {
        let url=action.request.url?.absoluteString ?? ""
        if action.shouldPerformDownload && url.hasPrefix("blob:"+origin+"/") {decisionHandler(.download);return}
        decisionHandler(url.hasPrefix(origin+"/") ? .allow : .cancel)
    }
    func webView(_ view:WKWebView,navigationAction:WKNavigationAction,didBecome download:WKDownload){
        download.delegate=self
    }
    func download(_ download:WKDownload,decideDestinationUsing response:URLResponse,
                  suggestedFilename:String,completionHandler:@escaping (URL?)->Void){
        let panel=NSSavePanel()
        panel.nameFieldStringValue=suggestedFilename.isEmpty ? "wechat-simulator.json" : suggestedFilename
        panel.begin { result in completionHandler(result == .OK ? panel.url : nil) }
    }
}
let app=NSApplication.shared
let delegate=Windows()
app.setActivationPolicy(.regular)
app.delegate=delegate
app.run()
