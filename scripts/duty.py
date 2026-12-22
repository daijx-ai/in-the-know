"""心里有数 · 值班简报。

不回答“一共有多少件”，回答“到什么时候之前，除了哪几件，其他都不用想”。
输入：ledger.json + state.json（同 app.py）+ duty-notes.json（AI 值班时写的：合并、已推进到哪、刚看到的）。
输出：build_duty() 给页面；render_text() 给早上那条文字消息（分组同 scripts/brief.py）；ask() 给“脑子里冒出一件事”。

用法：python3 scripts/duty.py          打印并存一份到 $DATA/duty/<日期>.txt
"""
from __future__ import annotations

import datetime as dt
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import app  # noqa: E402
import notes_check  # noqa: E402
import xlys  # noqa: E402

STALE_DAYS = 3
BRIEF_AT = dt.time(7, 30)          # 每天交接的时刻：安心线默认画到下一次交接
NOTES_FRESH_HOURS = 36             # AI 值班记录超过这个时长，“已推进”不再展示（合并关系保留）
SHELF_MAX = 3
ROOM_COLOR = {"学校": "school", "实习": "work", "学习": "learn", "个人": "self", "AI": "ai"}
WEEK = "一二三四五六日"
_HM = re.compile(r"(?<!\d)([01]?\d|2[0-4])[:：]([0-5]\d)(?!\d)")
_CUE = re.compile(r"前|截止|截至|开始|报名到|交|填|考试|上午|中午|下午|晚上")
_DIAN = re.compile(r"(上午|中午|下午|晚上|晚)?\s*(\d{1,2})\s*点(半)?")


def load_notes() -> dict:
    n = xlys.read_json(xlys.path("duty-notes.json")) or {}
    n.setdefault("bundles", [])
    n["advance"] = {iid: notes_check.recording_view(a) for iid, a in (n.get("advance") or {}).items()}
    for a in n["advance"].values():
        recording = a.get("recording")
        if recording is not None and not (isinstance(recording, dict) and notes_check.recording_confirmed(recording)):
            # 摘要即使没有 settle，也不能把“你只需”中的建议当成承诺。
            a.update(actor="say", you="录音里的说法还未确认，请核对是否采纳。")
    n.setdefault("fresh", [])
    return n


def clock_from(text: str) -> str | None:
    """从“11/11 12:00 填共享文档”“晚上12点前”里取一个时刻；取不到返回 None。

    只认带截止/开始语气的那一小句，避免把“03:23 群友说的”这种叙述里的时间当成截止。
    """
    for clause in re.split(r"[；;，,。]", text or ""):
        if not _CUE.search(clause):
            continue
        m = _HM.search(clause)
        if m:
            return f"{int(m.group(1)):02d}:{m.group(2)}"
        m = _DIAN.search(clause)
        if m:
            h = int(m.group(2))
            if m.group(1) in ("下午", "晚上", "晚") and h <= 12:
                h += 12
            if h <= 24:
                return f"{h:02d}:{'30' if m.group(3) else '00'}"
    return None


def moment(date: str | None, clock: str | None) -> dt.datetime | None:
    """这件事“需要你”的最晚时刻。只有日期时按当天 23:59 算。"""
    if not date:
        return None
    d = dt.date.fromisoformat(date)
    if not clock:
        return dt.datetime.combine(d, dt.time(23, 59), xlys.TZ)
    h, m = (int(x) for x in clock.split(":"))
    if h == 24:
        return dt.datetime.combine(d, dt.time(23, 59), xlys.TZ)
    return dt.datetime.combine(d, dt.time(h, m), xlys.TZ)


def passed(at: dt.datetime | None, clock: str | None, now: dt.datetime) -> bool:
    """只有日期时，23:59 只用于排序，到次日才算已过期。"""
    return bool(at and (at < now if clock and clock != "24:00" else at.date() < now.date()))


def when_label(t: dt.datetime | None, clock: str | None, now: dt.datetime) -> str:
    if not t:
        return "没定日期"
    n = (t.date() - now.date()).days
    day = {0: "今天", 1: "明天", 2: "后天"}.get(n)
    if day is None:
        day = f"周{WEEK[t.weekday()]}" if 0 < n < 7 else f"{t.month}/{t.day}"
    return f"{day} {clock}" if clock else day


