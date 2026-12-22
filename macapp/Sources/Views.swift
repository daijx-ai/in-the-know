import AppKit
import SwiftUI

// MARK: 颜色：克制，只在需要区分状态的地方上色

extension Color {
    static func dyn(_ light: UInt32, _ dark: UInt32) -> Color {
        func c(_ v: UInt32) -> NSColor {
            NSColor(srgbRed: CGFloat((v >> 16) & 0xff) / 255, green: CGFloat((v >> 8) & 0xff) / 255, blue: CGFloat(v & 0xff) / 255, alpha: 1)
        }
        return Color(nsColor: NSColor(name: nil) { $0.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua ? c(dark) : c(light) })
    }
    static let late = dyn(0xB25A24, 0xE9A06C)      // 过点：赭橙，不用大红
    static let aiTint = dyn(0x3F6C9E, 0x8DB4E2)    // AI 在做
    static let settledTint = dyn(0x4C7B57, 0x93C49D) // 已结掉
    static let fill = Color.primary.opacity(0.055)
    static let fillStrong = Color.primary.opacity(0.09)
}

struct PopoverActions {
    var openFull: () -> Void = {}
    var openTime: () -> Void = {}
    var openSettings: () -> Void = {}
    var quit: () -> Void = {}
}

// MARK: 弹窗

struct PopoverView: View {
    @ObservedObject var store: BriefStore
    var actions = PopoverActions()
    var maxHeight: CGFloat = 640

    var body: some View {
        VStack(spacing: 0) {
            Header(store: store)
            ViewThatFits(in: .vertical) {
                content
                ScrollView(.vertical) { content }.scrollIndicators(.automatic)
            }
            .overlay(alignment: .bottom) { ToastBar(store: store) }
            if let a = store.answer { AnswerCard(store: store, answer: a) }
            Divider().opacity(0.6)
            Footer(store: store, actions: actions)
        }
        .frame(width: 380)
        .frame(maxHeight: maxHeight)
        .animation(.snappy(duration: 0.22), value: store.brief)
        .animation(.snappy(duration: 0.22), value: store.expandedItems)
        .animation(.snappy(duration: 0.22), value: store.openGroups)
        .animation(.snappy(duration: 0.2), value: store.toast)
    }

    @ViewBuilder private var content: some View {
        VStack(alignment: .leading, spacing: 0) {
            if let b = store.brief { BriefBody(store: store, brief: b) }
            else { Placeholder(store: store) }
        }
        .padding(.horizontal, 12)
        .padding(.bottom, 12)
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

struct Header: View {
    @ObservedObject var store: BriefStore
    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let text = store.banner {
                HStack(spacing: 6) {
                    Image(systemName: icon).font(.system(size: 11, weight: .semibold))
                    Text(text).font(.system(size: 11.5, weight: .medium)).fixedSize(horizontal: false, vertical: true)
                }
                .foregroundStyle(Color.late)
                .padding(.horizontal, 9).padding(.vertical, 5)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(RoundedRectangle(cornerRadius: 7, style: .continuous).fill(Color.late.opacity(0.10)))
                .padding(.bottom, 4)
            }
            if let b = store.brief {
                Text(headline(b))
                    .font(.system(size: 15, weight: .semibold))
                    .lineSpacing(2)
                    .fixedSize(horizontal: false, vertical: true)
                    .opacity(store.dimmed ? 0.75 : 1)
                if let fresh = ISO.freshness(b.scanDate) {
                    Text(fresh).font(.system(size: 11)).monospacedDigit().foregroundStyle(.tertiary)
                }
            }
        }
        .padding(.horizontal, 16).padding(.top, 14).padding(.bottom, 12)
        .frame(maxWidth: .infinity, alignment: .leading)
    }
    private var icon: String {
        switch store.conn {
        case .readOnly: return "externaldrive.badge.xmark"
        case .down, .failed: return "bolt.horizontal.circle"
        default: return "clock.arrow.circlepath"
        }
    }
    private func headline(_ b: Brief) -> String {
        if let h = b.headline, !h.isEmpty { return h }
        let to = b.handover.map { "到\($0)前，" } ?? ""
        if b.counts.needYou == 0 { return to + "没有要你动手的事。" }
        return to + "\(b.counts.you) 件要你动手，\(b.counts.say) 件等你一句话。"
    }
}

