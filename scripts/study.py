#!/usr/bin/env python3
"""心里有数 · 考试排期：记着每门考试还差几块，每天自动摆出今天该做的几块。

  $DATA/study.json   考试和块（AI 照 prompts/study.md 写）；进度和每天的安排也记在里面（这个脚本写）
  块只排到哪天，不定钟点。没做完的不算欠账，第二天自动往后排；时间不够就从最不值分的开始砍。
  每天能做几块，先按 per_day，做过两天以后按他实际做完的量算。
  今天和明天的块进总账（菜单栏能点“完成”），装了朝夕的同时放进朝夕那天，两边勾哪边都算。

用法：
  python3 scripts/study.py show      看每天排了什么、砍了什么
  python3 scripts/study.py sync      重排一次并写进总账（本机服务每次刷新都会做）
  python3 scripts/study.py replan    改过 study.json 之后用：今天的安排也推倒重排
"""
from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import app  # noqa: E402
import xlys  # noqa: E402

RATIO_DAYS = 3            # 按最近几天的完成情况估以后的量
RATIO_RANGE = (0.34, 1.5)
ROOMY = 1.5               # 前一场考完后剩的量是所需的几倍，才算宽裕


def file() -> Path:
    return xlys.path("study.json")


def load() -> dict | None:
    d = xlys.read_json(file())
    return d if isinstance(d, dict) and d.get("exams") else None


def ref(b: dict) -> str:
    return f"复习·{b['exam']}·{b['id']}"


def iid(b: dict) -> str:
    return xlys.stable_id("study", ref(b))


def _day(s: str) -> dt.date:
    return dt.date.fromisoformat(s[:10])


# ---------------------------------------------------------------- 每天能做几块
def ratio(log: list) -> float:
    rows = [r for r in log if r.get("planned")][-RATIO_DAYS:]
    if len(rows) < 2:
        return 1.0
    lo, hi = RATIO_RANGE
    return min(hi, max(lo, sum(r["done"] for r in rows) / sum(r["planned"] for r in rows)))


def capacity(doc: dict, d: dt.date) -> int:
    """per_day：{"default": 3, "2026-12-23": 1, "2026-12-23..2026-12-27": 1}。0 = 那天不排。"""
    per = doc.get("per_day") or {}
    n = per.get(d.isoformat())
    if n is None:
        n = next((v for k, v in per.items() if ".." in k and k.split("..")[0] <= d.isoformat() <= k.split("..")[1]), per.get("default", 3))
    if not n:
        return 0
    n = max(1, round(n * ratio(doc.get("log") or [])))
    return max(1, n - 1) if any(_day(e["at"]) == d for e in doc["exams"]) else n   # 考试当天少排一块


