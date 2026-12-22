import Foundation
import UserNotifications

/// 已发过的通知记在 $DATA/macapp-state.json（本应用唯一会写的文件），重启不重复发。
struct NoticeState: Codable, Equatable {
    var morningDay: String?                    // 哪天发过晨报
    var staleDay: String?                      // 哪天提醒过“扫描没跑成”
    var studyDay: String?                      // 哪天晚上问过“复习做到哪了”
    var dueSent: [String] = []                 // "id|due"
    var dispatch: [String: String] = [:]       // id -> 上次看到的 dispatch.status

    static var url: URL { Env.dataDir.appendingPathComponent("macapp-state.json") }
    static func load() -> NoticeState {
        guard let d = try? Data(contentsOf: url), let s = try? JSONDecoder().decode(NoticeState.self, from: d) else { return NoticeState() }
        return s
    }
    func save() {
        let enc = JSONEncoder(); enc.outputFormatting = [.prettyPrinted, .sortedKeys]
        guard let d = try? enc.encode(self) else { return }
        try? FileManager.default.createDirectory(at: Env.dataDir, withIntermediateDirectories: true)
        try? d.write(to: NoticeState.url, options: .atomic)
    }
}

struct Notice: Equatable {
    var kind: String   // morning | stale | study | due | dispatch
    var id: String
    var title: String
    var body: String
}

struct NoticePrefs { var morning = true, due = true, dispatch = true, study = true
    static var current: NoticePrefs {
        let d = UserDefaults.standard
        func b(_ k: String) -> Bool { d.object(forKey: k) == nil ? true : d.bool(forKey: k) }
        return NoticePrefs(morning: b("notifyMorning"), due: b("notifyDue"), dispatch: b("notifyDispatch"), study: b("notifyStudy"))
    }
}

/// 纯函数：给定上次状态、这次简报和现在时刻，决定发哪几条、状态变成什么。总量克制，宁少勿多。
enum NoticePlanner {
    static func plan(brief: Brief, state old: NoticeState, now: Date, prefs: NoticePrefs) -> ([Notice], NoticeState) {
        var s = old, out: [Notice] = []
        let today = ISO.dayKey(now)

        // 晨报：今天的新扫描出来了、今天还没发过，一天一条。有来源没读全也照发，在后面注明。
        if let scan = brief.scanDate, ISO.dayKey(scan) == today, s.morningDay != today {
            s.morningDay = today
            let n = brief.counts.needYou
            // 已经在晨报里说了，或者早上读全了（傍晚离上次读微信满 12 小时会变黄，那不算没扫成），今天不再另发“可能不完整”
            if n > 0 || !brief.staleScan { s.staleDay = today }
            if n > 0 {
                if prefs.morning {
                    let first = brief.next?.title ?? (brief.group("you").items.first ?? brief.group("say").items.first)?.title
                    out.append(Notice(kind: "morning", id: "morning-\(today)", title: "心里有数",
                                      body: "今天 \(n) 件需要你" + (first.map { "：\($0)" } ?? "") + (brief.staleScan ? "（有来源没读全，点开看）" : "")))
                }
            }
        }

        // 今天没扫成，或者扫了说没事、但来源有缺口：9 点后一天提醒一次。
        if brief.staleScan, Calendar.current.component(.hour, from: now) >= 9, s.staleDay != today {
            s.staleDay = today
            if prefs.morning {
                out.append(Notice(kind: "stale", id: "stale-\(today)", title: "心里有数：简报可能不完整",
                                  body: brief.staleNote ?? "简报可能不完整，请核对来源。"))
            }
        }

        // 复习：晚上 9 点半后，今天的块还有没点完成的，问一句。一天一次，没做完也不催。
        let clock = Calendar.current.dateComponents([.hour, .minute], from: now)
        if brief.studyLeft > 0, clock.hour! * 60 + clock.minute! >= 21 * 60 + 30, s.studyDay != today {
            s.studyDay = today
            if prefs.study {
                out.append(Notice(kind: "study", id: "study-\(today)", title: "今天的复习做到哪了？",
                                  body: "还有 \(brief.studyLeft) 块没点完成。做完的点一下，没做的不用管，明天自动往后排。"))
            }
        }

        // 快到点：you 组里有具体时刻的事，到点前 30 分钟内提醒一次。排进朝夕的（scheduled）由朝夕提醒，这里不再发。
        // 没装朝夕的人，时刻多半是他自己在这里定的，等他一句话的、AI 在做的也要提醒。
        for it in (brief.chaoxi ? ["you"] : ["you", "say", "ai"]).flatMap({ brief.group($0).items }) {
            guard it.scheduled == nil, let due = it.due, ISO.hasClockTime(due), let d = ISO.parse(due), !it.overdue else { continue }
            let key = "\(it.id)|\(due)"
            let left = d.timeIntervalSince(now)
            guard left > 0, left <= 30 * 60, !s.dueSent.contains(key) else { continue }
            s.dueSent.append(key)
            if prefs.due {
                out.append(Notice(kind: "due", id: "due-\(it.id)", title: "\(Int((left / 60).rounded(.up))) 分钟后：\(it.title)",
                                  body: it.you ?? it.when ?? ""))
            }
        }
        if s.dueSent.count > 200 { s.dueSent = Array(s.dueSent.suffix(200)) }

        // 派单：running → done / failed 时一条。
        var seen: [String: String] = [:]
        for it in brief.allItems {
            let now = it.dispatchStatus
            seen[it.id] = now
            guard old.dispatch[it.id] == "running", now == "done" || now == "failed", prefs.dispatch else { continue }
            if now == "done" {
                out.append(Notice(kind: "dispatch", id: "dispatch-\(it.id)", title: "AI 做好了：\(it.title)", body: "点开看结果"))
            } else {
                out.append(Notice(kind: "dispatch", id: "dispatch-\(it.id)", title: "AI 没做成：\(it.title)",
                                  body: it.dispatch?.error ?? "可以再派一次"))
            }
        }
        // 只记还在跑的和刚变的；消失的条目不留。
        s.dispatch = seen.filter { $0.value != "idle" }
        return (out, s)
    }
}