struct Placeholder: View {
    @ObservedObject var store: BriefStore
    private var failed: Bool { if case .failed = store.conn { return true }; return false }
    var body: some View {
        VStack(spacing: 10) {
            if store.conn == .loading {
                ProgressView().controlSize(.small)
                Text("正在取今天的简报…").font(.system(size: 12)).foregroundStyle(.secondary)
            } else {
                Image(systemName: store.conn == .readOnly ? "externaldrive" : failed ? "exclamationmark.bubble" : "powerplug")
                    .font(.system(size: 22, weight: .light)).foregroundStyle(.tertiary)
                Text(store.conn == .readOnly ? "插上外盘后再看" : failed ? "服务出了点问题，简报没取到" : "服务还没连上")
                    .font(.system(size: 13, weight: .medium))
                if store.conn != .readOnly {
                    Button("再试一次") { Task { await store.load() } }.buttonStyle(Pill())
                }
            }
        }
        .frame(maxWidth: .infinity).padding(.vertical, 34)
    }
}

struct BriefBody: View {
    @ObservedObject var store: BriefStore
    let brief: Brief

    var body: some View {
        let nextID = brief.next?.id
        let main = ["you", "say", "ai"].map { brief.group($0) }.map { g -> BriefGroup in
            var g = g; g.items.removeAll { $0.id == nextID }; return g
        }
        VStack(alignment: .leading, spacing: 14) {
            if let s = brief.studyLine {
                HStack(alignment: .firstTextBaseline, spacing: 7) {
                    Image(systemName: "book.closed").font(.system(size: 11)).foregroundStyle(.tertiary)
                    Text(s).font(.system(size: 12)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                }
                .padding(.horizontal, 6)
            }
            if let n = brief.next { NextCard(store: store, item: n) }
            if brief.sources == [] && brief.allItems.isEmpty { ConnectCard(store: store) }
            else if brief.next == nil && main.allSatisfy({ $0.items.isEmpty }) { AllClear(brief: brief) }
            ForEach(main.filter { !$0.items.isEmpty }) { g in
                VStack(alignment: .leading, spacing: 2) {
                    SectionTitle(title: g.title, count: g.items.count)
                    ForEach(g.items) { ItemRow(store: store, item: $0, group: g.key) }
                }
            }
            if brief.sources != [] || !brief.allItems.isEmpty { QuietGroups(store: store, brief: brief) }
        }
    }
}

/// 刚装好、什么都没接的时候：这里只有一件事可做。
struct ConnectCard: View {
    @ObservedObject var store: BriefStore
    var body: some View {
        VStack(spacing: 8) {
            Image(systemName: "bubble.left.and.text.bubble.right").font(.system(size: 24, weight: .light)).foregroundStyle(Color.aiTint)
            Text("先接上你的微信").font(.system(size: 13.5, weight: .medium))
            Text("Claude Code 会一步步带你接好。之后它每天替你读一遍微信，把要你做的事列在这里。只读，不会替你发消息。")
                .font(.system(size: 12)).foregroundStyle(.secondary).multilineTextAlignment(.center).lineSpacing(2)
                .fixedSize(horizontal: false, vertical: true)
            HStack(spacing: 6) {
                Button("开始接入") { store.connect() }.buttonStyle(Pill(prominent: true))
                Button("复制指令") { store.copyPrompt() }.buttonStyle(Pill()).help("粘贴到你平时用的 Claude Code 里，效果一样")
            }
            .padding(.top, 4)
        }
        .frame(maxWidth: .infinity).padding(.horizontal, 18).padding(.vertical, 20)
    }
}

struct AllClear: View {
    let brief: Brief
    var body: some View {
        VStack(spacing: 6) {
            Image(systemName: "checkmark.circle").font(.system(size: 24, weight: .light)).foregroundStyle(Color.settledTint)
            Text("都清了").font(.system(size: 13.5, weight: .medium))
            Text(brief.handover.map { "到\($0)前没有要你动手的事" } ?? "现在没有要你动手的事")
                .font(.system(size: 12)).foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity).padding(.vertical, 22)
    }
}

struct SectionTitle: View {
    let title: String; let count: Int
    var body: some View {
        HStack(spacing: 5) {
            Text(title).font(.system(size: 11.5, weight: .semibold)).foregroundStyle(.secondary)
            Text("\(count)").font(.system(size: 11.5)).monospacedDigit().foregroundStyle(.tertiary)
        }
        .padding(.horizontal, 6).padding(.bottom, 2)
    }
}

// MARK: 下一步

struct NextCard: View {
    @ObservedObject var store: BriefStore
    let item: Item
    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack(spacing: 5) {
                Text("下一步").font(.system(size: 11, weight: .semibold)).foregroundStyle(.secondary)
                if let w = item.whenText { Text("·").foregroundStyle(.tertiary); When(text: w, overdue: item.overdue, size: 11, planned: item.scheduled != nil) }
                Spacer(minLength: 0)
                if let d = item.dom { Text(d).font(.system(size: 10.5)).foregroundStyle(.tertiary) }
            }
            Text(item.title).font(.system(size: 14.5, weight: .semibold)).fixedSize(horizontal: false, vertical: true)
            if let y = item.you { Text(y).font(.system(size: 12.5)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true) }
            DispatchLine(store: store, item: item)
            if store.expandedItems.contains(item.id) { Details(item: item, store: store) }
            ActionBar(store: store, item: item, primary: true).padding(.top, 4)
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 11, style: .continuous).fill(Color.fill))
        .overlay(RoundedRectangle(cornerRadius: 11, style: .continuous).strokeBorder(Color.primary.opacity(0.06)))
        .contentShape(Rectangle())
        .onTapGesture { if item.did != nil || item.blocked != nil { store.toggleItem(item.id) } }
    }
}