def next_handover(now: dt.datetime) -> dt.datetime:
    """安心线画到明早交接。凌晨也按“今天这一整天”算，不把当天要交的事藏到线后面。"""
    return dt.datetime.combine(now.date() + dt.timedelta(days=1), BRIEF_AT, xlys.TZ)


# ---------------------------------------------------------------- 组装
def _date_of(it: dict, st: dict) -> str | None:
    return (st["sched"].get(it["id"]) or {}).get("date") or st["dues"].get(it["id"]) or it.get("due")


SEPARATE_DAYS = 3   # 同 merge.find_dup：日期相差超过这么多天，不当同一件事


def _bundle_keep(bd: dict, a: dict | None, members: list, items: dict, st: dict, led: dict) -> set | None:
    """一组里还该合在一起显示的成员；None = 整组照旧。

    1. 有了结时只留证据覆盖到的成员（settle.covered）；
    2. 没有新的了结、但组里已有成员被自动了结过（值班记录过了 36 小时、下一轮扫描重写也一样）时，只留今天刚结的；
       他手动勾掉其中一条不算，其余照旧合在组里；
    3. 不管有没有了结，自己的截止（含原文明确写的“延到 X”）比组日期晚 3 天以上的成员都单列，
       不被组的标题和较早的日期盖住、提前进“过点待确认”。"""
    import settle  # noqa: PLC0415  settle 依赖本模块，按需引入
    bids = [i for i in bd.get("ids", []) if i in items]
    group = [{"id": i, "title": items[i].get("title") or "", "note": items[i].get("due_note") or "",
              "date": _date_of(items[i], st)} for i in bids]
    dates = {g["date"] for g in group if g["date"]}
    ref = bd.get("due") or (next(iter(dates)) if len(dates) == 1 else None)
    keep = settle.covered(a, members, group, ref)
    if keep is None and any(i in st["auto"] and app.is_done(items[i], st, led)[0] for i in bids):
        keep = {m["id"] for m in members if m["done"]}
    shown = settle._iso(bd.get("due") or min(dates, default=None))
    if shown:
        edge = (shown + dt.timedelta(days=SEPARATE_DAYS)).isoformat()
        later = {m["id"] for m in members if (_own_date(m, items[m["id"]], st) or "") > edge}
        if later:
            keep = (keep if keep is not None else {m["id"] for m in members}) - later
    return keep


def _own_date(m: dict, it: dict, st: dict) -> str | None:
    """成员自己的日期：他改过的为准；否则原文明确写了“延到 X”（只有一个、晚于总账日期）按 X，只影响显示。"""
    import settle  # noqa: PLC0415
    if it["id"] in st["dues"] or (st["sched"].get(it["id"]) or {}).get("date"):
        return m["date"]
    return settle.text_deadline(f"{it.get('title') or ''}\n{it.get('due_note') or ''}", m["date"]) or m["date"]


