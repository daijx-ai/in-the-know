import Foundation

/// `--selftest`：解码宽松度与通知规则的单元级检查，不碰网络、不发真实通知。
enum SelfTest {
    nonisolated(unsafe) static var fails = 0
    static func check(_ ok: Bool, _ name: String) {
        print((ok ? "PASS " : "FAIL ") + name)
        if !ok { fails += 1 }
    }
    static func brief(_ s: String) -> Brief? { try? Brief.decode(Data(s.utf8)) }

    static func iso(_ d: Date) -> String {
        let f = ISO8601DateFormatter(); f.timeZone = .current; f.formatOptions = [.withInternetDateTime]; return f.string(from: d)
    }

    static func run() -> Int32 {
        // —— 解码 ——
        let minimal = brief(#"{"ok":true}"#)
        check(minimal?.groups.map(\.key) == ["you", "say", "ai", "wait", "stale", "settled"], "缺 groups 时补齐六组且顺序固定")
        check(minimal?.next == nil && minimal?.counts.needYou == 0, "缺 next / counts 不崩")
        let sparse = brief(#"""
        {"ok":true,"next":null,"counts":null,"stale_scan":null,"groups":[
          {"key":"settled","items":[{"id":"x1","title":"只有标题","evidence":null}]},
          {"key":"you","title":"需要你动手","items":[{"id":"a","title":"A","due":null,"blocked":null,"artifact":null,"dispatch":null,"actions":null,"extra":{"k":1}},
                                                {"id":"b","title":"B","dispatch":{"status":"weird"},"overdue":"yes"},
                                                42]}],
         "unknown_field":[1,2,3]}
        """#)
        check(sparse != nil, "空值、未知字段、坏条目都能解码")
        check(sparse?.groups.first?.key == "you" && sparse?.group("you").items.count == 2, "坏条目只丢自己，组顺序按合同重排")
        check(sparse?.counts.you == 2 && sparse?.counts.settled == 1, "counts 缺失时按组计数")
        check(sparse?.group("you").items[1].dispatchStatus == "idle", "未知 dispatch.status 当 idle")
        check(sparse?.group("you").items[0].actions == [], "actions 为 null 时不显示任何动作")
        check((try? Brief.decode(Data(#"{"ok":false,"error":"扫描坏了"}"#.utf8))) == nil, "ok=false 当错误")
        do { _ = try Brief.decode(Data(#"{"ok":false,"error":"扫描坏了"}"#.utf8)); check(false, "ok=false 带出 error") }
        catch { check(error.localizedDescription == "扫描坏了", "ok=false 把 error 原样带出") }
        let ask = try? AskResult.parse(Data(#"{"q":"体检","state":"held","say":"在。体检，周五","entry":{"title":"体检","when":"周五"},"hit":{},"sure":true}"#.utf8))
        check(ask?.say == "在。体检，周五" && ask?.entryTitle == "体检", "ask 按 duty.ask() 的字段解析")

        // —— 通知规则 ——
        let now = Date()
        let today = iso(now)
        func make(scan: String, stale: Bool = false, you: [(String, String?)] = [], ai: [(String, String)] = [], need: Int = 3) -> Brief {
            let youJSON = you.map { #"{"id":"\#($0.0)","title":"事\#($0.0)","you":"去做","due":\#($0.1.map { "\"\($0)\"" } ?? "null")}"# }
            let aiJSON = ai.map { #"{"id":"\#($0.0)","title":"派\#($0.0)","dispatch":{"status":"\#($0.1)","error":"没权限"}}"# }
            return brief(#"""
            {"ok":true,"scan_at":"\#(scan)","stale_scan":\#(stale),"counts":{"you":\#(need),"say":0},
             "next":{"id":"n","title":"下一件"},
             "groups":[{"key":"you","items":[\#(youJSON.joined(separator: ","))]},{"key":"ai","items":[\#(aiJSON.joined(separator: ","))]}]}
            """#)!
        }
        let prefs = NoticePrefs()
        check(ISO.freshness(now, now: now) == "简报生成于 \(ISO.clock(now))", "生成时间不代表微信读取时间")
        check(!ISO.hasClockTime("2026-12-12T23:59:00"), "日期排序值不发临期提醒")
        var (n, s) = NoticePlanner.plan(brief: make(scan: today), state: NoticeState(), now: now, prefs: prefs)
        check(n.count == 1 && n[0].kind == "morning" && n[0].body == "今天 3 件需要你：下一件", "今天的新扫描 → 一条晨报")
        (n, s) = NoticePlanner.plan(brief: make(scan: today), state: s, now: now, prefs: prefs)
        check(n.isEmpty, "同一天不再发晨报")
        (n, _) = NoticePlanner.plan(brief: make(scan: iso(now.addingTimeInterval(-86400 * 2))), state: NoticeState(), now: now, prefs: prefs)
        check(n.isEmpty, "旧扫描不发晨报")
        (n, _) = NoticePlanner.plan(brief: make(scan: today, stale: true), state: NoticeState(), now: now, prefs: prefs)
        check(!n.contains { $0.kind == "morning" }, "stale_scan 不发晨报")
        // 扫描断了：9 点后一天一条，正文用服务端那句整话
        let cal = Calendar.current
        let at9 = cal.date(bySettingHour: 9, minute: 30, second: 0, of: now)!, at8 = cal.date(bySettingHour: 8, minute: 0, second: 0, of: now)!
        let staleB = brief(#"{"ok":true,"scan_at":"2026-12-03T07:31:00+08:00","stale_scan":true,"stale_note":"每天的扫描已经 2 天没跑成","groups":[]}"#)!
        check(staleB.staleNote == "每天的扫描已经 2 天没跑成", "stale_note 解码")
        (n, s) = NoticePlanner.plan(brief: staleB, state: NoticeState(), now: at9, prefs: prefs)
        check(n.count == 1 && n[0].kind == "stale" && n[0].title == "心里有数：简报可能不完整" && n[0].body == "每天的扫描已经 2 天没跑成", "扫描断了 → 9 点后一条提醒，正文是整句说明")
        (n, _) = NoticePlanner.plan(brief: staleB, state: s, now: at9.addingTimeInterval(3600), prefs: prefs)
        check(n.isEmpty, "同一天不重复提醒扫描断了")
        (n, _) = NoticePlanner.plan(brief: staleB, state: NoticeState(), now: at8, prefs: prefs)
        check(n.isEmpty, "9 点前不提醒（07:30 那轮可能还在跑）")
        (n, _) = NoticePlanner.plan(brief: make(scan: today), state: NoticeState(), now: at9, prefs: prefs)
        check(!n.contains { $0.kind == "stale" }, "今天扫过了不提醒")
        (n, _) = NoticePlanner.plan(brief: make(scan: today, need: 0), state: NoticeState(), now: now, prefs: prefs)
        check(n.isEmpty, "0 件需要你时不发晨报")

        var base = NoticeState(); base.morningDay = ISO.dayKey(now)
        // 避开 00:00 / 23:59 这种“不算具体时刻”的边界
        let soon = iso(now.addingTimeInterval(20 * 60)), later = iso(now.addingTimeInterval(3 * 3600))
        let dateOnly = String(ISO.dayKey(now.addingTimeInterval(600)))
        (n, s) = NoticePlanner.plan(brief: make(scan: today, you: [("t1", soon), ("t2", later), ("t3", dateOnly), ("t4", nil)]), state: base, now: now, prefs: prefs)
        let hasClock = ISO.hasClockTime(soon)
        check(n.filter { $0.kind == "due" }.count == (hasClock ? 1 : 0) && n.allSatisfy { $0.id != "due-t2" && $0.id != "due-t3" }, "到点前 30 分钟提醒一次；远的、只有日期的、没 due 的不提醒")
        (n, s) = NoticePlanner.plan(brief: make(scan: today, you: [("t1", soon)]), state: s, now: now.addingTimeInterval(60), prefs: prefs)
        check(n.isEmpty, "同一条只提醒一次")

        // —— 改期：排进朝夕的由朝夕提醒 ——
        let sched = brief(#"""
        {"ok":true,"label":"已排进朝夕：今天 20:00","groups":[{"key":"you","items":[
          {"id":"p1","title":"排了的","when":"已排 今天 20:00","due":"\#(soon)","actions":["done","skip","reschedule"],
           "scheduled":{"date":"\#(ISO.dayKey(now))","time":"20:00","label":"今天 20:00"}},
          {"id":"p2","title":"没排的","when":"今天","due":"\#(soon)","scheduled":null},
          {"id":"p3","title":"坏的","scheduled":{"date":7}}]}]}
        """#)
        let p1 = sched?.group("you").items.first { $0.id == "p1" }
        check(p1?.scheduled?.label == "今天 20:00" && p1?.whenText == "已排 今天 20:00" && p1?.can("reschedule") == true, "scheduled 解码，行尾显示“已排 …”")
        check(sched?.group("you").items.first { $0.id == "p2" }?.scheduled == nil, "scheduled 为 null 当没排")
        check(sched?.group("you").items.count == 3, "scheduled 字段坏了不丢整条")
        check(sched?.label == "已排进朝夕：今天 20:00", "动作回执 label 解码")
        (n, _) = NoticePlanner.plan(brief: sched!, state: base, now: now, prefs: prefs)
        check(!n.contains { $0.id == "due-p1" } && (n.contains { $0.id == "due-p2" } == hasClock), "排进朝夕的不发快到点提醒，没排的照发")

        (n, s) = NoticePlanner.plan(brief: make(scan: today, ai: [("d1", "running"), ("d2", "running"), ("d3", "idle")]), state: base, now: now, prefs: prefs)
        check(n.isEmpty && s.dispatch == ["d1": "running", "d2": "running"], "记下在跑的派单")
        (n, s) = NoticePlanner.plan(brief: make(scan: today, ai: [("d1", "done"), ("d2", "failed"), ("d3", "done")]), state: s, now: now, prefs: prefs)
        check(n.count == 2 && n.contains { $0.title == "AI 做好了：派d1" } && n.contains { $0.title == "AI 没做成：派d2" && $0.body == "没权限" },
              "running→done / failed 各一条；没见过 running 的不发")
        (n, s) = NoticePlanner.plan(brief: make(scan: today, ai: [("d1", "done"), ("d2", "failed")]), state: s, now: now, prefs: prefs)
        check(n.isEmpty, "完成后不重复发")

        let off = NoticePrefs(morning: false, due: false, dispatch: false)
        (n, s) = NoticePlanner.plan(brief: make(scan: today), state: NoticeState(), now: now, prefs: off)
        check(n.isEmpty && s.morningDay == ISO.dayKey(now), "关掉开关不发，但记为已处理（打开后不补发旧的）")

        // —— 状态文件 ——
        if ProcessInfo.processInfo.environment["XLYS_DATA_DIR"] != nil {
            var st = NoticeState(); st.morningDay = "2026-11-23"; st.dueSent = ["a|b"]; st.dispatch = ["x": "running"]
            st.save()
            check(NoticeState.load() == st, "macapp-state.json 写入后读回一致（\(NoticeState.url.path)）")
        } else { print("SKIP 状态文件读写（设 XLYS_DATA_DIR 指向临时目录才跑）") }

        print(fails == 0 ? "全部通过" : "\(fails) 项失败")
        return fails == 0 ? 0 : 1
    }
}
