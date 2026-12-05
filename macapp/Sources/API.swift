import Foundation

enum APIError: Error, LocalizedError {
    case unreachable(String)
    case server(String)
    case busy(String)          // 409：这条已经在跑
    var errorDescription: String? {
        switch self { case .unreachable(let s), .server(let s), .busy(let s): return s }
    }
    var isUnreachable: Bool { if case .unreachable = self { return true }; return false }
}

/// 运行环境：哪些地方可以被环境变量改写，方便对着桩服务和临时目录验证。
enum Env {
    static var env: [String: String] { ProcessInfo.processInfo.environment }
    /// XLYS_BASE_URL 设了就只连它，不托管服务。
    static var baseOverride: URL? { env["XLYS_BASE_URL"].flatMap { $0.isEmpty ? nil : URL(string: $0) } }
    static var dataDir: URL {
        if let d = env["XLYS_DATA_DIR"], !d.isEmpty { return URL(fileURLWithPath: d, isDirectory: true) }
        return FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/心里有数", isDirectory: true)
    }
    /// 默认用打包在应用里的引擎（Contents/Resources/engine：scripts、web、prompts）；设置里可以改成源码目录。
    static var defaultProject: String {
        Bundle.main.resourceURL?.appendingPathComponent("engine", isDirectory: true).path ?? ""
    }
    static let defaultPort = 47817
    static var projectDir: String {
        if let p = env["XLYS_PROJECT_DIR"], !p.isEmpty { return p }
        let s = UserDefaults.standard.string(forKey: "projectDir") ?? ""
        return s.isEmpty ? defaultProject : s
    }
    static var port: Int {
        if let p = env["XLYS_PORT"].flatMap(Int.init) { return p }
        let p = UserDefaults.standard.integer(forKey: "port")
        return p > 0 ? p : defaultPort
    }
    static var baseURL: URL { baseOverride ?? URL(string: "http://127.0.0.1:\(port)")! }
    static var projectExists: Bool {
        var dir: ObjCBool = false
        return FileManager.default.fileExists(atPath: projectDir + "/scripts/serve.py", isDirectory: &dir) && !dir.boolValue
    }
}

struct API {
    var base: URL

    private func request(_ path: String, method: String, body: [String: Any]?, timeout: TimeInterval) -> URLRequest {
        var r = URLRequest(url: base.appendingPathComponent(path), cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: timeout)
        r.httpMethod = method
        // 不带 Origin（URLSession 默认不加）；Host 由 URL 决定，即 127.0.0.1:<端口>。
        if let body {
            r.setValue("application/json", forHTTPHeaderField: "Content-Type")
            r.httpBody = try? JSONSerialization.data(withJSONObject: body)
        }
        return r
    }

    func raw(_ path: String, method: String = "GET", body: [String: Any]? = nil, timeout: TimeInterval = 8) async throws -> Data {
        let data: Data, resp: URLResponse
        do { (data, resp) = try await URLSession.shared.data(for: request(path, method: method, body: body, timeout: timeout)) }
        catch { throw APIError.unreachable("连不上服务（\(base.host ?? ""):\(base.port ?? 0)）") }
        let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
        if code == 200 { return data }
        let msg = (try? JSONSerialization.jsonObject(with: data) as? [String: Any])?["error"] as? String
        if code == 409 { throw APIError.busy(msg ?? "这件事已经在做了") }
        throw APIError.server(msg ?? "服务出错（HTTP \(code)）")
    }

