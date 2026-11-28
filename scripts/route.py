"""心里有数 · 今天的路线。

每天的 AI 扫描最后一步写 $DATA/route/YYYYMMDD.json；这里负责：
  python3 scripts/route.py context     给 AI 看的输入：昨天的路线走得怎样、总账里还开着的事、朝夕里今天的固定点
  python3 scripts/route.py validate    校验今天那份路线的格式，不合格就列出原因
  python3 scripts/route.py show        打印文字版
  python3 scripts/route.py today-ok    今天的路线已经有了就退出 0，否则退出 1（给补跑的定时任务当前置检查）
页面通过 build() 取数据，通过 mark() 记“这一站走完了 / 不用走”。

“一天”以凌晨 05:00 为界：00:00–04:59 算前一天（过了 0 点还没睡，算的还是昨天）。
"""
from __future__ import annotations

import datetime as dt
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import app  # noqa: E402
import xlys  # noqa: E402

DAY_STARTS = 5
KINDS = {"decide": "要你拍板", "do": "要你动手", "confirm": "要你确认一句", "know": "知道就行"}
SLOT_KINDS = {"gap", "before", "at", "after", "anytime"}   # 等 AI 的空档 / 某个固定点之前 / 就在那个点 / 之后 / 今天任何时候


def day_of(t: dt.datetime | None = None) -> dt.date:
    t = t or xlys.now()
    return (t - dt.timedelta(hours=DAY_STARTS)).date()


def path_for(day: dt.date) -> Path:
    return xlys.path("route", day.strftime("%Y%m%d") + ".json")


def load(day: dt.date | None = None) -> dict | None:
    return xlys.read_json(path_for(day or day_of()))


def load_marks(day: dt.date) -> dict:
    return xlys.read_json(xlys.path("route", day.strftime("%Y%m%d") + ".marks.json")) or {}


# ---------------------------------------------------------------- 校验
def validate(r: dict) -> list:
    errs = []
    if not isinstance(r, dict):
        return ["整份不是对象"]
    for k in ("date", "generated", "steps"):
        if k not in r:
            errs.append(f"缺 {k}")
    seen = set()
    for i, s in enumerate(r.get("steps") or []):
        tag = f"steps[{i}]"
        if not s.get("id") or s["id"] in seen:
            errs.append(f"{tag} 的 id 缺失或重复")
        seen.add(s.get("id"))
        if s.get("kind") not in KINDS:
            errs.append(f"{tag}.kind 只能是 {' / '.join(KINDS)}")
        if not (s.get("title") or "").strip():
            errs.append(f"{tag} 缺 title")
        if s.get("kind") in ("decide", "do") and not (s.get("how") or "").strip():
            errs.append(f"{tag} 是要他拍板或动手的事，必须写 how（怎么做）")
        if s.get("kind") in ("decide", "confirm") and not s.get("options"):
            errs.append(f"{tag} 要他回答，必须给 options")
        slot = s.get("slot") or {}
        if slot.get("kind") not in SLOT_KINDS or not (slot.get("label") or "").strip():
            errs.append(f"{tag}.slot 要有 kind（{' / '.join(sorted(SLOT_KINDS))}）和 label")
        if not (s.get("why_here") or "").strip():
            errs.append(f"{tag} 缺 why_here（为什么排在这里）")
        dl = s.get("deadline")
        if dl and not xlys.parse_time(dl):
            errs.append(f"{tag}.deadline 不是合法时间")
        for text in (s.get("title") or "", s.get("how") or ""):
            if any(w in text for w in ("明天", "明晚", "后天", "昨天")):
                errs.append(f"{tag} 里出现了“明天 / 明晚 / 后天 / 昨天”，改成绝对日期")
                break
        art = s.get("prepared")
        if art and not Path(art).expanduser().is_file():
            errs.append(f"{tag}.prepared 指向的文件不存在：{art}")
    for i, a in enumerate(r.get("anchors") or []):
        if not a.get("title") or not a.get("time"):
            errs.append(f"anchors[{i}] 要有 time 和 title")
        if not isinstance(a.get("order"), (int, float)):
            errs.append(f"anchors[{i}] 缺 order：固定点要和各站共用一串顺序号，页面才能排成一条路")
    if len(r.get("steps") or []) > 8:
        errs.append("steps 超过 8 个：一天走不完，挑最要紧的，其余放 not_today 或 tomorrow")
    return errs


