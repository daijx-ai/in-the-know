#!/usr/bin/env python3
"""合成的朝夕 CLI（fail-closed）：只读写 FAKE_CHAOXI_STATE 指向的 JSON，绝不碰真实朝夕。
支持 --query / --capture / --change，带 revision、if_match 冲突、already_processed。
FAKE_CHAOXI_FAIL=1 时所有调用返回失败。"""
import json, os, sys, uuid, hashlib
P = os.environ.get("FAKE_CHAOXI_STATE")
if not P:
    print(json.dumps({"ok": False, "error": "FAKE_CHAOXI_STATE 未设置"})); sys.exit(0)
def load():
    try: return json.load(open(P))
    except FileNotFoundError: return {"items": [], "processed": [], "calls": []}
def save(s): json.dump(s, open(P, "w"), ensure_ascii=False)
def rev(it): return "r" + hashlib.sha1(json.dumps({k: it.get(k) for k in ("title","date","time","duration_minutes","completed","paused")}, sort_keys=True).encode()).hexdigest()[:12]
mode = sys.argv[1]
req = json.loads(sys.stdin.read() or "{}")
s = load(); s["calls"].append({"mode": mode, "req": req, "args": sys.argv[2:]})
if os.environ.get("FAKE_CHAOXI_FAIL"):
    save(s); print(json.dumps({"ok": False, "status": "error", "error": "fake 朝夕故障"})); sys.exit(1)
if mode == "--query":
    frm, to = req.get("from") or req.get("date"), req.get("to") or req.get("date")
    import datetime as dt
    d0, d1 = dt.date.fromisoformat(frm), dt.date.fromisoformat(to)
    days = []
    d = d0
    while d <= d1:
        ds = d.isoformat(); sched = []
        for it in s["items"]:
            if not it.get("date"): continue
            rep = it.get("repeat_rule", "none")
            if (rep == "none" and it["date"] == ds) or (rep != "none" and it["date"] <= ds):
                paused = any(p["from"] <= ds <= p["to"] for p in it.get("paused", []))
                if paused: continue
                done = ds in it.get("done_dates", []) if rep != "none" else it.get("completed", False)
                sched.append({**{k: it.get(k) for k in ("id","title","time","duration_minutes","capture_request_id","repeat_rule","note")},
                              "date": ds, "completed": done, "tentative": False, "occurrence_id": f"{it['id']}:{ds}", "revision": rev(it), "source": "cli", "feishu_readonly": False})
        days.append({"date": ds, "schedule": sorted(sched, key=lambda x: x.get("time") or "99")})
        d += dt.timedelta(days=1)
    cl = [{"id": it["id"], "title": it["title"], "completed": it.get("completed", False), "revision": rev(it), "capture_request_id": it.get("capture_request_id"), "note": it.get("note", ""), "source": "cli"} for it in s["items"] if not it.get("date")]
    save(s); print(json.dumps({"ok": True, "status": "queried", "read_only": True, "from": frm, "to": to, "days": days, "checklist": cl}, ensure_ascii=False)); sys.exit(0)
rid = req.get("request_id")
if rid in s["processed"]:
    save(s); print(json.dumps({"ok": True, "status": "already_processed", "saved": True, "request_id": rid})); sys.exit(0)
if mode == "--capture":
    it = {"id": str(uuid.uuid4()).upper(), "title": req["title"], "date": req.get("date"), "time": req.get("time"), "duration_minutes": req.get("duration_minutes", 0), "repeat_rule": req.get("repeat_rule", "none"), "capture_request_id": rid, "note": req.get("note", "")}
    s["items"].append(it); s["processed"].append(rid); save(s)
    print(json.dumps({"ok": True, "status": "created", "request_id": rid, "item_exists": True, "after": it}, ensure_ascii=False)); sys.exit(0)
if mode == "--change":
    t = req.get("target", {}); op = req["op"]
    occ_date = None
    def match(it):
        global occ_date
        if t.get("item_id"): return it["id"] == t["item_id"]
        if t.get("capture_request_id"): return it.get("capture_request_id") == t["capture_request_id"]
        if t.get("occurrence_id"):
            i, _, dd = t["occurrence_id"].partition(":"); occ_date = dd; return it["id"] == i
    it = next((x for x in s["items"] if match(x)), None)
    if not it:
        save(s); print(json.dumps({"ok": False, "status": "not_found", "saved": False, "request_id": rid})); sys.exit(0)
    if req.get("if_match") and req["if_match"] != rev(it):
        save(s); print(json.dumps({"ok": False, "status": "conflict", "saved": False, "request_id": rid})); sys.exit(0)
    before = dict(it)
    if op == "complete":
        if it.get("repeat_rule", "none") != "none": it.setdefault("done_dates", []).append(occ_date)
        else: it["completed"] = True
    elif op == "reopen":
        if it.get("repeat_rule", "none") != "none": it["done_dates"] = [x for x in it.get("done_dates", []) if x != occ_date]
        else: it["completed"] = False
    elif op == "update": it.update({k: v for k, v in req.get("fields", {}).items()})
    elif op == "pause_range": it.setdefault("paused", []).append({"from": req["from"], "to": req["to"]})
    elif op == "resume": it["paused"] = [p for p in it.get("paused", []) if not (p["from"] == req.get("from") and p["to"] == req.get("to"))]
    elif op == "delete": s["items"].remove(it)
    else:
        save(s); print(json.dumps({"ok": False, "status": "invalid", "saved": False})); sys.exit(0)
    s["processed"].append(rid); save(s)
    print(json.dumps({"ok": True, "status": "changed", "saved": True, "request_id": rid, "item_exists": op != "delete", "before": before, "after": it}, ensure_ascii=False)); sys.exit(0)
print(json.dumps({"ok": False, "error": "unknown mode"}))
