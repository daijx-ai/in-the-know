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
import xlys  # noqa: E402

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
    n.setdefault("advance", {})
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
def _entries(led: dict, st: dict, notes: dict, now: dt.datetime) -> tuple[list, list, dict]:
    """返回 (要管的事, 待读, 计数)。同一件事只出现一次：被合并的成员不再单列。"""
    items = app.all_items(led, st)
    gen = xlys.parse_time(notes.get("generated"))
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
        if it.get("source") == "manual":
            b = "read" if it["type"].startswith("read_") else "ledger"
        else:
            b = xlys.bucket(it, st)[0]
        if b.startswith("fold"):
            counts["folded"] += 1
            continue
        sc = st["sched"].get(iid) or {}
        date = sc.get("date") or st["dues"].get(iid) or it.get("due")
        clock = sc.get("time") or (advance.get(iid) or {}).get("time") or clock_from(f"{it.get('due_note') or ''} {it.get('title') or ''}")
        e = {"id": iid, "ids": [iid], "title": it["title"], "dom": it.get("dom") or "个人", "type": it["type"],
             "date": date, "clock": clock if date else None, "note": it.get("due_note") or "",
             "change": it.get("change"), "src": app.SRC_SHORT.get(it.get("source"), it.get("source") or ""),
             "ref": it.get("rec") or it.get("source_ref") or "", "quote": it.get("quote") or "",
             "claim": b == "tray", "whose": it.get("whose"), "advance": advance.get(iid), "kind": "read" if b == "read" else "thing",
             "planned": bool(sc.get("date")), "done": done}
        live[iid] = e

    # 合并：AI 判断“其实是同一件事”的几条，收成一件；日期取 bundle 给的，否则取成员里最早的
    for bd in notes.get("bundles", []):
        members = [live[i] for i in bd.get("ids", []) if i in live]
        if not members:
            continue
        dated = sorted((m for m in members if m["date"]), key=lambda m: (m["date"], m["clock"] or "99"))
        # 他自己改过日期（例如“明天再说”）：成员都改过就以他改的为准，不被 AI 写的 due 盖回去
        mine = [st["dues"][m["id"]] for m in members if m["id"] in st["dues"]]
        date = (min(mine) if len(mine) == len(members) else None) or bd.get("due") or (dated[0]["date"] if dated else None)
        clock = bd.get("time") or (dated[0]["clock"] if dated else None)
        e = {"id": bd["id"], "ids": [m["id"] for m in members], "title": bd.get("title") or members[0]["title"],
             "dom": bd.get("dom") or members[0]["dom"], "type": "due" if date else members[0]["type"],
             "date": date, "clock": clock if date else None, "note": bd.get("basis") or "",
             "change": next((m["change"] for m in members if m["change"]), None), "src": " + ".join(sorted({m["src"] for m in members})),
             "ref": bd.get("basis") or members[0]["ref"], "quote": "", "claim": all(m["claim"] for m in members),
             "whose": None, "advance": advance.get(bd["id"]), "kind": "thing", "planned": any(m["planned"] for m in members),
             "done": all(m["done"] for m in members),
             "parts": [m["title"] for m in members]}
        for m in members:
            live.pop(m["id"], None)
        live[e["id"]] = e

    things = []
    for e in live.values():
        e["at"] = moment(e["date"], e["clock"])
        e["when"] = when_label(e["at"], e["clock"], now)
        if e["kind"] == "read":
            if e["at"] and e["at"] < now and not e["done"]:
                counts["expired_reads"] += 1   # 待读过了窗口就撤下，不积压
                continue
            reads.append(e)
            continue
        if e["claim"]:
            if e["whose"] == "past" and (not e["at"] or e["at"] < now):
                counts["folded"] += 1
                continue
            if not e["at"]:
                counts["claims_undated"] += 1
        things.append(e)
    return things, reads, counts


def _pub(e: dict) -> dict:
    out = {k: v for k, v in e.items() if k not in ("at", "whose", "kind", "planned")}
    out["at"] = xlys.iso(e["at"]) if e.get("at") else None
    return out


