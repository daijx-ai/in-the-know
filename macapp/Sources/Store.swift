import AppKit
import Foundation

enum Conn: Equatable {
    case loading
    case ok
    case readOnly            // 外盘没插：读 brief-latest.json，只读
    case down(String)        // 服务连不上
    case failed(String)      // 服务在，但出错（500 等）
}

struct Toast: Equatable {
    var text: String
    var undoable = false
    var isError = false
    var token = UUID()
}

@MainActor final class BriefStore: ObservableObject {
    @Published var brief: Brief?
    @Published var conn: Conn = .loading
    @Published var busy: Set<String> = []
    @Published var expandedItems: Set<String> = []
    @Published var openGroups: Set<String> = []
    @Published var composer: String?          // 正在写补充的那一条
    @Published var note = ""
    @Published var confirmStale = false
    @Published var toast: Toast?
    @Published var question = ""
    @Published var answer: AskResult?
    @Published var asking = false
    @Published var refreshing = false
    @Published var lastLoad: Date?
    // 改期 › 选日期…：正在给哪一条选日子（原生日期选择就地展开，不另开窗口，免得弹窗被收起）
    @Published var picking: String?
    @Published var pickDate = Date()
    @Published var pickTimeOn = false
    @Published var pickTime = Calendar.current.date(bySettingHour: 20, minute: 0, second: 0, of: Date()) ?? Date()

    var onBrief: ((Brief) -> Void)?
    private var api: API { API(base: Env.baseURL) }
    private var timer: Timer?
    private var loading = false

    var readOnly: Bool { conn == .readOnly || brief == nil || { if case .down = conn { return true }; return false }() }
    var dimmed: Bool { brief?.staleScan == true || conn != .ok }
    var needCount: Int { brief?.counts.needYou ?? 0 }

    /// 顶部那一句说明（没有就 nil）。
    var banner: String? {
        switch conn {
        case .readOnly: return "外盘没连上，只读" + (brief == nil ? "；也没有找到上次的简报" : "")
        case .down(let m): return brief == nil ? "\(m)，正在重试" : "\(m)，下面是上次看到的，先只读"
        case .failed(let m): return m
        case .loading: return nil
        case .ok: return brief?.staleScan == true ? (brief?.staleNote ?? "简报可能不完整，请核对来源。") : nil
        }
    }

    // MARK: 取数

    func startPolling() {
        schedule()
        Task { await load() }
    }
    private func schedule() {
        timer?.invalidate()
        let running = brief?.allItems.contains { $0.dispatchStatus == "running" } == true
        timer = Timer.scheduledTimer(withTimeInterval: running ? 15 : 60, repeats: false) { [weak self] _ in
            Task { @MainActor in await self?.load(); self?.schedule() }
        }
    }

    func load() async {
        guard !loading else { return }
        loading = true; defer { loading = false; lastLoad = Date() }
        if Env.baseOverride == nil && !Env.projectExists {
            conn = .readOnly
            if let d = try? Data(contentsOf: Env.dataDir.appendingPathComponent("brief-latest.json")), let b = try? Brief.decode(d) { set(b) }
            return
        }
        do { set(try await api.brief()); conn = .ok }
        catch let e as APIError where e.isUnreachable {
            if ServiceHost.launchIfNeeded() {
                for _ in 0..<20 {
                    try? await Task.sleep(nanoseconds: 400_000_000)
                    if await api.health() { break }
                }
                if let b = try? await api.brief() { set(b); conn = .ok; return }
            }
            conn = .down(ServiceHost.stuck ? ServiceHost.stuckHint : e.localizedDescription)
        }
        catch { conn = .failed(error.localizedDescription) }
    }

    private func set(_ b: Brief) {
        brief = b
        onBrief?(b)
        if b.allItems.contains(where: { $0.dispatchStatus == "running" }) { schedule() }
    }

    func loadFixture(_ url: URL) throws {
        set(try Brief.decode(Data(contentsOf: url))); conn = .ok
    }

    // MARK: 动作

    static let actLabel = ["done": "已记为完成", "skip": "已记为不用做", "tomorrow": "已挪到明天",
                           "reschedule": "已改期", "reopen": "已放回去", "settle_stale_all": "已全部标为不用做"]

    func act(_ id: String?, _ act: String, extra: [String: String] = [:]) async {
        guard !readOnly else { return }
        let key = id ?? act
        busy.insert(key); defer { busy.remove(key) }
        do {
            let b = try await api.act(id, act, extra: extra)
            expandedItems.remove(key); confirmStale = false
            if picking == id { picking = nil }
            set(b); conn = .ok
            // 改期的回执由服务给（“已排进朝夕：周六”），其余沿用本地文案
            let text = act == "reschedule" ? (b.label ?? Self.actLabel[act]!) : (Self.actLabel[act] ?? "好了")
            show(Toast(text: text, undoable: true))
        } catch { fail(error) }
    }

    /// 改期：tonight | tomorrow | weekend | nextmon；选日期走 rescheduleToPicked()。
    func reschedule(_ id: String, _ when: String) async { await act(id, "reschedule", extra: ["when": when]) }

    func startPicking(_ id: String) {
        picking = picking == id ? nil : id
        pickDate = Calendar.current.date(byAdding: .day, value: 1, to: Date()) ?? Date()
        pickTimeOn = false
    }

