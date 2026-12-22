import AppKit

/// 从下载目录直接双击打开时，macOS 会把应用放到一个临时位置运行，重启后那个位置就没了，
/// 每天的定时读取会找不到引擎。所以先移到“应用程序”再用。安装脚本装的不会走到这里。
enum Relocate {
    static func needed(_ path: String, home: String = NSHomeDirectory()) -> Bool {
        path.contains("/AppTranslocation/") || path.contains("/Library/Containers/")
            || ["/Downloads/", "/Desktop/"].contains { path.hasPrefix(home + $0) }
    }

    /// 先完整拷好再换上；原来那份进废纸篓。
    static func install(_ src: URL, to dest: URL) throws {
        let fm = FileManager.default
        try fm.createDirectory(at: dest.deletingLastPathComponent(), withIntermediateDirectories: true)
        let tmp = dest.deletingLastPathComponent().appendingPathComponent(".心里有数-\(UUID().uuidString).app")
        do {
            try fm.copyItem(at: src, to: tmp)
            // 他刚刚已经在系统的提示里同意打开过；不去掉这个标记，移过去以后还会再拦一次
            let p = Process()
            p.executableURL = URL(fileURLWithPath: "/usr/bin/xattr")
            p.arguments = ["-dr", "com.apple.quarantine", tmp.path]
            p.standardError = FileHandle.nullDevice
            try p.run(); p.waitUntilExit()
            if fm.fileExists(atPath: dest.path) { try fm.trashItem(at: dest, resultingItemURL: nil) }
            try fm.moveItem(at: tmp, to: dest)
        } catch {
            try? fm.removeItem(at: tmp)
            throw error
        }
    }

    /// 返回 true = 正在移走或退出，这次启动到此为止。
    @MainActor static func askIfNeeded() -> Bool {
        let src = Bundle.main.bundleURL
        guard needed(src.path) else { return false }
        NSApp.activate(ignoringOtherApps: true)
        let a = NSAlert()
        a.messageText = "先把心里有数放进「应用程序」"
        a.informativeText = "现在它是从下载的位置打开的，电脑重启后每天的自动读取会找不到它。点一下就好，移过去以后会自动重新打开。"
        a.addButton(withTitle: "移过去并打开")
        a.addButton(withTitle: "退出")
        guard a.runModal() == .alertFirstButtonReturn else { NSApp.terminate(nil); return true }
        let dest = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Applications/心里有数.app")
        do { try install(src, to: dest) } catch {
            let e = NSAlert()
            e.messageText = "没移成"
            e.informativeText = "请在访达里把“心里有数”拖进「应用程序」文件夹，再从那里打开。\n（\(error.localizedDescription)）"
            e.runModal(); NSApp.terminate(nil); return true
        }
        let c = NSWorkspace.OpenConfiguration(); c.createsNewApplicationInstance = true
        NSWorkspace.shared.openApplication(at: dest, configuration: c) { _, _ in DispatchQueue.main.async { NSApp.terminate(nil) } }
        return true
    }
}
