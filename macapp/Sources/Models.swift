import Foundation

// 合同里的字段大多可空或可能缺失；解码一律宽松：类型不对就当没有，未知字段忽略。
private extension KeyedDecodingContainer {
    func str(_ k: Key) -> String? {
        if let s = try? decodeIfPresent(String.self, forKey: k) { return s }
        if let i = try? decodeIfPresent(Int.self, forKey: k) { return String(i) }
        return nil
    }
    func bool(_ k: Key) -> Bool { (try? decodeIfPresent(Bool.self, forKey: k)) ?? false }
    func int(_ k: Key) -> Int { (try? decodeIfPresent(Int.self, forKey: k)) ?? 0 }
}

struct DynKey: CodingKey {
    var stringValue: String; var intValue: Int? { nil }
    init(_ s: String) { stringValue = s }
    init?(stringValue: String) { self.stringValue = stringValue }
    init?(intValue: Int) { return nil }
}

struct Artifact: Decodable, Equatable {
    var name: String; var path: String
    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: DynKey.self)
        path = c.str(DynKey("path")) ?? ""
        name = c.str(DynKey("name")) ?? (path as NSString).lastPathComponent
    }
}

struct Dispatch: Decodable, Equatable {
    var status: String = "idle"
    var started: String?; var finished: String?
    var resultPath: String?; var session: String?; var error: String?
    init(status: String = "idle") { self.status = status }
    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: DynKey.self)
        let s = c.str(DynKey("status")) ?? "idle"
        status = ["idle", "running", "done", "failed"].contains(s) ? s : "idle"
        started = c.str(DynKey("started")); finished = c.str(DynKey("finished"))
        resultPath = c.str(DynKey("result_path")); session = c.str(DynKey("session")); error = c.str(DynKey("error"))
    }
}

/// 排进了朝夕的哪一天（服务端 state["sched"]）。时间表只在朝夕，这里只用来显示“已排 周六”。
struct Scheduled: Decodable, Equatable {
    var date: String?; var time: String?; var label: String
    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: DynKey.self)
        date = c.str(DynKey("date")); time = c.str(DynKey("time"))
        label = c.str(DynKey("label")) ?? date ?? "朝夕清单"
    }
    var text: String { date == nil ? "在朝夕清单里" : "已排 \(label)" }
}

struct Item: Decodable, Identifiable, Equatable {
    var id: String
    var title: String
    var dom: String?; var when: String?; var due: String?
    var overdue: Bool
    var did: String?; var you: String?; var blocked: String?
    var artifact: Artifact?
    var evidence: String?
    var actions: [String]
    var dispatch: Dispatch?
    var scheduled: Scheduled?

    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: DynKey.self)
        id = c.str(DynKey("id")) ?? UUID().uuidString
        title = c.str(DynKey("title")) ?? "（没有标题）"
        dom = c.str(DynKey("dom")); when = c.str(DynKey("when")); due = c.str(DynKey("due"))
        overdue = c.bool(DynKey("overdue"))
        did = c.str(DynKey("did")); you = c.str(DynKey("you")); blocked = c.str(DynKey("blocked"))
        artifact = (try? c.decodeIfPresent(Artifact.self, forKey: DynKey("artifact"))) ?? nil
        if artifact?.path.isEmpty == true { artifact = nil }
        evidence = c.str(DynKey("evidence"))
        actions = ((try? c.decodeIfPresent([String?].self, forKey: DynKey("actions"))) ?? nil)?.compactMap { $0 } ?? []
        dispatch = (try? c.decodeIfPresent(Dispatch.self, forKey: DynKey("dispatch"))) ?? nil
        scheduled = (try? c.decodeIfPresent(Scheduled.self, forKey: DynKey("scheduled"))) ?? nil
    }

    func can(_ act: String) -> Bool { actions.contains(act) }
    var dispatchStatus: String { dispatch?.status ?? "idle" }
    var dueDate: Date? { due.flatMap(ISO.parse) }
    /// 行尾那句时间：排进朝夕的显示排的那天，否则用服务给的 when。
    var whenText: String? { scheduled?.text ?? when }
}