// MARK: 一条

struct ItemRow: View {
    @ObservedObject var store: BriefStore
    let item: Item
    let group: String
    @State private var hover = false

    var expanded: Bool { store.expandedItems.contains(item.id) }
    var settled: Bool { group == "settled" }

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 9) {
            Lead(store: store, item: item, group: group)
            VStack(alignment: .leading, spacing: 2) {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(item.title)
                        .font(.system(size: 13, weight: settled ? .regular : .medium))
                        .foregroundStyle(settled ? .secondary : .primary)
                        .lineLimit(expanded ? nil : 2)
                        .fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 0)
                    if settled {
                        if item.can("reopen") {
                            Button("放回去") { Task { await store.act(item.id, "reopen") } }
                                .buttonStyle(.plain).font(.system(size: 11.5)).foregroundStyle(.secondary)
                                .disabled(store.readOnly || store.busy.contains(item.id))
                        }
                    } else if let w = item.whenText {
                        // 过点组整组都过点了，不再逐条上色，免得一片橙
                        When(text: w, overdue: item.overdue && group != "stale", size: 11.5, planned: item.scheduled != nil)
                    }
                }
                if settled, let e = item.evidence {
                    Text(e).font(.system(size: 11.5)).foregroundStyle(.tertiary).lineLimit(expanded ? nil : 2)
                } else if let y = item.you {
                    Text(y).font(.system(size: 12)).foregroundStyle(.secondary).lineLimit(expanded ? nil : 2)
                }
                DispatchLine(store: store, item: item)
                if group == "ai" && !expanded && item.dispatchStatus == "idle" && item.can("dispatch") {
                    Button { Task { await store.dispatch(item.id) } } label: { Label("交给 AI", systemImage: "sparkle") }
                        .buttonStyle(Pill(small: true, tint: .aiTint)).padding(.top, 3)
                        .disabled(store.readOnly || store.busy.contains(item.id))
                }
                if expanded {
                    Details(item: item, store: store)
                    if !settled { ActionBar(store: store, item: item, primary: false).padding(.top, 5) }
                }
            }
        }
        .padding(.horizontal, 6).padding(.vertical, 6)
        .background(RoundedRectangle(cornerRadius: 8, style: .continuous).fill(expanded ? Color.fill : hover ? Color.primary.opacity(0.035) : .clear))
        .contentShape(Rectangle())
        .onHover { hover = $0 }
        .onTapGesture { store.toggleItem(item.id) }
    }
}