    func health() async -> Bool {
        guard let d = try? await raw("api/health", timeout: 2),
              let o = try? JSONSerialization.jsonObject(with: d) as? [String: Any] else { return false }
        return o["ok"] as? Bool == true
    }
    func brief() async throws -> Brief { try decode(await raw("api/brief")) }
    func act(_ id: String?, _ act: String, extra: [String: String] = [:]) async throws -> Brief {
        var b: [String: Any] = ["act": act]
        if let id { b["id"] = id }
        for (k, v) in extra { b[k] = v }
        return try decode(await raw("api/brief/act", method: "POST", body: b, timeout: 20))
    }
    func dispatch(_ id: String, note: String?) async throws -> Brief {
        var b: [String: Any] = ["id": id]
        if let note, !note.isEmpty { b["note"] = note }
        return try decode(await raw("api/dispatch", method: "POST", body: b, timeout: 20))
    }
    func undo() async throws {
        let d = try await raw("api/undo", method: "POST", body: [:], timeout: 20)
        if let o = try? JSONSerialization.jsonObject(with: d) as? [String: Any], o["ok"] as? Bool == false {
            throw APIError.server(o["error"] as? String ?? "撤销没成")
        }
    }
    func ask(_ q: String) async throws -> AskResult { try AskResult.parse(await raw("api/ask", method: "POST", body: ["q": q], timeout: 60)) }
    func startRefresh(scan: Bool = false) async throws -> [String: Any] { try obj(await raw("api/refresh", method: "POST", body: ["wechat": scan], timeout: 20)) }
    func refreshStatus() async throws -> [String: Any] { try obj(await raw("api/refresh")) }

    private func decode(_ d: Data) throws -> Brief {
        do { return try Brief.decode(d) }
        catch let e as APIError { throw e }
        catch { throw APIError.server("简报数据看不懂") }
    }
    private func obj(_ d: Data) throws -> [String: Any] {
        guard let o = try JSONSerialization.jsonObject(with: d) as? [String: Any] else { throw APIError.server("回答看不懂") }
        if o["ok"] as? Bool == false { throw APIError.server(o["error"] as? String ?? "没成") }
        return o
    }
}

/// 服务托管：连不上且项目目录在，就在后台拉起 serve.py；应用退出时不杀它。
enum ServiceHost {
    private static var lastLaunch: Date?
    /// 服务进程在、但连不上（多半在等系统授权访问外接硬盘）。
    static var stuck = false
    static let stuckHint = "服务起了但没有应答：多半是系统在等你允许“心里有数”访问某个文件夹（或安装命令行工具），看一眼有没有弹窗；点过允许后它会自己连上。"

    private static func alreadySpawned() -> Bool {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/pgrep")
        p.arguments = ["-f", "scripts/serve.py \(Env.port)"]
        p.standardOutput = FileHandle.nullDevice
        p.standardError = FileHandle.nullDevice
        do { try p.run(); p.waitUntilExit(); return p.terminationStatus == 0 } catch { return false }
    }

    @discardableResult
    static func launchIfNeeded() -> Bool {
        guard Env.baseOverride == nil, Env.projectExists else { return false }
        if let t = lastLaunch, Date().timeIntervalSince(t) < 45 { return false }
        // 上一次拉起的进程还活着却不应答：再拉只会越堆越多。外盘上的脚本第一次由本应用启动时，
        // 系统会弹“允许访问可移除宗卷”的确认框，没点之前 python 会一直卡在读脚本这一步。
        if alreadySpawned() { stuck = true; return false }
        stuck = false
        lastLaunch = Date()
        let data = Env.dataDir
        try? FileManager.default.createDirectory(at: data, withIntermediateDirectories: true)
        let log = data.appendingPathComponent("serve.log").path
        let script = Env.projectDir + "/scripts/serve.py"
        // sh 立刻退出，python 被 launchd 收养：与本应用的生死无关。
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/sh")
        p.arguments = ["-c", "cd \"$1\" || exit 1; nohup python3 \"$2\" \"$3\" >> \"$4\" 2>&1 < /dev/null &", "sh",
                       Env.projectDir, script, String(Env.port), log]
        var env = ProcessInfo.processInfo.environment
        env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + (env["PATH"] ?? "/usr/bin:/bin")
        env["PYTHONDONTWRITEBYTECODE"] = "1"  // 引擎在应用包里时不往包里写 __pycache__
        p.environment = env
        do { try p.run(); p.waitUntilExit(); Log.info("拉起服务 \(script) 端口 \(Env.port)"); return true }
        catch { Log.info("拉起服务失败：\(error)"); return false }
    }
}

enum Log {
    static func info(_ s: String) {
        FileHandle.standardError.write(("[xlys] " + s + "\n").data(using: .utf8)!)
    }
}