# ---------------------------------------------------------------- 排
def plan(doc: dict, open_ids: list, pins: dict, today: dt.date) -> tuple[dict, list]:
    """纯计算 → ({块: 日期}, [砍掉的块])。open_ids：还没做的；pins：他自己挪过日子的，或今天已经摆出来的。"""
    exams = {e["id"]: _day(e["at"]) for e in doc["exams"] if _day(e["at"]) > today}
    blocks = {b["id"]: b for b in doc["blocks"] if b["id"] in open_ids and b["exam"] in exams}
    order = sorted(exams, key=lambda e: exams[e])
    if not blocks:
        return {}, []
    days = [today + dt.timedelta(days=i) for i in range((max(exams.values()) - today).days)]
    cap = {d: capacity(doc, d) for d in days}
    if (doc.get("today") or {}).get("date") == today.isoformat():
        cap[today] = 0   # 今天的已经摆出来了：做得快也不往里加，加了就永远做不完
    out: dict = {}
    for k, b in blocks.items():
        d = pins.get(k) or (exams[b["exam"]] - dt.timedelta(days=1) if b.get("eve") else None)
        if d and today <= d < exams[b["exam"]]:
            out[k] = d
            cap[d] = max(0, cap[d] - 1)
    free = {e: [k for k, b in blocks.items() if b["exam"] == e and k not in out] for e in order}

    def slack(frm: dt.date, used: int) -> list:
        """每场考试之前，还能多出几块的余地（负数 = 做不完）。"""
        need, res = 0, []
        for e in order:
            need += len(free[e])
            res.append((sum(cap[d] for d in days if frm <= d < exams[e]) - used - need, e))
        return res

    cut = []
    while True:
        tight = next((e for s, e in slack(today, 0) if s < 0), None)
        if not tight:
            break
        pool = [k for e in order[:order.index(tight) + 1] for k in free[e]]
        k = min(reversed(pool), key=lambda k: blocks[k].get("worth", 1))   # 最不值分的；一样值就砍排在后面的
        free[blocks[k]["exam"]].remove(k)
        cut.append(k)

    def can_wait(e: str, d: dt.date) -> bool:
        """前一场考完再开始也很宽裕的，先不插进来；空出来的日子留给没做完的。"""
        before = [exams[x] for x in order[:order.index(e)] if exams[x] > d]
        return bool(before) and sum(cap[x] for x in days if before[-1] <= x < exams[e]) >= ROOMY * len(free[e])

    for d in days:
        for used in range(cap[d]):
            live = [e for e in order if free[e] and exams[e] > d]
            if all(s > 0 for s, e in slack(d, used) if exams[e] > d):
                live = [e for e in live if not can_wait(e, d)]
            if not live:
                break
            if any(s <= 0 for s, e in slack(d, used) if exams[e] > d):
                pick = live[0]     # 没有余地了：先顾最近的一场
            else:                  # 有余地：哪场压得紧先做哪场，几门穿插着来
                pick = max(live, key=lambda e: len(free[e]) / max(1, sum(cap[x] for x in days if d <= x < exams[e]) - used))
            out[free[pick].pop(0)] = d
    return out, cut


# ---------------------------------------------------------------- 和总账对上
def _pins(doc: dict, st: dict, today: dt.date) -> dict:
    pins = {}
    if (doc.get("today") or {}).get("date") == today.isoformat():
        pins = {k: today for k in doc["today"]["ids"]}
    for b in doc["blocks"]:
        sc = st["sched"].get(iid(b)) or {}
        moved = sc["date"] if sc.get("date") and sc["date"] != sc.get("auto") else st["dues"].get(iid(b))
        if moved and _day(moved) >= today:     # 他自己挪过的，照他的
            pins[b["id"]] = _day(moved)
    return pins


def _title(doc: dict, b: dict) -> str:
    e = next(e for e in doc["exams"] if e["id"] == b["exam"])
    return f"{e['name']}：{b['title']}"


def refresh(reset_today: bool = False) -> dict | None:
    """重排，存进 study.json；和总账不一样的写成候选，等 merge.py 合并。没有考试返回 None。"""
    with app.LOCK:
        doc = load()
        if not doc:
            return None
        now = xlys.now()
        today = now.date()
        led, st = app.load_ledger(), app.load_state()
        for b in doc["blocks"]:
            i = iid(b)
            it, sc = led["items"].get(i), st["sched"].get(i) or {}
            # 他挪到的那天也过了还没做：不再照着那天，回到自动排
            if (sc.get("date") or today.isoformat()) < today.isoformat() and not sc.get("request_id"):
                st["sched"].pop(i)
                app.save_state(st)
            if st["dues"].get(i, today.isoformat()) < today.isoformat():
                st["dues"].pop(i)
                app.save_state(st)
            done, at = app.is_done(it, st, led) if it and not it.get("src_gone") else (False, None)
            if done:
                b.setdefault("done_at", at or xlys.iso())
            else:
                b.pop("done_at", None)
        prev = doc.get("today") or {}
        if prev.get("date") and prev["date"] < today.isoformat():
            n = sum((b.get("done_at") or "")[:10] == prev["date"] for b in doc["blocks"])
            doc["log"] = [*(doc.get("log") or []), {"date": prev["date"], "planned": len(prev["ids"]), "done": n}]
            doc.pop("today")
        if reset_today:
            doc.pop("today", None)
        open_ids = [b["id"] for b in doc["blocks"] if not b.get("done_at") and iid(b) not in st["skip"]]
        dates, cut = plan(doc, open_ids, _pins(doc, st, today), today)
        if "today" not in doc:
            doc["today"] = {"date": today.isoformat(), "ids": [k for k, d in dates.items() if d == today]}
        doc["plan"] = {k: d.isoformat() for k, d in dates.items()}
        doc["cut"] = cut
        doc["synced"] = xlys.iso()
        xlys.write_json(file(), doc)

        near = {(today + dt.timedelta(days=i)).isoformat() for i in (0, 1)}
        cands = []
        for b in doc["blocks"]:
            it, due = led["items"].get(iid(b)), doc["plan"].get(b["id"])
            if b.get("done_at") or (not it and due not in near):
                continue
            want = {"title": _title(doc, b), "due_note": b.get("how") or "", "due": due or (it or {}).get("due"), "gone": due is None}
            if it and want == {"title": it["title"], "due_note": it["due_note"], "due": it["due"], "gone": bool(it.get("src_gone"))}:
                continue
            cands.append({"source": "study", "source_ref": ref(b), "quote": b.get("basis") or "", "type": "do", "dom": "学校", "whose": "mine",
                          "reason": "考试排期", "confidence": 1.0, "by": "rule", "completed": due is None, **want})
        if cands:
            xlys.write_json(xlys.path("candidates", f"{xlys.stamp()}-study.json"), {"generated": xlys.iso(), "by": "rule", "items": cands})
        return doc