struct Counts: Decodable, Equatable {
    var you = 0, say = 0, ai = 0, wait = 0, stale = 0, settled = 0
    init() {}
    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: DynKey.self)
        you = c.int(DynKey("you")); say = c.int(DynKey("say")); ai = c.int(DynKey("ai"))
        wait = c.int(DynKey("wait")); stale = c.int(DynKey("stale")); settled = c.int(DynKey("settled"))
    }
    var needYou: Int { you + say }
}

struct BriefGroup: Decodable, Identifiable, Equatable {
    var key: String; var title: String; var items: [Item]
    var id: String { key }
    init(key: String, title: String, items: [Item] = []) { self.key = key; self.title = title; self.items = items }
    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: DynKey.self)
        key = c.str(DynKey("key")) ?? ""
        title = c.str(DynKey("title")) ?? ""
        items = ((try? c.decodeIfPresent([Lossy<Item>].self, forKey: DynKey("items"))) ?? nil)?.compactMap(\.value) ?? []
    }
    static let order: [(String, String)] = [("you", "需要你动手"), ("say", "等你一句话"), ("ai", "AI 可以接着做"),
                                            ("wait", "在等别人"), ("stale", "过点了，待你确认"), ("settled", "已替你结掉")]
}

/// 列表里某一条坏掉时只丢这一条，不让整份简报解码失败。
struct Lossy<T: Decodable>: Decodable {
    var value: T?
    init(from d: Decoder) throws { value = try? T(from: d) }
}

struct Brief: Decodable, Equatable {
    var generated: String?; var scanAt: String?
    var staleScan: Bool
    var staleNote: String?      // 简报或来源不完整时的说明，由服务端提供
    var rescan: Bool            // 提示里让他点 ↻ 补跑每天的扫描；false 时 ↻ 只读一遍本机来源
    var chaoxi: Bool            // 装了朝夕没有；没装时界面一个字都不提它
    var sources: [String]?      // 已经接上的来源；nil = 旧服务没给
    var setupPrompt: String?    // 交给 Claude Code 的那一句，照着接来源
    var newGroups: [String]     // 微信里还没定怎么看的群
    var studyLine: String?; var studyLeft: Int   // 考试排期：一句进度，今天还剩几块；没有考试时为 nil / 0
    var handover: String?; var headline: String?
    var counts: Counts
    var next: Item?
    var groups: [BriefGroup]
    var label: String?          // 动作回执（/api/brief/act 才有），例如“已排进朝夕：周六”

    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: DynKey.self)
        if let ok = try? c.decodeIfPresent(Bool.self, forKey: DynKey("ok")), ok == false {
            throw APIError.server(c.str(DynKey("error")) ?? "服务返回了错误")
        }
        generated = c.str(DynKey("generated")); scanAt = c.str(DynKey("scan_at"))
        staleScan = c.bool(DynKey("stale_scan")); staleNote = c.str(DynKey("stale_note")); rescan = c.bool(DynKey("rescan"))
        chaoxi = ((try? c.decodeIfPresent(Bool.self, forKey: DynKey("chaoxi"))) ?? nil) ?? true
        let setup = try? c.nestedContainer(keyedBy: DynKey.self, forKey: DynKey("setup"))
        sources = (try? setup?.decodeIfPresent([String].self, forKey: DynKey("sources"))) ?? nil
        setupPrompt = setup?.str(DynKey("prompt"))
        newGroups = ((try? setup?.decodeIfPresent([String].self, forKey: DynKey("new_groups"))) ?? nil) ?? []
        let study = try? c.nestedContainer(keyedBy: DynKey.self, forKey: DynKey("study"))
        studyLine = study?.str(DynKey("line")); studyLeft = study?.int(DynKey("left")) ?? 0
        handover = c.str(DynKey("handover")); headline = c.str(DynKey("headline"))
        let raw = ((try? c.decodeIfPresent([Lossy<BriefGroup>].self, forKey: DynKey("groups"))) ?? nil)?.compactMap(\.value) ?? []
        // 六组顺序固定、始终都在；服务少给了就补空组。
        groups = BriefGroup.order.map { key, title in
            var g = raw.first { $0.key == key } ?? BriefGroup(key: key, title: title)
            if g.title.isEmpty { g.title = title }
            return g
        }
        if let parsed = try? c.decodeIfPresent(Counts.self, forKey: DynKey("counts")) { counts = parsed }
        else {
            var k = Counts()
            k.you = groups[0].items.count; k.say = groups[1].items.count; k.ai = groups[2].items.count
            k.wait = groups[3].items.count; k.stale = groups[4].items.count; k.settled = groups[5].items.count
            counts = k
        }
        next = (try? c.decodeIfPresent(Item.self, forKey: DynKey("next"))) ?? nil
        label = c.str(DynKey("label"))
    }

    static func decode(_ data: Data) throws -> Brief { try JSONDecoder().decode(Brief.self, from: data) }
    func group(_ key: String) -> BriefGroup { groups.first { $0.key == key } ?? BriefGroup(key: key, title: key) }
    var allItems: [Item] { groups.flatMap(\.items) }
    var scanDate: Date? { scanAt.flatMap(ISO.parse) }
}