/// 行首：能一键完成的是空心圈（像提醒事项），其余按状态给一个安静的符号。
struct Lead: View {
    @ObservedObject var store: BriefStore
    let item: Item; let group: String
    @State private var hover = false
    var body: some View {
        SwiftUI.Group {
            if group == "settled" {
                Image(systemName: "checkmark.circle.fill").foregroundStyle(Color.settledTint)
            } else if item.can("done") && group != "stale" {
                Button { Task { await store.act(item.id, "done") } } label: {
                    Image(systemName: hover ? "checkmark.circle" : "circle")
                        .foregroundStyle(hover ? Color.accentColor : Color.secondary.opacity(0.7))
                }
                .buttonStyle(.plain).onHover { hover = $0 }
                .disabled(store.readOnly || store.busy.contains(item.id))
                .opacity(store.readOnly ? 0.4 : 1)
                .help("完成")
            } else if group == "stale" {
                Image(systemName: "questionmark.circle").foregroundStyle(.tertiary)
            } else if group == "wait" {
                Image(systemName: "hourglass").foregroundStyle(.tertiary)
            } else {
                Image(systemName: "sparkle").foregroundStyle(Color.aiTint.opacity(0.8))
            }
        }
        .font(.system(size: 14, weight: .regular))
        .frame(width: 16)
    }
}

struct When: View {
    let text: String; let overdue: Bool; var size: CGFloat = 11.5
    var planned = false          // 排进了朝夕：前面加个日历，提醒交给朝夕
    var body: some View {
        HStack(spacing: 3) {
            if planned { Image(systemName: "calendar").font(.system(size: size - 1.5)) }
            Text(overdue ? "过点 · \(text)" : text)
        }
        .font(.system(size: size, weight: overdue ? .medium : .regular)).monospacedDigit()
        .foregroundStyle(overdue ? Color.late : planned ? Color.aiTint : Color.secondary)
        .lineLimit(1).fixedSize()
        .help(planned ? "已排进朝夕，到时由朝夕提醒" : "")
    }
}

struct DispatchLine: View {
    @ObservedObject var store: BriefStore
    let item: Item
    var body: some View {
        switch item.dispatchStatus {
        case "running":
            HStack(spacing: 6) {
                ProgressView().controlSize(.mini).scaleEffect(0.8).frame(width: 12, height: 12)
                Text("AI 在做").font(.system(size: 11.5, weight: .medium))
                if let s = item.dispatch?.started.flatMap(ISO.parse) { Text("\(ISO.clock(s)) 派出").font(.system(size: 11)).foregroundStyle(.tertiary) }
            }
            .foregroundStyle(Color.aiTint).padding(.top, 3)
        case "done":
            HStack(spacing: 6) {
                Image(systemName: "checkmark").font(.system(size: 10, weight: .bold))
                Text("做好了").font(.system(size: 11.5, weight: .medium))
                if item.dispatch?.resultPath != nil {
                    Button("看结果") { store.open(item.dispatch?.resultPath) }.buttonStyle(Pill(small: true, tint: .settledTint))
                }
            }
            .foregroundStyle(Color.settledTint).padding(.top, 3)
        case "failed":
            VStack(alignment: .leading, spacing: 4) {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Image(systemName: "exclamationmark.triangle").font(.system(size: 10, weight: .semibold))
                    Text("AI 没做成：" + (item.dispatch?.error ?? "原因没说")).font(.system(size: 11.5))
                        .fixedSize(horizontal: false, vertical: true)
                }
                .foregroundStyle(Color.late)
                if item.can("dispatch") {
                    Button("再派一次") { Task { await store.dispatch(item.id) } }
                        .buttonStyle(Pill(small: true)).disabled(store.readOnly || store.busy.contains(item.id))
                }
            }
            .padding(.top, 3)
        default: EmptyView()
        }
    }
}

