import AppKit
import ServiceManagement
import SwiftUI
import WebKit

// MARK: 完整视图：普通窗口内嵌现有网页，不跳浏览器

@MainActor final class FullView: NSObject, NSWindowDelegate {
    private var window: NSWindow?
    private var web: WKWebView?

    /// path 为空是完整视图首页；"time" 是时间去哪了。同一个窗口，换地址。
    func show(_ path: String = "") {
        if window == nil {
            let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1120, height: 800),
                             styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
            w.title = "心里有数"
            w.isReleasedWhenClosed = false
            w.setFrameAutosaveName("FullView")
            if w.frame.origin == .zero { w.center() }
            let web = WKWebView(frame: w.contentLayoutRect)
            web.autoresizingMask = [.width, .height]
            w.contentView = web
            w.delegate = self
            self.window = w; self.web = web
        }
        web?.load(URLRequest(url: path.isEmpty ? Env.baseURL : Env.baseURL.appendingPathComponent(path)))
        NSApp.activate(ignoringOtherApps: true)
        window?.makeKeyAndOrderFront(nil)
    }
}

// MARK: 设置

@MainActor final class SettingsModel: ObservableObject {
    @Published var login = SMAppService.mainApp.status == .enabled
    @Published var loginNote = ""
    @AppStorage("notifyMorning") var morning = true
    @AppStorage("notifyDue") var due = true
    @AppStorage("notifyDispatch") var dispatch = true
    @AppStorage("notifyStudy") var study = true
    @AppStorage("projectDir") var projectDir = ""
    @AppStorage("port") var port = 0
    var onServiceChange: () -> Void = {}
    var authText: () -> String = { "" }
    var sources: () -> [String]? = { nil }
    var newGroups: () -> [String] = { [] }
    var hasExams: () -> Bool = { false }
    var connect: () -> Void = {}

    init() { refreshLogin() }
    func refreshLogin() {
        let s = SMAppService.mainApp.status
        login = s == .enabled
        loginNote = s == .requiresApproval ? "等系统允许：系统设置 › 通用 › 登录项" : s == .enabled ? "登录后会自动出现在菜单栏" : "没有设为登录时启动"
    }
    /// 只有用户在这里拨开关才会注册登录项；代码里默认关闭，从不自动注册。
    func setLogin(_ on: Bool) {
        do { if on { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() } }
        catch { loginNote = "没设成：\(error.localizedDescription)" ; login = SMAppService.mainApp.status == .enabled; return }
        refreshLogin()
    }
}

struct SettingsView: View {
    @ObservedObject var m: SettingsModel
    @State private var portText = ""
    var body: some View {
        Form {
            Section {
                Toggle("登录时启动", isOn: Binding(get: { m.login }, set: { m.setLogin($0) }))
                Text(m.loginNote).font(.caption).foregroundStyle(.secondary)
            }
            Section("来源") {
                LabeledContent("已接上") {
                    Text(m.sources().map { $0.isEmpty ? "还没有" : $0.joined(separator: "、") } ?? "服务还没连上")
                }
                if !m.newGroups().isEmpty {
                    Text("有 \(m.newGroups().count) 个群还没定怎么看：\(m.newGroups().prefix(3).joined(separator: "、"))\(m.newGroups().count > 3 ? "等" : "")。先按只看截止和点名处理。")
                        .font(.callout)
                }
                Button("接入或调整来源…") { m.connect() }
                Text("会打开终端，由 Claude Code 带你接微信、改每个群怎么看、换扫描时间").font(.caption).foregroundStyle(.secondary)
            }
            Section("通知") {
                Toggle("晨报：今天的新简报出来时一条", isOn: $m.morning)
                Toggle("快到点：要你动手的事前 30 分钟", isOn: $m.due)
                Toggle("交给 AI 的事做好或没做成", isOn: $m.dispatch)
                if m.hasExams() { Toggle("考试前：晚上 9 点半问一句复习做到哪了", isOn: $m.study) }
                Text("系统通知：\(m.authText())").font(.caption).foregroundStyle(.secondary)
            }
            Section("服务") {
                HStack {
                    TextField("项目目录", text: Binding(get: { m.projectDir.isEmpty ? Env.defaultProject : m.projectDir },
                                                    set: { m.projectDir = $0 == Env.defaultProject ? "" : $0; m.onServiceChange() }))
                    Button("选择…") { choose() }
                }
                TextField("端口", text: $portText)
                    .onSubmit { m.port = Int(portText) ?? 0; portText = String(Env.port); m.onServiceChange() }
                if let o = Env.baseOverride {
                    Text("现在连的是 XLYS_BASE_URL=\(o.absoluteString)，不托管服务").font(.caption).foregroundStyle(.secondary)
                }
            }
        }
        .formStyle(.grouped)
        .frame(width: 440)
        .fixedSize(horizontal: false, vertical: true)
        .onAppear { portText = String(Env.port); m.refreshLogin() }
    }
    private func choose() {
        let p = NSOpenPanel(); p.canChooseDirectories = true; p.canChooseFiles = false
        p.directoryURL = URL(fileURLWithPath: Env.projectDir)
        if p.runModal() == .OK, let u = p.url { m.projectDir = u.path == Env.defaultProject ? "" : u.path; m.onServiceChange() }
    }
}

@MainActor final class SettingsWindow {
    private var window: NSWindow?
    let model = SettingsModel()
    func show() {
        if window == nil {
            let host = NSHostingController(rootView: SettingsView(m: model))
            host.sizingOptions = [.preferredContentSize]
            let w = NSWindow(contentViewController: host)
            w.title = "心里有数 · 设置"
            w.styleMask = [.titled, .closable]
            w.isReleasedWhenClosed = false
            w.center()
            window = w
        }
        NSApp.activate(ignoringOtherApps: true)
        window?.makeKeyAndOrderFront(nil)
    }
}