    func rescheduleToPicked(_ id: String) async {
        var extra = ["when": "date", "date": ISO.dayKey(pickDate)]
        if pickTimeOn { extra["time"] = ISO.clock(pickTime) }
        await act(id, "reschedule", extra: extra)
    }

    /// 今晚 20:00 过了就不再给这个选项。
    static func tonightOpen(_ now: Date = Date()) -> Bool { ISO.clock(now) < "20:00" }

    func dispatch(_ id: String, note: String? = nil) async {
        guard !readOnly else { return }
        busy.insert(id); defer { busy.remove(id) }
        do {
            let b = try await api.dispatch(id, note: note)
            composer = nil; self.note = ""
            set(b); conn = .ok
            show(Toast(text: "已交给 AI，做好了会通知你"))
        } catch { fail(error) }
    }

    func undo() async {
        guard !readOnly else { return }
        toast = nil
        do { try await api.undo(); set(try await api.brief()); show(Toast(text: "撤销了")) }
        catch { fail(error) }
    }

    func ask() async {
        let q = question.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !q.isEmpty, !readOnly else { return }
        asking = true; defer { asking = false }
        do { answer = try await api.ask(q) }
        catch { answer = AskResult(q: q, state: "error", say: error.localizedDescription) }
    }

    func refresh() async {
        guard !readOnly, !refreshing else { await load(); return }
        refreshing = true; defer { refreshing = false }
        do {
            // 今天的扫描没跑成：这次重扫顺带补跑它（微信只在那里读），跑完简报自己会更新。
            // 扫过了、只是微信有一部分读不到时，再扫一遍也读不到，不白跑。
            let r = try await api.startRefresh(scan: brief?.rescan == true)
            if let w = r["wechat"] as? [String: Any] {
                show(w["state"] as? String == "started"
                     ? Toast(text: "已开始补跑每天的扫描，大约 \(w["minutes"] as? Int ?? 15) 分钟后更新")
                     : Toast(text: "补跑扫描没启动：\(w["note"] as? String ?? "原因不明")", isError: true))
            }
            for _ in 0..<300 {   // 最多等 10 分钟
                try? await Task.sleep(nanoseconds: 2_000_000_000)
                let s = try await api.refreshStatus()
                if s["running"] as? Bool != true {
                    if s["ok"] as? Bool == false { show(Toast(text: "重扫没跑成，看服务日志", isError: true)) }
                    break
                }
            }
            await load()
        } catch { fail(error) }
    }

    // MARK: 接来源

    /// 打开终端，让 Claude Code 照 prompts/setup.md 带他接微信。指令同时放进剪贴板，想在别处粘贴也行。
    func connect() {
        guard let prompt = brief?.setupPrompt else { show(Toast(text: "服务还没连上，稍等再点", isError: true)); return }
        copyPrompt(quiet: true)
        let q = { (s: String) in "'" + s.replacingOccurrences(of: "'", with: "'\\''") + "'" }
        let script = """
        #!/bin/zsh -l
        export PATH="$PATH:$HOME/.local/bin:$HOME/.claude/local:/opt/homebrew/bin:/usr/local/bin"
        cd \(q(Env.dataDir.path)) || exit 1
        clear
        if ! command -v claude >/dev/null; then
          print -r -- "这台电脑还没有装 Claude Code，心里有数靠它读微信。"
          print -r -- "先到 https://claude.com/claude-code 装好并登录，再回到心里有数点一次「开始接入」。"
          exit 1
        fi
        exec claude \(q(prompt)) --add-dir \(q(Env.projectDir))

        """
        let url = Env.dataDir.appendingPathComponent("接入.command")
        do {
            try script.write(to: url, atomically: true, encoding: .utf8)
            try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: url.path)
            if NSWorkspace.shared.open(url) { show(Toast(text: "已打开终端，跟着它一步步来就行")) }
            else { show(Toast(text: "终端没打开。指令已复制，粘贴到 Claude Code 里也一样", isError: true)) }
        } catch { show(Toast(text: "没准备好：\(error.localizedDescription)", isError: true)) }
    }

    func copyPrompt(quiet: Bool = false) {
        guard let prompt = brief?.setupPrompt else { return }
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(prompt, forType: .string)
        if !quiet { show(Toast(text: "已复制，粘贴到 Claude Code 里发出去")) }
    }

    func open(_ path: String?) {
        guard let path, !path.isEmpty else { return }
        let url = URL(fileURLWithPath: (path as NSString).expandingTildeInPath)
        if FileManager.default.fileExists(atPath: url.path) { NSWorkspace.shared.open(url) }
        else { show(Toast(text: "找不到这个文件：\(url.lastPathComponent)", isError: true)) }
    }

    private func fail(_ e: Error) {
        if let a = e as? APIError, a.isUnreachable { conn = .down(a.localizedDescription) }
        show(Toast(text: e.localizedDescription, isError: true))
    }

    func show(_ t: Toast) {
        toast = t
        let token = t.token
        DispatchQueue.main.asyncAfter(deadline: .now() + (t.isError ? 8 : 5)) { [weak self] in
            if self?.toast?.token == token { self?.toast = nil }
        }
    }

    func toggleItem(_ id: String) {
        if expandedItems.contains(id) { expandedItems.remove(id) } else { expandedItems.insert(id) }
    }
    func toggleGroup(_ key: String) {
        if openGroups.contains(key) { openGroups.remove(key) } else { openGroups.insert(key) }
    }
}