def _entries(led: dict, st: dict, notes: dict, now: dt.datetime) -> tuple[list, list, dict]:
    """返回 (要管的事, 待读, 计数)。同一件事只出现一次：被合并的成员不再单列。"""
    items = app.all_items(led, st)
    gen = xlys.recorded_time(notes.get("generated"), now)
    adv_ok = bool(gen and (now - gen) <= dt.timedelta(hours=NOTES_FRESH_HOURS))
    advance = notes.get("advance", {}) if adv_ok else {}
    counts = {"done": 0, "skip": 0, "dropped": 0, "folded": 0, "claims_undated": 0, "expired_reads": 0}
    live, reads = {}, []
    for it in items.values():
        iid = it["id"]
        done = False
        is_done, done_at = app.is_done(it, st, led)
        if is_done:
            counts["done"] += 1
            when = xlys.parse_time(done_at)
            if not (when and when.date() == now.date()):
                continue
            done = True   # 今天在这里勾掉的：留在原地划掉，不算“需要你”
        if iid in st["skip"]:
            counts["skip"] += 1
            continue
        if iid in st["dropped"]:
            counts["dropped"] += 1
            continue
        b = app.item_bucket(it, st)[0]
        if b.startswith("fold"):
            counts["folded"] += 1
            continue
        sc = st["sched"].get(iid) or {}
        date = _date_of(it, st)
        cx = it.get("chaoxi") or {}
        clock = (sc.get("time") if sc.get("date") else (cx.get("time") if cx.get("date") == date else None)
                 or (advance.get(iid) or {}).get("time") or clock_from(f"{it.get('due_note') or ''} {it.get('title') or ''}"))
        e = {"id": iid, "ids": [iid], "title": it["title"], "dom": it.get("dom") or "个人", "type": it["type"],
             "date": date, "clock": clock if date else None, "note": it.get("due_note") or "",
             "change": it.get("change"), "src": app.SRC_SHORT.get(it.get("source"), it.get("source") or ""),
             "ref": it.get("rec") or it.get("source_ref") or "", "quote": it.get("quote") or "",
             "claim": b == "tray", "whose": it.get("whose"), "advance": advance.get(iid), "kind": "read" if b == "read" else "thing",
             "work_next": it.get("work_next") if it.get("dom") == "实习" and b == "ledger" else None,
             "planned": bool(sc.get("date")), "done": done}
        if e["work_next"] and not e["advance"]:
            e["advance"] = {"actor": "ai", "did": it.get("due_note"), "you": e["work_next"], "settle": None}
        live[iid] = e

    # 合并：AI 判断“其实是同一件事”的几条，收成一件；日期取 bundle 给的，否则取成员里最早的
    for bd in notes.get("bundles", []):
        members = [live[i] for i in bd.get("ids", []) if i in live]
        if not members or any(m["kind"] == "read" for m in members):
            continue
        keep = _bundle_keep(bd, advance.get(bd["id"]), members, items, st, led)
        whole = keep is None or all(m["id"] in keep for m in members)
        if not whole:   # 证据没覆盖到、或组里别的已经结掉时，其余成员各自单列
            for m in members:
                if m["id"] not in keep:
                    m["date"] = _own_date(m, items[m["id"]], st)
            members = [m for m in members if m["id"] in keep]
            if not members:
                continue
        dated = sorted((m for m in members if m["date"]), key=lambda m: (m["date"], m["clock"] or "99"))
        # 他自己改过日期（例如“明天再说”）：成员都改过就以他改的为准，不被 AI 写的 due 盖回去
        mine = [st["dues"][m["id"]] for m in members if m["id"] in st["dues"]]
        date = (min(mine) if len(mine) == len(members) else None) or bd.get("due") or (dated[0]["date"] if dated else None)
        clock = bd.get("time") or (dated[0]["clock"] if dated else None)
        e = {"id": bd["id"], "ids": [m["id"] for m in members],
             "title": (bd.get("title") if whole else None) or " + ".join(m["title"] for m in members),
             "dom": bd.get("dom") or members[0]["dom"], "type": "due" if date else members[0]["type"],
             "date": date, "clock": clock if date else None, "note": bd.get("basis") or "",
             "change": next((m["change"] for m in members if m["change"]), None), "src": " + ".join(sorted({m["src"] for m in members})),
             "ref": bd.get("basis") or members[0]["ref"], "quote": "", "claim": all(m["claim"] for m in members),
             "whose": None, "advance": advance.get(bd["id"]), "kind": "thing", "planned": any(m["planned"] for m in members),
             "done": all(m["done"] for m in members),
             "work_next": next((m["work_next"] for m in members if m.get("work_next")), None),
             "parts": [m["title"] for m in members]}
        for m in members:
            live.pop(m["id"], None)
        live[e["id"]] = e

    things = []
    for e in live.values():
        for iid in e["ids"]:
            note = app.schedule_note(iid, st, led, now.date().isoformat())
            if note and not e["done"]:
                e["schedule_note"] = note
                e["note"] = note
                break
        e["at"] = moment(e["date"], e["clock"])
        e["when"] = when_label(e["at"], e["clock"], now)
        if e["kind"] == "read":
            if passed(e["at"], e["clock"], now) and not e["done"]:
                counts["expired_reads"] += 1   # 待读过了窗口就撤下，不积压
                continue
            reads.append(e)
            continue
        if e["claim"]:
            if e["whose"] == "past" and (not e["at"] or passed(e["at"], e["clock"], now)):
                counts["folded"] += 1
                continue
            if not e["at"] and not e["done"]:
                counts["claims_undated"] += 1
        things.append(e)
    return things, reads, counts


def _pub(e: dict) -> dict:
    out = {k: v for k, v in e.items() if k not in ("at", "whose", "kind", "planned")}
    out["at"] = xlys.iso(e["at"]) if e.get("at") else None
    return out