struct Details: View {
    let item: Item
    @ObservedObject var store: BriefStore
    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            if let d = item.did { Line(label: "我已备好", text: d) }
            if let b = item.blocked { Line(label: "我做不了", text: b) }
            if let e = item.evidence, item.you != nil { Line(label: "证据", text: e) }
        }
        .padding(.top, 5)
    }
    struct Line: View {
        let label: String; let text: String
        var body: some View {
            (Text(label + "  ").font(.system(size: 11.5, weight: .semibold)).foregroundColor(.secondary)
             + Text(text).font(.system(size: 12)).foregroundColor(.primary.opacity(0.85)))
                .lineSpacing(2).fixedSize(horizontal: false, vertical: true)
        }
    }
}

// MARK: 动作

struct ActionBar: View {
    @ObservedObject var store: BriefStore
    let item: Item
    let primary: Bool

    var body: some View {
        let off = store.readOnly || store.busy.contains(item.id)
        let ds = item.dispatchStatus
        VStack(alignment: .leading, spacing: 6) {
            Flow(spacing: 6) {
                if item.can("done") { Button("完成") { run("done") }.buttonStyle(Pill(prominent: true)) }
                if item.can("skip") { Button("不用做") { run("skip") }.buttonStyle(Pill()) }
                if item.can("reschedule") { RescheduleMenu(store: store, item: item) }
                else if item.can("tomorrow") { Button("明天再说") { run("tomorrow") }.buttonStyle(Pill()) }   // 旧服务
                if item.can("dispatch") && ds != "running" && ds != "failed" {
                    SplitPill(left: ds == "done" ? "再派一次" : "交给 AI", right: "补一句",
                              onLeft: { Task { await store.dispatch(item.id) } },
                              onRight: { store.note = ""; store.composer = store.composer == item.id ? nil : item.id })
                }
                if item.can("open_artifact"), let a = item.artifact {
                    Button { store.open(a.path) } label: { Label("看草稿", systemImage: "doc.text").labelStyle(.titleAndIcon) }
                        .buttonStyle(Pill()).help(a.name)
                }
                if item.can("reopen") { Button("放回去") { run("reopen") }.buttonStyle(Pill()) }
            }
            .disabled(off)
            if store.composer == item.id { Composer(store: store, item: item) }
            if store.picking == item.id { DateComposer(store: store, item: item).disabled(off) }
        }
    }
    private func run(_ act: String) { Task { await store.act(item.id, act) } }
}

/// 改期 ▾：一次点击就排进朝夕；“选日期…”就地展开原生日期选择。
struct RescheduleMenu: View {
    @ObservedObject var store: BriefStore
    let item: Item
    var body: some View {
        Menu {
            if BriefStore.tonightOpen() { Button("今晚 20:00") { go("tonight") } }
            Button("明天") { go("tomorrow") }
            Button("本周末") { go("weekend") }
            Button("下周一") { go("nextmon") }
            Divider()
            Button("选日期…") { store.startPicking(item.id) }
        } label: {
            Text("改期").font(.system(size: 12, weight: .medium))
        }
        .menuStyle(.borderlessButton)
        .menuIndicator(.visible)
        .fixedSize()
        .padding(.horizontal, 9).padding(.vertical, 4)
        .background(Capsule(style: .continuous).fill(Color.primary.opacity(0.07)))
        .help(store.brief?.chaoxi == false ? "改到哪一天；定了时刻的，到点前 30 分钟提醒" : "排进朝夕的某一天，到时由朝夕提醒")
    }
    private func go(_ when: String) { Task { await store.reschedule(item.id, when) } }
}

