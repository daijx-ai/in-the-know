#!/usr/bin/env python3
"""心里有数 · 精简简报（/api/brief）：按“谁来动”把到点的事分成六组，每件未了结的事恰好落在一组。

  you      需要你动手：必须本人做的最后一步
  say      等你一句话：只需要拍板／回答
  ai       AI 可以接着做：可以交给 Agent 起草／处理，或已有草稿待看
  wait     在等别人：现在不需要你做任何事
  stale    过点了，待你确认：过点超过 3 天、没有了结证据、也没有新动静
  settled  已替你结掉：scripts/settle.py 按证据自动了结的，保留 7 天、可逐条撤回

范围同值班简报（scripts/duty.py）：到下一次交接前要你的，加上交接当天就到点的，以及未定日期、可以提前准备的公司分工。
分组看 duty-notes.json 里 advance[<id>].actor（AI 写），没有时按下面 group_of() 的确定性规则兜底。
每次生成都原子写一份 $DATA/brief-latest.json（外盘拔掉时原生应用读它）；XLYS_BRIEF_NO_WRITE=1 或 --no-write 关掉。

用法：python3 scripts/brief.py [--json] [--no-write]
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import app  # noqa: E402
import dispatch  # noqa: E402
import duty  # noqa: E402
import study  # noqa: E402
import xlys  # noqa: E402

GROUPS = [("you", "需要你动手"), ("say", "等你一句话"), ("ai", "AI 可以接着做"), ("wait", "在等别人"),
          ("stale", "过点了，待你确认"), ("settled", "已替你结掉")]
ACTORS = ("you", "say", "ai", "wait")
SETTLED_DAYS = 7      # 自动了结的保留这么多天可见
_AI_HINT = re.compile(r"(交给|让)\s*(Claude|Codex)", re.I)


# ---------------------------------------------------------------- 分组规则
def group_of(e: dict) -> str:
    """没有 AI 写的 actor 时的兜底（确定性，和 prompts/extract.md 第 7 步说的一致）。"""
    if e.get("claim"):
        return "say"
    a = e.get("advance") or {}
    if a.get("actor") in ACTORS:
        return a["actor"]
    you = (a.get("you") or "").strip()
    if you.startswith("什么都不用做"):
        return "wait"
    if (e.get("title") or "").startswith("拍板："):
        return "say"
    if _AI_HINT.search(you):
        return "ai"
    return "you"


# ---------------------------------------------------------------- 组装
def artifact_of(path: str | None) -> dict | None:
    """只认 $DATA/advance/ 里的文件（和 duty.artifact 一样的边界）。"""
    if not path:
        return None
    base = xlys.path("advance", "x").parent.resolve()
    p = Path(path).expanduser().resolve()
    if base not in p.parents or not p.is_file():
        return None
    return {"name": p.name, "path": str(p)}


def sched_label(date: str | None, time: str | None, now: dt.datetime) -> str:
    """排进朝夕的那一刻怎么说：今天 20:00 / 明天 / 周六 / 12/2。"""
    return duty.when_label(duty.moment(date, time), time, now) if date else "朝夕清单"


def scheduled_of(ids: list, st: dict, now: dt.datetime, items: dict) -> dict | None:
    """这件事在朝夕里排在哪天，到时由朝夕提醒：从这里排进去的（state["sched"]），或者朝夕里原有、还没过那天的日程。
    bundle 只有一个成员会有。"""
    for i in ids:
        sc = st["sched"].get(i) or {}
        cx = (items.get(i) or {}).get("chaoxi") or {}
        if not sc and i not in st["dues"] and (cx.get("date") or "") >= now.date().isoformat() and cx["date"] == items[i].get("due"):
            sc = {**cx, "native": True}
        if sc.get("request_id") or sc.get("native"):
            return {"date": sc.get("date"), "time": sc.get("time") if sc.get("date") else None,
                    "label": sched_label(sc.get("date"), sc.get("time"), now)}
    return None


def native_checklist(ids: list, items: dict, st: dict) -> bool:
    """朝夕清单里原有的事（没有日期）：朝夕接口给它加了日期就撤不回清单，所以这里不给改期，请在朝夕里排。
    朝夕原有的日程（带日期）可以改期：直接改朝夕里那一条（app.native_schedule）。"""
    return app.chaoxi_on(xlys.load_config()) and any(
               (cx := (items.get(i) or {}).get("chaoxi") or {}).get("item_id") and cx.get("kind") != "schedule"
               and not (st["sched"].get(i) or {}).get("request_id") for i in ids)


def _item(e: dict, key: str, now: dt.datetime, horizon: dt.datetime, disp: dict, st: dict, items: dict) -> dict:
    a = e.get("advance") or {}
    ids = e.get("ids") or [e["id"]]
    due = e.get("at")
    at = xlys.parse_time(due)
    clock = e.get("clock")
    when = e.get("when") or "没定日期"
    sch = scheduled_of(ids, st, now, items)
    if sch and sch["date"]:   # 排进朝夕的：时间以排的为准（bundle 里 AI 写的时刻也不盖它）
        clock = sch["time"]
        at = duty.moment(sch["date"], clock)
        due, when = xlys.iso(at), "已排 " + sch["label"]
    d = dispatch.view(disp.get(e["id"]), now)
    art = artifact_of(a.get("artifact")) or (artifact_of(d.get("result_path")) if d["status"] == "done" else None)
    acts = ["done", "skip"]
    if not native_checklist(ids, items, st):
        acts.append("reschedule")
    if key in ("you", "say", "ai") and d["status"] != "running":
        acts.append("dispatch")
    if art:
        acts.append("open_artifact")
    study_how = e.get("note") if items.get(e["id"], {}).get("source") == "study" else None
    you = "请确认这件事是不是你的。" if e.get("claim") else e.get("schedule_note") or a.get("you") or e.get("work_next") or study_how
    return {"id": e["id"], "title": e["title"], "dom": xlys.dom_name(e.get("dom"), xlys.load_config()), "when": when,
            "due": due, "overdue": duty.passed(at, clock, now), "did": a.get("did"), "you": you,
            "blocked": a.get("blocked"), "artifact": art, "evidence": None, "actions": acts, "dispatch": d, "scheduled": sch}


def _settled(st: dict, live: set, now: dt.datetime, disp: dict, notes: dict) -> tuple[list, dict]:
    by_via: dict = {}
    for iid, r in (st.get("auto") or {}).items():
        t = xlys.parse_time(r.get("at"))
        if not t or now - t > dt.timedelta(days=SETTLED_DAYS):
            continue
        by_via.setdefault(r.get("via") or iid, []).append((iid, r))
    rows, ids = [], {}
    adv = notes.get("advance") or {}
    for via, members in by_via.items():
        if via in live or any(i in live for i, _ in members):
            continue   # 又冒出没了结的成员：它在别的组里，这里不再重复
        r = sorted(members, key=lambda x: x[1].get("at") or "")[-1][1]
        due = xlys.parse_time(r.get("due"))
        art = artifact_of((adv.get(via) or {}).get("artifact"))
        rows.append({"id": via, "title": r.get("title") or via, "dom": xlys.dom_name(r.get("dom"), xlys.load_config()),
                     "when": duty.when_label(due, due.strftime("%H:%M") if due and len(r["due"]) > 10 and due.strftime("%H:%M") != "23:59" else None, now) if due else "没定日期",
                     "due": r.get("due"), "overdue": False, "did": (adv.get(via) or {}).get("did"), "you": None, "blocked": None,
                     "artifact": art, "evidence": r.get("evidence"),
                     "actions": ["reopen"] + (["open_artifact"] if art else []),
                     "dispatch": dispatch.view(disp.get(via), now), "scheduled": None, "_at": r.get("at") or ""})
        ids[via] = [i for i, _ in members]
    rows.sort(key=lambda x: (x["_at"], x["due"] or ""), reverse=True)
    for x in rows:
        x.pop("_at")
    return rows, ids


def _new_groups(cfg: dict) -> list:
    """上次读微信时遇到的、还没定怎么看的群（扫描回执里的 new_groups）。后来定过的不再列。"""
    if not cfg["sources"].get("wechat"):
        return []
    row = next((r for r in reversed(xlys.read_jsonl(xlys.path("scanlog.jsonl"))) if r.get("source") == "wechat" and not r.get("halted")), {})
    known = {g for names in (cfg["wechat"].get("tiers") or {}).values() if isinstance(names, list) for g in names} | set(cfg["wechat"].get("skip_chats") or [])
    return [g for g in row.get("new_groups") or [] if isinstance(g, str) and g not in known]


def _raw(d: dict) -> tuple[dict, dict]:
    """返回 (brief, {条目 id: (组, [成员 id])})。成员 id 只在内部用，不进合同。"""
    now = xlys.parse_time(d["now"])
    horizon = xlys.parse_time(d["horizon"])
    led, st, notes = app.load_ledger(), app.load_state(), duty.load_notes()
    items = app.all_items(led, st)
    disp = dispatch.load()
    groups = {k: [] for k, _ in GROUPS}
    idmap = {}
    work = [e for r in d["rooms"] for e in r["loose"] if e.get("work_next")]
    for e in d["need"] + d["soon"] + d.get("backlog", []) + work:
        if e.get("done"):
            continue
        st_d = dispatch.view(disp.get(e["id"]), now)["status"]
        if e.get("backlog"):
            key = "stale"
        elif e.get("work_next") and not e.get("at"):
            key = "ai"  # 可提前准备，未约定日期，不计入当天要他动手的数量
        elif st_d in ("running", "done"):
            key = "ai"    # 已经交给 AI 在做、或做完了草稿待看
        else:
            key = group_of(e)
        groups[key].append(_item(e, key, now, horizon, disp, st, items))
        idmap[e["id"]] = (key, list(e.get("ids") or [e["id"]]))
    live = {e["id"] for e in all_entries(d) if not e.get("done")}
    live |= {i for e in all_entries(d) if not e.get("done") for i in e.get("ids") or []}
    groups["settled"], sids = _settled(st, live, now, disp, notes)
    for k, v in sids.items():
        idmap[k] = ("settled", v)
    # 还没到点的排前面（越近越靠前，没日期的垫底）；过点的排后面，越新的越靠前——过点一周的旧事不该压在今晚的事上面
    for k in ("you", "say", "ai", "wait", "stale"):
        ahead = sorted((x for x in groups[k] if not x["overdue"]), key=lambda x: x["due"] or "9999")
        past = sorted((x for x in groups[k] if x["overdue"]), key=lambda x: x["due"] or "", reverse=True)
        groups[k] = ahead + past
    counts = {k: len(v) for k, v in groups.items()}

    # 最该先处理的一件：you/say 里最近要到点、还没过点的；都过点了就取过点最早的
    pool = groups["you"] + groups["say"]
    ahead = [x for x in pool if not x["overdue"]]
    nxt = min(ahead, key=lambda x: (x["due"] or "9999", x in groups["say"])) if ahead else (min(pool, key=lambda x: x["due"] or "9999") if pool else None)

    handover = duty.when_label(horizon, horizon.strftime("%H:%M"), now)
    parts = ([f"{counts['you']} 件要你动手"] if counts["you"] else []) + ([f"{counts['say']} 件等你一句话"] if counts["say"] else [])
    scope = "已收录的事项里" if d.get("stale_note") or d.get("gaps") else ""
    cfg = xlys.load_config()
    connected = [xlys.SOURCE_NAMES[s].split("（")[0] for s in xlys.SOURCES if cfg["sources"].get(s)]
    line = f"到{handover} 前，" + ("，".join(parts) if parts else scope + "没有必须由你处理的事") + "。"
    if not connected and not any(counts.values()):
        line = "还没接上任何来源，所以这里是空的。"
    later = [x for x in pool if x["due"] and xlys.parse_time(x["due"]) > horizon]
    if later:
        line += f"其中 {len(later)} 件是{duty.when_label(horizon, None, now)}到点的，要准备的话今天动手。"
    b = {"ok": True, "generated": xlys.iso(now), "scan_at": d.get("notes_at"),
         "stale_scan": bool(d.get("stale_note")), "stale_note": d.get("stale_note"),
         "rescan": bool(d.get("rescan")), "chaoxi": app.chaoxi_on(cfg),
         "setup": {"sources": connected, "new_groups": _new_groups(cfg), "prompt": f"打开 {xlys.SRC_DIR / 'prompts' / 'setup.md'}，照着它一步步帮我把心里有数接上微信。"},
         "study": study.summary(st, led), "handover": handover, "headline": line, "counts": counts, "next": nxt,
         "groups": [{"key": k, "title": t, "items": groups[k]} for k, t in GROUPS]}
    return b, idmap


def all_entries(d: dict) -> list:
    out = list(d["need"]) + list(d["soon"]) + list(d.get("backlog", []))
    for r in d["rooms"]:
        for k in ("later", "loose", "claims"):
            out += r[k]
    return out


def find_entry(iid: str) -> dict | None:
    """派单用：按条目 id（单条或 bundle）找到值班简报里那一件，带 advance。"""
    d = duty.build_duty()
    return next((e for e in all_entries(d) if e["id"] == iid and not e.get("done")), None)


def from_duty(d: dict, write_latest: bool = True) -> dict:
    b, _ = _raw(d)
    if write_latest and os.environ.get("XLYS_BRIEF_NO_WRITE") != "1":
        xlys.write_json(xlys.path("brief-latest.json"), b)
    return b


def build(write_latest: bool = True) -> dict:
    return from_duty(duty.build_duty(), write_latest)


# ---------------------------------------------------------------- 动作
ACTS = ("done", "skip", "reschedule", "tomorrow", "reopen", "settle_stale_all")   # tomorrow：旧客户端兼容，只改本地日期
WHENS = ("tonight", "tomorrow", "weekend", "nextmon", "date")
TONIGHT = "20:00"


def resolve_when(when: str | None, date: str | None = None, time: str | None = None,
                 now: dt.datetime | None = None) -> tuple[str, str | None]:
    """改期选项 → (日期, 时刻或 None)。只算日期，不替他排时间：时间表在朝夕。"""
    now = now or xlys.now()
    today, wd = now.date(), now.weekday()   # 周一 = 0
    if when == "tonight":
        if now.strftime("%H:%M") >= TONIGHT:
            raise app.ActionError(f"已经过了今晚 {TONIGHT}，换明天或选个日期")
        return today.isoformat(), TONIGHT
    if when == "tomorrow":
        return (today + dt.timedelta(days=1)).isoformat(), None
    if when == "weekend":      # 本周六；今天已经是周六、周日就排下周六
        return (today + dt.timedelta(days=5 - wd if wd < 5 else 12 - wd)).isoformat(), None
    if when == "nextmon":      # 下周一；周日就是明天
        return (today + dt.timedelta(days=7 - wd)).isoformat(), None
    if when == "date":
        try:
            d = dt.date.fromisoformat(str(date or ""))
        except ValueError:
            raise app.ActionError("日期格式应为 YYYY-MM-DD")
        t = (time or "").strip() or None
        if t:
            m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", t)
            if not m:
                raise app.ActionError("时刻格式应为 HH:MM")
            t = f"{int(m.group(1)):02d}:{m.group(2)}"
        if d < today or (d == today and t and t <= now.strftime("%H:%M")):
            raise app.ActionError("不能排到已经过去的时间")
        return d.isoformat(), t
    raise app.ActionError("改期要选：今晚 / 明天 / 本周末 / 下周一 / 选日期")


def run_actions(steps: list) -> int:
    """按顺序调 app.apply_action(id, 动作, payload)；中途失败就把已经做的撤回去再报错。"""
    n = 0
    try:
        for i, action, payload in steps:
            app.apply_action(i, action, payload)
            n += 1
    except Exception as err:
        for undone in range(n):
            try:
                app.undo()
            except Exception as rollback_error:
                raise app.ActionError(f"部分操作失败，还有 {n - undone} 条未能撤回，请核对总账和朝夕。") from rollback_error
        if n and isinstance(err, (app.ActionError, app.ChaoxiError)):
            raise type(err)(f"第 {n + 1} 条失败，已撤回前 {n} 条。{err}") from err
        raise
    return n


def _each(ids: list, action: str, payload: dict | None) -> int:
    return run_actions([(i, action, payload) for i in ids])


def act(iid: str | None, what: str, body: dict | None = None) -> dict:
    body = body or {}
    if what not in ACTS:
        raise app.ActionError(f"不认识的动作：{what}")
    with app.LOCK:
        d = duty.build_duty()
        b, idmap = _raw(d)
        st = app.load_state()
        led = app.load_ledger()
        items = app.all_items(led, st)
        # 值班页为展示会过滤不在当前列表里的成员，动手前还要看原分组。
        targets = {k for k, (key, _) in idmap.items() if key == "stale"} if what == "settle_stale_all" else {iid}
        if what != "reopen":
            for group in duty.load_notes()["bundles"]:
                if group.get("id") in targets and any(m not in items for m in group.get("ids") or []):
                    raise app.ActionError("简报分组里有事项在总账中缺失，未修改，请先核对。")
        if what == "settle_stale_all":
            stale = [x for x in idmap.items() if x[1][0] == "stale"]
            ids = [i for _, (_, m) in stale for i in m if i in items and i not in st["skip"]]
            if not ids:
                raise app.ActionError("没有过点核不到的事")
            n = _each(ids, "skip", {"why": "不用做了"})
            label = f"过点核不到的 {len(stale)} 件记为不用做了"
        else:
            if not iid:
                raise app.ActionError("缺 id")
            key, members = idmap.get(iid, (None, None))
            if key is None and what != "reopen":
                # 改期到交接之后的事不在今天的简报里，但早间推送的编号还指着它：照样能完成／不用做／再改期
                e = next((e for e in all_entries(d) if e["id"] == iid and not e.get("done")), None)
                if e:
                    key, members = "later", list(e.get("ids") or [iid])
            if what == "reopen":
                auto = st.get("auto") or {}
                members = [m for m, r in auto.items() if (r.get("via") or m) == iid] or ([iid] if iid in auto or iid in st["done"] else [])
                if not members:
                    raise app.ActionError("这件事没有被了结，不用重新打开")
                n = _each(members, "reopen", None)
                label = f"已放回去：{_title(iid, b)}；以后不再自动了结它"
            else:
                if key is None or key == "settled":
                    raise app.ActionError(f"简报里没有这件没了结的事：{iid}")
                if not members or any(m not in items for m in members):
                    raise app.ActionError("这件事尚未关联总账，未修改。")
                todo = [m for m in members if not app.is_done(items[m], st, led)[0]]
                if what == "done":
                    n = _each(todo, "done", None)
                    label = f"完成了：{_title(iid, b)}"
                elif what == "skip":
                    n = _each(todo, "skip", {"why": "不用做了"})
                    label = f"记为不用做了：{_title(iid, b)}"
                elif what == "reschedule":
                    n, label = _reschedule(iid, members, todo, items, st, body)
                else:
                    tomorrow = (xlys.now().date() + dt.timedelta(days=1)).isoformat()
                    n = _each(todo, "setdue", {"date": tomorrow})
                    label = f"改到明天：{_title(iid, b)}"
        if n:
            app.squash_undo(n, label)
    return {**build(), "label": label}


def _reschedule(iid: str, members: list, todo: list, items: dict, st: dict, body: dict) -> tuple[int, str]:
    """改期 = 排进朝夕的某一天。一件事在朝夕里只有一条：

    - 单条：app.apply_action(schedule)；朝夕原有的日程、排过的都走 update，没排过的 capture。
    - bundle：只给一个成员建朝夕日程（已经排过的那个成员优先，否则第一个没做完的），
      所有成员记同样的 dues，让值班简报把这件事整体挪到那天。
    朝夕写失败：apply_action 抛错、本地不改；后面的 setdue 不会跑。
    """
    date, time = resolve_when(body.get("when"), body.get("date"), body.get("time"))
    if not todo:
        raise app.ActionError("这件事的各部分都已经做完了")
    if native_checklist(members, items, st):
        raise app.ActionError("这件事在朝夕清单里还没有日期，请在朝夕里给它排日期")
    sched = lambda m: (st["sched"].get(m) or {}).get("request_id") or (st["sched"].get(m) or {}).get("native")
    holder = (next((m for m in todo if sched(m)), None)
              or next((m for m in todo if app.native_schedule(items[m], st)), None) or todo[0])
    steps = [(holder, "schedule", {"date": date, "time": time, "duration": 0})]
    if len(members) > 1:
        steps += [(m, "setdue", {"date": date}) for m in members if m in items]
    n = run_actions(steps)
    sc = app.load_state()["sched"].get(holder) or {}
    if not sc.get("native") and not sc.get("request_id"):   # 没装朝夕：只记在这里
        return n, f"已改到 {sched_label(date, time, xlys.now())}"
    if sc.get("native"):   # 改的是朝夕原有那条：没给时刻就沿用原来的
        return n, f"已改到 {sched_label(date, sc.get('time'), xlys.now())} · 朝夕里那条也改了"
    return n, f"已排进朝夕：{sched_label(date, time, xlys.now())}"


def _title(iid: str, b: dict) -> str:
    for g in b["groups"]:
        for x in g["items"]:
            if x["id"] == iid:
                return x["title"][:24]
    return iid


# ---------------------------------------------------------------- 文字
def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if "--no-write" in argv:
        os.environ["XLYS_BRIEF_NO_WRITE"] = "1"
    b = build()
    if "--json" in argv:
        print(json.dumps(b, ensure_ascii=False, indent=1))
        return 0
    print(b["headline"])
    print("counts:", json.dumps(b["counts"], ensure_ascii=False), "· stale_scan:", b["stale_scan"], "· scan_at:", b["scan_at"])
    if b["next"]:
        print("next:", b["next"]["when"], "·", b["next"]["title"])
    for g in b["groups"]:
        print(f"\n[{g['key']}] {g['title']}（{len(g['items'])}）")
        for x in g["items"]:
            tail = f"  ← {x['evidence']}" if x.get("evidence") else ""
            print(f"  · {x['when']} · {x['title']} ({x['id']}){tail}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