RESCAN = "点菜单栏心里有数里的 ↻（重扫一次）补跑，大约 15 到 30 分钟。"   # 提示里有这句，↻ 才会连 AI 扫描一起跑


def wants_rescan(warning: str | None, sources: list, cfg: dict, now: dt.datetime) -> bool:
    """↻ 这次要不要连每天的 AI 扫描一起跑：提示里叫他点了；微信上次彻底没读到（他多半刚修好）；
    或者他只接了要靠 AI 读的来源，只重读本机来源等于什么都没读（一小时内刚扫过就不重复）。"""
    if not cfg.get("automation_id"):
        return False
    wechat = next((s for s in sources if s["id"] == "wechat"), {})
    if RESCAN in (warning or "") or (wechat.get("scan_failed") and not wechat.get("visible_at")):
        return True
    if any(cfg["sources"].get(s) for s in app.LOCAL_SOURCES) or not cfg["sources"].get("wechat"):
        return False
    last = max((t for r in xlys.read_jsonl(xlys.path("scanlog.jsonl")) if r.get("source") == "wechat"
                and (t := xlys.recorded_time(r.get("finished"), now))), default=None)
    return not last or now - last > dt.timedelta(hours=1)


def stale_scan_note(gen: dt.datetime | None, now: dt.datetime, sources: list, automated: bool) -> str | None:
    """分别核对简报、微信和录音；只在有缺口时合并提示。"""
    wechat = next((s for s in sources if s["id"] == "wechat" and s["state"] in ("warn", "fail")), None)
    minutes = next((s.get("warning") for s in sources if s["id"] == "minutes"), None)
    if not wechat and not minutes and (not automated or (gen and gen.date() == now.date())):
        return None
    if gen:
        g = gen.astimezone(xlys.TZ)
        days = (now.date() - g.date()).days
        last = ("今天" if days == 0 else "昨天" if days == 1 else f"{g.month}/{g.day}") + g.strftime(" %H:%M")
        head = f"简报上次生成于{last}。"
    else:
        head = "还没有简报生成记录。"
    if automated and (not gen or gen.date() != now.date()):
        head += "今天的简报还没更新。"
    if minutes:
        head += minutes
    if wechat:
        visible = xlys.recorded_time(wechat.get("visible_at"), now)
        if visible:
            head += f"微信仅部分可读，最新可见消息是 {visible.month}/{visible.day} {visible:%H:%M}，仍可能漏掉新安排。"
        else:
            head += wechat["note"] + "下面可能漏了新的事。"
            if automated and wechat.get("scan_failed"):
                head += "解决后点菜单栏里的 ↻ 重读。"
    if not automated or (wechat and not wechat["can_rescan"]) or (minutes and gen and gen.date() == now.date()):
        return head
    why, do = "", RESCAN
    mark = xlys.path("scan-running")   # 扫描第 0 步建、最后一步删；留了一小时以上 = 上一轮半路断了
    pre = xlys.read_json(xlys.path("scan-precheck.json")) or {}   # scripts/scan_needed.py 每次到点检查时写
    pre_at = xlys.recorded_time(pre.get("at"), now)
    if mark.exists() and now.timestamp() - mark.stat().st_mtime >= 3600:
        why = "上一轮扫描开始后没跑完，可能卡住了。"
    elif pre.get("code") == 2 and pre_at and pre_at.date() == now.date() and (not gen or gen < pre_at):
        why = f"今天 {pre_at.astimezone(xlys.TZ):%H:%M} 到点检查时连不上模型服务，没有启动。"
        do = "等网络好了，" + do
    return head + why + do


def last_motion(ids: list, items: dict) -> dt.datetime | None:
    """这件事最近一次“有新动静”：新进总账、来源里新出现一处说法、截止或变更改了。

    不看 last_seen：本机文件和朝夕每轮都会被重新看到，那不算动静。
    """
    ts = []
    for i in ids:
        it = items.get(i) or {}
        ts.append(it.get("first_seen"))
        ts += [r.get("first_seen") for r in it.get("refs") or []]
        ts += [h.get("at") for h in it.get("history") or []]
    ts = [t for t in (xlys.parse_time(x) for x in ts if x) if t]
    return max(ts) if ts else None


