import ServiceManagement
import AppKit
import Combine
import SwiftUI

@main
struct Main {
    static func main() {
        let args = CommandLine.arguments
        if args.contains("--selftest") { exit(SelfTest.run()) }
        // 登录时启动：和设置里那个开关走同一个系统接口（安装脚本用 --login on）
        if let i = args.firstIndex(of: "--login"), i + 1 < args.count {
            do { if args[i + 1] == "on" { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() } }
            catch { print("没设成：\(error.localizedDescription)"); exit(1) }
            print("登录项状态：\(SMAppService.mainApp.status.rawValue)（1=已启用 2=等系统允许 0/3=未启用）"); exit(0)
        }
        let app = NSApplication.shared
        let delegate = AppDelegate(args: args)
        app.delegate = delegate
        app.setActivationPolicy(.accessory)
        withExtendedLifetime(delegate) { app.run() }
    }
}

@MainActor final class AppDelegate: NSObject, NSApplicationDelegate, NSPopoverDelegate {
    let args: [String]
    let store = BriefStore()
    private let notifier = Notifier()
    private let full = FullView()
    private let settings = SettingsWindow()
    private var statusItem: NSStatusItem!
    private var popover: NSPopover!
    private var subs = Set<AnyCancellable>()
    private var debugDone = false

    init(args: [String]) { self.args = args }

    func value(_ flag: String, _ n: Int = 1) -> [String]? {
        guard let i = args.firstIndex(of: flag), args.count > i + n else { return nil }
        return Array(args[(i + 1)...(i + n)])
    }

    func applicationDidFinishLaunching(_ note: Notification) {
        if let path = value("--snapshot")?.first {
            Task { @MainActor in
                if let f = value("--fixture")?.first {
                    do { try store.loadFixture(URL(fileURLWithPath: f)) }
                    catch { Log.info("fixture 读不了：\(error)"); exit(2) }
                } else { await store.load() }
                if let id = value("--pick-date")?.first {   // 快照里展开“改期 › 选日期…”
                    store.expandedItems.insert(id); store.startPicking(id)
                    store.pickTimeOn = true
                }
                let code = Snapshot.render(store: store, to: path, expanded: args.contains("--expanded"))
                exit(code)
            }
            return
        }
        if Relocate.askIfNeeded() { return }

        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        statusItem.button?.target = self
        statusItem.button?.action = #selector(toggle)
        statusItem.button?.imagePosition = .imageLeading

        popover = NSPopover()
        popover.behavior = .transient
        popover.animates = true
        popover.delegate = self
        let host = NSHostingController(rootView: PopoverView(store: store, actions: PopoverActions(
            openFull: { [weak self] in self?.popover.performClose(nil); self?.full.show() },
            openTime: { [weak self] in self?.popover.performClose(nil); self?.full.show("time") },
            openSettings: { [weak self] in self?.popover.performClose(nil); self?.settings.show() },
            quit: { NSApp.terminate(nil) })))
        host.sizingOptions = [.preferredContentSize]
        popover.contentViewController = host

        settings.model.onServiceChange = { [weak self] in Task { await self?.store.load() } }
        settings.model.authText = { [weak self] in self?.notifier.authText ?? "" }
        settings.model.sources = { [weak self] in self?.store.brief?.sources }
        settings.model.newGroups = { [weak self] in self?.store.brief?.newGroups ?? [] }
        settings.model.hasExams = { [weak self] in self?.store.brief?.studyLine != nil }
        settings.model.connect = { [weak self] in self?.store.connect() }

        notifier.onOpen = { [weak self] in self?.showPopover() }
        notifier.start()

        store.onBrief = { [weak self] b in self?.notifier.observe(b); self?.runDebug() }
        store.$brief.combineLatest(store.$conn).receive(on: RunLoop.main)
            .sink { [weak self] _ in self?.updateStatus() }.store(in: &subs)
        updateStatus()
        store.startPolling()

        if let s = value("--quit-after")?.first.flatMap(Double.init) {
            DispatchQueue.main.asyncAfter(deadline: .now() + s) { NSApp.terminate(nil) }
        }
        if args.contains("--show") { DispatchQueue.main.asyncAfter(deadline: .now() + 1) { self.showPopover() } }
        Log.info("启动：基址 \(Env.baseURL.absoluteString)，数据目录 \(Env.dataDir.path)，托管 \(Env.baseOverride == nil ? "开" : "关")")
    }

    // MARK: 菜单栏