@MainActor final class Notifier: NSObject, UNUserNotificationCenterDelegate {
    var onOpen: (() -> Void)?
    private(set) var state = NoticeState.load()
    private var center: UNUserNotificationCenter? { Bundle.main.bundleIdentifier == nil ? nil : UNUserNotificationCenter.current() }
    private(set) var authText = "未检查"

    func start() {
        guard let center else { authText = "不在应用包里运行，不能发系统通知"; return }
        center.delegate = self
        Task {
            let granted = (try? await center.requestAuthorization(options: [.alert, .sound])) ?? false
            let st = await center.notificationSettings().authorizationStatus
            authText = st == .authorized ? "已允许" : st == .denied ? "未允许（系统设置 › 通知 里打开）" : st == .provisional ? "安静投递" : "待允许"
            Log.info("通知授权 granted=\(granted) status=\(st.rawValue)")
        }
    }

    func observe(_ brief: Brief) {
        let (notes, next) = NoticePlanner.plan(brief: brief, state: state, now: Date(), prefs: .current)
        if next != state { state = next; state.save() }
        for n in notes { post(n) }
    }

    private func post(_ n: Notice) {
        Log.info("通知 \(n.kind)：\(n.title) / \(n.body)")
        guard let center else { return }
        let c = UNMutableNotificationContent()
        c.title = n.title; c.body = n.body
        c.sound = n.kind == "due" ? .default : nil
        c.threadIdentifier = n.kind
        center.add(UNNotificationRequest(identifier: n.id, content: c, trigger: nil)) { err in
            if let err { Log.info("通知投递失败：\(err.localizedDescription)") }
        }
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                            withCompletionHandler done: @escaping (UNNotificationPresentationOptions) -> Void) {
        done([.banner, .list])
    }
    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                            withCompletionHandler done: @escaping () -> Void) {
        Task { @MainActor in self.onOpen?() }
        done()
    }
}