def is_stale(e: dict, items: dict, now: dt.datetime) -> bool:
    at = xlys.parse_time(e.get("at"))
    if not at or at >= now - dt.timedelta(days=STALE_DAYS):
        return False
    m = last_motion(e.get("ids") or [e["id"]], items)
    return not (m and m >= now - dt.timedelta(days=STALE_DAYS))


def build_duty(*, led: dict | None = None, st: dict | None = None) -> dict:
    cfg = xlys.load_config()
    led = app.load_ledger() if led is None else led
    st = app.load_state() if st is None else st
    notes = load_notes()
    now = xlys.now()
    horizon = next_handover(now)
    things, reads, counts = _entries(led, st, notes, now)

    need, later, loose, claims, backlog = [], [], [], [], []
    items = app.all_items(led, st)
    for e in things:
        if e["at"] is None:
            (claims if e["claim"] else loose).append(e)
        elif e["at"] <= horizon:
            e["overdue"] = passed(e["at"], e["clock"], now) and not e["done"]
            if not e["done"] and is_stale(_pub(e), items, now):
                e["backlog"] = True
                backlog.append(e)
            else:
                need.append(e)
        else:
            later.append(e)
    need.sort(key=lambda e: e["at"])
    later.sort(key=lambda e: e["at"])
    backlog.sort(key=lambda e: e["at"], reverse=True)
    loose.sort(key=lambda e: items.get(e["id"], {}).get("first_seen") or "", reverse=True)
    loose.sort(key=lambda e: (not bool(e.get("work_next")), items.get(e["id"], {}).get("work_order", 99)))

    # AI 值班时刚看到、还没进总账的
    fresh = []
    gen = xlys.recorded_time(notes.get("generated"), now)
    notes_live = bool(gen and (now - gen) <= dt.timedelta(hours=NOTES_FRESH_HOURS))
    # 和总账里任何一件（包括已经划掉、说过不用做的）对得上，就不再摆出来
    known = [it["title"] for it in app.all_items(led, st).values()]
    for i, f in enumerate(notes.get("fresh", []) if notes_live else []):
        if (f.get("type") or "").startswith("read_") or xlys.invitation({"source": "wechat", **f}):
            continue
        if any(xlys.similar(f.get("title") or "", t) >= 0.5 for t in known):
            continue
        at = moment(f.get("due"), f.get("time"))
        if passed(at, f.get("time"), now):
            continue   # 已经过去的“刚看到”不再提
        fresh.append({"id": f"F{i}", "title": f.get("title"), "dom": f.get("dom") or "学校", "when": when_label(at, f.get("time"), now),
                      "at": xlys.iso(at) if at else None, "clock": f.get("time"),
                      "ref": f.get("source_ref") or "", "quote": f.get("quote") or "", "urgent": bool(at and at <= horizon)})

    rooms = []
    for dom in xlys.DOMS:
        mine_now = [e for e in need if e["dom"] == dom and not e["done"]]
        mine_done = [e for e in need if e["dom"] == dom and e["done"]]
        mine_later = [e for e in later if e["dom"] == dom]
        mine_loose = [e for e in loose if e["dom"] == dom]
        mine_claims = [e for e in claims if e["dom"] == dom]
        work = sum(bool(e.get("work_next")) and not e["done"] for e in mine_loose)
        nxt = next((e for e in mine_later if not e["done"]), None)
        if mine_now:
            status = f"今天有 {len(mine_now)} 件要你"
        elif work:
            status = f"{work} 件公司分工在推进"
        elif nxt:
            status = f"{nxt['when']}之前不用管"
        elif any(not e["done"] for e in mine_loose + mine_claims):
            status = "没有定了日期的事"
        else:
            status = "空的"
        rooms.append({"dom": dom, "color": ROOM_COLOR[dom], "status": status, "quiet": not mine_now,
                      "now": [_pub(e) for e in mine_now], "done_now": [_pub(e) for e in mine_done], "next": _pub(nxt) if nxt else None,
                      "later": [_pub(e) for e in mine_later], "loose": [_pub(e) for e in mine_loose],
                      "claims": [_pub(e) for e in mine_claims],
                      "open": sum(1 for e in mine_now + mine_later + mine_loose if not e["done"])})

    shelf_pool = reads
    shelf_pool.sort(key=lambda r: (r["at"] is None, r["at"] or now, r["type"] != "read_opp"))
    shelf = shelf_pool[:SHELF_MAX]

    sources = xlys.source_status(xlys.read_jsonl(xlys.path("scanlog.jsonl")), cfg, now, led)
    warning = stale_scan_note(gen, now, sources, bool(cfg.get("automation_id")))
    gaps = []
    for s in sources:
        if s["state"] == "off":
            gaps.append(f"{s['name']}没接入")
        elif s["id"] == "wechat":
            if s["state"] != "ok":
                gaps.append("微信只读到部分消息" if s.get("visible_at") else "微信读取情况待核实")
        elif s["id"] == "xxt" and s["state"] in ("warn", "fail"):
            gaps.append("学习通需要重新登录" if "登录学习通" in s.get("note", "") else "学习通列表未读全")
        elif s["id"] == "minutes" and s.get("warning"):
            continue   # 已在顶部展示
        elif s["state"] == "fail":
            gaps.append(f"{s['name']}这次没读到")
        elif s["state"] == "warn":
            gaps.append(f"{s['name']}的记录待核实")
    # 按实际经过的时间排序，跨年时不能按月日字符串排序。失败不算成功读取。
    usable = [s for s in sources if s["state"] in ("ok", "warn") and s.get("age_hours") is not None]
    first = max(usable, key=lambda s: s["age_hours"], default=None)
    last = (xlys.fmt_mdhm(first["coverage_at"]) if first and first.get("coverage_at")
            else first["scanned"] if first else "未知")
    limit = {"wechat": 12, "minutes": 24}
    stale = [{"id": s["id"], "name": s["name"].split("（")[0], "hours": round(s["age_hours"])}
             for s in usable if s["id"] in limit and s["age_hours"] > limit[s["id"]]]
    notes_label = None
    if notes_live and gen.date() != now.date():
        notes_label = ("昨天" if (now.date() - gen.date()).days == 1 else f"{gen.month}/{gen.day}") + gen.strftime(" %H:%M")

    # 交接当天就到点的：不算“现在要你”，但要准备的话得今天动手，所以单独说出来
    # （明天的复习块不用今天操心，到明天再摆出来）
    soon = [e for e in later if e["at"].date() == horizon.date() and items.get(e["id"], {}).get("source") != "study"]
    n = sum(1 for e in need if not e["done"])
    n_soon = sum(1 for e in soon if not e["done"])
    hl = when_label(horizon, horizon.strftime("%H:%M"), now)
    day = when_label(horizon, None, now)
    tail = f"{day}到点的还有 {n_soon} 件，要准备的话今天动手。" if n_soon else ""
    scope = "已收录的事项里，" if warning or gaps else ""
    if n == 0:
        line = f"{scope}到{hl} 前，没有必须由你处理的事。" + tail
    elif scope:
        line = f"{scope}到{hl} 前有 {n} 件需要你。" + tail
    else:
        line = f"到{hl} 前，只有这 {n} 件需要你，其他都不用想。" + tail
    return {"now": xlys.iso(now), "horizon": xlys.iso(horizon), "line": line, "need": [_pub(e) for e in need], "soon": [_pub(e) for e in soon],
            "backlog": [_pub(e) for e in backlog], "need_n": n, "fresh": fresh, "rooms": rooms, "shelf": [_pub(r) for r in shelf], "shelf_more": len(shelf_pool) - len(shelf),
            "shelf_rest": [_pub(r) for r in shelf_pool[SHELF_MAX:]],
            "loose_total": sum(not e["done"] for e in loose), "claims_total": counts["claims_undated"],
            "counts": counts, "gaps": gaps, "scanned": last,
            "stale": stale, "notes_label": notes_label,
            "sources": sources, "notes_at": xlys.iso(gen) if gen else None, "stale_note": warning, "rescan": wants_rescan(warning, sources, cfg, now),
            "work_name": xlys.dom_name("实习", cfg), "undo": len(app.load_undo())}