def push() -> list:
    """把今天和明天的块放进朝夕那一天（不定钟点）；重排过的，朝夕里跟着挪。返回没写成的。"""
    cfg = xlys.load_config()
    if not app.chaoxi_on(cfg):
        return []
    failed = []
    with app.LOCK:
        doc = load()
        if not doc:
            return []
        led, st = app.load_ledger(), app.load_state()
        today = xlys.now().date()
        near = {(today + dt.timedelta(days=i)).isoformat() for i in (0, 1)}
        for b in doc["blocks"]:
            i, due = iid(b), doc.get("plan", {}).get(b["id"])
            it, sc = led["items"].get(i), st["sched"].get(i)
            if not it or not due or b.get("done_at") or i in st["skip"]:
                continue
            new = {"date": due, "time": None, "duration": 0, "auto": due, "at": xlys.iso()}
            try:
                if sc and sc.get("request_id"):
                    if sc["date"] == due or (sc["date"] != sc.get("auto") and (sc["date"] or "") >= today.isoformat()):
                        continue
                    app.chaoxi_change("update", {"target": {"capture_request_id": sc["request_id"]}}, {"fields": {"date": due}}, cfg)
                    st["sched"][i] = {**sc, **new}
                elif due in near and not b.get("in_chaoxi"):   # 放过一次又没了 = 他在朝夕里删的，不再塞回去
                    cp = {**app.capture_payload(it, due, None, 0), "request_id": f"xlys-{i}-study"}
                    if it.get("due_note"):
                        cp["note"] = it["due_note"]
                    app.check_receipt(app.chaoxi_run("--capture", cp, cfg), "capture")
                    st["sched"][i] = {**new, "request_id": cp["request_id"]}
                    b["in_chaoxi"] = True
                else:
                    continue
            except app.ChaoxiGone:
                st["sched"].pop(i, None)
            except app.ChaoxiError as e:
                failed.append(f"{it['title']}：{e}")
                continue
            app.save_state(st)
            xlys.write_json(file(), doc)
    return failed


# ---------------------------------------------------------------- 给菜单栏看的一句
def _md(d: dt.date) -> str:
    return f"{d.month}/{d.day}"