struct AskResult: Equatable {
    var q: String; var state: String; var say: String; var entryTitle: String?; var entryWhen: String?
    static func parse(_ data: Data) throws -> AskResult {
        guard let o = try JSONSerialization.jsonObject(with: data) as? [String: Any] else { throw APIError.server("回答看不懂") }
        if o["ok"] as? Bool == false { throw APIError.server(o["error"] as? String ?? "没查成") }
        let e = o["entry"] as? [String: Any]
        return AskResult(q: o["q"] as? String ?? "", state: o["state"] as? String ?? "none",
                         say: o["say"] as? String ?? "没对上。", entryTitle: e?["title"] as? String, entryWhen: e?["when"] as? String)
    }
}

enum ISO {
    static func parse(_ s: String) -> Date? {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let d = f.date(from: s) { return d }
        f.formatOptions = [.withInternetDateTime]
        if let d = f.date(from: s) { return d }
        // 没带时区的当本地时间
        let l = DateFormatter(); l.locale = Locale(identifier: "en_US_POSIX"); l.timeZone = .current
        for fmt in ["yyyy-MM-dd'T'HH:mm:ss", "yyyy-MM-dd'T'HH:mm", "yyyy-MM-dd HH:mm:ss", "yyyy-MM-dd HH:mm"] {
            l.dateFormat = fmt; if let d = l.date(from: s) { return d }
        }
        return nil
    }
    /// 只有日期（或 00:00 / 23:59）的不算“具体时刻”。
    static func hasClockTime(_ s: String) -> Bool {
        guard s.count > 10, let d = parse(s) else { return false }
        let c = Calendar.current.dateComponents([.hour, .minute], from: d)
        return !((c.hour == 0 && c.minute == 0) || (c.hour == 23 && c.minute == 59))
    }
    static func dayKey(_ d: Date) -> String {
        let f = DateFormatter(); f.locale = Locale(identifier: "en_US_POSIX"); f.dateFormat = "yyyy-MM-dd"; return f.string(from: d)
    }
    static func clock(_ d: Date) -> String {
        let f = DateFormatter(); f.locale = Locale(identifier: "en_US_POSIX"); f.dateFormat = "HH:mm"; return f.string(from: d)
    }
    static func freshness(_ scan: Date?, now: Date = Date()) -> String? {
        guard let scan else { return nil }
        if Calendar.current.isDate(scan, inSameDayAs: now) { return "简报生成于 \(clock(scan))" }
        let f = DateFormatter(); f.locale = Locale(identifier: "en_US_POSIX"); f.dateFormat = "M-d HH:mm"
        return "简报生成于 \(f.string(from: scan))"
    }
}