# ---------------------------------------------------------------- 文字版
def _advance_lines(e: dict, indent: str = "   ") -> list:
    out = []
    if e.get("did"):
        out.append(f"{indent}我已经：{e['did']}")
    if e.get("you"):
        out.append(f"{indent}你只需：{e['you']}")
    if e.get("blocked"):
        out.append(f"{indent}我做不了：{e['blocked']}")
    if e.get("artifact"):
        out.append(f"{indent}草稿：{e['artifact']['path']}")
    return out


def render_text(d: dict | None = None, b: dict | None = None) -> str:
    """早上那条文字消息（消息机器人和其他 Agent 读 $DATA/duty/<日期>.txt）。和 /api/brief 同一套分组。"""
    import brief  # noqa: PLC0415  brief 依赖本模块，延迟导入
    d = d or build_duty()
    b = b or brief.from_duty(d, write_latest=False)
    out = [b["headline"].replace("。", "。\n", 1).strip() if b["headline"].count("。") > 1 else b["headline"], ""]
    stale = [x for x in d.get("stale", []) if x["id"] != "wechat" and not b.get("stale_note")]
    if stale:
        out[1:1] = ["（" + "、".join(f"{x['name']}是 {x['hours']} 小时前读的" for x in stale) + "。）"]
    if b.get("stale_scan"):
        out.append(b["stale_note"])
        out.append("")
    elif d.get("notes_label"):
        out.append(f"下面“我已经 / 你只需”是{d['notes_label']}备的，里面说的今天、明天以那天为准。")
        out.append("")
    g = {x["key"]: x for x in b["groups"]}
    for key in ("you", "say", "ai"):
        rows = g[key]["items"]
        if not rows:
            continue
        out.append(f"{g[key]['title']}（{len(rows)}）：")
        for i, e in enumerate(rows, 1):
            tag = "已过点 · " if e.get("overdue") else ""
            run = {"running": "（AI 正在做）", "done": "（AI 做完了，草稿待看）", "failed": "（上次交给 AI 没成）"}.get((e.get("dispatch") or {}).get("status"), "")
            out.append(f"{i}. {tag}{e['when']} · {e['dom']} · {e['title']}{run}")
            out += _advance_lines(e)
        out.append("")
    summary = {"wait": "现在不需要你做什么，有回音我会说。",
               "stale": "过点 3 天以上、我没查到办完的证据、也没有新动静。页面上可以一次划掉。",
               "settled": "我查到了办完的证据，替你结掉了；7 天内可以逐条撤回。"}
    for key in ("wait", "stale", "settled"):
        rows = g[key]["items"]
        if not rows:
            continue
        out.append(f"{g[key]['title']}（{len(rows)}）：{summary[key]}")
        out += [f"· {e['when']} · {e['title']}" for e in rows]
        out.append("")
    urgent = [f for f in d["fresh"] if f["urgent"]]
    if urgent:
        out += ["值班时刚看到（还没进总账）："] + [f"· {f['when']} · {f['title']}" for f in urgent] + [""]
    out += ["其他几块，最早什么时候需要你："]
    for r in d["rooms"]:
        if r["next"]:
            tail = f"{r['next']['when']} · {r['next']['title']}"
        else:
            tail = "没有其他定了日期的事"
        loose = sum(not e["done"] for e in r["loose"])
        claims = sum(not e["done"] for e in r["claims"])
        undated = ([f"{loose} 件还没定日期"] if loose else []) + ([f"{claims} 件待认领（没定日期）"] if claims else [])
        if undated:
            tail = "，".join(([tail] if r["next"] else []) + undated)
        out.append(f"· {r['dom']}：{tail}")
    shelf = [r for r in d["shelf"] if not r["done"]]
    if shelf:
        out += ["", "值得你亲自读："] + [f"· {r['title']}" for r in shelf]
    if d["gaps"]:
        out += ["", "前提：" + "；".join(d["gaps"]) + "。"]
    return "\n".join(out)