struct DateComposer: View {
    @ObservedObject var store: BriefStore
    let item: Item
    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(store.brief?.chaoxi == false ? "改到哪一天" : "排进朝夕哪一天").font(.system(size: 11.5, weight: .semibold)).foregroundStyle(.secondary)
            DatePicker("", selection: $store.pickDate, in: Calendar.current.startOfDay(for: Date())..., displayedComponents: .date)
                .datePickerStyle(.graphical).labelsHidden()
            HStack(spacing: 8) {
                Toggle("定个时刻", isOn: $store.pickTimeOn).toggleStyle(.checkbox).font(.system(size: 12))
                if store.pickTimeOn {
                    DatePicker("", selection: $store.pickTime, displayedComponents: .hourAndMinute)
                        .datePickerStyle(.stepperField).labelsHidden()
                }
                Spacer(minLength: 0)
                Button(store.brief?.chaoxi == false ? "就这天" : "排进朝夕") { Task { await store.rescheduleToPicked(item.id) } }.buttonStyle(Pill(prominent: true))
                Button("算了") { store.picking = nil }.buttonStyle(Pill())
            }
        }
        .padding(8)
        .background(RoundedRectangle(cornerRadius: 8, style: .continuous).fill(Color.fill))
    }
}

struct Composer: View {
    @ObservedObject var store: BriefStore
    let item: Item
    @FocusState private var focused: Bool
    var body: some View {
        HStack(spacing: 6) {
            TextField("补一句给 AI（可不填）", text: $store.note)
                .textFieldStyle(.plain).font(.system(size: 12))
                .focused($focused)
                .onSubmit(send)
                .padding(.horizontal, 8).frame(height: 24)
                .background(RoundedRectangle(cornerRadius: 6, style: .continuous).fill(Color.fill))
            Button("派出去", action: send).buttonStyle(Pill(prominent: true))
            Button("算了") { store.composer = nil }.buttonStyle(Pill())
        }
        .onAppear { focused = true }
    }
    private func send() {
        let n = store.note.trimmingCharacters(in: .whitespacesAndNewlines)
        Task { await store.dispatch(item.id, note: n.isEmpty ? nil : n) }
    }
}

struct Pill: ButtonStyle {
    var prominent = false
    var small = false
    var tint: Color? = nil
    @Environment(\.isEnabled) private var enabled
    func makeBody(configuration: Configuration) -> some View {
        let t = tint ?? (prominent ? Color.accentColor : Color.primary)
        return configuration.label
            .font(.system(size: small ? 11 : 12, weight: .medium))
            .foregroundStyle(prominent || tint != nil ? t : Color.primary.opacity(0.85))
            .padding(.horizontal, small ? 7 : 9).padding(.vertical, small ? 2 : 4)
            .background(Capsule(style: .continuous).fill(t.opacity(configuration.isPressed ? 0.22 : prominent || tint != nil ? 0.13 : 0.07)))
            .opacity(enabled ? 1 : 0.4)
            .contentShape(Capsule())
    }
}

/// [交给 AI | 补一句]：左边一点就派，右边先写一句再派。
struct SplitPill: View {
    let left: String; let right: String
    let onLeft: () -> Void; let onRight: () -> Void
    @Environment(\.isEnabled) private var enabled
    var body: some View {
        HStack(spacing: 0) {
            Button(action: onLeft) { Label(left, systemImage: "sparkle").labelStyle(.titleAndIcon).padding(.leading, 9).padding(.trailing, 7) }
            Rectangle().fill(Color.aiTint.opacity(0.3)).frame(width: 1, height: 12)
            Button(action: onRight) { Text(right).padding(.leading, 7).padding(.trailing, 9) }
        }
        .buttonStyle(.plain)
        .font(.system(size: 12, weight: .medium))
        .foregroundStyle(Color.aiTint)
        .padding(.vertical, 4)
        .background(Capsule(style: .continuous).fill(Color.aiTint.opacity(0.12)))
        .opacity(enabled ? 1 : 0.4)
    }
}

// MARK: 收起的三组