# ---------------------------------------------------------------- 给页面
def build() -> dict:
    now = xlys.now()
    day = day_of(now)
    r = load(day)
    stale_from = None
    if r is None:                                   # 今天的还没生成：把最近一份拿出来，明说是哪天的
        for back in range(1, 4):
            r = load(day - dt.timedelta(days=back))
            if r:
                stale_from = (day - dt.timedelta(days=back)).isoformat()
                break
    if r is None:
        return {"ok": False, "day": day.isoformat(), "now": xlys.iso(now), "why": "还没有生成过路线"}
    rday = dt.date.fromisoformat(stale_from) if stale_from else day
    marks = load_marks(rday)
    led, st = app.load_ledger(), app.load_state()
    items = app.all_items(led, st)
    steps = []
    for s in sorted(r.get("steps") or [], key=lambda x: x.get("order", 99)):
        s = dict(s)
        m = marks.get(s["id"]) or {}
        ids = [i for i in s.get("item_ids") or [] if i in items]
        ledger_done = bool(ids) and all(app.is_done(items[i], st, led)[0] or i in st["skip"] for i in ids)
        s["status"] = "done" if (ledger_done and m.get("status") != "skip") else (m.get("status") or "open")
        s["answer"] = m.get("answer")
        dl = xlys.parse_time(s.get("deadline"))
        if dl:
            left = (dl - now).total_seconds() / 60
            s["left_minutes"] = round(left)
            s["overdue"] = left < 0 and s["status"] == "open"
        if s.get("prepared"):
            s["prepared_name"] = Path(s["prepared"]).name
        steps.append(s)
    nxt = next((s for s in steps if s["status"] == "open"), None)
    gen = xlys.parse_time(r.get("generated"))
    return {"ok": True, "day": day.isoformat(), "now": xlys.iso(now), "route_day": rday.isoformat(), "stale_from": stale_from,
            "generated": r.get("generated"), "age_hours": round((now - gen).total_seconds() / 3600, 1) if gen else None,
            "based_on": r.get("based_on") or {}, "said": r.get("said") or [], "anchors": r.get("anchors") or [],
            "steps": steps, "next": nxt["id"] if nxt else None, "open": sum(1 for s in steps if s["status"] == "open"),
            "not_today": r.get("not_today") or [], "waiting": r.get("waiting") or {}, "tomorrow": r.get("tomorrow") or [],
            "errors": validate(r)}


def mark(step_id: str, status: str, answer: str | None = None) -> dict:
    """这一站：done 走完了 / skip 不用走 / open 重新打开。带着总账里的事一起勾或恢复。"""
    if status not in ("done", "skip", "open"):
        raise app.ActionError("状态只能是 done / skip / open")
    b = build()
    if not b.get("ok"):
        raise app.ActionError("今天还没有路线")
    step = next((s for s in b["steps"] if s["id"] == step_id), None)
    if not step:
        raise app.ActionError(f"路线上没有这一站：{step_id}")
    rday = dt.date.fromisoformat(b["route_day"])
    p = xlys.path("route", rday.strftime("%Y%m%d") + ".marks.json")
    marks = xlys.read_json(p) or {}
    if status == "open" and not answer:
        marks.pop(step_id, None)
    else:                      # 答了“需要”这类：站还开着，但记住他的回答
        marks[step_id] = {"status": status, "answer": answer, "at": xlys.iso()}
    xlys.write_json(p, marks)
    led, st = app.load_ledger(), app.load_state()
    items = app.all_items(led, st)
    for iid in step.get("item_ids") or []:
        if iid not in items:
            continue
        try:
            done_now = app.is_done(items[iid], st, led)[0]
            if status == "done" and not done_now and iid not in st["skip"]:
                app.apply_action(iid, "done", None)
            elif status == "skip" and iid not in st["skip"] and not done_now:
                app.apply_action(iid, "skip", {"why": "不用做了"})
            elif status == "open":
                if iid in st["skip"]:
                    app.apply_action(iid, "unskip", None)
                elif iid in st["done"]:
                    app.apply_action(iid, "reopen", None)
        except (app.ActionError, app.ChaoxiError):
            pass     # 总账里那条勾不上不影响这一站本身的状态
    return build()


def artifact(step_id: str) -> dict:
    b = build()
    step = next((s for s in b.get("steps") or [] if s["id"] == step_id), None)
    if not step or not step.get("prepared"):
        raise app.ActionError("这一站没有备好的东西")
    base = xlys.path("advance", "x").parent.resolve()
    p = Path(step["prepared"]).expanduser().resolve()
    if base not in p.parents or not p.is_file():
        raise app.ActionError("备好的东西不在约定的位置，没法打开")
    if p.suffix.lower() not in (".md", ".txt") or p.stat().st_size > 200_000:
        return {"name": p.name, "text": f"这是一个文件，不是文字草稿。位置：{p}"}
    return {"name": p.name, "text": p.read_text(encoding="utf-8", errors="replace")}