# ---------------------------------------------------------------- 随口问
def _closed_note(it: dict, st: dict, led: dict) -> str:
    """用成员本身的状态判断。当天划掉的成员仍可能出现在未完成的合并件里。"""
    iid = it["id"]
    if app.is_done(it, st, led)[0]:
        if iid in st["done"]:
            return "已完成。"
        if iid in st["auto"]:
            return "已自动了结。" if st["auto"][iid].get("kind") != "done" else "已自动了结，记录为已完成。"
        if app.scheduled_completion(iid, st, led) is True or it.get("source") == "chaoxi":
            return "朝夕里已勾选完成。"
        return "来源已了结。"
    if iid in st["skip"]:
        return f"已略过（{st['skip'][iid]['why']}）。"
    if iid in st["dropped"]:
        return f"已放下，{st['dropped'][iid]['cond']}。"
    return ""


def _find_entry(iid: str, d: dict) -> dict | None:
    for e in d["need"] + d.get("backlog", []) + d["shelf"] + d["shelf_rest"]:
        if iid in e["ids"]:
            return e
    for room in d["rooms"]:
        for e in room["later"] + room["loose"] + room["claims"]:
            if iid in e["ids"]:
                return e
    return None


def _entry_note(e: dict, st: dict) -> str:
    when = e["when"] if e["date"] else "还没定日期"
    if e["claim"]:
        return f"{when}。还不确定是不是你的，等你认领。"
    if e.get("schedule_note"):
        return f"{when}。{e['schedule_note']}"
    if e["type"].startswith("read_"):
        note = f"在待读里，{when}。"
    elif e.get("backlog"):
        note = f"{when}已过期，放在旧事待核里，未确认是否完成。"
    elif e.get("overdue"):
        note = f"{when}已过点，仍在待办里。"
    else:
        note = f"{when}，仍在待办里。"
    if not any(i in st["kept"] for i in e["ids"]):
        note += (e.get("advance") or {}).get("you") or ""
    return note