struct QuietGroups: View {
    @ObservedObject var store: BriefStore
    let brief: Brief
    var body: some View {
        let groups = ["wait", "stale", "settled"].map { brief.group($0) }
        VStack(alignment: .leading, spacing: 0) {
            ForEach(Array(groups.enumerated()), id: \.element.key) { i, g in
                if i > 0 { Divider().opacity(0.5).padding(.leading, 31) }
                let open = store.openGroups.contains(g.key)
                Button { store.toggleGroup(g.key) } label: {
                    HStack(spacing: 9) {
                        Image(systemName: icon(g.key)).font(.system(size: 12)).foregroundStyle(.tertiary).frame(width: 16)
                        Text(g.title).font(.system(size: 12.5)).foregroundStyle(g.items.isEmpty ? .tertiary : .secondary)
                        Text("\(g.items.count)").font(.system(size: 12)).monospacedDigit().foregroundStyle(.tertiary)
                        Spacer()
                        if !g.items.isEmpty {
                            Image(systemName: "chevron.right").font(.system(size: 10, weight: .semibold)).foregroundStyle(.tertiary)
                                .rotationEffect(.degrees(open ? 90 : 0))
                        }
                    }
                    .padding(.horizontal, 6).padding(.vertical, 8)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain).disabled(g.items.isEmpty)
                if open && !g.items.isEmpty {
                    VStack(alignment: .leading, spacing: 2) {
                        if g.key == "stale" { StaleBar(store: store, count: g.items.count) }
                        ForEach(g.items) { ItemRow(store: store, item: $0, group: g.key) }
                    }
                    .padding(.bottom, 6)
                }
            }
        }
        .padding(.horizontal, 4)
        .background(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(Color.primary.opacity(0.07)))
    }
    private func icon(_ k: String) -> String { k == "wait" ? "hourglass" : k == "stale" ? "clock.badge.questionmark" : "checkmark.circle" }
}

struct StaleBar: View {
    @ObservedObject var store: BriefStore
    let count: Int
    var body: some View {
        HStack(spacing: 6) {
            if store.confirmStale {
                Text("这 \(count) 件都当作已结掉？").font(.system(size: 12)).foregroundStyle(.secondary)
                Spacer(minLength: 0)
                Button("全部标为不用做") { Task { await store.act(nil, "settle_stale_all") } }.buttonStyle(Pill(tint: .late))
                Button("算了") { store.confirmStale = false }.buttonStyle(Pill())
            } else {
                Text("我核不到它们后来怎样了").font(.system(size: 11.5)).foregroundStyle(.tertiary)
                Spacer(minLength: 0)
                Button("全部标为不用做") { store.confirmStale = true }.buttonStyle(Pill())
            }
        }
        .disabled(store.readOnly || store.busy.contains("settle_stale_all"))
        .padding(.horizontal, 6).padding(.vertical, 4)
    }
}

// MARK: 底部

struct ToastBar: View {
    @ObservedObject var store: BriefStore
    var body: some View {
        if let t = store.toast {
            HStack(spacing: 10) {
                Text(t.text).font(.system(size: 12, weight: .medium))
                    .foregroundStyle(t.isError ? Color.late : Color.primary)
                    .fixedSize(horizontal: false, vertical: true)
                if t.undoable {
                    Text("·").foregroundStyle(.tertiary)
                    Button("撤销") { Task { await store.undo() } }.buttonStyle(.plain)
                        .font(.system(size: 12, weight: .semibold)).foregroundStyle(Color.accentColor)
                }
            }
            .padding(.horizontal, 12).padding(.vertical, 7)
            .background(Capsule(style: .continuous).fill(.regularMaterial).shadow(color: .black.opacity(0.12), radius: 6, y: 2))
            .padding(.bottom, 10).padding(.horizontal, 16)
            .transition(.move(edge: .bottom).combined(with: .opacity))
        }
    }
}