# ---------------------------------------------------------------- 给 AI
def long_running() -> list:
    """跨很多天、没人天天催的大事（考试、要做的决定）。来自 config.json 的 current_matters 指向的 Markdown 表格，只读；没配就是空。"""
    cm = xlys.load_config().get("current_matters")
    out = []
    if not cm:
        return out
    p = Path(cm).expanduser()
    try:
        for line in p.read_text(encoding="utf-8").splitlines():
            c = [x.strip() for x in line.strip().strip("|").split("|")]
            if len(c) == 4 and c[0] not in ("领域", "") and not set(c[0]) <= set("-: "):
                m = re.match(r"\[(.+?)\]\((.+?)\)", c[1])
                out.append({"dom": c[0], "title": m.group(1) if m else c[1], "card": m.group(2) if m else None, "status": c[2], "next": c[3]})
    except OSError:
        pass
    return out


def context() -> dict:
    """生成今天路线前，AI 需要知道的本机事实。聊天和录音原文由 AI 自己按 prompts/route.md 去读。"""
    now = xlys.now()
    day = day_of(now)
    led, st = app.load_ledger(), app.load_state()
    items = app.all_items(led, st)
    open_items = []
    for it in items.values():
        if app.is_done(it, st, led)[0] or it["id"] in st["skip"] or it["id"] in st["dropped"]:
            continue
        b = "ledger" if it.get("source") == "manual" else xlys.bucket(it, st)[0]
        if b.startswith("fold"):
            continue
        open_items.append({"id": it["id"], "title": it["title"], "dom": it.get("dom"), "type": it.get("type"), "due": it.get("due"),
                           "due_note": it.get("due_note"), "source_ref": it.get("source_ref"), "unsure_owner": b == "tray"})
    y = day - dt.timedelta(days=1)
    prev, pm = load(y), load_marks(y)
    walked = [{"title": s["title"], "kind": s["kind"], "status": (pm.get(s["id"]) or {}).get("status", "open"),
               "answer": (pm.get(s["id"]) or {}).get("answer")} for s in (prev or {}).get("steps") or []]
    raw = app.latest_raw("chaoxi") or {}
    fixed = [{"time": s.get("time"), "title": s.get("title"), "repeat": s.get("repeat_rule"), "source": s.get("source")}
             for d in raw.get("days", []) if d.get("date") == day.isoformat() for s in d.get("schedule", [])]
    answers = {k: v for k, v in st.get("skip", {}).items()}
    return {"today": day.isoformat(), "weekday": "一二三四五六日"[day.weekday()], "now": xlys.iso(now), "day_starts_at": f"{DAY_STARTS:02d}:00",
            "yesterday_route": walked, "not_today_yesterday": (prev or {}).get("not_today") or [],
            "open_items": open_items, "he_said_not_needed": answers,
            "long_running": long_running(),
            "long_running_note": "这些是没人天天催的大事。每一件都要在路线里有着落：今天能动就排成一站，排不进就写进 not_today，说清已经几天没动、离截止还有几天。",
            "chaoxi_today": fixed, "chaoxi_note": "朝夕里重复的作息（起床、睡觉等）是理想作息，不一定照着过，只当参考；一次性的会议和约是真的。",
            "advance_dir": str(xlys.path("advance", "x").parent), "route_file": str(path_for(day))}


def render_text(b: dict | None = None) -> str:
    b = b or build()
    if not b.get("ok"):
        return "今天的路线还没生成。"
    out = []
    if b.get("stale_from"):
        out.append(f"（这是 {b['stale_from']} 的路线，今天的还没生成。）")
    nxt = next((s for s in b["steps"] if s["id"] == b["next"]), None)
    if nxt:
        out += [f"下一步：{nxt['title']}", f"  {nxt.get('how') or ''}", ""]
    else:
        out += ["今天这条路走完了。", ""]
    if b["said"]:
        out += ["你昨晚说的：" + "；".join(b["said"]), ""]
    for a in b["anchors"]:
        out.append(f"  ◆ {a['time']} {a['title']}")
    for s in b["steps"]:
        mk = {"done": "✓", "skip": "–", "open": "·"}[s["status"]]
        out.append(f"  {mk} [{s['slot']['label']}] {KINDS[s['kind']]}：{s['title']}")
    for n in b["not_today"]:
        out.append(f"  今天排不进：{n.get('title')}——{n.get('why')}")
    return "\n".join(out)


def main(argv=None) -> int:
    cmd = (argv or sys.argv[1:] or ["show"])[0]
    if cmd == "context":
        print(json.dumps(context(), ensure_ascii=False, indent=1))
    elif cmd == "validate":
        r = load()
        if r is None:
            print(f"今天的路线文件还不存在：{path_for(day_of())}")
            return 1
        errs = validate(r)
        print("OK" if not errs else "\n".join(errs))
        return 1 if errs else 0
    elif cmd == "today-ok":
        r = load()
        return 0 if r is not None and not validate(r) else 1
    else:
        print(render_text())
    return 0


if __name__ == "__main__":
    sys.exit(main())