def ask(q: str, *, record: bool = True) -> dict:
    """检索命中后先核对总账状态，再找简报位置。只有真实折叠或仅来源命中才提供拿回。"""
    led, st = app.load_ledger(), app.load_state()
    r = app.forgot(q, led=led, st=st, record=record)
    hit = r.get("hit")
    entry = None
    if not hit:
        unchecked = "、".join(r.get("unchecked") or [])
        say = "现有记录里没找到这件事。" + (f"（{unchecked}未核实完整。）" if unchecked else "") + "要我现在记下来吗？"
        state = "none"
    elif hit["where"] == "source":
        say = f"只在{hit['ref']}里找到「{hit['show']}」，还没进总账。要拿回来吗？"
        state = "missed"
    else:
        iid = hit["id"]
        it = st["added"].get(iid) or led["items"][iid]
        state = "held"
        title = hit["show"]
        note = _closed_note(it, st, led)
        if not note and hit["grp"] == "past" and it.get("whose") == "past" and it.get("by") == "ai":
            note = "这件事已过去。" + (it.get("reason") or "")
        if not note and hit["grp"] == "rejected":
            note = "你已标记这件事不是你的。"
        if not note and hit["where"] == "fold":
            state = "missed"
            note = f"已折叠（{xlys.FOLD_GROUPS[hit['grp']]}）。要拿回来吗？"
        if not note:
            entry = _find_entry(iid, build_duty(led=led, st=st))
            if entry:
                title = entry["title"]
                note = _entry_note(entry, st)
            elif it["type"].startswith("read_"):
                note = "待读期限已过。"
            elif it.get("whose") == "past":
                note = "记录显示这件事已过去。"
            else:
                note = "总账有记录，当前简报里没有列出。"
        if it["source"] == "minutes" and (state == "missed" or (entry and entry["claim"])):
            note = "录音归属待核，不能据此确认你答应过。" + note
        prefix = "按现有记录，" if xlys.SOURCE_NAMES.get(it["source"]) in r["unchecked"] else "在。"
        say = (prefix if hit["sure"] else "可能是这件：") + f"{title}，{note}"
    return {"q": q, "state": state, "say": say, "entry": entry, "hit": hit, "sure": bool(hit and hit.get("sure"))}


def artifact(key: str) -> dict:
    """页面要看 AI 备好的草稿：只读 $DATA/advance/ 里的文本，别的路径一律拒绝。"""
    a = (load_notes().get("advance") or {}).get(key) or {}
    if not a.get("artifact"):
        raise app.ActionError("这件事没有备好的草稿")
    base = xlys.path("advance", "x").parent.resolve()
    p = Path(a["artifact"]).expanduser().resolve()
    if base not in p.parents or not p.is_file() or p.stat().st_size > 200_000:
        raise app.ActionError("草稿不在约定的位置，没法打开")
    return {"name": p.name, "text": p.read_text(encoding="utf-8", errors="replace")}


def main() -> int:
    text = render_text()
    p = xlys.path("duty", xlys.now().strftime("%Y%m%d") + ".txt")
    p.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