def build_duty() -> dict:
    cfg = xlys.load_config()
    led, st, notes = app.load_ledger(), app.load_state(), load_notes()
    now = xlys.now()
    horizon = next_handover(now)
    things, reads, counts = _entries(led, st, notes, now)

    need, later, loose, claims = [], [], [], []
    for e in things:
        if e["at"] is None:
            (claims if e["claim"] else loose).append(e)
        elif e["at"] <= horizon:
            e["overdue"] = e["at"] < now and not e["done"]
            need.append(e)
        else:
            later.append(e)
    # 待读里窗口在安心线之内关闭的，也算“需要你看一眼”
    closing = [r for r in reads if r["at"] and r["at"] <= horizon and not (r["done"] and r["at"] < now)]
    for r in closing:
        r["window"] = True
        r["overdue"] = False
        need.append(r)
    need.sort(key=lambda e: e["at"])
    later.sort(key=lambda e: e["at"])

    # AI 值班时刚看到、还没进总账的
    fresh = []
    gen = xlys.parse_time(notes.get("generated"))
    notes_live = bool(gen and (now - gen) <= dt.timedelta(hours=NOTES_FRESH_HOURS))
    # 和总账里任何一件（包括已经划掉、说过不用做的）对得上，就不再摆出来
    known = [it["title"] for it in app.all_items(led, st).values()]
    for i, f in enumerate(notes.get("fresh", []) if notes_live else []):
        if any(xlys.similar(f.get("title") or "", t) >= 0.5 for t in known):
            continue
        at = moment(f.get("due"), f.get("time"))
        if at and at < now:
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
        nxt = next((e for e in mine_later if not e["done"]), None)
        if mine_now:
            status = f"今天有 {len(mine_now)} 件要你"
        elif nxt:
            status = f"{nxt['when']}之前不用管"
        elif mine_loose or mine_claims:
            status = "没有定了日期的事"
        else:
            status = "空的"
        rooms.append({"dom": dom, "color": ROOM_COLOR[dom], "status": status, "quiet": not mine_now,
                      "now": [_pub(e) for e in mine_now], "done_now": [_pub(e) for e in mine_done], "next": _pub(nxt) if nxt else None,
                      "later": [_pub(e) for e in mine_later], "loose": [_pub(e) for e in mine_loose],
                      "claims": [_pub(e) for e in mine_claims],
                      "open": sum(1 for e in mine_now + mine_later + mine_loose if not e["done"])})

    shelf_pool = [r for r in reads if r not in closing]
    shelf_pool.sort(key=lambda r: (r["at"] is None, r["at"] or now, r["type"] != "read_opp"))
    shelf = shelf_pool[:SHELF_MAX]

    sources = xlys.source_status(xlys.read_jsonl(xlys.path("scanlog.jsonl")), cfg, now)
    gaps = []
    for s in sources:
        if s["state"] == "off":
            gaps.append(f"{s['name']}没接入")
        elif s["state"] == "fail":
            gaps.append(f"{s['name']}这次没读到")
        elif s["id"] == "wechat":
            gaps.append("微信里的图片和语音读不到")
    # 取读得最早的那个来源的时间：安心线只能保证到这一刻为止
    last = min((s["scanned"] for s in sources if s["state"] in ("ok", "warn") and re.match(r"\d", s.get("scanned") or "")), default="还没扫过")
    # 读得太久之前的来源：那句话只能算到那时为止，必须跟那句话一起说出来
    limit = {"wechat": 12, "minutes": 24}
    stale = [{"id": s["id"], "name": s["name"].split("（")[0], "hours": round(s["age_hours"])} for s in sources
             if s["id"] in limit and s["state"] != "off" and (s.get("age_hours") or 0) >= limit[s["id"]] and (s.get("age_hours") or 0) < 1e6]
    notes_label = None
    if notes_live and gen.date() != now.date():
        notes_label = ("昨天" if (now.date() - gen.date()).days == 1 else f"{gen.month}/{gen.day}") + gen.strftime(" %H:%M")

    # 交接当天就到点的：不算“现在要你”，但要准备的话得今天动手，所以单独说出来
    soon = [e for e in later if e["at"].date() == horizon.date()]
    n = sum(1 for e in need if not e["done"])
    n_soon = sum(1 for e in soon if not e["done"])
    hl = when_label(horizon, horizon.strftime("%H:%M"), now)
    day = when_label(horizon, None, now)
    tail = f"{day}到点的还有 {n_soon} 件，要准备的话今天动手。" if n_soon else ""
    if n == 0:
        line = f"到{hl} 前，没有必须由你处理的事。" + tail
    else:
        line = f"到{hl} 前，只有这 {n} 件需要你，其他都不用想。" + tail
    return {"now": xlys.iso(now), "horizon": xlys.iso(horizon), "line": line, "need": [_pub(e) for e in need], "soon": [_pub(e) for e in soon],
            "need_n": n, "fresh": fresh, "rooms": rooms, "shelf": [_pub(r) for r in shelf], "shelf_more": len(shelf_pool) - len(shelf),
            "shelf_rest": [_pub(r) for r in shelf_pool[SHELF_MAX:]],
            "loose_total": len(loose), "claims_total": len(claims), "counts": counts, "gaps": gaps, "scanned": last,
            "stale": stale, "notes_label": notes_label,
            "sources": sources, "notes_at": notes.get("generated"), "undo": len(app.load_undo())}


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
    if d.get("stale"):
        out[1:1] = ["（" + "、".join(f"{x['name']}是 {x['hours']} 小时前读的" for x in d["stale"]) + "，这句话只算到那时为止。）"]
    if b.get("stale_scan"):
        out.append("今天的扫描还没跑成，下面是上一轮（" + (xlys.fmt_mdhm(b.get("scan_at")) if b.get("scan_at") else "从未") + "）的判断。")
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
        elif r["loose"]:
            tail = f"没有定了日期的事（{len(r['loose'])} 件挂着）"
        else:
            tail = "没有事"
        out.append(f"· {r['dom']}：{tail}")
    if d["shelf"]:
        out += ["", "值得你亲自读："] + [f"· {r['title']}" for r in d["shelf"]]
    out += ["", "前提：" + ("；".join(d["gaps"]) if d["gaps"] else "各来源都读到了") + f"。各来源至少读到 {d['scanned']}。"]
    return "\n".join(out)