struct AnswerCard: View {
    @ObservedObject var store: BriefStore
    let answer: AskResult
    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            VStack(alignment: .leading, spacing: 3) {
                Text("“\(answer.q)”").font(.system(size: 11)).foregroundStyle(.tertiary).lineLimit(1)
                Text(answer.say).font(.system(size: 12.5))
                    .foregroundStyle(answer.state == "error" ? Color.late : answer.state == "missed" ? Color.late : Color.primary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 0)
            Button { store.answer = nil } label: { Image(systemName: "xmark").font(.system(size: 9, weight: .bold)) }
                .buttonStyle(.plain).foregroundStyle(.tertiary)
        }
        .padding(10)
        .background(RoundedRectangle(cornerRadius: 9, style: .continuous).fill(Color.fill))
        .padding(.horizontal, 12).padding(.bottom, 10)
    }
}

struct Footer: View {
    @ObservedObject var store: BriefStore
    let actions: PopoverActions
    var body: some View {
        HStack(spacing: 4) {
            HStack(spacing: 6) {
                Image(systemName: "magnifyingglass").font(.system(size: 11)).foregroundStyle(.tertiary)
                TextField("问一句：某件事在不在？", text: $store.question)
                    .textFieldStyle(.plain).font(.system(size: 12.5))
                    .onSubmit { Task { await store.ask() } }
                    .disabled(store.readOnly)
                if store.asking { ProgressView().controlSize(.mini).scaleEffect(0.8).frame(width: 12, height: 12) }
            }
            .padding(.horizontal, 9).frame(height: 28)
            .background(RoundedRectangle(cornerRadius: 8, style: .continuous).fill(Color.fill))
            .padding(.trailing, 4)
            IconButton(name: "arrow.clockwise", help: store.refreshing ? "正在重扫…" : "重扫一次", spinning: store.refreshing) {
                Task { await store.refresh() }
            }
            IconButton(name: "macwindow", help: "打开完整视图", action: actions.openFull).disabled(store.readOnly)
            IconButton(name: "clock", help: "时间去哪了", action: actions.openTime).disabled(store.readOnly)
            IconButton(name: "gearshape", help: "设置", action: actions.openSettings)
            IconButton(name: "power", help: "退出心里有数", action: actions.quit)
        }
        .padding(.horizontal, 12).padding(.vertical, 10)
    }
}

struct IconButton: View {
    let name: String; let help: String
    var spinning = false
    let action: () -> Void
    @State private var hover = false
    @Environment(\.isEnabled) private var enabled
    var body: some View {
        Button(action: action) {
            Image(systemName: name).font(.system(size: 12.5, weight: .medium))
                .rotationEffect(.degrees(spinning ? 360 : 0))
                .animation(spinning ? .linear(duration: 1).repeatForever(autoreverses: false) : .default, value: spinning)
                .frame(width: 26, height: 26)
                .background(RoundedRectangle(cornerRadius: 7, style: .continuous).fill(hover ? Color.fillStrong : .clear))
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .foregroundStyle(.secondary)
        .opacity(enabled ? 1 : 0.4)
        .onHover { hover = $0 }
        .help(help)
    }
}

// MARK: 换行排布（动作按钮放不下一行时折到下一行）

struct Flow: Layout {
    var spacing: CGFloat = 6
    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let maxW = proposal.width ?? .infinity
        var x: CGFloat = 0, y: CGFloat = 0, row: CGFloat = 0, w: CGFloat = 0
        for s in subviews {
            let z = s.sizeThatFits(.unspecified)
            if x > 0 && x + z.width > maxW { y += row + spacing; x = 0; row = 0 }
            x += z.width + spacing; row = max(row, z.height); w = max(w, x - spacing)
        }
        return CGSize(width: proposal.width ?? w, height: y + row)
    }
    func placeSubviews(in b: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        var x = b.minX, y = b.minY, row: CGFloat = 0
        for s in subviews {
            let z = s.sizeThatFits(.unspecified)
            if x > b.minX && x + z.width > b.maxX { y += row + spacing; x = b.minX; row = 0 }
            s.place(at: CGPoint(x: x, y: y), proposal: ProposedViewSize(z))
            x += z.width + spacing; row = max(row, z.height)
        }
    }
}
