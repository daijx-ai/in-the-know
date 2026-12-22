"""心里有数 · 今天的路线。

每天的 AI 扫描最后一步写 $DATA/route/YYYYMMDD.json；这里负责：
  python3 scripts/route.py context     给 AI 看的输入：昨天的路线走得怎样、总账里还开着的事、朝夕里今天的固定点和往后 30 天已定的事
  python3 scripts/route.py validate    校验今天那份路线的格式，不合格就列出原因
  python3 scripts/route.py show        打印文字版
  python3 scripts/route.py now         打印本机此刻的时间，写 generated 时照抄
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
import brief  # noqa: E402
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
def _link_errors(r, items, st):
    notes = xlys.read_json(xlys.path("duty-notes.json")) or {}
    generated = xlys.recorded_time(notes.get("generated"), xlys.now())
    groups = []
    if generated and day_of(generated).isoformat() == r.get("date"):
        groups = [set(b["ids"]) for b in notes.get("bundles") or [] if b.get("ids")]
    errors = {}
    for s in r.get("steps") or []:
        ids = s.get("item_ids")
        if not isinstance(ids, list) or any(not isinstance(i, str) or not i for i in ids):
            errors[s.get("id")] = "缺少有效的总账编号列表。只记路线请填空列表。"
        elif len(set(ids)) != len(ids) or any(i not in items or i in st["dropped"] for i in ids):
            errors[s.get("id")] = "总账关联有重复、缺失或已放下的事项，请先核对。"
        elif ids:
            # 完整分组外又夹带了散项，无法判断能否一同处理。不要自行删掉或补上编号。
            linked = set(ids)
            whole = [g for g in groups if g <= linked]
            if whole and linked.difference(*whole):
                errors[s.get("id")] = "比今天的简报分组多关联了其他事项，请在总账中逐条核对。"
    return errors


def validate(r: dict, link_errors=None) -> list:
    errs = []
    if not isinstance(r, dict):
        return ["整份不是对象"]
    for k in ("date", "generated", "steps"):
        if k not in r:
            errs.append(f"缺 {k}")
    if "generated" in r:
        # 页面靠它判断路线是什么时候写的；按本机时钟比，晚于现在的就是估算或预填的。
        g = r["generated"]
        t = xlys.parse_time(g.replace("Z", "+00:00")) if isinstance(g, str) and re.match(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", g) else None
        fix = "写盘前运行 python3 scripts/route.py now，照抄它打印的时间，不要估算或预填"
        if not t:
            errs.append(f"generated 不是带时分的合法时间（{g!r}）：{fix}")
        elif t > xlys.now():
            errs.append(f"generated 是 {xlys.iso(t.astimezone(xlys.TZ))}，晚于现在 {xlys.iso()}：{fix}")
    if link_errors is None:
        led, st = app.load_ledger(), app.load_state()
        link_errors = _link_errors(r, app.all_items(led, st), st)
    seen = set()
    for i, s in enumerate(r.get("steps") or []):
        tag = f"steps[{i}]"
        if s.get("id") in link_errors:
            errs.append(f"{tag}.item_ids {link_errors[s.get('id')]}")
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
def _steps(r, marks, items, led, st, link_errors, yesterday=()):
    """页面和次日上下文都以总账为准，只有纯路线可以单靠路线标记结掉。"""
    for s in r.get("steps") or []:
        s = dict(s)
        m = marks.get(s["id"]) or {}
        ids = s.get("item_ids")
        if ids and s["id"] not in link_errors:
            active = [i for i in ids if app.item_bucket(items[i], st)[0] not in ("read", "fold:past") and items[i].get("whose") != "past"]
            if not active:
                continue
            if len(active) != len(ids):
                link_errors[s["id"]] = "混入了可选活动，请拆开后再操作。"
        s["link_error"] = link_errors.get(s["id"])
        s["link_note"] = s["link_error"]
        if s["link_error"]:
            s["status"] = "open"
        elif not ids:
            # 同名只能提示，不能拿昨天的编号代替今天的关联。
            prefix = "前一天同名的一站关联过总账。" if s.get("title") in yesterday else ""
            s["link_note"] = prefix + "这一步只记路线，不改总账。"
            s["status"] = m.get("status") or "open"
        else:
            closed = all(app.is_done(items[i], st, led)[0] or i in st["skip"] for i in ids)
            # 已跳过的成员不再写入，保留本站对其余成员的实际操作。
            skipped = all(i in st["skip"] for i in ids) or (
                m.get("status") == "skip" and any(i in st["skip"] for i in ids))
            s["status"] = ("skip" if skipped else "done") if closed else "open"
            s["link_note"] = f"关联总账 {len(ids)} 条"
            if closed and not m.get("changed"):
                s["link_note"] += "，请在总账中重新打开"
        s["answer"] = m.get("answer") if s["status"] == m.get("status") else None
        yield s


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
    led, st = app.load_ledger(), app.load_state()
    items = app.all_items(led, st)
    link_errors = _link_errors(r, items, st)
    prev = load(rday - dt.timedelta(days=1)) or {}
    yesterday = {s.get("title") for s in prev.get("steps") or [] if s.get("item_ids")}
    steps = sorted(_steps(r, load_marks(rday), items, led, st, link_errors, yesterday), key=lambda x: x.get("order", 99))
    for s in steps:
        dl = xlys.parse_time(s.get("deadline"))
        if dl and len(s["deadline"]) == 10:
            s["left_minutes"] = None
            s["overdue"] = dl.date() < now.date() and s["status"] == "open"
        elif dl:
            left = (dl - now).total_seconds() / 60
            s["left_minutes"] = round(left)
            s["overdue"] = left < 0 and s["status"] == "open"
        if s.get("prepared"):
            s["prepared_name"] = Path(s["prepared"]).name
    pending = [s for s in steps if s["status"] == "open"]
    nxt = next((s for s in pending if not s["link_error"]), pending[0] if pending else None)
    gen = xlys.recorded_time(r.get("generated"), now)   # 未来或不合法的不算，不出负数
    return {"ok": True, "day": day.isoformat(), "now": xlys.iso(now), "route_day": rday.isoformat(), "stale_from": stale_from,
            "generated": r.get("generated"), "age_hours": round((now - gen).total_seconds() / 3600, 1) if gen else None,
            "based_on": r.get("based_on") or {}, "said": r.get("said") or [], "anchors": r.get("anchors") or [],
            "steps": steps, "next": nxt["id"] if nxt else None, "open": len(pending),
            "not_today": r.get("not_today") or [], "waiting": r.get("waiting") or {}, "tomorrow": r.get("tomorrow") or [],
            "errors": validate(r, link_errors)}


def mark(step_id: str, status: str, answer: str | None = None, expected=None) -> dict:
    """这一站：done 走完了 / skip 不用走 / open 重新打开。带着总账里的事一起勾或恢复。"""
    with app.LOCK:
        return _mark(step_id, status, answer, expected)


def _mark(step_id, status, answer, expected):
    if status not in ("done", "skip", "open"):
        raise app.ActionError("状态只能是 done / skip / open")
    b = build()
    if not b.get("ok"):
        raise app.ActionError("今天还没有路线")
    matches = [s for s in b["steps"] if s["id"] == step_id]
    if len(matches) != 1:
        raise app.ActionError("路线站点缺失或编号重复，请先核对。")
    step = matches[0]
    if expected is not None and expected != [b["route_day"], b["generated"], step.get("item_ids")]:
        raise app.ActionError("路线已更新，请刷新后再操作。")
    if step["link_error"]:
        raise app.ActionError(step["link_error"])
    rday = dt.date.fromisoformat(b["route_day"])
    p = xlys.path("route", rday.strftime("%Y%m%d") + ".marks.json")
    marks = load_marks(rday)
    previous = marks.get(step_id) or {}
    led, st = app.load_ledger(), app.load_state()
    items = app.all_items(led, st)
    actions = []
    old = previous.get("status")
    changed = previous.get("changed") or {}
    for iid in step["item_ids"]:
        if status == "open":
            # “再想想”只记回答。重新打开也只撤回本站实际改过、之后没被改写的条目。
            if (not answer and old in ("done", "skip") and changed.get(iid)
                    and changed[iid] == st[old].get(iid, {}).get("at")):
                actions.append((iid, "unskip" if old == "skip" else "reopen", None))
        elif iid not in st["skip"] and not app.is_done(items[iid], st, led)[0]:
            actions.append((iid, status, {"why": "不用做了"} if status == "skip" else None))
    answer_only = status == "open" and answer and step["status"] == "open"
    if step["item_ids"] and not actions and not answer_only:
        raise app.ActionError("这一步已在别处处理，请刷新后在总账中核对。")
    brief.run_actions(actions)
    if status == "open" and not answer:
        marks.pop(step_id, None)
    else:
        after = app.load_state() if actions else {}
        changed = {iid: after[status][iid]["at"] for iid, _, _ in actions}
        marks[step_id] = {"status": status, "answer": answer, "at": xlys.iso(), "changed": changed}
    xlys.write_json(p, marks)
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
        b = app.item_bucket(it, st)[0]
        if b == "read" or b.startswith("fold") or (b == "tray" and it.get("whose") == "past"):
            continue
        open_items.append({"id": it["id"], "title": it["title"], "dom": it.get("dom"), "type": it.get("type"), "due": it.get("due"),
                           "due_note": it.get("due_note"), "source_ref": it.get("source_ref"), "unsure_owner": b == "tray"})
    y = day - dt.timedelta(days=1)
    prev = load(y) or {}
    walked = [{k: s.get(k) for k in ("title", "kind", "status", "answer", "item_ids", "link_error")}
              for s in _steps(prev, load_marks(y), items, led, st, _link_errors(prev, items, st))]
    try:
        days = app.chaoxi_query(day.isoformat(), (day + dt.timedelta(days=30)).isoformat())["days"] if app.chaoxi_on(xlys.load_config()) else []
    except app.ChaoxiError:
        days = (app.latest_raw("chaoxi") or {}).get("days", [])   # 这次没读到：用最近一次读到的
    fixed = [{"time": s.get("time"), "title": s.get("title"), "repeat": s.get("repeat_rule"), "source": s.get("source")}
             for d in days if d.get("date") == day.isoformat() for s in d.get("schedule", [])]
    ahead = [{"date": d["date"], "time": s.get("time"), "title": s.get("title"), "minutes": s.get("duration_minutes"), "note": (s.get("note") or "")[:120]}
             for d in days if d.get("date", "") > day.isoformat() for s in d.get("schedule", [])
             if s.get("repeat_rule") == "none" and not s.get("completed")]
    answers = {k: v for k, v in st.get("skip", {}).items()}
    return {"today": day.isoformat(), "weekday": "一二三四五六日"[day.weekday()], "now": xlys.iso(now), "day_starts_at": f"{DAY_STARTS:02d}:00",
            "recording_note": "AI 摘要不能当作本人的原话或承诺。核对逐字稿的说话人、时间及本人是否明确答应；他人建议和未确认想法别写进 said。",
            "yesterday_route": walked, "not_today_yesterday": (prev or {}).get("not_today") or [],
            "open_items": open_items, "he_said_not_needed": answers,
            "long_running": long_running(),
            "long_running_note": "这些是没人天天催的大事。每一件都要在路线里有着落：今天能动就排成一站，排不进就写进 not_today，说清已经几天没动、离截止还有几天。",
            "chaoxi_today": fixed, "chaoxi_note": "朝夕里重复的作息（起床、睡觉等）是理想作息，不一定照着过，只当参考；一次性的会议和约是真的。",
            "chaoxi_ahead": ahead, "chaoxi_ahead_note": "接下来 30 天朝夕里已经定下的事（考试、约、截止）。这里写着的日期、时刻和地点就是答案，不要再让他核对；只问这里没有的。",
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
        out.append(f"  {mk} [{s['slot']['label']}] {KINDS[s['kind']]}：{s['title']} · {s['link_note']}")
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
    elif cmd == "now":
        print(xlys.iso())
    elif cmd == "today-ok":
        r = load()
        return 0 if r is not None and not validate(r) else 1
    else:
        print(render_text())
    return 0


if __name__ == "__main__":
    sys.exit(main())