# ---------------------------------------------------------------- 随口问
def ask(q: str) -> dict:
    """脑子里冒出一件事：告诉他在不在、什么时候需要他、推进到哪了。"""
    r = app.forgot(q)
    d = build_duty()
    hit = r.get("hit")
    by_id = {}
    for e in d["need"]:
        for i in e["ids"]:
            by_id[i] = (e, "need")
    for room in d["rooms"]:
        for key in ("later", "loose", "claims"):
            for e in room[key]:
                for i in e["ids"]:
                    by_id.setdefault(i, (e, key))
    for e in d["shelf"]:
        by_id.setdefault(e["id"], (e, "shelf"))
    entry = None
    if not hit:
        unchecked = "、".join(r.get("unchecked") or [])
        say = "我查过的地方都没有这件事。" + (f"（{unchecked}没查到。）" if unchecked else "") + "要我现在记下来吗？"
        state = "none"
    elif hit.get("id") in by_id:
        entry, where = by_id[hit["id"]]
        sure = "在。" if hit.get("sure") else "可能是这件："
        if where == "need":
            say = f"{sure}{entry['title']}，{entry['when']}，在今天要你的那几件里。"
        elif where == "later":
            say = f"{sure}{entry['title']}，{entry['when']}才需要你，现在不用想。"
        elif where == "loose":
            say = f"{sure}{entry['title']}，记着的，还没定日期。"
        elif where == "claims":
            say = f"{sure}{entry['title']}，我看到了，但拿不准是不是你的，在等你认领。"
        else:
            say = f"{sure}{entry['title']}，在待读里。"
        a = entry.get("advance") or {}
        if a.get("you"):
            say += f"我备过了，你只需：{a['you']}"
        state = "held"
    elif hit.get("where") == "source" or hit.get("id"):
        say = f"来源里有（{hit.get('ref')}），但我没把它放到你面前。" + ("这算我漏了。" if hit.get("where") == "source" else "它被折叠了。") + "要拿回来吗？"
        state = "missed"
    else:
        say = "没对上。要我记下来吗？"
        state = "none"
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
