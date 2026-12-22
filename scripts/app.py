"""心里有数 · 服务端逻辑：生成页面数据、处理动作、写朝夕、漏网核查、刷新。

serve.py 只做 HTTP；这里的函数都可以在测试里直接调用（XLYS_DATA_DIR 指向临时目录）。
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import math
import os
import random
import re
import string
import subprocess
import sys
import fcntl
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xlys  # noqa: E402

SCRIPTS = Path(__file__).resolve().parent
UNDO_MAX = 50
SRC_SHORT = {"chaoxi": "朝夕", "minutes": "录音", "files": "学校资料目录", "wechat": "微信", "mail": "邮箱", "assistant": "助理目录", "company": "公司飞书", "chats": "AI 对话", "xxt": "学习通", "study": "考试排期", "manual": "随手记"}
class _Lock:
    """进程内可重入，再加一把跨进程的文件锁：每日扫描里跑的 settle.py 和本地服务是两个进程，都会读改写 state.json。"""

    def __init__(self):
        self._t, self._n, self._fh = threading.RLock(), 0, None

    def __enter__(self):
        self._t.acquire()
        if self._n == 0:
            try:
                self._fh = open(xlys.path(".lock"), "w")
                fcntl.flock(self._fh, fcntl.LOCK_EX)
            except OSError:
                self._fh = None   # 锁文件建不了就退回只有进程内的锁
        self._n += 1
        return self

    def __exit__(self, *exc):
        self._n -= 1
        if self._n == 0 and self._fh:
            try:
                fcntl.flock(self._fh, fcntl.LOCK_UN)
            finally:
                self._fh.close()
                self._fh = None
        self._t.release()


LOCK = _Lock()


# ---------------------------------------------------------------- state
def blank_state() -> dict:
    return {"version": 1, "done": {}, "reopened": {}, "skip": {}, "dropped": {}, "sched": {}, "dues": {}, "order": None,
            "accepted": {}, "rejected": {}, "rescued": {}, "rules": [], "misses": [], "mm_ack": {}, "added": {},
            "paused": {}, "chaoxi_log": [], "auto": {}, "kept": {}}


def load_state() -> dict:
    s = xlys.read_json(xlys.path("state.json")) or {}
    b = blank_state()
    b.update(s)
    if b["sched"]:
        follow_chaoxi(b, load_ledger())
    return b


def follow_chaoxi(st: dict, led: dict) -> None:
    """排好之后他又在朝夕里改了时间、或者删掉了：以朝夕为准。只认排好之后才读到的那次。"""
    for iid, sc in list(st["sched"].items()):
        link = led["links"].get(sched_key(sc)) or {}
        if (link.get("observed_at") or "") <= (sc.get("at") or ""):
            continue
        if link.get("gone"):
            st["sched"].pop(iid)   # 只是这条安排没了，事情还在，回到原来的日期
        elif (link.get("item_id") and sc.get("item_id") in (None, link["item_id"]) and isinstance(link.get("completed"), bool)
                and (link.get("date"), link.get("time")) != (sc.get("date"), sc.get("time"))):
            st["sched"][iid] = {**sc, "date": link.get("date"), "time": link.get("time")}


def save_state(s: dict) -> None:
    xlys.write_json(xlys.path("state.json"), s)


def load_undo() -> list:
    return xlys.read_json(xlys.path("undo.json")) or []


def save_undo(u: list) -> None:
    xlys.write_json(xlys.path("undo.json"), u[-UNDO_MAX:])


def load_ledger() -> dict:
    led = xlys.read_json(xlys.path("ledger.json")) or {}
    led.setdefault("items", {})
    led.setdefault("links", {})
    led.setdefault("mismatches", {})
    return led


def rid(prefix: str) -> str:
    return f"{prefix}-{xlys.stamp()}-{''.join(random.choices(string.ascii_lowercase + string.digits, k=5))}"


# ---------------------------------------------------------------- helpers
def day_label(date: str | None, today: dt.date) -> str:
    if not date:
        return "不定日期"
    d = dt.date.fromisoformat(date)
    n = (d - today).days
    return {0: "今天", 1: "明天", 2: "后天"}.get(n, f"{d.month}/{d.day}")


def all_items(led: dict, st: dict) -> dict:
    items = {k: dict(v) for k, v in led.get("items", {}).items()}
    for k, v in st.get("added", {}).items():
        items[k] = dict(v)
    return items


def scheduled_completion(iid: str, st: dict, led: dict) -> bool | None:
    """只认当前排期那一次。None 表示没有可靠证据，不能当作未勾或已勾。"""
    sc = st["sched"].get(iid) or {}
    link = led.get("links", {}).get(sched_key(sc)) or {}
    day, item_id = sc.get("date"), link.get("item_id")
    if not item_id or link.get("date") != day or not isinstance(link.get("completed"), bool):
        return None
    if sc.get("item_id") and item_id != sc["item_id"]:
        return None
    if day:
        if (link.get("repeat_rule") != "none" or link.get("checklist")
                or not str(link.get("occurrence_id") or "").startswith(f"{item_id}:")):
            return None
    elif not link.get("checklist"):
        return None
    # 旧版关联没有查询时间。重新打开或撤销后，必须有更晚的查询才可再认定完成。
    observed = link.get("observed_at")
    reopened = st["reopened"].get(iid)
    kept = (st["kept"].get(iid) or {}).get("at")
    # 撤销自动了结只撤本地状态。朝夕可能还留着那次自动打的勾。
    if kept and kept >= (sc.get("at") or "") and kept > (reopened or "") and link["completed"]:
        return None
    if reopened and (not observed or observed <= reopened):
        return None
    if observed and observed < (sc.get("at") or ""):
        return None
    return link["completed"]


def schedule_note(iid: str, st: dict, led: dict, today: str) -> str:
    sc = st["sched"].get(iid) or {}
    if sc.get("date") and sc["date"] < today and scheduled_completion(iid, st, led) is None:
        return "朝夕的完成状态未核实，暂留待办。"
    return ""


def is_done(it: dict, st: dict, led: dict) -> tuple[bool, str | None]:
    iid = it["id"]
    if iid in st["done"]:
        return True, st["done"][iid].get("at")
    if iid in st.get("auto", {}):   # 有证据、被自动了结的（scripts/settle.py）：和完成同义，可 reopen
        return True, st["auto"][iid].get("at")
    if iid in st["skip"]:   # “不用做”会在朝夕里勾掉那一条，读回来的勾不能算成做完了
        return False, None
    if iid in st["sched"] and scheduled_completion(iid, st, led) is True:
        return True, None
    receipt = it.get("xxt_progress") or {}
    if (it.get("whose") == "past" and receipt.get("status") in ("已提交", "已批阅", "待批阅", "已完成")
            and not st.get("reopened", {}).get(iid) and not st.get("kept", {}).get(iid)):
        return True, None  # 只改变本地显示。用户的朝夕日程和手动状态保留。
    if it.get("src_done"):
        ro = st["reopened"].get(iid)
        if ro and (it.get("last_seen") or "") <= ro:
            return False, None
        return True, None
    return False, None


def latest_raw(source: str) -> dict | None:
    d = xlys.path("raw", source, "x").parent
    if source in ("chats", "company", "minutes", "xxt"):
        return xlys.read_json(d / "latest.json")
    files = sorted(f for f in d.glob("2*.json"))
    return xlys.read_json(files[-1]) if files else None


def sched_key(sc: dict) -> str | None:
    """state["sched"] 一条在 ledger["links"] 里的键：自己写进朝夕的按 request_id；朝夕原有日程改期的按 cx:<item_id>。"""
    if sc.get("request_id"):
        return sc["request_id"]
    return "cx:" + sc["item_id"] if sc.get("native") and sc.get("item_id") else None


def native_schedule(it: dict, st: dict) -> bool:
    """朝夕里本来就有的、带日期的日程（不是心里有数写进去的）：改期就直接改朝夕里这一条，不另建。"""
    cx = it.get("chaoxi") or {}
    return bool(cx.get("item_id") and cx.get("kind") == "schedule" and not (st["sched"].get(it["id"]) or {}).get("request_id"))


def chaoxi_link(it: dict, st: dict) -> dict | None:
    """这件挂念在朝夕里对应哪条：排进过朝夕的那条，或者来源本来就是朝夕。"""
    sc = st["sched"].get(it["id"]) or {}
    if sc.get("request_id"):
        return {"target": {"capture_request_id": sc["request_id"]}}
    item_id = sc.get("item_id") if sc.get("native") else (it.get("chaoxi") or {}).get("item_id")
    return {"target": {"item_id": item_id}} if item_id else None


# ---------------------------------------------------------------- view
def item_bucket(it: dict, st: dict) -> tuple[str, str]:
    if it.get("source") == "manual":
        return ("read" if it["type"].startswith("read_") else "ledger"), "你自己记的"
    return xlys.bucket(it, st)


def build_view() -> dict:
    cfg = xlys.load_config()
    led = load_ledger()
    st = load_state()
    at = xlys.now()
    today = at.date()
    items = all_items(led, st)
    scanlog = xlys.read_jsonl(xlys.path("scanlog.jsonl"))
    sources = xlys.source_status(scanlog, cfg, at, led)

    page_items, reads, tray, folded = [], [], [], {k: [] for k in xlys.FOLD_GROUPS}
    done_map, done_today = {}, []
    for it in sorted(items.values(), key=lambda x: x.get("first_seen") or ""):
        b, reason = item_bucket(it, st)
        src = SRC_SHORT.get(it["source"], it["source"])
        extra = [r for r in it.get("refs", []) if r.get("source") != it["source"]]
        if b == "ledger":
            why = list(it.get("why") or [])
            if it.get("change") and not any("变更" in w for w in why):
                why.append("变更 +4")
            if it.get("mention") and not any("点名" in w for w in why):
                why.append("点名 +4")
            ref = it.get("source_ref") or ""
            if it["source"] == "minutes" and it.get("rec"):
                ref = f"「{it['rec']}」"
            elif it["source"] == "chaoxi":
                ref = "朝夕清单"
            if it.get("chat_progress"):
                import dialogues
                evidence = it["chat_progress"]
                origin = dialogues.PROVIDERS.get(evidence["ref"].split(":")[0], "AI 对话")
                if it["source"] == "chats":
                    ref = origin + " · " + (evidence.get("at") or "消息时间待核")
                else:
                    src += " + " + origin
            if extra:
                src += " + " + " + ".join(sorted({SRC_SHORT.get(r["source"], r["source"]) for r in extra}))
                ref += " · " + " · ".join(r["source_ref"] for r in extra)
            done, when = is_done(it, st, led)
            pi = {"id": it["id"], "t": it["title"], "type": it["type"], "dom": it.get("dom") or "个人",
                  "due": it.get("due"), "chg": it.get("change"), "dueNote": it.get("due_note") or "", "why": why,
                  "src": src, "ref": ref, "quote": it.get("quote") or "", "history": it.get("history") or [],
                  "chaoxi": bool(chaoxi_link(it, st)), "reason": reason,
                  "capNote": f"来自心里有数 · {SRC_SHORT.get(it.get('source'), '')}"}
            if not done and it["id"] not in st["skip"]:
                pi["dueNote"] = schedule_note(it["id"], st, led, today.isoformat()) or pi["dueNote"]
            page_items.append(pi)
            if done:
                t = xlys.parse_time(when) if when else None
                done_map[it["id"]] = t.strftime("%H:%M") if t else "朝夕里已删掉" if it.get("src_gone") else "朝夕里已勾"
                if t and t.date() == today:
                    done_today.append(it["id"])
        elif b == "read":
            reads.append({"id": it["id"], "kind": "opp" if it["type"] == "read_opp" or xlys.invitation(it) else "learn", "t": it["title"],
                          "where": it.get("source_ref") or "", "src": src,
                          "window": it.get("due_note") or (it["due"][5:].replace("-", "/") if it.get("due") else "")})
        elif b == "tray":
            tray.append({"id": it["id"], "title": it["title"], "rec": it.get("rec") or it.get("source_ref"),
                         "src": src, "reason": reason, "quote": it.get("quote") or ""})
        else:
            g = b.split(":", 1)[1]
            folded[g].append({"id": it["id"], "rec": it.get("rec") or it.get("source_ref") or src, "text": it["title"],
                              "reason": reason, "src": src})

    # 朝夕今天
    raw = latest_raw("chaoxi")
    days = (raw or {}).get("days", [])
    whereabouts = led.get("whereabouts") or cfg.get("whereabouts")
    mms = xlys.routine_conflicts(days, whereabouts, cfg.get("routine_conflicts", {}))
    mms += xlys.due_conflicts([items[k] for k in items if not k.startswith("U")])
    mms += [m for m in led.get("mismatches", {}).values() if not m.get("resolved")]
    stale_titles = set()
    for m in mms:
        if m.get("kind") == "routine" and m["id"] not in st["mm_ack"] and m["id"] not in st["paused"]:
            stale_titles |= set(m.get("titles", []))
    mismatches = [m for m in mms if m["id"] not in st["mm_ack"]]
    today_s = today.isoformat()
    tl = []
    seen_crid, seen_ids = set(), set()
    for d in days:
        if d.get("date") != today_s:
            continue
        for s in d.get("schedule", []):
            if s.get("capture_request_id"):
                seen_crid.add(s["capture_request_id"])
            seen_ids.add(s.get("id"))
            tl.append({"time": s.get("time"), "title": s.get("title"), "tentative": s.get("tentative"),
                       "completed": s.get("completed"), "stale": s.get("title") in stale_titles})
    for iid, sc in st["sched"].items():
        if (sc.get("date") == today_s and sc.get("time") and iid in items
                and not (sc.get("request_id") in seen_crid or sc.get("native") and sc.get("item_id") in seen_ids)):
            tl.append({"time": sc["time"], "title": items[iid]["title"], "pending": True})
    tl.sort(key=lambda x: x.get("time") or "99")
    chaoxi_day_ok = any(d.get("date") == today_s for d in days)

    n_cands = sum(1 for it in items.values() if it.get("source") != "manual")
    n_folded = sum(len(v) for v in folded.values())
    misses = {"source": sum(1 for m in st["misses"] if m.get("result") == "source"),
              "none": sum(1 for m in st["misses"] if m.get("result") == "none")}
    D = {"now": xlys.iso(at), "today": today_s, "sources": sources, "items": page_items, "reads": reads, "tray": tray,
         "folded": folded, "candidates_total": n_cands, "candidates_folded": n_folded,
         "mismatches": mismatches, "today_chaoxi": tl, "chaoxi_today_ok": chaoxi_day_ok,
         "refresh": refresh_status(), "automation": bool(cfg.get("automation_id")),
         "automation_minutes": cfg.get("automation_minutes", 15), "ledger_updated": led.get("updated"),
         "chaoxi_on": chaoxi_on(cfg), "work_name": xlys.dom_name("实习", cfg), "chaoxi_qa": bool(cfg.get("chaoxi_args"))}
    S = {"order": st.get("order"), "dropped": {k: v["cond"] for k, v in st["dropped"].items()},
         "sched": {k: {"label": day_label(v.get("date"), today) + (f" {v['time']}" if v.get("time") and v.get("date") else ""), "date": v.get("date"), "time": v.get("time"), "duration": v.get("duration")}
                   for k, v in st["sched"].items()},
         "done": done_map, "doneToday": done_today, "skip": {k: v["why"] for k, v in st["skip"].items()},
         "dues": dict(st["dues"]), "mmDone": {k: 1 for k in st["mm_ack"]}, "misses": misses,
         "undo": len(load_undo()), "undoLabel": (load_undo() or [{}])[-1].get("label")}
    return {"D": D, "S": S}


# ---------------------------------------------------------------- 朝夕
class ChaoxiError(Exception):
    pass


class ChaoxiGone(ChaoxiError):
    """朝夕里已经没有这一条了。"""


def chaoxi_on(cfg: dict) -> bool:
    """装了朝夕、也没关掉。没有朝夕时，完成、改期、撤销都只记在本机，到点由菜单栏应用提醒。"""
    return bool(cfg["sources"].get("chaoxi"))


def chaoxi_run(mode: str, payload: dict, cfg: dict | None = None, dry: bool = False) -> dict:
    cfg = cfg or xlys.load_config()
    cmd = [cfg["chaoxi_bin"], mode, *(["--dry-run"] if dry else []), *cfg.get("chaoxi_args", [])]
    try:
        p = subprocess.run(cmd, input=json.dumps(payload, ensure_ascii=False), capture_output=True, text=True, timeout=60)
    except Exception as e:  # noqa: BLE001
        raise ChaoxiError(f"调用朝夕失败：{e}")
    try:
        r = json.loads(p.stdout.strip())
    except json.JSONDecodeError:
        raise ChaoxiError(f"朝夕返回看不懂：{(p.stdout or p.stderr)[:200]}")
    return r


def chaoxi_query(frm: str, to: str, cfg: dict | None = None) -> dict:
    r = chaoxi_run("--query", {"from": frm, "to": to}, cfg)
    if not r.get("ok"):
        raise ChaoxiError(r.get("error") or "朝夕查询失败")
    return r


def chaoxi_peek(target: dict, cfg: dict | None = None) -> dict | None:
    """按编号看朝夕里这一条现在的样子：哪天、几点、勾没勾、revision。已经没有了返回 None。

    用 --change --dry-run：只预演、不保存。--query 一次最多查 31 天，排得更远的查不到。"""
    r = chaoxi_run("--change", {"request_id": rid("xlys-peek"), "op": "complete", "target": target, "source": "cli"}, cfg, dry=True)
    v = r.get("before") or r.get("current")
    if not isinstance(v, dict) or not v.get("id"):
        if r.get("status") == "not_found":
            return None
        raise ChaoxiError(f"没能在朝夕里核对这一条：{r.get('error') or r.get('status')}")
    out = {"item_id": v["id"], "revision": v.get("revision"), "repeat": v.get("repeat_rule") or "none", "date": None, "time": None,
           "duration": v.get("duration_minutes") or 0, "tentative": bool(v.get("tentative")), "readonly": bool(v.get("feishu_readonly"))}
    if v.get("type") == "checklist":
        return {**out, "checklist": True, "completed": bool(v.get("checklist_completed"))}
    if out["repeat"] != "none":
        return {**out, "date": v.get("date"), "time": v.get("time"), "completed": None}
    # 一次性的事：编号和勾都记在原来那天；“只改这一次”挪到的时间另记在 postponed
    date, _, time = ((v.get("postponed") or {}).get(v.get("date")) or "").partition(" ")
    return {**out, "date": date or v.get("date"), "time": time or v.get("time"), "occurrence_id": f"{v['id']}:{v.get('date')}",
            "completed": v.get("date") in (v.get("completed_days") or [])}


def chaoxi_change(op: str, link: dict, extra: dict | None = None, cfg: dict | None = None) -> dict:
    cfg = cfg or xlys.load_config()
    loc = chaoxi_peek(link["target"], cfg)
    if not loc:
        raise ChaoxiGone("朝夕里已经没有这一条了（可能被删掉）。本地没有改动。")
    if op == "complete" and loc.get("completed") or op == "reopen" and loc.get("completed") is False:
        return {"skipped": True, "loc": loc, "receipt": {}, "payload": {}}
    target = dict(link["target"])
    # 日程（不论是否重复）的完成／重开都要用 occurrence_id：真实朝夕对带日期的一次性事项用 item_id 会回 invalid（11-25 实测）
    if loc.get("occurrence_id") and op in ("complete", "reopen"):
        target = {"occurrence_id": loc["occurrence_id"]}
    payload = {"request_id": rid("xlys-chg"), "op": op, "target": target, "source": "cli"}
    if loc.get("revision"):
        payload["if_match"] = loc["revision"]
    payload.update(extra or {})
    r = chaoxi_run("--change", payload, cfg)
    check_receipt(r, "change")
    want = ((extra or {}).get("fields") or {}).get("date")
    if r.get("status") == "no_change" and want and want != loc.get("date"):
        raise ChaoxiError("这条在朝夕里被单独改过时间，请在朝夕里改。本地没有改动。")
    return {"receipt": r, "payload": payload, "loc": loc}


def check_receipt(r: dict, kind: str) -> None:
    status = r.get("status")
    if status == "conflict":
        raise ChaoxiError("朝夕里这一条刚被改过，或者窗口里正在编辑它。请去朝夕看一眼再试。本地没有改动。")
    if status == "forbidden":
        raise ChaoxiError("这条是飞书同步来的，朝夕不允许改。本地没有改动。")
    ok = r.get("ok") and r.get("saved") is True
    if kind == "capture":
        # 真实朝夕的新建回执是 ok + status=created，不带 saved 字段（11-25 实测：写进去了却被当成失败）
        ok = bool(r.get("ok")) and status in ("created", "already_processed") and r.get("saved") is not False
    if not ok:
        raise ChaoxiError(f"朝夕没有确认保存（status={status}）：{r.get('error') or ''} 本地没有改动。")


def capture_payload(it: dict, date: str | None, time: str | None, duration: int) -> dict:
    p = {"request_id": f"xlys-{it['id']}-{xlys.stamp()}", "title": it["title"], "source": "cli", "repeat_rule": "none",
         "note": f"来自心里有数 · {SRC_SHORT.get(it.get('source'), '')}"}
    if date:
        p["date"] = date
        if time:
            p["time"] = time
            if duration:
                p["duration_minutes"] = int(duration)
    return p


# ---------------------------------------------------------------- actions
class ActionError(Exception):
    pass


def _rule_from(it: dict) -> dict:
    prefix = str(it.get("source_ref") or "").split("·")[0]
    return {"source": it.get("source"), "type": it.get("type"), "ref_prefix": prefix or None, "created": xlys.iso(),
            "label": "跟我没关系", "from": it["id"]}


def apply_action(iid: str | None, action: str, payload: dict | None) -> dict:
    payload = payload or {}
    with LOCK:
        cfg = xlys.load_config()
        led = load_ledger()
        st = load_state()
        before = copy.deepcopy(st)
        items = all_items(led, st)
        it = items.get(iid) if iid else None
        if action not in ("add", "mm_ack", "pause", "order") and it is None:
            raise ActionError(f"找不到这件挂念：{iid}")
        cx_link = chaoxi_link(it, st) if it and chaoxi_on(cfg) else None
        at = xlys.iso()
        today = xlys.now().date()
        inverse: list = []
        label = ""
        extra_resp = {}

        if action == "done":
            link = cx_link
            st["done"][iid] = {"at": at}
            st["dropped"].pop(iid, None)
            label = f"完成了：{it['title'][:16]}"
            if link:
                if _tick(link, inverse, st, cfg):
                    st["done"][iid]["chaoxi"] = True
                    label += " · 朝夕里也勾了"
                else:
                    label += " · 朝夕里已经没有这条"
        elif action == "reopen":
            link = cx_link
            was = st["done"].pop(iid, None)
            was_auto = st["auto"].pop(iid, None)
            if was_auto:   # 撤回自动了结：以后任何一轮都不再自动了结这一条
                st["kept"][iid] = {"at": at, "evidence": was_auto.get("evidence")}
            if it.get("src_done") or it.get("xxt_progress") or (was or {}).get("chaoxi") or link:
                st["reopened"][iid] = at
            label = "已重新打开，回到列表里"
            if link:
                label += _untick(link, inverse, st, cfg)
        elif action == "skip":
            why = payload.get("why")
            if why not in ("跟我没关系", "不用做了", "别人做了"):
                raise ActionError("不用做的原因只能是：跟我没关系 / 不用做了 / 别人做了")
            link = cx_link
            st["skip"][iid] = {"why": why, "at": at}
            st["dropped"].pop(iid, None)
            if why == "跟我没关系" and it.get("source") != "manual":
                st["rules"].append(_rule_from(it))
                label = f"已记下：跟你没关系。以后「{SRC_SHORT.get(it['source'])}」里同一处来的同类事会先折叠，并写明理由"
            else:
                label = f"已记为“{why}”——不算完成"
            if link and _tick(link, inverse, st, cfg):   # 不勾掉的话，朝夕到点还会提醒
                st["skip"][iid]["chaoxi"] = True
                label += " · 朝夕里也勾掉了，不再提醒"
        elif action == "unskip":
            was = st["skip"].pop(iid, None)
            st["rules"] = [r for r in st["rules"] if r.get("from") != iid]
            label = "已放回列表"
            link = cx_link
            if link and (was or {}).get("chaoxi"):
                st["reopened"][iid] = at
                label += _untick(link, inverse, st, cfg)
        elif action == "drop":
            cond = (payload.get("cond") or "").strip()
            if not cond:
                raise ActionError("放下要选一个再出现的条件")
            st["dropped"][iid] = {"cond": cond + "再出现", "at": at}
            label = f"已放下：{cond}再出现"
        elif action == "undrop":
            st["dropped"].pop(iid, None)
            label = "已拿回来"
        elif action == "setdue":
            d = payload.get("date")
            try:
                dt.date.fromisoformat(d)
            except (TypeError, ValueError):
                raise ActionError("日期格式应为 YYYY-MM-DD")
            st["dues"][iid] = d
            label = f"已记截止 {d[5:]}，顺序已重排"
        elif action == "order":
            ids = payload.get("ids")
            if not isinstance(ids, list):
                raise ActionError("order 需要 ids 列表")
            st["order"] = [str(x) for x in ids]
            label = "已调整顺序，下次会参考"
        elif action == "schedule":
            date, time, dur = payload.get("date"), payload.get("time"), int(payload.get("duration") or 0)
            if date:
                dt.date.fromisoformat(date)
            old = st["sched"].get(iid)
            lbl = day_label(date, today) + (f" {time}" if time and date else "")
            native = native_schedule(it, st)
            here = cx_link if native or (old or {}).get("request_id") else None
            if here and not chaoxi_peek(here["target"], cfg):   # 他在朝夕里删掉了那条：当没排过，重新排一条
                native, old = False, None
            if not chaoxi_on(cfg):
                if not date:
                    raise ActionError("改期要选一天")
                st["sched"][iid] = {"date": date, "time": time, "duration": dur, "label": lbl, "at": at}
                label = f"已改到 {lbl}"
            elif native:
                # 朝夕里原有的日程：改它自己的日期。没给时刻就沿用原来的时刻和时长；撤销时原样改回去
                if not date:
                    raise ActionError("朝夕里的日程只能改到某一天")
                cxid = it["chaoxi"]["item_id"]
                link = {"target": {"item_id": cxid}}
                fields = {"date": date}
                if time:
                    fields["time"] = time
                r = chaoxi_change("update", link, {"fields": fields}, cfg=cfg)
                loc = r["loc"]
                inverse.append({"op": "update", "link": link,
                                "extra": {"fields": {"date": loc.get("date"), "time": loc.get("time"),
                                                     "duration_minutes": loc.get("duration") or 0}}})
                time = time or loc.get("time")
                dur = dur if fields.get("time") else int(loc.get("duration") or 0)
                lbl = day_label(date, today) + (f" {time}" if time else "")
                st["sched"][iid] = {"date": date, "time": time, "duration": dur, "label": lbl, "at": at,
                                    "native": True, "item_id": cxid}
                label = f"已改到 {lbl} · 朝夕里那条也改了"
                log(st, "update", r)
            elif old and old.get("request_id"):
                fields = {"date": date, "time": time if date else None, "duration_minutes": dur if (date and time) else 0}
                link = {"target": {"capture_request_id": old["request_id"]}}
                r = chaoxi_change("update", link, {"fields": fields}, cfg=cfg)
                loc = r["loc"]
                inverse.append({"op": "update", "link": link,
                                "extra": {"fields": {"date": loc.get("date"), "time": loc.get("time"),
                                                     "duration_minutes": loc.get("duration") or 0}}})
                st["sched"][iid] = {**old, "date": date, "time": time, "duration": dur, "label": lbl, "at": at}
                label = f"已改时间：{lbl} · 朝夕里也改了"
                log(st, "update", r)
            else:
                cp = capture_payload(it, date, time, dur)
                want = str(payload.get("request_id") or "")
                if want:  # 用预览里给用户看过的同一个 request_id，重试时朝夕会返回 already_processed
                    if not want.startswith(f"xlys-{iid}-"):
                        raise ActionError("request_id 和这件挂念对不上")
                    cp["request_id"] = want
                r = chaoxi_run("--capture", cp, cfg)
                check_receipt(r, "capture")
                st["sched"][iid] = {"date": date, "time": time, "duration": dur, "label": lbl, "request_id": cp["request_id"],
                                    "at": at, "receipt_status": r.get("status")}
                inverse.append({"op": "delete", "link": {"target": {"capture_request_id": cp["request_id"]}}})
                label = f"已排进朝夕：{lbl}（回执 {r.get('status')} · saved）"
                log(st, "capture", {"receipt": r, "payload": cp})
            extra_resp["chaoxi_written"] = chaoxi_on(cfg)
        elif action == "accept":
            st["accepted"][iid] = at
            st["rejected"].pop(iid, None)
            label = "已入账"
        elif action == "reject":
            st["rejected"][iid] = at
            label = "已移到“你说过不是你的”"
        elif action == "rescue":
            st["rescued"][iid] = at
            st["rejected"].pop(iid, None)
            st["misses"].append({"at": at, "q": it["title"], "result": "source", "via": "rescue", "ref": iid})
            label = "已入账，并记一次“我挡错了”"
        elif action == "add":
            title = (payload.get("title") or "").strip()
            if not title:
                raise ActionError("写一句话再入账")
            typ = payload.get("type") if payload.get("type") in xlys.TYPES else "do"
            dom = payload.get("dom") if payload.get("dom") in xlys.DOMS else "个人"
            hit = payload.get("hit") or {}
            if hit.get("id") and hit["id"] in items and hit.get("where") in ("fold", "tray"):
                st["rescued"][hit["id"]] = at
                iid = hit["id"]
            else:
                iid = "U" + xlys.stable_id("manual", title + at)[1:]
                st["added"][iid] = {"id": iid, "title": title, "type": typ, "dom": dom, "due": None,
                                    "due_note": "刚补录", "source": "manual",
                                    "source_ref": hit.get("ref") or "刚刚补录", "quote": (hit.get("text") or "")[:60],
                                    "first_seen": at, "last_seen": at, "refs": [], "history": [], "why": []}
            miss = payload.get("miss")
            if miss in ("source", "none"):
                st["misses"].append({"at": at, "q": title, "result": miss, "ref": hit.get("ref"), "id": iid})
                label = "已入账，并记一次漏网" if miss == "source" else "已入账（现有记录里没找到）"
            else:
                label = "已入账"
            extra_resp["id"] = iid
        elif action == "mm_ack":
            mid = payload.get("id") or iid
            st["mm_ack"][mid] = at
            label = "已标记知道了"
        elif action == "pause":
            mid = payload.get("id") or iid
            if not payload.get("confirmed"):
                raise ActionError("暂停朝夕里的事项需要先确认")
            view_mm = [m for m in build_view()["D"]["mismatches"] if m["id"] == mid]
            if not view_mm or not view_mm[0].get("pause"):
                raise ActionError("这条对不上没有可以暂停的事项")
            p = view_mm[0]["pause"]
            done_ops = []
            try:
                for x in p["items"]:
                    r = chaoxi_change("pause_range", {"target": {"item_id": x["item_id"]}},
                                      {"from": p["from"], "to": p["to"]}, cfg=cfg)
                    done_ops.append({"op": "resume", "link": {"target": {"item_id": x["item_id"]}},
                                     "extra": {"from": p["from"], "to": p["to"]}})
                    log(st, "pause_range", r)
            except ChaoxiError:
                rollback(done_ops, cfg)
                raise
            inverse += done_ops
            st["paused"][mid] = {"at": at, "from": p["from"], "to": p["to"], "titles": [x["title"] for x in p["items"]]}
            st["mm_ack"][mid] = at
            label = f"已在朝夕里暂停 {p['from'][5:]}–{p['to'][5:]} 的{'、'.join(x['title'] for x in p['items'])}"
            extra_resp["chaoxi_written"] = True
        else:
            raise ActionError(f"不认识的动作：{action}")

        undo = load_undo()
        undo.append({"label": label, "at": at, "state": before, "inverse": inverse})
        save_state(st)
        save_undo(undo)
    if extra_resp.get("chaoxi_written"):
        start_refresh(only="chaoxi")
    return {"ok": True, "label": label, **extra_resp, **build_view()}


def squash_undo(n: int, label: str) -> None:
    """把最近 n 步撤销合成一步（一次点击对应多个成员时用），撤销时一起回去。"""
    if n <= 1:
        if n == 1:
            u = load_undo()
            u[-1]["label"] = label
            save_undo(u)
        return
    with LOCK:
        u = load_undo()
        steps, u = u[-n:], u[:-n]
        u.append({"label": label, "at": steps[-1]["at"], "state": steps[0]["state"],
                  "inverse": [op for s in steps for op in (s.get("inverse") or [])]})
        save_undo(u)


def _tick(link: dict, inverse: list, st: dict, cfg: dict) -> bool:
    """在朝夕里勾上对应的那条，并记好怎么撤回。朝夕里已经没有这条时返回 False，不挡本地的动作。"""
    try:
        r = chaoxi_change("complete", link, cfg=cfg)
    except ChaoxiGone:
        return False
    if not r.get("skipped"):
        inverse.append({"op": "reopen", "link": link})
        log(st, "complete", r)
    return True


def _untick(link: dict, inverse: list, st: dict, cfg: dict) -> str:
    try:
        r = chaoxi_change("reopen", link, cfg=cfg)
    except ChaoxiGone:
        return " · 朝夕里已经没有这条"
    if r.get("skipped"):
        return ""
    inverse.append({"op": "complete", "link": link})
    log(st, "reopen", r)
    return " · 朝夕里也取消了勾"


def log(st: dict, op: str, r: dict) -> None:
    st["chaoxi_log"] = (st.get("chaoxi_log") or [])[-199:] + [{
        "at": xlys.iso(), "op": op, "request_id": (r.get("payload") or {}).get("request_id"),
        "status": (r.get("receipt") or {}).get("status"), "saved": (r.get("receipt") or {}).get("saved")}]


def run_inverse(ops: list, cfg: dict) -> None:
    for op in reversed(ops):
        try:
            chaoxi_change(op["op"], op["link"], op.get("extra"), cfg=cfg)
        except ChaoxiGone:
            continue   # 他后来在朝夕里删掉了这条：没有要撤回的，不能挡住更早的撤销


def rollback(ops: list, cfg: dict) -> None:
    try:
        run_inverse(ops, cfg)
    except ChaoxiError:
        pass


def undo() -> dict:
    with LOCK:
        u = load_undo()
        if not u:
            raise ActionError("没有可以撤销的操作")
        last = u[-1]
        cfg = xlys.load_config()
        back_ops = last.get("inverse") if chaoxi_on(cfg) else None
        if back_ops:
            run_inverse(back_ops, cfg)  # 失败抛错，本地状态不动
        u.pop()
        restored = {**blank_state(), **last["state"]}
        # 朝夕里刚撤回；刷新回来前，不能再用撤回之前查到的时间和勾选。
        back = {tuple(op["link"]["target"].values()): op["op"] for op in back_ops or []}
        for iid, it in all_items(load_ledger(), restored).items() if back else ():
            op = back.get(tuple((chaoxi_link(it, restored) or {"target": {}})["target"].values()))
            if op and iid in restored["sched"]:
                restored["sched"][iid] = {**restored["sched"][iid], "at": xlys.iso()}
            if op in ("reopen", "update"):
                restored["reopened"][iid] = xlys.iso()
        if last.get("auto_settle"):   # 撤销的是一轮自动了结：这些条目记进“别再自动了结”
            restored = copy.deepcopy(restored)
            restored.setdefault("kept", {})
            for i in last["auto_settle"]:
                restored["kept"][i] = {"at": xlys.iso(), "evidence": "撤销了自动了结"}
        save_state(restored)
        save_undo(u)
    if back_ops:
        start_refresh(only="chaoxi")
    return {"ok": True, "label": "已撤销：" + (last.get("label") or "") + (" · 朝夕里也撤回了" if back_ops else ""),
            **build_view()}


# ---------------------------------------------------------------- 漏网核查（P1：关键词）
def forgot(q: str, *, led: dict | None = None, st: dict | None = None, record: bool = True) -> dict:
    led = load_ledger() if led is None else led
    st = load_state() if st is None else st
    items = all_items(led, st)
    pool = []
    for iid, it in items.items():
        w, _, group = item_bucket(it, st)[0].partition(":")
        pool.append({"where": "ledger" if w == "read" else w, "grp": group or None, "id": iid,
                     "text": it["title"] + " " + (it.get("quote") or ""), "show": it["title"],
                     "ref": it.get("rec") or it.get("source_ref"), "src": SRC_SHORT.get(it.get("source"), "")})
    counts = {"minutes": 0, "chaoxi": 0, "files": 0, "wechat": 0}
    known = {xlys.norm(p["show"]) for p in pool}
    rawdir = xlys.path("raw", "x").parent
    for f in sorted(rawdir.glob("chaoxi/2*.json")):
        d = xlys.read_json(f) or {}
        for day in d.get("days", []):
            for s in day.get("schedule", []):
                if xlys.norm(s["title"]) not in known:
                    known.add(xlys.norm(s["title"]))
                    pool.append({"where": "source", "text": s["title"], "show": s["title"], "ref": f"朝夕日程 {day['date']}", "src": "朝夕"})
                counts["chaoxi"] += 1
        counts["chaoxi"] += len(d.get("checklist", []))
    for f in sorted(rawdir.glob("minutes/2*.json")):
        d = xlys.read_json(f) or {}
        for m in d.get("minutes", []):
            for t in m.get("todos", []):
                counts["minutes"] += 1
                if xlys.norm(t["content"].split("：")[0]) not in known:
                    known.add(xlys.norm(t["content"].split("：")[0]))
                    pool.append({"where": "source", "text": t["content"], "show": t["content"].split("：")[0],
                                 "ref": f"录音「{m.get('title')}」· AI 摘要，归属待核", "src": "录音"})
    for f in sorted(rawdir.glob("files/2*.json")):
        d = xlys.read_json(f) or {}
        for x in d.get("files", []):
            counts["files"] += 1
            if xlys.norm(x["rel"]) not in known:
                known.add(xlys.norm(x["rel"]))
                pool.append({"where": "source", "text": Path(x["rel"]).stem, "show": x["rel"], "ref": "学校资料目录", "src": "学校资料目录"})
    for f in sorted(xlys.path("candidates", "x").parent.glob("*.json")):
        d = xlys.read_json(f) or {}
        for c in d.get("items", []):
            if c.get("source") == "wechat":
                counts["wechat"] += 1
    for p in pool:
        p["g"] = xlys.bigrams(p["text"])
    df = {}
    for p in pool:
        for g in p["g"]:
            df[g] = df.get(g, 0) + 1
    qg = list(xlys.bigrams(q))
    kn = [g for g in qg if g in df]
    best, bs = None, 0.0
    # 两字匹配会丢掉数字和英文，完整标题优先，避免把另一篇、另一期的状态报给本人。
    query = xlys.norm(q)
    exact = next((p for p in pool if query and xlys.norm(p["show"]) == query), None)
    # 指定待决编号时只匹配正式来源，不允许相似标题或另一编号顶替。
    digit = r"[一二两三四五六七八九]"
    number = re.fullmatch(fr"(?:待我决定|待决|清单上?)?第([0-9]{{1,6}}|{digit}?十{digit}?|{digit})[项条]"
                          r"(?:(?:还|已|已经|需要|要|用|等|我|本人|是否|怎么){0,7}(?:拍板|决定|确认|处理|定|拿主意)(?:了|吗|的|不|没){0,2})?", query)
    if number:
        val = number[1].replace("两", "二")
        digits = "零一二三四五六七八九"
        tens, ten, units = val.partition("十")
        n = (10 * digits.index(tens or "一") + digits.index(units or "零") if ten
             else int(val) if val.isdigit() else digits.index(val))
        ref = f"待我决定·第{n}项"
        candidates = [p for p in pool if p.get("id") and items[p["id"]].get("source") == "assistant"
                      and items[p["id"]].get("source_ref") == ref]
        exact = candidates[0] if len(candidates) == 1 else None
        kn = []
    elif query and not exact:
        # 同一张事项卡会留下多代“下一步”。只问卡名时优先唯一仍在做的项。
        active = []
        for candidate in pool:
            it = items.get(candidate.get("id"))
            if (not it or it.get("source") != "assistant"
                    or not str(it.get("source_ref", "")).startswith("事项卡·")
                    or xlys.norm(candidate["show"].partition("：")[0]) != query):
                continue
            if (not is_done(it, st, led)[0] and it["id"] not in st["skip"]
                    and it["id"] not in st["dropped"] and candidate["where"] == "ledger"):
                active.append(candidate)
        if len(active) == 1:
            exact = active[0]
    if exact:
        bs, best = 1.0, {**{k: v for k, v in exact.items() if k != "g"}, "hits": len(qg)}
    elif kn:
        n = len(pool)
        idf = lambda g: math.log((n + 1) / (df.get(g, 0) + 0.5))  # noqa: E731
        tot = sum(idf(g) for g in kn)
        for p in pool:
            m = [g for g in kn if g in p["g"]]
            if not m:
                continue
            sc = 0.6 * sum(idf(g) for g in m) / tot + 0.4 * len(m) / max(1, len(qg))
            if sc > bs:
                bs, best = sc, {**{k: v for k, v in p.items() if k != "g"}, "hits": len(m)}
    if not best or bs < 0.42:
        best = None
    srcs = xlys.source_status(xlys.read_jsonl(xlys.path("scanlog.jsonl")), xlys.load_config(), xlys.now(), led)
    steps = []
    for s in srcs:
        if s["state"] in ("ok", "warn"):
            detail = f"{counts[s['id']]} 条（本地快照）" if s["id"] in counts else "已查总账"
            if s["state"] == "warn":
                detail += "。" + (s["note"] if s["id"] in ("wechat", "minutes") else "来源未核实完整")
            steps.append({"name": s["name"], "note": detail, "ok": s["state"] == "ok"})
        else:
            steps.append({"name": s["name"], "note": "读取失败，跳过" if s["state"] == "fail" else "未接入，跳过", "ok": False})
    unchecked = [s["name"] for s in steps if not s["ok"]]
    if best:
        best["sure"] = bool(exact) or best["hits"] >= 2
        best["score"] = round(bs, 2)
    result = "none" if not best else {"ledger": "ledger", "tray": "tray", "fold": "source", "source": "source"}[best["where"]]
    if record:
        with LOCK:
            st = load_state()
            st["misses"].append({"at": xlys.iso(), "q": q, "result": "checked:" + result, "ref": (best or {}).get("ref")})
            save_state(st)
    return {"q": q, "hit": best, "result": result, "steps": steps, "unchecked": unchecked}


# ---------------------------------------------------------------- refresh
_REFRESH = {"running": False, "started": None, "finished": None, "ok": None, "out": "", "only": None,
            "wechat": None}


def refresh_status() -> dict:
    return {k: v for k, v in _REFRESH.items()}


LOCAL_SOURCES = ("chaoxi", "minutes", "files", "assistant")   # 几秒能读完、不用 AI 的来源


def _run_refresh(only: str | None, settle_after: bool = False):
    env = dict(os.environ)
    out = []
    ok = True
    # 页面和菜单栏的“刷新”要几秒内回来：邮箱要先等「邮件」应用同步，只在每日扫描里读，这里跳过
    for cmd in ([sys.executable, str(SCRIPTS / "collect.py"), "--only", only or ",".join(LOCAL_SOURCES)],
                [sys.executable, str(SCRIPTS / "merge.py"), "--keep-going"],
                *([[sys.executable, str(SCRIPTS / "study.py"), "sync"]] if xlys.path("study.json").exists() else [])):
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=600, env=env)
            out.append((p.stdout or "") + (p.stderr or ""))
            ok = ok and p.returncode == 0
        except Exception as e:  # noqa: BLE001
            out.append(str(e))
            ok = False
    if settle_after:   # 他点了“刷新”之后：把有证据的事自动了结（幂等；朝夕里对应的一次性日程一并勾上，不动总账）。自动刷新不做
        try:
            import settle  # noqa: PLC0415
            out.append(settle.summary(settle.apply()))
        except Exception as e:  # noqa: BLE001
            out.append(f"自动了结没跑成：{e}")
    with LOCK:
        again = _REFRESH.pop("again", None)
        if again is None:
            _REFRESH.update(running=False, finished=xlys.iso(), ok=ok, out="\n".join(out)[-3000:])
            return
        _REFRESH.update(only=again[0], settling=True)
    _run_refresh(again[0], True)


def start_refresh(only: str | None = None, wechat: bool = False, settle_after: bool = False) -> dict:
    with LOCK:
        if not _REFRESH["running"]:
            _REFRESH.update(running=True, started=xlys.iso(), finished=None, ok=None, out="", only=only, settling=settle_after)
            threading.Thread(target=_run_refresh, args=(only, settle_after), daemon=True).start()
        elif settle_after and not _REFRESH.get("settling"):   # 他点的时候正好在自动读（只读朝夕、不了结）：等它读完，照他点的完整跑一遍
            _REFRESH["again"] = (only,)
    if wechat:
        cfg = xlys.load_config()
        aid = cfg.get("automation_id")
        if not aid:
            _REFRESH["wechat"] = {"state": "off", "note": "还没有打开每天的 AI 扫描（python3 scripts/ai_scan.py enable）"}
        elif aid == "launchd":
            try:
                import ai_scan  # noqa: PLC0415
                started = ai_scan.start_background()
                _REFRESH["wechat"] = {"state": "started" if started else "fail", "started": xlys.iso(),
                                      "minutes": cfg.get("automation_minutes", 15),
                                      "note": "" if started else "AI 扫描已经在跑，或者找不到 claude"}
            except Exception as e:  # noqa: BLE001
                _REFRESH["wechat"] = {"state": "fail", "note": str(e)[:200]}
        else:
            try:
                p = subprocess.run([cfg.get("orca_bin") or "orca", "automations", "run", aid, "--json"],
                                   capture_output=True, text=True, timeout=60)
                ok = p.returncode == 0
                _REFRESH["wechat"] = {"state": "started" if ok else "fail", "started": xlys.iso(),
                                      "minutes": cfg.get("automation_minutes", 15),
                                      "note": "" if ok else (p.stderr or p.stdout)[:200]}
            except Exception as e:  # noqa: BLE001
                _REFRESH["wechat"] = {"state": "fail", "note": str(e)[:200]}
    return refresh_status()


def maybe_auto_refresh() -> None:
    cfg = xlys.load_config()
    mins = cfg.get("auto_refresh_minutes") or 0
    if not mins or _REFRESH["running"]:
        return
    local = [s for s in LOCAL_SOURCES if cfg["sources"].get(s)]
    if not local:
        return
    rows = [r for r in xlys.read_jsonl(xlys.path("scanlog.jsonl")) if r.get("source") == local[0]]
    last = xlys.parse_time(rows[-1]["finished"]) if rows else None
    if not last or (xlys.now() - last).total_seconds() > mins * 60:
        start_refresh()