    private func updateStatus() {
        guard let button = statusItem?.button else { return }
        let n = store.needCount
        let name = store.brief == nil ? "circle.dashed" : n == 0 ? "checkmark.circle" : "circle.inset.filled"
        let img = NSImage(systemSymbolName: name, accessibilityDescription: "心里有数")?
            .withSymbolConfiguration(.init(pointSize: 13, weight: .medium))
        img?.isTemplate = true
        button.image = img
        button.attributedTitle = n > 0
            ? NSAttributedString(string: " \(n)", attributes: [.font: NSFont.monospacedDigitSystemFont(ofSize: 13, weight: .medium)])
            : NSAttributedString(string: "")
        button.appearsDisabled = store.dimmed
        button.toolTip = store.banner ?? store.brief?.headline ?? "心里有数"
    }

    @objc private func toggle() { popover.isShown ? popover.performClose(nil) : showPopover() }

    func showPopover() {
        guard let button = statusItem?.button, !popover.isShown else { return }
        NSApp.activate(ignoringOtherApps: true)
        popover.show(relativeTo: button.bounds, of: button, preferredEdge: .minY)
        popover.contentViewController?.view.window?.makeKey()
        Task { await store.load() }
    }

    func popoverDidClose(_ notification: Notification) {
        store.confirmStale = false; store.composer = nil; store.picking = nil
    }

    // MARK: 调试入口：与按钮走同一条代码路径（store.act / store.dispatch / store.ask / store.undo）

    private func runDebug() {
        guard !debugDone else { return }
        debugDone = true
        Task { @MainActor in
            if let a = value("--act", 2) {
                var extra: [String: String] = [:]
                if let w = value("--when")?.first { extra["when"] = w }      // --act <id> reschedule --when weekend
                if let d = value("--date")?.first { extra["when"] = "date"; extra["date"] = d }
                await store.act(a[0] == "-" ? nil : a[0], a[1], extra: extra)
                Log.info("调试 act \(a[0]) \(a[1]) → \(store.toast?.text ?? "")；还要你：\(store.needCount)")
            }
            if let d = value("--dispatch")?.first {
                let note = value("--note")?.first
                await store.dispatch(d, note: note)
                Log.info("调试 dispatch \(d) → \(store.toast?.text ?? "")")
            }
            if let q = value("--ask")?.first {
                store.question = q; await store.ask()
                Log.info("调试 ask “\(q)” → \(store.answer?.say ?? "")")
            }
            if args.contains("--undo") { await store.undo(); Log.info("调试 undo → \(store.toast?.text ?? "")") }
            if args.contains("--refresh") { await store.refresh(); Log.info("调试 refresh 结束 → 还要你：\(store.needCount)") }
            if let w = value("--open")?.first { w == "full" ? full.show() : w == "time" ? full.show("time") : settings.show(); Log.info("调试 open \(w)") }
        }
    }
}

// MARK: 离屏快照：不显示窗口，把弹窗内容画成 PNG

enum Snapshot {
    @MainActor static func render(store: BriefStore, to path: String, expanded: Bool) -> Int32 {
        if expanded, let b = store.brief {
            store.openGroups = ["wait", "stale", "settled"]
            if let it = (b.group("ai").items + b.group("you").items).first(where: { $0.did != nil && $0.id != b.next?.id }) {
                store.expandedItems.insert(it.id)
            }
        }
        let base = (path as NSString).deletingPathExtension
        var code: Int32 = 0
        for (name, suffix) in [(NSAppearance.Name.aqua, "light"), (.darkAqua, "dark")] {
            let view = PopoverView(store: store, maxHeight: expanded ? 5000 : 640)
                .background(Color(nsColor: .windowBackgroundColor))
            let host = NSHostingView(rootView: view)
            let appearance = NSAppearance(named: name)
            host.appearance = appearance
            let window = NSWindow(contentRect: NSRect(x: -20000, y: -20000, width: 380, height: 400),
                                  styleMask: [.borderless], backing: .buffered, defer: false)
            window.appearance = appearance
            window.contentView = host
            var size = host.fittingSize
            size.width = 380
            window.setContentSize(size)
            host.frame = NSRect(origin: .zero, size: size)
            host.layoutSubtreeIfNeeded()
            RunLoop.main.run(until: Date().addingTimeInterval(0.4))
            host.layoutSubtreeIfNeeded()
            guard let rep = host.bitmapImageRepForCachingDisplay(in: host.bounds) else { code = 3; continue }
            host.cacheDisplay(in: host.bounds, to: rep)
            let out = "\(base)-\(suffix).png"
            do {
                try rep.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: out))
                print("\(out) \(Int(size.width))x\(Int(size.height))pt")
            } catch { Log.info("写不了 \(out)：\(error)"); code = 4 }
        }
        return code
    }
}