def summary(st: dict, led: dict) -> dict | None:
    doc = load()
    if not doc:
        return None
    today = xlys.now().date()
    exams = sorted((e for e in doc["exams"] if _day(e["at"]) >= today), key=lambda e: e["at"])
    if not exams:
        return None
    by = {b["id"]: b for b in doc["blocks"]}

    def closed(k: str) -> bool:
        it = led["items"].get(iid(by[k]))
        return iid(by[k]) in st["skip"] or bool(it and app.is_done(it, st, led)[0])

    ids = [k for k in (doc.get("today") or {}).get("ids", []) if k in by and doc["today"]["date"] == today.isoformat()]
    left = [k for k in ids if not closed(k) and doc["plan"].get(k) == today.isoformat()]
    parts = []
    if ids:
        parts.append(f"今天复习 {len(ids)} 块，" + (f"还剩 {len(left)} 块" if left else "都做完了"))
    for e in exams[:2]:
        n = sum(not closed(b["id"]) for b in doc["blocks"] if b["exam"] == e["id"] and b["id"] not in doc.get("cut", []))
        when = "今天考" if _day(e["at"]) == today else f"{_md(_day(e['at']))} 考"
        parts.append(f"{e['name']} {when}" + (f"，还差 {n} 块" if n else "，都过完了"))
    line = "。".join(parts) + "。"
    cut = [_title(doc, by[k]) for k in doc.get("cut", []) if k in by]
    if cut:
        line += f"时间不够，先不做 {len(cut)} 块：{'、'.join(cut[:3])}{'等' if len(cut) > 3 else ''}。"
    return {"line": line, "today": len(ids), "left": len(left), "cut": cut}


# ---------------------------------------------------------------- 命令行
def show(doc: dict | None) -> str:
    if not doc:
        return "没有 study.json，或者里面还没写考试。"
    by = {b["id"]: b for b in doc["blocks"]}
    out = ["、".join(f"{e['name']} {_md(_day(e['at']))}" for e in sorted(doc["exams"], key=lambda e: e["at"]))]
    days: dict = {}
    for k, d in (doc.get("plan") or {}).items():
        days.setdefault(d, []).append(k)
    for d in sorted(days):
        out.append(f"\n{_md(_day(d))} 周{'一二三四五六日'[_day(d).weekday()]}")
        out += [f"  · {_title(doc, by[k])}" for k in days[d]]
    done = [b for b in doc["blocks"] if b.get("done_at")]
    out.append(f"\n做完 {len(done)} 块，还有 {len(doc.get('plan') or {})} 块。")
    if doc.get("cut"):
        out.append("时间不够，先不做：" + "、".join(_title(doc, by[k]) for k in doc["cut"]))
    if doc.get("missing"):
        out.append("还缺：" + "；".join(doc["missing"]))
    return "\n".join(out)


def check(doc: dict) -> list:
    """study.json 写得对不对。"""
    bad, ids = [], set()
    exams = {e.get("id") for e in doc.get("exams", [])}
    for e in doc.get("exams", []):
        if not e.get("name") or not xlys.parse_time(e.get("at")):
            bad.append(f"考试 {e.get('id')} 缺 name，或 at 不是带时区的时间")
    for b in doc.get("blocks", []):
        if not b.get("id") or b["id"] in ids:
            bad.append(f"块的 id 缺失或重复：{b.get('id')}")
        ids.add(b.get("id"))
        if b.get("exam") not in exams:
            bad.append(f"块 {b.get('id')} 的 exam 对不上任何考试")
        if not b.get("title") or not b.get("how"):
            bad.append(f"块 {b.get('id')} 缺 title 或 how（看哪份资料的哪几页、做到什么算完）")
    return bad


def main(argv=None) -> int:
    cmd = (sys.argv[1:] if argv is None else argv or ["show"])[:1] or ["show"]
    doc = load()
    if cmd[0] == "show" or not doc:
        print(show(doc))
        return 0
    if cmd[0] not in ("sync", "replan"):
        print(__doc__)
        return 64
    bad = check(doc)
    if bad:
        print("study.json 要改：\n" + "\n".join("  - " + x for x in bad))
        return 1
    import merge  # noqa: PLC0415
    doc = refresh(reset_today=cmd[0] == "replan")
    merge.main(["--keep-going"])
    for x in push():
        print("没放进朝夕：", x)
    print(show(doc) if cmd[0] == "replan" else f"考试排期：今天 {len(doc['today']['ids'])} 块，还有 {len(doc['plan'])} 块")
    return 0


if __name__ == "__main__":
    sys.exit(main())
